from __future__ import annotations

import os
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any


class DockerEDASandbox:
    """Executes all EDA tools inside isolated Docker containers (no network, RO PDK)."""

    def __init__(
        self,
        image: str = "ghcr.io/zesun33/asic:configured",
        pdk_host_dir: str | None = None,
        pdk_name: str = "sky130A",
        timeout_s: int = 180,
    ) -> None:
        self.image = image
        self.pdk_host_dir = str(
            Path(pdk_host_dir or os.environ.get("PDK_ROOT", Path.home() / ".volare")).expanduser()
        )
        self.pdk_name = pdk_name
        self.timeout_s = timeout_s

    @staticmethod
    def docker_available() -> bool:
        return bool(shutil.which("docker"))

    def _run_docker(self, work_dir: Path, shell_cmd: str, read_only_work: bool = False) -> dict[str, Any]:
        work_dir.mkdir(parents=True, exist_ok=True)
        mode = "ro" if read_only_work else "rw"
        cmd = [
            "docker", "run", "--rm",
            "--network=none",
            "--read-only",
            "--cap-drop=ALL",
            "--security-opt=no-new-privileges",
            "--pids-limit=128",
            "--user", f"{os.getuid()}:{os.getgid()}",
            "--cpus=2",
            "--memory=2g",
            "--tmpfs", "/tmp:rw,size=256m",
            "-e", "PDK_ROOT=/pdk",
            "-e", f"PDK={self.pdk_name}",
            "-e", "HOME=/tmp",
            "-v", f"{self.pdk_host_dir}:/pdk:ro",
            "-v", f"{work_dir.resolve()}:/work:{mode}",
            "-w", "/work",
            self.image,
            "bash", "-lc", shell_cmd,
        ]
        try:
            proc = subprocess.run(
                cmd, capture_output=True, text=True, timeout=self.timeout_s, check=False
            )
            return {
                "ok": proc.returncode == 0,
                "exit_code": proc.returncode,
                "stdout": proc.stdout[-4000:],
                "stderr": proc.stderr[-4000:],
            }
        except FileNotFoundError:
            return {"ok": False, "exit_code": -1, "stdout": "", "stderr": "docker executable not found"}
        except subprocess.TimeoutExpired:
            return {"ok": False, "exit_code": -1, "stdout": "", "stderr": f"Tool timed out after {self.timeout_s}s"}

    def run_klayout(self, work_dir: Path, script_name: str = "layout.py") -> dict[str, Any]:
        # Copy silicon_dsl.py into candidate sandbox so layout.py can import it
        dsl_src = Path(__file__).with_name("silicon_dsl.py")
        if dsl_src.is_file():
            shutil.copy2(dsl_src, work_dir / "silicon_dsl.py")
        res = self._run_docker(work_dir, f"PYTHONPATH=/work klayout -zz -b -r /work/{script_name}")
        gds = list(work_dir.glob("*.gds"))
        oas = list(work_dir.glob("*.oas"))
        res["gds_files"] = [p.name for p in gds]
        res["oas_files"] = [p.name for p in oas]
        if gds:
            render_script = work_dir / "_render_klayout_png.py"
            render_script.write_text(
                "import glob, os, pya\n"
                "for path in sorted(glob.glob('/work/*.gds')):\n"
                "    layout = pya.Layout()\n"
                "    layout.read(path)\n"
                "    view = pya.LayoutView()\n"
                "    view.show_layout(layout, True)\n"
                "    name = os.path.splitext(os.path.basename(path))[0]\n"
                "    view.save_image(f'/work/preview_klayout_{name}.png', 900, 600)\n"
                "print('rendered')\n",
                encoding="utf-8",
            )
            render = self._run_docker(work_dir, "klayout -zz -b -r /work/_render_klayout_png.py")
            pngs = sorted(work_dir.glob("preview_klayout_*.png"))
            res["png_files"] = [p.name for p in pngs]
            res["klayout_render_ok"] = bool(render["ok"] and pngs)
        res["ok"] = res["ok"] and bool(gds)
        return res

    def run_magic_drc_lvs(
        self, work_dir: Path, cell_name: str, golden_spice: str = "circuit.spice"
    ) -> dict[str, Any]:
        cell_name = Path(cell_name).stem
        golden_spice = Path(golden_spice).name
        gds_file = f"{cell_name}.gds"
        if not (work_dir / gds_file).exists():
            found = list(work_dir.glob("*.gds"))
            if not found:
                return {"ok": False, "drc_count": -1, "lvs_match": False, "error": "No GDS file found."}
            gds_file = found[0].name
            cell_name = found[0].stem

        for stale_name in (f"{cell_name}.ext.spice", "lvs_report.out", f"{cell_name}.lef"):
            (work_dir / stale_name).unlink(missing_ok=True)

        tcl = f"""
gds read /work/{gds_file}
load {cell_name}
select top cell
drc check
drc catchup
puts "===DRC_COUNT_START==="
drc count total
puts "===DRC_WHY_START==="
drc listall why
puts "===DRC_WHY_END==="
lef write /work/{cell_name}.lef -hide
extract do local
extract all
ext2spice lvs
ext2spice -o /work/{cell_name}.ext.spice
quit -noprompt
"""
        (work_dir / "run_magic.tcl").write_text(tcl.strip() + "\n", encoding="utf-8")
        magic_cmd = (
            f"magic -dnull -noconsole "
            f"-rcfile /pdk/{self.pdk_name}/libs.tech/magic/{self.pdk_name}.magicrc "
            f"/work/run_magic.tcl"
        )
        mres = self._run_docker(work_dir, magic_cmd)
        drc_count, violations = self._parse_magic_drc(mres["stdout"] + "\n" + mres["stderr"])

        lvs_match = False
        lvs_summary = "Skipped (no golden SPICE or extraction missing)"
        if (work_dir / golden_spice).exists() and (work_dir / f"{cell_name}.ext.spice").exists():
            netgen_cmd = (
                f'netgen -batch lvs "/work/{cell_name}.ext.spice {cell_name}" '
                f'"/work/{golden_spice} {cell_name}" '
                f"/pdk/{self.pdk_name}/libs.tech/netgen/{self.pdk_name}_setup.tcl "
                f"/work/lvs_report.out"
            )
            nres = self._run_docker(work_dir, netgen_cmd)
            rep_path = work_dir / "lvs_report.out"
            rep_text = rep_path.read_text(encoding="utf-8", errors="replace") if rep_path.exists() else nres["stdout"]
            lvs_match = bool(nres["ok"] and "Circuits match uniquely" in rep_text)
            lvs_summary = rep_text[-1800:]

        return {
            "ok": bool(mres["ok"] and drc_count == 0 and lvs_match),
            "drc_count": drc_count,
            "drc_violations": violations,
            "lvs_match": lvs_match,
            "lvs_summary": lvs_summary,
            "lef_exists": (work_dir / f"{cell_name}.lef").exists(),
            "ext_spice_exists": (work_dir / f"{cell_name}.ext.spice").exists(),
        }

    def run_ngspice(self, work_dir: Path, tb_name: str = "tb.spice") -> dict[str, Any]:
        # Mandatory SKY130 HSPICE compatibility init for ngspice
        (work_dir / ".spiceinit").write_text("set ngbehavior=hsa\nset ng_nomodcheck\n", encoding="utf-8")
        res = self._run_docker(work_dir, f"ngspice -b /work/{tb_name}")
        meas: dict[str, float] = {}
        for line in res["stdout"].splitlines():
            m = re.match(r"^\s*([a-zA-Z0-9_]+)\s*=\s*([+-]?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?)", line)
            if m:
                meas[m.group(1)] = float(m.group(2))
        res["measurements"] = meas
        return res

    def run_yosys_openroad(self, work_dir: Path, top_module: str, verilog_file: str = "design.v") -> dict[str, Any]:
        yosys_cmd = (
            f'yosys -p "read_verilog /work/{verilog_file}; synth -top {top_module}; '
            f'dfflibmap -liberty /pdk/{self.pdk_name}/libs.ref/sky130_fd_sc_hd/lib/sky130_fd_sc_hd__tt_025C_1v80.lib; '
            f'abc -liberty /pdk/{self.pdk_name}/libs.ref/sky130_fd_sc_hd/lib/sky130_fd_sc_hd__tt_025C_1v80.lib; '
            f'stat; write_verilog -noattr /work/{top_module}_synth.v"'
        )
        yres = self._run_docker(work_dir, yosys_cmd)
        if not yres["ok"]:
            return {"ok": False, "stage": "yosys", **yres}

        or_tcl = f"""
read_lef /pdk/{self.pdk_name}/libs.ref/sky130_fd_sc_hd/techlef/sky130_fd_sc_hd__nom.tlef
read_lef /pdk/{self.pdk_name}/libs.ref/sky130_fd_sc_hd/lef/sky130_fd_sc_hd.lef
read_liberty /pdk/{self.pdk_name}/libs.ref/sky130_fd_sc_hd/lib/sky130_fd_sc_hd__tt_025C_1v80.lib
read_verilog /work/{top_module}_synth.v
link_design {top_module}
if {{[file exists /work/constraints.sdc]}} {{ read_sdc /work/constraints.sdc }}
initialize_floorplan -site unithd -utilization 50 -aspect_ratio 1.0 -core_space 2.0
global_placement
detailed_placement
global_route
detailed_route
report_checks -path_delay max
report_worst_slack -max
report_power
write_def /work/{top_module}.def
"""
        (work_dir / "run_openroad.tcl").write_text(or_tcl.strip() + "\n", encoding="utf-8")
        ores = self._run_docker(work_dir, "openroad -exit /work/run_openroad.tcl")
        return {"ok": ores["ok"], "stage": "openroad", "yosys_ok": True, **ores}

    @staticmethod
    def _parse_magic_drc(text: str) -> tuple[int, list[dict[str, Any]]]:
        m = re.search(r"Total DRC errors found:\s*(\d+)", text)
        if not m:
            m = re.search(r"DRC_COUNT_START.*?\n\s*(\d+)\s*", text, re.DOTALL)
        count = int(m.group(1)) if m else -1
        violations: list[dict[str, Any]] = []
        current_rule = ""
        for line in text.splitlines():
            s = line.strip()
            if not s or s.startswith("==="):
                continue
            coords = re.findall(r"(-?\d+\.\d+)um", s)
            if len(coords) >= 4:
                violations.append(
                    {"rule": current_rule or "drc_rule", "bbox": [float(c) for c in coords[:4]]}
                )
            elif "(" in s and ")" in s and "Total" not in s:
                current_rule = s[:140]
        return count, violations[:30]
