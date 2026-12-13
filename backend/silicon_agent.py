"""Bounded, schema-free model tool protocol over an isolated silicon workspace.

Tool success is diagnostic evidence, never a design acceptance verdict.
"""
from __future__ import annotations

import re
from pathlib import Path

from eda import isolated_tool, _export_visual_artifacts
from eda_parsers import parse_magic_drc, parse_netgen_lvs, parse_spice_subckts
from visual_overlay import render_drc_overlay


FILE_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,100}\.(?:spice|cir|v|sv|py|tcl|ys|md|json|log|lef|lib|def)$")
IDENTIFIER = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
MAX_FILE_BYTES = 250_000


class SiliconWorkspace:
    """Only flat text files and fixed Docker EDA binaries are exposed to the model."""

    def __init__(self, work: Path, config: dict, cancel, emit):
        self.work, self.config, self.cancel, self.emit = work, config, cancel, emit
        self.candidate = work / "candidate"
        self.evidence = work / "evidence"
        self.candidate.mkdir(parents=True, exist_ok=True)
        self.evidence.mkdir(parents=True, exist_ok=True)

    def _path(self, area: str, name: str) -> Path:
        if area not in ("candidate", "evidence") or not isinstance(name, str) or not FILE_NAME.fullmatch(name):
            raise ValueError("Use a flat, supported workspace filename")
        root = self.candidate if area == "candidate" else self.evidence
        path = root / name
        if path.is_symlink():
            raise ValueError("Workspace symlinks are forbidden")
        return path

    def write_file(self, *, name: str, content: str) -> dict:
        if not isinstance(content, str) or len(content.encode("utf-8")) > MAX_FILE_BYTES:
            raise ValueError("File must be UTF-8 text no larger than 250 KB")
        path = self._path("candidate", name)
        if not path.exists() and len(list(self.candidate.iterdir())) >= 24:
            raise ValueError("Workspace file limit reached")
        path.write_text(content)
        return {"status": "written", "name": name, "bytes": len(content.encode("utf-8"))}

    def read_file(self, *, name: str, area: str = "candidate", offset: int = 0, limit: int = 6000) -> dict:
        path = self._path(area, name)
        if not path.is_file() or path.stat().st_size > MAX_FILE_BYTES:
            raise ValueError("File is missing or too large to read")
        if isinstance(offset, bool) or not isinstance(offset, int) or offset < 0 or isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 6000:
            raise ValueError("Read offset and limit must be bounded integers")
        content = path.read_text(errors="replace")
        return {"status": "read", "area": area, "name": name, "offset": offset,
                "total_chars": len(content), "content": content[offset:offset + limit]}

    def run_klayout(self) -> dict:
        if not (self.candidate / "layout.py").is_file():
            raise ValueError("Write layout.py before running KLayout")
        self.emit("KLayout: executing generated layout.py in isolated Docker")
        result = isolated_tool(self.work, self.config, ["klayout", "-zz", "-b", "-r", "/candidate/layout.py"], self.cancel, "agent_klayout", True)
        artifacts = [name for name in ("design.gds", "design.oas") if (self.candidate / name).is_file() and (self.candidate / name).stat().st_size > 0]
        if result["status"] == "passed" and len(artifacts) == 2:
            _export_visual_artifacts(self.work, self.config, self.cancel, gds_container_path="/candidate/design.gds")
        return {"status": "passed" if result["status"] == "passed" and len(artifacts) == 2 else "failed", "artifacts": artifacts,
                "detail": result.get("detail", "")[-3000:], "log": result.get("log")}

    def run_magic_lvs(self, *, top_cell: str) -> dict:
        if not isinstance(top_cell, str) or not IDENTIFIER.fullmatch(top_cell):
            raise ValueError("top_cell must be a plain Verilog/SPICE identifier")
        gds = self.candidate / "design.gds"
        spice = self.candidate / "design.spice"
        if not gds.is_file() or not spice.is_file():
            raise ValueError("Write design.spice and generate design.gds before Magic/LVS")
        subckt = parse_spice_subckts(spice.read_text(errors="replace")).get(top_cell)
        if not subckt or subckt["devices"] == 0:
            raise ValueError(f"design.spice lacks a populated .subckt {top_cell}")
        pdk = self.config["pdk"]
        root = Path(self.config["pdk_root"]).expanduser() / pdk
        rc = root / "libs.tech" / "magic" / f"{pdk}.magicrc"
        setup = root / "libs.tech" / "netgen" / f"{pdk}_setup.tcl"
        if not rc.is_file() or not setup.is_file():
            raise ValueError("Reviewed PDK Magic or Netgen setup is missing")
        script = f'''gds read /candidate/design.gds
load {top_cell}
select top cell
drc check
drc catchup
puts "LOOP_DRC_COUNT=[drc list count total]"
foreach {{why boxes}} [drc listall why] {{
    puts "DRC_WHY: $why :: [llength $boxes]"
    set idx 0
    foreach b $boxes {{
        if {{$idx < 8}} {{puts "DRC_BOX: $b"}}
        incr idx
    }}
}}
cd /evidence
extract all
ext2spice lvs
ext2spice -o extracted_lvs.spice
ext2spice cthresh 0 rthresh 0
ext2spice -o extracted_pex.spice
lef write design.lef
quit -noprompt
'''
        (self.evidence / "agent_magic.tcl").write_text(script)
        self.emit("Magic: checking DRC and extracting LVS/PEX in isolated Docker")
        magic = isolated_tool(self.work, self.config,
            ["magic", "-dnull", "-noconsole", "-rcfile", f"/pdk/{pdk}/libs.tech/magic/{pdk}.magicrc", "/evidence/agent_magic.tcl"],
            self.cancel, "agent_magic")
        parsed = parse_magic_drc((self.evidence / "agent_magic.log").read_text(errors="replace"))
        overlay = render_drc_overlay(self.evidence, parsed)
        extracted = self.evidence / "extracted_lvs.spice"
        if magic["status"] != "passed" or not extracted.is_file() or not parse_spice_subckts(extracted.read_text(errors="replace")).get(top_cell):
            return {"status": "failed", "drc": parsed, "lvs": {"matched": False}, "overlay": overlay.name if overlay else None, "detail": magic.get("detail", "")[-3000:]}
        self.emit("Netgen: comparing extracted devices against design.spice")
        lvs = isolated_tool(self.work, self.config,
            ["sh", "-c", 'PATH="$PATH:/usr/lib/netgen/bin" exec netgen "$@"', "--", "-batch", "lvs",
             f"/evidence/extracted_lvs.spice {top_cell}", f"/candidate/design.spice {top_cell}",
             f"/pdk/{pdk}/libs.tech/netgen/{pdk}_setup.tcl", "/evidence/agent_lvs-result.log"],
            self.cancel, "agent_lvs")
        result_file = self.evidence / "agent_lvs-result.log"
        lvs_parsed = parse_netgen_lvs(result_file.read_text(errors="replace") if result_file.is_file() else "", expected_pins=subckt["pins"])
        ok = parsed["ok"] and lvs["status"] == "passed" and lvs_parsed["matched"]
        return {"status": "passed" if ok else "failed", "drc": parsed, "lvs": lvs_parsed, "overlay": overlay.name if overlay else None,
                "detail": lvs.get("detail", "")[-3000:] if not ok else "DRC=0 and unique LVS match"}

    def run_sim_or_pnr(self, *, engine: str, script: str) -> dict:
        commands = {"ngspice": (".cir", ["ngspice", "-b"]),
                    "yosys": (".ys", ["yosys", "-s"]),
                    "openroad": (".tcl", ["openroad", "-exit"])}
        if engine not in commands:
            raise ValueError("engine must be ngspice, yosys, or openroad")
        suffix, command = commands[engine]
        path = self._path("candidate", script)
        if path.suffix != suffix or not path.is_file():
            raise ValueError(f"Write a candidate {suffix} script before running {engine}")
        self.emit(f"{engine}: executing {script} in isolated Docker")
        result = isolated_tool(self.work, self.config, [*command, f"/candidate/{script}"], self.cancel, f"agent_{engine}")
        return {"status": result["status"], "engine": engine, "script": script, "detail": result.get("detail", "")[-3000:],
                "log": result.get("log"), "note": "Process success is diagnostic; independent acceptance gates are still required"}

    def execute(self, tool: str, args: dict) -> dict:
        if not isinstance(args, dict):
            raise ValueError("Tool arguments must be an object")
        methods = {"write_file": self.write_file, "read_file": self.read_file, "run_klayout": self.run_klayout,
                   "run_magic_lvs": self.run_magic_lvs, "run_sim_or_pnr": self.run_sim_or_pnr}
        if tool not in methods:
            raise ValueError("Unknown silicon tool")
        return methods[tool](**args)
