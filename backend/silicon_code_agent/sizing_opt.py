"""Bounded width sweep using the application's isolated ngspice runner."""
from __future__ import annotations

import math
import re

WIDTH = re.compile(r"(?i)(\bW\s*=\s*)(\d+(?:\.\d+)?)([uUmMnNpP]?)(?=\s|$)")
SCALES = (0.8, 1.0, 1.25, 1.5, 2.0, 2.5, 3.0)


def optimize_width_scale(workspace, *, tb_name: str, spice_file: str,
                         target_metric: str, target_max_s: float) -> dict:
    if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]{0,63}", target_metric):
        raise ValueError("Invalid measurement name")
    if not math.isfinite(target_max_s) or target_max_s <= 0:
        raise ValueError("Target must be a positive finite number")
    spice = workspace._path("candidate", spice_file)
    testbench = workspace._path("candidate", tb_name)
    if spice.suffix not in (".spice", ".cir") or testbench.suffix != ".cir" or not spice.is_file() or not testbench.is_file():
        raise ValueError("Write a SPICE netlist and .cir testbench first")
    original = spice.read_text()
    if not WIDTH.search(original):
        raise ValueError("No numeric W= transistor widths were found")
    trials = []
    best_scale, best_value = None, None
    try:
        for scale in SCALES:
            if workspace.cancel.is_set():
                raise InterruptedError("Sizing cancelled")
            scaled = WIDTH.sub(lambda m: f"{m[1]}{float(m[2])*scale:.6g}{m[3]}", original)
            spice.write_text(scaled)
            result = workspace.run_sim_or_pnr(engine="ngspice", script=tb_name)
            log = workspace.evidence / "agent_ngspice.log"
            output = log.read_text(errors="replace") if log.is_file() else ""
            match = re.search(rf"(?im)^\s*{re.escape(target_metric)}\s*=\s*([+-]?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?)", output)
            value = float(match[1]) if match else None
            valid = result["status"] == "passed" and value is not None and math.isfinite(value) and value >= 0
            trials.append({"scale": scale, "value": value, "tool_status": result["status"], "measurement_valid": valid})
            if valid and (best_value is None or value < best_value):
                best_scale, best_value = scale, value
    finally:
        spice.write_text(original if best_scale is None else WIDTH.sub(
            lambda m: f"{m[1]}{float(m[2])*best_scale:.6g}{m[3]}", original))
    return {"status": "measured" if best_value is not None else "failed", "best_scale": best_scale,
            "best_value": best_value, "target_metric": target_metric, "target_max_s": target_max_s,
            "meets_target": best_value is not None and best_value <= target_max_s,
            "trials": trials, "note": "Diagnostic model-written testbench; independent acceptance is still required"}
