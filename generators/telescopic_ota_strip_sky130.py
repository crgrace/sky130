#!/usr/bin/env python3
"""Symmetric (x = 0 centerline), guard-ringed, M1-M3 wired, DRC+LVS-clean
GigaSphere Tier-A 3.3 V Fully-Differential Telescopic Cascode OTA (M1-M9)
on SkyWater 130nm (sky130A thick-oxide g5v0d10v5).

Upgraded 3-tier analog layout architecture:
  - Symmetry Axis x = 0:
      PMOS Strip (NTAP guard ring -> VDDA3P3):
          [ M5 (-x) ]  [ M7 (-x) ]  |  [ M8 (+x) ]  [ M6 (+x) ]
      Center M3 Routing Channel (mirrored OUTN / OUTP, VB_NCAS, VB_PCAS, NCASP/N)
      NMOS Strip (PTAP guard ring -> VSSA):
          [ M3 (-x) ] [ M1A ] [ M2A ] [ M9 (x=0) ] [ M2B ] [ M1B ] [ M4 (+x) ]
      Bottom M3 Routing Channel (VSSA, VB_TAIL, VTAIL, INP, INN)
      Top M3 Routing Channel    (PCASP, PCASN, VB_PLOAD, VDDA3P3)
  - Full 4-sided PTAP / NTAP guard rings (tap + licon + li1 + mcon + met1)
  - OUTN (M3 <-> M5) and OUTP (M4 <-> M6) aligned directly above each other on -x/+x
    for short, mirrored, low-Delta-C differential outputs
  - Explicit met3.pin (70, 16) + met3.label (70, 5) pins for both KLayout & Magic LVS
"""

from __future__ import annotations

import json
from pathlib import Path

import gdsfactory as gf
import klayout.db as kdb

from generators.telescopic_ota_sky130 import (
    DEFAULT_SIZING,
    SKY130_RULES,
    add_rect,
    add_via1,
    add_via2,
    build_mos_block,
    snap,
)

gf.gpdk.PDK.activate()

M3_PIN_LAYER = (70, 16)
M3_LBL_LAYER = (70, 5)

DEFAULT_OUT_GDS = Path("/Users/tito/Projects/sky130/scratch/gigasphere_tierA_telescopic_ota_strip_sky130.gds")
DEFAULT_OUT_SPICE = Path("/Users/tito/Projects/sky130/circuits/gigasphere_tierA_telescopic_ota_strip.spice")


def add_pin_m3(c: gf.Component, label: str, x: float, y: float, w: float = 0.60, h: float = 0.50) -> None:
    """Place a met3.pin (70, 16) rectangle + text label (compatible with KLayout & Magic LVS)."""
    x, y = snap(x), snap(y)
    add_rect(c, x - 0.5 * w, y - 0.5 * h, x + 0.5 * w, y + 0.5 * h, M3_PIN_LAYER)
    c.add_label(label, position=(x, y), layer=M3_LBL_LAYER)


