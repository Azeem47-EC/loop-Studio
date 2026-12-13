"""Deterministic spec-driven ngspice functional/timing verification, Liberty characterization, and provenance checks."""
from __future__ import annotations

from collections import deque
import hashlib
from itertools import product
import json
import math
from pathlib import Path
import re

from boolean_logic import Expression
from eda_parsers import parse_lef, parse_spice_subckts


def _domain_voltages(spec: dict, corner: dict) -> dict[str, tuple[float, float]]:
    """Map each domain -> (vdd_v, vss_v) for a corner."""
    rv = corner["rail_voltages"]
    domains: dict[str, dict[str, float]] = {}
    for rail in spec["rails"]:
        d = rail["domain"]
        domains.setdefault(d, {})
        if rail["kind"] == "power":
            domains[d]["vdd"] = float(rv[rail["name"]])
            domains[d]["vdd_name"] = rail["name"]
            domains[d]["off_v"] = float(rail["off_voltage_v"]) if rail.get("off_voltage_v") is not None else 0.0
        else:
            domains[d]["vss"] = float(rv[rail["name"]])
            domains[d]["vss_name"] = rail["name"]
    out = {}
    for d, vals in domains.items():
        out[d] = (vals.get("vdd", 1.8), vals.get("vss", 0.0))
    return out


def _primary_rails(spec: dict, corner: dict) -> tuple[str, str, float, float]:
    """Return primary (power_name, ground_name, vdd_v, vss_v)."""
    rv = corner["rail_voltages"]
    powers = [r for r in spec["rails"] if r["kind"] == "power"]
    grounds = [r for r in spec["rails"] if r["kind"] == "ground"]
    p = powers[0]
    g = next((r for r in grounds if r["name"] == p.get("ground")), grounds[0])
    # If spec.vdd matches one power rail's nominal voltage, prefer that for primary input swing.
    if spec.get("vdd") is not None:
        for cand in powers:
            if cand.get("voltage_v") is not None and abs(float(cand["voltage_v"]) - float(spec["vdd"])) < 1e-6:
                p = cand
                g = next((r for r in grounds if r["name"] == p.get("ground")), g)
                break
    return p["name"], g["name"], float(rv[p["name"]]), float(rv[g["name"]])


def _subckt_instantiation(spec: dict, subckt: dict, rail_node_map: dict[str, str], gnd_node: str) -> tuple[str, list[str]]:
    """Bind DUT instance line deterministically from extracted .subckt pin order."""
    pins = subckt["pins"]
    inputs = set(spec.get("inputs", []))
    outputs = set(spec.get("outputs", []))
    rails = {r["name"]: r for r in spec.get("rails", [])}
    missing = [p for p in [*spec.get("inputs", []), *spec.get("outputs", []), *rails] if p not in pins]
    if missing:
        return "", missing

    p_name, g_name, _, _ = _primary_rails(spec, spec["corners"][0])
    bound: list[str] = []
    for pin in pins:
        if pin in inputs:
            bound.append(f"in_{pin}")
        elif pin in outputs:
            bound.append(f"out_{pin}")
        elif pin in rails:
            bound.append(rail_node_map[pin])
        elif pin.upper() in ("VPB", "VNW"):
            bound.append(rail_node_map[p_name])
        elif pin.upper() in ("VNB", "VPW"):
            bound.append(rail_node_map[g_name])
        else:
            bound.append(gnd_node)
    return f"Xdut {' '.join(bound)} {subckt['name']}", []


def _pwl_string(points: list[tuple[float, float]]) -> str:
    """Format (time_ns, voltage) points as a clean ngspice PWL string."""
    dedup: list[tuple[float, float]] = []
    for t, v in points:
        t_r = round(t, 6)
        if dedup and t_r <= dedup[-1][0]:
            t_r = round(dedup[-1][0] + 1e-4, 6)
        dedup.append((t_r, round(v, 5)))
    return "PWL(" + " ".join(f"{t}n {v}" for t, v in dedup) + ")"


def _sample_combinational_rows(spec: dict, expectations: dict | None, max_vectors: int = 64) -> list[dict]:
    """Return exhaustive expectation rows or deterministic sampled vectors for >12 inputs."""
    if expectations and expectations.get("rows") is not None:
        return expectations["rows"]
    inputs = spec.get("inputs", [])
    outputs = spec.get("outputs", [])
    funcs = spec.get("boolean_function")
    if isinstance(funcs, str):
        funcs = {outputs[0]: funcs} if outputs else {}
    exprs = {k: Expression(v) for k, v in (funcs or {}).items()}
    if not inputs:
        vals = {}
        return [{"inputs": {}, "state": {}, "outputs": {k: ex.resolve(vals) for k, ex in exprs.items()}, "next_state": {}}]

    # Deterministic structured vectors: all-0, all-1, walking-1, walking-0, alternating
    vectors: list[tuple[int, ...]] = [
        tuple(0 for _ in inputs),
        tuple(1 for _ in inputs),
        tuple(i % 2 for i in range(len(inputs))),
        tuple((i + 1) % 2 for i in range(len(inputs))),
    ]
    for i in range(len(inputs)):
        vectors.append(tuple(1 if j == i else 0 for j in range(len(inputs))))
        vectors.append(tuple(0 if j == i else 1 for j in range(len(inputs))))
    seen = set()
    rows = []
    for vec in vectors:
        if vec in seen or len(rows) >= max_vectors:
            continue
        seen.add(vec)
        vals = dict(zip(inputs, vec))
        rows.append({"inputs": vals, "state": {}, "outputs": {k: ex.resolve(vals) for k, ex in exprs.items()}, "next_state": {}})
    return rows


