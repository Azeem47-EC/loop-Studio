"""Run the desktop silicon code agent from a terminal."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

from core import Harness, defaults


def main() -> None:
    parser = argparse.ArgumentParser(description="Run the Loop Studio silicon code agent")
    parser.add_argument("prompt", help="Circuit design request")
    parser.add_argument("--data", type=Path, default=Path(".local/code-agent-runs"), help="Directory for run evidence")
    parser.add_argument("--tools", action="store_true", help="Enable local Docker EDA tools")
    parser.add_argument("--model", help="Primary model ID; defaults to Loop Studio environment settings")
    parser.add_argument("--fallback-model", help="Fallback model ID on the same provider")
    args = parser.parse_args()
    config = defaults()
    config["agent_mode"] = True
    config["run_tools"] = args.tools
    if args.model:
        config["roles"]["planner"]["model"] = args.model
    if args.fallback_model:
        config["roles"]["planner"]["fallback_model"] = args.fallback_model
    Harness(args.data.expanduser().resolve(), lambda event: print(json.dumps(event), flush=True)).run(
        {"prompt": args.prompt, "config": config, "references": []})


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(json.dumps({"error": str(exc)}), file=sys.stderr)
        raise SystemExit(1)