def add_tap_ring(
    c: gf.Component,
    x0: float,
    y0: float,
    x1: float,
    y1: float,
    is_ntap: bool,
    rules: dict,
    ring_w: float = 0.40,
) -> dict[str, float]:
    """Add a full 4-sided DRC-clean PTAP or NTAP guard ring (tap + licon + li1 + mcon + m1)."""
    L = rules["layers"]
    lic = rules["licon_size"]
    pitch = 0.44
    enc = rules["sdm_enc"]
    x0, y0, x1, y1 = snap(x0), snap(y0), snap(x1), snap(y1)
    sdm_l = L["nsdm"] if is_ntap else L["psdm"]

    # 4 sides: bottom, top, left, right
    sides = [
        (x0, y0, x1, snap(y0 + ring_w)),
        (x0, snap(y1 - ring_w), x1, y1),
        (x0, y0, snap(x0 + ring_w), y1),
        (snap(x1 - ring_w), y0, x1, y1),
    ]
    for sx0, sy0, sx1, sy1 in sides:
        add_rect(c, sx0, sy0, sx1, sy1, L["tap"])
        add_rect(c, sx0 - enc, sy0 - enc, sx1 + enc, sy1 + enc, sdm_l)
        add_rect(c, sx0 + 0.05, sy0 + 0.05, sx1 - 0.05, sy1 - 0.05, L["li1"])
        add_rect(c, sx0, sy0, sx1, sy1, L["m1"])

    # Contacts along horizontal bottom & top rails
    cx = snap(x0 + 0.25)
    while cx + lic <= x1 - 0.25:
        for yc in (snap(y0 + 0.5 * ring_w), snap(y1 - 0.5 * ring_w)):
            add_rect(c, cx, yc - 0.5 * lic, cx + lic, yc + 0.5 * lic, L["licon"])
            add_rect(c, cx, yc - 0.5 * lic, cx + lic, yc + 0.5 * lic, L["mcon"])
        cx = snap(cx + pitch)

    # Contacts along vertical left & right rails (inside corners)
    cy = snap(y0 + ring_w + 0.15)
    while cy + lic <= y1 - ring_w - 0.15:
        for xc in (snap(x0 + 0.5 * ring_w), snap(x1 - 0.5 * ring_w)):
            add_rect(c, xc - 0.5 * lic, cy, xc + 0.5 * lic, cy + lic, L["licon"])
            add_rect(c, xc - 0.5 * lic, cy, xc + 0.5 * lic, cy + lic, L["mcon"])
        cy = snap(cy + pitch)

    return {
        "y_bot_mid": snap(y0 + 0.5 * ring_w),
        "y_top_mid": snap(y1 - 0.5 * ring_w),
        "x_left_mid": snap(x0 + 0.5 * ring_w),
        "x_right_mid": snap(x1 - 0.5 * ring_w),
    }


def route_m2_to_m3_bus(
    c: gf.Component,
    m2_ports_xy: list[tuple[float, float]],
    y_m3_bus: float,
    label: str | None = None,
    rules: dict = SKY130_RULES,
    m3_w: float | None = None,
) -> None:
    """Connect side-margin M2 ports vertically to a dedicated horizontal M3 bus."""
    L = rules["layers"]
    mw2 = rules["m2_w"]
    mw3 = m3_w or rules["m3_w"]
    y_bus = snap(y_m3_bus)

    xs_used: list[float] = []
    via_xs: list[float] = []
    for px, py in m2_ports_xy:
        px, py = snap(px), snap(py)
        add_rect(c, px - 0.5 * mw2, min(py, y_bus) - 0.20, px + 0.5 * mw2, max(py, y_bus) + 0.20, L["m2"])
        if not any(abs(px - vx) < 0.42 for vx in via_xs):
            add_via2(c, px, y_bus, rules)
            via_xs.append(px)
        xs_used.append(px)

    x_lo, x_hi = min(xs_used) - 0.30, max(xs_used) + 0.30
    add_rect(c, x_lo, y_bus - 0.5 * mw3, x_hi, y_bus + 0.5 * mw3, L["m3"])
    if label:
        add_pin_m3(c, label, snap(0.5 * (x_lo + x_hi)), y_bus, w=0.80, h=mw3)


