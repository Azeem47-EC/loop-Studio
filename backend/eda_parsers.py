"""Strict, structured parsers for Magic, Netgen, LEF, and SPICE artifacts."""
from __future__ import annotations

import re


MAGIC_ERROR_PATTERNS = (
    re.compile(r"^\s*(?:Tcl\s+error|Error\b|ERROR\b|Can't\b|couldn't\b|Unknown\b|Usage:)", re.M),
    re.compile(r"Cell\s+\S+\s+couldn't\s+be\s+read", re.I),
    re.compile(r"No\s+cell\s+selected", re.I),
)


def parse_spice_subckts(spice_text: str) -> dict[str, dict]:
    """Parse .subckt headers and device counts from a SPICE netlist."""
    # Join SPICE '+' continuation lines first.
    logical_lines: list[str] = []
    for raw in spice_text.splitlines():
        stripped = raw.strip()
        if not stripped or stripped.startswith("*"):
            continue
        if stripped.startswith("+") and logical_lines:
            logical_lines[-1] = logical_lines[-1] + " " + stripped[1:].strip()
        else:
            logical_lines.append(stripped)

    subckts: dict[str, dict] = {}
    current: str | None = None
    for line in logical_lines:
        m_sub = re.match(r"^\.subckt\s+([A-Za-z_][A-Za-z0-9_]*)\s*(.*)$", line, re.I)
        if m_sub:
            name = m_sub.group(1)
            tokens = m_sub.group(2).split()
            pins = [t for t in tokens if "=" not in t]
            subckts[name] = {"name": name, "pins": pins, "devices": 0, "device_models": []}
            current = name
            continue
        if re.match(r"^\.ends\b", line, re.I):
            current = None
            continue
        if current and re.match(r"^[mMxX]\S+\s", line):
            subckts[current]["devices"] += 1
            parts = [p for p in line.split() if "=" not in p]
            if len(parts) >= 2:
                subckts[current]["device_models"].append(parts[-1])
    return subckts


def parse_magic_drc(log_text: str, scale_um: float = 0.005) -> dict:
    """Strictly parse Magic Tcl output, DRC counts, and structured rule/bbox violations."""
    tcl_errors: list[str] = []
    for pat in MAGIC_ERROR_PATTERNS:
        for match in pat.finditer(log_text):
            line = log_text[match.start():log_text.find("\n", match.start()) if "\n" in log_text[match.start():] else len(log_text)]
            tcl_errors.append(line.strip())

    counts = re.findall(r"LOOP_DRC_COUNT=(\d+)", log_text)
    drc_count = int(counts[-1]) if counts else None

    violations: list[dict] = []
    current_violation: dict | None = None
    for raw in log_text.splitlines():
        line = raw.strip()
        m_why = re.match(r"^DRC_WHY:\s*(.+?)\s*::\s*(\d+)$", line)
        if m_why:
            why_text = m_why.group(1).strip()
            m_rule = re.search(r"\(([^()]+)\)\s*$", why_text)
            rule = m_rule.group(1) if m_rule else "drc"
            layer = why_text.split()[0] if why_text else "unknown"
            current_violation = {
                "rule": rule,
                "layer": layer,
                "why": why_text,
                "box_count": int(m_why.group(2)),
                "bboxes_um": [],
            }
            violations.append(current_violation)
            continue
        m_box = re.match(r"^DRC_BOX:\s*(-?\d+)\s+(-?\d+)\s+(-?\d+)\s+(-?\d+)$", line)
        if m_box and current_violation is not None:
            coords = [round(int(v) * scale_um, 4) for v in m_box.groups()]
            if len(current_violation["bboxes_um"]) < 8:
                current_violation["bboxes_um"].append(coords)

    ok = (not tcl_errors) and (drc_count == 0)
    return {
        "ok": ok,
        "tcl_errors": tcl_errors,
        "drc_count": drc_count,
        "violations": violations,
    }


