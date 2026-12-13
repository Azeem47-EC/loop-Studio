from __future__ import annotations

import json
import hashlib
import itertools
import sys
import time
from pathlib import Path
from typing import Any, Callable

try:  # package import (backend_v2.code_agent)
    from .eda_sandbox import DockerEDASandbox
    from .failure_memory import FailureMemory
    from .llm_client import ModelConfig, ResilientLLMClient, extract_json_lenient
    from .silicon_dsl import load_rules, render_png_preview, render_svg_preview
    from .sizing_opt import optimize_device_widths
except ImportError:  # direct script/CLI import
    from eda_sandbox import DockerEDASandbox
    from failure_memory import FailureMemory
    from llm_client import ModelConfig, ResilientLLMClient, extract_json_lenient
    from silicon_dsl import load_rules, render_png_preview, render_svg_preview
    from sizing_opt import optimize_device_widths


SYSTEM_PROMPT = """You are Loop Studio's autonomous Silicon Code-Agent.
You design ANY requested circuit (fractional standard cells, sequential/innovative cells,
combinational or sequential Yosys+OpenROAD macros, ECO fixes, or arbitrary custom CMOS
transistor circuits) by writing real files and verifying them in Docker EDA tools.

You have NO cell whitelist and MUST NEVER fall back to static PDK library cells.
For layouts, import `SiliconCell` and `load_rules` inside `layout.py`:
  from silicon_dsl import SiliconCell, load_rules
  cell = SiliconCell("my_cell", rules=load_rules("sky130A"))
  cell.place_pmos(gate_net="A", source_net="VDD", drain_net="Y", width_um=1.0, fingers=2)
  cell.place_nmos(gate_net="A", source_net="VSS", drain_net="Y", width_um=0.65, fingers=1)
  cell.route_net("Y", layer="li1")
  cell.pin("Y", near="VDD")
  cell.add_taps()
  cell.export_klayout("/work")
Prefer the high-level helpers place_pmos, place_nmos, share_diffusion, route_net, pin,
add_taps and export_spice. They compile symbolic topology into DRC-aware polygons.

Always respond with ONE JSON object containing:
{
  "thought": "brief engineering decision",
  "action": "write_files" | "read_file" | "run_klayout" | "run_magic_lvs" | "run_ngspice" | "optimize_sizing" | "run_yosys_openroad" | "finish",
  "args": { ... }
}

Action args:
- write_files: {"files": {"circuit.spice": "...", "layout.py": "...", "tb.spice": "..."}}
- read_file: {"name": "layout.py"} (read a file you previously wrote)
- run_klayout: {"script": "layout.py"}
- run_magic_lvs: {"cell_name": "my_cell", "golden_spice": "circuit.spice"}
- run_ngspice: {"tb_name": "tb.spice"}
- optimize_sizing: {"tb_name": "tb.spice", "spice_file": "circuit.spice", "target_metric": "tpd_avg", "target_max_s": 1.2e-10}
- run_yosys_openroad: {"top_module": "my_macro", "verilog_file": "design.v"}
- finish: {"status": "verified" | "verification_failed", "summary": "...", "fix_lesson": {"tool": "...", "rule_key": "...", "error_summary": "...", "fix_summary": "...", "code_patch": "..."}}

Only call finish with status="verified" when real Docker tool evidence passed (DRC=0 & LVS match for cells, or clean OpenROAD P&R for macros).
After every generated GDS, the harness runs Magic DRC and Netgen LVS automatically. Repair failures and rerun KLayout until the current layout passes. If tools are disabled, write the best files and finish unverified.
"""

WRITE_SUFFIXES = {".py", ".spice", ".cir", ".v", ".sv", ".tcl", ".sdc", ".json"}
TOOL_ACTIONS = {"run_klayout", "run_magic_lvs", "run_ngspice", "optimize_sizing", "run_yosys_openroad"}


