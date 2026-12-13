"""Real Docker matched-height probe; preserves prior phase evidence."""
from __future__ import annotations
import json
from pathlib import Path
import sys
import threading

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'backend'))
sys.path.insert(0,str(ROOT/'scripts'))
from core import defaults, atomic_json
from eda import run_gates
from pdk_profiles import load_profile, validate_intake
from check_phase_b import NAND2_LAYOUT, NAND2_SPICE

def main():
    benchmark='module BENCH(input A,B,output Y); NAND2_X3_2 u_cell(.A(A),.B(B),.Y(Y)); endmodule\n'
    spec={"schema_version":"1.0","route":"exploration","intent":"NAND2 8/16-track matched routed PPA", "pdk":"sky130A","top_cell":"BENCH",
          "inputs":["A","B"],"outputs":["Y"],"rails":[{"name":"VPWR","domain":"core","kind":"power","voltage_v":1.8,"device_family":"core_1v8","ground":"VGND"},{"name":"VGND","domain":"core","kind":"ground","voltage_v":0.0}],
          "device_families":["core_1v8"],"vdd":1.8,"sequential":False,"timing":{"max_delay_ns":5.0,"max_transition_ns":5.0},
          "corners":[{"process":"tt","temperature_c":25.0,"rail_voltages":{"VPWR":1.8,"VGND":0.0}},{"process":"tt","temperature_c":100.0,"rail_voltages":{"VPWR":1.8,"VGND":0.0}}],"slew_ns":[0.05,0.1],"load_ff":[2.0,10.0],
          "cells":[{"name":"NAND2_X3_2","intent":"3.2x NAND2","drive_strength":3.2,"boolean_function":"!(A & B)","inputs":["A","B"],"outputs":["Y"]}],
          "track_heights":[8.0,16.0],"pnr_config":{"library_name":"sky130_fd_sc_hd","benchmark_rtl":benchmark,"benchmark_top":"BENCH","sequential":False,"max_delay_ns":5.0,"utilization":0.35,"utilization_sweep":[0.25,0.45],"core_width_um":80.0,"core_height_um":80.0}}
    cfg=defaults();cfg['run_tools']=True
    profile=load_profile(cfg['pdk_root'],cfg['pdk'])
    intake=validate_intake(spec,profile)
    assert intake.status=='ready', (intake.status,intake.reasons)
    work=ROOT/'validation'/'phase-c'/'track_exploration'/'iteration-01'
    candidate=work/'candidate';candidate.mkdir(parents=True,exist_ok=True)
    layout_with_access=NAND2_LAYOUT.replace('    cell.add_li1_pin(name, ng["gates"][idx]["pad_x"], ng["gates"][idx]["pad_y"])',
        '    cell.add_li1_pin(name, ng["gates"][idx]["pad_x"], ng["gates"][idx]["pad_y"])\n    access_x = ng["gates"][idx]["pad_x"] + (-400 if idx == 0 else 400)\n    cell.route("li1", [(ng["gates"][idx]["pad_x"], ng["gates"][idx]["pad_y"]), (access_x, ng["gates"][idx]["pad_y"])], 170)\n    cell.add_mcon(access_x, ng["gates"][idx]["pad_y"])\n    cell.add_met1_pin(name, access_x, ng["gates"][idx]["pad_y"])')
    (candidate/'H8__NAND2_X3_2__layout.py').write_text(layout_with_access)
    (candidate/'H8__NAND2_X3_2__design.spice').write_text(NAND2_SPICE)
    layout16=layout_with_access.replace('track_height=8','track_height=16').replace('y_center_nm=1950','y_center_nm=4500').replace('"Y", pg["nodes"][1]["x"], 1300','"Y", pg["nodes"][1]["x"], 2700')
    (candidate/'H16__NAND2_X3_2__layout.py').write_text(layout16)
    (candidate/'H16__NAND2_X3_2__design.spice').write_text(NAND2_SPICE)
    gates=run_gates(work,spec,cfg,threading.Event(),lambda message:print(message,flush=True))
    summary={g['name']:{'status':g['status'],'structured':g.get('structured'),'detail':g.get('detail','')[:1000]} for g in gates}
    atomic_json(ROOT/'validation'/'phase-c'/'track-exploration-summary.json',summary)
    print(json.dumps(summary,indent=2),flush=True)
    assert all(g['status']=='passed' for g in gates), 'Matched track-height exploration failed'

if __name__=='__main__':main()
