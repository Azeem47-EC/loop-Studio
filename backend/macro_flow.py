"""Trusted Yosys/OpenROAD flow for user-specified synthesized macros.
Generated RTL is executed only in the isolated Docker adapter. All acceptance
constraints and scripts here come from the validated specification and reviewed
PDK profile, never from candidate-provided SDC or testbenches.
"""
from __future__ import annotations
import hashlib
import json
from pathlib import Path
import re
from boolean_logic import Expression

_MARKER = re.compile(r'^LOOP_([A-Z0-9_]+)=([^\r\n]+)$', re.M)
_FLOAT = re.compile(r'^[-+]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][-+]?\d+)?$')


def choose_view(spec, profile, library):
    registered = profile.get('macro_libraries', {}).get(library)
    if not registered:
        raise ValueError(f'No reviewed macro library: {library}')
    chosen = []
    power = next((r for r in spec['rails'] if r['kind'] == 'power'), None)
    if not power:
        raise ValueError('Macro power rail is missing')
    ground = next((r for r in spec['rails'] if r['name'] == power['ground']), None)
    if not ground:
        raise ValueError('Macro ground rail is missing')
    for corner in spec['corners']:
        span = corner['rail_voltages'][power['name']] - corner['rail_voltages'][ground['name']]
        matches = [(name, view) for name, view in registered['views'].items()
                   if view['process'] == corner['process'] and abs(view['temperature_c'] - corner['temperature_c']) < 0.01 and abs(view['supply_v'] - span) < 0.001]
        if len(matches) != 1:
            raise ValueError(f'No unique reviewed Liberty view for {corner["process"]} {corner["temperature_c"]} C {span:g} V')
        chosen.append((corner, *matches[0]))
    return registered, chosen


def _render(tree):
    kind = tree[0]
    if kind == 'literal': return "1'b" + str(tree[1])
    if kind == 'variable': return tree[1]
    if kind == 'not': return '(~' + _render(tree[1]) + ')'
    return '(' + _render(tree[1]) + {'&':' & ', '|':' | ', '^':' ^ '}[kind] + _render(tree[2]) + ')'


def reference_rtl(spec):
    rtl = spec.get('reference_rtl') or spec.get('rtl_verilog')
    if rtl:
        return rtl
    functions = spec.get('boolean_function')
    if not functions or spec.get('sequential'):
        raise ValueError('Macro requires independent user RTL or a combinational Boolean contract')
    if isinstance(functions, str):
        functions = {spec['outputs'][0]: functions}
    top = spec['top_cell']
    ports = [*(f'input {p}' for p in spec['inputs']), *(f'output {p}' for p in spec['outputs'])]
    body = '\n'.join(f'assign {pin} = {_render(Expression(source).tree)};' for pin, source in functions.items())
    return f'module {top}({", ".join([*spec["inputs"], *spec["outputs"]])});\n' + '\n'.join(ports) + ';\n' + body + '\nendmodule\n'


def synthesis_script(spec, lib_path):
    top = spec['top_cell']
    return f'''read_verilog -sv /candidate/design.v
hierarchy -check -top {top}
synth -top {top} -noabc
dfflibmap -liberty {lib_path}
abc -liberty {lib_path}
read_liberty -lib {lib_path}
clean -purge
check -assert
write_verilog -noattr -noexpr /evidence/mapped.v
stat -liberty {lib_path}
'''


def equivalence_script(spec):
    top = spec['top_cell']
    return f'''read_verilog -sv /evidence/reference.v
hierarchy -check -top {top}
proc
flatten
opt
rename {top} gold
design -stash gold_saved
read_verilog -sv /candidate/design.v
hierarchy -check -top {top}
proc
flatten
opt
rename {top} gate
design -copy-from gold_saved gold
equiv_make gold gate equiv
hierarchy -top equiv
equiv_simple
equiv_induct -seq 8
equiv_status -assert
log LOOP_EQUIV_PASS
'''


