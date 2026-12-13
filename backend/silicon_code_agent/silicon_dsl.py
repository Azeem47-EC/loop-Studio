from __future__ import annotations

import json
import math
import re
from html import escape
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


# SKY130A physical rules (microns) & GDS layer/datatype mappings
SKY130_RULES: dict[str, Any] = {
    "pdk": "sky130A",
    "dbu": 0.001,
    "site_width": 0.46,
    "cell_height_default": 2.72,
    "track_pitch": 0.34,
    "rail_width": 0.48,
    "poly_len": 0.15,
    "poly_pitch": 0.46,
    "poly_ext": 0.13,
    "licon_size": 0.17,
    "diff_enc_licon": 0.06,
    "nwell_enc_diff": 0.18,
    "implant_enc_diff": 0.13,
    "li1_width": 0.17,
    "met1_width": 0.18,
    "layers": {
        "nwell": (64, 20),
        "diff": (65, 20),
        "tap": (65, 44),
        "nsdm": (93, 44),
        "psdm": (94, 20),
        "poly": (66, 20),
        "licon": (66, 44),
        "li1": (67, 20),
        "mcon": (67, 44),
        "met1": (68, 20),
        "via1": (68, 44),
        "met2": (69, 20),
        "met1_pin": (68, 16),
        "met1_label": (68, 5),
        "li1_label": (67, 5),
    },
    "colors": {
        "nwell": "#d8f3dc",
        "diff": "#52b788",
        "tap": "#74c69d",
        "poly": "#e63946",
        "licon": "#1d3557",
        "li1": "#457b9d",
        "mcon": "#ffb703",
        "met1": "#219ebc",
        "met2": "#8338ec",
    },
}


@dataclass
class Rect:
    layer: str
    x1: float
    y1: float
    x2: float
    y2: float
    label: str = ""


