#!/usr/bin/env python3
"""Parameterized DRC-Clean AND Magic+Netgen LVS-Clean Generator for ALL Remaining
GigaSphere Pipelined ADC Stage Classes on SkyWater 130nm (`sky130A`):

  - Stage 2   (`stage2_tierB_200ff`): 0.5x OTA, SC-CMFB, 19:20 MIM (190/200 fF), 18 TGATEs (cal), 1.5b Sub-ADC
  - Stage 3   (`stage3_tierB_100ff`): 0.5x OTA, SC-CMFB,  9:10 MIM ( 95/100 fF), 18 TGATEs (cal), 1.5b Sub-ADC
  - Stages 4-6 (`stage4to6_tierC_50ff`): 0.25x OTA, SC-CMFB, 5:6 MIM (47.5/50 fF), 18 TGATEs (cal, W=4/8u), 1.5b Sub-ADC
  - Stages 7-8 (`stage7to8_tierD_cal`): 0.125x OTA, SC-CMFB, 5:6 MIM (47.5/50 fF), 18 TGATEs (cal, W=4/8u), 1.5b Sub-ADC
  - Stages 9-17 (`stage9to17_tierD_g2`): 0.125x OTA, SC-CMFB, 1:1 MIM (50/50 fF, G=2.0), 12 TGATEs (no cal), 1.5b Sub-ADC
  - Stage 18  (`stage18_flash_2b`): 3x 1.8V Double-Tail Dynamic Comparators + 4:1 SC MIM dividers (-Vref/2, 0, +Vref/2)

Every single stage class generates its GDS + golden hierarchical SPICE netlist and is verified
to 0 KLayout `sky130A_mr.drc` violations and Magic + Netgen `[LVS PASS] Circuits match uniquely!`.
"""

from __future__ import annotations

from dataclasses import dataclass
import os
from pathlib import Path
import re
import tempfile

import gdsfactory as gf
import klayout.db as kdb

from generators.telescopic_ota_sky130 import (
    SKY130_RULES,
    add_rect,
    add_via1,
    build_mos_block,
    snap,
)
from generators.telescopic_ota_strip_sky130 import (
    add_pin_m3,
    add_tap_ring,
    build_routed_telescopic_ota_strip,
    route_m2_to_m3_bus,
)
from generators.mdac_mim_cap_array_sky130 import SKY130_MIM_RULES, build_mim_unit
from generators.sc_cmfb_sky130 import build_adcpipe_stage_cmfb, export_cmfb_schematic
from generators.subadc_1p5b_sky130 import _build_comp_slice, build_subadc_1p5b, export_subadc_schematic

gf.gpdk.PDK.activate()

ROOT = Path("/Users/tito/Projects/sky130")
SCRATCH = ROOT / "scratch"
CIRCUITS = ROOT / "circuits"


def _extract_m3_pins(comp: gf.Component) -> dict[str, tuple[float, float]]:
    """Extract exact local (x, y) coordinates of M3 labels inside a sub-block component."""
    with tempfile.NamedTemporaryFile(suffix=".gds", delete=False) as f:
        p = f.name
    comp.write_gds(p)
    ly = kdb.Layout()
    ly.read(p)
    os.unlink(p)
    top = ly.top_cell()
    li = ly.find_layer(70, 5)
    pins: dict[str, tuple[float, float]] = {}
    if li is not None:
        it = top.begin_shapes_rec(li)
        while not it.at_end():
            s = it.shape()
            if s.is_text():
                pt = it.trans().trans(s.text.position()).to_dtype(ly.dbu)
                pins[s.text.string] = (round(pt.x, 3), round(pt.y, 3))
            it.next()
    return pins


