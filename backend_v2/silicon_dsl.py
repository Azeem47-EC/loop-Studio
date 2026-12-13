from __future__ import annotations

import copy
import html
import json
import math
import struct
import zlib
from dataclasses import dataclass
from pathlib import Path
from typing import Any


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
    "via_size": 0.17,
    "models": {
        "pmos": "sky130_fd_pr__pfet_01v8",
        "nmos": "sky130_fd_pr__nfet_01v8",
    },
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
        "via1": (68, 44),
        "met1": (68, 20),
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
        "via1": "#6a4c93",
        "met1": "#219ebc",
        "met2": "#8338ec",
    },
}

GF180_RULES: dict[str, Any] = {
    "pdk": "gf180mcuD",
    "dbu": 0.001,
    "site_width": 0.56,
    "cell_height_default": 3.92,
    "track_pitch": 0.56,
    "rail_width": 0.6,
    "poly_len": 0.28,
    "poly_pitch": 0.56,
    "poly_ext": 0.2,
    "licon_size": 0.22,
    "diff_enc_licon": 0.08,
    "nwell_enc_diff": 0.3,
    "implant_enc_diff": 0.2,
    "li1_width": 0.23,
    "met1_width": 0.23,
    "via_size": 0.22,
    "models": {
        "pmos": "gf180mcu_fd_pr__pfet_3v3",
        "nmos": "gf180mcu_fd_pr__nfet_3v3",
    },
}

ASAP7_RULES: dict[str, Any] = {
    "pdk": "asap7",
    "dbu": 0.0001,
    "site_width": 0.108,
    "cell_height_default": 0.27,
    "track_pitch": 0.048,
    "rail_width": 0.036,
    "poly_len": 0.016,
    "poly_pitch": 0.064,
    "poly_ext": 0.024,
    "licon_size": 0.022,
    "diff_enc_licon": 0.012,
    "nwell_enc_diff": 0.036,
    "implant_enc_diff": 0.024,
    "li1_width": 0.024,
    "met1_width": 0.032,
    "via_size": 0.024,
    "models": {
        "pmos": "asap7_pmos",
        "nmos": "asap7_nmos",
    },
}

CUSTOM_3NM_RULES: dict[str, Any] = {
    "pdk": "custom_gaa_3nm",
    "dbu": 0.0001,
    "site_width": 0.096,
    "cell_height_default": 0.24,
    "track_pitch": 0.048,
    "rail_width": 0.032,
    "poly_len": 0.014,
    "poly_pitch": 0.056,
    "poly_ext": 0.02,
    "licon_size": 0.02,
    "diff_enc_licon": 0.01,
    "nwell_enc_diff": 0.03,
    "implant_enc_diff": 0.02,
    "li1_width": 0.022,
    "met1_width": 0.028,
    "via_size": 0.02,
    "models": {
        "pmos": "gaa_pmos",
        "nmos": "gaa_nmos",
    },
}

PDK_RULES: dict[str, dict[str, Any]] = {
    "sky130A": SKY130_RULES,
    "sky130": SKY130_RULES,
    "gf180mcuD": GF180_RULES,
    "gf180": GF180_RULES,
    "asap7": ASAP7_RULES,
    "custom_gaa_3nm": CUSTOM_3NM_RULES,
}


