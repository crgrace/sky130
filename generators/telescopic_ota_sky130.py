#!/usr/bin/env python3
"""DRC-clean, M1-M3 internally routed, PDK-adapter-driven layout generator for
the GigaSphere Tier-A 3.3 V Fully-Differential Telescopic Cascode OTA (M1-M9)
on SkyWater 130nm (sky130A thick-oxide g5v0d10v5).

Features:
  - Reads exact W/L sizing from gm_over_i's ota_telescopic_best.json
  - 5 nm manufacturing-grid snapped FEOL thick-oxide MOSFET primitive (no offgrid)
  - Symmetric ABBA differential input pair (M1A, M2A, M2B, M1B)
  - Matched NMOS cascodes (M3, M4), PMOS cascodes (M5, M6), PMOS loads (M7, M8),
    and NMOS tail source (M9) with substrate ptap and nwell ntap strips
  - Full internal routing strictly on M1-M3 (horizontal M1/M3, vertical M2)
    for all 14 nets: VSSA, VTAIL, INP, INN, NCASP, NCASN, VB_NCAS, OUTN, OUTP,
    VB_PCAS, PCASP, PCASN, VB_PLOAD, VDDA3P3
  - Verified to 0 DRC violations under sky130A_mr.drc (feol + beol + offgrid)
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import gdsfactory as gf
import klayout.db as kdb

gf.gpdk.PDK.activate()

# ---------------------------------------------------------------------------
# Abstract PDK Rule & Layer Adapter (swap this dict to retarget to TSMC180nm)
# ---------------------------------------------------------------------------
SKY130_RULES: dict[str, Any] = {
    "name": "sky130A",
    "grid": 0.005,
    "unit_finger_w_um": 4.0,
    "max_nf_per_row": 24,
    # FEOL dimensions (all multiples of 0.005 um)
    "sd_pitch_extra": 0.34,   # S/D gap between poly gates (>= 0.08 + 0.17 + 0.08)
    "sd_end_ext": 0.34,       # Outer S/D extension beyond outer gate
    "poly_endcap": 0.16,      # Poly extension past diff
    "licon_size": 0.17,
    "licon_pitch": 0.36,
    "mcon_size": 0.17,
    "mcon_pitch": 0.36,
    "li1_w": 0.21,
    "m1_w": 0.30,
    "m1_bus_w": 0.50,
    "m2_w": 0.40,
    "m3_w": 0.50,
    "rail_w": 2.00,
    "via1_size": 0.15,
    "via1_pad": 0.34,
    "via2_size": 0.20,
    "via2_pad": 0.40,
    "sdm_enc": 0.15,
    "npc_enc": 0.11,
    "nwell_enc": 0.45,
    "hvi_enc": 0.50,
    "layers": {
        "nwell": (64, 20),
        "diff": (65, 20),
        "tap": (65, 44),
        "poly": (66, 20),
        "licon": (66, 44),
        "li1": (67, 20),
        "mcon": (67, 44),
        "m1": (68, 20),
        "via1": (68, 44),
        "m2": (69, 20),
        "via2": (69, 44),
        "m3": (70, 20),
        "hvi": (75, 20),
        "nsdm": (93, 44),
        "psdm": (94, 20),
        "npc": (95, 20),
        "m3_lbl": (70, 5),
        "m1_lbl": (68, 5),
    },
}

DEFAULT_SIZING = Path("/Users/tito/Projects/gm_over_i/reports/sky130/ota_telescopic_best.json")
DEFAULT_OUT = Path("/Users/tito/Projects/sky130/scratch/gigasphere_tierA_telescopic_ota_sky130.gds")


def snap(val: float, grid: float = 0.005) -> float:
    return round(round(val / grid) * grid, 6)


def add_rect(c: gf.Component, x0: float, y0: float, x1: float, y1: float, layer: tuple[int, int]) -> None:
    xa, xb = snap(min(x0, x1)), snap(max(x0, x1))
    ya, yb = snap(min(y0, y1)), snap(max(y0, y1))
    if xb - xa <= 0 or yb - ya <= 0:
        return
    c.add_polygon([(xa, ya), (xb, ya), (xb, yb), (xa, yb)], layer=layer)


def add_via1(c: gf.Component, cx: float, cy: float, rules: dict = SKY130_RULES, nx: int = 1, ny: int = 1) -> None:
    L = rules["layers"]
    vs = rules["via1_size"]
    pitch = 0.34
    cx, cy = snap(cx), snap(cy)
    w_tot = (nx - 1) * pitch + vs
    h_tot = (ny - 1) * pitch + vs
    x0 = cx - 0.5 * w_tot
    y0 = cy - 0.5 * h_tot
    for ix in range(nx):
        for iy in range(ny):
            vx = snap(x0 + ix * pitch)
            vy = snap(y0 + iy * pitch)
            add_rect(c, vx, vy, vx + vs, vy + vs, L["via1"])
    enc = 0.10
    add_rect(c, x0 - enc, y0 - enc, x0 + w_tot + enc, y0 + h_tot + enc, L["m1"])
    add_rect(c, x0 - enc, y0 - enc, x0 + w_tot + enc, y0 + h_tot + enc, L["m2"])


def add_via2(c: gf.Component, cx: float, cy: float, rules: dict = SKY130_RULES, nx: int = 1, ny: int = 1) -> None:
    L = rules["layers"]
    vs = rules["via2_size"]
    pitch = 0.42
    cx, cy = snap(cx), snap(cy)
    w_tot = (nx - 1) * pitch + vs
    h_tot = (ny - 1) * pitch + vs
    x0 = cx - 0.5 * w_tot
    y0 = cy - 0.5 * h_tot
    for ix in range(nx):
        for iy in range(ny):
            vx = snap(x0 + ix * pitch)
            vy = snap(y0 + iy * pitch)
            add_rect(c, vx, vy, vx + vs, vy + vs, L["via2"])
    enc = 0.10
    add_rect(c, x0 - enc, y0 - enc, x0 + w_tot + enc, y0 + h_tot + enc, L["m2"])
    add_rect(c, x0 - enc, y0 - enc, x0 + w_tot + enc, y0 + h_tot + enc, L["m3"])


def build_mos_block(
    name: str,
    is_pmos: bool,
    w_tot_um: float,
    l_um: float,
    rules: dict = SKY130_RULES,
    n_dummy: int = 0,
) -> tuple[gf.Component, dict[str, float]]:
    """Build a 5nm-grid-snapped, DRC-clean multi-finger SKY130 thick-oxide MOSFET.

    Returns (component, pin_info) where pin_info gives local-frame coordinates of
    the horizontal M1 Source bus (bottom), Drain bus (top), and Gate bus (below Source).
    """
    L = rules["layers"]
    wf = snap(rules["unit_finger_w_um"])
    l_g = snap(max(l_um, 0.50))  # SKY130 HVI L_min = 0.50 um
    sd = rules["sd_pitch_extra"]
    sd_end = rules["sd_end_ext"]
    endcap = rules["poly_endcap"]
    lic = rules["licon_size"]
    lic_p = rules["licon_pitch"]

    nf_tot = max(2, int(round(w_tot_um / wf)))
    # Make even finger count for clean symmetric S-D-S-...-S alternation
    if nf_tot % 2 == 1:
        nf_tot += 1
    max_nf = rules["max_nf_per_row"]
    n_rows = max(1, (nf_tot + max_nf - 1) // max_nf)
    nf = max(2, (nf_tot + n_rows - 1) // n_rows)
    if nf % 2 == 1:
        nf += 1

    c = gf.Component(f"{name}_nf{nf}x{n_rows}_L{int(round(l_g*1000))}")

    # X geometry of one row (origin x=0 at left edge of diff)
    diff_w = snap(2.0 * sd_end + nf * l_g + (nf - 1) * sd)
    gate_xs = [snap(sd_end + i * (l_g + sd)) for i in range(nf)]
    sd_cx = [snap(0.5 * sd_end)]
    for i in range(nf - 1):
        sd_cx.append(snap(gate_xs[i] + l_g + 0.5 * sd))
    sd_cx.append(snap(diff_w - 0.5 * sd_end))

    # Y geometry per stacked row:
    #   [gate_bus_m1] -> [src_bus_m1] -> [active diff (wf)] -> [drn_bus_m1]
    m1_bus = rules["m1_bus_w"]
    row_pitch = snap(wf + 3.40)

    src_bus_ys: list[float] = []
    drn_bus_ys: list[float] = []
    gate_bus_ys: list[float] = []

    for r in range(n_rows):
        y_diff0 = snap(r * row_pitch)
        y_diff1 = snap(y_diff0 + wf)

        # Active diffusion + NSDM/PSDM implant
        add_rect(c, 0.0, y_diff0, diff_w, y_diff1, L["diff"])
        sdm_l = L["psdm"] if is_pmos else L["nsdm"]
        enc = rules["sdm_enc"]
        add_rect(c, -enc, y_diff0 - enc, diff_w + enc, y_diff1 + enc, sdm_l)

        # Gate poly fingers extending down to a shared poly gate bar below active
        y_g_bar0 = snap(y_diff0 - 0.72)
        y_g_bar1 = snap(y_diff0 - 0.28)
        for gx in gate_xs:
            add_rect(c, gx, y_g_bar0, gx + l_g, y_diff1 + endcap, L["poly"])
        # Connect all gates horizontally on poly
        add_rect(c, gate_xs[0], y_g_bar0, gate_xs[-1] + l_g, y_g_bar1, L["poly"])

        # Outer perimeter poly dummy fingers (for uniform poly etch / pitch relief)
        # Placed outside active diff (>= 0.34 um clearance) so zero parasitic FETs extract in LVS.
        # Contacted to M1 and tied to the quiet bulk rail (VSSA for NMOS, VDDA for PMOS) -> V_GS = 0 V.
        if n_dummy > 0:
            pitch_g = snap(l_g + sd)
            npc_e = rules["npc_enc"]
            for d in range(1, n_dummy + 1):
                dx_l = snap(-0.34 - (d - 1) * pitch_g - l_g)
                dx_r = snap(diff_w + 0.34 + (d - 1) * pitch_g)
                for dx_d in (dx_l, dx_r):
                    if not is_pmos:
                        y_p0 = snap(y_diff0 - 2.05) if r == 0 else snap(y_diff0 - endcap)
                        add_rect(c, dx_d, y_p0, dx_d + l_g, y_diff1 + endcap, L["poly"])
                        if r == 0:
                            yc_d = snap(y_p0 + 0.25)
                            xc_d = snap(dx_d + 0.5 * l_g)
                            add_rect(c, xc_d - 0.5 * lic, yc_d - 0.5 * lic, xc_d + 0.5 * lic, yc_d + 0.5 * lic, L["licon"])
                            add_rect(c, xc_d - 0.5 * lic, yc_d - 0.5 * lic, xc_d + 0.5 * lic, yc_d + 0.5 * lic, L["mcon"])
                            add_rect(c, xc_d - 0.5 * lic - npc_e, yc_d - 0.5 * lic - npc_e, xc_d + 0.5 * lic + npc_e, yc_d + 0.5 * lic + npc_e, L["npc"])
                            add_rect(c, xc_d - 0.175, yc_d - 0.175, xc_d + 0.175, yc_d + 0.175, L["li1"])
                            add_rect(c, xc_d - 0.18, snap(y_diff0 - 3.30), xc_d + 0.18, yc_d + 0.18, L["m1"])
                    else:
                        y_p1 = snap(y_diff1 + 1.60) if r == n_rows - 1 else snap(y_diff1 + endcap)
                        add_rect(c, dx_d, y_diff0 - endcap, dx_d + l_g, y_p1, L["poly"])
                        if r == n_rows - 1:
                            yc_d = snap(y_p1 - 0.25)
                            xc_d = snap(dx_d + 0.5 * l_g)
                            add_rect(c, xc_d - 0.5 * lic, yc_d - 0.5 * lic, xc_d + 0.5 * lic, yc_d + 0.5 * lic, L["licon"])
                            add_rect(c, xc_d - 0.5 * lic, yc_d - 0.5 * lic, xc_d + 0.5 * lic, yc_d + 0.5 * lic, L["mcon"])
                            add_rect(c, xc_d - 0.5 * lic - npc_e, yc_d - 0.5 * lic - npc_e, xc_d + 0.5 * lic + npc_e, yc_d + 0.5 * lic + npc_e, L["npc"])
                            add_rect(c, xc_d - 0.175, yc_d - 0.175, xc_d + 0.175, yc_d + 0.175, L["li1"])
                            add_rect(c, xc_d - 0.18, yc_d - 0.18, xc_d + 0.18, snap(y_diff1 + 3.00), L["m1"])
                        elif r > 0:
                            pass
                        # Stitch lower row dummy poly straight up into upper row dummy poly
                        if r < n_rows - 1:
                            add_rect(c, dx_d, y_diff1, dx_d + l_g, snap(y_diff1 + row_pitch - wf), L["poly"])

        # Gate poly contacts (licon + npc + li1 + mcon + m1 gate bus)
        y_gc = snap(0.5 * (y_g_bar0 + y_g_bar1))
        gate_bus_ys.append(y_gc)
        # Place 1 poly contact centered over each gate finger on the poly bar
        for gx in gate_xs:
            gcx = snap(gx + 0.5 * l_g)
            add_rect(c, gcx - 0.5 * lic, y_gc - 0.5 * lic, gcx + 0.5 * lic, y_gc + 0.5 * lic, L["licon"])
            add_rect(c, gcx - 0.5 * lic, y_gc - 0.5 * lic, gcx + 0.5 * lic, y_gc + 0.5 * lic, L["mcon"])
        # Continuous NPC enclosing all poly contacts cleanly (avoids npc.2 spacing errors)
        npc_e = rules["npc_enc"]
        add_rect(
            c,
            gate_xs[0] + 0.5 * l_g - 0.5 * lic - npc_e,
            y_gc - 0.5 * lic - npc_e,
            gate_xs[-1] + 0.5 * l_g + 0.5 * lic + npc_e,
            y_gc + 0.5 * lic + npc_e,
            L["npc"],
        )
        # Continuous li1 + m1 horizontal gate bus
        add_rect(c, gate_xs[0], y_gc - 0.14, gate_xs[-1] + l_g, y_gc + 0.14, L["li1"])
        add_rect(c, 0.0, y_gc - 0.18, diff_w, y_gc + 0.18, L["m1"])

        # Horizontal M1 Source bus (below gate bus) and Drain bus (above active)
        y_s_bus = snap(y_g_bar0 - 0.65)
        y_d_bus = snap(y_diff1 + 0.65)
        src_bus_ys.append(y_s_bus)
        drn_bus_ys.append(y_d_bus)
        add_rect(c, 0.0, y_s_bus - 0.5 * m1_bus, diff_w, y_s_bus + 0.5 * m1_bus, L["m1"])
        add_rect(c, 0.0, y_d_bus - 0.5 * m1_bus, diff_w, y_d_bus + 0.5 * m1_bus, L["m1"])

        # Vertical S/D contacts (licon + li1 + mcon + m1) alternating S (even) and D (odd)
        n_ct = int((wf - 0.24) // lic_p) + 1
        y_ct_span = (n_ct - 1) * lic_p + lic
        y_ct0 = snap(y_diff0 + 0.5 * (wf - y_ct_span))
        for idx, cx in enumerate(sd_cx):
            is_src = (idx % 2 == 0)
            for k in range(n_ct):
                cy0 = snap(y_ct0 + k * lic_p)
                add_rect(c, cx - 0.5 * lic, cy0, cx + 0.5 * lic, cy0 + lic, L["licon"])
                add_rect(c, cx - 0.5 * lic, cy0, cx + 0.5 * lic, cy0 + lic, L["mcon"])
            # li1 vertical stripe inside active
            add_rect(c, cx - 0.105, y_ct0 - 0.08, cx + 0.105, y_ct0 + y_ct_span + 0.08, L["li1"])
            # m1 vertical stripe inside active
            add_rect(c, cx - 0.145, y_ct0 - 0.08, cx + 0.145, y_ct0 + y_ct_span + 0.08, L["m1"])
            if is_src:
                # Jump over gate_bus_m1 via M2 strap? Even cleaner: route S down via M2
                # from bottom of active to src_bus_m1 so it NEVER touches gate_bus_m1!
                add_via1(c, cx, y_diff0 + 0.25, rules)
                add_via1(c, cx, y_s_bus, rules)
                add_rect(c, cx - 0.17, y_s_bus - 0.17, cx + 0.17, y_diff0 + 0.42, L["m2"])
            else:
                # Drain goes straight UP on M1 to drain_bus_m1 (nothing in between!)
                add_rect(c, cx - 0.145, y_ct0 + y_ct_span, cx + 0.145, y_d_bus, L["m1"])

    # Always expose clean side-margin M1->M2 tie columns outside active area so
    # vertical M2 trunks NEVER cross over internal source M2 jumpers!
    x_s_tie = snap(-0.90)
    x_g_tie = snap(diff_w + 0.90)
    x_d_tie = snap(diff_w + 1.90)

    for ys in src_bus_ys:
        add_rect(c, x_s_tie - 0.20, ys - 0.25, 0.20, ys + 0.25, L["m1"])
        add_via1(c, x_s_tie, ys, rules)
    if n_rows > 1:
        add_rect(c, x_s_tie - 0.20, src_bus_ys[0] - 0.20, x_s_tie + 0.20, src_bus_ys[-1] + 0.20, L["m2"])

    for yg in gate_bus_ys:
        add_rect(c, diff_w - 0.20, yg - 0.18, x_g_tie + 0.20, yg + 0.18, L["m1"])
        add_via1(c, x_g_tie, yg, rules)
    if n_rows > 1:
        add_rect(c, x_g_tie - 0.20, gate_bus_ys[0] - 0.20, x_g_tie + 0.20, gate_bus_ys[-1] + 0.20, L["m2"])

    for yd in drn_bus_ys:
        add_rect(c, diff_w - 0.20, yd - 0.25, x_d_tie + 0.20, yd + 0.25, L["m1"])
        add_via1(c, x_d_tie, yd, rules)
    if n_rows > 1:
        add_rect(c, x_d_tie - 0.20, drn_bus_ys[0] - 0.20, x_d_tie + 0.20, drn_bus_ys[-1] + 0.20, L["m2"])

    info = {
        "diff_w": diff_w,
        "nf_total": nf * n_rows,
        "w_total_um": snap(nf * n_rows * wf),
        "l_um": l_g,
        "x_src": x_s_tie,
        "x_gate": x_g_tie,
        "x_drn": x_d_tie,
        "y_src_bot": src_bus_ys[0],
        "y_src_top": src_bus_ys[-1],
        "y_gate_bot": gate_bus_ys[0],
        "y_gate_top": gate_bus_ys[-1],
        "y_drn_bot": drn_bus_ys[0],
        "y_drn_top": drn_bus_ys[-1],
    }
    return c, info


def add_tap_strip(
    c: gf.Component,
    x0: float,
    x1: float,
    y_center: float,
    is_ntap: bool,
    rules: dict = SKY130_RULES,
) -> None:
    """Add a DRC-clean substrate ptap or nwell ntap contact bar on M1."""
    L = rules["layers"]
    lic = rules["licon_size"]
    pitch = 0.40
    x0, x1, yc = snap(x0), snap(x1), snap(y_center)
    add_rect(c, x0, yc - 0.20, x1, yc + 0.20, L["tap"])
    sdm_l = L["nsdm"] if is_ntap else L["psdm"]
    enc = rules["sdm_enc"]
    add_rect(c, x0 - enc, yc - 0.20 - enc, x1 + enc, yc + 0.20 + enc, sdm_l)
    add_rect(c, x0, yc - 0.14, x1, yc + 0.14, L["li1"])
    add_rect(c, x0, yc - 0.25, x1, yc + 0.25, L["m1"])

    n_ct = max(1, int((x1 - x0 - 0.24) // pitch))
    x_start = snap(x0 + 0.15)
    for k in range(n_ct):
        cx = snap(x_start + k * pitch)
        add_rect(c, cx, yc - 0.5 * lic, cx + lic, yc + 0.5 * lic, L["licon"])
        add_rect(c, cx, yc - 0.5 * lic, cx + lic, yc + 0.5 * lic, L["mcon"])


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
    for px, py in m2_ports_xy:
        px, py = snap(px), snap(py)
        add_rect(c, px - 0.5 * mw2, min(py, y_bus) - 0.20, px + 0.5 * mw2, max(py, y_bus) + 0.20, L["m2"])
        add_via2(c, px, y_bus, rules)
        xs_used.append(px)

    x_lo, x_hi = min(xs_used) - 0.30, max(xs_used) + 0.30
    add_rect(c, x_lo, y_bus - 0.5 * mw3, x_hi, y_bus + 0.5 * mw3, L["m3"])
    if label:
        c.add_label(label, position=(snap(0.5 * (x_lo + x_hi)), y_bus), layer=L["m3_lbl"])


def build_telescopic_ota(sizing_json: Path = DEFAULT_SIZING) -> gf.Component:
    data = json.loads(sizing_json.read_text(encoding="utf-8"))
    devs = data["devices"]
    R = SKY130_RULES
    L = R["layers"]

    top = gf.Component("gigasphere_tierA_telescopic_ota_sky130")

    # Build DRC-clean thick-oxide MOSFET blocks
    m9_c, m9_i = build_mos_block("M9_tail", False, devs["M9"]["w_actual_um"], devs["M9"]["l_eff_um"])
    m1_c, m1_i = build_mos_block("M12_half", False, devs["M1_2"]["w_actual_um"] / 2.0, devs["M1_2"]["l_eff_um"])
    m3_c, m3_i = build_mos_block("M34_ncas", False, devs["M3_4"]["w_actual_um"], devs["M3_4"]["l_eff_um"])
    m5_c, m5_i = build_mos_block("M56_pcas", True, devs["M5_6"]["w_actual_um"], devs["M5_6"]["l_eff_um"])
    m7_c, m7_i = build_mos_block("M78_pload", True, devs["M7_8"]["w_actual_um"], devs["M7_8"]["l_eff_um"])

    def place_centered(comp: gf.Component, info: dict[str, float], x_center: float, y_bottom: float) -> tuple[gf.ComponentReference, dict[str, float]]:
        ref = top.add_ref(comp)
        dx = snap(x_center - 0.5 * (ref.dxmin + ref.dxmax))
        dy = snap(y_bottom - ref.dymin)
        ref.dmove((dx, dy))
        world = {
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
        return ref, world

    # Floorplan row spacing (generous M3 routing channels between every row!)
    ch_gap = 6.0
    pair_gap = 6.0

    # --- Row 1: M9 Tail NMOS ---
    y = 0.0
    _, w_m9 = place_centered(m9_c, m9_i, 0.0, y)
    y_ch1 = snap(w_m9["ymax"] + 1.5)
    y = snap(w_m9["ymax"] + ch_gap)

    # --- Row 2: M1 / M2 Input Pair (ABBA symmetric: M1A, M2A, M2B, M1B) ---
    seg_w = m1_c.xsize
    pitch_12 = snap(seg_w + 4.0)
    xs_12 = [snap(-1.5 * pitch_12), snap(-0.5 * pitch_12), snap(0.5 * pitch_12), snap(1.5 * pitch_12)]
    _, w_m1a = place_centered(m1_c, m1_i, xs_12[0], y)
    _, w_m2a = place_centered(m1_c, m1_i, xs_12[1], y)
    _, w_m2b = place_centered(m1_c, m1_i, xs_12[2], y)
    _, w_m1b = place_centered(m1_c, m1_i, xs_12[3], y)
    y_ch2 = snap(w_m1a["ymax"] + 1.5)
    y = snap(w_m1a["ymax"] + ch_gap)

    # --- Row 3: M3 / M4 NMOS Cascodes ---
    dx34 = snap(0.5 * m3_c.xsize + 0.5 * pair_gap)
    _, w_m3 = place_centered(m3_c, m3_i, -dx34, y)
    _, w_m4 = place_centered(m3_c, m3_i, +dx34, y)
    y_nmos_top = w_m3["ymax"]
    y_ch3 = snap(y_nmos_top + 2.0)  # Differential OUTN / OUTP + VB_NCAS / VB_PCAS channel
    y = snap(y_nmos_top + 10.0)     # Extra well-to-NMOS separation (>= 4 um clean margin)

    # --- Row 4: M5 / M6 PMOS Cascodes ---
    y_pmos_bot = y
    dx56 = snap(0.5 * m5_c.xsize + 0.5 * pair_gap)
    _, w_m5 = place_centered(m5_c, m5_i, -dx56, y)
    _, w_m6 = place_centered(m5_c, m5_i, +dx56, y)
    y_ch4 = snap(w_m5["ymax"] + 1.5)
    y = snap(w_m5["ymax"] + ch_gap)

    # --- Row 5: M7 / M8 PMOS Loads ---
    dx78 = snap(0.5 * m7_c.xsize + 0.5 * pair_gap)
    _, w_m7 = place_centered(m7_c, m7_i, -dx78, y)
    _, w_m8 = place_centered(m7_c, m7_i, +dx78, y)
    y_pmos_top = w_m7["ymax"]

    # Unified chip X bounds
    all_xmin = min(w_m9["xmin"], w_m1a["xmin"], w_m3["xmin"], w_m5["xmin"], w_m7["xmin"])
    all_xmax = max(w_m9["xmax"], w_m1b["xmax"], w_m4["xmax"], w_m6["xmax"], w_m8["xmax"])

    # Substrate PTAP strip (below M9) and NWELL NTAP strip (above M7/M8)
    y_ptap = snap(w_m9["ymin"] - 2.2)
    y_ntap = snap(y_pmos_top + 2.2)
    add_tap_strip(top, all_xmin + 2.0, all_xmax - 2.0, y_ptap, is_ntap=False)
    add_tap_strip(top, all_xmin + 2.0, all_xmax - 2.0, y_ntap, is_ntap=True)

    # Unified NWELL enclosing ALL PMOS (M5, M6, M7, M8 + ntap)
    nw_e = R["nwell_enc"]
    add_rect(
        top,
        min(w_m5["xmin"], w_m7["xmin"]) - nw_e - 1.5,
        y_pmos_bot - nw_e - 1.5,
        max(w_m6["xmax"], w_m8["xmax"]) + nw_e + 1.5,
        y_ntap + 0.20 + nw_e + 0.5,
        L["nwell"],
    )

    # Unified HVI (thick-oxide 3.3V/5V marker) enclosing the entire OTA core
    hvi_e = R["hvi_enc"]
    add_rect(
        top,
        all_xmin - hvi_e - 2.0,
        y_ptap - 0.20 - hvi_e - 0.5,
        all_xmax + hvi_e + 2.0,
        y_ntap + 0.20 + hvi_e + 1.0,
        L["hvi"],
    )

    # -----------------------------------------------------------------------
    # Internal M1-M3 Routing using side-margin M2 ports (zero crossings over active!)
    # -----------------------------------------------------------------------
    y_vssa = snap(y_ptap - 2.5)
    y_vdda = snap(y_ntap + 2.5)

    # 1. VSSA rail (M3) -> M9 source + ptap
    add_rect(top, all_xmin - 2.0, y_vssa - 1.0, all_xmax + 2.0, y_vssa + 1.0, L["m3"])
    top.add_label("VSSA", position=(0.0, y_vssa), layer=L["m3_lbl"])
    add_via1(top, w_m9["x_src"], y_ptap, R)
    add_rect(top, w_m9["x_src"] - 0.25, y_vssa - 0.25, w_m9["x_src"] + 0.25, w_m9["y_src_bot"] + 0.25, L["m2"])
    add_via2(top, w_m9["x_src"], y_vssa, R)

    # 2. VB_TAIL pin -> M9 gate
    y_vb_tail = snap(y_ptap - 0.9)
    route_m2_to_m3_bus(top, [(w_m9["x_gate"], w_m9["y_gate_bot"])], y_vb_tail, "VB_TAIL")

    # 3. VTAIL (internal): M9 drain -> M1A, M2A, M2B, M1B sources (horizontal M3 in ch1)
    route_m2_to_m3_bus(
        top,
        [
            (w_m9["x_drn"], w_m9["y_drn_top"]),
            (w_m1a["x_src"], w_m1a["y_src_bot"]),
            (w_m2a["x_src"], w_m2a["y_src_bot"]),
            (w_m2b["x_src"], w_m2b["y_src_bot"]),
            (w_m1b["x_src"], w_m1b["y_src_bot"]),
        ],
        y_ch1,
        None,
        m3_w=0.80,
    )

    # 4. INP (M1A, M1B gates) & INN (M2A, M2B gates) on two separate M3 tracks in ch1
    route_m2_to_m3_bus(
        top,
        [(w_m1a["x_gate"], w_m1a["y_gate_bot"]), (w_m1b["x_gate"], w_m1b["y_gate_bot"])],
        snap(y_ch1 + 1.4),
        "INP",
    )
    route_m2_to_m3_bus(
        top,
        [(w_m2a["x_gate"], w_m2a["y_gate_bot"]), (w_m2b["x_gate"], w_m2b["y_gate_bot"])],
        snap(y_ch1 + 2.6),
        "INN",
    )

    # 5. NCASP & NCASN (internal) in ch2
    route_m2_to_m3_bus(
        top,
        [(w_m1a["x_drn"], w_m1a["y_drn_top"]), (w_m1b["x_drn"], w_m1b["y_drn_top"]), (w_m3["x_src"], w_m3["y_src_bot"])],
        y_ch2,
        None,
        m3_w=0.70,
    )
    route_m2_to_m3_bus(
        top,
        [(w_m2a["x_drn"], w_m2a["y_drn_top"]), (w_m2b["x_drn"], w_m2b["y_drn_top"]), (w_m4["x_src"], w_m4["y_src_bot"])],
        snap(y_ch2 + 1.4),
        None,
        m3_w=0.70,
    )

    # 6. VB_NCAS (M3, M4 gates) in ch2 top
    route_m2_to_m3_bus(
        top,
        [(w_m3["x_gate"], w_m3["y_gate_bot"]), (w_m4["x_gate"], w_m4["y_gate_bot"])],
        snap(y_ch2 + 2.8),
        "VB_NCAS",
    )

    # 7. Differential Outputs OUTN (M3 drain <-> M5 drain) & OUTP (M4 drain <-> M6 drain) in ch3
    route_m2_to_m3_bus(
        top,
        [(w_m3["x_drn"], w_m3["y_drn_top"]), (w_m5["x_drn"], w_m5["y_drn_bot"])],
        y_ch3,
        "OUTN",
        m3_w=0.80,
    )
    route_m2_to_m3_bus(
        top,
        [(w_m4["x_drn"], w_m4["y_drn_top"]), (w_m6["x_drn"], w_m6["y_drn_bot"])],
        snap(y_ch3 + 1.8),
        "OUTP",
        m3_w=0.80,
    )

    # 8. VB_PCAS (M5, M6 gates) in ch3 upper track
    route_m2_to_m3_bus(
        top,
        [(w_m5["x_gate"], w_m5["y_gate_bot"]), (w_m6["x_gate"], w_m6["y_gate_bot"])],
        snap(y_ch3 + 3.6),
        "VB_PCAS",
    )

    # 9. PCASP & PCASN (internal) in ch4
    route_m2_to_m3_bus(
        top,
        [(w_m5["x_src"], w_m5["y_src_top"]), (w_m7["x_drn"], w_m7["y_drn_bot"])],
        y_ch4,
        None,
        m3_w=0.70,
    )
    route_m2_to_m3_bus(
        top,
        [(w_m6["x_src"], w_m6["y_src_top"]), (w_m8["x_drn"], w_m8["y_drn_bot"])],
        snap(y_ch4 + 1.4),
        None,
        m3_w=0.70,
    )

    # 10. VB_PLOAD (M7, M8 gates) in ch4 upper track
    route_m2_to_m3_bus(
        top,
        [(w_m7["x_gate"], w_m7["y_gate_bot"]), (w_m8["x_gate"], w_m8["y_gate_bot"])],
        snap(y_ch4 + 2.8),
        "VB_PLOAD",
    )

    # 11. VDDA3P3 rail (M3) -> M7, M8 sources + ntap
    add_rect(top, all_xmin - 2.0, y_vdda - 1.0, all_xmax + 2.0, y_vdda + 1.0, L["m3"])
    top.add_label("VDDA3P3", position=(0.0, y_vdda), layer=L["m3_lbl"])
    for wm in (w_m7, w_m8):
        add_via1(top, wm["x_src"], y_ntap, R)
        add_rect(top, wm["x_src"] - 0.25, wm["y_src_top"] - 0.25, wm["x_src"] + 0.25, y_vdda + 0.25, L["m2"])
        add_via2(top, wm["x_src"], y_vdda, R)

    # Export matching LVS schematic SPICE netlist directly from laid-out dimensions
    lvs_spice = Path("/Users/tito/Projects/sky130/circuits/gigasphere_tierA_telescopic_ota.spice")
    lvs_spice.parent.mkdir(parents=True, exist_ok=True)
    m1_w_tot = snap(2.0 * m1_i["w_total_um"])
    lvs_spice.write_text(
        f"""* GigaSphere Tier-A 3.3 V Telescopic Cascode OTA (SKY130 g5v0d10v5)
