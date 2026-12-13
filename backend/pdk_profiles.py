"""Pinned, evidence-derived process capabilities. This is not a cell catalog."""
from __future__ import annotations
from dataclasses import dataclass
from decimal import Decimal
import hashlib
import json
from pathlib import Path
import re
import shutil
import subprocess
import uuid
from schemas import BaseSpec, missing_inputs, parse_spec, expectations

PROFILE_DIR = Path(__file__).parent / "profiles"


class SupportUnavailable(ValueError):
    pass


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def load_profile(pdk_root: str, pdk: str, profile_path=""):
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", pdk):
        raise SupportUnavailable("Invalid PDK identifier")
    approved = PROFILE_DIR / f"{pdk}.json"
    if not approved.is_file():
        raise SupportUnavailable(f"No reviewed profile is registered for {pdk}")
    profile = json.loads(approved.read_text())
    if profile_path and Path(profile_path).resolve() != approved.resolve():
        # An arbitrary file cannot assert that its own limits have been reviewed.
        if digest(Path(profile_path)) != digest(approved):
            raise SupportUnavailable("Custom profile does not match a reviewed, registered profile")
    root = (Path(pdk_root).expanduser() / pdk).resolve()
    if not root.is_dir():
        raise SupportUnavailable(f"PDK is not installed: {pdk}")
    if profile.get("review_status") != "source_validated" or profile.get("pdk") != pdk or not profile.get("files"):
        raise SupportUnavailable("PDK profile has no validated provenance")
    for relative, expected in profile["files"].items():
        path = (root / relative).resolve()
        if not path.is_relative_to(root) or not path.is_file():
            raise SupportUnavailable(f"Required PDK file unavailable: {relative}")
        if digest(path) != expected:
            raise SupportUnavailable(f"PDK file differs from reviewed snapshot: {relative}")
    return profile


def discover_tools(config):
    if not shutil.which("docker"):
        return {"status": "support_unavailable", "reason": "Docker is not installed"}
    try:
        result = subprocess.run(["docker", "image", "inspect", "--format", "{{.Id}}", config["image"]], capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.TimeoutExpired):
        return {"status": "support_unavailable", "reason": "Docker capability discovery failed"}
    if result.returncode:
        return {"status": "support_unavailable", "reason": "Docker image or daemon is unavailable"}
    # These are fixed program probes, never model-provided shell input.
    commands = ["klayout", "magic", "netgen", "ngspice", "yosys", "openroad", "charlib"]
    probe = 'PATH="$PATH:/usr/lib/netgen/bin"\n' + "\n".join(
        f'command -v {name} >/dev/null 2>&1 && echo {name}=available || echo {name}=missing'
        for name in commands
    )
    container = "loop-studio-probe-" + uuid.uuid4().hex[:12]
    try:
        output = subprocess.run(["docker", "run", "--rm", "--name", container, "--network", "none", "--read-only", "--cap-drop=ALL", "--security-opt=no-new-privileges", "--pids-limit", "32", "--memory", "256m", "--cpus", "1", config["image"], "sh", "-c", probe], capture_output=True, text=True, timeout=15)
        found = dict(line.split("=", 1) for line in output.stdout.splitlines() if line.count("=") == 1)
    except (OSError, subprocess.TimeoutExpired):
        return {"status": "support_unavailable", "reason": "Tool capability probe timed out"}
    finally:
        try:
            subprocess.run(["docker", "rm", "-f", container], capture_output=True, timeout=5)
        except (OSError, subprocess.TimeoutExpired):
            pass
    return {"status": "available" if output.returncode == 0 and all(found.get(name) == "available" for name in commands) else "support_unavailable", "image_id": result.stdout.strip(), "tools": {name: found.get(name, "missing") for name in commands}}


@dataclass
class IntakeResult:
    status: str
    reasons: list[str]
    spec: BaseSpec
    profile: dict | None = None
    expectations: dict | None = None