def _derive_sequential_trace(spec: dict, expectations: dict) -> list[dict]:
    """Deterministically build a sequential stimulus sequence covering reset, 0/1 states, and hold."""
    rows = expectations.get("rows")
    if not rows:
        return []
    state_contract = spec.get("state_contract") or {}
    clk_pin = (spec.get("timing") or {}).get("clock_pin")
    state_vars = sorted(state_contract.get("next_state", {}).keys())
    resets = state_contract.get("resets") or []

    # Build transitions indexed by (state_tuple, input_tuple)
    # Exclude clock_pin from input search if edge-triggered; we pulse clock explicitly.
    non_clk_inputs = [i for i in spec.get("inputs", []) if i != clk_pin]
    reset_signals = {r["signal"]: r["active_level"] for r in resets}

    def pick_row(cur_state: tuple[int, ...], desired_inputs: dict[str, int] | None = None):
        for r in rows:
            st = tuple(r["state"][k] for k in state_vars)
            if st != cur_state:
                continue
            if desired_inputs and any(r["inputs"][k] != v for k, v in desired_inputs.items()):
                continue
            return r
        return None

    trace: list[dict] = []
    # Start with reset if declared, else initial_state
    init_state = state_contract.get("initial_state") or {k: 0 for k in state_vars}
    cur_state = tuple(init_state.get(k, 0) for k in state_vars)

    if resets:
        r0 = resets[0]
        # Drive reset active
        rst_inputs = {i: (r0["active_level"] if i == r0["signal"] else 0) for i in non_clk_inputs}
        row = pick_row(cur_state, rst_inputs) or pick_row(tuple(0 for _ in state_vars), rst_inputs) or rows[0]
        cur_state = tuple(row["next_state"][k] for k in state_vars)
        trace.append({"action": "reset", "inputs": row["inputs"], "expected_outputs": row["outputs"], "expected_state": dict(zip(state_vars, cur_state))})

    # Deassert resets and visit distinct states via BFS on transition graph
    inactive_resets = {sig: 1 - lvl for sig, lvl in reset_signals.items()}
    visited_states = {cur_state}
    queue = deque([(cur_state, [])])
    discovered_paths: list[list[dict]] = []
    while queue and len(visited_states) < (1 << min(len(state_vars), 4)):
        st, path = queue.popleft()
        for r in rows:
            if tuple(r["state"][k] for k in state_vars) != st:
                continue
            if any(r["inputs"].get(sig) == lvl for sig, lvl in reset_signals.items()):
                continue
            if clk_pin and state_contract.get("kind") == "edge" and r["inputs"].get(clk_pin) != 0:
                continue
            nxt = tuple(r["next_state"][k] for k in state_vars)
            step = {"action": "step", "inputs": {**r["inputs"], **inactive_resets}, "expected_outputs": r["outputs"], "expected_state": dict(zip(state_vars, nxt))}
            if nxt not in visited_states:
                visited_states.add(nxt)
                new_path = [*path, step]
                discovered_paths.append(new_path)
                queue.append((nxt, new_path))

    # Append shortest transition steps covering all reachable states (plus a hold/self-loop step)
    if discovered_paths:
        # Take the deepest/all distinct state steps cleanly by walking from cur_state
        for _ in range(min(8, max(2, len(visited_states) * 2))):
            # Prefer a row that transitions to an unvisited output/state, else toggle
            candidates = [
                r for r in rows
                if tuple(r["state"][k] for k in state_vars) == cur_state
                and not any(r["inputs"].get(sig) == lvl for sig, lvl in reset_signals.items())
                and (not clk_pin or state_contract.get("kind") != "edge" or r["inputs"].get(clk_pin) == 0)
            ]
            if not candidates:
                break
            # Pick a transition that changes state if we haven't seen all outputs yet, then hold
            changing = [r for r in candidates if tuple(r["next_state"][k] for k in state_vars) != cur_state]
            chosen = changing[len(trace) % len(changing)] if changing and len(trace) < 5 else candidates[0]
            nxt = tuple(chosen["next_state"][k] for k in state_vars)
            # For edge-triggered flops, expected output after clock edge is the post-edge output
            post_row = pick_row(nxt, {k: v for k, v in chosen["inputs"].items() if k != clk_pin}) or chosen
            trace.append({
                "action": "clock_step" if state_contract.get("kind") == "edge" else "step",
                "inputs": {**chosen["inputs"], **inactive_resets},
                "expected_outputs": post_row["outputs"],
                "expected_state": dict(zip(state_vars, nxt)),
            })
            cur_state = nxt
    return trace