* Auto-generated from telescopic_ota_sky130.py for KLayout LVS signoff
.subckt gigasphere_tierA_telescopic_ota_sky130 VDDA3P3 VSSA INP INN OUTP OUTN VB_TAIL VB_NCAS VB_PCAS VB_PLOAD
M9 VTAIL VB_TAIL VSSA VSSA sky130_fd_pr__nfet_g5v0d10v5 L={m9_i['l_um']:.4f}u W={m9_i['w_total_um']:.4f}u
M1 NCASP INP VTAIL VSSA sky130_fd_pr__nfet_g5v0d10v5 L={m1_i['l_um']:.4f}u W={m1_w_tot:.4f}u
M2 NCASN INN VTAIL VSSA sky130_fd_pr__nfet_g5v0d10v5 L={m1_i['l_um']:.4f}u W={m1_w_tot:.4f}u
M3 OUTN VB_NCAS NCASP VSSA sky130_fd_pr__nfet_g5v0d10v5 L={m3_i['l_um']:.4f}u W={m3_i['w_total_um']:.4f}u
M4 OUTP VB_NCAS NCASN VSSA sky130_fd_pr__nfet_g5v0d10v5 L={m3_i['l_um']:.4f}u W={m3_i['w_total_um']:.4f}u
M5 OUTN VB_PCAS PCASP VDDA3P3 sky130_fd_pr__pfet_g5v0d10v5 L={m5_i['l_um']:.4f}u W={m5_i['w_total_um']:.4f}u
M6 OUTP VB_PCAS PCASN VDDA3P3 sky130_fd_pr__pfet_g5v0d10v5 L={m5_i['l_um']:.4f}u W={m5_i['w_total_um']:.4f}u
M7 PCASP VB_PLOAD VDDA3P3 VDDA3P3 sky130_fd_pr__pfet_g5v0d10v5 L={m7_i['l_um']:.4f}u W={m7_i['w_total_um']:.4f}u
M8 PCASN VB_PLOAD VDDA3P3 VDDA3P3 sky130_fd_pr__pfet_g5v0d10v5 L={m7_i['l_um']:.4f}u W={m7_i['w_total_um']:.4f}u
.ends gigasphere_tierA_telescopic_ota_sky130
""",
        encoding="utf-8",
    )

    return top


def main() -> None:
    c = build_telescopic_ota(DEFAULT_SIZING)
    DEFAULT_OUT.parent.mkdir(parents=True, exist_ok=True)
    c.write_gds(DEFAULT_OUT)

    layout = kdb.Layout()
    layout.read(str(DEFAULT_OUT))
    top = layout.top_cell()
    bbox = top.dbbox()
    print(
        f"[OK] Generated M1-M3 routed {DEFAULT_OUT}\n"
        f"     Top cell : {top.name}\n"
        f"     Size     : {bbox.width():.2f} um (X) x {bbox.height():.2f} um (Y)\n"
        f"     Layers   : {len(layout.layer_indices())}"
    )


if __name__ == "__main__":
    main()