def _physical_fingerprint(work_dir: Path, gds_name: str, golden_spice: str) -> str | None:
    paths = [work_dir / gds_name, work_dir / golden_spice, work_dir / "layout.py"]
    if not all(path.is_file() for path in paths):
        return None
    digest = hashlib.sha256()
    for path in paths:
        digest.update(path.name.encode())
        digest.update(path.read_bytes())
    return digest.hexdigest()


def _targets_text(targets: dict[str, Any] | None) -> str:
    values = targets or {"area": 50, "speed": 50, "power": 50}
    return (
        "Design priorities (0-100 weights): "
        f"area={values.get('area', 50)}, speed={values.get('speed', 50)}, power={values.get('power', 50)}. "
        "Higher speed means minimise delay/slack; higher area means minimise cell area; "
        "higher power means minimise power. Preserve all three in topology and sizing decisions."
    )


def _rule_key(action: str, result: dict[str, Any]) -> str:
    violations = result.get("drc_violations")
    if isinstance(violations, list) and violations:
        rule = violations[0].get("rule") if isinstance(violations[0], dict) else None
        if rule:
            return str(rule)[:120]
    for key in ("rule", "error", "stderr", "summary"):
        value = result.get(key)
        if isinstance(value, str) and value.strip():
            return f"{action}: {value.strip()[:100]}"
    return f"{action}: tool failure"


def _snapshot_code(work_dir: Path) -> str:
    chunks: list[str] = []
    for path in sorted(work_dir.iterdir()):
        if not path.is_file() or path.suffix.lower() not in WRITE_SUFFIXES or path.stat().st_size > 50_000:
            continue
        try:
            chunks.append(f"--- {path.name} ---\n{path.read_text(encoding='utf-8', errors='replace')[:6000]}")
        except OSError:
            continue
    return "\n\n".join(chunks)[:12_000]


def _result_details(action: str, result: dict[str, Any]) -> dict[str, Any]:
    details: dict[str, Any] = {"ok": bool(result.get("ok"))}
    for key in ("drc_count", "lvs_match", "measurements"):
        if key in result:
            details[key] = result[key]
    if action == "optimize_sizing":
        for key in ("best_scale", "best_value", "target_met", "target_metric", "device_scales"):
            if key in result:
                details[key] = result[key]
    if result.get("error"):
        details["error"] = result["error"]
    return details