def _deep_merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    merged = copy.deepcopy(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(merged.get(key), dict):
            merged[key] = _deep_merge(merged[key], value)
        else:
            merged[key] = copy.deepcopy(value)
    return merged


def load_rules(profile: str | Path | dict[str, Any] | None = None, rule_file: str | Path | None = None) -> dict[str, Any]:
    """Load built-in or JSON-defined PDK rules (SKY130, GF180, ASAP7, or custom)."""
    if isinstance(profile, dict):
        base_name = str(profile.get("base", "sky130A"))
        return _deep_merge(PDK_RULES.get(base_name, SKY130_RULES), profile)
    path = Path(rule_file or str(profile or "")).expanduser() if (rule_file or profile) else None
    if path and path.is_file() and path.suffix.lower() == ".json":
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            raise ValueError("PDK rule file must contain a JSON object")
        base_name = str(data.get("base", "sky130A"))
        return _deep_merge(PDK_RULES.get(base_name, SKY130_RULES), data)
    name = str(profile or "sky130A")
    if name in PDK_RULES:
        return copy.deepcopy(PDK_RULES[name])
    raise ValueError(f"Unknown PDK profile '{name}'. Built-ins: {', '.join(sorted(PDK_RULES))}")


@dataclass
class Rect:
    layer: str
    x1: float
    y1: float
    x2: float
    y2: float
    label: str = ""


class SiliconCell:
    """Symbolic 'Flexbox for Transistors' DSL that compiles to DRC-aware GDS/OAS + SVG/PNG."""

    def __init__(
        self,
        name: str,
        height_um: float | None = None,
        rules: dict[str, Any] | str | Path | None = None,
        pdk: str = "sky130A",
    ) -> None:
        self.name = name
        self.rules = rules if isinstance(rules, dict) else load_rules(rules if rules else pdk)
        self.height = float(height_um or self.rules["cell_height_default"])
        self.rects: list[Rect] = []
        self.labels: list[tuple[str, float, float, str]] = []
        self.devices: list[dict[str, Any]] = []
        self.terminals: dict[str, list[dict[str, Any]]] = {}
        self.port_order: list[str] = []
        self.next_col = 0
        self.max_x = self.rules["site_width"] * 3

    def _snap_site(self, x: float) -> float:
        sw = self.rules["site_width"]
        return math.ceil(x / sw) * sw

    def _add(self, layer: str, x1: float, y1: float, x2: float, y2: float, label: str = "") -> None:
        self.rects.append(Rect(layer, round(x1, 4), round(y1, 4), round(x2, 4), round(y2, 4), label))
        self.max_x = max(self.max_x, x2)

    def _terminal(self, net: str, layer: str, x: float, y: float) -> None:
        self.terminals.setdefault(net, []).append({"layer": layer, "x": round(x, 4), "y": round(y, 4)})
        if net not in self.port_order:
            self.port_order.append(net)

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
        """Places a legal planar FET (with automatic multi-finger folding & implants)."""
        r = self.rules
        L = float(length_um or r["poly_len"])
        fingers = max(1, int(fingers))
        w_finger = max(0.42, round(width_um / fingers, 3))
        pitch = r["poly_pitch"]
        c0 = self.next_col if col is None else int(col)
        x_start = 0.28 + c0 * pitch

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

            lic = r["licon_size"]
            cy = (y1 + y2) / 2
            sx = gx1 - 0.09
            net_left = source_net if f % 2 == 0 else drain_net
            self._add("licon", sx - lic / 2, cy - lic / 2, sx + lic / 2, cy + lic / 2, net_left)
            sd_xs.append((net_left, sx))
            self._terminal(net_left, "li1", sx, cy)
            if f == fingers - 1:
                dx = gx2 + 0.09
                net_right = drain_net if f % 2 == 0 else source_net
                self._add("licon", dx - lic / 2, cy - lic / 2, dx + lic / 2, cy + lic / 2, net_right)
                sd_xs.append((net_right, dx))
                self._terminal(net_right, "li1", dx, cy)

        for gx in gate_xs:
            self._terminal(gate_net, "li1", gx, (y1 + y2) / 2)

        info = {
            "kind": kind.lower(),
            "gate_net": gate_net,
            "source_net": source_net,
            "drain_net": drain_net,
            "width_um": width_um,
            "length_um": L,
            "fingers": fingers,
            "gate_xs": gate_xs,
            "sd_xs": sd_xs,
            "y_mid": (y1 + y2) / 2,
            "diff_bbox": [diff_x1, y1, diff_x2, y2],
        }
        self.devices.append(info)
        self.next_col = max(self.next_col, c0 + fingers + 1)
        return info

    def place_pmos(self, gate_net: str, source_net: str, drain_net: str, width_um: float, fingers: int = 1, **kwargs: Any) -> dict[str, Any]:
        return self.place_fet("pmos", gate_net, source_net, drain_net, width_um, fingers, **kwargs)

    def place_nmos(self, gate_net: str, source_net: str, drain_net: str, width_um: float, fingers: int = 1, **kwargs: Any) -> dict[str, Any]:
        return self.place_fet("nmos", gate_net, source_net, drain_net, width_um, fingers, **kwargs)

    def share_diffusion(self, left_index: int, right_index: int) -> dict[str, Any]:
        """Connects two same-kind device diffusion regions with a legal diffusion bridge."""
        try:
            left = self.devices[int(left_index)]["diff_bbox"]
            right = self.devices[int(right_index)]["diff_bbox"]
        except (IndexError, TypeError, ValueError):
            return {"ok": False, "error": "Invalid device indices for share_diffusion"}
        y1 = max(left[1], right[1])
        y2 = min(left[3], right[3])
        if y2 <= y1:
            return {"ok": False, "error": "Diffusion regions do not overlap vertically"}
        x1 = min(left[0], right[0])
        x2 = max(left[2], right[2])
        self._add("diff", x1, y1, x2, y2)
        return {"ok": True, "bbox": [x1, y1, x2, y2]}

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
            self.route_track(net, layer, x1, y1, x1, y2)
            self.route_track(net, layer, x1, y2, x2, y2)
        if add_pin:
            cx, cy = (x1 + x2) / 2, (y1 + y2) / 2
            self.labels.append((layer, cx, cy, net))
            if layer == "met1":
                self._add("met1_pin", cx - w / 2, cy - w / 2, cx + w / 2, cy + w / 2, net)

    def route_net(
        self,
        net: str,
        layer: str = "li1",
        start: tuple[float, float] | None = None,
        end: tuple[float, float] | None = None,
    ) -> dict[str, Any]:
        points = self.terminals.get(net, [])
        if start is None or end is None:
            if len(points) < 2:
                return {"ok": False, "error": f"Net '{net}' has fewer than two terminal points"}
            first, second = points[0], points[-1]
            start = (float(first["x"]), float(first["y"]))
            end = (float(second["x"]), float(second["y"]))
        self.route_track(net, layer, float(start[0]), float(start[1]), float(end[0]), float(end[1]))
        self._terminal(net, layer, float(end[0]), float(end[1]))
        return {"ok": True, "net": net, "layer": layer, "start": list(start), "end": list(end)}

    def pin(self, net: str, near: str = "VDD", layer: str = "met1") -> dict[str, Any]:
        points = self.terminals.get(net, [])
        if points:
            x = float(points[-1]["x"])
            y = float(points[-1]["y"])
        else:
            x = max(self.max_x, self.rules["site_width"] * 4) / 2
            y = self.height if str(near).upper() == "VDD" else 0.0
        w = self.rules["met1_width"]
        self.labels.append((layer, x, y, net))
        self._add("met1_pin", x - w / 2, y - w / 2, x + w / 2, y + w / 2, net)
        return {"ok": True, "net": net, "x": x, "y": y}

    def add_taps(self, vdd_name: str = "VDD", vss_name: str = "VSS") -> float:
        return self.finalize_rails_and_taps(vdd_name, vss_name)

    def finalize_rails_and_taps(self, vdd_name: str = "VDD", vss_name: str = "VSS") -> float:
        """Snaps cell width to site grid, draws continuous VDD/VSS rails, and ties N/P well taps."""
        r = self.rules
        width = self._snap_site(self.max_x + 0.35)
        rw = r["rail_width"]
        for layer in ("met1", "li1"):
            self._add(layer, 0.0, self.height - rw / 2, width, self.height + rw / 2, vdd_name)
            self._add(layer, 0.0, -rw / 2, width, rw / 2, vss_name)
        self.labels.append(("met1", width / 2, self.height, vdd_name))
        self.labels.append(("met1", width / 2, 0.0, vss_name))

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
        self._terminal(vdd_name, "met1", width / 2, self.height)
        self._terminal(vss_name, "met1", width / 2, 0.0)
        self.max_x = width
        return width

    def export_spice(self, out_dir: str | Path | None = None, cell_name: str | None = None) -> str:
        out = Path(out_dir) if out_dir else Path(".")
        out.mkdir(parents=True, exist_ok=True)
        cell = cell_name or self.name
        ports = [net for net in self.port_order if net not in ("VDD", "VSS")] + [net for net in ("VDD", "VSS") if net in self.port_order]
        lines = [f".subckt {cell} {' '.join(ports)}"]
        models = self.rules.get("models", {})
        for index, device in enumerate(self.devices, 1):
            kind = device["kind"]
            bulk = "VDD" if kind == "pmos" else "VSS"
            model = models.get(kind, kind)
            lines.append(
                f"M{index} {device['drain_net']} {device['gate_net']} {device['source_net']} {bulk} {model} "
                f"W={float(device['width_um']):.4g}u L={float(device.get('length_um', self.rules['poly_len'])):.4g}u "
                f"M={int(device['fingers'])}"
            )
        lines.append(".ends " + cell)
        path = out / f"{cell}.spice"
        path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        return str(path)

    def geometry(self) -> dict[str, Any]:
        """Plain-Python geometry payload (does not require KLayout/pya)."""
        return {
            "name": self.name,
            "pdk": self.rules.get("pdk", "sky130A"),
            "width": self.max_x,
            "height": self.height,
            "rects": [rc.__dict__ for rc in self.rects],
            "labels": self.labels,
            "devices": self.devices,
            "terminals": self.terminals,
        }

    def export_geometry(self, out_dir: str | Path) -> str:
        out = Path(out_dir)
        out.mkdir(parents=True, exist_ok=True)
        geom_path = out / f"{self.name}_geom.json"
        geom_path.write_text(json.dumps(self.geometry(), indent=2), encoding="utf-8")
        return str(geom_path)

    def export_klayout(self, out_dir: str | Path) -> dict[str, str]:
        """Writes GDS, OASIS, SPICE and geometry JSON inside KLayout headless mode."""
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

        gds_path = out / f"{self.name}.gds"
        oas_path = out / f"{self.name}.oas"
        layout.write(str(gds_path))
        layout.write(str(oas_path))
        geom_path = self.export_geometry(out)
        spice_path = self.export_spice(out)
        return {"gds": str(gds_path), "oas": str(oas_path), "geom": geom_path, "spice": spice_path}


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
        f'<text x="12" y="22" fill="#e2e8f0" font-size="14">{html.escape(str(data.get("name", "cell")))} '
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
            f'text-anchor="middle" font-weight="bold">{html.escape(str(text))}</text>'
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


def _hex_rgb(value: str) -> tuple[int, int, int]:
    value = value.lstrip("#")
    if len(value) != 6:
        return (128, 128, 128)
    return int(value[0:2], 16), int(value[2:4], 16), int(value[4:6], 16)


def _png_chunk(tag: bytes, data: bytes) -> bytes:
    return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)


