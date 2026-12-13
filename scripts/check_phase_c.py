"""Real Docker macro acceptance probes. Generated RTL stays in Docker."""
from __future__ import annotations
import json
from pathlib import Path
import sys
import threading
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'backend'))
from core import Harness, defaults, atomic_json
from eda import run_gates
from pdk_profiles import load_profile, validate_intake

REFERENCE_ADDER='''module RIPPLE4(input [3:0] A,B, output [4:0] Y); assign Y = A+B; endmodule\n'''
CANDIDATE_ADDER='''module RIPPLE4(input [3:0] A,B, output [4:0] Y);
wire [4:0] c; assign c[0]=1'b0; genvar i;
generate for (i=0;i<4;i=i+1) begin: bit_slice
assign Y[i] = A[i] ^ B[i] ^ c[i];
assign c[i+1] = (A[i] & B[i]) | (A[i] & c[i]) | (B[i] & c[i]);
end endgenerate
assign Y[4]=c[4]; endmodule
'''
REFERENCE_COUNTER='''module COUNT4(input CLK, RESET, output reg [3:0] Q);
always @(posedge CLK) if (RESET) Q <= 4'b0000; else Q <= Q + 4'd1;
endmodule
'''
CANDIDATE_COUNTER='''module COUNT4(input CLK, RESET, output reg [3:0] Q);
always @(posedge CLK) if (RESET) Q <= 0; else Q <= {Q[3:0]} + 1'b1;
endmodule
'''

def common(top, sequential, rtl, *, max_delay=5.0):
    return {'schema_version':'1.0','route':'macro','intent':top+' synthesized macro','pdk':'sky130A','top_cell':top,
      'inputs':['CLK','RESET'] if sequential else ['A','B'],'outputs':['Q'] if sequential else ['Y'],
      'rails':[{'name':'VPWR','domain':'core','kind':'power','voltage_v':1.8,'device_family':'core_1v8','ground':'VGND'},
               {'name':'VGND','domain':'core','kind':'ground','voltage_v':0.0}],
      'device_families':['core_1v8'],'vdd':1.8,'sequential':sequential,'reference_rtl':rtl,
      'timing':{'clock_pin':'CLK','clock_period_ns':10.0,'clock_edge':'rising','setup_ns':0.1,'hold_ns':0.1} if sequential else {'max_delay_ns':max_delay},
      'pnr_config':{'library_name':'sky130_fd_sc_hd','utilization':0.35,'core_width_um':80.0,'core_height_um':80.0},
      'corners':[{'process':'tt','temperature_c':25.0,'rail_voltages':{'VPWR':1.8,'VGND':0.0}},
                 {'process':'tt','temperature_c':100.0,'rail_voltages':{'VPWR':1.8,'VGND':0.0}}],
      'slew_ns':[0.05],'load_ff':[2.0]}

def run_case(name,spec,rtl,root):
    work=root/name/'iteration-01';candidate=work/'candidate';candidate.mkdir(parents=True,exist_ok=True)
    (candidate/'design.v').write_text(rtl)
    cfg=defaults();cfg['run_tools']=True
    profile=load_profile(cfg['pdk_root'],cfg['pdk'])
    intake=validate_intake(spec,profile)
    if intake.status!='ready': raise AssertionError((name,intake.status,intake.reasons))
    (work.parent/'pdk-profile.json').write_text(json.dumps(profile))
    gates=run_gates(work,spec,cfg,threading.Event(),lambda message:print(name,message,flush=True))
    print(name,[(g['name'],g['status'],g.get('detail','')[:120]) for g in gates],flush=True)
    return {g['name']:g for g in gates}

def main():
    root=ROOT/'validation'/'phase-c';root.mkdir(exist_ok=True)
    cases=[('combinational_adder',common('RIPPLE4',False,REFERENCE_ADDER),CANDIDATE_ADDER),
           ('clocked_counter',common('COUNT4',True,REFERENCE_COUNTER),CANDIDATE_COUNTER),
           ('impossible_timing',common('RIPPLE4',False,REFERENCE_ADDER,max_delay=0.01),CANDIDATE_ADDER)]
    summary={}
    for name,spec,rtl in cases:
        gates=run_case(name,spec,rtl,root)
        summary[name]={k:{'status':v['status'],'structured':v.get('structured')} for k,v in gates.items()}
        atomic_json(root/'phase-c-progress.json',summary)
    assert all(all(g['status']=='passed' for g in summary[n].values()) for n in ('combinational_adder','clocked_counter'))
    assert summary['impossible_timing']['place_route']['status']=='passed'
    assert summary['impossible_timing']['timing']['status']=='failed'
    class FixedMacroClient:
        def __init__(self, config, cancel, on_usage): self.on_usage=on_usage;self.calls=0
        def call(self, role, task, data):
            self.calls+=1
            self.on_usage(role, {'total_tokens': 1})
            if 'Return {spec:' in task:
                return {'spec': cases[2][1], 'summary': 'Fixed impossible-timing macro contract', 'tasks': []}
            if 'Produce a candidate' in task:
                return {'summary': 'Equivalent ripple adder candidate', 'files': [{'name':'design.v','content':CANDIDATE_ADDER}]}
            if role == 'verifier':
                return {'accepted': True, 'summary': 'Behavior equivalent; timing gate is authoritative', 'issues': []}
            return {'summary':'Reviewed macro constraints', 'recommendations': [], 'risks': []}
    cfg=defaults();cfg.update(run_tools=True,max_iterations=1,workers=1,max_calls=6,wall_timeout=600)
    terminal=Harness(root/'harness_negative',lambda event:None,client_factory=FixedMacroClient).run({'prompt':'10 ps ripple adder negative control','config':cfg})
    assert terminal['status']=='verification_failed' and terminal['verified'] is False
    assert terminal['iterations'][0]['gates'][-1]['status']=='failed'
    atomic_json(root/'terminal-negative-summary.json',{'run_id':terminal['id'],'status':terminal['status'],'verified':terminal['verified'],
                                                       'timing':terminal['iterations'][0]['gates'][-1].get('structured')})
    print('MACRO PROBES PASSED',flush=True)

if __name__=='__main__': main()
