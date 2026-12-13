import json
from pathlib import Path
import sys
import threading
import zipfile
import pytest

sys.path.insert(0, str(Path(__file__).parent))
from core import Harness, ModelClient, defaults, normalize_config, preflight, read_reference, save_candidate
from eda import run_gates


from schemas import parse_spec, canonical_hash, fill_missing, expectations, PlanOutput
from pdk_profiles import load_profile, validate_intake, SupportUnavailable
from boolean_logic import Expression, expectation_table, BooleanSyntaxError
from providers import (RoleConfig, request_payload, parse_response, ProviderHTTPError, DeadlineExceeded, bounded_http)
from silicon_agent import SiliconWorkspace
from visual_overlay import render_drc_overlay
import base64
from copy import deepcopy
import time

PROFILE = json.loads((Path(__file__).parent / "profiles/sky130A.json").read_text())


def spec(**changes):
    value = {"intent": "arbitrary novel topology", "top_cell": "novel", "route": "cell", "pdk": "sky130A", "vdd": 1.8, "drive_strength": 3.2,
        "inputs": ["A", "B"], "outputs": ["Y"], "boolean_function": "!(A & B)",
        "device_families": ["core_1v8"], "rails": [
            {"name": "VPWR", "domain": "core", "kind": "power", "voltage_v": 1.8, "device_family": "core_1v8", "ground": "VGND"},
            {"name": "VGND", "domain": "core", "kind": "ground", "voltage_v": 0.0}],
        "corners": [{"process": "tt", "temperature_c": 27.0, "rail_voltages": {"VPWR": 1.8, "VGND": 0.0}}], "slew_ns": [0.1], "load_ff": [2.0]}
    value.update(changes)
    if value['route'] == 'macro':
        value.setdefault('timing', {'max_delay_ns': 1.0})
        value.setdefault('pnr_config', {'library_name':'sky130_fd_sc_hd','utilization': 0.4})
        value['corners'][0]['temperature_c']=25.0
    if value['route'] == 'exploration':
        value.setdefault('cells', [{'name': 'anything', 'intent': 'Custom boolean A and B', 'drive_strength': 2.5,'boolean_function':'A & B'}])
        value.setdefault('pnr_config', {'library_name':'sky130_fd_sc_hd','benchmark_rtl': 'module design(input A, output Y); assign Y=A; endmodule', 'benchmark_top': 'design', 'sequential': False, 'utilization':0.4, 'utilization_sweep': [0.3, 0.5], 'max_delay_ns': 1.0})
        value['corners'][0]['temperature_c']=25.0
    return value


@pytest.fixture
def reviewed_profile(monkeypatch):
    monkeypatch.setattr('core.load_profile', lambda *args: deepcopy(PROFILE))


@pytest.mark.parametrize('intent,route', [('NAND7 at 3.2x','cell'),('JKFF','cell'),('Muller C element','cell'),('invented xyz123 state circuit','cell'),('dual-rail sense amplifier','custom'),('custom topology','custom'),('arbitrary RTL macro','macro'),('track height comparison','exploration')])
def test_no_cell_family_whitelist(intent, route):
    assert preflight(spec(intent=intent, route=route), PROFILE)[0] == 'ready'


@pytest.mark.parametrize('drive', [1.1, 2.5, 3.2, 4.7, 7.6])
def test_fractional_drives(drive):
    result = validate_intake(spec(drive_strength=drive), PROFILE)
    assert result.status == 'ready' and result.spec.drive_strength == drive


def test_macro_plan_coalesces_bus_bits_to_port_names():
    raw = spec(route='macro', top_cell='CMP2', inputs=['A[1]', 'A[0]', 'B[1]', 'B[0]'], outputs=['GT', 'EQ', 'LT'],
        boolean_function=None, reference_rtl='module CMP2(input [1:0] A,B,output GT,EQ,LT); assign GT=A>B; assign EQ=A==B; assign LT=A<B; endmodule')
    planned = PlanOutput.model_validate({'spec': raw, 'summary': 'comparator', 'tasks': []})
    assert planned.spec.inputs == ['A', 'B']
    assert planned.spec.outputs == ['GT', 'EQ', 'LT']
    assert validate_intake(planned.spec, PROFILE).status == 'ready'


def test_agent_workspace_restricts_files_and_never_runs_generated_code_on_host(tmp_path):
    lab = SiliconWorkspace(tmp_path / 'step', defaults(), threading.Event(), lambda _: None)
    assert lab.execute('write_file', {'name': 'design.v', 'content': 'module X; endmodule\n'})['status'] == 'written'
    assert 'module X' in lab.execute('read_file', {'name': 'design.v'})['content']
    for name in ('../escape.py', '/tmp/escape.py', 'script.sh'):
        with pytest.raises(ValueError):
            lab.execute('write_file', {'name': name, 'content': 'x'})
    with pytest.raises(ValueError):
        lab.execute('run_sim_or_pnr', {'engine': 'bash', 'script': 'design.v'})


def test_agent_workspace_finishes_unverified_without_acceptance(tmp_path, reviewed_profile):
    class FixedAgent:
        def __init__(self, config, cancel, on_usage):
            self.calls = 0
        def call(self, role, task, data):
            self.calls += 1
            if self.calls == 1:
                return {'tool': 'write_file', 'args': {'name': 'design.v', 'content': 'module X; endmodule\n'}, 'message': 'Write RTL'}
            return {'tool': 'finish', 'args': {}, 'message': 'Candidate saved'}
    cfg = defaults()
    cfg.update(agent_mode=True, run_tools=False, max_calls=4)
    result = Harness(tmp_path / 'runs', lambda _: None, client_factory=FixedAgent).run({'prompt': 'Design a circuit', 'config': cfg})
    assert result['status'] == 'unverified' and result['verified'] is False
    assert result['mode'] == 'agent_workspace' and result['iterations'][0]['tool'] == 'write_file'


def test_drc_overlay_draws_parsed_boxes_on_layout_preview(tmp_path):
    tiny_png = 'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAusB9Y9sYmwAAAAASUVORK5CYII='
    (tmp_path / 'layout_preview.png').write_bytes(base64.b64decode(tiny_png))
    (tmp_path / 'layout_preview_bounds.json').write_text(json.dumps({'left': 0, 'bottom': 0, 'right': 10, 'top': 10}))
    out = render_drc_overlay(tmp_path, {'violations': [{'rule': 'met1 spacing', 'bboxes_um': [[1, 2, 3, 4]]}]})
    assert out is not None and 'met1 spacing' in out.read_text() and '#ef1829' in out.read_text()