def sdc_from_spec(spec):
    timing, pnr = spec['timing'], spec['pnr_config']
    slew = min(spec['slew_ns'])
    load = max(spec['load_ff']) / 1000.0
    if spec['sequential']:
        clock = timing['clock_pin']
        others = [p for p in spec['inputs'] if p != clock]
        lines = [f'create_clock -name loop_clock -period {timing["clock_period_ns"]:.9g} [get_ports {clock}]']
        if others:
            lines.append(f'set_input_delay {max(slew, timing["setup_ns"]):.9g} -clock loop_clock [get_ports {{{" ".join(others)}}}]')
        lines += [f'set_output_delay {max(slew, timing["hold_ns"]):.9g} -clock loop_clock [all_outputs]']
    else:
        limit = timing.get('max_delay_ns') or pnr.get('max_delay_ns')
        lines = [f'set_max_delay {limit:.9g} -from [all_inputs] -to [all_outputs]']
    lines += [f'set_input_transition {slew:.9g} [all_inputs]', f'set_load {load:.9g} [all_outputs]']
    return '\n'.join(lines) + '\n'


def openroad_script(spec, registered, views, *, timing_only=False, view_index=0, extra_lefs=(), extra_libs=()):
    pdk = spec['pdk']; top = spec['top_cell']; pnr = spec['pnr_config']
    chosen = views[view_index][2]
    lib = '/pdk/'+pdk+'/'+chosen['liberty']
    tech = '/pdk/'+pdk+'/'+registered['tech_lef']
    cell_lef = '/pdk/'+pdk+'/'+registered['cell_lef']
    additional_lefs = ''.join(f'read_lef {path}\n' for path in extra_lefs)
    additional_libs = ''.join(f'read_liberty {path}\n' for path in extra_libs)
    if timing_only:
        return f'''read_liberty {lib}
{additional_libs}read_db /evidence/routed.odb
read_sdc /evidence/constraints.sdc
set_wire_rc -signal -layer met2
set_wire_rc -clock -layer met3
estimate_parasitics -global_routing
report_checks -path_delay max
report_checks -path_delay min
set_power_activity -input -activity 0.1
report_power -digits 6
puts "LOOP_WNS_MAX=[sta::worst_slack -max]"
puts "LOOP_WNS_MIN=[sta::worst_slack -min]"
puts "LOOP_CLOCKED={int(spec['sequential'])}"
'''
    width = pnr.get('core_width_um') or 80.0
    height = pnr.get('core_height_um') or 80.0
    die_w,die_h=width+10.0,height+10.0
    cts = f'clock_tree_synthesis -buf_list {registered["clock_buffer"]}\ndetailed_placement\n' if spec['sequential'] else ''
    return f'''read_lef {tech}
read_lef -library {cell_lef}
{additional_lefs}read_liberty {lib}
{additional_libs}read_verilog /evidence/mapped.v
link_design {top}
initialize_floorplan -die_area {{0 0 {die_w:.4f} {die_h:.4f}}} -core_area {{5 5 {width+5:.4f} {height+5:.4f}}} -site {registered['site']}
make_tracks
set_wire_rc -signal -layer met2
set_wire_rc -clock -layer met3
read_sdc /evidence/constraints.sdc
place_pins -hor_layers met3 -ver_layers met2
global_placement -density {pnr['utilization']:.5f}
detailed_placement
{cts}check_placement -verbose
global_route -guide_file /evidence/route.guide
detailed_route -output_drc /evidence/route_drc.rpt
write_def /evidence/routed.def
write_db /evidence/routed.odb
set block [ord::get_db_block]
set dbu [[ord::get_db_tech] getDbUnitsPerMicron]
set area 0
set cell_count 0
foreach inst [$block getInsts] {{
  set master [$inst getMaster]
  set area [expr {{$area + [$master getWidth] * [$master getHeight]}}]
  incr cell_count
}}
puts "LOOP_CELL_COUNT=$cell_count"
puts "LOOP_AREA_UM2=[expr {{$area / double($dbu * $dbu)}}]"
puts "LOOP_ROUTE_DONE=1"
'''


def markers(log):
    return dict(_MARKER.findall(log))


