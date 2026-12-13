from __future__ import annotations

import json
import re
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

from bridge import (
    Recorder,
    _compute_verified,
    analyze_eco_report,
    build_model_config,
    cmd_run,
    collect_artifacts,
    normalize_config,
    normalize_targets,
)
from code_agent import run_silicon_agent
from eda_sandbox import DockerEDASandbox
from failure_memory import FailureMemory
from llm_client import ModelConfig, ResilientLLMClient, extract_json_lenient
from silicon_dsl import SiliconCell, load_rules, render_png_preview, render_svg_preview
from sizing_opt import optimize_device_widths, optimize_width_scale


class FailureMemoryTests(unittest.TestCase):
    def test_record_and_retrieve(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            memory = FailureMemory(Path(tmp) / "failure_memory.db")
            memory.record_fix("sky130A", "magic", "R.1", "metal spacing violation", "increase met1 spacing", "route_track(...)")
            hits = memory.retrieve("sky130A", "metal spacing violation on met1")
            self.assertEqual(len(hits), 1)
            self.assertEqual(hits[0]["fix_summary"], "increase met1 spacing")
            self.assertIn("Verified Past Fixes", memory.format_for_prompt("sky130A", "metal spacing"))
            self.assertEqual(memory.retrieve("gf180", "metal spacing"), [])
            memory.record_fix("sky130A", "magic", "R.2", "li1 spacing", "moved li1", "route_net()", "bad spacing snippet")
            hit = memory.retrieve("sky130A", "li1 spacing")
            self.assertTrue(hit)
            self.assertEqual(hit[0]["bad_snippet"], "bad spacing snippet")


class JsonTests(unittest.TestCase):
    def test_gemini_requests_json_and_ignores_thought_parts(self) -> None:
        client = ResilientLLMClient(ModelConfig(model="gemini-4-hydrogen"))
        payloads: list[dict] = []

        def fake_post(_url: str, payload: dict, _headers: dict, _timeout: int) -> dict:
            payloads.append(payload)
            return {"candidates": [{"content": {"parts": [
                {"text": "internal thought", "thought": True},
                {"text": '{"action":"finish","args":{}}'},
            ]}}]}

        with mock.patch.object(client, "_api_key", return_value="dummy"), mock.patch.object(client, "_post_json", side_effect=fake_post):
            text = client._call_gemini("gemini-4-hydrogen", "system", [{"role": "user", "content": "task"}], None)
        self.assertEqual(payloads[0]["generationConfig"]["responseMimeType"], "application/json")
        self.assertEqual(extract_json_lenient(text)["action"], "finish")

    def test_fenced_json(self) -> None:
        self.assertEqual(extract_json_lenient('```json\n{"action":"finish"}\n```')["action"], "finish")

    def test_prose_json(self) -> None:
        parsed = extract_json_lenient('Here is the plan {"thought":"ok","action":"run_klayout","args":{}} done')
        self.assertEqual(parsed["action"], "run_klayout")

    def test_invalid_fallback(self) -> None:
        parsed = extract_json_lenient("not json at all")
        self.assertEqual(parsed["action"], "parse_fallback")


class SiliconDSLTests(unittest.TestCase):
    def test_cell_geometry_and_svg(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)
            cell = SiliconCell("nand2_x2")
            cell.place_fet("pmos", "A", "VDD", "Y", 1.0)
            cell.place_fet("nmos", "A", "VSS", "Y", 0.65)
            width = cell.finalize_rails_and_taps()
            self.assertGreater(width, 0)
            geom = Path(cell.export_geometry(out))
            data = json.loads(geom.read_text())
            self.assertEqual(data["name"], "nand2_x2")
            self.assertTrue(any(rc["layer"] == "poly" for rc in data["rects"]))
            svg = render_svg_preview(geom, out / "preview.svg", [{"bbox": [0.1, 0.1, 0.5, 0.5]}])
            text = Path(svg).read_text()
            self.assertIn("<svg", text)
            self.assertIn("#ff0033", text)
            self.assertIn("nand2_x2", text)
            png = Path(render_png_preview(geom, out / "preview.png"))
            self.assertEqual(png.read_bytes()[:8], b"\x89PNG\r\n\x1a\n")

    def test_pdk_profiles_and_high_level_helpers(self) -> None:
        self.assertEqual(load_rules("gf180")["pdk"], "gf180mcuD")
        self.assertEqual(load_rules("asap7")["pdk"], "asap7")
        with tempfile.TemporaryDirectory() as tmp:
            cell = SiliconCell("inv_gf", rules=load_rules("gf180"))
            cell.place_pmos("A", "VDD", "Y", 1.0)
            cell.place_nmos("A", "VSS", "Y", 0.7)
            self.assertTrue(cell.route_net("Y")["ok"])
            self.assertTrue(cell.pin("Y")["ok"])
            cell.add_taps()
            spice = Path(cell.export_spice(tmp))
            text = spice.read_text()
            self.assertIn(".subckt inv_gf", text)
            self.assertIn("gf180mcu_fd_pr__pfet_3v3", text)
            self.assertIn("W=1u", text)
            geom = cell.export_geometry(tmp)
            self.assertEqual(json.loads(Path(geom).read_text())["pdk"], "gf180mcuD")


class ModelConfigTests(unittest.TestCase):
    def test_gemini_normalization(self) -> None:
        cfg = normalize_config({
            "roles": {"planner": {"provider": "gemini", "model": "gemini-2.5-pro", "base_url": "https://generativelanguage.googleapis.com/v1beta/openai", "key_env": "GEMINI_API_KEY"}},
            "timeout": 60,
            "max_retries": 3,
        })
        model = build_model_config(cfg)
        self.assertEqual(model.provider, "gemini")
        self.assertEqual(model.base_url, "https://generativelanguage.googleapis.com/v1beta")
        self.assertEqual(model.api_key_env, "GEMINI_API_KEY")

    def test_role_fallback_model_is_used(self) -> None:
        cfg = normalize_config({"roles": {"planner": {"provider": "gemini", "model": "primary", "fallback_model": "backup", "base_url": "https://generativelanguage.googleapis.com/v1beta/openai", "key_env": "GEMINI_API_KEY"}}})
        model = build_model_config(cfg)
        self.assertEqual(model.fallback_models, ["backup"])

    def test_anthropic_and_responses_preserve_provider(self) -> None:
        anthropic = normalize_config({"roles": {"planner": {"provider": "anthropic", "model": "claude", "base_url": "https://api.anthropic.com/v1", "key_env": "ANTHROPIC_API_KEY"}}})
        self.assertEqual(build_model_config(anthropic).provider, "anthropic")
        responses = normalize_config({"roles": {"planner": {"provider": "responses", "model": "gpt", "base_url": "https://api.openai.com/v1", "key_env": "OPENAI_API_KEY"}}})
        self.assertEqual(build_model_config(responses).provider, "responses")

    def test_openai_compatible(self) -> None:
        cfg = normalize_config({"roles": {"planner": {"provider": "chat_completions", "model": "qwen", "base_url": "http://localhost:11434/v1", "key_env": ""}}})
        model = build_model_config(cfg)
        self.assertEqual(model.provider, "openai_compatible")
        self.assertEqual(model.base_url, "http://localhost:11434/v1")
        self.assertIsInstance(model, ModelConfig)


class VerificationEvidenceTests(unittest.TestCase):
    def test_only_real_evidence_verifies(self) -> None:
        ok, _ = _compute_verified([{"action": "run_magic_lvs", "result": {"ok": True, "drc_count": 0, "lvs_match": True}}])
        self.assertTrue(ok)
        bad, _ = _compute_verified([{"action": "run_magic_lvs", "result": {"ok": True, "drc_count": 3, "lvs_match": True}}])
        self.assertFalse(bad)
        bad2, _ = _compute_verified([{"action": "run_klayout", "result": {"ok": True}}])
        self.assertFalse(bad2)
        macro, _ = _compute_verified([{"action": "run_yosys_openroad", "result": {"ok": True}}])
        self.assertTrue(macro)


class ChipInputTests(unittest.TestCase):
    def test_eco_report_analysis(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            report = Path(tmp) / "timing.rpt"
            report.write_text(
                "worst slack (max) = -0.125 ns\nVIOLATED path through sky130_fd_sc_hd__inv_2\n",
                encoding="utf-8",
            )
            analysis = analyze_eco_report(str(report))
        assert analysis is not None
        self.assertEqual(analysis["worst_slack_ns"], -0.125)
        self.assertTrue(any("inv_2" in cell for cell in analysis["failing_cells"]))
        self.assertEqual(normalize_targets({"area": 70, "speed": 90, "power": 20}), {"area": 70, "speed": 90, "power": 20})


class CodeAgentLoopTests(unittest.TestCase):
    def test_gds_is_checked_and_failed_check_forces_repair_without_loop_budget(self) -> None:
        class FakeLLM:
            def __init__(self, *args, **kwargs) -> None:
                self.responses = [
                    {"action": "write_files", "args": {"files": {"layout.py": "first", "circuit.spice": "golden"}}},
                    {"action": "run_klayout", "args": {}},
                    {"action": "finish", "args": {"status": "verified"}},
                    {"action": "write_files", "args": {"files": {"layout.py": "repaired"}}},
                    {"action": "run_klayout", "args": {}},
                    {"action": "finish", "args": {"status": "verified", "summary": "done"}},
                ]

            def chat(self, *args, **kwargs) -> str:
                return json.dumps(self.responses.pop(0))

        class FakeSandbox:
            checks = 0

            def __init__(self, *args, **kwargs) -> None:
                pass

            def run_klayout(self, work: Path, script: str) -> dict:
                (work / "cell.gds").write_bytes((work / "layout.py").read_bytes())
                return {"ok": True, "gds_files": ["cell.gds"]}

            def run_magic_drc_lvs(self, work: Path, cell: str, golden: str) -> dict:
                self.checks += 1
                return {"ok": self.checks == 2, "drc_count": 0 if self.checks == 2 else 1, "lvs_match": self.checks == 2}

        events = []
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch("code_agent.ResilientLLMClient", FakeLLM), mock.patch("code_agent.DockerEDASandbox", FakeSandbox):
                evidence = run_silicon_agent("test cell", Path(tmp), max_steps=None, max_calls=None, wall_timeout=None, on_event=events.append)
            self.assertEqual(evidence["status"], "verified")
            self.assertIsNone(evidence["budget"]["step_limit"])
            checks = [s for s in evidence["steps"] if s["action"] == "run_magic_lvs"]
            self.assertEqual([s["result"]["ok"] for s in checks], [False, True])
            self.assertTrue(any(e.get("action") == "finish" and e.get("ok") is False for e in events))
            self.assertTrue(_compute_verified(evidence["steps"], Path(tmp))[0])

    def test_write_read_file_actions(self) -> None:
        class FakeLLM:
            def __init__(self, *args, **kwargs) -> None:
                self.responses = [
                    json.dumps({"thought": "write", "action": "write_files", "args": {"files": {"layout.py": "hello"}}}),
                    json.dumps({"thought": "read", "action": "read_file", "args": {"name": "layout.py"}}),
                    json.dumps({"thought": "stop", "action": "finish", "args": {"status": "verification_failed", "summary": "done"}}),
                ]

            def chat(self, *args, **kwargs) -> str:
                return self.responses.pop(0)

        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch("code_agent.ResilientLLMClient", FakeLLM):
                evidence = run_silicon_agent("test cell", Path(tmp), max_steps=4, on_event=lambda event: None)
        self.assertEqual(evidence["status"], "verification_failed")
        read_steps = [step for step in evidence["steps"] if step["action"] == "read_file"]
        self.assertEqual(read_steps[0]["result"]["content"], "hello")

    def test_disabled_tools_are_not_executed(self) -> None:
        class FakeLLM:
            def __init__(self, *args, **kwargs) -> None:
                self.responses = [
                    json.dumps({"thought": "tool", "action": "run_klayout", "args": {"script": "layout.py"}}),
                    json.dumps({"thought": "stop", "action": "finish", "args": {"status": "verification_failed", "summary": "tools off"}}),
                ]

            def chat(self, *args, **kwargs) -> str:
                return self.responses.pop(0)

        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch("code_agent.ResilientLLMClient", FakeLLM):
                evidence = run_silicon_agent("test", Path(tmp), max_steps=4, run_tools=False, on_event=lambda event: None)
        tool_steps = [step for step in evidence["steps"] if step["action"] == "run_klayout"]
        self.assertFalse(tool_steps[0]["result"]["ok"])
        self.assertIn("disabled", tool_steps[0]["result"]["error"])
        self.assertFalse(evidence["budget"]["tools_enabled"])


class SandboxTests(unittest.TestCase):
    def test_ngspice_spiceinit_and_measurement_parse(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            (work / "tb.spice").write_text("* tb\n", encoding="utf-8")
            completed = mock.Mock(returncode=0, stdout="tpd_avg = 1.25e-10\n", stderr="")
            with mock.patch("eda_sandbox.subprocess.run", return_value=completed) as run:
                sandbox = DockerEDASandbox(pdk_host_dir=tmp)
                result = sandbox.run_ngspice(work, "tb.spice")
            self.assertTrue(result["ok"])
            self.assertAlmostEqual(result["measurements"]["tpd_avg"], 1.25e-10)
            self.assertEqual((work / ".spiceinit").read_text(), "set ngbehavior=hsa\nset ng_nomodcheck\n")
            cmd = run.call_args.args[0]
            self.assertIn("--network=none", cmd)
            self.assertIn("--read-only", cmd)
            self.assertTrue(any(str(item).endswith(":/pdk:ro") for item in cmd))

    def test_missing_docker_is_reported(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch("eda_sandbox.subprocess.run", side_effect=FileNotFoundError):
                result = DockerEDASandbox(pdk_host_dir=tmp)._run_docker(Path(tmp), "true")
            self.assertFalse(result["ok"])
            self.assertIn("docker executable not found", result["stderr"])


class FakeSizingSandbox:
    def __init__(self) -> None:
        self.calls = 0

    def run_ngspice(self, work_dir: Path, tb_name: str) -> dict:
        self.calls += 1
        text = (Path(work_dir) / "circuit.spice").read_text()
        match = re.search(r"W\s*=\s*([0-9.]+)", text)
        width = float(match.group(1)) if match else 1.0
        return {"ok": True, "measurements": {"tpd_avg": 3e-10 / width}}


class SizingTests(unittest.TestCase):
    def test_width_sweep_stops_at_target(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            (work / "circuit.spice").write_text("M1 d g s b nmos W=1.0u L=0.15u\n", encoding="utf-8")
            sandbox = FakeSizingSandbox()
            result = optimize_width_scale(sandbox, work, "tb.spice", "circuit.spice", "tpd_avg", 2e-10)
        self.assertTrue(result["ok"])
        self.assertEqual(result["best_scale"], 1.5)
        self.assertLessEqual(result["best_value"], 2e-10)

    def test_per_device_coordinate_sizing(self) -> None:
        class MultiDeviceSandbox:
            def run_ngspice(self, work_dir: Path, tb_name: str) -> dict:
                text = (Path(work_dir) / "circuit.spice").read_text()
                widths = [float(value) for value in re.findall(r"W\s*=\s*([0-9.]+)", text)]
                return {"ok": True, "measurements": {"tpd_avg": 3e-10 / max(0.1, sum(widths))}}

        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            (work / "circuit.spice").write_text(
                "M1 d g s b nmos W=0.5u L=0.15u\nM2 d g s b nmos W=0.5u L=0.15u\n",
                encoding="utf-8",
            )
            result = optimize_device_widths(MultiDeviceSandbox(), work, "tb.spice", "circuit.spice", "tpd_avg", 1.5e-10)
        self.assertTrue(result["target_met"])
        self.assertLessEqual(result["best_value"], 1.5e-10)
        self.assertEqual(len(result["device_scales"]), 2)


class RecorderAndArtifactTests(unittest.TestCase):
    def test_agent_events_become_ui_events(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            svg = directory / "preview_step_2.svg"
            svg.write_text('<svg xmlns="http://www.w3.org/2000/svg"></svg>', encoding="utf-8")
            emitted: list[dict] = []
            recorder = Recorder(directory, "a" * 16, emitted.append)
            recorder.agent_event({"type": "step_start", "step": 1, "max_steps": 8})
            recorder.agent_event({"type": "retry", "message": "503", "step": 1, "model": "gemini-2.5-pro"})
            recorder.agent_event({"type": "layout_preview", "step": 2, "svg": str(svg), "drc_count": 0})
            recorder.agent_event({"type": "tool_result", "step": 2, "action": "run_klayout", "ok": True})
            self.assertEqual(recorder.calls, 1)
            self.assertEqual(recorder.retries, 1)
            preview_events = [event for event in emitted if event.get("layout_preview")]
            self.assertEqual(len(preview_events), 1)
            self.assertTrue(preview_events[0]["layout_preview"]["data_url"].startswith("data:image/svg+xml;base64,"))
            self.assertTrue(any(event["status"] == "blocked" for event in emitted) is False)
            events_file = directory / "events.jsonl"
            self.assertEqual(len(events_file.read_text().splitlines()), 4)

    def test_collect_artifacts_preview_and_gds(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            run = Path(tmp)
            work = run / "iteration-01"
            work.mkdir()
            (work / "design.gds").write_bytes(b"gds")
            (work / "preview_step_1.svg").write_text("<svg/>", encoding="utf-8")
            files, previews, primary = collect_artifacts(run, {})
            self.assertIn("iteration-01/design.gds", files)
            self.assertEqual(primary, "iteration-01/design.gds")
            self.assertEqual(len(previews), 1)
            self.assertTrue(previews[0]["data_url"].startswith("data:image/svg+xml;base64,"))


class BridgeRunTests(unittest.TestCase):
    def test_desktop_run_passes_iteration_workspace_to_agent(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            observed: list[Path] = []
            limits: list[tuple[object, object, object]] = []

            def fake_agent(_prompt: str, *, run_dir: Path, **_kwargs: object) -> dict:
                observed.append(run_dir)
                limits.append((_kwargs.get("max_steps"), _kwargs.get("max_calls"), _kwargs.get("wall_timeout")))
                return {"steps": [], "status": "unverified", "summary": "Stub run completed"}

            with mock.patch("bridge.run_silicon_agent", side_effect=fake_agent), mock.patch("bridge._watch_cancel"):
                report = cmd_run(root, {"prompt": "Design a NAND2", "config": {"run_tools": False}}, lambda _event: None)
            self.assertEqual(report["status"], "unverified")
            self.assertEqual(observed, [root / report["id"] / "iteration-01"])
            self.assertEqual(limits, [(None, None, None)])


class NoPydanticTests(unittest.TestCase):
    def test_no_pydantic_imports(self) -> None:
        needle = "py" + "dantic"
        for path in HERE.glob("*.py"):
            if path.name == Path(__file__).name:
                continue
            text = path.read_text(encoding="utf-8").lower()
            self.assertNotIn(f"import {needle}", text, f"Pydantic import in {path.name}")
            self.assertNotIn(f"from {needle}", text, f"Pydantic import in {path.name}")


if __name__ == "__main__":
    unittest.main()