def build_functional_testbench(
    spec: dict,
    expectations: dict | None,
    extracted_spice_path: Path,
    pdk_spice_lib: str,
    corner: dict,
    slew_ns: float,
    load_ff: float,
    scenario_rails: dict[str, float] | None = None,
) -> tuple[str, list[dict], dict]:
    """Generate an independent ngspice testbench from the validated spec and extracted netlist."""
    subckts = parse_spice_subckts(extracted_spice_path.read_text(errors="replace"))
    top_cell = spec["top_cell"]
    if top_cell not in subckts:
        raise ValueError(f"Extracted SPICE missing top subckt '{top_cell}'")
    subckt = subckts[top_cell]

    rv = dict(corner["rail_voltages"])
    if scenario_rails:
        rv.update(scenario_rails)
    p_name, g_name, vdd_v, vss_v = _primary_rails(spec, {**corner, "rail_voltages": rv})

    rail_lines = []
    rail_node_map: dict[str, str] = {}
    for rail in spec["rails"]:
        rname = rail["name"]
        node = f"rail_{rname}"
        rail_node_map[rname] = node
        v_val = float(rv[rname])
        rail_lines.append(f"V_{rname} {node} 0 DC {v_val}")

    inst_line, missing_pins = _subckt_instantiation(spec, subckt, rail_node_map, rail_node_map[g_name])
    if missing_pins:
        raise ValueError(f"Extracted subckt '{top_cell}' missing spec pins: {', '.join(missing_pins)}")

    load_lines = [f"Cload_{out} out_{out} {rail_node_map[g_name]} {load_ff}f" for out in spec.get("outputs", [])]
    inputs = spec.get("inputs", [])
    outputs = spec.get("outputs", [])

    # Build deterministic stimulus vectors and expected assertions
    assertions: list[dict] = []
    pwl_points: dict[str, list[tuple[float, float]]] = {pin: [(0.0, vss_v)] for pin in inputs}

    timing = spec.get("timing") or {}
    max_delay = float(timing.get("max_delay_ns") or 1.0)
    tr = max(float(slew_ns), 0.01)
    step_ns = max(4.0, round(max_delay * 3.0 + 4.0 * tr, 3))
    checks_meta: dict = {"mode": "combinational", "vdd_v": vdd_v, "vss_v": vss_v, "domains": _domain_voltages(spec, {**corner, "rail_voltages": rv})}

    if spec["route"] == "custom" and spec.get("electrical_contracts"):
        checks_meta["mode"] = "custom_contracts"
        contracts = spec["electrical_contracts"]
        # Generate all input combinations (up to 64) and evaluate matching contracts
        combos = list(product((0, 1), repeat=len(inputs)))[:64] if inputs else [()]
        t_cur = 0.0
        for idx, bits in enumerate(combos):
            vals = dict(zip(inputs, bits))
            # Check whether this scenario has off_domains matching scenario_rails
            active_off = set()
            if scenario_rails:
                for rail in spec["rails"]:
                    if rail["name"] in scenario_rails:
                        active_off.add(rail["domain"])
            matched_contracts = []
            for c in contracts:
                c_off = set(c.get("off_domains") or [])
                if bool(active_off) != bool(c_off):
                    continue
                if active_off and not (c_off <= active_off):
                    continue
                if Expression(c["when"]).resolve(vals) == 1:
                    matched_contracts.append(c)
            if not matched_contracts and idx > 0:
                continue
            t_set = t_cur + tr
            t_samp = t_cur + step_ns - 0.1
            for pin in inputs:
                v_tgt = vdd_v if vals[pin] else vss_v
                pwl_points[pin].append((t_cur, pwl_points[pin][-1][1]))
                pwl_points[pin].append((t_set, v_tgt))
                pwl_points[pin].append((t_cur + step_ns, v_tgt))
            for c in matched_contracts:
                assertions.append({
                    "step": len(assertions),
                    "time_ns": round(t_samp, 4),
                    "pin": c["output"],
                    "min_v": float(c["minimum_v"]),
                    "max_v": float(c["maximum_v"]),
                    "inputs": vals,
                    "domain": c["domain"],
                })
            t_cur += step_ns
        t_end = max(t_cur + 1.0, step_ns)
    elif spec.get("sequential"):
        checks_meta["mode"] = "sequential"
        trace = _derive_sequential_trace(spec, expectations or {})
        clk_pin = timing.get("clock_pin")
        clk_edge = timing.get("clock_edge") or "rising"
        period_ns = max(float(timing.get("clock_period_ns") or 10.0), 4.0)
        setup_ns = float(timing.get("setup_ns") or 0.1)
        hold_ns = float(timing.get("hold_ns") or 0.1)
        t_cur = 0.0
        for idx, step in enumerate(trace):
            step_inputs = step["inputs"]
            if step["action"] == "clock_step" and clk_pin:
                # Set data inputs at least setup_ns before active edge, pulse clock, hold >= hold_ns
                clk_idle = vss_v if clk_edge == "rising" else vdd_v
                clk_act = vdd_v if clk_edge == "rising" else vss_v
                t_data = t_cur + tr
                t_clk_edge = max(t_data + max(setup_ns, 0.2), t_cur + period_ns * 0.4)
                t_clk_return = t_clk_edge + period_ns * 0.35
                t_hold_end = max(t_clk_edge + max(hold_ns, 0.2), t_clk_return + tr)
                t_samp = t_cur + period_ns - 0.15
                for pin in inputs:
                    if pin == clk_pin:
                        pwl_points[pin].extend([(t_cur, clk_idle), (t_clk_edge - tr * 0.5, clk_idle), (t_clk_edge + tr * 0.5, clk_act), (t_clk_return, clk_act), (t_clk_return + tr, clk_idle), (t_cur + period_ns, clk_idle)])
                    else:
                        v_tgt = vdd_v if step_inputs.get(pin, 0) else vss_v
                        pwl_points[pin].extend([(t_cur, pwl_points[pin][-1][1]), (t_data, v_tgt), (t_hold_end, v_tgt), (t_cur + period_ns, v_tgt)])
                t_next = t_cur + period_ns
            else:
                t_data = t_cur + tr
                t_samp = t_cur + step_ns - 0.15
                for pin in inputs:
                    v_tgt = vdd_v if step_inputs.get(pin, 0) else vss_v
                    pwl_points[pin].extend([(t_cur, pwl_points[pin][-1][1]), (t_data, v_tgt), (t_cur + step_ns, v_tgt)])
                t_next = t_cur + step_ns

            for out_pin, bit in step["expected_outputs"].items():
                assertions.append({
                    "step": idx,
                    "time_ns": round(t_samp, 4),
                    "pin": out_pin,
                    "expected_bit": int(bit),
                    "min_v": (vss_v + 0.8 * (vdd_v - vss_v)) if bit else (vss_v - 0.1),
                    "max_v": (vdd_v + 0.1) if bit else (vss_v + 0.2 * (vdd_v - vss_v)),
                    "inputs": step_inputs,
                })
            t_cur = t_next
        t_end = max(t_cur + 1.0, step_ns)
    else:
        rows = _sample_combinational_rows(spec, expectations)
        t_cur = 0.0
        for idx, row in enumerate(rows):
            vals = row["inputs"]
            t_set = t_cur + tr
            t_samp = t_cur + step_ns - 0.15
            for pin in inputs:
                v_tgt = vdd_v if vals[pin] else vss_v
                pwl_points[pin].extend([(t_cur, pwl_points[pin][-1][1]), (t_set, v_tgt), (t_cur + step_ns, v_tgt)])
            for out_pin, bit in row["outputs"].items():
                assertions.append({
                    "step": idx,
                    "time_ns": round(t_samp, 4),
                    "pin": out_pin,
                    "expected_bit": int(bit),
                    "min_v": (vss_v + 0.8 * (vdd_v - vss_v)) if bit else (vss_v - 0.1),
                    "max_v": (vdd_v + 0.1) if bit else (vss_v + 0.2 * (vdd_v - vss_v)),
                    "inputs": vals,
                })
            t_cur += step_ns
        t_end = max(t_cur + 1.0, step_ns)

    stim_lines = [f"V_{pin} in_{pin} {rail_node_map[g_name]} {_pwl_string(pwl_points[pin])}" for pin in inputs]
    meas_lines = []
    for idx, a in enumerate(assertions):
        meas_lines.append(f"meas tran chk_{idx} find v(out_{a['pin']}) at={a['time_ns']}n")
    # Static leakage current at first settled state
    if assertions:
        meas_lines.append(f"meas tran ileak find i(V_{p_name}) at={assertions[0]['time_ns']}n")

    subckt_text = extracted_spice_path.read_text(errors="replace")
    cir = "\n".join([
        f"* Independent verification testbench for {top_cell} ({corner['process']} @ {corner['temperature_c']}C)",
        f'.lib "{pdk_spice_lib}" {corner["process"]}',
        f".temp {float(corner['temperature_c'])}",
        subckt_text,
        *rail_lines,
        *stim_lines,
        inst_line,
        *load_lines,
        ".control",
        "set filetype=ascii",
        f"tran {round(min(tr / 4.0, 0.02), 4)}n {round(t_end, 3)}n",
        *[f"echo \"LOOP_MEAS chk_{i}=$&chk_{i}\"" for i in range(len(assertions))],
        *(["echo \"LOOP_ILEAK=$&ileak\""] if assertions else []),
        "quit",
        ".endc",
        ".end",
    ])
    # Insert actual meas commands right after tran inside .control
    cir_lines = cir.splitlines()
    tran_idx = next(i for i, l in enumerate(cir_lines) if l.startswith("tran "))
    cir_lines[tran_idx + 1:tran_idx + 1] = meas_lines
    return "\n".join(cir_lines) + "\n", assertions, checks_meta