def validate_intake(raw, profile):
    spec = parse_spec(raw)
    physical = []
    missing = missing_inputs(spec)
    unavailable = []
    for name in ("drive_strength", "vdd", "track_height"):
        value = getattr(spec, name)
        if value is not None and value <= 0:
            physical.append(f"{name} must be positive")
    for name, value in spec.timing.model_dump().items():
        if isinstance(value, (float, int)) and (value < 0 or name in ("clock_period_ns", "max_delay_ns", "max_transition_ns") and value == 0):
            physical.append(f"timing.{name} must be {'positive' if name not in ('setup_ns', 'hold_ns') else 'nonnegative'}")
    for name, value in spec.budgets.model_dump().items():
        if value is not None and value <= 0:
            physical.append(f"budgets.{name} must be positive")
    if any(v <= 0 for v in spec.slew_ns) or any(v < 0 for v in spec.load_ff):
        physical.append("Slew must be positive and load must be nonnegative")
    for value in [spec.pnr_config.utilization, *spec.pnr_config.utilization_sweep]:
        if value is not None and not 0 < value < 1:
            physical.append("P&R utilization must be between 0 and 1")
    if profile is None:
        unavailable.append("Reviewed PDK profile unavailable")
    elif spec.pdk != profile["pdk"]:
        unavailable.append("Requested PDK does not match the reviewed profile")
    else:
        families = profile["device_families"]
        for family in spec.device_families:
            if family not in families:
                unavailable.append(f"Device family has no reviewed model support: {family}")
        if spec.vdd is not None and len(spec.device_families) == 1:
            family = families.get(spec.device_families[0])
            if family and spec.vdd > family["max_supply_span_v"]:
                physical.append("VDD exceeds the explicitly selected device-family model envelope")
        railmap = {r.name: r for r in spec.rails}
        powers = [r for r in spec.rails if r.kind == "power"]
        for i, rail in enumerate(powers):
            if rail.device_family and rail.device_family not in spec.device_families:
                missing.append("device_families")
            ground = railmap.get(rail.ground)
            if rail.ground and (not ground or ground.kind != "ground"):
                missing.append("rails")
                continue
            limit = families.get(rail.device_family, {}).get("max_supply_span_v")
            if rail.device_family and limit is None:
                unavailable.append(f"Unreviewed rail device family: {rail.device_family}")
            if rail.voltage_v is not None and ground and ground.voltage_v is not None and limit is not None:
                span = rail.voltage_v - ground.voltage_v
                if not 0 < span <= limit:
                    physical.append(f"Rail {rail.name}: {span:g} V supply span exceeds {rail.device_family} model envelope (0, {limit:g}] V")
            for ci, corner in enumerate(spec.corners):
                for required in (rail.name, rail.ground):
                    if required and required not in corner.rail_voltages:
                        missing.append(f"corners.{ci}.rail_voltages")
                if limit is not None and rail.name in corner.rail_voltages and rail.ground in corner.rail_voltages:
                    span = corner.rail_voltages[rail.name] - corner.rail_voltages[rail.ground]
                    if not 0 < span <= limit:
                        physical.append(f"Corner {corner.process}: {rail.name} supply span violates the device model envelope")
        for key in ("clock_period_ns", "max_delay_ns", "core_width_um", "core_height_um"):
            value = getattr(spec.pnr_config, key)
            if value is not None and value <= 0:
                physical.append(f"pnr_config.{key} must be positive")
        if spec.vdd is not None and len(powers) == 1:
            ground = railmap.get(powers[0].ground)
            if ground and ground.voltage_v is not None and powers[0].voltage_v is not None and abs(spec.vdd - (powers[0].voltage_v - ground.voltage_v)) > 1e-9:
                missing.append("vdd: contradicts the specified rail span")
        for corner in spec.corners:
            if corner.process not in profile["corners"]:
                unavailable.append(f"Unreviewed process corner: {corner.process}")
            if corner.temperature_c < -273.15:
                physical.append("Temperature is below absolute zero")
        heights = [spec.track_height, *getattr(spec, "track_heights", [])]
        for height in heights:
            if height is not None:
                # Track count uses the explicitly reviewed HD met1 pitch/site convention.
                quantum = Decimal(str(profile["track_convention"]["site_tracks"]))
                if height <= 0 or Decimal(str(height)) % quantum:
                    physical.append(f"{height:g}-track height violates the reviewed HD row grid ({quantum}-track multiples)")
        if spec.route in ("macro", "exploration") and spec.pnr_config.library_name:
            from macro_flow import choose_view
            if spec.pnr_config.library_name not in profile.get("macro_libraries", {}):
                unavailable.append("Requested standard-cell library has no reviewed PDK profile")
            else:
                try:
                    choose_view(spec.model_dump(mode="json"), profile, spec.pnr_config.library_name)
                except (ValueError, KeyError) as exc:
                    unavailable.append(str(exc))
        if spec.route == "exploration":
            library = profile.get("macro_libraries", {}).get(spec.pnr_config.library_name or "", {})
            legal = set(profile.get("legal_track_heights", [])) & {int(h) for h in library.get("placement_sites_by_tracks", {})}
            for height in spec.track_heights:
                if height not in legal:
                    unavailable.append(f"Requested {height:g}-track library height has no reviewed P&R placement site")
        for rule in spec.spatial_constraints:
            if rule.pin not in {*spec.inputs, *spec.outputs, *railmap}:
                missing.append("spatial_constraints: undeclared pin " + rule.pin)
            if rule.layer and rule.layer not in profile["layer_map"]:
                unavailable.append("Unreviewed pin layer: " + rule.layer)
            if rule.track is not None and (rule.track < 0 or rule.track % 1):
                physical.append("Spatial pin track must be a nonnegative integer")
            if rule.offset_um is not None and Decimal(str(rule.offset_um)) % Decimal(str(profile["manufacturing_grid_um"])):
                physical.append("Spatial offset violates the manufacturing grid")
    if physical:
        return IntakeResult("physically_infeasible", sorted(set(physical)), spec, profile)
    if missing:
        return IntakeResult("needs_information", sorted(set(missing)), spec, profile)
    if unavailable:
        return IntakeResult("support_unavailable", sorted(set(unavailable)), spec, profile)
    try:
        expected = expectations(spec)
    except ValueError as exc:
        return IntakeResult("needs_information", [str(exc)], spec, profile)
    return IntakeResult("ready", [], spec, profile, expected)