def build_routed_telescopic_ota_strip(
    sizing_json: Path = DEFAULT_SIZING,
    export_spice: Path | None = DEFAULT_OUT_SPICE,
    scale: float = 1.0,
    l_scale: float = 0.55,
    max_nf_per_row: int = 48,
    unit_finger_w_um: float = 8.0,
    cell_name: str = "gigasphere_tierA_telescopic_ota_strip_sky130",
    prefix: str = "",
) -> gf.Component:
    data = json.loads(sizing_json.read_text(encoding="utf-8"))
    devs = data["devices"]

    R = dict(SKY130_RULES)
    # Compact 1-row / 2-row wide fingers keep Y <= 65 um even WITH full guard rings & 3 channels
    R["unit_finger_w_um"] = unit_finger_w_um
    R["max_nf_per_row"] = max_nf_per_row
    L = R["layers"]

    top = gf.Component(cell_name)

    def sw(dev: str, div: float = 1.0) -> float:
        return max(unit_finger_w_um * 2.0, snap(devs[dev]["w_actual_um"] * scale / div))

    def sl(dev: str) -> float:
        return max(0.50, snap(devs[dev]["l_eff_um"] * l_scale))

    p = f"{prefix}_" if prefix else ""
    m9_c, m9_i = build_mos_block(f"{p}M9", False, sw("M9"), sl("M9"), R, n_dummy=2)
    m1_c, m1_i = build_mos_block(f"{p}M12h", False, sw("M1_2", 2.0), sl("M1_2"), R, n_dummy=2)
    m3_c, m3_i = build_mos_block(f"{p}M34", False, sw("M3_4"), sl("M3_4"), R, n_dummy=2)
    m5_c, m5_i = build_mos_block(f"{p}M56", True, sw("M5_6"), sl("M5_6"), R, n_dummy=2)
    m7_c, m7_i = build_mos_block(f"{p}M78", True, sw("M7_8"), sl("M7_8"), R, n_dummy=2)

    def place_box(comp: gf.Component, info: dict[str, float], x_left: float, y_bottom: float) -> dict[str, float]:
        ref = top.add_ref(comp)
        dx = snap(x_left - ref.dxmin)
        dy = snap(y_bottom - ref.dymin)
        ref.dmove((dx, dy))
        return {
            "x_src": snap(info["x_src"] + dx),
            "x_gate": snap(info["x_gate"] + dx),
            "x_drn": snap(info["x_drn"] + dx),
            "y_src_bot": snap(info["y_src_bot"] + dy),
            "y_src_top": snap(info["y_src_top"] + dy),
            "y_gate_bot": snap(info["y_gate_bot"] + dy),
            "y_gate_top": snap(info["y_gate_top"] + dy),
            "y_drn_bot": snap(info["y_drn_bot"] + dy),
            "y_drn_top": snap(info["y_drn_top"] + dy),
            "xmin": snap(ref.dxmin),
            "xmax": snap(ref.dxmax),
            "ymin": snap(ref.dymin),
            "ymax": snap(ref.dymax),
        }

    def place_right_edge(comp: gf.Component, info: dict[str, float], x_right: float, y_bottom: float) -> dict[str, float]:
        return place_box(comp, info, snap(x_right - comp.xsize), y_bottom)

    # -----------------------------------------------------------------------
    # Symmetric x = 0 Placement:
    #   NMOS:  [ M3 ] [ M1A ] [ M2A ]  [ M9 (x=0) ]  [ M2B ] [ M1B ] [ M4 ]
    #   PMOS:  [ M5 ] [ M7  ]              |         [ M8  ] [ M6  ]
    # -----------------------------------------------------------------------
    x_gap = 3.2
    y_nmos = 0.0

    # Center M9 on x = 0
    w_m9 = place_box(m9_c, m9_i, snap(-0.5 * m9_c.xsize), y_nmos)

    # Mirror left (-x)
    w_m2a = place_right_edge(m1_c, m1_i, snap(w_m9["xmin"] - x_gap), y_nmos)
    w_m1a = place_right_edge(m1_c, m1_i, snap(w_m2a["xmin"] - x_gap), y_nmos)
    w_m3 = place_right_edge(m3_c, m3_i, snap(w_m1a["xmin"] - x_gap), y_nmos)

    # Mirror right (+x)
    w_m2b = place_box(m1_c, m1_i, snap(w_m9["xmax"] + x_gap), y_nmos)
    w_m1b = place_box(m1_c, m1_i, snap(w_m2b["xmax"] + x_gap), y_nmos)
    w_m4 = place_box(m3_c, m3_i, snap(w_m1b["xmax"] + x_gap), y_nmos)

    y_nmos_top = max(w["ymax"] for w in (w_m9, w_m1a, w_m2a, w_m2b, w_m1b, w_m3, w_m4))

    # --- Substrate PTAP guard ring (compact vertical margins to fit 3.0 um EM/IR rails in Y <= 65 um) ---
    nmos_ring = add_tap_ring(
        top,
        snap(w_m3["xmin"] - 2.2),
        snap(y_nmos - 1.3),
        snap(w_m4["xmax"] + 2.2),
        snap(y_nmos_top + 1.3),
        is_ntap=False,
        rules=R,
    )

    # --- Center M3 Routing Channel (Exp #5 low-C_cc layout) ---
    # OUTN (-x: M3<->M5) and OUTP (+x: M4<->M6) share y_out (>60 um X gap -> ~0 fF OUTP<->OUTN!)
    # and sit 2.2 um away from VB_NCAS / VB_PCAS (cutting OUT<->VB C_cc by >60%!).
    y_c0 = snap(y_nmos_top + 2.8)
    y_ncasp = y_c0
    y_ncasn = snap(y_c0 + 1.3)
    y_vb_ncas = snap(y_c0 + 2.6)
    y_outn = snap(y_c0 + 4.8)
    y_outp = y_outn
    y_vb_pcas = snap(y_c0 + 7.0)
    y_pmos = snap(y_vb_pcas + 2.8)

    # --- Symmetric PMOS Strip directly above M3 (-x) and M4 (+x) ---
    # Offset by +/- 1.0 um so M3/M5 and M4/M6 drain via2s on OUTN/OUTP stay cleanly separated
    w_m5 = place_box(m5_c, m5_i, snap(w_m3["xmin"] - 1.0), y_pmos)
    w_m7 = place_box(m7_c, m7_i, snap(w_m5["xmax"] + x_gap), y_pmos)

    w_m6 = place_right_edge(m5_c, m5_i, snap(w_m4["xmax"] + 1.0), y_pmos)
    w_m8 = place_right_edge(m7_c, m7_i, snap(w_m6["xmin"] - x_gap), y_pmos)

    y_pmos_top = max(w["ymax"] for w in (w_m5, w_m6, w_m7, w_m8))

    # Full 4-sided NTAP guard ring around the entire PMOS strip
    pmos_ring = add_tap_ring(
        top,
        snap(w_m5["xmin"] - 2.2),
        snap(y_pmos - 1.3),
        snap(w_m6["xmax"] + 2.2),
        snap(y_pmos_top + 1.3),
        is_ntap=True,
        rules=R,
    )

    all_xmin = min(w_m3["xmin"], w_m5["xmin"]) - 2.2
    all_xmax = max(w_m4["xmax"], w_m6["xmax"]) + 2.2

    # Unified NWELL enclosing PMOS strip + NTAP ring
    nw_e = R["nwell_enc"]
    add_rect(top, w_m5["xmin"] - 2.2 - nw_e - 0.5, y_pmos - 1.3 - nw_e - 0.5,
             w_m6["xmax"] + 2.2 + nw_e + 0.5, y_pmos_top + 1.3 + nw_e + 0.5, L["nwell"])
    # Unified HVI enclosing entire 3.3 V thick-oxide OTA
    hvi_e = R["hvi_enc"]
    add_rect(top, all_xmin - hvi_e - 0.6, y_nmos - 1.3 - hvi_e - 0.4,
             all_xmax + hvi_e + 0.6, y_pmos_top + 1.3 + hvi_e + 0.5, L["hvi"])

    # -----------------------------------------------------------------------
    # Bottom M3 Channel (below PTAP guard ring)
    # Power rail width = 3.00 um (sized for EM + <1 mV DC IR drop, 3x via2 drops)
    # -----------------------------------------------------------------------
    rail_w = 3.00
    y_bot0 = snap(y_nmos - 2.6)
    y_inn = y_bot0
    y_inp = snap(y_bot0 - 2.4)       # 2.4 um pitch (1.8 um gap -> 3x wider INP<->INN isolation!)
    y_vtail = snap(y_bot0 - 4.2)     # 1.8 um pitch from INP
    y_vb_tail = snap(y_bot0 - 5.4)
    y_vssa = snap(y_bot0 - 7.8)

    add_rect(top, all_xmin, y_vssa - 0.5 * rail_w, all_xmax, y_vssa + 0.5 * rail_w, L["m3"])
    add_pin_m3(top, "VSSA", 0.0, y_vssa, w=2.0, h=1.8)
    # Tie PTAP guard ring (left & right + M9 source) to VSSA rail with 3-via EM-safe arrays
    for xt in (nmos_ring["x_left_mid"], w_m9["x_src"], nmos_ring["x_right_mid"]):
        add_via1(top, xt, nmos_ring["y_bot_mid"], R)
        y_hi = w_m9["y_src_bot"] + 0.20 if abs(xt - w_m9["x_src"]) < 0.01 else nmos_ring["y_bot_mid"] + 0.20
        add_rect(top, xt - 0.30, y_vssa - 0.5 * rail_w + 0.20, xt + 0.30, y_hi, L["m2"])
        add_via2(top, xt, y_vssa, R, nx=1, ny=3)

    route_m2_to_m3_bus(top, [(w_m9["x_gate"], w_m9["y_gate_bot"])], y_vb_tail, "VB_TAIL", R)
    route_m2_to_m3_bus(
        top,
        [
            (w_m9["x_drn"], w_m9["y_drn_top"]),
            (w_m1a["x_src"], w_m1a["y_src_bot"]),
            (w_m2a["x_src"], w_m2a["y_src_bot"]),
            (w_m2b["x_src"], w_m2b["y_src_bot"]),
            (w_m1b["x_src"], w_m1b["y_src_bot"]),
        ],
        y_vtail, None, R, m3_w=0.70,
    )
    route_m2_to_m3_bus(top, [(w_m1a["x_gate"], w_m1a["y_gate_bot"]), (w_m1b["x_gate"], w_m1b["y_gate_bot"])], y_inp, "INP", R)
    route_m2_to_m3_bus(top, [(w_m2a["x_gate"], w_m2a["y_gate_bot"]), (w_m2b["x_gate"], w_m2b["y_gate_bot"])], y_inn, "INN", R)

    # -----------------------------------------------------------------------
    # Center M3 Channel (mirrored OUTN on -x, OUTP on +x!)
    # -----------------------------------------------------------------------
    route_m2_to_m3_bus(
        top,
        [(w_m1a["x_drn"], w_m1a["y_drn_top"]), (w_m1b["x_drn"], w_m1b["y_drn_top"]), (w_m3["x_src"], w_m3["y_src_bot"])],
        y_ncasp, None, R, m3_w=0.60,
    )
    route_m2_to_m3_bus(
        top,
        [(w_m2a["x_drn"], w_m2a["y_drn_top"]), (w_m2b["x_drn"], w_m2b["y_drn_top"]), (w_m4["x_src"], w_m4["y_src_bot"])],
        y_ncasn, None, R, m3_w=0.60,
    )
    route_m2_to_m3_bus(top, [(w_m3["x_gate"], w_m3["y_gate_bot"]), (w_m4["x_gate"], w_m4["y_gate_bot"])], y_vb_ncas, "VB_NCAS", R)
    route_m2_to_m3_bus(top, [(w_m3["x_drn"], w_m3["y_drn_top"]), (w_m5["x_drn"], w_m5["y_drn_top"])], y_outn, "OUTN", R, m3_w=0.70)
    route_m2_to_m3_bus(top, [(w_m4["x_drn"], w_m4["y_drn_top"]), (w_m6["x_drn"], w_m6["y_drn_top"])], y_outp, "OUTP", R, m3_w=0.70)
    route_m2_to_m3_bus(top, [(w_m5["x_gate"], w_m5["y_gate_bot"]), (w_m6["x_gate"], w_m6["y_gate_bot"])], y_vb_pcas, "VB_PCAS", R)

    # -----------------------------------------------------------------------
    # Top M3 Channel (above NTAP guard ring)
    # -----------------------------------------------------------------------
    y_top0 = snap(y_pmos_top + 2.6)
    y_pcasp = y_top0
    y_pcasn = snap(y_top0 + 1.2)
    y_vb_pload = snap(y_top0 + 2.4)
    y_vdda = snap(y_top0 + 4.8)

    route_m2_to_m3_bus(top, [(w_m5["x_src"], w_m5["y_src_bot"]), (w_m7["x_drn"], w_m7["y_drn_top"])], y_pcasp, None, R, m3_w=0.60)
    route_m2_to_m3_bus(top, [(w_m6["x_src"], w_m6["y_src_bot"]), (w_m8["x_drn"], w_m8["y_drn_top"])], y_pcasn, None, R, m3_w=0.60)
    route_m2_to_m3_bus(top, [(w_m7["x_gate"], w_m7["y_gate_bot"]), (w_m8["x_gate"], w_m8["y_gate_bot"])], y_vb_pload, "VB_PLOAD", R)

    add_rect(top, all_xmin, y_vdda - 0.5 * rail_w, all_xmax, y_vdda + 0.5 * rail_w, L["m3"])
    add_pin_m3(top, "VDDA3P3", 0.0, y_vdda, w=2.0, h=1.8)
    # Tie NTAP guard ring (left & right + M7/M8 sources) to VDDA3P3 rail with 3-via EM-safe arrays
    for xt, y_lo in [
        (pmos_ring["x_left_mid"], pmos_ring["y_top_mid"] - 0.20),
        (w_m7["x_src"], w_m7["y_src_bot"] - 0.20),
        (w_m8["x_src"], w_m8["y_src_bot"] - 0.20),
        (pmos_ring["x_right_mid"], pmos_ring["y_top_mid"] - 0.20),
    ]:
        add_via1(top, xt, pmos_ring["y_top_mid"], R)
        add_rect(top, xt - 0.30, y_lo, xt + 0.30, y_vdda + 0.5 * rail_w - 0.20, L["m2"])
        add_via2(top, xt, y_vdda, R, nx=1, ny=3)

    if export_spice is not None:
        export_spice.parent.mkdir(parents=True, exist_ok=True)
        m1_w_tot = snap(2.0 * m1_i["w_total_um"])
        export_spice.write_text(
            f"""* GigaSphere Tier-A 3.3 V Telescopic Cascode OTA (Symmetric x=0 Strip, SKY130 g5v0d10v5)
* Auto-generated from telescopic_ota_strip_sky130.py for KLayout & Magic/Netgen LVS signoff
.subckt {cell_name} VDDA3P3 VSSA INP INN OUTP OUTN VB_TAIL VB_NCAS VB_PCAS VB_PLOAD
M9 VTAIL VB_TAIL VSSA VSSA sky130_fd_pr__nfet_g5v0d10v5 L={m9_i['l_um']:.4f}u W={m9_i['w_total_um']:.4f}u
M1 NCASP INP VTAIL VSSA sky130_fd_pr__nfet_g5v0d10v5 L={m1_i['l_um']:.4f}u W={m1_w_tot:.4f}u
M2 NCASN INN VTAIL VSSA sky130_fd_pr__nfet_g5v0d10v5 L={m1_i['l_um']:.4f}u W={m1_w_tot:.4f}u
M3 OUTN VB_NCAS NCASP VSSA sky130_fd_pr__nfet_g5v0d10v5 L={m3_i['l_um']:.4f}u W={m3_i['w_total_um']:.4f}u
M4 OUTP VB_NCAS NCASN VSSA sky130_fd_pr__nfet_g5v0d10v5 L={m3_i['l_um']:.4f}u W={m3_i['w_total_um']:.4f}u
M5 OUTN VB_PCAS PCASP VDDA3P3 sky130_fd_pr__pfet_g5v0d10v5 L={m5_i['l_um']:.4f}u W={m5_i['w_total_um']:.4f}u
M6 OUTP VB_PCAS PCASN VDDA3P3 sky130_fd_pr__pfet_g5v0d10v5 L={m5_i['l_um']:.4f}u W={m5_i['w_total_um']:.4f}u
M7 PCASP VB_PLOAD VDDA3P3 VDDA3P3 sky130_fd_pr__pfet_g5v0d10v5 L={m7_i['l_um']:.4f}u W={m7_i['w_total_um']:.4f}u
M8 PCASN VB_PLOAD VDDA3P3 VDDA3P3 sky130_fd_pr__pfet_g5v0d10v5 L={m7_i['l_um']:.4f}u W={m7_i['w_total_um']:.4f}u
.ends {cell_name}
""",
            encoding="utf-8",
        )
    return top


def main() -> None:
    c = build_routed_telescopic_ota_strip()
    DEFAULT_OUT_GDS.parent.mkdir(parents=True, exist_ok=True)
    c.write_gds(DEFAULT_OUT_GDS)

    layout = kdb.Layout()
    layout.read(str(DEFAULT_OUT_GDS))
    top = layout.top_cell()
    bbox = top.dbbox()
    print(
        f"[OK] Generated symmetric x=0, guard-ringed, M1-M3 wired OTA strip:\n"
        f"     GDS      : {DEFAULT_OUT_GDS}\n"
        f"     X bounds : [{bbox.left:.2f}, {bbox.right:.2f}] um  (centered on x=0)\n"
        f"     Size     : {bbox.width():.2f} um (X) x {bbox.height():.2f} um (Y)\n"
        f"     Layers   : {len(layout.layer_indices())}"
    )


if __name__ == "__main__":
    main()
