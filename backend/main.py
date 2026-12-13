#!/usr/bin/env python3
"""JSON-lines desktop bridge and standalone CLI."""
import argparse
import json
from pathlib import Path
import shutil
import sys
import threading
try:
    from core import Harness, collect_artifacts, defaults, history, normalize_config
    from pdk_profiles import load_profile, discover_tools, SupportUnavailable
except ImportError:
    print(json.dumps({"error": "Python dependencies are missing. Install backend/requirements.txt in a virtual environment and set LOOP_PYTHON to its Python executable."}), flush=True)
    sys.exit(1)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=["run", "resume", "dashboard", "read", "export", "export_gds", "capabilities"])
    parser.add_argument("--data", required=True)
    args = parser.parse_args()
    root = Path(args.data).expanduser().resolve() / "runs"
    root.mkdir(parents=True, exist_ok=True)
    request = json.loads(sys.stdin.readline() or "{}")
    def emit(value):
        print(json.dumps(value), flush=True)
    if args.action == "dashboard":
        emit({"config": defaults(), "history": history(root), "data_dir": str(root), "health": {"python": sys.version.split()[0], "pdf": bool(shutil.which("pdftotext")), "docker": bool(shutil.which("docker"))}})
    elif args.action == "capabilities":
        config = normalize_config(request.get("config", {}))
        try:
            profile = load_profile(config["pdk_root"], config["pdk"], config["profile_path"])
            pdk = {"status": "available", "pdk": profile["pdk"], "snapshot": profile["snapshot"], "pinned_files": len(profile["files"]), "legal_track_heights": profile["legal_track_heights"]}
        except (SupportUnavailable, OSError) as exc:
            pdk = {"status": "support_unavailable", "reason": str(exc)}
        emit({"pdk": pdk, "eda": discover_tools(config)})
    elif args.action in ("run", "resume"):
        if args.action == "resume" and not request.get("resume_from"):
            raise ValueError("resume requires resume_from and spec")
        cancel = threading.Event()
        def watch():
            for line in sys.stdin:
                if line.strip() == "cancel":
                    cancel.set()
        threading.Thread(target=watch, daemon=True).start()
        Harness(root, emit, cancel).run(request)
    else:
        run_id = request.get("id", "")
        if len(run_id) != 16 or any(c not in "0123456789abcdef" for c in run_id):
            raise ValueError("Invalid run ID")
        directory = root / run_id
        if args.action == "read":
            report = json.loads((directory / "report.json").read_text())
            if not report.get("run_dir") or "artifacts" not in report or "previews" not in report:
                files, previews, primary_gds = collect_artifacts(directory, report)
                report.setdefault("run_dir", str(directory))
                report.setdefault("artifacts", files)
                report.setdefault("previews", previews)
                report.setdefault("primary_gds", primary_gds)
            emit({"report": report, "events": [json.loads(line) for line in (directory / "events.jsonl").read_text().splitlines()]})
        elif args.action == "export_gds":
            report = json.loads((directory / "report.json").read_text())
            files, _, primary_gds = collect_artifacts(directory, report)
            rel = request.get("gds") or report.get("primary_gds") or primary_gds
            if not rel or rel not in files:
                raise ValueError("No generated GDS file exists for this run")
            src = (directory / rel).resolve()
            if directory.resolve() not in src.parents or not src.is_file():
                raise ValueError("Invalid GDS artifact path")
            target = Path(request["destination"]).expanduser()
            shutil.copyfile(src, target)
            emit({"path": str(target)})
        else:
            target = Path(request["destination"]).expanduser()
            shutil.copyfile(directory / "bundle.zip", target)
            emit({"path": str(target)})


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        print(json.dumps({"error": str(error)}), flush=True)
        sys.exit(1)