def parse_functional_log(log_text: str, assertions: list[dict], vdd_v: float) -> dict:
    """Evaluate ngspice LOOP_MEAS lines deterministically against spec assertions."""
    if "Fatal error" in log_text or "abort" in log_text.lower() or "ngspice-" not in log_text:
        if "Command" in log_text and "failed" in log_text:
            return {"ok": False, "failures": [{"error": "ngspice simulation aborted"}], "measured": {}}
    measured: dict[str, float] = {}
    for m in re.finditer(r"LOOP_MEAS\s+(chk_\d+)=([-+0-9.eE]+)", log_text):
        measured[m.group(1)] = float(m.group(2))
    ileak = None
    m_leak = re.search(r"LOOP_ILEAK=([-+0-9.eE]+)", log_text)
    if m_leak:
        ileak = abs(float(m_leak.group(1))) * vdd_v * 1e9  # nW

    failures = []
    for idx, a in enumerate(assertions):
        key = f"chk_{idx}"
        if key not in measured:
            failures.append({"step": a["step"], "pin": a["pin"], "reason": "Missing ngspice measurement", "inputs": a.get("inputs")})
            continue
        val = measured[key]
        if val < a["min_v"] - 1e-6 or val > a["max_v"] + 1e-6:
            failures.append({
                "step": a["step"],
                "pin": a["pin"],
                "measured_v": round(val, 5),
                "expected_range_v": [round(a["min_v"], 4), round(a["max_v"], 4)],
                "inputs": a.get("inputs"),
            })
    return {
        "ok": len(failures) == 0 and len(measured) == len(assertions) and len(assertions) > 0,
        "checks_total": len(assertions),
        "checks_passed": len(assertions) - len(failures),
        "leakage_nw": round(ileak, 4) if ileak is not None else None,
        "failures": failures[:16],
    }


def _find_switching_pair(spec: dict, expectations: dict | None, out_pin: str, in_pin: str) -> tuple[dict, int, int] | None:
    """Find a static side-input assignment where toggling in_pin toggles out_pin."""
    rows = _sample_combinational_rows(spec, expectations, max_vectors=256)
    by_in = {tuple((k, r["inputs"][k]) for k in sorted(r["inputs"])): r["outputs"].get(out_pin) for r in rows}
    other_pins = [p for p in spec.get("inputs", []) if p != in_pin]
    for bits in product((0, 1), repeat=min(len(other_pins), 8)):
        side = dict(zip(other_pins, bits))
        k0 = tuple(sorted({**side, in_pin: 0}.items()))
        k1 = tuple(sorted({**side, in_pin: 1}.items()))
        y0, y1 = by_in.get(k0), by_in.get(k1)
        if y0 is not None and y1 is not None and y0 != y1:
            return side, y0, y1
    return None


