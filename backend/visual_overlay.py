"""Map structured Magic DRC rectangles onto a KLayout preview image."""
from __future__ import annotations

import base64
from html import escape
import json
from pathlib import Path


def render_drc_overlay(evidence: Path, drc: dict) -> Path | None:
    png = evidence / "layout_preview.png"
    bounds_file = evidence / "layout_preview_bounds.json"
    if not png.is_file() or not bounds_file.is_file() or not drc.get("violations"):
        return None
    bounds = json.loads(bounds_file.read_text())
    left, bottom, right, top = (float(bounds[k]) for k in ("left", "bottom", "right", "top"))
    if right <= left or top <= bottom or png.stat().st_size > 2_000_000:
        return None
    # KLayout zoom_box fits this rectangle into a square 960x960 viewport.
    span = max(right - left, top - bottom)
    x0 = (left + right - span) / 2
    y0 = (bottom + top - span) / 2
    scale = 960 / span
    markers = []
    for violation in drc["violations"]:
        title = escape(str(violation.get("rule", "DRC violation"))[:100])
        for box in violation.get("bboxes_um", [])[:8]:
            if len(box) != 4:
                continue
            xa, ya, xb, yb = (float(v) for v in box)
            x = (min(xa, xb) - x0) * scale
            y = 960 - (max(ya, yb) - y0) * scale
            w = max(3, abs(xb - xa) * scale)
            h = max(3, abs(yb - ya) * scale)
            markers.append(f'<rect x="{x:.2f}" y="{y:.2f}" width="{w:.2f}" height="{h:.2f}" fill="#fb2b39" fill-opacity="0.24" stroke="#ef1829" stroke-width="3"><title>{title}</title></rect>')
    if not markers:
        return None
    data = base64.b64encode(png.read_bytes()).decode("ascii")
    svg = ('<svg xmlns="http://www.w3.org/2000/svg" width="960" height="960" viewBox="0 0 960 960">'
           f'<image href="data:image/png;base64,{data}" width="960" height="960"/>'
           + ''.join(markers) + '</svg>')
    target = evidence / "layout_overlay.svg"
    target.write_text(svg)
    return target