def render_png_preview(
    geom_json: str | Path,
    png_out: str | Path,
    drc_boxes: list[dict[str, Any]] | None = None,
    scale: float = 90.0,
) -> str:
    """Deterministic dependency-free PNG raster of a symbolically generated layout."""
    data = json.loads(Path(geom_json).read_text(encoding="utf-8"))
    w_um = max(1.5, float(data.get("width", 2.0)))
    h_um = max(2.72, float(data.get("height", 2.72)))
    pad = 18
    width = int(w_um * scale) + pad * 2
    height = int(h_um * scale) + pad * 2
    pixels = bytearray(b"\x11\x15\x1c" * (width * height))
    colors = SKY130_RULES["colors"]

    def blend(x: int, y: int, rgb: tuple[int, int, int], alpha: float) -> None:
        if not (0 <= x < width and 0 <= y < height):
            return
        idx = (y * width + x) * 3
        pixels[idx] = int(pixels[idx] * (1 - alpha) + rgb[0] * alpha)
        pixels[idx + 1] = int(pixels[idx + 1] * (1 - alpha) + rgb[1] * alpha)
        pixels[idx + 2] = int(pixels[idx + 2] * (1 - alpha) + rgb[2] * alpha)

    def rect(rc: dict[str, Any], rgb: tuple[int, int, int], alpha: float) -> None:
        x1 = max(0, int(rc["x1"] * scale) + pad)
        x2 = min(width, int(rc["x2"] * scale) + pad)
        y1 = max(0, int((h_um - rc["y2"]) * scale) + pad)
        y2 = min(height, int((h_um - rc["y1"]) * scale) + pad)
        for y in range(y1, max(y1 + 1, y2)):
            for x in range(x1, max(x1 + 1, x2)):
                blend(x, y, rgb, alpha)

    for rc in data.get("rects", []):
        color = colors.get(rc.get("layer", ""))
        if color:
            rect(rc, _hex_rgb(color), 0.22 if rc.get("layer") == "nwell" else 0.72)
    for viol in drc_boxes or []:
        bbox = viol.get("bbox")
        if bbox and len(bbox) == 4:
            x1 = max(0, int(bbox[0] * scale) + pad)
            x2 = min(width - 1, int(bbox[2] * scale) + pad)
            y1 = max(0, int((h_um - bbox[3]) * scale) + pad)
            y2 = min(height - 1, int((h_um - bbox[1]) * scale) + pad)
            for x in range(x1, max(x1 + 1, x2)):
                for y in (y1, y2):
                    for t in range(2):
                        blend(x, min(height - 1, y + t), (255, 0, 51), 1.0)
            for y in range(y1, max(y1 + 1, y2)):
                for x in (x1, x2):
                    for t in range(2):
                        blend(min(width - 1, x + t), y, (255, 0, 51), 1.0)

    raw = b"".join(b"\x00" + bytes(pixels[y * width * 3 : (y + 1) * width * 3]) for y in range(height))
    png = (
        b"\x89PNG\r\n\x1a\n"
        + _png_chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
        + _png_chunk(b"IDAT", zlib.compress(raw, 6))
        + _png_chunk(b"IEND", b"")
    )
    Path(png_out).write_bytes(png)
    return str(png_out)