def test_physics_limits_require_reviewed_profile():
    assert preflight(spec(), None)[0] == 'support_unavailable'
    value = spec(vdd=5.0)
    value['rails'][0]['voltage_v'] = 5.0
    value['corners'][0]['rail_voltages']['VPWR'] = 5.0
    assert preflight(value, PROFILE)[0] == 'physically_infeasible'
    assert preflight(spec(track_height=5.5), PROFILE)[0] == 'physically_infeasible'
    assert preflight(spec(track_height=16.0), PROFILE)[0] == 'ready'
    assert preflight(spec(pdk='other'), PROFILE)[0] == 'support_unavailable'


@pytest.mark.parametrize('value', [0.0, -1.0])
def test_invalid_electrical_values(value):
    assert preflight(spec(drive_strength=value), PROFILE)[0] == 'physically_infeasible'


@pytest.mark.parametrize('value', [float('nan'), float('inf'), True, '2.5'])
def test_strict_numbers(value):
    with pytest.raises(ValueError):
        parse_spec(spec(drive_strength=value))


def sequential_spec(**changes):
    return spec(inputs=['D','CLK','RESET'], outputs=['Q'], boolean_function={'Q':'state'}, sequential=True,
        state_contract={'kind':'edge', 'next_state':{'state':'D'}, 'initial_state':{'state':0}, 'resets':[{'signal':'RESET','active_level':1,'asynchronous':True,'values':{'state':0}}]},
        timing={'clock_pin':'CLK','clock_period_ns':10.0,'clock_edge':'rising','setup_ns':0.1,'hold_ns':0.1}, **changes)


def test_missing_inputs_and_sequential_clock():
    value = sequential_spec()
    assert preflight(value, PROFILE)[0] == 'ready'
    value['timing'].pop('clock_period_ns')
    assert 'timing.clock_period_ns' in preflight(value, PROFILE)[1]
    value = spec(rails=[])
    assert preflight(value, PROFILE)[0] == 'needs_information'
    value = spec(route='exploration', pnr_config={})
    assert 'pnr_config.benchmark_rtl' in preflight(value, PROFILE)[1]
    assert preflight(spec(route='macro', sequential=True), PROFILE)[0] == 'needs_information'


def test_boolean_parser_and_transition_contracts():
    assert Expression("A & B | !C ^ D").resolve({'A':1,'B':1,'C':1,'D':0}) == 1
    assert Expression("(A xor B)' and not C").resolve({'A':1,'B':1,'C':0}) == 1
    rows = expectations(parse_spec(sequential_spec()))['rows']
    assert all(r['next_state']['state'] == (0 if r['inputs']['RESET'] else r['inputs']['D']) for r in rows)
    assert all(r['outputs']['Q'] == 0 for r in rows if r['inputs']['RESET'])
    latch = expectation_table(['D','EN'], {'Q':'state'}, {'state':'D'}, enable='EN')
    assert all(r['next_state']['state'] == (r['inputs']['D'] if r['inputs']['EN'] else r['state']['state']) for r in latch)


@pytest.mark.parametrize('source', ["__import__('os').system('touch /tmp/never')", 'A[0]', 'A + B', '(A', 'A B', 'lambda: 1', '('*34+'A'+')'*34])
def test_boolean_rejects_code_and_malformed_input(source):
    with pytest.raises(BooleanSyntaxError):
        Expression(source)


def test_schema_hash_and_unknown_fields():
    value = spec()
    assert canonical_hash(value) == canonical_hash(dict(reversed(list(value.items()))))
    assert canonical_hash(value) != canonical_hash(spec(drive_strength=3.3))
    with pytest.raises(ValueError):
        parse_spec(spec(acceptance_criteria='always pass'))
    assert 'rails' in preflight(spec(rails=[], missing_inputs=[]), PROFILE)[1]


def test_untrusted_profile_and_file_changes_fail_closed(tmp_path, monkeypatch):
    import pdk_profiles
    profiles = tmp_path/'profiles'; profiles.mkdir()
    root = tmp_path/'pdk'; (root/'sky130A').mkdir(parents=True)
    evidence = root/'sky130A'/'rules'; evidence.write_text('reviewed')
    profile = {**PROFILE, 'files': {'rules': pdk_profiles.digest(evidence)}}
    (profiles/'sky130A.json').write_text(json.dumps(profile))
    monkeypatch.setattr(pdk_profiles, 'PROFILE_DIR', profiles)
    assert load_profile(str(root),'sky130A')['pdk'] == 'sky130A'
    evidence.write_text('changed')
    with pytest.raises(SupportUnavailable, match='differs'):
        load_profile(str(root),'sky130A')
    evidence.unlink()
    with pytest.raises(SupportUnavailable, match='unavailable'):
        load_profile(str(root),'sky130A')
    with pytest.raises(SupportUnavailable, match='No reviewed'):
        load_profile(str(root),'unreviewed')


def test_model_cannot_escape_pdk_root():
    with pytest.raises(ValueError):
        preflight(spec(pdk="../../etc"))


@pytest.mark.parametrize("filename", ["../escape.py", "/tmp/escape.py", "subdir/file.py", ".env", "run.sh"])
def test_candidate_paths_restricted(tmp_path, filename):
    with pytest.raises(ValueError):
        save_candidate(tmp_path / "candidate", {"files": [{"name": filename, "content": "test"}]})
    assert not (tmp_path / "candidate").exists()


def test_duplicate_files_rejected_before_write(tmp_path):
    with pytest.raises(ValueError):
        save_candidate(tmp_path, {"files": [{"name": "a.py", "content": "one"}, {"name": "a.py", "content": "two"}]})
    assert not (tmp_path / "a.py").exists()


def test_reference_limits_and_hash(tmp_path):
    path = tmp_path / "note.md"
    path.write_text("a" * 25000)
    result = read_reference(str(path))
    assert len(result["text"]) == 24000 and result["truncated"]
    assert len(result["sha256"]) == 64
    path.write_text("")
    with pytest.raises(ValueError, match="no extractable text"):
        read_reference(str(path))


