"""Process-aware KLayout layout helper for Loop Studio.

Provides PDK-profile-driven grid snapping, multi-finger transistor folding,
legal contacts/vias, well/tap/rail/pin construction, spatial-constraint track
scoring, and dual GDS/OASIS export without hardcoded cell-name whitelists.
"""
from __future__ import annotations

import json
import math
from pathlib import Path

try:
    import pya  # type: ignore
except ImportError:  # pragma: no cover - host unit tests run without KLayout pya
    pya = None


PROFILE_DIR = Path(__file__).parent / "profiles"
CONTAINER_PROFILE = Path("/opt/loop/pdk_profile.json")


def load_pdk_profile(pdk: str = "sky130A", profile: dict | str | Path | None = None) -> dict:
    """Load a reviewed PDK profile from dict, container mount, or backend/profiles."""
    if isinstance(profile, dict):
        return profile
    if profile:
        return json.loads(Path(profile).read_text())
    if CONTAINER_PROFILE.is_file():
        return json.loads(CONTAINER_PROFILE.read_text())
    local = PROFILE_DIR / f"{pdk}.json"
    if local.is_file():
        return json.loads(local.read_text())
    raise FileNotFoundError(f"Reviewed PDK profile not found for {pdk}")


def snap_nm(value_nm: float | int, grid_nm: int = 5) -> int:
    """Snap a nanometer coordinate to the manufacturing grid."""
    if grid_nm <= 0:
        raise ValueError("grid_nm must be positive")
    return int(round(value_nm / grid_nm)) * grid_nm


def um_to_nm(value_um: float, grid_nm: int = 5) -> int:
    """Convert micrometers to grid-snapped nanometers."""
    return snap_nm(value_um * 1000.0, grid_nm)


def legal_track_heights(profile: dict) -> list[int]:
    """Return reviewed integer track heights for the PDK."""
    heights = profile.get("legal_track_heights") or []
    return [int(h) for h in heights]


def track_height_nm(track_height: float | int | None, profile: dict) -> int:
    """Convert track height (e.g. 8, 16) to cell height in nanometers."""
    site = profile["site"]
    conv = profile["track_convention"]
    site_h_nm = um_to_nm(float(site["height_um"]), int(round(profile["manufacturing_grid_um"] * 1000)))
    site_tracks = float(conv["site_tracks"])
    if track_height is None:
        return site_h_nm
    ratio = float(track_height) / site_tracks
    if ratio <= 0 or abs(ratio - round(ratio)) > 1e-6:
        raise ValueError(f"Track height {track_height} is not a positive multiple of {site_tracks}")
    return int(round(ratio)) * site_h_nm


def fold_transistor(
    total_w_um: float,
    max_finger_w_um: float = 0.90,
    min_finger_w_um: float = 0.25,
    grid_nm: int = 5,
) -> dict:
    """Fold an arbitrary total transistor width into legal DRC-safe fingers."""
    if total_w_um <= 0:
        raise ValueError("Transistor width must be positive")
    if max_finger_w_um <= 0 or min_finger_w_um <= 0:
        raise ValueError("Finger bounds must be positive")
    nf = max(1, int(math.ceil(total_w_um / max_finger_w_um - 1e-9)))
    finger_nm = snap_nm((total_w_um * 1000.0) / nf, grid_nm)
    min_nm = snap_nm(min_finger_w_um * 1000.0, grid_nm)
    while nf > 1 and finger_nm < min_nm:
        nf -= 1
        finger_nm = snap_nm((total_w_um * 1000.0) / nf, grid_nm)
    finger_nm = max(finger_nm, snap_nm(150, grid_nm))
    return {
        "nf": nf,
        "finger_w_nm": finger_nm,
        "finger_w_um": round(finger_nm / 1000.0, 4),
        "actual_total_w_um": round((nf * finger_nm) / 1000.0, 4),
    }


