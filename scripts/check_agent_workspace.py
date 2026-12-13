"""Real Docker smoke for the five-tool workspace using a saved Phase B circuit fixture."""
from __future__ import annotations

import json
from pathlib import Path
import shutil
import sys
import threading

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
from core import defaults
from pdk_profiles import load_profile
from silicon_agent import SiliconWorkspace


def main():
    cfg = defaults()
    cfg["run_tools"] = True
    profile = load_profile(cfg["pdk_root"], cfg["pdk"])
    source = ROOT / "validation" / "phase-b" / "design1_nand2_3p2x" / "iteration-01" / "candidate"
    parent = ROOT / "validation" / "agent-workspace" / "nand2-smoke"
    parent.mkdir(parents=True, exist_ok=True)
    (parent / "pdk-profile.json").write_text(json.dumps(profile))
    work = parent / "iteration-01"
    lab = SiliconWorkspace(work, cfg, threading.Event(), print)
    for name in ("layout.py", "design.spice"):
        shutil.copy2(source / name, lab.candidate / name)
    layout = lab.run_klayout()
    assert layout["status"] == "passed", layout
    physical = lab.run_magic_lvs(top_cell="NAND2_X3_2")
    assert physical["status"] == "passed", physical
    assert physical["drc"]["drc_count"] == 0 and physical["lvs"]["matched"]
    shutil.copy2(source.parent / "evidence" / "functional_corner_0_tt.cir", lab.candidate / "functional.cir")
    simulation = lab.run_sim_or_pnr(engine="ngspice", script="functional.cir")
    assert simulation["status"] == "passed", simulation
    print(json.dumps({"layout": layout["status"], "drc": physical["drc"]["drc_count"],
                      "unique_lvs": physical["lvs"]["matched"], "ngspice_process": simulation["status"]}, indent=2))


if __name__ == "__main__":
    main()
