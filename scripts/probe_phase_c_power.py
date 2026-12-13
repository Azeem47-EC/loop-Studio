"""Probe OpenSTA power report on an already routed matched-height design."""
from pathlib import Path
import sys
import threading
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'backend'))
from core import defaults
from eda import isolated_tool

work=ROOT/'validation'/'phase-c'/'track_exploration'/'iteration-01'/'ppa'/'H8'
sta=work/'evidence'/'sta.tcl'
text=sta.read_text()
if 'report_power' not in text:
    text=text.replace('puts "LOOP_WNS_MAX=', 'set_power_activity -input -activity 0.1\nreport_power -digits 6\nputs "LOOP_WNS_MAX=')
    sta.write_text(text)
cfg=defaults();cfg['pdk']='sky130A'
result=isolated_tool(work,cfg,['openroad','-exit','/evidence/sta.tcl'],threading.Event(),'timing')
print('status',result['status'])
print((work/'evidence'/'timing.log').read_text()[-3500:])