# ---------------------------------------------------------------------------
# 1. Parameterized LVS-Clean Differential MIM Array (with VSSA perimeter ring)
# ---------------------------------------------------------------------------
def build_param_diff_mim_array(
    name: str,
    active_core: list[list[str]],
    capm_w: float,
) -> tuple[gf.Component, str]:
    """Build a DRC+LVS-clean differential MIM array for any common-centroid `active_core` matrix.

    Uses the Stage-1 LVS-proven M1/M2/M4 collector topology:
      - Top plate (M4): VSUM exits North through a 1.6 um gap in the top VSSA M4 ring.
      - Bottom plate CS (M2): horizontal M2 bars -> vertical M2 collector at x_cs -> M3 pad.
      - Bottom plate CF (M2->via1->M1): drops via1 west of x_cs, bridges under x_cs on M1 -> M1 collector at x_cf -> M3 pad.
      - Full 1-unit perimeter dummy ring tied (both M2 & M4) to VSSA; East dummy column uses M1 spine under M2.
    """
    R = dict(SKY130_MIM_RULES)
    R["capm_w"] = snap(capm_w)
    R["unit_pitch"] = snap(capm_w + 1.80)  # >= 1.40 um M3 spacing (> 1.20 um capm.2b_a)
    L = R["layers"]
    p = R["unit_pitch"]
    cw = R["capm_w"]
    unit = build_mim_unit(f"{name}_u", R)

    n_act_r = len(active_core)
    n_act_c = len(active_core[0])
    n_f = sum(row.count("F") for row in active_core)
    n_s = sum(row.count("S") for row in active_core)
    n_d_core = sum(row.count("D") for row in active_core)
    assert n_f >= 1 and n_s >= 1
    if n_d_core > 0:
        assert n_d_core == 1 and active_core[-1][-1] == "D", "Core dummy must be at top-right active corner"

    pattern = [["D"] * (n_act_c + 2)] + [["D"] + row + ["D"] for row in active_core] + [["D"] * (n_act_c + 2)]
    n_rows, n_cols = len(pattern), len(pattern[0])
    n_d_total = n_rows * n_cols - n_f - n_s

    def _build_side(prefix: str) -> gf.Component:
        c = gf.Component(f"{name}_side_{prefix}")
        x_right = snap((n_cols - 1) * p + cw)
        vssa_y_top = snap((n_rows - 1) * p + cw + 1.00)
        vssa_y_bot = snap(-1.50)
        vssa_x_l = snap(-1.90)
        vssa_x_r = snap(x_right + 3.00)

        x_vsum = snap(p - 0.70)
        # Full 4-sided M4 VSSA ring with 1.4 um North gap around x_vsum
        add_rect(c, vssa_x_l, vssa_y_bot - 0.30, vssa_x_r, vssa_y_bot + 0.30, L["m4"])
        add_rect(c, vssa_x_l, vssa_y_top - 0.30, snap(x_vsum - 0.70), vssa_y_top + 0.30, L["m4"])
        add_rect(c, snap(x_vsum + 0.70), vssa_y_top - 0.30, vssa_x_r, vssa_y_top + 0.30, L["m4"])
        add_rect(c, vssa_x_l - 0.30, vssa_y_bot, vssa_x_l + 0.30, vssa_y_top, L["m4"])
        add_rect(c, vssa_x_r - 0.30, vssa_y_bot, vssa_x_r + 0.30, vssa_y_top, L["m4"])

        # 3-sided M2 VSSA C-ring (bottom, West, top stopping at x_right - 0.5)
        add_rect(c, vssa_x_l, vssa_y_bot - 0.30, vssa_x_r, vssa_y_bot + 0.30, L["m2"])
        add_rect(c, vssa_x_l, vssa_y_top - 0.30, snap(x_right - 0.5), vssa_y_top + 0.30, L["m2"])
        add_rect(c, vssa_x_l - 0.30, vssa_y_bot, vssa_x_l + 0.30, vssa_y_top, L["m2"])

        # M1 vertical spine under East dummy col (col = n_cols - 1) tied to bottom M2 VSSA ring
        x_east = snap((n_cols - 1) * p + 0.50)
        add_rect(c, x_east - 0.20, vssa_y_bot - 0.20, x_east + 0.20, snap((n_rows - 2) * p + 0.70), L["m1"])
        add_rect(c, x_east - 0.075, vssa_y_bot - 0.075, x_east + 0.075, vssa_y_bot + 0.075, L["via1"])

        # Single outer bottom-left corner M2 <-> M3 <-> M4 VSSA tie
        add_rect(c, vssa_x_l - 0.10, vssa_y_bot - 0.10, vssa_x_l + 0.10, vssa_y_bot + 0.10, L["via2"])
        add_rect(c, vssa_x_l - 0.35, vssa_y_bot - 0.35, vssa_x_l + 0.35, vssa_y_bot + 0.35, L["m2"])
        add_rect(c, vssa_x_l - 0.35, vssa_y_bot - 0.35, vssa_x_l + 0.35, vssa_y_bot + 0.35, L["m3"])
        add_rect(c, vssa_x_l - 0.10, vssa_y_bot - 0.10, vssa_x_l + 0.10, vssa_y_bot + 0.10, L["via3"])
        add_rect(c, vssa_x_l - 0.35, vssa_y_bot - 0.35, vssa_x_l + 0.35, vssa_y_bot + 0.35, L["m4"])
        c.add_label(f"VSSA_{prefix}", position=(snap(0.5 * (vssa_x_l + vssa_x_r)), vssa_y_bot), layer=L["m4_lbl"])

        def _tie_dummy(x0: float, y0: float, cy: float | None = None, cx: float | None = None) -> None:
            ty, tx = snap(y0 + 0.50), snap(x0 + 0.50)
            if cy is not None:
                add_rect(c, tx - 0.20, min(ty, cy) - 0.20, tx + 0.20, max(ty, cy) + 0.20, L["m2"])
                mx = snap(x0 + 0.5 * cw)
                add_rect(c, mx - 0.20, min(y0 + 0.20, cy) - 0.20, mx + 0.20, max(y0 + cw - 0.20, cy) + 0.20, L["m4"])
            if cx is not None:
                add_rect(c, min(tx, cx) - 0.20, ty - 0.20, max(tx, cx) + 0.20, ty + 0.20, L["m2"])
                my = snap(y0 + 0.5 * cw)
                add_rect(c, min(x0 + 0.20, cx) - 0.20, my - 0.20, max(x0 + cw - 0.20, cx) + 0.20, my + 0.20, L["m4"])

        x_cf_drop = snap(x_right + 0.10)
        x_cs = snap(x_right + 0.80)
        x_cf = snap(x_right + 1.80)

        for r in range(n_rows):
            y0 = snap(r * p)
            if 1 <= r <= n_rows - 2:
                y_m4 = snap(y0 + 0.5 * cw)
                m4_end_col = (n_cols - 3) if (r == n_rows - 2 and n_d_core == 1) else (n_cols - 2)
                add_rect(c, snap(p + 0.10), y_m4 - 0.25, snap(m4_end_col * p + cw - 0.10), y_m4 + 0.25, L["m4"])

                y_m2_cs = snap(y0 + 1.15)
                y_m2_cf = snap(y0 - 0.55)
                add_rect(c, snap(p), y_m2_cs - 0.16, x_cs, y_m2_cs + 0.16, L["m2"])
                add_rect(c, snap(p), y_m2_cf - 0.16, snap(x_cf_drop + 0.18), y_m2_cf + 0.16, L["m2"])
                add_rect(c, snap(x_cf_drop - 0.075), snap(y_m2_cf - 0.075), snap(x_cf_drop + 0.075), snap(y_m2_cf + 0.075), L["via1"])
                add_rect(c, snap(x_cf_drop - 0.20), snap(y_m2_cf - 0.20), snap(x_cf + 0.20), snap(y_m2_cf + 0.20), L["m1"])

            for col in range(n_cols):
                x0 = snap(col * p)
                ref = c.add_ref(unit)
                ref.dmove((x0, y0))
                kind = pattern[r][col]
                if kind == "S":
                    add_rect(c, x0 + 0.34, y0 + 0.45, x0 + 0.66, y_m2_cs + 0.16, L["m2"])
                elif kind == "F":
                    add_rect(c, x0 + 0.34, y_m2_cf - 0.16, x0 + 0.66, y0 + 0.55, L["m2"])
                elif kind == "D":
                    if r == 0:
                        _tie_dummy(x0, y0, cy=vssa_y_bot)
                    elif r == n_rows - 1:
                        _tie_dummy(x0, y0, cy=vssa_y_top)
                    elif col == 0:
                        _tie_dummy(x0, y0, cx=vssa_x_l)
                    elif col == n_cols - 1:
                        my = snap(y0 + 0.5 * cw)
                        add_rect(c, x0 + cw - 0.20, my - 0.20, vssa_x_r + 0.20, my + 0.20, L["m4"])
                        add_rect(c, x0 + 0.50 - 0.075, y0 + 0.50 - 0.075, x0 + 0.50 + 0.075, y0 + 0.50 + 0.075, L["via1"])
                    else:
                        mx = snap(x0 + 0.5 * cw)
                        add_rect(c, mx - 0.20, y0 + cw - 0.20, mx + 0.20, vssa_y_top + 0.20, L["m4"])
                        tx = snap(x0 + 0.50)
                        add_rect(c, tx - 0.075, y0 + 0.50 - 0.075, tx + 0.075, y0 + 0.50 + 0.075, L["via1"])
                        add_rect(c, tx - 0.20, y0 + 0.30, tx + 0.20, vssa_y_top + 0.20, L["m1"])
                        add_rect(c, tx - 0.075, vssa_y_top - 0.075, tx + 0.075, vssa_y_top + 0.075, L["via1"])

        # Left vertical M4 collector for VSUM -> via3 -> M3 pad at y_m3_pad
        y_bot_m4 = snap(1 * p + 0.5 * cw)
        y_m3_pad = snap(vssa_y_top + 1.40)
        add_rect(c, snap(x_vsum - 0.25), y_bot_m4 - 0.25, snap(x_vsum + 0.25), y_m3_pad + 0.26, L["m4"])
        for r in range(1, n_rows - 1):
            ym = snap(r * p + 0.5 * cw)
            add_rect(c, snap(x_vsum - 0.25), ym - 0.25, snap(p + 0.20), ym + 0.25, L["m4"])
        add_rect(c, snap(x_vsum - 0.10), snap(y_m3_pad - 0.10), snap(x_vsum + 0.10), snap(y_m3_pad + 0.10), L["via3"])
        add_rect(c, snap(x_vsum - 0.26), snap(y_m3_pad - 0.26), snap(x_vsum + 0.26), snap(y_m3_pad + 0.26), L["m3"])
        add_rect(c, snap(x_vsum - 0.26), snap(y_m3_pad - 0.26), snap(x_vsum + 0.26), snap(y_m3_pad + 0.26), L["m4"])
        c.add_label(f"VSUM_{prefix}", position=(x_vsum, y_m3_pad), layer=L["m3_lbl"])
        c.add_label(f"VSUM_{prefix}", position=(x_vsum, y_m3_pad), layer=L["m3_pin"])

        # Right vertical collectors: CS on M2 (x_cs), CF on M1 (x_cf) -> M3 pads at y_m3_pad
        add_rect(c, x_cs - 0.16, snap(1 * p + 1.15 - 0.16), x_cs + 0.16, y_m3_pad + 0.25, L["m2"])
        add_rect(c, x_cf - 0.18, snap(1 * p - 0.55 - 0.18), x_cf + 0.18, y_m3_pad + 0.26, L["m1"])
        add_rect(c, snap(x_cf - 0.075), snap(y_m3_pad - 0.075), snap(x_cf + 0.075), snap(y_m3_pad + 0.075), L["via1"])
        add_rect(c, snap(x_cf - 0.26), snap(y_m3_pad - 0.26), snap(x_cf + 0.26), snap(y_m3_pad + 0.26), L["m1"])

        for xp_pad, plbl in [(x_cs, f"CS_{prefix}"), (x_cf, f"CF_{prefix}")]:
            add_rect(c, snap(xp_pad - 0.10), snap(y_m3_pad - 0.10), snap(xp_pad + 0.10), snap(y_m3_pad + 0.10), L["via2"])
            add_rect(c, snap(xp_pad - 0.26), snap(y_m3_pad - 0.26), snap(xp_pad + 0.26), snap(y_m3_pad + 0.26), L["m2"])
            add_rect(c, snap(xp_pad - 0.26), snap(y_m3_pad - 0.26), snap(xp_pad + 0.26), snap(y_m3_pad + 0.26), L["m3"])
            c.add_label(plbl, position=(xp_pad, y_m3_pad), layer=L["m3_lbl"])
            c.add_label(plbl, position=(xp_pad, y_m3_pad), layer=L["m3_pin"])
        return c

    top = gf.Component(name)
    r_n = top.add_ref(_build_side("N"))
    r_n.dmove((0.0, 0.0))
    r_p = top.add_ref(_build_side("P"))
    r_p.dmove((snap(r_n.dxmax + 3.00), 0.0))

    # Golden SPICE subckt text
    sp_lines = [f".subckt {name} VSUM_P CS_P CF_P VSUM_N CS_N CF_N VSSA"]
    for side in ("P", "N"):
        for i in range(n_f):
            sp_lines.append(f"XCF_{side}_{i} VSUM_{side} CF_{side} sky130_fd_pr__cap_mim_m3_1 w={cw:g} l={cw:g}")
        for i in range(n_s):
            sp_lines.append(f"XCS_{side}_{i} VSUM_{side} CS_{side} sky130_fd_pr__cap_mim_m3_1 w={cw:g} l={cw:g}")
        for i in range(n_d_total):
            sp_lines.append(f"XDUM_{side}_{i} VSSA VSSA sky130_fd_pr__cap_mim_m3_1 w={cw:g} l={cw:g}")
    sp_lines.append(f".ends {name}")
    return top, "\n".join(sp_lines)