class SiliconCell:
    """Symbolic SKY130 geometry helper; real DRC/LVS must check its output."""

    def __init__(
        self,
        name: str,
        height_um: float | None = None,
        rules: dict[str, Any] | None = None,
    ) -> None:
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]{0,80}", name):
            raise ValueError("Cell name must be a plain identifier")
        if rules is not None and rules != SKY130_RULES:
            raise ValueError("Only the reviewed SKY130 geometry constants are available")
        self.name = name
        self.rules = SKY130_RULES
        self.height = float(height_um or self.rules["cell_height_default"])
        if not math.isfinite(self.height) or self.height != 2.72:
            raise ValueError("This helper supports only the reviewed 2.72 um SKY130 row")
        self.rects: list[Rect] = []
        self.labels: list[tuple[str, float, float, str]] = []
        self.devices: list[dict[str, Any]] = []
        self.next_col = 0
        self.max_x = self.rules["site_width"] * 3

    def _snap_site(self, x: float) -> float:
        sw = self.rules["site_width"]
        return math.ceil(x / sw) * sw

    def _add(self, layer: str, x1: float, y1: float, x2: float, y2: float, label: str = "") -> None:
        self.rects.append(Rect(layer, round(x1, 4), round(y1, 4), round(x2, 4), round(y2, 4), label))
        self.max_x = max(self.max_x, x2)

    def place_fet(
        self,
        kind: str,  # "pmos" | "nmos"
        gate_net: str,
        source_net: str,
        drain_net: str,
        width_um: float,
        fingers: int = 1,
        col: int | None = None,
        length_um: float | None = None,
    ) -> dict[str, Any]:
        """Draw a planar FET candidate with automatic finger folding and implants."""
        if kind.lower() not in ("pmos", "nmos") or not math.isfinite(width_um) or width_um <= 0 or width_um > 20:
            raise ValueError("FET type or width is outside the supported range")
        if isinstance(fingers, bool) or not isinstance(fingers, int) or not 1 <= fingers <= 32:
            raise ValueError("Fingers must be an integer from 1 to 32")
        r = self.rules
        L = float(length_um or r["poly_len"])
        if not math.isfinite(L) or L != r["poly_len"]:
            raise ValueError("Only the reviewed SKY130 gate length is supported")
        if col is not None and (isinstance(col, bool) or not isinstance(col, int) or not 0 <= col <= 200):
            raise ValueError("Column must be an integer from 0 to 200")
        fingers = max(1, int(fingers))
        w_finger = max(0.42, round(width_um / fingers, 3))
        pitch = r["poly_pitch"]
        c0 = self.next_col if col is None else int(col)
        x_start = 0.28 + c0 * pitch

        # Place PMOS in top half, NMOS in bottom half
        if kind.lower() == "pmos":
            y_center = self.height * 0.67
            max_h = self.height * 0.38
            if w_finger > max_h:
                fingers = max(fingers, math.ceil(width_um / max_h))
                w_finger = round(width_um / fingers, 3)
            y1 = max(self.height * 0.48, y_center - w_finger / 2)
            y2 = min(self.height - r["rail_width"] / 2 - 0.18, y1 + w_finger)
        else:
            y_center = self.height * 0.30
            max_h = self.height * 0.34
            if w_finger > max_h:
                fingers = max(fingers, math.ceil(width_um / max_h))
                w_finger = round(width_um / fingers, 3)
            y1 = max(r["rail_width"] / 2 + 0.18, y_center - w_finger / 2)
            y2 = min(self.height * 0.45, y1 + w_finger)

        diff_x1 = x_start - 0.16
        diff_x2 = x_start + (fingers - 1) * pitch + L + 0.16
        self._add("diff", diff_x1, y1, diff_x2, y2)

        # Implant + NWELL for PMOS
        imp = r["implant_enc_diff"]
        if kind.lower() == "pmos":
            self._add("psdm", diff_x1 - imp, y1 - imp, diff_x2 + imp, y2 + imp)
            nw = r["nwell_enc_diff"]
            self._add("nwell", max(0.0, diff_x1 - nw), y1 - nw, diff_x2 + nw, self.height)
        else:
            self._add("nsdm", diff_x1 - imp, y1 - imp, diff_x2 + imp, y2 + imp)

        gate_xs: list[float] = []
        sd_xs: list[tuple[str, float]] = []
        for f in range(fingers):
            gx1 = x_start + f * pitch
            gx2 = gx1 + L
            self._add("poly", gx1, y1 - r["poly_ext"], gx2, y2 + r["poly_ext"], gate_net)
            gate_xs.append((gx1 + gx2) / 2)

            # Source/Drain licon contacts
            lic = r["licon_size"]
            cy = (y1 + y2) / 2
            sx = gx1 - 0.09
            net_left = source_net if f % 2 == 0 else drain_net
            self._add("licon", sx - lic / 2, cy - lic / 2, sx + lic / 2, cy + lic / 2, net_left)
            sd_xs.append((net_left, sx))
            if f == fingers - 1:
                dx = gx2 + 0.09
                net_right = drain_net if f % 2 == 0 else source_net
                self._add("licon", dx - lic / 2, cy - lic / 2, dx + lic / 2, cy + lic / 2, net_right)
                sd_xs.append((net_right, dx))

        info = {
            "kind": kind.lower(),
            "gate_net": gate_net,
            "source_net": source_net,
            "drain_net": drain_net,
            "width_um": width_um,
            "fingers": fingers,
            "gate_xs": gate_xs,
            "sd_xs": sd_xs,
            "y_mid": (y1 + y2) / 2,
        }
        self.devices.append(info)
        self.next_col = max(self.next_col, c0 + fingers + 1)
        return info

    def route_track(
        self,
        net: str,
        layer: str,
        x1: float,
        y1: float,
        x2: float,
        y2: float,
        add_pin: bool = False,
    ) -> None:
        w = self.rules["li1_width"] if layer == "li1" else self.rules["met1_width"]
        if abs(x2 - x1) < 1e-4:
            self._add(layer, x1 - w / 2, min(y1, y2), x1 + w / 2, max(y1, y2), net)
        elif abs(y2 - y1) < 1e-4:
            self._add(layer, min(x1, x2), y1 - w / 2, max(x1, x2), y1 + w / 2, net)
        else:
            self._add(layer, min(x1, x2), min(y1, y2), max(x1, x2), max(y1, y2), net)
        if add_pin:
            cx, cy = (x1 + x2) / 2, (y1 + y2) / 2
            self.labels.append((layer, cx, cy, net))
            if layer == "met1":
                self._add("met1_pin", cx - w / 2, cy - w / 2, cx + w / 2, cy + w / 2, net)

    def finalize_rails_and_taps(self, vdd_name: str = "VDD", vss_name: str = "VSS") -> float:
        """Snaps cell width to site grid, draws continuous VDD/VSS rails, and ties N/P well taps."""
        r = self.rules
        width = self._snap_site(self.max_x + 0.35)
        rw = r["rail_width"]
        # Continuous power/ground rails on met1 + li1
        for layer in ("met1", "li1"):
            self._add(layer, 0.0, self.height - rw / 2, width, self.height + rw / 2, vdd_name)
            self._add(layer, 0.0, -rw / 2, width, rw / 2, vss_name)
        self.labels.append(("met1", width / 2, self.height, vdd_name))
        self.labels.append(("met1", width / 2, 0.0, vss_name))

        # Full-width N-well in top half + N-tap & P-tap anchored to rails
        self._add("nwell", 0.0, self.height * 0.47, width, self.height + 0.18)
        tap_x1, tap_x2 = 0.12, 0.42
        self._add("tap", tap_x1, self.height - 0.16, tap_x2, self.height + 0.14, vdd_name)
        self._add("nsdm", tap_x1 - 0.13, self.height - 0.29, tap_x2 + 0.13, self.height + 0.27)
        self._add("licon", 0.18, self.height - 0.08, 0.35, self.height + 0.09, vdd_name)
        self._add("mcon", 0.18, self.height - 0.08, 0.35, self.height + 0.09, vdd_name)

        self._add("tap", tap_x1, -0.14, tap_x2, 0.16, vss_name)
        self._add("psdm", tap_x1 - 0.13, -0.27, tap_x2 + 0.13, 0.29)
        self._add("licon", 0.18, -0.09, 0.35, 0.08, vss_name)
        self._add("mcon", 0.18, -0.09, 0.35, 0.08, vss_name)
        self.max_x = width
        return width

    def export_klayout(self, out_dir: str | Path) -> dict[str, str]:
        """Writes GDS, OASIS, and geometry JSON inside KLayout headless mode."""
        import pya  # Executed inside Docker KLayout runtime

        out = Path(out_dir)
        out.mkdir(parents=True, exist_ok=True)
        layout = pya.Layout()
        dbu = self.rules["dbu"]
        layout.dbu = dbu
        top = layout.create_cell(self.name)

        layer_map = {k: layout.layer(*v) for k, v in self.rules["layers"].items()}
        for rc in self.rects:
            if rc.layer not in layer_map:
                continue
            box = pya.Box(
                int(round(rc.x1 / dbu)),
                int(round(rc.y1 / dbu)),
                int(round(rc.x2 / dbu)),
                int(round(rc.y2 / dbu)),
            )
            top.shapes(layer_map[rc.layer]).insert(box)

        for layer, x, y, text in self.labels:
            lbl_key = "met1_label" if layer == "met1" else "li1_label"
            top.shapes(layer_map[lbl_key]).insert(
                pya.Text(text, pya.Trans(int(round(x / dbu)), int(round(y / dbu))))
            )

        gds_path = out / "design.gds"
        oas_path = out / "design.oas"
        geom_path = out / "design_geom.json"
        layout.write(str(gds_path))
        layout.write(str(oas_path))
        geom_path.write_text(
            json.dumps(
                {
                    "name": self.name,
                    "width": self.max_x,
                    "height": self.height,
                    "rects": [rc.__dict__ for rc in self.rects],
                    "labels": self.labels,
                },
                indent=2,
            ),
            encoding="utf-8",
        )
        return {"gds": str(gds_path), "oas": str(oas_path), "geom": str(geom_path)}


