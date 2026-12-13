"""Real isolated Docker EDA adapters and parsers. Missing or failing gates always block verification."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import time
import uuid

from eda_parsers import parse_lef, parse_magic_drc, parse_netgen_lvs, parse_spice_subckts
from schemas import expectations as build_expectations, parse_spec
from spice_verify import (
    build_characterization_testbench,
    build_functional_testbench,
    build_liberty_text,
    parse_characterization_log,
    parse_functional_log,
    validate_provenance,
)


BACKEND_DIR = Path(__file__).resolve().parent


def isolated_tool(work, config, command, cancel, name, write_candidate=False):
    container = "loop-studio-" + uuid.uuid4().hex[:12]
    work_cand = (work / "candidate").resolve()
    output = (work / "evidence").resolve()
    output.mkdir(exist_ok=True)
    log = output / (name + ".log")
    pdk_root = Path(config["pdk_root"]).expanduser().resolve()
    args = [
        "docker", "run", "--rm", "--name", container, "--network", "none", "--read-only",
        "--cap-drop", "ALL", "--security-opt", "no-new-privileges", "--pids-limit", "128",
        "--memory", "2g", "--cpus", "2", "--user", f"{os.getuid()}:{os.getgid()}",
        "--tmpfs", "/tmp:rw,nosuid,size=256m", "-e", "HOME=/tmp",
        "-e", "PDK_ROOT=/pdk", "-e", f"PDK={config['pdk']}",
        "-w", "/candidate",
        "-v", f"{work_cand}:/candidate:{'rw' if write_candidate else 'ro'}",
        "-v", f"{pdk_root}:/pdk:ro",
    ]
    if write_candidate:
        helper_path = (BACKEND_DIR / "layout_helper.py").resolve()
        if helper_path.is_file():
            args += ["-v", f"{helper_path}:/opt/loop/layout_helper.py:ro", "-e", "PYTHONPATH=/opt/loop"]
        agent_package = (BACKEND_DIR / "silicon_code_agent").resolve()
        if agent_package.is_dir():
            args += ["-v", f"{agent_package}:/opt/loop/silicon_code_agent:ro", "-e", "PYTHONPATH=/opt/loop"]
        profile_file = (work.parent / "pdk-profile.json").resolve()
        if not profile_file.is_file():
            profile_file = (BACKEND_DIR / "profiles" / f"{config['pdk']}.json").resolve()
        if profile_file.is_file():
            args += ["-v", f"{profile_file}:/opt/loop/pdk_profile.json:ro"]
    else:
        # Generated layout scripts never receive the trusted evidence mount.
        args += ["-v", f"{output}:/evidence:rw"]

    args += [config["image"], *command]
    started = time.monotonic()
    with log.open("w") as stream:
        process = subprocess.Popen(args, stdout=stream, stderr=subprocess.STDOUT)
        while process.poll() is None:
            if cancel.wait(0.15) or time.monotonic() - started > 120:
                subprocess.run(["docker", "rm", "-f", container], capture_output=True, timeout=15)
                process.terminate()
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()
                return {
                    "name": name,
                    "status": "failed",
                    "detail": "Cancelled or 120-second tool timeout",
                    "log": str(log.relative_to(work.parent)),
                }
    content = log.read_text(errors="replace")
    return {
        "name": name,
        "status": "passed" if process.returncode == 0 else "failed",
        "returncode": process.returncode,
        "detail": content[-5000:],
        "log": str(log.relative_to(work.parent)),
        "duration_s": round(time.monotonic() - started, 2),
    }


def required_gates(spec):
    if spec["route"] == "exploration":
        return ["library_generation", "characterization", "matched_ppa"]
    if spec["route"] == "macro":
        return ["rtl_synthesis", "equivalence", "place_route", "timing"]
    if spec["route"] == "custom":
        return ["layout", "drc", "lvs", "electrical", "functional", "characterization"]
    return ["layout", "drc", "lvs", "functional", "characterization"]


def _fail_gate(gates, name, detail, structured=None):
    gate = {"name": name, "status": "failed", "detail": detail[-5000:]}
    if structured is not None:
        gate["structured"] = structured
    gates[name] = gate


def _export_visual_artifacts(
    work: Path,
    config: dict,
    cancel,
    *,
    gds_container_path: str | None = None,
    def_container_path: str | None = None,
    lef_files: list[str] | tuple[str, ...] = (),
    top_cell: str | None = None,
    out_gds: str | None = None,
    out_png: str = "/evidence/layout_preview.png",
):
    """Best-effort isolated KLayout export (DEF->GDS and PNG preview) inside evidence/."""
    if cancel.is_set():
        return
    evidence = work / "evidence"
    evidence.mkdir(exist_ok=True)
    pdk = config["pdk"]
    script = [
        "import os, pya, json",
        f"pdk_lyp = '/pdk/{pdk}/libs.tech/klayout/tech/{pdk}.lyp'",
        "layout = pya.Layout()",
    ]
    if def_container_path:
        script += [
            "opt = pya.LoadLayoutOptions()",
            f"opt.lefdef_config.lef_files = {json.dumps(list(lef_files))}",
            "opt.lefdef_config.read_lef_with_def = True",
            "opt.lefdef_config.produce_cell_outlines = True",
            "opt.lefdef_config.produce_via_geometry = True",
            "opt.lefdef_config.produce_routing = True",
            "opt.lefdef_config.produce_pins = True",
            f"layout.read({json.dumps(def_container_path)}, opt)",
        ]
        if out_gds:
            script.append(f"layout.write({json.dumps(out_gds)})")
        script += [
            f"top_name = {repr(top_cell)}",
            "top = (layout.cell(top_name) if top_name else None) or layout.top_cell()",
            "box = None",
            "for inst in top.each_inst():",
            "    b = inst.bbox()",
            "    box = b if box is None else (box + b)",
            "target = box if box is not None else top.bbox()",
            "dbox = target.to_dtype(layout.dbu)",
            "margin = max(2.0, min(dbox.width(), dbox.height()) * 0.18)",
        ]
    elif gds_container_path:
        script += [
            f"layout.read({json.dumps(gds_container_path)})",
            f"top_name = {repr(top_cell)}",
            "top = (layout.cell(top_name) if top_name else None) or layout.top_cell()",
            "dbox = top.bbox().to_dtype(layout.dbu)",
            "margin = max(0.3, max(dbox.width(), dbox.height()) * 0.08)",
        ]
    else:
        return
    script += [
        "dbox = pya.DBox(dbox.left - margin, dbox.bottom - margin, dbox.right + margin, dbox.top + margin)",
        "with open('/evidence/layout_preview_bounds.json', 'w') as stream:",
        "    json.dump({'left': dbox.left, 'bottom': dbox.bottom, 'right': dbox.right, 'top': dbox.top}, stream)",
        "view = pya.LayoutView()",
        "view.show_layout(layout, False)",
        "if os.path.isfile(pdk_lyp):",
        "    view.load_layer_props(pdk_lyp)",
        "view.add_missing_layers()",
        "view.max_hier()",
        "view.zoom_box(dbox)",
        f"view.save_image({json.dumps(out_png)}, 960, 960)",
    ]
    (evidence / "render_preview.py").write_text("\n".join(script) + "\n")
    try:
        isolated_tool(
            work,
            config,
            ["sh", "-c", "QT_QPA_PLATFORM=offscreen klayout -zz -b -r /evidence/render_preview.py"],
            cancel,
            "layout_preview",
            False,
        )
    except Exception:
        pass


def run_gates(work, spec, config, cancel, emit, expectations=None):
    macro = spec["route"] == "macro"
    required = required_gates(spec)
    gates = {name: {"name": name, "status": "not_run", "detail": "Adapter not yet executed"} for name in required}
    if not config["run_tools"]:
        return [dict(g, detail="Tool execution disabled; no physical verification claimed") for g in gates.values()]
    if not shutil.which("docker"):
        return [dict(g, detail="Docker is unavailable") for g in gates.values()]
    pdk = Path(config["pdk_root"]).expanduser() / spec["pdk"]
    if not pdk.is_dir():
        return [dict(g, detail=f"Requested PDK is not installed: {spec['pdk']}") for g in gates.values()]
    inspect = subprocess.run(["docker", "image", "inspect", config["image"]], capture_output=True, timeout=15)
    if inspect.returncode:
        return [dict(g, detail="Configured Docker image unavailable; no automatic pull") for g in gates.values()]

    config = {**config, "pdk": spec["pdk"]}
    candidate = work / "candidate"
    evidence = work / "evidence"
    evidence.mkdir(exist_ok=True)

    def run(name, command, writable=False):
        emit(f"{name}: executing in network-isolated Docker")
        gates[name] = isolated_tool(work, config, command, cancel, name, writable)
        return gates[name]

    if spec["route"] == "exploration":
        from exploration_flow import benchmark_mentions_cells, candidate_names, cell_symbol, child_spec, heights, placement_lef
        from macro_flow import choose_view, openroad_script, parse_power_result, parse_route_result, parse_timing_result, sdc_from_spec
        from pdk_profiles import load_profile, validate_intake
        try:
            profile = load_profile(config["pdk_root"], spec["pdk"], config.get("profile_path", ""))
            legal_heights = heights(spec, profile)
            library, views = choose_view(spec, profile, spec["pnr_config"]["library_name"])
            benchmark = spec["pnr_config"]["benchmark_rtl"]
            cell_names = [cell_symbol(cell["name"]) for cell in spec["cells"]]
            if len(cell_names) != len(set(cell_names)):
                raise ValueError("Requested exploration cells map to duplicate Verilog top names")
            if not benchmark_mentions_cells(benchmark, cell_names):
                raise ValueError("The shared benchmark must instantiate every requested cell to measure its layout")
        except (ValueError, KeyError, OSError) as exc:
            _fail_gate(gates, "library_generation", str(exc))
            return list(gates.values())
        child_results = []
        for height in legal_heights:
            for cell in spec["cells"]:
                try:
                    layout_name, spice_name = candidate_names(cell["name"], height)
                    sources = [candidate / layout_name, candidate / spice_name]
                    if any(not path.is_file() or path.is_symlink() for path in sources):
                        raise ValueError(f"Missing candidate layout/SPICE for {cell['name']} at {height} tracks")
                    child = child_spec(spec, cell, height)
                    intake = validate_intake(child, profile)
                    if intake.status != "ready":
                        raise ValueError(f"Cell contract {cell['name']} at {height} tracks: {intake.status}: {', '.join(intake.reasons)}")
                    child_work = work / "exploration" / f"H{height}" / cell_symbol(cell["name"])
                    child_candidate = child_work / "candidate"
                    child_candidate.mkdir(parents=True, exist_ok=True)
                    shutil.copyfile(sources[0], child_candidate / "layout.py")
                    shutil.copyfile(sources[1], child_candidate / "design.spice")
                    child_gates = run_gates(child_work, child, config, cancel, emit)
                    child_results.append({"height": height, "cell": cell["name"], "gates": {g["name"]: g["status"] for g in child_gates}})
                except (ValueError, KeyError, OSError) as exc:
                    child_results.append({"height": height, "cell": cell["name"], "error": str(exc)})
        generation_ok = bool(child_results) and all(r.get("gates", {}).get("lvs") == "passed" for r in child_results)
        characterization_ok = generation_ok and all(r.get("gates", {}).get("functional") == "passed" and r.get("gates", {}).get("characterization") == "passed" for r in child_results)
        gates["library_generation"] = {"name": "library_generation", "status": "passed" if generation_ok else "failed", "detail": json.dumps(child_results)[-5000:], "structured": {"heights": legal_heights, "cells": child_results}}
        gates["characterization"] = {"name": "characterization", "status": "passed" if characterization_ok else "failed", "detail": "All extracted cells characterized" if characterization_ok else "At least one extracted cell failed functional or Liberty characterization"}
        if not characterization_ok or cancel.is_set():
            return list(gates.values())
        ppa_results = []
        sweep = sorted(set(float(u) for u in spec["pnr_config"]["utilization_sweep"]))
        if not sweep or any(u <= 0 or u >= 1 for u in sweep):
            _fail_gate(gates, "matched_ppa", "Utilization sweep must contain reviewed values strictly between 0 and 1")
            return list(gates.values())
        for height, utilization in ((h, u) for h in legal_heights for u in sweep):
            ppa_work = work / "ppa" / f"H{height}_U{round(utilization*1000):03d}"
            ppa_evidence = ppa_work / "evidence"
            (ppa_work / "candidate").mkdir(parents=True, exist_ok=True)
            ppa_evidence.mkdir(parents=True, exist_ok=True)
            extra_lefs, libs_by_view = [], [[] for _ in views]
            for cell in spec["cells"]:
                symbol = cell_symbol(cell["name"])
                child_evidence = work / "exploration" / f"H{height}" / symbol / "evidence"
                target = ppa_evidence / f"{symbol}.lef"
                target.write_text(placement_lef((child_evidence / "design.lef").read_text(errors="replace"), symbol, height, profile, spec["pnr_config"]["library_name"]))
                extra_lefs.append(f"/evidence/{target.name}")
                for index in range(len(views)):
                    source = child_evidence / ("design.lib" if index == 0 else f"design_corner_{index}.lib")
                    target = ppa_evidence / f"{symbol}__v{index}.lib"
                    shutil.copyfile(source, target)
                    libs_by_view[index].append(f"/evidence/{target.name}")
            pnr = spec["pnr_config"]
            bench = {**spec, "top_cell": pnr["benchmark_top"], "sequential": pnr["sequential"],
                     "pnr_config": {**pnr, "utilization": utilization},
                     "timing": {"clock_pin": pnr.get("clock_pin"), "clock_period_ns": pnr.get("clock_period_ns"),
                                "setup_ns": 0.1, "hold_ns": 0.1, "max_delay_ns": pnr.get("max_delay_ns")},
                     "inputs": spec["inputs"], "outputs": spec["outputs"]}
            (ppa_evidence / "benchmark.v").write_text(benchmark)
            baseline = f"/pdk/{spec['pdk']}/{views[0][2]['liberty']}"
            libs = "\n".join(f"read_liberty -lib {path}" for path in libs_by_view[0])
            (ppa_evidence / "synthesis.ys").write_text(f"read_liberty -lib {baseline}\n{libs}\nread_verilog -sv /evidence/benchmark.v\nhierarchy -check -top {pnr['benchmark_top']}\nsynth -top {pnr['benchmark_top']} -noabc\ndfflibmap -liberty {baseline}\nabc -liberty {baseline}\ncheck -assert\nwrite_verilog -noattr -noexpr /evidence/mapped.v\n")
            synth = isolated_tool(ppa_work, config, ["yosys", "-s", "/evidence/synthesis.ys"], cancel, "synthesis")
            mapped = ppa_evidence / "mapped.v"
            if synth["status"] != "passed" or not mapped.is_file() or not benchmark_mentions_cells(mapped.read_text(errors="replace"), cell_names):
                ppa_results.append({"height": height, "utilization": utilization, "ok": False, "reason": "Benchmark synthesis failed or removed requested cells", "log": synth["detail"][-1000:]})
                continue
            (ppa_evidence / "constraints.sdc").write_text(sdc_from_spec(bench))
            (ppa_evidence / "route.tcl").write_text(openroad_script(bench, library, views, extra_lefs=extra_lefs, extra_libs=libs_by_view[0]))
            route = isolated_tool(ppa_work, config, ["openroad", "-exit", "/evidence/route.tcl"], cancel, "place_route")
            routed = parse_route_result((ppa_evidence / "place_route.log").read_text(errors="replace"), ppa_evidence, route["status"], clocked=bench["sequential"])
            if not routed["ok"]:
                ppa_results.append({"height": height, "utilization": utilization, **routed, "log": route["detail"][-1000:]})
                continue
            _export_visual_artifacts(
                ppa_work,
                config,
                cancel,
                def_container_path="/evidence/routed.def",
                lef_files=[f"/pdk/{spec['pdk']}/{library['tech_lef']}", f"/pdk/{spec['pdk']}/{library['cell_lef']}", *extra_lefs],
                top_cell=bench["top_cell"],
                out_gds="/evidence/routed.gds",
            )
            corner_results=[]
            for index, (_, view_name, _) in enumerate(views):
                tag=f"v{index}"
                (ppa_evidence / f"sta_{tag}.tcl").write_text(openroad_script(bench, library, views, timing_only=True, view_index=index, extra_libs=libs_by_view[index]))
                sta = isolated_tool(ppa_work, config, ["openroad", "-exit", f"/evidence/sta_{tag}.tcl"], cancel, f"timing_{tag}")
                log = (ppa_evidence / f"timing_{tag}.log").read_text(errors="replace")
                timed = parse_timing_result(log, sta["status"], clocked=bench["sequential"])
                power = parse_power_result(log)
                corner_results.append({"view": view_name, "timing": timed, "power": power, "ok": timed["ok"] and power["ok"]})
            ppa_results.append({"height": height, "utilization": utilization, **routed, "corners": corner_results, "ok": bool(corner_results) and all(c["ok"] for c in corner_results)})
        matched = len(ppa_results) == len(legal_heights) * len(sweep) and all(r.get("ok") for r in ppa_results)
        gates["matched_ppa"] = {"name": "matched_ppa", "status": "passed" if matched else "failed", "detail": json.dumps(ppa_results)[-5000:], "structured": {"benchmark_top": spec["pnr_config"]["benchmark_top"], "results": ppa_results}}
        return list(gates.values())

    if macro:
        from macro_flow import (choose_view, equivalence_script, openroad_script, parse_route_result,
                                parse_timing_result, provenance, reference_rtl, sdc_from_spec,
                                synthesis_script)
        from pdk_profiles import load_profile
        try:
            profile = load_profile(config["pdk_root"], spec["pdk"], config.get("profile_path", ""))
            library, views = choose_view(spec, profile, spec["pnr_config"]["library_name"])
            rtl = reference_rtl(spec)
            if not (candidate / "design.v").is_file() or (candidate / "design.v").is_symlink():
                raise ValueError("Missing or unsafe candidate design.v")
            (evidence / "reference.v").write_text(rtl)
            (evidence / "constraints.sdc").write_text(sdc_from_spec(spec))
            lib_path = f"/pdk/{spec['pdk']}/{views[0][2]['liberty']}"
            (evidence / "synthesis.ys").write_text(synthesis_script(spec, lib_path))
            (evidence / "equivalence.ys").write_text(equivalence_script(spec))
        except (ValueError, KeyError, OSError) as exc:
            _fail_gate(gates, "rtl_synthesis", str(exc))
            return list(gates.values())
        synth = run("rtl_synthesis", ["yosys", "-s", "/evidence/synthesis.ys"])
        mapped = evidence / "mapped.v"
        if synth["status"] != "passed" or not mapped.is_file() or mapped.stat().st_size == 0:
            _fail_gate(gates, "rtl_synthesis", "Yosys synthesis failed or mapped netlist is missing: " + synth["detail"][-2000:])
            return list(gates.values())
        gates["rtl_synthesis"]["structured"] = {"kind":"synthesized_macro","top_cell":spec["top_cell"],"library":spec["pnr_config"]["library_name"]}
        eq = run("equivalence", ["yosys", "-s", "/evidence/equivalence.ys"])
        if eq["status"] != "passed" or "LOOP_EQUIV_PASS" not in eq["detail"]:
            _fail_gate(gates, "equivalence", "Candidate/reference equivalence unproven: " + eq["detail"][-2000:])
            return list(gates.values())
        (evidence / "route.tcl").write_text(openroad_script(spec, library, views))
        route = run("place_route", ["openroad", "-exit", "/evidence/route.tcl"])
        route_log = (evidence / "place_route.log").read_text(errors="replace")
        route_result = parse_route_result(route_log, evidence, route["status"], clocked=spec["sequential"])
        gates["place_route"] = {"name":"place_route", "status":"passed" if route_result["ok"] else "failed", "detail":json.dumps(route_result), "structured":route_result,"log":route.get("log")}
        if not route_result["ok"]:
            return list(gates.values())
        _export_visual_artifacts(
            work,
            config,
            cancel,
            def_container_path="/evidence/routed.def",
            lef_files=[f"/pdk/{spec['pdk']}/{library['tech_lef']}", f"/pdk/{spec['pdk']}/{library['cell_lef']}"],
            top_cell=spec["top_cell"],
            out_gds="/evidence/routed.gds",
        )
        timing_results=[]
        for index, (corner, view_name, _) in enumerate(views):
            tag=f"{index:02d}_{view_name}"
            (evidence / f"sta_{tag}.tcl").write_text(openroad_script(spec, library, views, timing_only=True, view_index=index))
            timing = run(f"timing_{tag}", ["openroad", "-exit", f"/evidence/sta_{tag}.tcl"])
            gates.pop(f"timing_{tag}", None)
            timing_log = (evidence / f"timing_{tag}.log").read_text(errors="replace")
            parsed = parse_timing_result(timing_log, timing["status"], clocked=spec["sequential"])
            parsed["view"] = view_name
            timing_results.append(parsed)
        timing_ok=bool(timing_results) and all(r["ok"] for r in timing_results)
        gates["timing"]={"name":"timing","status":"passed" if timing_ok else "failed","detail":json.dumps(timing_results),"structured":{"corners":timing_results}}
        if timing_ok:
            (evidence / "provenance.json").write_text(json.dumps(provenance(spec, profile, work, library, views), indent=2))
        return list(gates.values())

    # 1. Layout generation via KLayout + layout_helper
    layout_py = candidate / "layout.py"
    if not layout_py.is_file() or layout_py.is_symlink():
        _fail_gate(gates, "layout", "Missing or unsafe layout.py")
        return list(gates.values())

    run("layout", ["klayout", "-b", "-r", "/candidate/layout.py"], writable=True)
    if gates["layout"]["status"] != "passed":
        return list(gates.values())
    if not all(
        (candidate / f"design.{ext}").is_file()
        and not (candidate / f"design.{ext}").is_symlink()
        and (candidate / f"design.{ext}").stat().st_size > 0
        for ext in ("gds", "oas")
    ):
        _fail_gate(gates, "layout", "KLayout did not produce nonempty design.gds and design.oas")
        return list(gates.values())
    _export_visual_artifacts(
        work,
        config,
        cancel,
        gds_container_path="/candidate/design.gds",
        top_cell=spec.get("top_cell"),
    )

    # 2. Validate candidate SPICE top_cell explicitly (never pick subckts[-1])
    spice_path = candidate / "design.spice"
    if not spice_path.is_file() or spice_path.is_symlink():
        _fail_gate(gates, "drc", "Missing or unsafe design.spice")
        return list(gates.values())

    top = spec.get("top_cell") or ""
    subckts = parse_spice_subckts(spice_path.read_text(errors="replace"))
    if not top or top not in subckts or subckts[top]["devices"] == 0:
        _fail_gate(
            gates,
            "drc",
            f"design.spice must define populated .subckt '{top}'",
            {"error": "missing_top_subckt", "top_cell": top, "found_subckts": list(subckts)},
        )
        return list(gates.values())

    expected_pins = [*spec.get("inputs", []), *spec.get("outputs", []), *(r["name"] for r in spec.get("rails", []))]
    missing_spice_pins = [p for p in expected_pins if p not in subckts[top]["pins"]]
    if missing_spice_pins:
        _fail_gate(
            gates,
            "lvs",
            f"design.spice .subckt {top} missing spec pins: {', '.join(missing_spice_pins)}",
            {"error": "missing_spice_pins", "missing_pins": missing_spice_pins},
        )
        return list(gates.values())

    rc = pdk / "libs.tech" / "magic" / f"{spec['pdk']}.magicrc"
    if not rc.is_file():
        _fail_gate(gates, "drc", f"Missing Magic rcfile for {spec['pdk']}")
        return list(gates.values())

    # 3. Magic DRC + LEF + Dual Extraction (LVS + PEX)
    tcl_script = f'''gds read /candidate/design.gds
load {top}
select top cell
drc check
drc catchup
set n [drc list count total]
puts "LOOP_DRC_COUNT=$n"
foreach {{why boxes}} [drc listall why] {{
    puts "DRC_WHY: $why :: [llength $boxes]"
    set idx 0
    foreach b $boxes {{
        if {{$idx < 8}} {{
            puts "DRC_BOX: $b"
        }}
        incr idx
    }}
}}
cd /evidence
extract all
ext2spice lvs
ext2spice -o extracted_lvs.spice
ext2spice cthresh 0 rthresh 0
ext2spice -o extracted_pex.spice
lef write design.lef
quit -noprompt
'''
    (evidence / "check.tcl").write_text(tcl_script)
    result = run("drc", ["magic", "-dnull", "-noconsole", "-rcfile", f"/pdk/{spec['pdk']}/libs.tech/magic/{spec['pdk']}.magicrc", "/evidence/check.tcl"])
    drc_log = (evidence / "drc.log").read_text(errors="replace") if (evidence / "drc.log").is_file() else ""
    drc_parsed = parse_magic_drc(drc_log)
    from visual_overlay import render_drc_overlay
    render_drc_overlay(evidence, drc_parsed)

    lvs_ext = evidence / "extracted_lvs.spice"
    pex_ext = evidence / "extracted_pex.spice"
    lef_path = evidence / "design.lef"
    lvs_sub = parse_spice_subckts(lvs_ext.read_text(errors="replace")) if lvs_ext.is_file() else {}
    pex_sub = parse_spice_subckts(pex_ext.read_text(errors="replace")) if pex_ext.is_file() else {}
    populated_lvs = top in lvs_sub and lvs_sub[top]["devices"] > 0
    populated_pex = top in pex_sub and pex_sub[top]["devices"] > 0
    lef_parsed = parse_lef(lef_path.read_text(errors="replace"), top, expected_pins) if lef_path.is_file() else {"ok": False, "missing_pins": expected_pins}

    area_budget = (spec.get("budgets") or {}).get("max_area_um2")
    area_over = bool(area_budget is not None and lef_parsed.get("area_um2") and lef_parsed["area_um2"] > float(area_budget))

    drc_ok = result["status"] == "passed" and drc_parsed["ok"] and populated_lvs and populated_pex and lef_parsed["ok"] and not area_over
    gates["drc"]["structured"] = {
        **drc_parsed,
        "lef": lef_parsed,
        "populated_lvs": populated_lvs,
        "populated_pex": populated_pex,
        "area_over_budget": area_over,
    }
    if not drc_ok:
        reasons = []
        if drc_parsed["tcl_errors"]:
            reasons.append(f"Tcl errors: {drc_parsed['tcl_errors'][:3]}")
        if drc_parsed["drc_count"] != 0:
            reasons.append(f"DRC count={drc_parsed['drc_count']}")
        if not populated_lvs or not populated_pex:
            reasons.append(f"Missing populated extracted subckt '{top}'")
        if not lef_parsed["ok"]:
            reasons.append(f"LEF check failed (missing pins: {lef_parsed.get('missing_pins')})")
        if area_over:
            reasons.append(f"Area {lef_parsed.get('area_um2')} um^2 exceeds budget {area_budget} um^2")
        gates["drc"].update(status="failed", detail="; ".join(reasons) + "\n" + drc_log[-4000:])
    else:
        gates["drc"].update(status="passed", detail=f"DRC=0; LEF size={lef_parsed['width_um']}x{lef_parsed['height_um']}um; extracted {lvs_sub[top]['devices']} devices")

    # 4. Netgen LVS
    setup = pdk / "libs.tech" / "netgen" / f"{spec['pdk']}_setup.tcl"
    if not populated_lvs or not setup.is_file() or cancel.is_set():
        _fail_gate(gates, "lvs", "Cannot run Netgen LVS without populated extracted_lvs.spice and PDK setup script")
        return list(gates.values())

    lvs_res = run(
        "lvs",
        [
            "sh",
            "-c",
            'PATH="$PATH:/usr/lib/netgen/bin" exec netgen "$@"',
            "--",
            "-batch",
            "lvs",
            f"/evidence/extracted_lvs.spice {top}",
            f"/candidate/design.spice {top}",
            f"/pdk/{spec['pdk']}/libs.tech/netgen/{spec['pdk']}_setup.tcl",
            "/evidence/lvs-result.log",
        ],
    )
    comparison = evidence / "lvs-result.log"
    lvs_log = comparison.read_text(errors="replace") if comparison.is_file() else ""
    lvs_parsed = parse_netgen_lvs(lvs_log, expected_pins=expected_pins)
    gates["lvs"]["structured"] = lvs_parsed
    if lvs_res["status"] != "passed" or not lvs_parsed["matched"]:
        gates["lvs"].update(status="failed", detail=lvs_log[-5000:] or lvs_res["detail"])
    else:
        gates["lvs"].update(
            status="passed",
            detail=f"Circuits match uniquely ({lvs_parsed['devices_c1']} devices, {lvs_parsed['nets_c1']} nets, pins matched)",
        )

    if not populated_pex or cancel.is_set():
        _fail_gate(gates, "functional", "Missing populated extracted_pex.spice")
        _fail_gate(gates, "characterization", "Missing populated extracted_pex.spice")
        return list(gates.values())

    if spec["route"] == "custom":
        from electrical import validate_electrical
        from pdk_profiles import load_profile
        try:
            profile = load_profile(config["pdk_root"], spec["pdk"], config.get("profile_path", ""))
            electrical = validate_electrical(spec, profile, spice_path.read_text(errors="replace"), pex_ext.read_text(errors="replace"))
        except (ValueError, KeyError, OSError) as exc:
            electrical = {"ok": False, "issues": [str(exc)]}
        gates["electrical"] = {"name": "electrical", "status": "passed" if electrical["ok"] else "failed", "detail": json.dumps(electrical)[-5000:], "structured": electrical}
        if not electrical["ok"]:
            return list(gates.values())

    # 5. Deterministic spec-driven ngspice functional & parasitic verification
    if expectations is None and spec.get("boolean_function"):
        expectations = build_expectations(parse_spec(spec))
    if spec["route"] == "cell" and expectations and expectations.get("mode") == "symbolic":
        _fail_gate(gates, "functional", "Boolean contract exceeds exhaustive transistor-level verification limit; no sampled pass is accepted")
        return list(gates.values())
    if spec["route"] == "custom" and spec.get("electrical_contracts") and len(spec.get("inputs", [])) > 6:
        _fail_gate(gates, "functional", "Electrical contract has more than 64 input states; exhaustive extracted verification is unavailable")
        return list(gates.values())

    pdk_spice_lib = f"/pdk/{spec['pdk']}/libs.tech/ngspice/sky130.lib.spice"
    worst_load = max(float(l) for l in (spec.get("load_ff") or [5.0]))
    first_slew = float((spec.get("slew_ns") or [0.05])[0])
    func_results = []
    func_ok = True
    max_leakage_nw = None

    if spec["route"] == "custom":
        scenarios = [(corner, None, f"corner_{idx}_{corner['process']}_s{si}_l{li}", float(slew), float(load))
                     for idx, corner in enumerate(spec["corners"])
                     for si, slew in enumerate(spec["slew_ns"])
                     for li, load in enumerate(spec["load_ff"])]
    else:
        scenarios = [(corner, None, f"corner_{idx}_{corner['process']}", first_slew, worst_load) for idx, corner in enumerate(spec["corners"])]
    if spec["route"] == "custom" and spec.get("electrical_contracts"):
        off_doms = sorted({d for c in spec["electrical_contracts"] for d in (c.get("off_domains") or [])})
        if off_doms:
            off_rails = {}
            for r in spec["rails"]:
                if r["kind"] == "power" and r["domain"] in off_doms:
                    off_rails[r["name"]] = float(r["off_voltage_v"]) if r.get("off_voltage_v") is not None else 0.0
            for si, slew in enumerate(spec["slew_ns"]):
                for li, load in enumerate(spec["load_ff"]):
                    scenarios.append((spec["corners"][0], off_rails, f"off_domain_0_s{si}_l{li}", float(slew), float(load)))

    for corner, off_rails, tag, slew, load in scenarios:
        if cancel.is_set():
            break
        try:
            cir_text, assertions, meta = build_functional_testbench(
                spec, expectations, pex_ext, pdk_spice_lib, corner, slew, load, scenario_rails=off_rails
            )
        except ValueError as exc:
            func_ok = False
            func_results.append({"scenario": tag, "ok": False, "error": str(exc)})
            continue
        cir_path = evidence / f"functional_{tag}.cir"
        cir_path.write_text(cir_text)
        sim_res = run(f"functional_{tag}", ["ngspice", "-b", f"/evidence/functional_{tag}.cir"])
        # Pop helper sub-gate key; aggregate into gates['functional']
        gates.pop(f"functional_{tag}", None)
        sim_log = (evidence / f"functional_{tag}.log").read_text(errors="replace") if (evidence / f"functional_{tag}.log").is_file() else sim_res["detail"]
        parsed = parse_functional_log(sim_log, assertions, meta["vdd_v"])
        parsed["scenario"] = tag
        if parsed.get("leakage_nw") is not None:
            max_leakage_nw = max(max_leakage_nw or 0.0, parsed["leakage_nw"])
        if sim_res["status"] != "passed" or not parsed["ok"]:
            func_ok = False
        func_results.append(parsed)

    leak_budget = (spec.get("budgets") or {}).get("max_leakage_nw")
    leak_over = bool(leak_budget is not None and max_leakage_nw is not None and max_leakage_nw > float(leak_budget))
    if leak_over:
        func_ok = False

    gates["functional"] = {
        "name": "functional",
        "status": "passed" if (func_ok and func_results) else "failed",
        "detail": json.dumps({"scenarios": func_results, "max_leakage_nw": max_leakage_nw, "leakage_over_budget": leak_over}, indent=2)[-5000:],
        "structured": {"scenarios": func_results, "max_leakage_nw": max_leakage_nw, "leakage_over_budget": leak_over},
    }
    leakage_by_corner = []
    for index in range(len(spec["corners"])):
        values = [float(r["leakage_nw"]) for r in func_results
                  if r.get("scenario", "").startswith(f"corner_{index}_") and r.get("leakage_nw") is not None]
        leakage_by_corner.append(max(values) if values else None)

    # 6. Characterization -> Liberty (.lib) -> Yosys read_liberty -> Provenance
    if cancel.is_set():
        return list(gates.values())
    try:
        char_cir, char_meta = build_characterization_testbench(spec, expectations, pex_ext, pdk_spice_lib, spec["corners"][0])
    except ValueError as exc:
        _fail_gate(gates, "characterization", str(exc))
        return list(gates.values())

    (evidence / "char.cir").write_text(char_cir)
    char_res = run("characterization", ["ngspice", "-b", "/evidence/char.cir"])
    char_log_path = evidence / "characterization.log"
    char_log = char_log_path.read_text(errors="replace") if char_log_path.is_file() else char_res["detail"]
    char_parsed = parse_characterization_log(char_log, char_meta)

    timing = spec.get("timing") or {}
    budgets = spec.get("budgets") or {}
    pts = list(char_parsed["points"].values())
    worst_delay = max((max(p["cell_rise_ns"], p["cell_fall_ns"]) for p in pts), default=0.0)
    worst_slew = max((max(p["rise_transition_ns"], p["fall_transition_ns"]) for p in pts), default=0.0)
    worst_pwr = max((p["dynamic_power_uw"] for p in pts), default=0.0)

    budget_errors = []
    if timing.get("max_delay_ns") is not None and worst_delay > float(timing["max_delay_ns"]):
        budget_errors.append(f"Worst extracted delay {worst_delay:.4f}ns > max_delay_ns {timing['max_delay_ns']}ns")
    if timing.get("max_transition_ns") is not None and worst_slew > float(timing["max_transition_ns"]):
        budget_errors.append(f"Worst extracted slew {worst_slew:.4f}ns > max_transition_ns {timing['max_transition_ns']}ns")
    if budgets.get("max_dynamic_power_uw") is not None and worst_pwr > float(budgets["max_dynamic_power_uw"]):
        budget_errors.append(f"Dynamic power {worst_pwr:.4f}uW > max_dynamic_power_uw {budgets['max_dynamic_power_uw']}uW")

    area_um2 = lef_parsed.get("area_um2") or 0.0
    lib_text = build_liberty_text(spec, char_parsed, char_meta, area_um2, leakage_by_corner[0], char_parsed.get("input_caps_ff"))
    lib_path = evidence / "design.lib"
    lib_path.write_text(lib_text)

    yosys_lib_res = run("liberty_check", ["yosys", "-p", "read_liberty -lib /evidence/design.lib"])
    gates.pop("liberty_check", None)
    prov = validate_provenance(spec, candidate, evidence)

    char_ok = (
        char_res["status"] == "passed"
        and char_parsed["ok"]
        and not budget_errors
        and yosys_lib_res["status"] == "passed"
        and prov["ok"]
        and all(value is not None for value in leakage_by_corner)
    )
    char_summary = {
        "worst_delay_ns": round(worst_delay, 5),
        "worst_transition_ns": round(worst_slew, 5),
        "worst_dynamic_power_uw": round(worst_pwr, 5),
        "input_caps_ff": char_parsed.get("input_caps_ff"),
        "budget_errors": budget_errors,
        "liberty_read_status": yosys_lib_res["status"],
        "provenance": prov,
        "corner_leakage_nw": leakage_by_corner,
    }
    corner_libs = [{"index": 0, "process": spec["corners"][0]["process"], "temperature_c": spec["corners"][0]["temperature_c"],
                    "file": "design.lib", "sha256": hashlib.sha256(lib_path.read_bytes()).hexdigest(), "ok": char_ok}]
    for index, corner in enumerate(spec["corners"][1:], start=1):
        tag = f"corner_{index}_{corner['process']}"
        try:
            cir, meta = build_characterization_testbench(spec, expectations, pex_ext, pdk_spice_lib, corner)
            (evidence / f"char_{tag}.cir").write_text(cir)
            outcome = run(f"char_{tag}", ["ngspice", "-b", f"/evidence/char_{tag}.cir"])
            gates.pop(f"char_{tag}", None)
            log = (evidence / f"char_{tag}.log").read_text(errors="replace")
            parsed = parse_characterization_log(log, meta)
            points = list(parsed["points"].values())
            delay = max((max(p["cell_rise_ns"], p["cell_fall_ns"]) for p in points), default=0.0)
            transition = max((max(p["rise_transition_ns"], p["fall_transition_ns"]) for p in points), default=0.0)
            power = max((p["dynamic_power_uw"] for p in points), default=0.0)
            errors = []
            if timing.get("max_delay_ns") is not None and delay > float(timing["max_delay_ns"]): errors.append("delay budget")
            if timing.get("max_transition_ns") is not None and transition > float(timing["max_transition_ns"]): errors.append("transition budget")
            if budgets.get("max_dynamic_power_uw") is not None and power > float(budgets["max_dynamic_power_uw"]): errors.append("power budget")
            view_path = evidence / f"design_corner_{index}.lib"
            view_path.write_text(build_liberty_text(spec, parsed, meta, area_um2, leakage_by_corner[index], parsed.get("input_caps_ff")))
            lib_check = run(f"liberty_corner_{index}", ["yosys", "-p", f"read_liberty -lib /evidence/{view_path.name}"])
            gates.pop(f"liberty_corner_{index}", None)
            corner_ok = outcome["status"] == "passed" and parsed["ok"] and not errors and lib_check["status"] == "passed"
            corner_libs.append({"index": index, "process": corner["process"], "temperature_c": corner["temperature_c"],
                                "file": view_path.name, "sha256": hashlib.sha256(view_path.read_bytes()).hexdigest(),
                                "ok": corner_ok, "worst_delay_ns": delay, "worst_transition_ns": transition, "worst_dynamic_power_uw": power,
                                "budget_errors": errors})
            char_ok &= corner_ok
        except (ValueError, KeyError, OSError) as exc:
            corner_libs.append({"index": index, "process": corner["process"], "ok": False, "error": str(exc)})
            char_ok = False
    char_summary["corner_libs"] = corner_libs
    gates["characterization"] = {
        "name": "characterization",
        "status": "passed" if char_ok else "failed",
        "detail": json.dumps(char_summary, indent=2)[-5000:],
        "structured": char_summary,
        "log": char_res.get("log"),
    }
    return list(gates.values())