# ---------------------------------------------------------------------------
# 2. Parameterized LVS-Clean 3.3 V TGATE Switch Bank (Stages 2-8 cal / 9-17 no-cal)
# ---------------------------------------------------------------------------
def build_param_tgate_switch_bank(
    name: str,
    has_cal: bool = True,
    w_n: float = 8.0,
    w_p: float = 16.0,
) -> tuple[gf.Component, str, list[str]]:
    """Build DRC+LVS-clean 3.3 V thick-oxide TGATE switch bank for Stages 2-17."""
    R = dict(SKY130_RULES)
    R["unit_finger_w_um"] = 2.0 if w_n <= 4.0 else 4.0
    R["max_nf_per_row"] = 16
    L = R["layers"]

    base_per_side = [
        ("IN",    "VIN_{s}",  "CS_{s}",   "PHI1",    "PHI1B"),
        ("REFP",  "CS_{s}",   "VREFP",    "EN_REFP", "ENB_REFP"),
        ("REFN",  "CS_{s}",   "VREFN",    "EN_REFN", "ENB_REFN"),
        ("VCM",   "CS_{s}",   "VCM",      "EN_VCM",  "ENB_VCM"),
        ("FB",    "CF_{s}",   "OUT{s}",   "PHI2",    "PHI2B"),
        ("PHI1E", "VSUM_{s}", "VCM",      "PHI1E",   "PHI1EB"),
    ]
    cal_per_side = [
        ("CALP",  "CS_{s}",   "VCALP",    "EN_CALP", "ENB_CALP"),
        ("CALN",  "CS_{s}",   "VCALN",    "EN_CALN", "ENB_CALN"),
        ("MCAL",  "CS_{s}",   "MCAL_{s}", "EN_MCAL", "ENB_MCAL"),
    ]
    specs = []
    for s in ("P", "N"):
        for tag, na, nb, gn, gp in (base_per_side + (cal_per_side if has_cal else [])):
            specs.append((f"{tag}_{s}", na.format(s=s), nb.format(s=s), gn, gp))

    track_names = [
        "VSSA", "VDDA3P3",
        "VIN_P", "VIN_N", "CS_P", "CS_N", "CF_P", "CF_N", "VSUM_P", "VSUM_N",
        "OUTP", "OUTN", "VREFP", "VREFN", "VCM",
        "PHI1", "PHI1B", "PHI1E", "PHI1EB", "PHI2", "PHI2B",
        "EN_REFP", "ENB_REFP", "EN_REFN", "ENB_REFN", "EN_VCM", "ENB_VCM",
    ]
    if has_cal:
        track_names += [
            "VCALP", "VCALN", "MCAL_P", "MCAL_N",
            "EN_CALP", "ENB_CALP", "EN_CALN", "ENB_CALN", "EN_MCAL", "ENB_MCAL",
        ]

    top = gf.Component(name)
    tgn_c, tgn_i = build_mos_block(f"{name}_N", False, w_n, 0.50, R, n_dummy=0)
    tgp_c, tgp_i = build_mos_block(f"{name}_P", True, w_p, 0.50, R, n_dummy=0)

    y_nmos = 0.0
    y_ch0 = snap(tgn_c.ysize + 3.0)
    track_y = {n: snap(y_ch0 + i * 0.85) for i, n in enumerate(track_names)}
    y_pmos = snap(y_ch0 + len(track_names) * 0.85 + 2.5)

    net_m2_ports: dict[str, list[tuple[float, float]]] = {n: [] for n in track_names}

    xn = 0.0
    n_refs = []
    for _, na, nb, gn, _ in specs:
        r = top.add_ref(tgn_c)
        dx, dy = snap(xn - r.dxmin), snap(y_nmos - r.dymin)
        r.dmove((dx, dy))
        n_refs.append(r)
        net_m2_ports[na].append((snap(tgn_i["x_src"] + dx), snap(tgn_i["y_src_top"] + dy)))
        net_m2_ports[gn].append((snap(tgn_i["x_gate"] + dx), snap(tgn_i["y_gate_top"] + dy)))
        net_m2_ports[nb].append((snap(tgn_i["x_drn"] + dx), snap(tgn_i["y_drn_top"] + dy)))
        xn = snap(r.dxmax + 2.4)

    nmos_xs = {round(px, 2) for pts in net_m2_ports.values() for px, _ in pts}
    xp = 3.5
    p_refs = []
    for _, na, nb, _, gp in specs:
        while any(
            abs((tgp_i[k] - tgp_c.dxmin + xp) - nx) < 0.70
            for k in ("x_src", "x_gate", "x_drn")
            for nx in nmos_xs
        ):
            xp = snap(xp + 0.35)
        r = top.add_ref(tgp_c)
        dx, dy = snap(xp - r.dxmin), snap(y_pmos - r.dymin)
        r.dmove((dx, dy))
        p_refs.append(r)
        net_m2_ports[na].append((snap(tgp_i["x_src"] + dx), snap(tgp_i["y_src_bot"] + dy)))
        net_m2_ports[gp].append((snap(tgp_i["x_gate"] + dx), snap(tgp_i["y_gate_bot"] + dy)))
        net_m2_ports[nb].append((snap(tgp_i["x_drn"] + dx), snap(tgp_i["y_drn_bot"] + dy)))
        xp = snap(r.dxmax + 2.4)

    x_max = max(r.dxmax for r in n_refs + p_refs)
    y_nmos_top = max(r.dymax for r in n_refs)
    y_pmos_top = max(r.dymax for r in p_refs)

    n_ring = add_tap_ring(top, -2.0, -2.0, snap(x_max + 2.0), snap(y_nmos_top + 1.4), False, R)
    p_ring = add_tap_ring(top, -2.0, snap(y_pmos - 1.4), snap(x_max + 2.0), snap(y_pmos_top + 2.0), True, R)
    add_rect(top, -2.6, snap(y_pmos - 2.0), snap(x_max + 2.6), snap(y_pmos_top + 2.6), L["nwell"])
    add_rect(top, -2.8, -2.6, snap(x_max + 2.8), snap(y_pmos_top + 2.8), L["hvi"])

    add_via1(top, -1.2, n_ring["y_top_mid"], R)
    net_m2_ports["VSSA"].append((-1.2, n_ring["y_top_mid"]))
    add_via1(top, -1.2, p_ring["y_bot_mid"], R)
    net_m2_ports["VDDA3P3"].append((-1.2, p_ring["y_bot_mid"]))

    for net in track_names:
        yt = track_y[net]
        pts = net_m2_ports[net]
        route_m2_to_m3_bus(top, pts, yt, label=None, rules=R, m3_w=0.40)
        if net not in ("VSSA", "VDDA3P3"):
            add_pin_m3(top, net, snap(max(px for px, _ in pts)), yt, w=0.55, h=0.40)

    # Top VDDA3P3 & bottom VSSA M3 rails (3.0 um wide)
    y_vssa = snap(-5.0)
    y_vdda = snap(y_pmos_top + 5.0)
    add_rect(top, -2.6, snap(y_vssa - 1.5), snap(x_max + 2.6), snap(y_vssa + 1.5), L["m3"])
    add_rect(top, -2.6, snap(y_vdda - 1.5), snap(x_max + 2.6), snap(y_vdda + 1.5), L["m3"])
    add_pin_m3(top, "VSSA", snap(0.5 * x_max), y_vssa, w=2.0, h=1.8)
    add_pin_m3(top, "VDDA3P3", snap(0.5 * x_max), y_vdda, w=2.0, h=1.8)
    # Strap M3 VSSA/VDDA3P3 tracks to rails at West edge
    add_rect(top, -2.2, y_vssa, -0.8, track_y["VSSA"] + 0.25, L["m3"])
    add_rect(top, -2.2, track_y["VDDA3P3"] - 0.25, -0.8, y_vdda, L["m3"])

    ports = [n for n in track_names if n not in ("VSSA", "VDDA3P3")] + ["VDDA3P3", "VSSA"]
    sp_lines = [f".subckt {name} {' '.join(ports)}"]
    for tag, na, nb, gn, gp in specs:
        sp_lines.append(f"XMN_{tag} {na} {gn} {nb} VSSA sky130_fd_pr__nfet_g5v0d10v5 w={w_n:g} l=0.5")
        sp_lines.append(f"XMP_{tag} {na} {gp} {nb} VDDA3P3 sky130_fd_pr__pfet_g5v0d10v5 w={w_p:g} l=0.5")
    sp_lines.append(f".ends {name}")
    return top, "\n".join(sp_lines), ports