def render_svg_preview(
    geom_json: str | Path,
    svg_out: str | Path,
    drc_boxes: list[dict[str, Any]] | None = None,
) -> str:
    """Renders a crisp 2D SVG snapshot with red DRC violation overlays for the Tauri UI."""
    data = json.loads(Path(geom_json).read_text(encoding="utf-8"))
    w = max(1.5, float(data.get("width", 2.0)))
    h = max(2.72, float(data.get("height", 2.72)))
    scale = 140.0
    pad = 40.0
    svg_w = w * scale + 2 * pad
    svg_h = h * scale + 2 * pad
    colors = SKY130_RULES["colors"]

    def sx(x: float) -> float:
        return pad + x * scale

    def sy(y: float) -> float:
        return svg_h - pad - y * scale

    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {svg_w:.1f} {svg_h:.1f}" '
        f'style="background:#11151c;font-family:monospace">',
        f'<text x="12" y="22" fill="#e2e8f0" font-size="14">{escape(str(data.get("name", "cell")))} '
        f'({w:.2f}um x {h:.2f}um)</text>',
    ]
    for rc in data.get("rects", []):
        layer = rc["layer"]
        if layer not in colors:
            continue
        x = sx(rc["x1"])
        y = sy(rc["y2"])
        rw = max(1.0, (rc["x2"] - rc["x1"]) * scale)
        rh = max(1.0, (rc["y2"] - rc["y1"]) * scale)
        opacity = "0.22" if layer == "nwell" else "0.78"
        parts.append(
            f'<rect x="{x:.1f}" y="{y:.1f}" width="{rw:.1f}" height="{rh:.1f}" '
            f'fill="{colors[layer]}" fill-opacity="{opacity}" stroke="{colors[layer]}" stroke-width="0.8"/>'
        )
    for _, lx, ly, text in data.get("labels", []):
        parts.append(
            f'<text x="{sx(lx):.1f}" y="{sy(ly):.1f}" fill="#ffffff" font-size="11" '
            f'text-anchor="middle" font-weight="bold">{escape(str(text))}</text>'
        )
    for viol in drc_boxes or []:
        bbox = viol.get("bbox")
        if bbox and len(bbox) == 4:
            x = sx(bbox[0])
            y = sy(bbox[3])
            rw = max(6.0, (bbox[2] - bbox[0]) * scale)
            rh = max(6.0, (bbox[3] - bbox[1]) * scale)
            parts.append(
                f'<rect x="{x:.1f}" y="{y:.1f}" width="{rw:.1f}" height="{rh:.1f}" '
                f'fill="#ff0033" fill-opacity="0.28" stroke="#ff0033" stroke-width="2.5" stroke-dasharray="4 2"/>'
            )
    parts.append("</svg>")
    Path(svg_out).write_text("\n".join(parts), encoding="utf-8")
    return str(svg_out)
