from __future__ import annotations

import base64
import json
import itertools
import os
import random
import subprocess
import re
import shutil
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable


RETRYABLE_HTTP = {429, 500, 502, 503, 529}


class TransientModelError(RuntimeError):
    """Retryable provider/network failure. Plain RuntimeError stops the run."""


@dataclass
class ModelConfig:
    provider: str = "chat_completions"  # chat_completions | responses | anthropic
    model: str = "opencode/deepseek-v4.1-flash-free"
    fallback_models: list[str] = field(default_factory=list)
    api_key_env: str = ""
    base_url: str = "http://localhost:11434/v1"
    timeout_s: int = 120
    max_retries: int = 6
    max_tokens: int = 4096
    min_call_interval_s: float = 0.0
    temperature: float = 0.2


class ResilientLLMClient:
    """Zero-Pydantic client with Responses, Anthropic and chat-completions routing."""

    def __init__(
        self,
        config: ModelConfig,
        on_event: Callable[[dict[str, Any]], None] | None = None,
        is_cancelled: Callable[[], bool] | None = None,
        max_calls: int | None = None,
    ) -> None:
        self.config = config
        self.on_event = on_event or (lambda _: None)
        self.is_cancelled = is_cancelled or (lambda: False)
        self.max_calls = max_calls
        self.call_count = 0
        self._last_call_at = 0.0

    def _api_key(self) -> str:
        if self.config.provider == "opencode":
            return ""
        candidates = [self.config.api_key_env]
        if self.config.provider == "gemini":
            candidates.append("GOOGLE_API_KEY")
        elif self.config.provider == "anthropic":
            candidates.append("ANTHROPIC_API_KEY")
        else:
            candidates.append("OPENAI_API_KEY")
        key = next((os.environ.get(name, "").strip() for name in candidates if name and os.environ.get(name, "").strip()), "")
        if not key and self.config.api_key_env and "localhost" not in self.config.base_url and "127.0.0.1" not in self.config.base_url:
            raise RuntimeError(f"Missing API key in environment variable: {self.config.api_key_env or candidates[0]}")
        return key

    def _sleep_cancellable(self, seconds: float) -> None:
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            if self.is_cancelled():
                raise InterruptedError("Run cancelled by user during retry backoff.")
            time.sleep(min(0.25, max(0.0, end - time.monotonic())))

    def _throttle(self) -> None:
        interval = max(0.0, float(self.config.min_call_interval_s))
        if interval <= 0:
            return
        remaining = self._last_call_at + interval - time.monotonic()
        if remaining > 0:
            self._sleep_cancellable(remaining)

    def chat(
        self,
        system_prompt: str,
        messages: list[dict[str, Any]],
        image_paths: list[str] | None = None,
    ) -> str:
        models_to_try = [self.config.model] + [
            m for m in self.config.fallback_models if m and m != self.config.model
        ]
        last_err: Exception | None = None

        for model_idx, model_name in enumerate(models_to_try):
            if model_idx > 0:
                self.on_event(
                    {
                        "type": "model_failover",
                        "message": f"Switching to fallback model: {model_name}",
                        "model": model_name,
                    }
                )
            attempts = itertools.count(1) if self.config.max_retries == 0 else range(1, self.config.max_retries + 1)
            for attempt in attempts:
                if self.is_cancelled():
                    raise InterruptedError("Run cancelled by user.")
                if self.max_calls is not None and self.call_count >= self.max_calls:
                    raise RuntimeError(f"Model call budget exhausted ({self.max_calls} calls).")
                self._throttle()
                self.call_count += 1
                self._last_call_at = time.monotonic()
                try:
                    if self.config.provider == "opencode":
                        return self._call_opencode(model_name, system_prompt, messages, image_paths)
                    if self.config.provider == "gemini":
                        return self._call_gemini(model_name, system_prompt, messages, image_paths)
                    if self.config.provider == "anthropic":
                        return self._call_anthropic(model_name, system_prompt, messages, image_paths)
                    if self.config.provider == "responses":
                        return self._call_openai_responses(model_name, system_prompt, messages, image_paths)
                    return self._call_openai_compat(model_name, system_prompt, messages, image_paths)
                except urllib.error.HTTPError as exc:
                    body = exc.read().decode("utf-8", errors="replace")[:400]
                    last_err = TransientModelError(f"HTTP {exc.code} from {model_name}: {body}")
                    if exc.code not in RETRYABLE_HTTP:
                        raise last_err
                    if exc.code == 429 and ("quota" in body.lower() or "resource exhausted" in body.lower()):
                        raise last_err
                    delay = min(30.0, (2.0 ** min(attempt, 6)) + random.uniform(0.2, 1.2))
                    self.on_event(
                        {
                            "type": "retry",
                            "message": f"{model_name} returned HTTP {exc.code} (attempt {attempt}/{self.config.max_retries}). Retrying in {delay:.1f}s...",
                            "code": exc.code,
                            "model": model_name,
                        }
                    )
                    self._sleep_cancellable(delay)
                except (urllib.error.URLError, TimeoutError, ConnectionResetError) as exc:
                    last_err = TransientModelError(f"Network error on {model_name}: {exc}")
                    delay = min(20.0, (1.8 ** min(attempt, 6)) + random.uniform(0.2, 1.0))
                    self.on_event(
                        {
                            "type": "retry",
                            "message": f"Network hiccup on {model_name} (attempt {attempt}/{self.config.max_retries}). Retrying in {delay:.1f}s...",
                        }
                    )
                    self._sleep_cancellable(delay)
                except TransientModelError as exc:
                    last_err = exc
                    delay = min(20.0, (1.8 ** min(attempt, 6)) + random.uniform(0.2, 1.0))
                    attempt_label = f"attempt {attempt}/{self.config.max_retries}" if self.config.max_retries else f"attempt {attempt}"
                    self.on_event(
                        {
                            "type": "retry",
                            "message": f"Transient response error on {model_name} ({attempt_label}). Retrying in {delay:.1f}s...",
                            "model": model_name,
                        }
                    )
                    self._sleep_cancellable(delay)
                except RuntimeError as exc:
                    raise exc

        raise last_err or RuntimeError("All LLM models and retries exhausted.")

    @staticmethod
    def _opencode_binary() -> str:
        configured = os.environ.get("OPENCODE_BIN", "").strip()
        candidates = [
            configured,
            shutil.which("opencode"),
            str(Path.home() / ".opencode" / "bin" / "opencode"),
            "/usr/local/bin/opencode",
            "/usr/bin/opencode",
        ]
        for candidate in candidates:
            if candidate and Path(candidate).is_file() and os.access(candidate, os.X_OK):
                return candidate
        raise RuntimeError(
            "OpenCode CLI not found. Set OPENCODE_BIN=/path/to/opencode or install it with: npm install -g @opencode/cli"
        )

    @staticmethod
    def _clean_opencode_output(raw: str) -> str:
        text = re.sub(r"\x1b\[[0-9;]*[A-Za-z]", "", raw)
        lines = text.splitlines()
        while lines and (not lines[0].strip() or lines[0].lstrip().startswith(">")):
            lines.pop(0)
        text = "\n".join(lines).strip()
        if text.startswith("```"):
            lines = text.splitlines()
            if lines and lines[0].startswith("```"):
                lines = lines[1:]
            if lines and lines[-1].strip() == "```":
                lines = lines[:-1]
            text = "\n".join(lines).strip()
        return text

    def _call_opencode(
        self,
        model_name: str,
        system_prompt: str,
        messages: list[dict[str, Any]],
        image_paths: list[str] | None,
    ) -> str:
        """Run a model through the local OpenCode CLI. No HTTP endpoint or API key."""
        model = model_name.strip() or "opencode/deepseek-v4.1-flash-free"
        parts = [f"SYSTEM INSTRUCTIONS:\n{system_prompt}"]
        for message in messages:
            content = message.get("content", "")
            if isinstance(content, list):
                content = "\n".join(str(item.get("text", "")) for item in content if isinstance(item, dict))
            parts.append(f"{str(message.get('role', 'user')).upper()}:\n{content}")
        parts.append("Return only the requested response. Do not call tools or edit files.")
        prompt = "\n\n".join(parts)
        root = str(Path(__file__).resolve().parents[1])
        binary = self._opencode_binary()
        cmd = [binary, "run", "--agent", "loop-responder", "--model", model, "--dir", root]
        for path in image_paths or []:
            if Path(path).is_file():
                cmd.extend(["--file", str(path)])
        cmd.append(prompt)
        env = dict(os.environ)
        env.setdefault("NO_COLOR", "1")
        env.setdefault("TERM", "dumb")
        started = time.monotonic()
        last_heartbeat = started
        self.on_event({"type": "opencode_start", "message": f"OpenCode started {model} (free model, no endpoint or key).", "model": model})
        try:
            proc = subprocess.Popen(cmd, cwd=root, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        except FileNotFoundError as exc:
            raise RuntimeError(f"OpenCode CLI could not be started at {binary}: {exc}") from exc
        deadline = time.monotonic() + max(1, self.config.timeout_s)
        while proc.poll() is None:
            if self.is_cancelled():
                proc.terminate()
                try:
                    proc.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    proc.kill()
                raise InterruptedError("Run cancelled by user during OpenCode call.")
            now = time.monotonic()
            if now > deadline:
                proc.kill()
                proc.communicate()
                raise TimeoutError(f"OpenCode call exceeded {self.config.timeout_s}s")
            if now - last_heartbeat >= 12:
                last_heartbeat = now
                self.on_event({
                    "type": "opencode_heartbeat",
                    "message": f"OpenCode is still generating with {model} ({int(now - started)}s elapsed).",
                    "model": model,
                })
            time.sleep(0.2)
        out, err = proc.communicate()
        stderr = self._clean_opencode_output(err or "")
        if proc.returncode != 0:
            detail = (stderr or self._clean_opencode_output(out or "")).strip()[:1200]
            self.on_event({
                "type": "opencode_error",
                "message": f"OpenCode failed ({proc.returncode}): {detail}",
                "model": model,
            })
            raise RuntimeError(f"OpenCode failed ({proc.returncode}): {detail[:600]}")
        if stderr:
            self.on_event({
                "type": "opencode_stderr",
                "message": f"OpenCode stderr: {stderr[:1200]}",
                "model": model,
            })
        text = self._clean_opencode_output(out or "")
        if not text:
            raise RuntimeError(f"Empty OpenCode response: {stderr[:400] or (err or '').strip()[:400]}")
        excerpt = text[:4000]
        if len(text) > len(excerpt):
            excerpt += " … [truncated]"
        self.on_event({
            "type": "opencode_output",
            "message": f"OpenCode output:\n{excerpt}",
            "model": model,
        })
        self.on_event({
            "type": "opencode_done",
            "message": f"OpenCode replied in {time.monotonic() - started:.0f}s ({len(text)} chars).",
            "model": model,
        })
        return text

    @staticmethod
    def _image_parts(image_paths: list[str] | None) -> list[tuple[str, str]]:
        parts: list[tuple[str, str]] = []
        for img in image_paths or []:
            path = Path(img)
            if path.is_file():
                mime = "image/png" if path.suffix.lower() == ".png" else "image/jpeg"
                parts.append((mime, base64.b64encode(path.read_bytes()).decode("ascii")))
        return parts

    def _call_gemini(
        self,
        model_name: str,
        system_prompt: str,
        messages: list[dict[str, Any]],
        image_paths: list[str] | None,
    ) -> str:
        key = self._api_key()
        url = f"{self.config.base_url.rstrip('/')}/models/{model_name}:generateContent?key={key}"
        contents: list[dict[str, Any]] = []
        for idx, msg in enumerate(messages):
            role = "model" if msg["role"] == "assistant" else "user"
            parts: list[dict[str, Any]] = [{"text": str(msg["content"])}]
            if idx == 0 and role == "user" and image_paths:
                for mime, b64 in self._image_parts(image_paths):
                    parts.append({"inline_data": {"mime_type": mime, "data": b64}})
            contents.append({"role": role, "parts": parts})

        payload = {
            "system_instruction": {"parts": [{"text": system_prompt}]},
            "contents": contents,
            "generationConfig": {
                "temperature": self.config.temperature,
                "maxOutputTokens": self.config.max_tokens,
                "responseMimeType": "application/json",
            },
        }
        data = self._post_json(url, payload, {}, self.config.timeout_s)
        candidates = data.get("candidates") or []
        if not candidates:
            raise RuntimeError(f"Empty Gemini response: {json.dumps(data)[:400]}")
        parts = candidates[0].get("content", {}).get("parts", [])
        return "".join(part.get("text", "") for part in parts if "text" in part and not part.get("thought")).strip()

    def _call_openai_compat(
        self,
        model_name: str,
        system_prompt: str,
        messages: list[dict[str, Any]],
        image_paths: list[str] | None,
    ) -> str:
        key = self._api_key()
        url = f"{self.config.base_url.rstrip('/')}/chat/completions"
        api_messages: list[dict[str, Any]] = [{"role": "system", "content": system_prompt}]
        for idx, msg in enumerate(messages):
            if idx == 0 and msg["role"] == "user" and image_paths:
                content: list[dict[str, Any]] = [{"type": "text", "text": str(msg["content"])}]
                for mime, b64 in self._image_parts(image_paths):
                    content.append({"type": "image_url", "image_url": {"url": f"data:{mime};base64,{b64}"}})
                api_messages.append({"role": "user", "content": content})
            else:
                api_messages.append({"role": msg["role"], "content": str(msg["content"])})
        payload = {
            "model": model_name,
            "messages": api_messages,
            "temperature": self.config.temperature,
            "max_tokens": self.config.max_tokens,
        }
        headers = {"Authorization": f"Bearer {key}"} if key else {}
        data = self._post_json(url, payload, headers, self.config.timeout_s)
        return str(data["choices"][0]["message"]["content"]).strip()

    def _call_openai_responses(
        self,
        model_name: str,
        system_prompt: str,
        messages: list[dict[str, Any]],
        image_paths: list[str] | None,
    ) -> str:
        key = self._api_key()
        url = f"{self.config.base_url.rstrip('/')}/responses"
        api_input: list[dict[str, Any]] = []
        for idx, msg in enumerate(messages):
            role = "assistant" if msg["role"] == "assistant" else "user"
            content: list[dict[str, Any]] = [{"type": "input_text", "text": str(msg["content"])}]
            if idx == 0 and role == "user" and image_paths:
                for mime, b64 in self._image_parts(image_paths):
                    content.append({"type": "input_image", "image_url": f"data:{mime};base64,{b64}"})
            api_input.append({"role": role, "content": content})
        payload = {
            "model": model_name,
            "instructions": system_prompt,
            "input": api_input,
            "temperature": self.config.temperature,
            "max_output_tokens": self.config.max_tokens,
        }
        headers = {"Authorization": f"Bearer {key}"} if key else {}
        data = self._post_json(url, payload, headers, self.config.timeout_s)
        if isinstance(data.get("output_text"), str):
            return data["output_text"].strip()
        texts: list[str] = []
        for item in data.get("output") or []:
            for part in item.get("content") or []:
                if part.get("type") in ("output_text", "text") and part.get("text"):
                    texts.append(str(part["text"]))
        return "\n".join(texts).strip()

    def _call_anthropic(
        self,
        model_name: str,
        system_prompt: str,
        messages: list[dict[str, Any]],
        image_paths: list[str] | None,
    ) -> str:
        key = self._api_key()
        url = f"{self.config.base_url.rstrip('/')}/messages"
        api_messages: list[dict[str, Any]] = []
        for idx, msg in enumerate(messages):
            role = "assistant" if msg["role"] == "assistant" else "user"
            content: list[dict[str, Any]] = []
            if idx == 0 and role == "user" and image_paths:
                for mime, b64 in self._image_parts(image_paths):
                    content.append({"type": "image", "source": {"type": "base64", "media_type": mime, "data": b64}})
            content.append({"type": "text", "text": str(msg["content"])})
            api_messages.append({"role": role, "content": content})
        payload = {
            "model": model_name,
            "system": system_prompt,
            "messages": api_messages,
            "temperature": self.config.temperature,
            "max_tokens": self.config.max_tokens,
        }
        headers = {"x-api-key": key, "anthropic-version": "2023-06-01"}
        data = self._post_json(url, payload, headers, self.config.timeout_s)
        return "\n".join(
            str(part.get("text", ""))
            for part in data.get("content") or []
            if part.get("type") == "text"
        ).strip()

    @staticmethod
    def _post_json(url: str, payload: dict[str, Any], extra_headers: dict[str, str], timeout: float) -> dict[str, Any]:
        headers = {"Content-Type": "application/json", **extra_headers}
        req = urllib.request.Request(
            url,
            data=json.dumps(payload).encode("utf-8"),
            headers=headers,
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))


def extract_json_lenient(raw: str) -> dict[str, Any]:
    """Never crash on markdown fences or leading/trailing prose."""
    text = raw.strip()
    fence = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", text, flags=re.DOTALL)
    if fence:
        text = fence.group(1)
    else:
        start = text.find("{")
        end = text.rfind("}")
        if start != -1 and end > start:
            text = text[start : end + 1]
    try:
        parsed = json.loads(text)
        if isinstance(parsed, dict):
            return parsed
    except json.JSONDecodeError:
        pass
    return {"thought": raw[:500], "action": "parse_fallback", "raw": raw}
