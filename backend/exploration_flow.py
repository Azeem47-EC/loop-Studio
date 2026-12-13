"""Fail-closed preparation of arbitrary cell/height exploration candidates.

The model supplies each topology and layout. This module only partitions those
files, derives immutable child contracts, and checks the matched workload.
"""
from __future__ import annotations

from pathlib import Path
import hashlib
import re

from boolean_logic import Expression
from schemas import parse_spec


def heights(spec: dict, profile: dict) -> list[int]:
    library = profile.get('macro_libraries', {}).get(spec['pnr_config']['library_name'], {})
    legal = set(profile["legal_track_heights"]) & {int(key) for key in library.get('placement_sites_by_tracks', {})}
    requested = spec.get("track_heights") or sorted(legal)
    if not requested or any(h not in legal for h in requested):
        raise ValueError("Exploration height has no reviewed PDK placement site")
    return sorted({int(h) for h in requested})


def child_spec(parent: dict, cell: dict, height: int) -> dict:
    function = cell.get("boolean_function")
    outputs = cell.get("outputs") or (list(function) if isinstance(function, dict) else ["Y"])
    sources = list(function.values()) if isinstance(function, dict) else [function] if function else []
    state = cell.get("state_contract") or {}
    variables = set().union(*(Expression(source).variables for source in sources)) if sources else set()
    variables |= set().union(*(Expression(source).variables for source in state.get("next_state", {}).values())) if state.get("next_state") else set()
    variables -= set(state.get("next_state", {}))
    inputs = cell.get("inputs") or sorted(variables)
    raw = {k: v for k, v in parent.items() if k not in ("cells", "track_heights")}
    raw.update(route="cell", intent=cell["intent"], top_cell=cell_symbol(cell["name"]), inputs=inputs, outputs=outputs,
               drive_strength=cell.get("drive_strength"), boolean_function=function,
               sequential=cell.get("sequential", False), state_contract=cell.get("state_contract"), track_height=height)
    if cell.get('timing'):
        raw['timing'] = cell['timing']
    return parse_spec(raw).model_dump(mode="json")


def cell_symbol(name: str) -> str:
    if re.fullmatch(r"[A-Za-z_][A-Za-z_0-9]*", name):
        return name
    base = re.sub(r'[^A-Za-z0-9_]', '_', name).strip('_')[:75] or 'cell'
    if base[0].isdigit():
        base = 'C_' + base
    return base + '_' + hashlib.sha256(name.encode()).hexdigest()[:8]


def candidate_names(name: str, height: int) -> tuple[str, str]:
    prefix = f"H{height}__{cell_symbol(name)}"
    return prefix + "__layout.py", prefix + "__design.spice"


def benchmark_mentions_cells(rtl: str, cells: list[str]) -> bool:
    return all(re.search(r"\b" + re.escape(name) + r"\s+[A-Za-z_][A-Za-z_0-9]*\s*\(", rtl) for name in cells)


def placement_lef(source: str, name: str, height: int, profile: dict, library_name: str) -> str:
    """Add reviewed row metadata to Magic's verified pin geometry."""
    library = profile.get('macro_libraries', {}).get(library_name, {})
    site = library.get('placement_sites_by_tracks', {}).get(str(height))
    if not site:
        raise ValueError(f'No reviewed OpenROAD placement site for {height}-track cells')
    if len(re.findall(r'^MACRO\s+' + re.escape(name) + r'\s*$', source, re.M)) != 1:
        raise ValueError('Magic LEF must contain exactly the requested cell')
    if len(re.findall(r'^\s*CLASS BLOCK\s*;', source, re.M)) != 1 or re.search(r'^\s*SITE\s+', source, re.M):
        raise ValueError('Magic LEF class/site metadata is unexpected')
    size = re.search(r'^\s*SIZE\s+([0-9.]+)\s+BY\s+([0-9.]+)\s*;', source, re.M)
    expected = profile['site']['height_um'] * height / profile['track_convention']['site_tracks']
    if not size or abs(float(size.group(2)) - expected) > 1e-4:
        raise ValueError('LEF height does not match reviewed PDK site grid')
    result = re.sub(r'^(\s*)CLASS BLOCK\s*;', r'\1CLASS CORE ;', source, count=1, flags=re.M)
    result = result[:result.find(size.group(0))] + result[result.find(size.group(0)):].replace(size.group(0), size.group(0) + f'\n  SITE {site} ;', 1)
    return result
