"""Custom electrical positive/negative controls with preserved Phase B evidence."""
from __future__ import annotations
import json
from pathlib import Path
import sys

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'backend'))
sys.path.insert(0,str(ROOT/'scripts'))
from core import atomic_json, defaults
from electrical import validate_electrical
from pdk_profiles import load_profile
from check_phase_b import LVLSHFT_SPEC, LVLSHFT_LAYOUT, LVLSHFT_SPICE, run_design_check

def main():
    root=ROOT/'validation'/'phase-c'
    gates,summary=run_design_check('custom_electrical',LVLSHFT_SPEC,LVLSHFT_SPICE,LVLSHFT_LAYOUT,root)
    assert all(g['status']=='passed' for g in gates), summary
    extracted=(root/'custom_electrical'/'iteration-01'/'evidence'/'extracted_pex.spice').read_text()
    profile=load_profile(defaults()['pdk_root'],'sky130A')
    bad_model=validate_electrical(LVLSHFT_SPEC,profile,LVLSHFT_SPICE.replace('sky130_fd_pr__nfet_01v8','unreviewed_nfet'),extracted)
    assert not bad_model['ok'] and any('unreviewed' in issue for issue in bad_model['issues'])
    overvoltage={**LVLSHFT_SPEC,'corners':[{'process':'tt','temperature_c':27.0,'rail_voltages':{'VDDL':1.2,'VDDH':5.0,'VGND':0.0}}]}
    bad_stress=validate_electrical(overvoltage,profile,LVLSHFT_SPICE,extracted)
    assert not bad_stress['ok'] and any('stress limit' in issue for issue in bad_stress['issues'])
    missing_pdk=False
    try: load_profile(root/'missing-pdk','sky130A')
    except (ValueError,FileNotFoundError,OSError): missing_pdk=True
    assert missing_pdk
    result={'gates':summary,'negative_unreviewed_model':bad_model,'negative_oxide_stress':bad_stress,'missing_pdk_fails_closed':missing_pdk}
    atomic_json(root/'custom-electrical-summary.json',result)
    print(json.dumps({'gates':{k:v['status'] for k,v in summary.items()},'negative_controls':True,'missing_pdk_fails_closed':missing_pdk},indent=2),flush=True)

if __name__=='__main__': main()