def build_characterization_testbench(
    spec: dict,
    expectations: dict | None,
    extracted_spice_path: Path,
    pdk_spice_lib: str,
    corner: dict,
) -> tuple[str, dict]:
    """Build an ngspice characterization sweep across slews and loads + AC input capacitance."""
    subckts = parse_spice_subckts(extracted_spice_path.read_text(errors="replace"))
    top_cell = spec["top_cell"]
    subckt = subckts[top_cell]
    p_name, g_name, vdd_v, vss_v = _primary_rails(spec, corner)
    rv = corner["rail_voltages"]
    rail_node_map = {r["name"]: f"rail_{r['name']}" for r in spec["rails"]}
    rail_lines = [f"V_{r['name']} {rail_node_map[r['name']]} 0 DC {float(rv[r['name']])}" for r in spec["rails"]]
    inst_line, _ = _subckt_instantiation(spec, subckt, rail_node_map, rail_node_map[g_name])

    slews = [float(s) for s in spec.get("slew_ns") or [0.05, 0.1]]
    loads = [float(l) for l in spec.get("load_ff") or [2.0, 10.0]]
    inputs = spec.get("inputs", [])
    outputs = spec.get("outputs", [])
    clk_pin = (spec.get("timing") or {}).get("clock_pin")

    # Select primary switching arc (clock->Q if sequential edge, else first sensitizable input->output)
    arc_in = clk_pin if (spec.get("sequential") and clk_pin) else (inputs[0] if inputs else None)
    arc_out = outputs[0] if outputs else None
    side_vals: dict[str, int] = {}
    polarity = "inverting"
    if arc_in and arc_out and not spec.get("sequential"):
        if spec.get("boolean_function"):
            for cand_in in inputs:
                found = _find_switching_pair(spec, expectations, arc_out, cand_in)
                if found:
                    arc_in = cand_in
                    side_vals, y0, y1 = found
                    polarity = "non_inverting" if (y0 == 0 and y1 == 1) else "inverting"
                    break
        elif spec.get("electrical_contracts"):
            for c in spec["electrical_contracts"]:
                if c["output"] == arc_out:
                    expr = Expression(c["when"])
                    for cand_in in sorted(expr.variables):
                        other = {p: 0 for p in inputs if p != cand_in}
                        v0 = expr.resolve({**other, cand_in: 0})
                        v1 = expr.resolve({**other, cand_in: 1})
                        if v0 != v1:
                            arc_in = cand_in
                            side_vals = other
                            # High voltage when expr==1 means non-inverting if v1==1
                            hi = float(c["minimum_v"]) >= 0.5 * vdd_v
                            polarity = "non_inverting" if ((v1 == 1) == hi) else "inverting"
                            break
    elif spec.get("sequential"):
        sc = spec.get("state_contract") or {}
        if clk_pin:
            side_vals = {p: 1 for p in inputs if p != clk_pin}
        elif sc.get("kind") == "latch" and sc.get("enable"):
            en_expr = Expression(sc["enable"])
            # Set enable variables to 1 so latch is transparent for D->Q arc
            side_vals = {p: (1 if p in en_expr.variables else 0) for p in inputs if p != arc_in}
        for r in sc.get("resets", []):
            side_vals[r["signal"]] = 1 - r["active_level"]
        polarity = "non_inverting"

    out_vdd_v = vdd_v
    if spec["route"] == "custom" and spec.get("electrical_contracts") and arc_out:
        dom_map = _domain_voltages(spec, corner)
        for c in spec["electrical_contracts"]:
            if c["output"] == arc_out and c["domain"] in dom_map:
                out_vdd_v = dom_map[c["domain"]][0]
                break

    v_mid_in = round(0.5 * (vdd_v + vss_v), 4)
    v_lo_out = round(vss_v + 0.2 * (out_vdd_v - vss_v), 4)
    v_mid_out = round(0.5 * (out_vdd_v + vss_v), 4)
    v_hi_out = round(vss_v + 0.8 * (out_vdd_v - vss_v), 4)

    stim_lines = []
    data_pins = [p for p in inputs if p != arc_in and p not in {r["signal"] for r in (spec.get("state_contract") or {}).get("resets", [])}]
    for pin in inputs:
        if pin == arc_in:
            if spec.get("sequential") and clk_pin == arc_in:
                stim_lines.append(f"V_{pin} in_{pin} {rail_node_map[g_name]} PULSE({vss_v} {vdd_v} 1n {{tr}} {{tr}} 2n 6n)")
            else:
                stim_lines.append(f"V_{pin} in_{pin} {rail_node_map[g_name]} PULSE({vss_v} {vdd_v} 1n {{tr}} {{tr}} 3n 8n)")
        elif spec.get("sequential") and pin in data_pins:
            # Toggle data every clock cycle so both Q rising (t=1n) and Q falling (t=7n) are captured
            stim_lines.append(f"V_{pin} in_{pin} {rail_node_map[g_name]} PULSE({vdd_v} {vss_v} 3.5n {{tr}} {{tr}} 6n 14n)")
        else:
            v_dc = vdd_v if side_vals.get(pin, 0) else vss_v
            stim_lines.append(f"V_{pin} in_{pin} {rail_node_map[g_name]} DC {v_dc}")

    load_lines = []
    for out in outputs:
        cap = "{cl}" if out == arc_out else f"{loads[0]}f"
        load_lines.append(f"Cload_{out} out_{out} {rail_node_map[g_name]} {cap}")

    subckt_text = extracted_spice_path.read_text(errors="replace")
    slew_args = " ".join(f"{s}n" for s in slews)
    load_args = " ".join(f"{l}f" for l in loads)

    if spec.get("sequential") and clk_pin == arc_in:
        edge_kw = "fall" if (spec.get("timing") or {}).get("clock_edge") == "falling" else "rise"
        tpd_rise_cmd = f"meas tran tpd_lh trig v(in_{arc_in}) val={v_mid_in} {edge_kw}=1 targ v(out_{arc_out}) val={v_mid_out} rise=1"
        tpd_fall_cmd = f"meas tran tpd_hl trig v(in_{arc_in}) val={v_mid_in} {edge_kw}=2 targ v(out_{arc_out}) val={v_mid_out} fall=1"
        tran_stop = "10n"
    elif polarity == "non_inverting":
        tpd_rise_cmd = f"meas tran tpd_lh trig v(in_{arc_in}) val={v_mid_in} rise=1 targ v(out_{arc_out}) val={v_mid_out} rise=1"
        tpd_fall_cmd = f"meas tran tpd_hl trig v(in_{arc_in}) val={v_mid_in} fall=1 targ v(out_{arc_out}) val={v_mid_out} fall=1"
        tran_stop = "7n"
    else:
        tpd_rise_cmd = f"meas tran tpd_lh trig v(in_{arc_in}) val={v_mid_in} fall=1 targ v(out_{arc_out}) val={v_mid_out} rise=1"
        tpd_fall_cmd = f"meas tran tpd_hl trig v(in_{arc_in}) val={v_mid_in} rise=1 targ v(out_{arc_out}) val={v_mid_out} fall=1"
        tran_stop = "7n"

    lines = [
        f"* Characterization testbench for {top_cell}",
        f'.lib "{pdk_spice_lib}" {corner["process"]}',
        f".temp {float(corner['temperature_c'])}",
        f".param tr={slews[0]}n cl={loads[0]}f",
        subckt_text,
        *rail_lines,
        *stim_lines,
        inst_line,
        *load_lines,
    ]
    # Add AC small-signal instances to measure extracted input capacitance per input pin
    ac_pins: list[str] = []
    for idx, pin in enumerate(inputs):
        cap_sub = []
        for sp in subckt["pins"]:
            if sp == pin:
                cap_sub.append(f"cap_in_{pin}")
            elif sp in inputs:
                cap_sub.append(rail_node_map[g_name])
            elif sp in outputs:
                cap_sub.append(f"cap_out_{idx}_{sp}")
            elif sp in rail_node_map:
                cap_sub.append(rail_node_map[sp])
            elif sp.upper() in ("VPB", "VNW"):
                cap_sub.append(rail_node_map[p_name])
            else:
                cap_sub.append(rail_node_map[g_name])
        lines.append(f"Vac_{pin} cap_in_{pin} {rail_node_map[g_name]} DC {v_mid_in} AC 1")
        lines.append(f"Xcap_{pin} {' '.join(cap_sub)} {subckt['name']}")
        ac_pins.append(pin)

    lines.extend([
        ".control",
        "set filetype=ascii",
    ])
    if arc_in and arc_out:
        lines.extend([
            f"foreach slew_val {slew_args}",
            f"  foreach load_val {load_args}",
            "    alterparam tr = $slew_val",
            "    alterparam cl = $load_val",
            "    reset",
            '    echo "CHAR_PT_START slew=$slew_val load=$load_val"',
            f"    tran 0.005n {tran_stop}",
            f"    {tpd_rise_cmd}",
            f"    {tpd_fall_cmd}",
            f"    meas tran rise_t trig v(out_{arc_out}) val={v_lo_out} rise=1 targ v(out_{arc_out}) val={v_hi_out} rise=1",
            f"    meas tran fall_t trig v(out_{arc_out}) val={v_hi_out} fall=1 targ v(out_{arc_out}) val={v_lo_out} fall=1",
            f"    meas tran idd_avg avg i(V_{p_name}) from=0.5n to=6.5n",
            '    echo "CHAR_PT_END"',
            "  end",
            "end",
        ])
    if ac_pins:
        lines.append("ac lin 1 1e8 1e8")
        for pin in ac_pins:
            branch = f"vac_{pin.lower()}#branch"
            lines.append(f"let cin_{pin} = -imag({branch}) / (2 * 3.141592653589793 * 1e8)")
            lines.append(f'echo "CHAR_CIN pin={pin} cap_f=$&cin_{pin}"')
    lines.extend(["quit", ".endc", ".end"])
    meta = {
        "arc_in": arc_in,
        "arc_out": arc_out,
        "polarity": polarity,
        "slews_ns": slews,
        "loads_ff": loads,
        "vdd_v": vdd_v,
        "out_vdd_v": out_vdd_v,
        "corner": corner,
    }
    return "\n".join(lines) + "\n", meta


