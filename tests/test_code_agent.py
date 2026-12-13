from __future__ import annotations

import json
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

from core import Harness, defaults
from providers import ModelClient, ProviderHTTPError, RoleConfig, request_payload
from silicon_code_agent.code_agent import run_silicon_agent
from silicon_code_agent.silicon_dsl import SiliconCell, render_svg_preview
from silicon_code_agent.sizing_opt import optimize_width_scale
from silicon_code_agent.chip_inputs import normalize_priorities, parse_eco_report
from silicon_code_agent.metrics import update_diagnostic_metrics


class FakeClient:
    def __init__(self, config, cancel, on_usage):
        self.calls = 0
        self.responses = [
            {"tool": "write_file", "args": {"name": "design.spice", "content": ".subckt A Y VDD VSS\n.ends A\n"}, "message": "write"},
            {"tool": "finish", "args": {"status": "verified"}, "message": "done"},
        ]

    def call(self, role, task, data):
        self.calls += 1
        return self.responses.pop(0)


class CodeAgentTests(unittest.TestCase):
    def test_desktop_agent_remains_unverified(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary) / "runs"
            events = []
            harness = Harness(root, events.append, threading.Event(), client_factory=FakeClient)
            harness.run_id = "1234567890abcdef"
            harness.directory = root / harness.run_id
            harness.directory.mkdir()
            config = defaults()
            config.update(max_calls=3, run_tools=False)
            with patch("silicon_code_agent.code_agent.load_profile", return_value={"pdk": "sky130A", "files": {}}):
                report = run_silicon_agent(harness, {"id": harness.run_id, "status": "running", "iterations": [], "verified": False},
                                           "Test cell", [], config)
            self.assertEqual(report["status"], "unverified")
            self.assertFalse(report["verified"])
            self.assertTrue((harness.directory / "iteration-01/candidate/design.spice").is_file())
            self.assertTrue((harness.directory / "bundle.zip").is_file())
            self.assertTrue(any(e.get("tool") == "write_file" for e in events))

    def test_chip_first_attachment_only_request_and_eco_hints(self):
        with tempfile.TemporaryDirectory() as temporary:
            base = Path(temporary)
            rtl = base / "design.v"
            rtl.write_text("module design(input A, output Y); assign Y = ~A; endmodule\n")
            eco = base / "timing.rpt"
            eco.write_text("Startpoint: u1/A\nEndpoint: u2/Y\nslack (VIOLATED) -0.018 ns\n")
            config = defaults()
            config.update(agent_mode=True, agent_backend="code_agent_v2", max_agent_steps=3)
            root = base / "runs"
            events = []
            harness = Harness(root, events.append, threading.Event(), client_factory=FakeClient)
            with patch("silicon_code_agent.code_agent.load_profile", return_value={"pdk": "sky130A", "files": {}}):
                report = harness.run({"prompt": "", "config": config, "references": [str(rtl)],
                                      "eco_report_path": str(eco),
                                      "design_priorities": {"area": 20, "speed": 90, "power": 30}})
            self.assertEqual(report["status"], "unverified")
            self.assertIn("Analyze the attached hardware input", report["prompt"])
            self.assertEqual(report["chip_inputs"]["eco_hints"]["worst_slack_ns"], -0.018)
            self.assertEqual(report["chip_inputs"]["priorities"]["speed"], 90)
            self.assertEqual(len(report["chip_inputs"]["attachments"]), 2)

    def test_priorities_and_eco_parser_fail_closed(self):
        with self.assertRaises(ValueError):
            normalize_priorities({"area": 20, "speed": True, "power": 30})
        self.assertIsNone(parse_eco_report("unstructured note")["worst_slack_ns"])

    def test_diagnostic_metrics_only_from_successful_tool(self):
        with tempfile.TemporaryDirectory() as temporary:
            work = Path(temporary)
            (work / "candidate").mkdir()
            (work / "evidence").mkdir()
            (work / "candidate/design_geom.json").write_text(json.dumps({"width": 2.3, "height": 2.72}))
            measured = update_diagnostic_metrics({}, work, "run_klayout", {"status": "passed"})
            self.assertAlmostEqual(measured["area_um2"], 6.256)
            (work / "evidence/agent_ngspice.log").write_text("tpd_avg = 8.5e-11\npower_avg = 1.2e-6\n")
            measured = update_diagnostic_metrics(measured, work, "run_sim_or_pnr", {"status": "passed", "engine": "ngspice"})
            self.assertEqual(measured["delay_ps"], 85.0)
            self.assertEqual(measured["power_uw"], 1.2)
            self.assertEqual(update_diagnostic_metrics({}, work, "run_sim_or_pnr", {"status": "failed", "engine": "ngspice"})["delay_ps"], None)

    def test_sketch_payload_and_svg_escape(self):
        with tempfile.TemporaryDirectory() as temporary:
            image = Path(temporary) / "sketch.png"
            image.write_bytes(b"\x89PNG\r\n\x1a\n" + b"demo")
            cfg = RoleConfig(base_url="https://example.invalid", model="test", key_env="", provider="gemini", json_mode="prompt_json")
            _, payload, _ = request_payload(cfg, "system", "task", {"sketch_images": [str(image)]}, 512)
            self.assertEqual(payload["contents"][0]["parts"][1]["inlineData"]["mimeType"], "image/png")
            geometry = Path(temporary) / "geom.json"
            geometry.write_text(json.dumps({"name": "<script>", "width": 2, "height": 2.72,
                                            "rects": [], "labels": [["met1", 1, 1, "<bad>"]]}))
            output = Path(temporary) / "preview.svg"
            render_svg_preview(geometry, output)
            self.assertIn("&lt;script&gt;", output.read_text())
            self.assertNotIn("<bad>", output.read_text())

    def test_sizing_restores_best_netlist(self):
        with tempfile.TemporaryDirectory() as temporary:
            class Workspace:
                def __init__(self, root):
                    self.candidate = root / "candidate"
                    self.evidence = root / "evidence"
                    self.candidate.mkdir()
                    self.evidence.mkdir()
                    self.cancel = threading.Event()
                def _path(self, area, name):
                    return getattr(self, area) / name
                def run_sim_or_pnr(self, **_):
                    width = float((self.candidate / "design.spice").read_text().split("W=")[1].split("u")[0])
                    (self.evidence / "agent_ngspice.log").write_text(f"tpd_avg = {1/width:.3e}\n")
                    return {"status": "passed"}
            lab = Workspace(Path(temporary))
            (lab.candidate / "design.spice").write_text("M1 D G S B nfet W=1u L=0.15u\n")
            (lab.candidate / "tb.cir").write_text(".end\n")
            result = optimize_width_scale(lab, tb_name="tb.cir", spice_file="design.spice",
                                          target_metric="tpd_avg", target_max_s=0.5)
            self.assertEqual(result["best_scale"], 3.0)
            self.assertIn("W=3u", (lab.candidate / "design.spice").read_text())
            self.assertEqual(len(result["trials"]), 7)

    def test_dsl_rejects_unreviewed_rules(self):
        with self.assertRaises(ValueError):
            SiliconCell("bad", rules={"pdk": "made-up"})

    def test_retryable_http_error_uses_fallback_with_shared_budget(self):
        models, events = [], []
        def transport(_url, payload, _headers, _timeout, _deadline, _cancel):
            models.append(payload["model"])
            if payload["model"] == "primary":
                raise ProviderHTTPError(503)
            return {"choices": [{"finish_reason": "stop", "message": {"content": '{"tool":"finish"}'}}],
                    "usage": {"total_tokens": 3}}
        config = defaults()
        config.update(max_retries=0, max_calls=2)
        config["roles"]["planner"].update(base_url="https://example.invalid/v1", model="primary",
                                               fallback_model="secondary", key_env="", provider="chat_completions")
        client = ModelClient(config, threading.Event(), lambda *_: None, transport=transport, on_event=events.append)
        self.assertEqual(client.call("planner", "task", {})["tool"], "finish")
        self.assertEqual(models, ["primary", "secondary"])
        self.assertEqual(client.calls, 2)
        self.assertEqual(events[0]["type"], "model_failover")

    def test_retryable_http_error_retries_primary(self):
        calls = []
        def transport(_url, payload, _headers, _timeout, _deadline, _cancel):
            calls.append(payload["model"])
            if len(calls) == 1:
                raise ProviderHTTPError(503)
            return {"choices": [{"finish_reason": "stop", "message": {"content": '{"tool":"finish"}'}}],
                    "usage": {"total_tokens": 3}}
        config = defaults()
        config.update(max_retries=1, max_calls=2)
        config["roles"]["planner"].update(base_url="https://example.invalid/v1", model="primary",
                                               fallback_model="secondary", key_env="", provider="chat_completions")
        client = ModelClient(config, threading.Event(), lambda *_: None, transport=transport)
        self.assertEqual(client.call("planner", "task", {})["tool"], "finish")
        self.assertEqual(calls, ["primary", "primary"])


if __name__ == "__main__":
    unittest.main()
