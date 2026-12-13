from __future__ import annotations

import re
from pathlib import Path
from typing import Any

try:  # package import (backend_v2.sizing_opt)
    from .eda_sandbox import DockerEDASandbox
except ImportError:  # direct script/CLI import
    from eda_sandbox import DockerEDASandbox


W_PATTERN = re.compile(r"(\b[Ww]\s*=\s*)(\d+(?:\.\d+)?)([a-zA-Z]?)")


def _render_widths(text: str, matches: list[re.Match[str]], scales: list[float]) -> str:
    pieces: list[str] = []
    last = 0
    for match, scale in zip(matches, scales):
        pieces.append(text[last : match.start()])
        pieces.append(f"{match.group(1)}{float(match.group(2)) * scale:.5g}{match.group(3)}")
        last = match.end()
    pieces.append(text[last:])
    return "".join(pieces)


def _measurement(result: dict[str, Any], metric: str) -> float | None:
    value = (result.get("measurements") or {}).get(metric)
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else None


def _feasible(result: dict[str, Any], target_area: float | None, target_power: float | None) -> bool:
    measurements = result.get("measurements") or {}
    if target_area is not None:
        area = measurements.get("area_um2", measurements.get("area"))
        if isinstance(area, (int, float)) and area > target_area:
            return False
    if target_power is not None:
        power = measurements.get("power", measurements.get("power_w"))
        if isinstance(power, (int, float)) and power > target_power:
            return False
    return True


def _score(result: dict[str, Any], metric: str, target_max: float, targets: dict[str, int] | None) -> float:
    value = _measurement(result, metric)
    if value is None:
        return float("inf")
    weights = targets or {}
    speed_weight = max(1, int(weights.get("speed", 50))) / 50.0
    area_weight = max(0, int(weights.get("area", 50))) / 100.0
    power_weight = max(0, int(weights.get("power", 50))) / 100.0
    measurements = result.get("measurements") or {}
    penalty = 0.0
    if value > target_max:
        penalty += 1000.0 * (value - target_max) / max(target_max, 1e-18)
    area = measurements.get("area_um2", measurements.get("area"))
    if isinstance(area, (int, float)):
        penalty += area_weight * float(area)
    power = measurements.get("power", measurements.get("power_w"))
    if isinstance(power, (int, float)):
        penalty += power_weight * float(power) * 1e3
    return value / max(speed_weight, 0.1) + penalty