def parse_characterization_log(log_text: str, meta: dict) -> dict:
    """Parse CHAR_PT_START..END (or CHAR_PT) and CHAR_CIN measurements into ns/fF tables."""
    points = {}
    for block in re.finditer(r"CHAR_PT_START\s+slew=(\S+)\s+load=(\S+)(.*?)CHAR_PT_END", log_text, re.S):
        slew_ns = float(block.group(1).rstrip("n"))
        load_ff = float(block.group(2).rstrip("f"))
        body = block.group(3)
        def grab(var: str):
            mm = re.search(rf"^\s*{var}\s*=\s*([-+0-9.eE]+)", body, re.M)
            return abs(float(mm.group(1))) if mm else None
        lh = grab("tpd_lh")
        hl = grab("tpd_hl")
        rt = grab("rise_t")
        ft = grab("fall_t")
        idd = grab("idd_avg") or 0.0
        # If one edge did not occur (e.g. static/unate), mirror measured edge rather than 0
        lh_val = lh if lh is not None else (hl if hl is not None else 0.0)
        hl_val = hl if hl is not None else (lh if lh is not None else 0.0)
        rt_val = rt if rt is not None else (ft if ft is not None else 0.0)
        ft_val = ft if ft is not None else (rt if rt is not None else 0.0)
        points[(slew_ns, load_ff)] = {
            "cell_rise_ns": round(lh_val * 1e9, 6),
            "cell_fall_ns": round(hl_val * 1e9, 6),
            "rise_transition_ns": round(rt_val * 1e9, 6),
            "fall_transition_ns": round(ft_val * 1e9, 6),
            "dynamic_power_uw": round(idd * meta["vdd_v"] * 1e6, 6),
        }
    for m in re.finditer(
        r"CHAR_PT\s+slew=(\S+)\s+load=(\S+)\s+tpd_lh=(\S+)\s+tpd_hl=(\S+)\s+rise_t=(\S+)\s+fall_t=(\S+)\s+idd_avg=(\S+)",
        log_text,
    ):
        slew_ns = float(m.group(1).rstrip("n"))
        load_ff = float(m.group(2).rstrip("f"))
        points[(slew_ns, load_ff)] = {
            "cell_rise_ns": abs(float(m.group(3))) * 1e9,
            "cell_fall_ns": abs(float(m.group(4))) * 1e9,
            "rise_transition_ns": abs(float(m.group(5))) * 1e9,
            "fall_transition_ns": abs(float(m.group(6))) * 1e9,
            "dynamic_power_uw": abs(float(m.group(7))) * meta["vdd_v"] * 1e6,
        }
    input_caps_ff = {}
    for m in re.finditer(r"CHAR_CIN\s+pin=(\S+)\s+cap_f=([-+0-9.eE]+)", log_text):
        input_caps_ff[m.group(1)] = round(abs(float(m.group(2))) * 1e15, 4)
    return {
        "ok": len(points) == len(meta["slews_ns"]) * len(meta["loads_ff"]) or not (meta["arc_in"] and meta["arc_out"]),
        "points": points,
        "input_caps_ff": input_caps_ff,
    }