def parse_lef(lef_text: str, top_cell: str, expected_pins: list[str] | None = None) -> dict:
    """Validate Magic-exported LEF for expected MACRO, SIZE, and PIN rectangles."""
    macro_match = re.search(rf"^\s*MACRO\s+{re.escape(top_cell)}\b", lef_text, re.M)
    size_match = re.search(r"^\s*SIZE\s+([0-9.]+)\s+BY\s+([0-9.]+)\s*;", lef_text, re.M)
    pins: dict[str, dict] = {}
    current_pin: str | None = None
    for raw in lef_text.splitlines():
        line = raw.strip()
        m_pin = re.match(r"^PIN\s+(\S+)$", line)
        if m_pin:
            current_pin = m_pin.group(1)
            pins[current_pin] = {"layers": set(), "rect_count": 0}
            continue
        if current_pin and re.match(rf"^END\s+{re.escape(current_pin)}$", line):
            current_pin = None
            continue
        if current_pin:
            m_layer = re.match(r"^LAYER\s+(\S+)\s*;", line)
            if m_layer:
                pins[current_pin]["layers"].add(m_layer.group(1))
            elif line.startswith("RECT "):
                pins[current_pin]["rect_count"] += 1

    width_um = float(size_match.group(1)) if size_match else None
    height_um = float(size_match.group(2)) if size_match else None
    area_um2 = round(width_um * height_um, 6) if (width_um and height_um) else None
    missing_pins = [p for p in (expected_pins or []) if p not in pins or pins[p]["rect_count"] == 0]
    ok = bool(macro_match and size_match and width_um and height_um and not missing_pins)
    return {
        "ok": ok,
        "macro_found": bool(macro_match),
        "width_um": width_um,
        "height_um": height_um,
        "area_um2": area_um2,
        "pins": {k: {"layers": sorted(v["layers"]), "rect_count": v["rect_count"]} for k, v in pins.items()},
        "missing_pins": missing_pins,
    }


def parse_netgen_lvs(log_text: str, expected_pins: list[str] | None = None) -> dict:
    """Strictly parse Netgen LVS comparison output, rejecting pin or property mismatches."""
    circuits_match = "Circuits match uniquely." in log_text
    netlists_match = "Netlists match uniquely." in log_text
    mismatch_lines = [line.strip() for line in log_text.splitlines() if "**Mismatch**" in line or "do not match" in line.lower()]
    property_errors = [
        line.strip()
        for line in log_text.splitlines()
        if "property" in line.lower() and ("error" in line.lower() or "mismatch" in line.lower())
    ]

    m_c1 = re.search(r"Circuit\s+1\s+contains\s+(\d+)\s+devices?,\s+Circuit\s+2\s+contains\s+(\d+)\s+devices?", log_text)
    m_nets = re.search(r"Circuit\s+1\s+contains\s+(\d+)\s+nets?,\s+Circuit\s+2\s+contains\s+(\d+)\s+nets?", log_text)
    if not m_c1:
        m_c1 = re.search(r"Number\s+of\s+devices:\s*(\d+)[^|\n]*\|\s*Number\s+of\s+devices:\s*(\d+)", log_text)
    if not m_nets:
        m_nets = re.search(r"Number\s+of\s+nets:\s*(\d+)[^|\n]*\|\s*Number\s+of\s+nets:\s*(\d+)", log_text)
    devices_c1 = int(m_c1.group(1)) if m_c1 else 0
    devices_c2 = int(m_c1.group(2)) if m_c1 else 0
    nets_c1 = int(m_nets.group(1)) if m_nets else 0
    nets_c2 = int(m_nets.group(2)) if m_nets else 0

    pin_mismatches: list[str] = []
    matched_pins: set[str] = set()
    in_pins = False
    for raw in log_text.splitlines():
        line = raw.strip()
        if line.startswith("Subcircuit pins:"):
            in_pins = True
            continue
        if in_pins:
            if line.startswith("Cell pin lists") or line.startswith("---"):
                if line.startswith("Cell pin lists"):
                    in_pins = False
                continue
            if "|" in line and not line.startswith("Circuit 1:"):
                left, right = [part.strip() for part in line.split("|", 1)]
                if "**Mismatch**" in line or left != right:
                    pin_mismatches.append(f"{left} vs {right}")
                elif left:
                    matched_pins.add(left)

    missing_pins = [p for p in (expected_pins or []) if p not in matched_pins]
    net_mismatches: list[str] = []
    if "NET mismatches:" in log_text:
        section = log_text.split("NET mismatches:", 1)[1].split("Result:", 1)[0]
        net_mismatches = [l.strip() for l in section.splitlines() if "|" in l and "---" not in l and not l.strip().startswith("Circuit 1:")][:20]

    matched = (
        circuits_match
        and netlists_match
        and devices_c1 > 0
        and devices_c1 == devices_c2
        and nets_c1 > 0
        and nets_c1 == nets_c2
        and not mismatch_lines
        and not pin_mismatches
        and not property_errors
        and not missing_pins
    )
    return {
        "matched": matched,
        "circuits_match": circuits_match,
        "netlists_match": netlists_match,
        "devices_c1": devices_c1,
        "devices_c2": devices_c2,
        "nets_c1": nets_c1,
        "nets_c2": nets_c2,
        "pin_mismatches": pin_mismatches,
        "missing_pins": missing_pins,
        "net_mismatches": net_mismatches,
        "property_errors": property_errors,
        "mismatch_lines": mismatch_lines[:20],
    }