def optimize_device_widths(
    sandbox: DockerEDASandbox,
    work_dir: Path,
    tb_name: str,
    spice_file: str,
    target_metric: str = "tpd_avg",
    target_max_s: float = 120e-12,
    target_area: float | None = None,
    target_power: float | None = None,
    weights: dict[str, int] | None = None,
    max_evals: int = 18,
    candidates: tuple[float, ...] = (0.7, 1.0, 1.4, 2.0),
) -> dict[str, Any]:
    """Coordinate-descent per-transistor width solver driven by local ngspice calls."""
    work_dir = Path(work_dir)
    spice_path = work_dir / spice_file
    if not spice_path.is_file():
        return {"ok": False, "error": f"SPICE file not found: {spice_file}", "trials": []}
    original = spice_path.read_text(encoding="utf-8")
    matches = list(W_PATTERN.finditer(original))
    if not matches:
        return {"ok": False, "error": "No W= widths found in the SPICE file", "trials": []}

    if target_area is not None:
        target_area = float(target_area)
    if target_power is not None:
        target_power = float(target_power)

    scales = [1.0] * len(matches)
    trials: list[dict[str, Any]] = []
    evaluations = 0
    best_result: dict[str, Any] = {}
    best_score = float("inf")
    best_text = original
    best_scales = list(scales)

    def evaluate(test_scales: list[float]) -> dict[str, Any] | None:
        nonlocal evaluations
        if evaluations >= max_evals:
            return None
        spice_path.write_text(_render_widths(original, matches, test_scales), encoding="utf-8")
        result = sandbox.run_ngspice(work_dir, tb_name)
        evaluations += 1
        trials.append(
            {
                "scales": [round(value, 4) for value in test_scales],
                "value": _measurement(result, target_metric),
                "ok": bool(result.get("ok")),
                "measurements": result.get("measurements") or {},
            }
        )
        return result

    baseline = evaluate(scales)
    if baseline is not None and baseline.get("ok"):
        value = _measurement(baseline, target_metric)
        best_score = _score(baseline, target_metric, target_max_s, weights)
        best_result = baseline
        best_text = _render_widths(original, matches, scales)
        if value is not None and value <= target_max_s and _feasible(baseline, target_area, target_power):
            spice_path.write_text(best_text, encoding="utf-8")
            return {
                "ok": True,
                "best_scale": 1.0,
                "best_value": value,
                "target_met": True,
                "target_metric": target_metric,
                "device_scales": [1.0] * len(matches),
                "trials": trials,
                "evaluations": evaluations,
            }

    for index in range(len(matches)):
        if evaluations >= max_evals:
            break
        local_best_scale = scales[index]
        local_best_score = best_score
        local_best_result = best_result
        local_best_text = best_text
        for factor in candidates:
            test_scales = list(scales)
            test_scales[index] = max(0.1, min(10.0, scales[index] * factor))
            result = evaluate(test_scales)
            if result is None:
                break
            if not result.get("ok") or _measurement(result, target_metric) is None:
                continue
            score = _score(result, target_metric, target_max_s, weights)
            if score < local_best_score:
                local_best_scale = test_scales[index]
                local_best_score = score
                local_best_result = result
                local_best_text = _render_widths(original, matches, test_scales)
            value = _measurement(result, target_metric)
            if (
                value is not None
                and value <= target_max_s
                and _feasible(result, target_area, target_power)
                and score <= local_best_score + 1e-18
            ):
                scales = test_scales
                best_result = result
                best_score = score
                best_text = local_best_text
                break
        if local_best_score < best_score:
            scales[index] = local_best_scale
            best_score = local_best_score
            best_result = local_best_result
            best_text = local_best_text

    spice_path.write_text(best_text, encoding="utf-8")
    best_value = _measurement(best_result, target_metric) if best_result else None
    target_met = bool(best_value is not None and best_value <= target_max_s and _feasible(best_result, target_area, target_power))
    average_scale = sum(scales) / len(scales)
    return {
        "ok": bool(best_result.get("ok")) and (target_met or best_value is not None),
        "best_scale": round(average_scale, 4),
        "best_value": best_value,
        "target_met": target_met,
        "target_metric": target_metric,
        "device_scales": [round(value, 4) for value in scales],
        "trials": trials,
        "evaluations": evaluations,
    }


def optimize_width_scale(
    sandbox: DockerEDASandbox,
    work_dir: Path,
    tb_name: str,
    spice_file: str,
    target_metric: str = "tpd_avg",
    target_max_s: float = 120e-12,
    scales: tuple[float, ...] = (0.8, 1.0, 1.25, 1.5, 2.0, 2.5, 3.0),
) -> dict[str, Any]:
    """Legacy global width-scale sweep retained for compatibility and simple cells."""
    spice_path = work_dir / spice_file
    original = spice_path.read_text(encoding="utf-8")
    best: dict[str, Any] = {"ok": False, "best_scale": 1.0, "best_value": None, "trials": []}

    def scale_w(text: str, factor: float) -> str:
        def repl(match: re.Match[str]) -> str:
            val = float(match.group(2))
            return f"{match.group(1)}{val * factor:.4g}{match.group(3)}"

        return re.sub(r"(\b[Ww]\s*=\s*)(\d+(?:\.\d+)?)([uU]?)", repl, text)

    for sc in scales:
        spice_path.write_text(scale_w(original, sc), encoding="utf-8")
        res = sandbox.run_ngspice(work_dir, tb_name)
        val = res.get("measurements", {}).get(target_metric)
        best["trials"].append({"scale": sc, "value": val, "ok": res["ok"]})
        if val is not None and (best["best_value"] is None or val < best["best_value"]):
            best["best_value"] = val
            best["best_scale"] = sc
            if val <= target_max_s:
                best["ok"] = True
                best["target_met"] = True
                return best

    spice_path.write_text(scale_w(original, best["best_scale"]), encoding="utf-8")
    return best