# ---------------------------------------------------------------------------
# 3. Parameterized Full LVS-Clean MDAC Stage Builder (Stages 2..17)
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class StageSpec:
    name: str
    prefix: str
    ota_scale: float
    ota_max_nf: int
    ota_fw: float
    mim_core: list[list[str]]
    mim_cw: float
    has_cal: bool
    sw_wn: float
    sw_wp: float


CORE_19_20 = [
    ["F", "S", "F", "S", "F", "S", "F", "S", "F", "S"],
    ["S", "F", "S", "F", "S", "F", "S", "F", "S", "F"],
    ["F", "S", "F", "S", "F", "S", "F", "S", "F", "S"],
    ["S", "F", "S", "F", "S", "F", "S", "F", "F", "D"],
]
CORE_9_10 = [
    ["F", "S", "F", "S", "F"],
    ["S", "F", "S", "F", "S"],
    ["F", "S", "F", "S", "F"],
    ["S", "F", "S", "F", "D"],
]
CORE_5_6 = [
    ["F", "S", "F"],
    ["S", "F", "S"],
    ["F", "S", "F"],
    ["S", "F", "D"],
]
CORE_1_1 = [
    ["F", "S"],
    ["S", "F"],
]

STAGE_SPECS: list[StageSpec] = [
    StageSpec("gigasphere_stage2_tierB_200ff_sky130",   "S2", 0.50,  24, 8.0, CORE_19_20, 2.26, True,  8.0, 16.0),
    StageSpec("gigasphere_stage3_tierB_100ff_sky130",   "S3", 0.50,  24, 8.0, CORE_9_10,  2.26, True,  8.0, 16.0),
    StageSpec("gigasphere_stage4to6_tierC_50ff_sky130", "S4", 0.25,  16, 4.0, CORE_5_6,   2.05, True,  4.0,  8.0),
    StageSpec("gigasphere_stage7to8_tierD_cal_sky130",  "S7", 0.125, 16, 4.0, CORE_5_6,   2.05, True,  4.0,  8.0),
    StageSpec("gigasphere_stage9to17_tierD_g2_sky130",  "S9", 0.125, 16, 4.0, CORE_1_1,   3.55, False, 4.0,  8.0),
]


