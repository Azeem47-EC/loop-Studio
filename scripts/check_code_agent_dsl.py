"""Local Docker smoke for the symbolic SKY130 layout helper."""
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
from core import defaults
from silicon_agent import SiliconWorkspace

with TemporaryDirectory(prefix="loop-dsl-") as directory:
    work = Path(directory) / "iteration-01"
    lab = SiliconWorkspace(work, defaults(), Event(), lambda _: None)
    lab.write_file(name="layout.py", content='''from silicon_code_agent.silicon_dsl import SiliconCell
cell = SiliconCell("INV_TEST")
cell.place_fet("pmos", "A", "VDD", "Y", 1.0)
cell.place_fet("nmos", "A", "VSS", "Y", 0.65)
cell.finalize_rails_and_taps()
cell.export_klayout("/candidate")
''')
    result = lab.run_klayout()
    print("DSL_DOCKER_STATUS=", result["status"])
    print("ARTIFACTS=", result["artifacts"])
    print("DETAIL=", result["detail"][-500:])
    assert result["status"] == "passed", result
    assert (work / "candidate/design_geom.json").is_file()