def score_spatial_constraints(
    constraints: list[dict],
    cell_w_nm: int,
    cell_h_nm: int,
    profile: dict,
) -> list[dict]:
    """Score and resolve pin spatial constraints onto legal routing tracks."""
    grid_nm = int(round(profile["manufacturing_grid_um"] * 1000))
    routing = profile["routing"]
    plans = []
    for idx, rule in enumerate(constraints):
        pin = rule["pin"]
        side = rule.get("side", "any")
        layer = rule.get("layer") or "met1"
        if layer not in routing:
            raise ValueError(f"Layer {layer} not in PDK routing table")
        pitch_x_um, pitch_y_um = routing[layer]["pitch_um"]
        pitch_x_nm = um_to_nm(float(pitch_x_um), grid_nm)
        pitch_y_nm = um_to_nm(float(pitch_y_um), grid_nm)
        width_nm = um_to_nm(float(routing[layer]["width_um"]), grid_nm)
        track = rule.get("track")
        offset_um = rule.get("offset_um")

        if side in ("left", "right"):
            x_nm = snap_nm(width_nm // 2 + 170 if side == "left" else cell_w_nm - width_nm // 2 - 170, grid_nm)
            max_track = max(1, (cell_h_nm // pitch_y_nm) - 1)
            chosen_track = int(track) if track is not None else min(max_track, 1 + (idx % max_track))
            y_nm = snap_nm(offset_um * 1000.0, grid_nm) if offset_um is not None else chosen_track * pitch_y_nm
            y_nm = max(pitch_y_nm, min(cell_h_nm - pitch_y_nm, y_nm))
        elif side in ("top", "bottom"):
            y_nm = snap_nm(cell_h_nm - pitch_y_nm if side == "top" else pitch_y_nm, grid_nm)
            max_track = max(1, (cell_w_nm // pitch_x_nm) - 1)
            chosen_track = int(track) if track is not None else min(max_track, 1 + (idx % max_track))
            x_nm = snap_nm(offset_um * 1000.0, grid_nm) if offset_um is not None else chosen_track * pitch_x_nm
            x_nm = max(width_nm, min(cell_w_nm - width_nm, x_nm))
        else:
            max_track = max(1, (cell_h_nm // pitch_y_nm) - 1)
            chosen_track = int(track) if track is not None else min(max_track, 1 + (idx % max_track))
            y_nm = snap_nm(offset_um * 1000.0, grid_nm) if offset_um is not None else chosen_track * pitch_y_nm
            x_nm = snap_nm((idx + 1) * pitch_x_nm, grid_nm)
            x_nm = max(width_nm, min(cell_w_nm - width_nm, x_nm))

        on_x_grid = (x_nm % pitch_x_nm == 0)
        on_y_grid = (y_nm % pitch_y_nm == 0)
        score = 1.0 - (0.0 if (on_x_grid or on_y_grid) else 0.2)
        plans.append({
            "pin": pin,
            "layer": layer,
            "side": side,
            "track": chosen_track,
            "x_nm": x_nm,
            "y_nm": y_nm,
            "width_nm": max(width_nm, 170),
            "score": score,
        })
    return plans


class CellLayout:
    """Process-aware layout builder backed by KLayout pya (or dry-run on host)."""

    # Conservative sky130A geometry constants in nm (aligned to 5nm grid).
    POLY_ENDCAP_NM = 150       # poly.8 >= 130nm
    DIFF_CONTACT_EXT_NM = 475  # gate-to-outer-contact >= 405nm so vertical li1/met2 clears adjacent poly pads >= 145nm
    POLY_CONTACT_SPACE_NM = 340  # poly-to-poly with shared licon & poly pad clearance (490nm pitch)
    POLY_SERIES_SPACE_NM = 340   # poly.2 >= 210nm; matches contact pitch so series N/P stacks align 1:1
    LICON_SIZE_NM = 170        # licon.1 = 170nm
    MCON_SIZE_NM = 170         # mcon.1 = 170nm
    VIA1_SIZE_NM = 150         # via.1a = 150nm
    LI1_MIN_W_NM = 170         # li.1 = 170nm
    LI1_MIN_AREA_NM2 = 56100   # li.6 = 0.0561um^2
    MET1_MIN_W_NM = 140        # met1.1 = 140nm
    MET1_MIN_AREA_NM2 = 83000  # met1.6 = 0.083um^2
    MET2_MIN_W_NM = 140        # met2.1 = 140nm
    MET2_MIN_AREA_NM2 = 67600  # met2.6 = 0.0676um^2
    NWELL_ENCL_NM = 190        # nwell surround >= 180nm
    NWELL_MV_ENCL_NM = 340     # mv nwell surround >= 330nm
    IMPLANT_ENCL_NM = 140      # nsd/psd surround >= 125nm
    NPC_ENCL_NM = 110          # npc surround of poly licon >= 100nm

    def __init__(
        self,
        cell_name: str,
        track_height: float | int | None = None,
        width_sites: int = 3,
        min_width_um: float | None = None,
        pdk: str = "sky130A",
        profile: dict | str | Path | None = None,
    ):
        self.cell_name = cell_name
        self.profile = load_pdk_profile(pdk, profile)
        self.grid_nm = int(round(self.profile["manufacturing_grid_um"] * 1000))
        self.site_w_nm = um_to_nm(float(self.profile["site"]["width_um"]), self.grid_nm)
        self.cell_h_nm = track_height_nm(track_height, self.profile)
        sites = max(1, int(width_sites))
        if min_width_um is not None:
            sites = max(sites, int(math.ceil((min_width_um * 1000.0) / self.site_w_nm - 1e-9)))
        self.cell_w_nm = sites * self.site_w_nm
        self.shapes_log: list[dict] = []
        self._layers: dict[str, int] = {}

        if pya is not None:
            self.layout = pya.Layout()
            self.layout.dbu = 0.001
            self.cell = self.layout.create_cell(cell_name)
        else:
            self.layout = None
            self.cell = None

    def snap(self, nm: float | int) -> int:
        return snap_nm(nm, self.grid_nm)

    def um(self, val_um: float) -> int:
        return um_to_nm(val_um, self.grid_nm)

    def ensure_width(self, min_x1_nm: int) -> int:
        """Expand cell width to the next legal site multiple if geometry exceeds it."""
        if min_x1_nm > self.cell_w_nm:
            sites = int(math.ceil(min_x1_nm / float(self.site_w_nm) - 1e-9))
            self.cell_w_nm = sites * self.site_w_nm
        return self.cell_w_nm

    def _layer_idx(self, layer_name: str) -> int:
        if layer_name in self._layers:
            return self._layers[layer_name]
        if layer_name == "areaid.standardc":
            lnum, dtype = 81, 4
        else:
            entry = self.profile["layer_map"].get(layer_name)
            if not entry:
                raise KeyError(f"Unknown PDK layer: {layer_name}")
            lnum, dtype = int(entry["layer"]), int(entry["datatype"])
        if self.layout is not None:
            idx = self.layout.layer(lnum, dtype)
        else:
            idx = len(self._layers) + 1
        self._layers[layer_name] = idx
        return idx

    def box(self, layer_name: str, x0: int, y0: int, x1: int, y1: int) -> tuple[int, int, int, int]:
        """Draw a grid-snapped rectangle on the named PDK layer."""
        sx0, sy0, sx1, sy1 = self.snap(min(x0, x1)), self.snap(min(y0, y1)), self.snap(max(x0, x1)), self.snap(max(y0, y1))
        if sx1 <= sx0 or sy1 <= sy0:
            raise ValueError(f"Degenerate box on {layer_name}: {(sx0, sy0, sx1, sy1)}")
        idx = self._layer_idx(layer_name)
        if self.cell is not None:
            self.cell.shapes(idx).insert(pya.Box(sx0, sy0, sx1, sy1))
        self.shapes_log.append({"kind": "box", "layer": layer_name, "coords": (sx0, sy0, sx1, sy1)})
        return (sx0, sy0, sx1, sy1)

    def rect_um(self, layer_name: str, x0_um: float, y0_um: float, x1_um: float, y1_um: float) -> tuple[int, int, int, int]:
        return self.box(layer_name, self.um(x0_um), self.um(y0_um), self.um(x1_um), self.um(y1_um))

    def label(self, layer_name: str, text: str, x: int, y: int):
        """Place a text label on the named PDK label layer."""
        sx, sy = self.snap(x), self.snap(y)
        idx = self._layer_idx(layer_name)
        if self.cell is not None:
            self.cell.shapes(idx).insert(pya.Text(str(text), pya.Trans(sx, sy)))
        self.shapes_log.append({"kind": "label", "layer": layer_name, "text": str(text), "pos": (sx, sy)})

    def add_pin(self, name: str, layer_base: str, x0: int, y0: int, x1: int, y1: int):
        """Draw pin geometry (.drawing, .pin) and label (.label) at box center."""
        sx0, sy0, sx1, sy1 = self.box(f"{layer_base}.drawing", x0, y0, x1, y1)
        pin_layer = f"{layer_base}.pin"
        if pin_layer in self.profile["layer_map"]:
            self.box(pin_layer, sx0, sy0, sx1, sy1)
        label_layer = f"{layer_base}.label"
        if label_layer in self.profile["layer_map"]:
            self.label(label_layer, name, (sx0 + sx1) // 2, (sy0 + sy1) // 2)

    def add_li1_pin(self, name: str, x_center: int, y_center: int, w_nm: int = 170, h_nm: int = 340):
        """Place a legal-area li1 pin pad + label at (x_center, y_center)."""
        w_nm = max(w_nm, self.LI1_MIN_W_NM)
        if w_nm * h_nm < self.LI1_MIN_AREA_NM2:
            h_nm = max(h_nm, int(math.ceil(self.LI1_MIN_AREA_NM2 / w_nm)))
        x0, y0 = self.snap(x_center - w_nm // 2), self.snap(y_center - h_nm // 2)
        self.add_pin(name, "li1", x0, y0, x0 + self.snap(w_nm), y0 + self.snap(h_nm))

    def add_met1_pin(self, name: str, x_center: int, y_center: int, w_nm: int = 300, h_nm: int = 300):
        """Place a legal-area met1 pin pad + label at (x_center, y_center)."""
        w_nm = max(w_nm, self.MET1_MIN_W_NM)
        if w_nm * h_nm < self.MET1_MIN_AREA_NM2:
            h_nm = max(h_nm, int(math.ceil(self.MET1_MIN_AREA_NM2 / w_nm)))
        x0, y0 = self.snap(x_center - w_nm // 2), self.snap(y_center - h_nm // 2)
        self.add_pin(name, "met1", x0, y0, x0 + self.snap(w_nm), y0 + self.snap(h_nm))

    def add_diff_contact(self, x_center: int, y_center: int, span_h_nm: int = 340, count: int = 1, pitch_nm: int = 340):
        """Place legal licon1 diffusion contact(s) + li1 local interconnect bar."""
        half = self.LICON_SIZE_NM // 2
        total_span = max(span_h_nm, count * self.LICON_SIZE_NM + max(0, count - 1) * (pitch_nm - self.LICON_SIZE_NM) + 160)
        li_h = max(total_span, int(math.ceil(self.LI1_MIN_AREA_NM2 / self.LI1_MIN_W_NM)) + 10)
        li_x0 = self.snap(x_center - self.LI1_MIN_W_NM // 2)
        li_y0 = self.snap(y_center - li_h // 2)
        self.box("li1.drawing", li_x0, li_y0, li_x0 + self.LI1_MIN_W_NM, li_y0 + self.snap(li_h))
        start_y = self.snap(y_center - ((count - 1) * pitch_nm) // 2)
        for idx in range(count):
            cy = self.snap(start_y + idx * pitch_nm)
            cx = self.snap(x_center)
            self.box("licon1.drawing", cx - half, cy - half, cx + half, cy + half)

    def add_poly_contact(self, x_center: int, y_center: int, pad_w_nm: int = 270, pad_h_nm: int = 330):
        """Place a DRC-legal poly contact (poly pad + licon1 + npc + li1)."""
        cx, cy = self.snap(x_center), self.snap(y_center)
        half = self.LICON_SIZE_NM // 2
        pw, ph = self.snap(max(pad_w_nm, 270)), self.snap(max(pad_h_nm, 330))
        self.box("poly.drawing", cx - pw // 2, cy - ph // 2, cx + pw // 2, cy + ph // 2)
        self.box("licon1.drawing", cx - half, cy - half, cx + half, cy + half)
        npc_half = half + self.NPC_ENCL_NM
        self.box("npc.drawing", cx - npc_half, cy - npc_half, cx + npc_half, cy + npc_half)
        li_w, li_h = 210, 330
        self.box("li1.drawing", cx - li_w // 2, cy - li_h // 2, cx + li_w // 2, cy + li_h // 2)
        return (cx, cy)

    def add_mcon(self, x_center: int, y_center: int, met1_w_nm: int = 300, met1_h_nm: int = 300):
        """Place an mcon (li1->met1) with legal enclosures and minimum metal1 area."""
        cx, cy = self.snap(x_center), self.snap(y_center)
        half = self.MCON_SIZE_NM // 2
        self.box("mcon.drawing", cx - half, cy - half, cx + half, cy + half)
        self.box("li1.drawing", cx - 100, cy - 170, cx + 100, cy + 170)
        mw = max(met1_w_nm, 290)
        mh = max(met1_h_nm, 290)
        if mw * mh < self.MET1_MIN_AREA_NM2:
            mh = max(mh, int(math.ceil(self.MET1_MIN_AREA_NM2 / mw)) + 10)
        self.box("met1.drawing", cx - mw // 2, cy - mh // 2, cx + mw // 2, cy + mh // 2)

    def add_via1(self, x_center: int, y_center: int, pad_w_nm: int = 340, pad_h_nm: int = 340):
        """Place a via1 (met1->met2) with legal enclosures (260nm bloated + 2*30nm surround) and minimum areas."""
        cx, cy = self.snap(x_center), self.snap(y_center)
        half = self.VIA1_SIZE_NM // 2
        self.box("via.drawing", cx - half, cy - half, cx + half, cy + half)
        mw = max(pad_w_nm, 330)
        mh = max(pad_h_nm, 330)
        if mw * mh < self.MET1_MIN_AREA_NM2:
            mh = max(mh, int(math.ceil(self.MET1_MIN_AREA_NM2 / mw)) + 10)
        self.box("met1.drawing", cx - mw // 2, cy - mh // 2, cx + mw // 2, cy + mh // 2)
        self.box("met2.drawing", cx - mw // 2, cy - mh // 2, cx + mw // 2, cy + mh // 2)

    def route(self, layer_base: str, points_nm: list[tuple[int, int]], width_nm: int):
        """Route an orthogonal Manhattan path across a list of (x, y) waypoints."""
        if len(points_nm) < 2:
            raise ValueError("Route requires at least 2 points")
        hw = self.snap(width_nm) // 2
        layer = f"{layer_base}.drawing"
        for (x0, y0), (x1, y1) in zip(points_nm, points_nm[1:]):
            sx0, sy0, sx1, sy1 = self.snap(x0), self.snap(y0), self.snap(x1), self.snap(y1)
            if sx0 == sx1:
                self.box(layer, sx0 - hw, min(sy0, sy1) - hw, sx0 + hw, max(sy0, sy1) + hw)
            elif sy0 == sy1:
                self.box(layer, min(sx0, sx1) - hw, sy0 - hw, max(sx0, sx1) + hw, sy0 + hw)
            else:
                # L-bend: horizontal then vertical
                self.box(layer, min(sx0, sx1) - hw, sy0 - hw, max(sx0, sx1) + hw, sy0 + hw)
                self.box(layer, sx1 - hw, min(sy0, sy1) - hw, sx1 + hw, max(sy0, sy1) + hw)

    def add_tap_column(
        self,
        x0_nm: int = 0,
        vdd: str = "VPWR",
        vss: str = "VGND",
        include_ptap: bool = True,
        include_ntap: bool = True,
    ):
        """Place a sky130A-legal well/substrate tap column (1 site = 460nm wide)."""
        col_w = self.site_w_nm
        self.ensure_width(x0_nm + col_w)
        cx = self.snap(x0_nm + col_w // 2)
        half = self.LICON_SIZE_NM // 2

        if include_ptap:
            # P-tap in pwell tied to VSS rail at y=0
            ptap_y0, ptap_y1 = 320, 760
            self.box("tap.drawing", cx - 85, ptap_y0, cx + 85, ptap_y1)
            self.box("psdm.drawing", x0_nm, 190, x0_nm + col_w, 920)
            lic_y = 540
            self.box("licon1.drawing", cx - half, lic_y - half, cx + half, lic_y + half)
            self.box("li1.drawing", cx - 125, -85, cx + 125, 720)
            self.box("mcon.drawing", cx - half, -half, cx + half, half)

        if include_ntap:
            # N-tap in nwell tied to VDD rail at y=cell_h_nm
            top = self.cell_h_nm
            ntap_y0, ntap_y1 = top - 760, top - 320
            self.box("tap.drawing", cx - 85, ntap_y0, cx + 85, ntap_y1)
            self.box("nsdm.drawing", x0_nm, top - 920, x0_nm + col_w, top - 190)
            lic_y = top - 540
            self.box("licon1.drawing", cx - half, lic_y - half, cx + half, lic_y + half)
            self.box("li1.drawing", cx - 125, top - 720, cx + 125, top + 85)
            self.box("mcon.drawing", cx - half, top - half, cx + half, top + half)

        return x0_nm + col_w

    def add_power_rails(
        self,
        vdd: str = "VPWR",
        vss: str = "VGND",
        rail_w_nm: int = 480,
        vdd_y_nm: int | None = None,
        vss_y_nm: int = 0,
        x0_nm: int = 0,
        x1_nm: int | None = None,
    ):
        """Draw horizontal met1 power/ground rails with pin & label shapes."""
        x1 = self.cell_w_nm if x1_nm is None else self.snap(x1_nm)
        x0 = self.snap(x0_nm)
        top = self.cell_h_nm if vdd_y_nm is None else self.snap(vdd_y_nm)
        bot = self.snap(vss_y_nm)
        hw = self.snap(rail_w_nm) // 2

        if vss:
            self.box("met1.drawing", x0, bot - hw, x1, bot + hw)
            self.box("li1.drawing", x0, bot - 85, x1, bot + 85)
            self.box("met1.pin", x0 + 140, bot - 85, x0 + 320, bot + 85)
            self.label("met1.label", vss, x0 + 230, bot)
        if vdd:
            self.box("met1.drawing", x0, top - hw, x1, top + hw)
            self.box("li1.drawing", x0, top - 85, x1, top + 85)
            self.box("met1.pin", x0 + 140, top - 85, x0 + 320, top + 85)
            self.label("met1.label", vdd, x0 + 230, top)

    def add_nwell(self, x0_nm: int, y0_nm: int, x1_nm: int, y1_nm: int, extend_x: bool = False):
        """Draw an nwell region (optionally extending 190nm beyond x0..x1 for abutment)."""
        pad = self.NWELL_ENCL_NM if extend_x else 0
        return self.box("nwell.drawing", x0_nm - pad, y0_nm, x1_nm + pad, y1_nm)

    def place_mos_group(
        self,
        mos_type: str,
        x0_nm: int,
        y_center_nm: int,
        w_um: float,
        l_um: float = 0.15,
        fingers: int | None = None,
        gates: list[str] | None = None,
        series: bool = False,
        device_variant: str = "std",
        max_finger_w_um: float = 0.90,
        poly_pad_y_nm: int | None = None,
    ) -> dict:
        """Place a multi-finger or series MOSFET diffusion group with legal contacts & implants.

        Returns exact terminal coordinates:
          - nodes: list of {"x": int, "y": int, "y0": int, "y1": int, "contacted": bool}
          - gates: list of {"name": str, "x": int, "y_bot": int, "y_top": int, "pad_x": int, "pad_y": int | None}
          - bbox: (x0, y0, x1, y1) of diffusion
          - next_x_nm: recommended x coordinate for next horizontal group
        """
        if mos_type not in ("nfet", "pfet"):
            raise ValueError("mos_type must be 'nfet' or 'pfet'")
        if gates is not None and fingers is None:
            num_gates = len(gates)
            finger_w_nm = self.um(w_um)
        else:
            if fingers is None:
                folded = fold_transistor(w_um, max_finger_w_um=max_finger_w_um, grid_nm=self.grid_nm)
                num_gates = folded["nf"]
                finger_w_nm = folded["finger_w_nm"]
            else:
                num_gates = int(fingers)
                finger_w_nm = self.um(w_um)
            if gates is None:
                gates = [f"G{i}" for i in range(num_gates)]
        if num_gates < 1:
            raise ValueError("Must have at least 1 gate")

        l_nm = max(self.um(l_um), 150)
        finger_w_nm = max(finger_w_nm, 250)  # >= 170 + 2*40 for contacted diffusion
        diff_y0 = self.snap(y_center_nm - finger_w_nm // 2)
        diff_y1 = self.snap(diff_y0 + finger_w_nm)
        yc = (diff_y0 + diff_y1) // 2

        # Determine gate x positions
        x_cur = self.snap(x0_nm) + self.DIFF_CONTACT_EXT_NM
        gate_xs: list[int] = []
        for idx in range(num_gates):
            gx0 = x_cur
            gx1 = gx0 + l_nm
            gate_xs.append((gx0 + gx1) // 2)
            # Draw poly gate stripe with legal overhang
            self.box("poly.drawing", gx0, diff_y0 - self.POLY_ENDCAP_NM, gx1, diff_y1 + self.POLY_ENDCAP_NM)
            if idx < num_gates - 1:
                space = self.POLY_SERIES_SPACE_NM if (series and poly_pad_y_nm is None) else self.POLY_CONTACT_SPACE_NM
                x_cur = gx1 + space
            else:
                x_cur = gx1

        diff_x0 = self.snap(x0_nm)
        diff_x1 = self.snap(x_cur + self.DIFF_CONTACT_EXT_NM)
        self.box("diff.drawing", diff_x0, diff_y0, diff_x1, diff_y1)
        self.ensure_width(diff_x1 + 140)

        # Implant surround (nsdm for nfet, psdm for pfet)
        imp = "nsdm.drawing" if mos_type == "nfet" else "psdm.drawing"
        imp_y0 = diff_y0 - self.IMPLANT_ENCL_NM
        imp_y1 = diff_y1 + self.IMPLANT_ENCL_NM
        if imp_y1 - imp_y0 < 400:
            pad = (400 - (imp_y1 - imp_y0)) // 2 + 10
            imp_y0 -= pad
            imp_y1 += pad
        self.box(imp, diff_x0 - self.IMPLANT_ENCL_NM, imp_y0, diff_x1 + self.IMPLANT_ENCL_NM, imp_y1)
        if device_variant == "hvt" and mos_type == "pfet":
            self.box("hvtp.drawing", diff_x0 - 180, diff_y0 - 180, diff_x1 + 180, diff_y1 + 180)
        elif device_variant == "lvt":
            self.box("lvtn.drawing", diff_x0 - 180, diff_y0 - 180, diff_x1 + 180, diff_y1 + 180)
        elif device_variant == "io_5v0":
            self.box("hvi.drawing", diff_x0 - 340, diff_y0 - 340, diff_x1 + 340, diff_y1 + 340)

        # Source/Drain diffusion contacts
        nodes = []
        # Left outer node
        left_cx = diff_x0 + 145
        cnt = 2 if finger_w_nm >= 700 else 1
        self.add_diff_contact(left_cx, yc, span_h_nm=min(finger_w_nm - 60, 520), count=cnt)
        nodes.append({"x": left_cx, "y": yc, "y0": diff_y0, "y1": diff_y1, "contacted": True})

        # Internal nodes between gates
        for idx in range(num_gates - 1):
            mid_x = (gate_xs[idx] + gate_xs[idx + 1]) // 2
            if not series:
                self.add_diff_contact(mid_x, yc, span_h_nm=min(finger_w_nm - 60, 520), count=cnt)
                nodes.append({"x": mid_x, "y": yc, "y0": diff_y0, "y1": diff_y1, "contacted": True})
            else:
                nodes.append({"x": mid_x, "y": yc, "y0": diff_y0, "y1": diff_y1, "contacted": False})

        # Right outer node
        right_cx = diff_x1 - 145
        self.add_diff_contact(right_cx, yc, span_h_nm=min(finger_w_nm - 60, 520), count=cnt)
        nodes.append({"x": right_cx, "y": yc, "y0": diff_y0, "y1": diff_y1, "contacted": True})

        gate_records = []
        for idx, g_cx in enumerate(gate_xs):
            pad_y = None
            if poly_pad_y_nm is not None:
                py = self.snap(poly_pad_y_nm)
                # Connect poly stripe to poly contact pad
                y_lo = min(diff_y0 - self.POLY_ENDCAP_NM, py)
                y_hi = max(diff_y1 + self.POLY_ENDCAP_NM, py)
                self.box("poly.drawing", g_cx - l_nm // 2, y_lo, g_cx + l_nm // 2, y_hi)
                self.add_poly_contact(g_cx, py)
                pad_y = py
            gate_records.append({
                "name": gates[idx] if idx < len(gates) else f"G{idx}",
                "x": g_cx,
                "y_bot": diff_y0 - self.POLY_ENDCAP_NM,
                "y_top": diff_y1 + self.POLY_ENDCAP_NM,
                "pad_x": g_cx,
                "pad_y": pad_y,
            })

        return {
            "mos_type": mos_type,
            "nf": num_gates,
            "finger_w_um": finger_w_nm / 1000.0,
            "l_um": l_nm / 1000.0,
            "nodes": nodes,
            "gates": gate_records,
            "bbox": (diff_x0, diff_y0, diff_x1, diff_y1),
            "next_x_nm": self.snap(diff_x1 + 300),
        }

    def finalize_boundaries(self, include_nwell: bool = True, nwell_y0_nm: int | None = None):
        """Add cell abutment boundaries (prBoundary + areaid) and default standard nwell."""
        self.box("prBoundary.boundary", 0, 0, self.cell_w_nm, self.cell_h_nm)
        self.box("areaid.standardc", 0, 0, self.cell_w_nm, self.cell_h_nm)
        if include_nwell:
            nw_y0 = self.snap(self.cell_h_nm // 2 - 120) if nwell_y0_nm is None else self.snap(nwell_y0_nm)
            self.add_nwell(0, nw_y0, self.cell_w_nm, self.cell_h_nm + self.NWELL_ENCL_NM, extend_x=True)

    def export(self, out_dir: str | Path = "/candidate", finalize: bool = True, include_nwell: bool = True) -> dict:
        """Write design.gds and design.oas into out_dir."""
        if self.layout is None:
            raise RuntimeError("KLayout pya is required to export GDS/OAS")
        if finalize:
            self.finalize_boundaries(include_nwell=include_nwell)
        dest = Path(out_dir)
        dest.mkdir(parents=True, exist_ok=True)
        gds_path = dest / "design.gds"
        oas_path = dest / "design.oas"
        self.layout.write(str(gds_path))
        self.layout.write(str(oas_path))
        return {
            "top_cell": self.cell_name,
            "width_um": self.cell_w_nm / 1000.0,
            "height_um": self.cell_h_nm / 1000.0,
            "gds": str(gds_path),
            "oas": str(oas_path),
        }