def run_silicon_agent(
    user_prompt: str,
    run_dir: str | Path,
    model_cfg: ModelConfig | None = None,
    pdk_name: str = "sky130A",
    docker_image: str = "ghcr.io/zesun33/asic:configured",
    image_paths: list[str] | None = None,
    eco_report_path: str | None = None,
    eco_analysis: dict[str, Any] | None = None,
    design_targets: dict[str, Any] | None = None,
    max_steps: int | None = 16,
    max_calls: int | None = 24,
    wall_timeout: float | None = 900.0,
    run_tools: bool = True,
    on_event: Callable[[dict[str, Any]], None] | None = None,
    is_cancelled: Callable[[], bool] | None = None,
    memory_db_path: str | Path | None = None,
) -> dict[str, Any]:
    emit = on_event or (lambda ev: print(json.dumps(ev), flush=True))
    cancelled = is_cancelled or (lambda: False)

    work_dir = Path(run_dir)
    work_dir.mkdir(parents=True, exist_ok=True)
    deadline = None if wall_timeout is None else time.monotonic() + max(5.0, float(wall_timeout))
    memory = FailureMemory(memory_db_path or (work_dir.parent / "failure_memory.db"))
    sandbox = DockerEDASandbox(image=docker_image, pdk_name=pdk_name)
    llm = ResilientLLMClient(
        model_cfg or ModelConfig(), on_event=emit, is_cancelled=cancelled, max_calls=max_calls
    )

    full_prompt = f"Target PDK: {pdk_name}\n{_targets_text(design_targets)}\n\nUser Request:\n{user_prompt}"
    if eco_analysis:
        full_prompt += "\n\nStructured Auto-ECO analysis:\n```json\n" + json.dumps(eco_analysis, indent=2)[:6000] + "\n```"
    elif eco_report_path and Path(eco_report_path).exists():
        eco_excerpt = Path(eco_report_path).read_text(encoding="utf-8", errors="replace")[:3000]
        full_prompt += f"\n\nAttached OpenROAD ECO / Timing Report:\n```\n{eco_excerpt}\n```"

    messages: list[dict[str, Any]] = [{"role": "user", "content": full_prompt}]
    evidence: dict[str, Any] = {"steps": [], "status": "verification_failed"}
    last_failure: dict[str, Any] | None = None
    auto_recorded = False
    written: dict[str, str] = {}
    step_limit = None if max_steps is None else max(1, int(max_steps))
    if max_calls is not None:
        step_limit = min(step_limit, int(max_calls)) if step_limit is not None else int(max_calls)
    passed_fingerprint: str | None = None
    checked_gds: str | None = None
    golden_spice = "circuit.spice"

    for step in itertools.count(1):
        if step_limit is not None and step > step_limit:
            evidence["summary"] = f"Agent step budget exhausted ({step_limit} steps)."
            break
        if cancelled():
            evidence["status"] = "cancelled"
            evidence["summary"] = "Run cancelled by user."
            break
        if deadline is not None and time.monotonic() >= deadline:
            evidence["status"] = "verification_failed"
            evidence["summary"] = f"Wall-clock budget of {wall_timeout}s exhausted before step {step}."
            emit({"type": "finished", "status": evidence["status"], "summary": evidence["summary"]})
            break

        emit({"type": "step_start", "step": step, "max_steps": step_limit})
        try:
            raw = llm.chat(SYSTEM_PROMPT, messages, image_paths=image_paths if step == 1 else None)
        except InterruptedError:
            evidence["status"] = "cancelled"
            evidence["summary"] = "Run cancelled by user."
            break
        except Exception as exc:
            evidence["status"] = "verification_failed"
            evidence["summary"] = f"Model call failed: {exc}"
            emit({"type": "finished", "status": evidence["status"], "summary": evidence["summary"]})
            break

        cmd = extract_json_lenient(raw)
        action = str(cmd.get("action", ""))
        args = cmd.get("args") if isinstance(cmd.get("args"), dict) else {}
        emit({"type": "agent_action", "step": step, "thought": cmd.get("thought", ""), "action": action})
        messages.append({"role": "assistant", "content": raw})

        result: dict[str, Any] = {}
        if action == "write_files":
            files = args.get("files") if isinstance(args.get("files"), dict) else {}
            completed: list[str] = []
            for fname, content in files.items():
                safe_name = Path(str(fname)).name
                if not safe_name:
                    continue
                (work_dir / safe_name).write_text(str(content), encoding="utf-8")
                written[safe_name] = str(content)
                completed.append(safe_name)
            if any(name == "layout.py" or name.endswith((".spice", ".cir")) for name in completed):
                passed_fingerprint = None
                checked_gds = None
            result = {"ok": bool(completed), "written": completed}

        elif action == "read_file":
            safe_name = Path(str(args.get("name") or args.get("path") or "")).name
            target = work_dir / safe_name
            if not safe_name or not target.is_file():
                result = {"ok": False, "error": f"File not found: {safe_name or '(empty)'}"}
            else:
                text = target.read_text(encoding="utf-8", errors="replace")
                result = {"ok": True, "name": safe_name, "content": text[:12000], "truncated": len(text) > 12000}

        elif action in TOOL_ACTIONS and not run_tools:
            result = {"ok": False, "error": "EDA tool execution is disabled in settings; write files or finish unverified."}

        elif action == "run_klayout":
            passed_fingerprint = None
            checked_gds = None
            before = {p.name: p.stat().st_mtime_ns for p in work_dir.glob("*.gds")}
            result = sandbox.run_klayout(work_dir, str(args.get("script", "layout.py")))
            generated = [name for name in result.get("gds_files", []) if (work_dir / name).is_file() and (name not in before or (work_dir / name).stat().st_mtime_ns != before[name])]
            if result.get("ok") and generated:
                checked_gds = generated[0]
                golden_spice = Path(str(args.get("golden_spice", "circuit.spice"))).name
                check = sandbox.run_magic_drc_lvs(work_dir, Path(checked_gds).stem, golden_spice)
                check["gds_file"] = checked_gds
                check["golden_spice"] = golden_spice
                check["fingerprint"] = _physical_fingerprint(work_dir, checked_gds, golden_spice)
                result["physical_check"] = check
                result["ok"] = bool(check.get("ok"))
                if check.get("ok") and check.get("drc_count") == 0 and check.get("lvs_match"):
                    passed_fingerprint = check["fingerprint"]
                emit({"type": "tool_result", "step": step, "action": "run_magic_lvs", **_result_details("run_magic_lvs", check)})
            elif result.get("ok"):
                result["ok"] = False
                result["error"] = "KLayout did not generate a fresh GDS file."
            for gf in work_dir.glob("*_geom.json"):
                svg = render_svg_preview(gf, work_dir / f"preview_step_{step}.svg")
                png = render_png_preview(gf, work_dir / f"preview_step_{step}.png")
                result["svg_preview"] = svg
                result["png_preview"] = png
                emit({"type": "layout_preview", "step": step, "svg": svg})

        elif action == "run_magic_lvs":
            if not checked_gds:
                result = {"ok": False, "error": "Generate a fresh GDS with run_klayout before checking LVS."}
            else:
                result = sandbox.run_magic_drc_lvs(
                    work_dir,
                    Path(checked_gds).stem,
                    Path(str(args.get("golden_spice", "circuit.spice"))).name,
                )
            gds_name = checked_gds or ""
            result["gds_file"] = gds_name
            result["golden_spice"] = str(args.get("golden_spice", "circuit.spice"))
            result["fingerprint"] = _physical_fingerprint(work_dir, gds_name, result["golden_spice"])
            if result.get("ok") and result.get("drc_count") == 0 and result.get("lvs_match"):
                passed_fingerprint = result["fingerprint"]
                checked_gds = gds_name
                golden_spice = result["golden_spice"]
            else:
                passed_fingerprint = None
            for gf in work_dir.glob("*_geom.json"):
                svg = render_svg_preview(
                    gf, work_dir / f"preview_drc_step_{step}.svg", result.get("drc_violations")
                )
                png = render_png_preview(
                    gf, work_dir / f"preview_drc_step_{step}.png", result.get("drc_violations")
                )
                result["svg_preview"] = svg
                result["png_preview"] = png
                emit(
                    {
                        "type": "layout_preview",
                        "step": step,
                        "svg": svg,
                        "drc_count": result.get("drc_count"),
                    }
                )

        elif action == "run_ngspice":
            result = sandbox.run_ngspice(work_dir, str(args.get("tb_name", "tb.spice")))

        elif action == "optimize_sizing":
            result = optimize_device_widths(
                sandbox,
                work_dir,
                str(args.get("tb_name", "tb.spice")),
                str(args.get("spice_file", "circuit.spice")),
                str(args.get("target_metric", "tpd_avg")),
                float(args.get("target_max_s", 1.2e-10)),
                target_area=args.get("target_area_um2"),
                target_power=args.get("target_power_w"),
                weights=design_targets,
            )

        elif action == "run_yosys_openroad":
            result = sandbox.run_yosys_openroad(
                work_dir,
                str(args.get("top_module", "top")),
                str(args.get("verilog_file", "design.v")),
            )

        elif action == "finish":
            if run_tools and (checked_gds or (work_dir / "layout.py").is_file()):
                current = _physical_fingerprint(work_dir, checked_gds, golden_spice) if checked_gds else None
                if not current or current != passed_fingerprint:
                    feedback = "Finish rejected: the current GDS has not passed automatic Magic DRC=0 and Netgen LVS. Repair the files, regenerate GDS with run_klayout, and use the deterministic result as feedback."
                    messages.append({"role": "user", "content": feedback})
                    emit({"type": "tool_result", "step": step, "action": "finish", "ok": False, "error": feedback})
                    continue
            lesson = args.get("fix_lesson")
            if isinstance(lesson, dict) and lesson.get("rule_key"):
                memory.record_fix(
                    pdk_name,
                    str(lesson.get("tool", "eda")),
                    str(lesson["rule_key"]),
                    str(lesson.get("error_summary", "")),
                    str(lesson.get("fix_summary", "")),
                    str(lesson.get("code_patch", "")),
                    str(lesson.get("bad_snippet", "")),
                )
            evidence["status"] = str(args.get("status", "verification_failed"))
            evidence["summary"] = str(args.get("summary", ""))
            emit({"type": "finished", "status": evidence["status"], "summary": evidence["summary"]})
            break

        else:
            result = {"ok": False, "error": f"Unknown action '{action}'. Use one of the documented JSON actions."}

        evidence["steps"].append({"step": len(evidence["steps"]) + 1, "action": action, "result": result})
        if action == "run_klayout" and isinstance(result.get("physical_check"), dict):
            evidence["steps"].append({"step": len(evidence["steps"]) + 1, "action": "run_magic_lvs", "result": result["physical_check"], "automatic": True})
        emit({"type": "tool_result", "step": step, "action": action, **_result_details(action, result)})

        if not result.get("ok"):
            last_failure = {
                "tool": action,
                "rule_key": _rule_key(action, result),
                "error_summary": json.dumps(result, sort_keys=True)[:1200],
                "bad_snippet": _snapshot_code(work_dir),
            }
        elif last_failure and not auto_recorded and (
            (action == "run_magic_lvs" and result.get("drc_count") == 0 and result.get("lvs_match"))
            or (action == "run_yosys_openroad" and result.get("ok"))
        ):
            memory.record_fix(
                pdk_name,
                str(last_failure["tool"]),
                str(last_failure["rule_key"]),
                str(last_failure["error_summary"]),
                f"Automatically verified by {action} after the agent repaired the design.",
                _snapshot_code(work_dir),
                str(last_failure.get("bad_snippet", "")),
            )
            auto_recorded = True
            emit({"type": "memory_saved", "step": step, "rule_key": last_failure["rule_key"]})

        feedback = f"Tool `{action}` result:\n```json\n{json.dumps(result, indent=2)[:3500]}\n```"
        if action == "run_klayout" and isinstance(result.get("physical_check"), dict):
            feedback += "\nAutomatic physical check ran after GDS generation. Repair DRC/LVS failures before finishing."
        if not result.get("ok"):
            past = memory.format_for_prompt(pdk_name, json.dumps(result))
            if past:
                feedback += f"\n\n{past}"
        messages.append({"role": "user", "content": feedback})

    evidence["engine"] = "code_agent_v2"
    evidence["budget"] = {
        "steps_used": len(evidence["steps"]),
        "step_limit": step_limit,
        "max_calls": max_calls,
        "wall_timeout_s": wall_timeout,
        "tools_enabled": run_tools,
    }
    (work_dir / "report.json").write_text(json.dumps(evidence, indent=2), encoding="utf-8")
    return evidence


if __name__ == "__main__":
    prompt = " ".join(sys.argv[1:]) or "Generate a 2.5x drive NAND2 standard cell on sky130A at 1.8V"
    run_silicon_agent(prompt, run_dir="runs/cli_latest")
