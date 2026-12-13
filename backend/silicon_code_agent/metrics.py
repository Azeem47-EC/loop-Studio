"""Diagnostic PPA extraction; values never grant acceptance."""
from __future__ import annotations

import json
import math
from pathlib import Path
import re


EMPTY_METRICS = {"area_um2": None, "delay_ps": None, "power_uw": None, "slack_ps": None}


def _number(pattern: str, text: str) -> float | None:
    match = re.search(pattern, text, flags=re.I | re.M)
    if not match:
        return None
    value = float(match[1])
    return value if math.isfinite(value) else None


def update_diagnostic_metrics(previous: dict, work: Path, tool: str, result: dict) -> dict:
    metrics = {**EMPTY_METRICS, **previous}
    if result.get("status") not in ("passed", "measured"):
        return metrics
    if tool == "run_klayout":
        geometry = work / "candidate" / "design_geom.json"
        if geometry.is_file() and geometry.stat().st_size <= 1_000_000:
            try:
                data = json.loads(geometry.read_text())
                width, height = float(data["width"]), float(data["height"])
                if all(math.isfinite(v) and 0 < v < 100_000 for v in (width, height)):
                    metrics["area_um2"] = round(width * height, 4)
            except (OSError, ValueError, TypeError, KeyError, json.JSONDecodeError):
                pass
    if tool == "optimize_sizing" and result.get("target_metric") in ("tpd_avg", "delay_s") and result.get("best_value") is not None:
        value = float(result["best_value"])
        if math.isfinite(value) and value >= 0:
            metrics["delay_ps"] = round(value * 1e12, 4)
    if tool in ("run_ngspice", "run_sim_or_pnr") and result.get("engine", "ngspice") == "ngspice":
        path = work / "evidence" / "agent_ngspice.log"
        text = path.read_text(errors="replace")[-100_000:] if path.is_file() else ""
        delay = _number(r"^\s*(?:tpd_avg|delay_s)\s*=\s*([+-]?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?)\b", text)
        power = _number(r"^\s*(?:power_avg|avg_power_w)\s*=\s*([+-]?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?)\b", text)
        if delay is not None and delay >= 0:
            metrics["delay_ps"] = round(delay * 1e12, 4)
        if power is not None and power >= 0:
            metrics["power_uw"] = round(power * 1e6, 4)
    if tool == "run_sim_or_pnr" and result.get("engine") == "openroad":
        path = work / "evidence" / "agent_openroad.log"
        text = path.read_text(errors="replace")[-100_000:] if path.is_file() else ""
        match = re.search(r"(?im)^\s*(?:worst\s+slack(?:\s+max)?|slack)\s*[:=]?\s*([+-]?\d+(?:\.\d+)?)\s*(ns|ps)\b", text)
        if match:
            value = float(match[1]) * (1000 if match[2].lower() == "ns" else 1)
            if math.isfinite(value):
                metrics["slack_ps"] = round(value, 4)
    return metrics
