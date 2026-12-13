"""Explicit real Docker adapter smoke check, using a fixed fixture, not generated design."""
import json
from pathlib import Path
import sys
import threading
import time
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
from core import defaults
from eda import run_gates

root = Path(__file__).resolve().parents[1] / ".local" / "eda-checks" / str(time.time_ns())
(root / "candidate").mkdir(parents=True)
(root / "candidate" / "design.v").write_text("module design(input a, input b, output y); assign y = ~(a & b); endmodule\n")
config = defaults()
config["run_tools"] = True
results = run_gates(root, {"route": "macro", "pdk": config["pdk"]}, config, threading.Event(), print)
(root / "results.json").write_text(json.dumps(results, indent=2))
print(json.dumps({"checks": [{"name": g["name"], "status": g["status"]} for g in results], "evidence": str(root)}))
if results[0]["status"] != "passed":
    print(results[0]["detail"][-1500:])
    sys.exit(1)