def build_lvs_pipeline_stage(
    spec: StageSpec,
    shared_cmfb: gf.Component | None = None,
    shared_subadc: gf.Component | None = None,
) -> tuple[Path, Path]:
    """Build GDS + golden hierarchical SPICE for any MDAC stage class (Stages 2..17)."""
    L = SKY130_RULES["layers"]
    via3_layer, m4_layer = (70, 44), (71, 20)
    m4_pin, m4_lbl = (71, 16), (71, 5)

    gds_out = SCRATCH / f"{spec.name}.gds"
    spice_out = CIRCUITS / f"{spec.name}.spice"
    ota_sp = SCRATCH / f"{spec.name}_ota.spice"
    cmfb_sp = CIRCUITS / "gigasphere_adcpipe_stage_cmfb_sky130.spice"
    sub_sp = CIRCUITS / "gigasphere_subadc_1p5b_sky130.spice"
    export_cmfb_schematic(cmfb_sp)
    export_subadc_schematic(sub_sp)

    ota_cell = f"{spec.name}_ota"
    mim_cell = f"{spec.name}_mim"
    sw_cell = f"{spec.name}_sw"

    ota_strip = build_routed_telescopic_ota_strip(
        export_spice=ota_sp,
        scale=spec.ota_scale,
        max_nf_per_row=spec.ota_max_nf,
        unit_finger_w_um=spec.ota_fw,
        cell_name=ota_cell,
        prefix=spec.prefix,
    )
    cmfb = shared_cmfb if shared_cmfb is not None else build_adcpipe_stage_cmfb(export_spice=None)
    mim_arr, mim_sp_txt = build_param_diff_mim_array(mim_cell, spec.mim_core, spec.mim_cw)
    sw_bank, sw_sp_txt, sw_ports = build_param_tgate_switch_bank(sw_cell, spec.has_cal, spec.sw_wn, spec.sw_wp)
    subadc = shared_subadc if shared_subadc is not None else build_subadc_1p5b(export_spice=None)

    top = gf.Component(spec.name)
    blocks = [("OTA", ota_strip), ("CMFB", cmfb), ("MIM", mim_arr), ("SW", sw_bank), ("SUBADC", subadc)]
    x_cursor = 0.0
    max_h = max(b.ysize for _, b in blocks)
    refs: dict[str, gf.ComponentReference] = {}
    pins_top: dict[str, dict[str, tuple[float, float]]] = {}

    for bname, blk in blocks:
        local_pins = _extract_m3_pins(blk)
        r = top.add_ref(blk)
        y_off = snap(0.5 * (max_h - blk.ysize))
        dx, dy = snap(x_cursor - r.dxmin), snap(y_off - r.dymin)
        r.dmove((dx, dy))
        refs[bname] = r
        pins_top[bname] = {k: (snap(v[0] + dx), snap(v[1] + dy)) for k, v in local_pins.items()}
        x_cursor = snap(r.dxmax + 8.0)

    def add_via3(cx: float, cy: float) -> None:
        cx, cy = snap(cx), snap(cy)
        add_rect(top, snap(cx - 0.10), snap(cy - 0.10), snap(cx + 0.10), snap(cy + 0.10), via3_layer)
        add_rect(top, snap(cx - 0.26), snap(cy - 0.26), snap(cx + 0.26), snap(cy + 0.26), L["m3"])
        add_rect(top, snap(cx - 0.26), snap(cy - 0.26), snap(cx + 0.26), snap(cy + 0.26), m4_layer)

    def add_m3_v(xc: float, y0: float, y1: float, w: float = 2.5) -> None:
        add_rect(top, snap(xc - 0.5 * w), snap(min(y0, y1)), snap(xc + 0.5 * w), snap(max(y0, y1)), L["m3"])

    def add_m4_h(x0: float, x1: float, cy: float, w: float = 0.44) -> None:
        add_rect(top, snap(min(x0, x1)), snap(cy - 0.5 * w), snap(max(x0, x1)), snap(cy + 0.5 * w), m4_layer)

    def add_m4_v(cx: float, y0: float, y1: float, w: float = 0.44) -> None:
        add_rect(top, snap(cx - 0.5 * w), snap(min(y0, y1)), snap(cx + 0.5 * w), snap(max(y0, y1)), m4_layer)

    def add_m3_bridge_v(cx: float, y0: float, y1: float, w: float = 0.44) -> None:
        ylo, yhi = (y0, y1) if y0 < y1 else (y1, y0)
        add_via3(cx, ylo)
        add_via3(cx, yhi)
        add_rect(top, snap(cx - 0.5 * w), snap(ylo), snap(cx + 0.5 * w), snap(yhi), L["m3"])

    xmin, xmax = snap(top.dxmin), snap(top.dxmax)
    blk_ymin, blk_ymax = snap(top.dymin), snap(top.dymax)

    # Power rails: shared bottom VSSA, separated top VDDA3P3 (OTA..SW) and VDD18 (SUBADC)
    y_vssa = snap(blk_ymin - 4.5)
    add_rect(top, xmin, snap(y_vssa - 2.5), xmax, snap(y_vssa + 2.5), L["m3"])
    add_pin_m3(top, "VSSA", snap(0.5 * (xmin + xmax)), y_vssa, w=2.0, h=2.0)

    bus_nets = [
        "OUTP", "OUTN", "VB_PLOAD", "VSUM_P", "VSUM_N",
        "CS_P", "CS_N", "CF_P", "CF_N",
        "VIN_P", "VIN_N", "PHI1", "PHI1B", "PHI2", "PHI2B",
    ]
    y_bus_entry = snap(blk_ymax + 1.5)
    y_bus_0 = snap(blk_ymax + 3.2)
    bus_y = {n: snap(y_bus_0 + i * 1.10) for i, n in enumerate(bus_nets)}
    y_top_rail = snap(y_bus_0 + len(bus_nets) * 1.10 + 4.0)

    x_vdda_end = snap(refs["SW"].dxmax)
    x_vdd18_start = snap(refs["SUBADC"].dxmin)
    add_rect(top, xmin, snap(y_top_rail - 2.5), x_vdda_end, snap(y_top_rail + 2.5), L["m3"])
    add_pin_m3(top, "VDDA3P3", snap(0.5 * (xmin + x_vdda_end)), y_top_rail, w=2.0, h=2.0)
    add_rect(top, x_vdd18_start, snap(y_top_rail - 1.5), xmax, snap(y_top_rail + 1.5), L["m3"])
    add_pin_m3(top, "VDD18", snap(0.5 * (x_vdd18_start + xmax)), y_top_rail, w=2.0, h=1.8)

    for bname in ("OTA", "CMFB", "SW", "SUBADC"):
        br = refs[bname]
        add_m3_v(snap(br.dxmin + 2.0), y_vssa, snap(br.dymin + 1.5), 2.5)
        add_m3_v(snap(br.dxmax - 2.0), y_vssa, snap(br.dymin + 1.5), 2.5)
    mr = refs["MIM"]
    for mx in (snap(mr.dxmin + 0.35), snap(mr.dxmax - 0.35)):
        ym = snap(mr.dymin + 0.35)
        add_via3(mx, ym)
        add_m3_v(mx, y_vssa, ym, 1.5)

    for bname in ("OTA", "CMFB", "SW"):
        br = refs[bname]
        add_m3_v(snap(br.dxmin + 1.5), snap(br.dymax - 1.5), y_top_rail, 2.0)
    add_m3_v(snap(refs["SUBADC"].dxmax - 2.0), snap(refs["SUBADC"].dymax - 1.5), y_top_rail, 2.0)

    interblock_map: dict[str, list[tuple[str, str]]] = {
        "OUTP":     [("OTA", "OUTP"), ("CMFB", "OUTP"), ("SW", "OUTP")],
        "OUTN":     [("OTA", "OUTN"), ("CMFB", "OUTN"), ("SW", "OUTN")],
        "VB_PLOAD": [("OTA", "VB_PLOAD"), ("CMFB", "VB_PLOAD")],
        "VSUM_P":   [("OTA", "INP"), ("MIM", "VSUM_P"), ("SW", "VSUM_P")],
        "VSUM_N":   [("OTA", "INN"), ("MIM", "VSUM_N"), ("SW", "VSUM_N")],
        "CS_P":     [("MIM", "CS_P"), ("SW", "CS_P")],
        "CS_N":     [("MIM", "CS_N"), ("SW", "CS_N")],
        "CF_P":     [("MIM", "CF_P"), ("SW", "CF_P")],
        "CF_N":     [("MIM", "CF_N"), ("SW", "CF_N")],
        "VIN_P":    [("SW", "VIN_P"), ("SUBADC", "INP_LO"), ("SUBADC", "INP_HI")],
        "VIN_N":    [("SW", "VIN_N"), ("SUBADC", "INN_LO"), ("SUBADC", "INN_HI")],
        "PHI1":     [("CMFB", "PHI1"), ("SW", "PHI1")],
        "PHI1B":    [("CMFB", "PHI1B"), ("SW", "PHI1B")],
        "PHI2":     [("CMFB", "PHI2"), ("SW", "PHI2")],
        "PHI2B":    [("CMFB", "PHI2B"), ("SW", "PHI2B")],
    }

    used_xs: list[float] = []
    forbidden = [snap(refs[b].dxmin + 1.5) for b in ("OTA", "CMFB", "SW")] + [snap(refs["SUBADC"].dxmax - 2.0)]

    def _slide_on_m3(px: float, bname: str) -> float:
        x = snap(px)
        if bname in ("OTA", "CMFB", "SW"):
            step = 1.20 if (x - refs[bname].dxmin) < 5.0 else -1.20
            while any(abs(x - ux) < 1.00 for ux in used_xs) or any(abs(x - fx) < 1.80 for fx in forbidden):
                x = snap(x + step)
        used_xs.append(x)
        return x

    for net, endpoints in interblock_map.items():
        yb = bus_y[net]
        xs_net = []
        for bname, pname in endpoints:
            px, py = pins_top[bname][pname]
            xb = _slide_on_m3(px, bname)
            add_via3(xb, py)
            add_m4_v(xb, py, y_bus_entry, 0.44)
            add_m3_bridge_v(xb, y_bus_entry, yb, 0.44)
            xs_net.append(xb)
        x_lo, x_hi = min(xs_net), max(xs_net)
        add_m4_h(x_lo, x_hi, yb, 0.44)
        xm = snap(0.5 * (x_lo + x_hi))
        top.add_label(net, position=(xm, yb), layer=m4_lbl)
        if net not in ("VSUM_P", "VSUM_N", "CS_P", "CS_N", "CF_P", "CF_N"):
            top.add_label(net, position=(xm, yb), layer=m4_pin)

    gds_out.parent.mkdir(parents=True, exist_ok=True)
    top.write_gds(gds_out)

    # Strip internal-only subcell M3/M4 labels so Magic exports ONLY true top-level ports
    internal_only = {"INP", "INN", "VSUM_P", "VSUM_N", "CS_P", "CS_N", "CF_P", "CF_N"}
    ly = kdb.Layout()
    ly.read(str(gds_out))
    for lyr in ((70, 5), (70, 16), (71, 5), (71, 16)):
        li = ly.find_layer(*lyr)
        if li is not None:
            for cell in ly.each_cell():
                sh = cell.shapes(li)
                for s in [s for s in sh.each() if s.is_text() and s.text.string in internal_only]:
                    sh.erase(s)
    ly.write(str(gds_out))

    # Export golden hierarchical SPICE netlist
    ota_txt = re.sub(r"\b([wl]=[\d.]+)u\b", r"\1", ota_sp.read_text(encoding="utf-8"), flags=re.IGNORECASE)
    ota_port_map = {
        "VSSA": "VSSA", "VB_TAIL": "VB_TAIL", "INP": "VSUM_P", "INN": "VSUM_N",
        "VB_NCAS": "VB_NCAS", "OUTN": "OUTN", "OUTP": "OUTP",
        "VB_PCAS": "VB_PCAS", "VB_PLOAD": "VB_PLOAD", "VDDA3P3": "VDDA3P3",
    }
    ota_ports_hdr = []
    ota_subckt_name = ota_cell
    for ln in ota_txt.splitlines():
        if ln.strip().lower().startswith(".subckt "):
            toks = ln.strip().split()
            ota_subckt_name = toks[1]
            ota_ports_hdr = toks[2:]
            break
    ota_conn = " ".join(ota_port_map[p] for p in ota_ports_hdr)

    top_ports = [
        "VIN_P", "VIN_N", "OUTP", "OUTN",
        "VB_TAIL", "VB_NCAS", "VB_PCAS", "VB_PLOAD", "VB_REF", "VCMO",
        "VREFP", "VREFN", "VCM",
        "PHI1", "PHI1B", "PHI1E", "PHI1EB", "PHI2", "PHI2B", "CLK",
        "EN_REFP", "ENB_REFP", "EN_REFN", "ENB_REFN", "EN_VCM", "ENB_VCM",
        "REF_LO", "REF_HI", "OUTP_LO", "OUTN_LO", "OUTP_HI", "OUTN_HI",
        "VDDA3P3", "VDD18", "VSSA",
    ]
    if spec.has_cal:
        top_ports += [
            "VCALP", "VCALN", "MCAL_P", "MCAL_N",
            "EN_CALP", "ENB_CALP", "EN_CALN", "ENB_CALN", "EN_MCAL", "ENB_MCAL",
        ]

    sp_lines = [
        f"* Golden Hierarchical LVS Schematic — {spec.name}",
        "",
        ota_txt.strip(),
        "",
        cmfb_sp.read_text(encoding="utf-8").strip(),
        "",
        mim_sp_txt.strip(),
        "",
        sw_sp_txt.strip(),
        "",
        sub_sp.read_text(encoding="utf-8").strip(),
        "",
        f".subckt {spec.name} {' '.join(top_ports)}",
        f"XOTA  {ota_conn} {ota_subckt_name}",
        "XCMFB OUTP OUTN VB_PLOAD VCMO VB_REF PHI1 PHI1B PHI2 PHI2B VDDA3P3 VSSA gigasphere_adcpipe_stage_cmfb_sky130",
        f"XMIM  VSUM_P CS_P CF_P VSUM_N CS_N CF_N VSSA {mim_cell}",
        f"XSW   {' '.join(sw_ports)} {sw_cell}",
        "XSUB  VIN_P VIN_N REF_LO OUTP_LO OUTN_LO VIN_P VIN_N REF_HI OUTP_HI OUTN_HI CLK VDD18 VSSA gigasphere_subadc_1p5b_sky130",
        f".ends {spec.name}",
    ]
    spice_out.write_text("\n".join(sp_lines) + "\n", encoding="utf-8")
    bbox = ly.top_cell().dbbox()
    print(f"[OK] {spec.name}: {bbox.width():.2f} x {bbox.height():.2f} um -> {gds_out.name}")
    return gds_out, spice_out


