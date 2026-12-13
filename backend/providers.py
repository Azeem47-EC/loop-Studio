"""Typed provider protocols with killable, bounded HTTP requests.

Only this trusted HTTP worker runs on the host. Generated programs never do.
"""
from __future__ import annotations
from typing import Literal
import base64
import json
import multiprocessing
import os
from pathlib import Path
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pydantic import BaseModel, ConfigDict
from wire_schema import provider_schema, decode_wire


class Cancelled(Exception):
    pass


class DeadlineExceeded(ValueError):
    pass


class RoleConfig(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    base_url: str
    model: str
    fallback_model: str = ''
    key_env: str
    provider: Literal['chat_completions', 'responses', 'gemini', 'anthropic'] = 'chat_completions'
    json_mode: Literal['json_object', 'json_schema', 'prompt_json'] = 'json_object'


class ProviderHTTPError(ValueError):
    def __init__(self, status, retry_after=0):
        self.status, self.retry_after = status, retry_after
        super().__init__(f'Provider returned HTTP {status}')


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise ValueError('Provider redirects are disabled; configure the final endpoint')


def _http_worker(pipe, url, payload, headers, timeout):
    try:
        request = urllib.request.Request(url, json.dumps(payload, allow_nan=False).encode(), headers)
        with urllib.request.build_opener(NoRedirect()).open(request, timeout=timeout) as response:
            raw = response.read(4_000_001)
            if len(raw) > 4_000_000:
                raise ValueError('Provider response exceeds 4 MB')
            pipe.send(('ok', json.loads(raw)))
    except urllib.error.HTTPError as error:
        try:
            retry = min(10, max(0, float(error.headers.get('Retry-After', 0))))
        except (ValueError, TypeError):
            retry = 0
        pipe.send(('http', error.code, retry))
    except Exception:
        # Never serialize provider error bodies, URLs with credentials, or key values.
        pipe.send(('error', 'Provider transport failed or returned invalid JSON'))
    finally:
        pipe.close()


def bounded_http(url, payload, headers, timeout, deadline, cancel):
    """Socket timeouts alone do not stop a server trickling bytes indefinitely."""
    ctx = multiprocessing.get_context('spawn')
    receive, send = ctx.Pipe(duplex=False)
    process = ctx.Process(target=_http_worker, args=(send, url, payload, headers, timeout), daemon=True)
    stop_at = min(deadline, time.monotonic() + timeout)
    process.start()
    send.close()
    try:
        while True:
            if cancel.is_set():
                raise Cancelled()
            if time.monotonic() >= stop_at:
                raise DeadlineExceeded('Provider request exceeded its wall-clock deadline')
            if receive.poll(min(0.05, max(0, stop_at - time.monotonic()))):
                try:
                    result = receive.recv()
                except EOFError:
                    raise ValueError('Provider worker stopped without a response') from None
                if result[0] == 'http':
                    raise ProviderHTTPError(result[1], result[2])
                if result[0] != 'ok':
                    raise ValueError(result[1])
                return result[1]
            if not process.is_alive():
                raise ValueError('Provider worker stopped without a response')
    finally:
        receive.close()
        if process.is_alive():
            process.terminate()
        process.join(timeout=1)
        if process.is_alive():
            process.kill()
            process.join(timeout=1)
        process.close()


def request_payload(cfg: RoleConfig, system, task, data, max_tokens, schema=None):
    if cfg.json_mode == 'json_schema' and schema:
        schema = provider_schema(schema)
        system += "\nFor structured output use the supplied wire schema. Arbitrary dictionaries use arrays of {key,value} entries, not JSON objects. Include all fields, using empty arrays or null for missing inputs. Local specification-schema references describe the decoded contract."
    images = data.get('sketch_images', []) if isinstance(data, dict) else []
    if not isinstance(images, list) or len(images) > 8:
        raise ValueError('Attach at most eight sketch images')
    public_data = {k: v for k, v in data.items() if k != 'sketch_images'} if isinstance(data, dict) else data
    user = json.dumps({'task': task, 'data': public_data}, allow_nan=False)
    image_data = []
    for path in images:
        source = Path(path)
        raw = source.read_bytes()
        if len(raw) > 5 * 1024 * 1024:
            raise ValueError('Sketch image exceeds 5 MB')
        if raw.startswith(b'\x89PNG\r\n\x1a\n'):
            mime = 'image/png'
        elif raw.startswith(b'\xff\xd8\xff'):
            mime = 'image/jpeg'
        else:
            raise ValueError('Sketch image must be PNG or JPEG')
        image_data.append((mime, base64.b64encode(raw).decode('ascii')))
    headers = {'Content-Type': 'application/json'}
    key = os.environ.get(cfg.key_env, '') if cfg.key_env else ''
    if cfg.key_env and not key:
        raise ValueError(f'Missing credential environment variable: {cfg.key_env}')
    if not cfg.model.strip():
        raise ValueError('Choose a model in Settings')
    base = cfg.base_url.rstrip('/')
    if cfg.json_mode == 'json_schema' and schema is None:
        raise ValueError('Structured-output mode requires a task schema')
    fmt = {'type': 'json_schema', 'name': 'loop_output', 'strict': True, 'schema': schema}
    if cfg.provider == 'chat_completions':
        url = base + '/chat/completions'
        payload = {'model': cfg.model, 'messages': [{'role': 'system', 'content': system}, {'role': 'user', 'content': user}], 'max_tokens': max_tokens}
        if image_data:
            payload['messages'][1]['content'] = [{'type': 'text', 'text': user}] + [
                {'type': 'image_url', 'image_url': {'url': f'data:{mime};base64,{encoded}'}}
                for mime, encoded in image_data]
        if cfg.json_mode == 'json_schema':
            payload['response_format'] = {'type': 'json_schema', 'json_schema': {k:v for k,v in fmt.items() if k != 'type'}}
        elif cfg.json_mode == 'json_object':
            payload['response_format'] = {'type': 'json_object'}
    elif cfg.provider == 'responses':
        url = base + '/responses'
        payload = {'model': cfg.model, 'instructions': system, 'input': user, 'max_output_tokens': max_tokens, 'store': False}
        if image_data:
            payload['input'] = [{'role': 'user', 'content': [{'type': 'input_text', 'text': user}] + [
                {'type': 'input_image', 'image_url': f'data:{mime};base64,{encoded}'}
                for mime, encoded in image_data]}]
        if cfg.json_mode != 'prompt_json':
            payload['text'] = {'format': fmt if cfg.json_mode == 'json_schema' else {'type': 'json_object'}}
    elif cfg.provider == 'gemini':
        url = base + '/models/' + urllib.parse.quote(cfg.model.removeprefix('models/'), safe='') + ':generateContent'
        payload = {'systemInstruction': {'parts': [{'text': system}]}, 'contents': [{'role': 'user', 'parts': [{'text': user}]}], 'generationConfig': {'maxOutputTokens': max_tokens}}
        if image_data:
            payload['contents'][0]['parts'].extend(
                {'inlineData': {'mimeType': mime, 'data': encoded}} for mime, encoded in image_data)
        if cfg.json_mode != 'prompt_json':
            payload['generationConfig']['responseMimeType'] = 'application/json'
        if cfg.json_mode == 'json_schema':
            payload['generationConfig']['responseJsonSchema'] = schema
        if key:
            headers['x-goog-api-key'] = key
    else:
        url = base + '/messages'
        payload = {'model': cfg.model, 'system': system, 'messages': [{'role': 'user', 'content': user}], 'max_tokens': max_tokens}
        if image_data:
            payload['messages'][0]['content'] = [{'type': 'text', 'text': user}] + [
                {'type': 'image', 'source': {'type': 'base64', 'media_type': mime, 'data': encoded}}
                for mime, encoded in image_data]
        if cfg.json_mode == 'json_object':
            raise ValueError('Anthropic requires json_schema or explicitly selected prompt_json mode')
        if cfg.json_mode == 'json_schema':
            payload['output_config'] = {'format': {'type': 'json_schema', 'schema': schema}}
        headers['anthropic-version'] = '2023-06-01'
        if key:
            headers['x-api-key'] = key
    if key and cfg.provider in ('chat_completions', 'responses'):
        headers['Authorization'] = 'Bearer ' + key
    return url, payload, headers


def parse_response(provider, result):
    try:
        usage = result.get('usage', {})
        if provider == 'chat_completions':
            choice = result['choices'][0]
            if choice.get('finish_reason') != 'stop' or choice['message'].get('refusal'):
                raise ValueError('Provider refused or did not complete its response')
            content = choice['message']['content']
        elif provider == 'responses':
            if result.get('status') != 'completed' or result.get('error'):
                raise ValueError('Provider response is incomplete or failed')
            blocks = [b for item in result['output'] if item.get('type') == 'message' for b in item.get('content', [])]
            if any(b.get('type') == 'refusal' for b in blocks):
                raise ValueError('Provider refused the response')
            content = ''.join(b['text'] for b in blocks if b.get('type') == 'output_text')
        elif provider == 'gemini':
            candidate = result['candidates'][0]
            block = result.get('promptFeedback', {}).get('blockReason')
            reason = candidate.get('finishReason')
            if block or reason != 'STOP':
                raise ValueError(f'Provider blocked or truncated the response ({block or reason or "unknown"})')
            content = ''.join(p.get('text', '') for p in candidate['content']['parts'] if not p.get('thought'))
            usage = result.get('usageMetadata', {})
            usage = {'total_tokens': usage.get('totalTokenCount', 0), 'input_tokens': usage.get('promptTokenCount', 0), 'output_tokens': usage.get('candidatesTokenCount', 0)}
        else:
            if result.get('stop_reason') != 'end_turn' or any(b.get('type') == 'refusal' for b in result['content']):
                raise ValueError('Provider refused or truncated the response')
            content = ''.join(b['text'] for b in result['content'] if b.get('type') == 'text')
        if 'total_tokens' not in usage:
            usage = {**usage, 'total_tokens': usage.get('input_tokens', 0) + usage.get('output_tokens', 0)}
        output = json.loads(content)
        if not isinstance(output, dict):
            raise ValueError('Provider must return a JSON object')
        return output, usage
    except (KeyError, IndexError, TypeError, AttributeError, json.JSONDecodeError):
        raise ValueError('Provider returned invalid JSON or an invalid response envelope') from None


class ModelClient:
    def __init__(self, config, cancel, on_usage, *, transport=bounded_http, on_event=None):
        self.config, self.cancel, self.on_usage, self.transport = config, cancel, on_usage, transport
        self.calls = 0
        self.lock = threading.Lock()
        self.deadline = time.monotonic() + config['wall_timeout']
        self.min_interval = float(config.get('min_call_interval_s', 0) or 0)
        self.next_slot_at = 0.0
        self.on_event = on_event or (lambda _: None)

    def _wait_pacing_slot(self):
        if self.min_interval <= 0:
            return
        with self.lock:
            now = time.monotonic()
            slot = max(now, self.next_slot_at)
            if slot >= self.deadline:
                raise DeadlineExceeded('Pacing delay would exceed run model deadline')
            self.next_slot_at = slot + self.min_interval
            delay = max(0.0, slot - now)
        if delay > 0:
            if self.cancel.wait(delay):
                raise Cancelled()
            if time.monotonic() >= self.deadline:
                raise DeadlineExceeded('Run model deadline exceeded')

    def call(self, role, task, data, schema=None):
        cfg = RoleConfig.model_validate(self.config['roles'][role])
        models = [cfg.model]
        if cfg.fallback_model and cfg.fallback_model != cfg.model:
            models.append(cfg.fallback_model)
        for model_index, model_name in enumerate(models):
            if model_index:
                self.on_event({'type': 'model_failover', 'role': role, 'model': model_name})
            selected = cfg.model_copy(update={'model': model_name})
            for attempt in range(self.config['max_retries'] + 1):
                try:
                    return self._attempt(role, task, data, schema, selected, attempt, model_index < len(models) - 1)
                except _TryFallback:
                    break
                except _Retry:
                    continue
        raise ValueError('Provider did not produce a response')

    def _attempt(self, role, task, data, schema, cfg, attempt, has_fallback):
        from core import SYSTEM
        if self.cancel.is_set():
            raise Cancelled()
        if time.monotonic() >= self.deadline:
            raise DeadlineExceeded('Run model deadline exceeded')
        with self.lock:
            if self.calls >= self.config['max_calls']:
                raise ValueError('Model call budget exhausted')
            self.calls += 1
        self._wait_pacing_slot()
        url, payload, headers = request_payload(cfg, SYSTEM, task, data, self.config['max_tokens'], schema)
        try:
            result = self.transport(url, payload, headers, self.config['timeout'], self.deadline, self.cancel)
            if self.cancel.is_set():
                raise Cancelled()
            if time.monotonic() >= self.deadline:
                raise DeadlineExceeded('Run model deadline exceeded')
            output, usage = parse_response(cfg.provider, result)
            self.on_usage(role, usage)
            if cfg.json_mode == 'json_schema':
                output = decode_wire(output, schema)
            return output
        except ProviderHTTPError as error:
            retryable = error.status in (429, 500, 502, 503, 504)
            if retryable and attempt >= self.config['max_retries'] and has_fallback:
                raise _TryFallback() from None
            if not retryable or attempt >= self.config['max_retries']:
                raise ValueError(f'{role} provider returned HTTP {error.status}; retry limit reached or non-retryable response') from None
            wait = max(error.retry_after, min(2 ** attempt, 8))
            if time.monotonic() + wait >= self.deadline:
                raise DeadlineExceeded('Retry would exceed the run deadline') from None
            if self.cancel.wait(wait):
                raise Cancelled()
            raise _Retry() from None

class _TryFallback(Exception):
    pass


class _Retry(Exception):
    pass
