"""Real Docker smoke of the production five-tool SiliconLab path, without an LLM."""
from __future__ import annotations

import json
from pathlib import Path
import shutil
import sys
import threading

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
from agent_tools import SiliconLab
from core import defaults
from pdk_profiles import load_profile


def main():
    cfg = defaults()
    cfg["run_tools"] = True
    load_profile(cfg["pdk_root"], cfg["pdk"])
    source = ROOT / "validation" / "phase-b" / "design1_nand2_3p2x" / "iteration-01"
    root = ROOT / "validation" / "agent-lab" / "nand2-smoke"
    root.mkdir(parents=True, exist_ok=True)
    lab = SiliconLab(root, cfg, threading.Event())
    for name in ("layout.py", "design.spice"):
        shutil.copy2(source / "candidate" / name, lab.workspace / name)
    out = lab.execute_tool("run_klayout", {"script_path": "layout.py", "top_cell": "NAND2_X3_2"})
    assert out["ok"] and out["design_gds"] and out["design_oas"], out
    physical = lab.execute_tool("run_magic_lvs", {"top_cell": "NAND2_X3_2", "spice_file": "design.spice"})
    assert physical["ok"], physical
    assert physical["drc"]["drc_count"] == 0 and physical["lvs"]["matched"]
    shutil.copy2(source / "evidence" / "functional_corner_0_tt.cir", lab.workspace / "functional.cir")
    simulated = lab.execute_tool("run_sim_or_pnr", {"mode": "ngspice", "file": "functional.cir"})
    assert simulated["ok"], simulated
    print(json.dumps({"klayout": out["ok"], "drc_count": physical["drc"]["drc_count"],
                      "unique_lvs": physical["lvs"]["matched"], "ngspice_process": simulated["ok"],
                      "snapshots": len(lab.timeline)}, indent=2))


if __name__ == "__main__":
    main()