def _to_liberty_expr(expr_str: str) -> str:
    """Convert spec boolean expression into Liberty function syntax."""
    tokens = re.findall(r"[A-Za-z_][A-Za-z0-9_]*|&&|\|\||[!~&^|()']", expr_str)
    out = []
    for tok in tokens:
        mapped = {"and": "&", "or": "|", "not": "!", "xor": "^", "&&": "&", "||": "|", "~": "!"}.get(tok, tok)
        out.append(mapped)
    return " ".join(out)


def build_liberty_text(
    spec: dict,
    char_data: dict,
    meta: dict,
    area_um2: float,
    leakage_nw: float | None,
    input_caps_ff: dict[str, float] | None = None,
) -> str:
    """Emit a valid Liberty (.lib) model from measured ngspice extracted characterization."""
    top_cell = spec["top_cell"]
    corner = meta["corner"]
    vdd_v = meta["vdd_v"]
    slews = meta["slews_ns"]
    loads_pf = [round(l / 1000.0, 6) for l in meta["loads_ff"]]
    loads_ff = meta["loads_ff"]
    points = char_data["points"]

    def table_rows(metric: str) -> str:
        rows = []
        for s in slews:
            vals = [f"{points.get((s, l), {}).get(metric, 0.05):.6f}" for l in loads_ff]
            rows.append(f'"{", ".join(vals)}"')
        return ", \\\n          ".join(rows)

    idx1 = ", ".join(f"{s:.6f}" for s in slews)
    idx2 = ", ".join(f"{l:.6f}" for l in loads_pf)
    template_name = f"delay_template_{len(slews)}x{len(loads_pf)}"

    pg_pins = []
    for rail in spec["rails"]:
        pg_type = "primary_power" if rail["kind"] == "power" else "primary_ground"
        pg_pins.append(f"    pg_pin({rail['name']}) {{\n      voltage_name : {rail['name']} ;\n      pg_type : {pg_type} ;\n    }}")

    p_name, g_name, _, _ = _primary_rails(spec, corner)
    inputs = spec.get("inputs", [])
    outputs = spec.get("outputs", [])
    funcs = spec.get("boolean_function")
    if isinstance(funcs, str):
        funcs = {outputs[0]: funcs} if outputs else {}
    funcs = funcs or {}

    pin_blocks = []
    clk_pin = (spec.get("timing") or {}).get("clock_pin")
    for pin in inputs:
        cap_pf = round((input_caps_ff or {}).get(pin, 2.0) / 1000.0, 6)
        clock_attr = "\n      clock : true ;" if pin == clk_pin else ""
        pin_blocks.append(f"""    pin({pin}) {{
      direction : input ;
      capacitance : {cap_pf} ;
      related_power_pin : {p_name} ;
      related_ground_pin : {g_name} ;{clock_attr}
    }}""")

    arc_in = meta["arc_in"] or (inputs[0] if inputs else None)
    timing_sense = "positive_unate" if meta["polarity"] == "non_inverting" else "negative_unate"
    for pin in outputs:
        fn_line = ""
        if pin in funcs and not spec.get("sequential"):
            fn_line = f'\n      function : "{_to_liberty_expr(funcs[pin])}" ;'
        elif spec.get("sequential") and spec.get("state_contract"):
            fn_line = '\n      function : "IQ" ;'
        timing_block = ""
        if arc_in:
            ttype = ""
            tsense = f"\n        timing_sense : {timing_sense} ;"
            if spec.get("sequential") and clk_pin == arc_in:
                edge = "rising_edge" if (spec.get("timing") or {}).get("clock_edge") != "falling" else "falling_edge"
                ttype = f"\n        timing_type : {edge} ;"
                tsense = ""
            timing_block = f"""
      timing() {{
        related_pin : "{arc_in}" ;{ttype}{tsense}
        cell_rise({template_name}) {{
          values({table_rows("cell_rise_ns")});
        }}
        cell_fall({template_name}) {{
          values({table_rows("cell_fall_ns")});
        }}
        rise_transition({template_name}) {{
          values({table_rows("rise_transition_ns")});
        }}
        fall_transition({template_name}) {{
          values({table_rows("fall_transition_ns")});
        }}
      }}"""
        pin_blocks.append(f"""    pin({pin}) {{
      direction : output ;
      related_power_pin : {p_name} ;
      related_ground_pin : {g_name} ;{fn_line}{timing_block}
    }}""")

    ff_block = ""
    if spec.get("sequential") and spec.get("state_contract") and clk_pin:
        sc = spec["state_contract"]
        if sc["kind"] == "edge":
            next_expr = next(iter(sc["next_state"].values()), "D")
            edge_op = clk_pin if (spec.get("timing") or {}).get("clock_edge") != "falling" else f"!{clk_pin}"
            ff_block = f"""    ff("IQ", "IQN") {{
      next_state : "{_to_liberty_expr(next_expr)}" ;
      clocked_on : "{edge_op}" ;
    }}"""
        elif sc["kind"] == "latch" and sc.get("enable"):
            next_expr = next(iter(sc["next_state"].values()), "D")
            ff_block = f"""    latch("IQ", "IQN") {{
      enable : "{_to_liberty_expr(sc['enable'])}" ;
      data_in : "{_to_liberty_expr(next_expr)}" ;
    }}"""

    voltage_lines = [f"  voltage_map({r['name']}, {float(corner['rail_voltages'][r['name']]):.4f}) ;" for r in spec["rails"]]
    leak = round(leakage_nw, 6) if leakage_nw is not None else 0.0
    return f"""library({top_cell}_lib) {{
  delay_model : table_lookup ;
  time_unit : "1ns" ;
  voltage_unit : "1V" ;
  current_unit : "1uA" ;
  leakage_power_unit : "1nW" ;
  capacitive_load_unit (1, pf) ;
  nom_process : 1.0 ;
  nom_temperature : {float(corner['temperature_c']):.1f} ;
  nom_voltage : {vdd_v:.4f} ;
  slew_lower_threshold_pct_rise : 20.0 ;
  slew_upper_threshold_pct_rise : 80.0 ;
  slew_lower_threshold_pct_fall : 20.0 ;
  slew_upper_threshold_pct_fall : 80.0 ;
  input_threshold_pct_rise : 50.0 ;
  input_threshold_pct_fall : 50.0 ;
  output_threshold_pct_rise : 50.0 ;
  output_threshold_pct_fall : 50.0 ;
{chr(10).join(voltage_lines)}
  lu_table_template({template_name}) {{
    variable_1 : input_net_transition ;
    variable_2 : total_output_net_capacitance ;
    index_1 ("{idx1}") ;
    index_2 ("{idx2}") ;
  }}
  cell({top_cell}) {{
    area : {area_um2:.6f} ;
    cell_leakage_power : {leak} ;
{ff_block}
{chr(10).join(pg_pins)}
{chr(10).join(pin_blocks)}
  }}
}}
"""