def parse_route_result(log, evidence, status, *, clocked):
    marks=markers(log)
    if status != 'passed' or marks.get('ROUTE_DONE') != '1':
        return {'ok':False,'reason':'OpenROAD did not complete placement and routing'}
    for name in ('routed.odb','routed.def','route.guide'):
        path = evidence/name
        if not path.is_file() or path.stat().st_size == 0:
            return {'ok':False,'reason':f'Missing routed artifact: {name}'}
    if not (evidence/'route_drc.rpt').is_file():
        return {'ok':False,'reason':'Missing detailed-route DRC report'}
    drc = (evidence/'route_drc.rpt').read_text(errors='replace').strip()
    if drc and not re.search(r'(?i)no violations|0 violations',drc):
        return {'ok':False,'reason':'Detailed route reports violations','drc_excerpt':drc[:1000]}
    try:
        count=int(marks['CELL_COUNT']);area=float(marks['AREA_UM2'])
    except (ValueError,KeyError):
        return {'ok':False,'reason':'Missing or malformed area/cell metrics'}
    return {'ok':count>0 and area>0,'cell_count':count,'cell_area_um2':area,'clocked':clocked,'route_drc':drc[:500]}


def parse_timing_result(log, status, *, clocked):
    marks=markers(log)
    if status != 'passed' or marks.get('CLOCKED') != str(int(clocked)):
        return {'ok':False,'reason':'STA did not complete or clock mode changed'}
    try:
        maximum=float(marks['WNS_MAX']);minimum=float(marks['WNS_MIN'])
    except (ValueError,KeyError):
        return {'ok':False,'reason':'STA omitted setup or hold slack'}
    if not all(_FLOAT.fullmatch(marks[key].strip()) for key in ('WNS_MAX','WNS_MIN')):
        return {'ok':False,'reason':'STA returned nonfinite slack'}
    if maximum != maximum or minimum != minimum or abs(maximum) > 1e30 or (clocked and abs(minimum) > 1e30):
        return {'ok':False,'reason':'STA returned nonfinite slack'}
    return {'ok':maximum >= 0 and (not clocked or minimum >= 0),'setup_slack_ns':maximum,
            'hold_slack_ns':minimum if abs(minimum) <= 1e30 else None,'clocked':clocked}


def parse_power_result(log: str) -> dict:
    match = re.search(r'^Total\s+([0-9.eE+-]+)\s+([0-9.eE+-]+)\s+([0-9.eE+-]+)\s+([0-9.eE+-]+)\s+', log, re.M)
    if not match:
        return {'ok': False, 'reason': 'OpenSTA did not report total power'}
    try:
        internal, switching, leakage, total = [float(v) for v in match.groups()]
    except ValueError:
        return {'ok': False, 'reason': 'OpenSTA power values are malformed'}
    if any(v < 0 or v != v or v > 1e30 for v in (internal, switching, leakage, total)) or abs(internal + switching + leakage - total) > max(1e-15, total * 0.01):
        return {'ok': False, 'reason': 'OpenSTA power values are invalid or inconsistent'}
    return {'ok': True, 'activity': 'OpenSTA input activity 0.1', 'internal_w': internal,
            'switching_w': switching, 'leakage_w': leakage, 'total_w': total}


def provenance(spec, profile, work, registered, views):
    evidence = work/'evidence'
    inputs={'candidate_rtl':work/'candidate'/'design.v','reference_rtl':evidence/'reference.v','mapped_netlist':evidence/'mapped.v','routed_def':evidence/'routed.def','routed_db':evidence/'routed.odb','constraint':evidence/'constraints.sdc'}
    if not all(p.is_file() for p in inputs.values()):
        raise ValueError('Macro artifact provenance is incomplete')
    return {'route':'macro','kind':'synthesized_macro','top_cell':spec['top_cell'],'pdk':spec['pdk'],'library':spec['pnr_config']['library_name'],'views':[v[1] for v in views], 'profile_snapshot':profile['snapshot'], 'hashes':{k:hashlib.sha256(v.read_bytes()).hexdigest() for k,v in inputs.items()}}