def test_config_rejects_remote_http_credentials_and_invalid_budgets():
    for url in ("http://remote.example/v1", "https://secret@host/v1", "https://host/v1?key=secret"):
        cfg = defaults()
        cfg["roles"]["planner"]["base_url"] = url
        with pytest.raises(ValueError):
            normalize_config(cfg)
    with pytest.raises(ValueError):
        normalize_config({"max_iterations": 0})


class FakeClient:
    def __init__(self, config, cancel, on_usage):
        self.calls = 0
        self.on_usage = on_usage

    def call(self, role, task, data):
        self.calls += 1
        self.on_usage(role, {"total_tokens": 20})
        if "Return {spec:" in task:
            return {"spec": spec(), "summary": "Compiled"}
        if "Produce a candidate" in task:
            return {"summary": "Candidate generated", "files": [{"name": "design.spice", "content": ".subckt novel A Y VPWR VGND\n.ends novel\n"}]}
        if role == "verifier":
            return {"accepted": True, "summary": "Design review only", "issues": []}
        return {"summary": "Worker findings", "recommendations": [], "risks": []}


def test_full_loop_never_confuses_model_acceptance_with_signoff(tmp_path, reviewed_profile):
    events = []
    result = Harness(tmp_path, events.append, client_factory=FakeClient).run({"prompt": "Invent a novel gate", "config": {"run_tools": False}})
    assert result["status"] == "unverified" and result["verified"] is False
    assert result["calls"] == 6 and result["tokens"] == 120
    assert [e["seq"] for e in events] == list(range(1, len(events) + 1))
    root = tmp_path / result["id"]
    assert json.loads((root / "report.json").read_text())["status"] == "unverified"
    with zipfile.ZipFile(root / "bundle.zip") as archive:
        assert "iteration-01/candidate/design.spice" in archive.namelist()
        final = json.loads(archive.read("events.jsonl").decode().splitlines()[-1])
        assert final["stage"] == "answer"


def test_failed_review_exhausts_bounded_repairs(tmp_path, reviewed_profile):
    class Reject(FakeClient):
        def call(self, role, task, data):
            result = super().call(role, task, data)
            if role == "verifier":
                return {"accepted": False, "summary": "Needs repair", "issues": ["Wrong truth table"]}
            return result
    result = Harness(tmp_path, lambda e: None, client_factory=Reject).run({"prompt": "Custom gate", "config": {"max_iterations": 2}})
    assert result["status"] == "verification_failed"
    assert len(result["iterations"]) == 2


def test_model_failure_persists_honest_error(tmp_path):
    class Bad(FakeClient):
        def call(self, *args):
            raise ValueError("Provider returned invalid JSON")
    result = Harness(tmp_path, lambda e: None, client_factory=Bad).run({"prompt": "Custom gate"})
    assert result["status"] == "error" and not result["verified"]
    assert (tmp_path / result["id"] / "bundle.zip").is_file()


def test_cancelled_demo_does_not_report_success(tmp_path):
    cancel = threading.Event()
    cancel.set()
    result = Harness(tmp_path, lambda e: None, cancel).run({"prompt": "Walkthrough", "demo": True})
    assert result["status"] == "cancelled" and not result["verified"]


def test_budget_before_network_call():
    config = defaults()
    client = ModelClient(config, threading.Event(), lambda *args: None)
    client.calls = config["max_calls"]
    with pytest.raises(ValueError, match="budget exhausted"):
        client.call("planner", "test", {})


def test_tools_disabled_means_not_run(tmp_path):
    gates = run_gates(tmp_path, spec(), {"run_tools": False}, threading.Event(), lambda e: None)
    assert {g["name"] for g in gates} == {"layout", "drc", "lvs", "functional", "characterization"}
    assert all(g["status"] == "not_run" for g in gates)