# ---------------------------------------------------------------------------
# 4. Stage 18 — LVS-Clean 2-Bit Flash Backend (3x 1.8V Double-Tail Comparators)
# ---------------------------------------------------------------------------
def build_stage18_flash_2b() -> tuple[Path, Path]:
    """Build DRC+LVS-clean Stage-18 2-Bit Flash Backend (3x comparators: -Vref/2, 0, +Vref/2)."""
    name = "gigasphere_stage18_flash_2b_sky130"
    gds_out = SCRATCH / f"{name}.gds"
    spice_out = CIRCUITS / f"{name}.spice"
    L = SKY130_RULES["layers"]
    via3_layer, m4_layer = (70, 44), (71, 20)
    m4_pin, m4_lbl = (71, 16), (71, 5)

    top = gf.Component(name)
    tags = ("M", "Z", "P")  # -Vref/2, 0, +Vref/2
    refs = []
    ports_list = []
    x_cur = 0.0
    for tag in tags:
        s_comp, s_ports = _build_comp_slice(tag)
        r = top.add_ref(s_comp)
        dx, dy = snap(x_cur - r.dxmin), snap(0.0 - r.dymin)
        r.dmove((dx, dy))
        refs.append((tag, r, dx, dy, _extract_m3_pins(s_comp)))
        ports_list.append((s_ports, dx, dy))
        x_cur = snap(r.dxmax + 6.0)

    xmin, xmax = snap(top.dxmin), snap(top.dxmax)
    ymin, ymax = snap(top.dymin), snap(top.dymax)

    def add_via3(cx: float, cy: float) -> None:
        cx, cy = snap(cx), snap(cy)
        add_rect(top, snap(cx - 0.10), snap(cy - 0.10), snap(cx + 0.10), snap(cy + 0.10), via3_layer)
        add_rect(top, snap(cx - 0.26), snap(cy - 0.26), snap(cx + 0.26), snap(cy + 0.26), L["m3"])
        add_rect(top, snap(cx - 0.26), snap(cy - 0.26), snap(cx + 0.26), snap(cy + 0.26), m4_layer)

    # Bottom VSSA rail + bottom M4 CLK bridge (exact same clean topology as subadc_1p5b!)
    y_vssa = snap(ymin - 4.0)
    add_rect(top, xmin, snap(y_vssa - 1.5), xmax, snap(y_vssa + 1.5), L["m3"])
    add_pin_m3(top, "VSSA", snap(0.5 * (xmin + xmax)), y_vssa, w=2.0, h=1.8)

    y_clk_m4 = snap(y_vssa + 2.2)
    clk_xs = []
    for sp, dx, dy in ports_list:
        vx, vy = snap(sp["VSSA_RING"][0] + dx), snap(sp["VSSA_RING"][1] + dy)
        add_via3(vx, vy)
        add_rect(top, snap(vx - 0.50), y_vssa, snap(vx + 0.50), vy, L["m3"])
        bx, by = snap(sp["VSSA_BUS_X"][0] + dx), snap(sp["VSSA_BUS_X"][1] + dy)
        add_rect(top, snap(bx - 0.50), y_vssa, snap(bx + 0.50), by, L["m3"])
        cx, cy = snap(sp["CLK_BUS_R"][0] + dx), snap(sp["CLK_BUS_R"][1] + dy)
        add_via3(cx, cy)
        add_rect(top, snap(cx - 0.22), snap(y_clk_m4 - 0.22), snap(cx + 0.22), snap(cy + 0.22), m4_layer)
        clk_xs.append(cx)
    add_rect(top, min(clk_xs), snap(y_clk_m4 - 0.22), max(clk_xs), snap(y_clk_m4 + 0.22), m4_layer)
    top.add_label("CLK", position=(snap(0.5 * (min(clk_xs) + max(clk_xs))), y_clk_m4), layer=m4_lbl)
    top.add_label("CLK", position=(snap(0.5 * (min(clk_xs) + max(clk_xs))), y_clk_m4), layer=m4_pin)

    # Upper M4 corridor for shared VIN_P & VIN_N across all 3 flash comparators, below top VDD18 rail!
    y_vin_entry = snap(ymax + 1.4)
    y_vin_p = snap(ymax + 2.6)
    y_vin_n = snap(ymax + 3.8)
    y_vdd18 = snap(ymax + 7.0)

    add_rect(top, xmin, snap(y_vdd18 - 1.5), xmax, snap(y_vdd18 + 1.5), L["m3"])
    add_pin_m3(top, "VDD18", snap(0.5 * (xmin + xmax)), y_vdd18, w=2.0, h=1.8)
    for sp, dx, dy in ports_list:
        px, py = snap(sp["VDD18_BUS_X"][0] + dx), snap(sp["VDD18_BUS_X"][1] + dy)
        add_rect(top, snap(px - 0.50), py, snap(px + 0.50), y_vdd18, L["m3"])

    for net, pfx, yb in (("VIN_P", "INP", y_vin_p), ("VIN_N", "INN", y_vin_n)):
        xs = []
        for tag, _, dx, dy, lpins in refs:
            px, py = snap(lpins[f"{pfx}_{tag}"][0] + dx), snap(lpins[f"{pfx}_{tag}"][1] + dy)
            add_via3(px, py)
            add_rect(top, snap(px - 0.22), py, snap(px + 0.22), y_vin_entry, m4_layer)
            add_via3(px, y_vin_entry)
            add_via3(px, yb)
            add_rect(top, snap(px - 0.22), y_vin_entry, snap(px + 0.22), yb, L["m3"])
            xs.append(px)
        add_rect(top, min(xs), snap(yb - 0.22), max(xs), snap(yb + 0.22), m4_layer)
        xm = snap(0.5 * (min(xs) + max(xs)))
        top.add_label(net, position=(xm, yb), layer=m4_lbl)
        top.add_label(net, position=(xm, yb), layer=m4_pin)

    gds_out.parent.mkdir(parents=True, exist_ok=True)
    top.write_gds(gds_out)

    # Strip internal INP_M/Z/P and INN_M/Z/P labels so Magic exports VIN_P / VIN_N cleanly
    internal_in = {f"{p}_{t}" for p in ("INP", "INN") for t in tags}
    ly = kdb.Layout()
    ly.read(str(gds_out))
    for lyr in ((70, 5), (70, 16)):
        li = ly.find_layer(*lyr)
        if li is not None:
            for cell in ly.each_cell():
                sh = cell.shapes(li)
                for s in [s for s in sh.each() if s.is_text() and s.text.string in internal_in]:
                    sh.erase(s)
    ly.write(str(gds_out))

    # Golden SPICE netlist (3x 13-FET Double-Tail Comparators + 3x 20-cap 4:1 SC MIM dividers)
    flash_ports = [
        "VIN_P", "VIN_N", "REF_M", "REF_Z", "REF_P",
        "OUTP_M", "OUTN_M", "OUTP_Z", "OUTN_Z", "OUTP_P", "OUTN_P",
        "CLK", "VDD18", "VSSA",
    ]
    sp_lines = [
        f"* Golden LVS Schematic — {name} (3x 1.8V Double-Tail Comparators + 4:1 SC MIM)",
        f".subckt {name} {' '.join(flash_ports)}",
    ]
    for tag in tags:
        sp_lines.append(f"* --- Slice {tag}: 4:1 SC MIM Threshold Divider ---")
        for i in range(4):
            sp_lines.append(f"XCsig_{tag}_{i} VCMP_{tag} VIN_P sky130_fd_pr__cap_mim_m3_1 w=3.2 l=3.2")
        sp_lines.append(f"XCref_{tag} VCMP_{tag} REF_{tag} sky130_fd_pr__cap_mim_m3_1 w=3.2 l=3.2")
        for i in range(15):
            sp_lines.append(f"XDum_{tag}_{i} VSSA VSSA sky130_fd_pr__cap_mim_m3_1 w=3.2 l=3.2")
        sp_lines.extend([
            f"* --- Slice {tag}: 1.8V Double-Tail Dynamic Comparator (13 FETs) ---",
            f"XM_tail_{tag} TAIL_{tag} CLK VSSA VSSA sky130_fd_pr__nfet_01v8 w=8 l=0.5",
            f"XM_in1_{tag}  FN_{tag} VCMP_{tag} TAIL_{tag} VSSA sky130_fd_pr__nfet_01v8 w=8 l=0.5",
            f"XM_in2_{tag}  FP_{tag} VIN_N      TAIL_{tag} VSSA sky130_fd_pr__nfet_01v8 w=8 l=0.5",
            f"XM_rst1_{tag} FN_{tag} CLK VDD18 VDD18 sky130_fd_pr__pfet_01v8 w=8 l=0.5",
            f"XM_rst2_{tag} FP_{tag} CLK VDD18 VDD18 sky130_fd_pr__pfet_01v8 w=8 l=0.5",
            f"XM_p1_{tag}   OUTP_{tag} FN_{tag}   VDD18 VDD18 sky130_fd_pr__pfet_01v8 w=8 l=0.5",
            f"XM_p2_{tag}   OUTN_{tag} FP_{tag}   VDD18 VDD18 sky130_fd_pr__pfet_01v8 w=8 l=0.5",
            f"XM_lp1_{tag}  OUTP_{tag} OUTN_{tag} VDD18 VDD18 sky130_fd_pr__pfet_01v8 w=8 l=0.5",
            f"XM_lp2_{tag}  OUTN_{tag} OUTP_{tag} VDD18 VDD18 sky130_fd_pr__pfet_01v8 w=8 l=0.5",
            f"XM_ln1_{tag}  OUTP_{tag} OUTN_{tag} VSSA  VSSA  sky130_fd_pr__nfet_01v8 w=8 l=0.5",
            f"XM_ln2_{tag}  OUTN_{tag} OUTP_{tag} VSSA  VSSA  sky130_fd_pr__nfet_01v8 w=8 l=0.5",
            f"XM_rst3_{tag} OUTP_{tag} FN_{tag}   VSSA  VSSA  sky130_fd_pr__nfet_01v8 w=8 l=0.5",
            f"XM_rst4_{tag} OUTN_{tag} FP_{tag}   VSSA  VSSA  sky130_fd_pr__nfet_01v8 w=8 l=0.5",
        ])
    sp_lines.append(f".ends {name}")
    spice_out.write_text("\n".join(sp_lines) + "\n", encoding="utf-8")
    bbox = ly.top_cell().dbbox()
    print(f"[OK] {name}: {bbox.width():.2f} x {bbox.height():.2f} um -> {gds_out.name}")
    return gds_out, spice_out


def main() -> None:
    shared_cmfb = build_adcpipe_stage_cmfb(export_spice=None)
    shared_subadc = build_subadc_1p5b(export_spice=None)
    for spec in STAGE_SPECS:
        build_lvs_pipeline_stage(spec, shared_cmfb=shared_cmfb, shared_subadc=shared_subadc)
    build_stage18_flash_2b()


if __name__ == "__main__":
    main()
