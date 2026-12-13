"""Use the application's pinned-PDK, network-isolated EDA workspace."""
from __future__ import annotations

from silicon_agent import SiliconWorkspace


class DockerEDASandbox(SiliconWorkspace):
    """Compatibility name for the pasted backend; inherits Loop Studio's tool gates."""

    def execute(self, tool: str, args: dict) -> dict:
        if tool == "run_ngspice":
            tool = "run_sim_or_pnr"
            args = {"engine": "ngspice", "script": args.get("tb_name", "tb.cir")}
        elif tool == "run_yosys_openroad":
            raise ValueError("Run Yosys and OpenROAD with reviewed .ys and .tcl scripts")
        return super().execute(tool, args)