def validate_provenance(spec: dict, candidate_dir: Path, evidence_dir: Path) -> dict:
    """Validate cross-artifact provenance across GDS, OAS, LEF, SPICE, and Liberty."""
    top_cell = spec["top_cell"]
    required_files = {
        "spice": candidate_dir / "design.spice",
        "gds": candidate_dir / "design.gds",
        "oas": candidate_dir / "design.oas",
        "lef": evidence_dir / "design.lef",
        "extracted_lvs": evidence_dir / "extracted_lvs.spice",
        "extracted_pex": evidence_dir / "extracted_pex.spice",
        "liberty": evidence_dir / "design.lib",
    }
    hashes: dict[str, str] = {}
    errors: list[str] = []
    for label, path in required_files.items():
        if not path.is_file() or path.is_symlink() or path.stat().st_size == 0:
            errors.append(f"Missing or invalid artifact: {label} ({path.name})")
        else:
            hashes[label] = hashlib.sha256(path.read_bytes()).hexdigest()

    if errors:
        return {"ok": False, "errors": errors, "hashes": hashes}

    expected_pins = [*spec.get("inputs", []), *spec.get("outputs", []), *(r["name"] for r in spec.get("rails", []))]
    lef_info = parse_lef(required_files["lef"].read_text(errors="replace"), top_cell, expected_pins)
    if not lef_info["ok"]:
        errors.append(f"LEF provenance mismatch: macro={lef_info['macro_found']}, missing_pins={lef_info['missing_pins']}")

    lib_text = required_files["liberty"].read_text(errors="replace")
    if f"cell({top_cell})" not in lib_text:
        errors.append(f"Liberty missing cell({top_cell})")
    for pin in expected_pins:
        if f"pin({pin})" not in lib_text and f"pg_pin({pin})" not in lib_text:
            errors.append(f"Liberty missing pin {pin}")

    m_area = re.search(r"area\s*:\s*([0-9.]+)\s*;", lib_text)
    if m_area and lef_info.get("area_um2"):
        lib_area = float(m_area.group(1))
        if abs(lib_area - lef_info["area_um2"]) > 0.05:
            errors.append(f"Liberty area {lib_area} differs from LEF area {lef_info['area_um2']}")

    for spice_label in ("spice", "extracted_lvs", "extracted_pex"):
        subckts = parse_spice_subckts(required_files[spice_label].read_text(errors="replace"))
        if top_cell not in subckts or subckts[top_cell]["devices"] == 0:
            errors.append(f"{spice_label} missing populated .subckt {top_cell}")

    provenance = {
        "ok": len(errors) == 0,
        "top_cell": top_cell,
        "pdk": spec["pdk"],
        "lef_area_um2": lef_info.get("area_um2"),
        "hashes": hashes,
        "errors": errors,
    }
    (evidence_dir / "provenance.json").write_text(json.dumps(provenance, indent=2))
    return provenance
