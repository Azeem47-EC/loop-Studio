"""Bounded, deterministic intake for chip-first requests."""
from __future__ import annotations

import re
from typing import Any

PRIORITIES = ("area", "speed", "power")


def normalize_priorities(raw: Any) -> dict[str, int]:
    if raw is None:
        return {name: 50 for name in PRIORITIES}
    if not isinstance(raw, dict) or set(raw) != set(PRIORITIES):
        raise ValueError("Design priorities must contain area, speed and power")
    for name in PRIORITIES:
        value = raw[name]
        if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= 100:
            raise ValueError(f"{name} priority must be an integer from 0 to 100")
    return {name: raw[name] for name in PRIORITIES}


def parse_eco_report(text: str) -> dict[str, Any]:
    """Extract path hints without treating a report as a verified contract."""
    start = re.search(r"(?im)^\s*Startpoint\s*:\s*([^\r\n]{1,160})", text)
    end = re.search(r"(?im)^\s*Endpoint\s*:\s*([^\r\n]{1,160})", text)
    slacks = []
    for match in re.finditer(r"(?im)^\s*slack\s*(?:\([^\r\n)]*\))?\s*[:=]?\s*([+-]?\d+(?:\.\d+)?)\s*(ns|ps)?\b", text):
        value = float(match[1])
        unit = (match[2] or "ns").lower()
        slacks.append(value / 1000 if unit == "ps" else value)
    overflow = re.search(r"(?im)^\s*(?:total\s+)?overflow\s*[:=]?\s*([0-9]+(?:\.[0-9]+)?)", text)
    return {
        "startpoint": start[1].strip() if start else None,
        "endpoint": end[1].strip() if end else None,
        "worst_slack_ns": min(slacks) if slacks else None,
        "reported_overflow": float(overflow[1]) if overflow else None,
        "note": "Report hints are untrusted input; inspect the full source and rerun EDA on generated changes.",
    }


def inferred_prompt(references: list[dict], priorities: dict[str, int]) -> str:
    names = [item["name"] for item in references]
    if not names:
        raise ValueError("Enter a design request or attach a sketch, ECO report, SPICE netlist or RTL file")
    file_summary = ", ".join(names[:8])
    return ("Analyze the attached hardware input(s): " + file_summary + ". "
            "Propose and implement a circuit or ECO candidate based only on information actually present. "
            "State missing electrical, functional or integration constraints; do not invent a verified target. "
            f"Optimization priorities (0-100 guidance, not hard limits): area={priorities['area']}, "
            f"speed={priorities['speed']}, power={priorities['power']}.")