def test_real_pdf_extraction(tmp_path):
    import shutil
    if not shutil.which("pdftotext"):
        pytest.skip("Poppler is not installed")
    # Tiny valid text PDF generated as a fixture, with real xref offsets.
    stream = b"BT /F1 12 Tf 72 720 Td (Circuit reference: VDD 1.8 volts) Tj ET"
    objects = [b"<< /Type /Catalog /Pages 2 0 R >>", b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>", b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>", b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>", b"<< /Length " + str(len(stream)).encode() + b" >>\nstream\n" + stream + b"\nendstream"]
    content = b"%PDF-1.4\n"
    offsets = [0]
    for i, obj in enumerate(objects, 1):
        offsets.append(len(content))
        content += f"{i} 0 obj\n".encode() + obj + b"\nendobj\n"
    xref = len(content)
    content += b"xref\n0 6\n0000000000 65535 f \n"
    content += b"".join(f"{n:010d} 00000 n \n".encode() for n in offsets[1:])
    content += f"trailer\n<< /Size 6 /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    path = tmp_path / "reference.pdf"
    path.write_bytes(content)
    result = read_reference(str(path))
    assert "VDD 1.8 volts" in result["text"]
    assert result["pdf_page_limit"] == 100


def test_subprocess_json_protocol_and_stop(tmp_path):
    import subprocess
    process = subprocess.Popen([sys.executable, str(Path(__file__).parent / "main.py"), "run", "--data", str(tmp_path)], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    process.stdin.write(json.dumps({"prompt": "Walkthrough", "demo": True}) + "\n")
    process.stdin.flush()
    first = json.loads(process.stdout.readline())
    assert first["stage"] == "intake"
    remaining, stderr = process.communicate("cancel\n", timeout=10)
    events = [json.loads(line) for line in remaining.splitlines()]
    assert process.returncode == 0, stderr
    assert events[-1]["report"]["status"] == "cancelled"
    bundle = tmp_path / "runs" / first["run_id"] / "bundle.zip"
    assert bundle.is_file()


def test_resume_fills_only_missing_inputs(tmp_path, reviewed_profile):
    class Missing(FakeClient):
        def call(self, role, task, data):
            result = super().call(role, task, data)
            if 'spec' in result:
                result['spec']['load_ff'] = []
            return result
    parent = Harness(tmp_path, lambda e: None, client_factory=Missing).run({'prompt':'Novel gate'})
    assert parent['status'] == 'needs_information'
    edited = deepcopy(parent['spec']); edited['load_ff'] = [3.0]
    result = Harness(tmp_path, lambda e: None, client_factory=FakeClient).run({'resume_from': parent['id'], 'spec': edited})
    assert result['status'] == 'unverified' and result['parent_run_id'] == parent['id']
    assert result['calls'] == 5  # No reinterpretation/planner call on resume.
    assert json.loads((tmp_path/parent['id']/'report.json').read_text())['status'] == 'needs_information'
    edited['drive_strength'] = 9.0
    rejected = Harness(tmp_path, lambda e: None, client_factory=FakeClient).run({'resume_from': parent['id'], 'spec': edited})
    assert rejected['status'] == 'error' and 'Locked constraint' in rejected['error']
    (tmp_path/parent['id']/'spec.json').write_text(json.dumps(edited))
    corrupted = Harness(tmp_path, lambda e: None, client_factory=FakeClient).run({'resume_from': parent['id'], 'spec': edited})
    assert corrupted['status'] == 'error' and 'checkpoint' in corrupted['error']


def test_empty_gate_set_cannot_verify(tmp_path, reviewed_profile, monkeypatch):
    monkeypatch.setattr('eda.run_gates', lambda *args: [])
    result = Harness(tmp_path, lambda e: None, client_factory=FakeClient).run({'prompt':'Novel gate'})
    assert result['status'] == 'error' and not result['verified']


@pytest.mark.parametrize('provider', ['chat_completions','responses','gemini','anthropic'])
def test_native_provider_payloads_and_responses(provider):
    schema = {'type':'object','properties':{'ok':{'type':'boolean'}},'required':['ok'],'additionalProperties':False}
    cfg = RoleConfig(base_url='https://api.example/v1', model='model', key_env='', provider=provider,json_mode='json_schema')
    url, payload, headers = request_payload(cfg, 'JSON only', 'task', {}, 1000, schema)
    if provider == 'chat_completions':
        assert url.endswith('/chat/completions') and payload['response_format']['json_schema']['schema'] == schema
        response = {'choices':[{'finish_reason':'stop','message':{'content':'{"ok":true}'}}]}
    elif provider == 'responses':
        assert payload['text']['format']['schema'] == schema and not payload['store']
        response = {'status':'completed','output':[{'type':'message','content':[{'type':'output_text','text':'{"ok":true}'}]}]}
    elif provider == 'gemini':
        assert url.endswith('/models/model:generateContent') and payload['generationConfig']['responseJsonSchema'] == schema
        response = {'candidates':[{'finishReason':'STOP','content':{'parts':[{'text':'{"ok":true}'}]}}]}
    else:
        assert payload['output_config']['format']['schema'] == schema and headers['anthropic-version']
        response = {'stop_reason':'end_turn','content':[{'type':'text','text':'{"ok":true}'}]}
    assert parse_response(provider, response)[0] == {'ok':True}


@pytest.mark.parametrize('provider,response', [('chat_completions',{'choices':[{'finish_reason':'length','message':{'content':'{}'}}]}), ('responses',{'status':'incomplete'}), ('gemini',{'candidates':[{'finishReason':'MAX_TOKENS'}]}), ('anthropic',{'stop_reason':'refusal'})])
def test_provider_partial_or_refused_never_accepted(provider,response):
    with pytest.raises(ValueError):
        parse_response(provider,response)


def test_retries_share_budget_and_nonretryable_errors_stop():
    config = normalize_config({'max_calls':3,'max_retries':4})
    for role in config['roles'].values():
        role.update(model='test',key_env='')
    class FastCancel:
        def is_set(self): return False
        def wait(self, seconds): return False
    attempts = []
    def retry(*args):
        attempts.append(1)
        raise ProviderHTTPError(429)
    client = ModelClient(config, FastCancel(), lambda *args: None, transport=retry)
    with pytest.raises(ValueError, match='budget exhausted'):
        client.call('planner','task',{})
    assert client.calls == len(attempts) == 3
    def unauthorized(*args): raise ProviderHTTPError(401)
    client = ModelClient(config, FastCancel(), lambda *args: None, transport=unauthorized)
    with pytest.raises(ValueError, match='401'):
        client.call('planner','task',{})
    assert client.calls == 1


def test_shared_call_budget_under_concurrency():
    from concurrent.futures import ThreadPoolExecutor
    config = normalize_config({'max_calls':3, 'max_retries':0})
    for role in config['roles'].values(): role.update(model='test',key_env='')
    def transport(*args): return {'choices':[{'finish_reason':'stop','message':{'content':'{}'}}]}
    client = ModelClient(config, threading.Event(), lambda *args:None, transport=transport)
    def call():
        try: client.call('worker','task',{}); return True
        except ValueError: return False
    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(lambda _:call(), range(8)))
    assert sum(results) == client.calls == 3


def _slow_http_worker(pipe, *args):
    time.sleep(30)


def test_wall_deadline_terminates_stuck_transport(monkeypatch):
    import providers, multiprocessing
    monkeypatch.setattr(providers, '_http_worker', _slow_http_worker)
    before = {p.pid for p in multiprocessing.active_children()}
    started = time.monotonic()
    with pytest.raises(DeadlineExceeded):
        bounded_http('https://unused.example',{}, {}, 30, started + 0.3, threading.Event())
    assert time.monotonic() - started < 2
    assert {p.pid for p in multiprocessing.active_children()} == before


def test_stop_terminates_stuck_transport(monkeypatch):
    import providers
    monkeypatch.setattr(providers, '_http_worker', _slow_http_worker)
    cancel = threading.Event(); timer = threading.Timer(0.2, cancel.set);timer.start()
    try:
        with pytest.raises(providers.Cancelled):
            bounded_http('https://unused.example', {}, {}, 30, time.monotonic()+30, cancel)
    finally: timer.cancel()


def test_strict_wire_schema_restores_maps_and_rejects_duplicates():
    from schemas import PlanOutput
    from wire_schema import provider_schema, decode_wire
    schema = PlanOutput.model_json_schema()
    wire = provider_schema(schema)
    def check(node):
        if isinstance(node, dict):
            assert 'oneOf' not in node and 'discriminator' not in node
            if node.get('type') == 'object':
                assert node['additionalProperties'] is False
                assert set(node['required']) == set(node.get('properties', {}))
            for value in node.values(): check(value)
        elif isinstance(node, list):
            for value in node: check(value)
    check(wire)
    value = {'spec': sequential_spec(), 'summary':'test', 'tasks':[]}
    value['spec']['boolean_function'] = [{'key':'Q','value':'state'}]
    value['spec']['state_contract']['next_state'] = [{'key':'state','value':'D'}]
    value['spec']['state_contract']['initial_state'] = [{'key':'state','value':0}]
    value['spec']['state_contract']['resets'][0]['values'] = [{'key':'state','value':0}]
    value['spec']['corners'][0]['rail_voltages'] = [{'key':'VPWR','value':1.8},{'key':'VGND','value':0.0}]
    decoded = PlanOutput.model_validate(decode_wire(value,schema))
    assert decoded.spec.state_contract.next_state == {'state':'D'}
    assert decoded.spec.corners[0].rail_voltages['VPWR'] == 1.8
    value['spec']['boolean_function'].append({'key':'Q','value':'!state'})
    with pytest.raises(ValueError,match='duplicate'):
        decode_wire(value,schema)


@pytest.mark.parametrize('name', ['DFF','JK','SR','T','ScanFF','Latch','MBFF','DICE','Muller','custom_state_905'])
def test_arbitrary_sequential_names_use_explicit_behavior(name):
    value = sequential_spec(intent=name, top_cell=name)
    result = validate_intake(value, PROFILE)
    assert result.status == 'ready' and result.expectations['rows']


def test_multi_rail_custom_intake_and_resume_new_ground():
    value = spec(route='custom', top_cell='novel_dual_rail', boolean_function=None)
    value['rails'] += [{'name':'VHIGH','kind':'power','domain':'io','voltage_v':5.0,'device_family':'io_5v0','ground':'GIO'}, {'name':'GIO','kind':'ground','domain':'io','voltage_v':0.0}]
    value['device_families'] += ['io_5v0']
    value['corners'][0]['rail_voltages'].update(VHIGH=5.0,GIO=0.0)
    value['electrical_contracts'] = [{'output':'Y','when':'A','domain':'io','minimum_v':4.5,'maximum_v':5.0}, {'output':'Y','when':'!A','domain':'io','minimum_v':0.0,'maximum_v':0.5}]
    assert validate_intake(value, PROFILE).status == 'ready'
    original = deepcopy(value); original['rails'].pop()
    updated = fill_missing(parse_spec(original),value)
    assert updated.rails[-1].name == 'GIO'
    original = deepcopy(value); original['rails'][0]['voltage_v'] = 1.5
    with pytest.raises(ValueError,match='Locked constraint'):
        fill_missing(parse_spec(original),value)


def test_ast_has_no_eval_or_cell_template_dispatch():
    import ast
    for name in ('core.py','schemas.py','boolean_logic.py','pdk_profiles.py','providers.py','wire_schema.py'):
        source = (Path(__file__).parent/name).read_text()
        tree = ast.parse(source)
        for node in ast.walk(tree):
            if isinstance(node,ast.Call) and isinstance(node.func,ast.Name):
                assert node.func.id not in {'eval','exec'}
            if isinstance(node,ast.If):
                test = ast.unparse(node.test)
                assert 'top_cell' not in test or name == 'schemas.py'


def test_legal_layer_grid_and_wide_boolean_contract():
    assert validate_intake(spec(spatial_constraints=[{'pin':'Y','layer':'met1','track':2.0,'offset_um':0.01}]),PROFILE).status == 'ready'
    wide = spec(inputs=[f'A{i}' for i in range(20)], boolean_function=' | '.join(f'A{i}' for i in range(20)))
    result = validate_intake(wide,PROFILE)
    assert result.status == 'ready' and result.expectations['mode'] == 'symbolic'
    assert result.expectations['rows'] is None
    assert result.expectations['symbolic']['coverage_required'] == 'all input/state assignments'


def test_constant_cell_and_fractional_labels_are_valid():
    constant = validate_intake(spec(inputs=[], boolean_function='1'), PROFILE)
    assert constant.status == 'ready' and constant.expectations['rows'][0]['outputs'] == {'Y':1}
    value = spec(route='exploration', cells=[{'name':'INVX2.5','intent':'inverter','drive_strength':2.5}])
    assert validate_intake(value, PROFILE).spec.cells[0].name == 'INVX2.5'


def test_cli_resume_revalidates_without_calling_model(tmp_path, reviewed_profile):
    import subprocess
    class Missing(FakeClient):
        def call(self, role, task, data):
            result = super().call(role,task,data)
            if 'spec' in result:
                result['spec'].update(load_ff=[], slew_ns=[])
            return result
    parent = Harness(tmp_path/'runs',lambda e:None,client_factory=Missing).run({'prompt':'Incomplete novel gate'})
    edited = deepcopy(parent['spec']);edited['load_ff'] = [2.0]
    process = subprocess.run([sys.executable,str(Path(__file__).parent/'main.py'),'resume','--data',str(tmp_path)],input=json.dumps({'resume_from':parent['id'],'spec':edited})+'\n',capture_output=True,text=True,timeout=10)
    assert process.returncode == 0, process.stderr
    events = [json.loads(line) for line in process.stdout.splitlines()]
    report = events[-1]['report']
    # This subprocess checks the real installed profile, unlike the in-process unit stub.
    assert report['status'] in ('needs_information','support_unavailable')
    assert report['calls'] == 0 and report['parent_run_id'] == parent['id']
    if report['status'] == 'needs_information':
        assert report['reasons'] == ['slew_ns']


def test_layout_helper_folding_grid_and_spatial_scoring():
    from layout_helper import CellLayout, fold_transistor, score_spatial_constraints, snap_nm, track_height_nm
    assert snap_nm(123, 5) == 125
    assert snap_nm(122, 5) == 120
    f1 = fold_transistor(2.08, max_finger_w_um=0.90)
    assert f1['nf'] == 3 and abs(f1['actual_total_w_um'] - 2.085) < 0.01
    assert track_height_nm(16, PROFILE) == 5440
    scored = score_spatial_constraints([
        {'pin': 'A', 'side': 'left', 'layer': 'met1', 'track': 3},
        {'pin': 'Y', 'side': 'right', 'layer': 'met2', 'offset_um': 1.38},
    ], 2760, 2720, PROFILE)
    assert len(scored) == 2 and scored[0]['x_nm'] < scored[1]['x_nm']
    cell = CellLayout('MAJ3_X1_5', track_height=8, width_sites=4, profile=PROFILE)
    x_act = cell.add_tap_column(0)
    grp = cell.place_mos_group('nfet', x_act + 100, 540, w_um=1.6, fingers=2, gates=['A', 'B'], poly_pad_y_nm=1120)
    assert grp['nf'] == 2 and len(grp['gates']) == 2 and cell.cell_w_nm >= 1840


def test_magic_drc_and_lef_parsers():
    from eda_parsers import parse_lef, parse_magic_drc
    ok_log = "LOOP_DRC_COUNT=0\nNo errors found.\n"
    assert parse_magic_drc(ok_log)['ok'] is True
    bad_tcl = "Error: Cell foo couldn't be read\nLOOP_DRC_COUNT=0\n"
    assert parse_magic_drc(bad_tcl)['ok'] is False
    viol_log = "LOOP_DRC_COUNT=2\nDRC_WHY: Metal1 spacing < 0.14um (met1.2) :: 2\nDRC_BOX: 200 100 220 140\n"
    parsed = parse_magic_drc(viol_log)
    assert not parsed['ok'] and parsed['drc_count'] == 2
    assert parsed['violations'][0]['rule'] == 'met1.2'
    assert parsed['violations'][0]['bboxes_um'] == [[1.0, 0.5, 1.1, 0.7]]
    lef = "MACRO mycell\n  SIZE 2.760 BY 2.720 ;\n  PIN A\n    PORT\n      LAYER li1 ;\n        RECT 0.1 0.1 0.3 0.4 ;\n    END\n  END A\nEND mycell\n"
    assert parse_lef(lef, 'mycell', ['A'])['ok'] is True
    assert parse_lef(lef, 'mycell', ['A', 'Y'])['ok'] is False


def test_netgen_lvs_parser_catches_pin_swap_and_mismatch():
    from eda_parsers import parse_netgen_lvs
    clean = """
Circuit 1 contains 4 devices, Circuit 2 contains 4 devices.
Circuit 1 contains 6 nets, Circuit 2 contains 6 nets.
Netlists match uniquely.
Result: Circuits match uniquely.
Subcircuit pins:
Circuit 1: cell |Circuit 2: cell
---------------------------------
A | A
Y | Y
VGND | VGND
VPWR | VPWR
Cell pin lists are equivalent.
"""
    assert parse_netgen_lvs(clean, ['A', 'Y', 'VGND', 'VPWR'])['matched'] is True
    swapped = clean.replace("A | A\nY | Y", "A | B **Mismatch**\nB | A **Mismatch**\nY | Y")
    parsed = parse_netgen_lvs(swapped, ['A', 'B', 'Y', 'VGND', 'VPWR'])
    assert parsed['matched'] is False and parsed['pin_mismatches']


def test_spice_verify_combinational_sequential_custom_and_provenance(tmp_path):
    from spice_verify import (
        build_characterization_testbench,
        build_functional_testbench,
        build_liberty_text,
        parse_characterization_log,
        parse_functional_log,
        validate_provenance,
    )
    from eda_parsers import parse_spice_subckts
    ext = tmp_path / 'extracted_pex.spice'
    ext.write_text(".subckt novel A B\n+ Y VGND VPWR\nX0 Y A VGND VGND sky130_fd_pr__nfet_01v8 w=0.65 l=0.15\n.ends\n")
    subckts = parse_spice_subckts(ext.read_text())
    assert subckts['novel']['pins'] == ['A', 'B', 'Y', 'VGND', 'VPWR'] and subckts['novel']['devices'] == 1
    sp = spec()
    exp = expectations(parse_spec(sp))
    cir, assertions, meta = build_functional_testbench(sp, exp, ext, '/pdk/sky130A/libs.tech/ngspice/sky130.lib.spice', sp['corners'][0], 0.05, 2.0)
    assert 'Xdut in_A in_B out_Y rail_VGND rail_VPWR novel' in cir and len(assertions) == 4
    good_log = "ngspice-42\n" + "\n".join(f"LOOP_MEAS chk_{i}={1.8 if a['expected_bit'] else 0.0}" for i, a in enumerate(assertions)) + "\nLOOP_ILEAK=-1e-11\n"
    assert parse_functional_log(good_log, assertions, 1.8)['ok'] is True
    bad_log = good_log.replace("chk_0=1.8", "chk_0=0.05")
    assert parse_functional_log(bad_log, assertions, 1.8)['ok'] is False

    # Sequential testbench generation
    seq = sequential_spec(top_cell='seq_dff')
    ext_seq = tmp_path / 'seq_pex.spice'
    ext_seq.write_text(".subckt seq_dff D CLK RESET Q VGND VPWR\nX0 Q D VGND VGND sky130_fd_pr__nfet_01v8 w=0.5 l=0.15\n.ends\n")
    seq_cir, seq_assert, _ = build_functional_testbench(seq, expectations(parse_spec(seq)), ext_seq, '/pdk/sky130.lib.spice', seq['corners'][0], 0.05, 2.0)
    assert 'Xdut in_D in_CLK in_RESET out_Q rail_VGND rail_VPWR seq_dff' in seq_cir and len(seq_assert) >= 2

    # Custom multi-rail contract + off_domains testbench generation
    cust = spec(route='custom', top_cell='iso_cell', inputs=['A', 'ISO'], outputs=['Y'], boolean_function=None)
    cust['rails'].append({'name': 'VDDSW', 'domain': 'sw', 'kind': 'power', 'voltage_v': 1.8, 'off_voltage_v': 0.0, 'device_family': 'core_1v8', 'ground': 'VGND'})
    cust['corners'][0]['rail_voltages']['VDDSW'] = 1.8
    cust['electrical_contracts'] = [
        {'output': 'Y', 'when': 'A & !ISO', 'domain': 'core', 'minimum_v': 1.65, 'maximum_v': 1.85},
        {'output': 'Y', 'when': 'ISO', 'domain': 'core', 'minimum_v': -0.05, 'maximum_v': 0.15, 'off_domains': ['sw']},
    ]
    ext_cust = tmp_path / 'cust_pex.spice'
    ext_cust.write_text(".subckt iso_cell A ISO Y VGND VPWR VDDSW\nX0 Y A VGND VGND sky130_fd_pr__nfet_01v8 w=0.5 l=0.15\n.ends\n")
    c_cir, c_assert, _ = build_functional_testbench(cust, None, ext_cust, '/pdk/sky130.lib.spice', cust['corners'][0], 0.05, 2.0, scenario_rails={'VDDSW': 0.0})
    assert 'V_VDDSW rail_VDDSW 0 DC 0.0' in c_cir and len(c_assert) >= 1

    # Characterization + Liberty + Provenance check
    char_cir, char_meta = build_characterization_testbench(sp, exp, ext, '/pdk/sky130.lib.spice', sp['corners'][0])
    assert 'CHAR_PT' in char_cir and 'CHAR_CIN' in char_cir
    char_parsed = parse_characterization_log("CHAR_PT slew=0.1n load=2f tpd_lh=5e-11 tpd_hl=4e-11 rise_t=3e-11 fall_t=2e-11 idd_avg=1e-6\nCHAR_CIN pin=A cap_f=1.5e-15\nCHAR_CIN pin=B cap_f=1.6e-15\n", char_meta)
    assert char_parsed['ok'] and char_parsed['input_caps_ff']['A'] == 1.5
    lib_txt = build_liberty_text(sp, char_parsed, char_meta, 7.5072, 0.02, char_parsed['input_caps_ff'])
    assert 'cell(novel)' in lib_txt and 'pg_pin(VPWR)' in lib_txt

    cand = tmp_path / 'cand'; cand.mkdir()
    ev = tmp_path / 'ev'; ev.mkdir()
    (cand / 'design.spice').write_text(ext.read_text())
    (cand / 'design.gds').write_bytes(b'gds')
    (cand / 'design.oas').write_bytes(b'oas')
    (ev / 'extracted_lvs.spice').write_text(ext.read_text())
    (ev / 'extracted_pex.spice').write_text(ext.read_text())
    (ev / 'design.lef').write_text("MACRO novel\n  SIZE 2.760 BY 2.720 ;\n  PIN A\n    PORT\n      LAYER li1 ;\n        RECT 0 0 1 1 ;\n    END\n  END A\n  PIN B\n    PORT\n      LAYER li1 ;\n        RECT 0 0 1 1 ;\n    END\n  END B\n  PIN Y\n    PORT\n      LAYER met1 ;\n        RECT 0 0 1 1 ;\n    END\n  END Y\n  PIN VPWR\n    PORT\n      LAYER met1 ;\n        RECT 0 0 1 1 ;\n    END\n  END VPWR\n  PIN VGND\n    PORT\n      LAYER met1 ;\n        RECT 0 0 1 1 ;\n    END\n  END VGND\nEND novel\n")
    (ev / 'design.lib').write_text(lib_txt)
    prov = validate_provenance(sp, cand, ev)
    assert prov['ok'] is True and len(prov['hashes']) == 7
    (ev / 'design.lib').write_text(lib_txt.replace('area : 7.507200', 'area : 99.000000'))
    assert validate_provenance(sp, cand, ev)['ok'] is False


def test_closed_loop_repair_reaches_verified_with_mocked_eda(tmp_path, reviewed_profile, monkeypatch):
    call_count = {'n': 0}
    def fake_run_gates(work, spec_obj, config, cancel, emit, expectations=None):
        call_count['n'] += 1
        if call_count['n'] == 1:
            return [
                {'name': 'layout', 'status': 'passed', 'detail': 'ok'},
                {'name': 'drc', 'status': 'failed', 'detail': 'DRC=1', 'structured': {'drc_count': 1, 'violations': [{'rule': 'met1.1'}]}},
                {'name': 'lvs', 'status': 'not_run', 'detail': 'skipped'},
                {'name': 'functional', 'status': 'not_run', 'detail': 'skipped'},
                {'name': 'characterization', 'status': 'not_run', 'detail': 'skipped'},
            ]
        return [{'name': g, 'status': 'passed', 'detail': 'ok'} for g in ('layout', 'drc', 'lvs', 'functional', 'characterization')]

    monkeypatch.setattr('eda.run_gates', fake_run_gates)
    seen_feedback = []
    class RepairClient(FakeClient):
        def call(self, role, task, data):
            if 'Produce a candidate' in task:
                seen_feedback.append(data.get('feedback'))
            return super().call(role, task, data)
    result = Harness(tmp_path, lambda e: None, client_factory=RepairClient).run({'prompt': 'Design novel gate', 'config': {'run_tools': True, 'max_iterations': 2}})
    assert result['status'] == 'verified' and result['verified'] is True
    assert len(result['iterations']) == 2
    assert seen_feedback[1][1]['structured']['drc_count'] == 1


def test_phase_c_macro_parsers_require_real_route_and_clock_paths(tmp_path):
    from macro_flow import parse_power_result, parse_route_result, parse_timing_result
    for name in ('routed.odb', 'routed.def', 'route.guide'):
        (tmp_path / name).write_text('artifact')
    (tmp_path / 'route_drc.rpt').write_text('')
    routed = parse_route_result('LOOP_CELL_COUNT=15\nLOOP_AREA_UM2=105.1\nLOOP_ROUTE_DONE=1\n', tmp_path, 'passed', clocked=False)
    assert routed['ok'] and routed['cell_count'] == 15
    assert not parse_route_result('LOOP_ROUTE_DONE=1\n', tmp_path, 'passed', clocked=False)['ok']
    assert parse_timing_result('LOOP_WNS_MAX=1.2\nLOOP_WNS_MIN=0.2\nLOOP_CLOCKED=1\n', 'passed', clocked=True)['ok']
    assert not parse_timing_result('LOOP_WNS_MAX=1.2\nLOOP_WNS_MIN=1e39\nLOOP_CLOCKED=1\n', 'passed', clocked=True)['ok']
    assert not parse_timing_result('LOOP_WNS_MAX=-0.7\nLOOP_WNS_MIN=1e39\nLOOP_CLOCKED=0\n', 'passed', clocked=False)['ok']
    assert parse_power_result('Total 0.0 1.0e-12 3.0e-12 4.0e-12 100.0%\n')['ok']
    assert not parse_power_result('Total 0.0 1.0e-12 3.0e-12 9.0e-12 100.0%\n')['ok']


def test_phase_c_exploration_names_and_placement_contract():
    from exploration_flow import candidate_names, child_spec, placement_lef
    assert candidate_names('NEW_GATE_X2_5', 16) == ('H16__NEW_GATE_X2_5__layout.py', 'H16__NEW_GATE_X2_5__design.spice')
    parent = spec(route='exploration', top_cell='BENCH', inputs=['A', 'B'], outputs=['Y'])
    child = child_spec(parent, {'name':'NEW_GATE_X2_5','intent':'novel NAND','drive_strength':2.5,'boolean_function':'!(A & B)'}, 16)
    assert child['top_cell'] == 'NEW_GATE_X2_5' and child['drive_strength'] == 2.5 and child['track_height'] == 16
    seq = child_spec(parent, {'name':'NEW_SEQ','intent':'novel state cell','drive_strength':1.0,'sequential':True,
                              'boolean_function':'A & B'}, 8)
    assert validate_intake(seq, PROFILE).status == 'needs_information'
    lef='MACRO NEW_GATE_X2_5\n  CLASS BLOCK ;\n  SIZE 2.760 BY 5.440 ;\nEND NEW_GATE_X2_5\n'
    profile={'site':{'height_um':2.72},'track_convention':{'site_tracks':8},'macro_libraries':{'sky130_fd_sc_hd':{'placement_sites_by_tracks':{'8':'unithd','16':'unithddbl'}}}}
    placed=placement_lef(lef,'NEW_GATE_X2_5',16,profile,'sky130_fd_sc_hd')
    assert 'CLASS CORE' in placed and 'SITE unithddbl' in placed
    with pytest.raises(ValueError): placement_lef(lef,'NEW_GATE_X2_5',24,profile,'sky130_fd_sc_hd')


def test_phase_c_custom_stress_fails_closed():
    from electrical import validate_electrical
    profile={'device_families':{'core_1v8':{'models':['sky130_fd_pr__nfet_01v8','sky130_fd_pr__pfet_01v8'],'max_supply_span_v':1.95,
                                        'nfet':{'vbs':[-1.95,0.3]},'pfet':{'vbs':[-0.1,1.95]}}}}
    raw={'top_cell':'LEVEL','rails':[{'name':'VDDL','kind':'power'},{'name':'VDDH','kind':'power'},{'name':'VGND','kind':'ground'}],
         'device_families':['core_1v8'],'corners':[{'rail_voltages':{'VDDL':1.2,'VDDH':1.8,'VGND':0.0}}]}
    spice='.subckt LEVEL A Y VGND VDDL VDDH\nX0 Y A VGND VGND sky130_fd_pr__nfet_01v8 w=0.5 l=0.15\nX1 Y A VDDL VDDL sky130_fd_pr__pfet_01v8 w=0.5 l=0.15\nX2 Y A VDDH VDDH sky130_fd_pr__pfet_01v8 w=0.5 l=0.15\n.ends\n'
    assert validate_electrical(raw,profile,spice,spice)['ok']
    bad=validate_electrical(raw,profile,spice.replace('sky130_fd_pr__nfet_01v8','unknown_fet'),spice)
    assert not bad['ok'] and any('unreviewed' in x for x in bad['issues'])
    high={**raw,'corners':[{'rail_voltages':{'VDDL':1.2,'VDDH':5.0,'VGND':0.0}}]}
    assert not validate_electrical(high,profile,spice,spice)['ok']


def test_schema_strips_matching_output_assignment():
    parsed = parse_spec(spec(boolean_function="Y = (A & B) | !A", corners=[{"process": "typical", "temperature_c": 25.0, "rail_voltages": {"VPWR": 1.8, "VGND": 0.0}}]))
    assert parsed.boolean_function == "(A & B) | !A"
    assert parsed.corners[0].process == "tt"
    with pytest.raises(ValueError):
        parse_spec(spec(boolean_function="Z = A & B"))


def test_model_client_paces_calls_and_can_revert():
    waits = []
    class RecordingCancel:
        def is_set(self): return False
        def wait(self, seconds):
            waits.append(round(seconds, 3))
            return False
    cfg_paced = normalize_config({'min_call_interval_s': 13, 'max_calls': 6})
    for role in cfg_paced['roles'].values():
        role.update(model='test', key_env='')
    client = ModelClient(cfg_paced, RecordingCancel(), lambda *args: None, transport=lambda *a: {'choices': [{'finish_reason': 'stop', 'message': {'content': '{"ok":true}'}}]})
    client.call('planner', 't1', {})
    client.call('worker', 't2', {})
    client.call('verifier', 't3', {})
    assert len(waits) == 2 and all(w > 12.0 for w in waits)
    waits.clear()
    cfg_fast = normalize_config({'min_call_interval_s': 0, 'max_calls': 6})
    for role in cfg_fast['roles'].values():
        role.update(model='test', key_env='')
    fast = ModelClient(cfg_fast, RecordingCancel(), lambda *args: None, transport=lambda *a: {'choices': [{'finish_reason': 'stop', 'message': {'content': '{"ok":true}'}}]})
    fast.call('planner', 't1', {})
    fast.call('worker', 't2', {})
    assert waits == []


def test_collect_artifacts_and_previews(tmp_path):
    from core import collect_artifacts
    it = tmp_path / "iteration-01"
    cand = it / "candidate"
    ev = it / "evidence"
    cand.mkdir(parents=True)
    ev.mkdir(parents=True)
    (cand / "design.v").write_text("module TOP; endmodule\n")
    (ev / "routed.gds").write_bytes(b"gdsbytes")
    (ev / "layout_preview.png").write_bytes(b"\x89PNG\r\n\x1a\nfake")
    files, previews, primary_gds = collect_artifacts(tmp_path, {})
    assert "iteration-01/evidence/routed.gds" in files
    assert primary_gds == "iteration-01/evidence/routed.gds"
    assert len(previews) == 1
    assert previews[0]["data_url"].startswith("data:image/png;base64,")
    assert previews[0]["gds"] == "iteration-01/evidence/routed.gds"
