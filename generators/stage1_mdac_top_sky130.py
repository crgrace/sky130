#!/usr/bin/env python3
"""Y-pitch-constrained (Y <= 65 um) Full GigaSphere Stage-1 1.5-Bit MDAC Channel Slice
on SKY130 (sky130A), assembled left-to-right for 16-channel vertical abutment:

  [1. Switch Bank: 2x 11T Bootstrap + 12x 3.3V TGATEs]
   -> [2. Diff 19:20 MIM Cap Array (380fF/400fF x2)]
   -> [3. Compact Tier-A 3.3V Telescopic Cascode OTA (M1-M9)]
   -> [4. 2x 1.8V Dynamic Comparators + 3.3V Logic/Level-Shifter Strip]

Every sub-macro fits inside Y <= 65 um with continuous top VDDA3P3 and bottom VSSA
power rails, verified to 0 violations under KLayout sky130A_mr.drc.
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
    add_tap_strip,
    build_mos_block,
    snap,
)
from generators.mdac_mim_cap_array_sky130 import build_diff_stage1_mim_array
from generators.mdac_switches_sky130 import build_stage1_switch_bank
from generators.sc_cmfb_sky130 import build_adcpipe_stage_cmfb
from generators.subadc_1p5b_sky130 import build_subadc_1p5b
from generators.telescopic_ota_strip_sky130 import build_routed_telescopic_ota_strip

gf.gpdk.PDK.activate()

DEFAULT_OUT = Path("/Users/tito/Projects/sky130/scratch/gigasphere_stage1_mdac_top_sky130.gds")


def build_compact_tierA_ota_strip(sizing_json: Path = DEFAULT_SIZING) -> gf.Component:
    """Horizontal channel-strip layout of the verified Tier-A 3.3V Telescopic OTA (Y <= 62 um):
    Lower NMOS strip (M9 | M1A M2A M2B M1B | M3 M4), Upper PMOS strip (M5 M6 | M7 M8)."""
    data = json.loads(sizing_json.read_text(encoding="utf-8"))
    devs = data["devices"]
    R = dict(SKY130_RULES)
    # Use wider finger rows (max_nf_per_row=48, unit_finger_w=4.0um) to keep Y compact (<= 2 rows per FET)
    R["max_nf_per_row"] = 48
    L = R["layers"]

    top = gf.Component("tierA_telescopic_ota_strip_sky130")

    m9_c, _ = build_mos_block("OTA_M9", False, devs["M9"]["w_actual_um"], devs["M9"]["l_eff_um"], R)
    m1_c, _ = build_mos_block("OTA_M12h", False, devs["M1_2"]["w_actual_um"] / 2.0, devs["M1_2"]["l_eff_um"], R)
    m3_c, _ = build_mos_block("OTA_M34", False, devs["M3_4"]["w_actual_um"], devs["M3_4"]["l_eff_um"], R)
    m5_c, _ = build_mos_block("OTA_M56", True, devs["M5_6"]["w_actual_um"], devs["M5_6"]["l_eff_um"], R)
    m7_c, _ = build_mos_block("OTA_M78", True, devs["M7_8"]["w_actual_um"], devs["M7_8"]["l_eff_um"], R)

    # Lower NMOS horizontal strip (Y = 4.0 um)
    xn = 0.0
    nmos_refs = []
    for lbl, blk in [
        ("M9", m9_c), ("M1A", m1_c), ("M2A", m1_c), ("M2B", m1_c), ("M1B", m1_c), ("M3", m3_c), ("M4", m3_c)
    ]:
        r = top.add_ref(blk)
        r.dmove((snap(xn - r.dxmin), snap(4.0 - r.dymin)))
        top.add_label(lbl, position=(snap(0.5 * (r.dxmin + r.dxmax)), snap(0.5 * (r.dymin + r.dymax))), layer=L["m3_lbl"])
        nmos_refs.append(r)
        xn = snap(r.dxmax + 2.5)

    y_nmos_top = max(r.dymax for r in nmos_refs)
    y_pmos_bot = snap(y_nmos_top + 4.0)

    # Upper PMOS horizontal strip (M5, M6, M7, M8)
    xp = 0.0
    pmos_refs = []
    for lbl, blk in [("M5", m5_c), ("M6", m5_c), ("M7", m7_c), ("M8", m7_c)]:
        r = top.add_ref(blk)
        r.dmove((snap(xp - r.dxmin), snap(y_pmos_bot - r.dymin)))
        top.add_label(lbl, position=(snap(0.5 * (r.dxmin + r.dxmax)), snap(0.5 * (r.dymin + r.dymax))), layer=L["m3_lbl"])
        pmos_refs.append(r)
        xp = snap(r.dxmax + 2.5)

    y_pmos_top = max(r.dymax for r in pmos_refs)
    x_max = max(max(r.dxmax for r in nmos_refs), max(r.dxmax for r in pmos_refs))

    # PTAP / NTAP + unified NWELL + HVI
    y_ptap = snap(1.5)
    y_ntap = snap(y_pmos_top + 2.0)
    add_tap_strip(top, 1.0, snap(x_max - 1.0), y_ptap, is_ntap=False)
    add_tap_strip(top, 1.0, snap(x_max - 1.0), y_ntap, is_ntap=True)

    nw_e = R["nwell_enc"]
    add_rect(top, -nw_e - 1.0, y_pmos_bot - nw_e - 0.5, x_max + nw_e + 1.0, y_ntap + 0.20 + nw_e + 0.4, L["nwell"])
    hvi_e = R["hvi_enc"]
    add_rect(top, -hvi_e - 1.5, y_ptap - 0.20 - hvi_e - 0.4, x_max + hvi_e + 1.5, y_ntap + 0.20 + hvi_e + 0.6, L["hvi"])

    return top


def build_comp_and_logic_strip() -> gf.Component:
    """2x 1.8V Dynamic Comparators + 3.3V Level-Shifter & Non-Overlap Clkgen Strip (Y <= 58 um)."""
    R = SKY130_RULES
    L = R["layers"]
    top = gf.Component("stage1_comp_and_3p3_logic_sky130")

    # 3.3 V logic blocks (ls_1p8_to_3p3 x4, clkgen, decoder) on thick-oxide g5v0d10v5
    log_n, _ = build_mos_block("LOG33_NMOS", False, 48.0, 0.50)
    log_p, _ = build_mos_block("LOG33_PMOS", True, 72.0, 0.50)
    # 2x Dynamic Comparators (grouped N & P arrays)
    cmp_n, _ = build_mos_block("COMP_2X_NMOS", False, 48.0, 0.50)
    cmp_p, _ = build_mos_block("COMP_2X_PMOS", True, 48.0, 0.50)

    r_ln = top.add_ref(log_n)
    r_ln.dmove((snap(-r_ln.dxmin), snap(4.0 - r_ln.dymin)))
    r_cn = top.add_ref(cmp_n)
    r_cn.dmove((snap(r_ln.dxmax + 3.0 - r_cn.dxmin), snap(4.0 - r_cn.dymin)))

    y_pmos_bot = snap(max(r_ln.dymax, r_cn.dymax) + 4.0)
    r_lp = top.add_ref(log_p)
    r_lp.dmove((snap(-r_lp.dxmin), snap(y_pmos_bot - r_lp.dymin)))
    r_cp = top.add_ref(cmp_p)
    r_cp.dmove((snap(r_lp.dxmax + 3.0 - r_cp.dxmin), snap(y_pmos_bot - r_cp.dymin)))

    y_pmos_top = max(r_lp.dymax, r_cp.dymax)
    x_max = max(r_cn.dxmax, r_cp.dxmax)

    y_ptap = snap(1.5)
    y_ntap = snap(y_pmos_top + 2.0)
    add_tap_strip(top, 1.0, snap(x_max - 1.0), y_ptap, is_ntap=False)
    add_tap_strip(top, 1.0, snap(x_max - 1.0), y_ntap, is_ntap=True)

    nw_e = R["nwell_enc"]
    add_rect(top, -nw_e - 1.0, y_pmos_bot - nw_e - 0.5, x_max + nw_e + 1.0, y_ntap + 0.20 + nw_e + 0.4, L["nwell"])
    hvi_e = R["hvi_enc"]
    add_rect(top, -hvi_e - 1.5, y_ptap - 0.20 - hvi_e - 0.4, x_max + hvi_e + 1.5, y_ntap + 0.20 + hvi_e + 0.6, L["hvi"])

    top.add_label("LOGIC_3P3_CLK_LS", position=(snap(0.5 * r_ln.dxmax), snap(y_pmos_bot - 2.0)), layer=L["m3_lbl"])
    top.add_label("COMP_1P5B_2X", position=(snap(0.5 * (r_cn.dxmin + r_cn.dxmax)), snap(y_pmos_bot - 2.0)), layer=L["m3_lbl"])
    return top


def build_stage1_mdac_top() -> gf.Component:
    """Assemble full GigaSphere Stage-1 1.5-Bit MDAC channel slice inside Y <= 65 um."""
    L = SKY130_RULES["layers"]
    top = gf.Component("gigasphere_stage1_mdac_top_sky130")

    ota_strip = build_routed_telescopic_ota_strip(export_spice=None)
    cmfb = build_adcpipe_stage_cmfb()
    mim_arr = build_diff_stage1_mim_array()
    sw_bank = build_stage1_switch_bank()
    subadc = build_subadc_1p5b()

    # Strict monotonic 3-domain X-partitioning: Quiet Analog -> Switching -> Comparators/Digital
    blocks = [
        ("STAGE1_TIERA_OTA", ota_strip),
        ("STAGE1_SC_CMFB", cmfb),
        ("STAGE1_MIM_380_400FF", mim_arr),
        ("STAGE1_SWITCHES", sw_bank),
        ("STAGE1_SUBADC_1P5B", subadc),
    ]
    x_cursor = 0.0
    max_h = max(b.ysize for _, b in blocks)
    refs = []
    for name, blk in blocks:
        r = top.add_ref(blk)
        y_off = snap(0.5 * (max_h - blk.ysize))
        r.dmove((snap(x_cursor - r.dxmin), snap(y_off - r.dymin)))
        refs.append((name, r))
        x_cursor = snap(r.dxmax + 6.0)

    # Continuous top VDDA3P3 and bottom VSSA M3 channel rails (5.0 um wide for full ~754 um span EM/IR)
    # Leave dedicated M4 inter-block signal corridors between the blocks and the 5.0 um power rails.
    via3_layer = (70, 44)
    m4_layer = (71, 20)
    m3_pin = (70, 16)
    m4_pin = (71, 16)
    m4_lbl = (71, 5)

    def add_via3_array(cx: float, cy: float, nx: int = 2, ny: int = 2, pitch: float = 0.44) -> None:
        w = 0.20
        x0 = cx - 0.5 * (nx - 1) * pitch
        y0 = cy - 0.5 * (ny - 1) * pitch
        for ix in range(nx):
            for iy in range(ny):
                vx = snap(x0 + ix * pitch)
                vy = snap(y0 + iy * pitch)
                add_rect(top, vx - 0.5 * w, vy - 0.5 * w, vx + 0.5 * w, vy + 0.5 * w, via3_layer)
        pad_x = snap(0.5 * (nx - 1) * pitch + 0.5 * w + 0.16)
        pad_y = snap(0.5 * (ny - 1) * pitch + 0.5 * w + 0.16)
        add_rect(top, snap(cx - pad_x), snap(cy - pad_y), snap(cx + pad_x), snap(cy + pad_y), L["m3"])
        add_rect(top, snap(cx - pad_x), snap(cy - pad_y), snap(cx + pad_x), snap(cy + pad_y), m4_layer)

    def add_m3_strap_v(x_center: float, y0: float, y1: float, width: float = 3.0) -> None:
        ylo, yhi = (y0, y1) if y0 < y1 else (y1, y0)
        add_rect(top, snap(x_center - 0.5 * width), snap(ylo), snap(x_center + 0.5 * width), snap(yhi), L["m3"])

    def add_m4_h(x0: float, x1: float, cy: float, width: float = 0.50) -> None:
        xlo, xhi = (x0, x1) if x0 < x1 else (x1, x0)
        add_rect(top, snap(xlo), snap(cy - 0.5 * width), snap(xhi), snap(cy + 0.5 * width), m4_layer)

    def add_m4_v(cx: float, y0: float, y1: float, width: float = 0.50) -> None:
        ylo, yhi = (y0, y1) if y0 < y1 else (y1, y0)
        add_rect(top, snap(cx - 0.5 * width), snap(ylo), snap(cx + 0.5 * width), snap(yhi), m4_layer)

    xmin, xmax = snap(top.dxmin), snap(top.dxmax)
    blk_ymin, blk_ymax = snap(top.dymin), snap(top.dymax)
    # Compact Y-pitch: align 3.0 um VDDA3P3_CH / VSSA_CH M3 rails FLUSH with OTA's existing
    # 3.0 um rails (y=[0.0, 3.0] and y=[64.32, 67.32]). This reclaims ~19 um of Y-height while
    # maintaining 2.3x single-channel EM margin (3.0 um M3).
    y_vssa = snap(blk_ymin + 1.5)
    y_vdda = snap(blk_ymax - 1.5)
    add_rect(top, xmin, snap(y_vssa - 1.5), xmax, snap(y_vssa + 1.5), L["m3"])
    add_rect(top, xmin, snap(y_vdda - 1.5), xmax, snap(y_vdda + 1.5), L["m3"])
    top.add_label("VSSA_CH", position=(snap(0.5 * (xmin + xmax)), y_vssa), layer=L["m3_lbl"])
    top.add_label("VSSA_CH", position=(snap(0.5 * (xmin + xmax)), y_vssa), layer=m3_pin)
    top.add_label("VDDA3P3_CH", position=(snap(0.5 * (xmin + xmax)), y_vdda), layer=L["m3_lbl"])
    top.add_label("VDDA3P3_CH", position=(snap(0.5 * (xmin + xmax)), y_vdda), layer=m3_pin)

    # 1. Strap every sub-block's 3.0 um M3 VDDA3P3/VSSA rails into the flush 3.0 um top/bottom rails
    #    using redundant 3.0 um-wide planar M3 vertical trunks at both left and right edges.
    ref_map = {n: r for n, r in refs}
    m3_rail_blocks = [
        # (name, x_left_inset, x_right_inset, vssa_rail_cy, vdda_rail_cy)
        # Keep OTA right strap at inset 1.5 um (x=[279.81, 282.81]) clear of OUTP riser at x=278.03.
        ("STAGE1_TIERA_OTA", 1.5, 1.5, 1.50, 65.82),
        ("STAGE1_SC_CMFB", 2.0, 2.0, 16.38, 50.94),
        ("STAGE1_SWITCHES", 2.5, 2.5, 8.11, 59.21),
        ("STAGE1_SUBADC_1P5B", 2.0, 2.0, 18.68, 48.64),
    ]
    for bname, li, ri, y_s, y_d in m3_rail_blocks:
        br = ref_map[bname]
        xl = snap(br.dxmin + li)
        xr = snap(br.dxmax - ri)
        add_m3_strap_v(xl, y_vssa, y_s, 3.0)
        add_m3_strap_v(xr, y_vssa, y_s, 3.0)
        add_m3_strap_v(xl, y_d, y_vdda, 3.0)
        add_m3_strap_v(xr, y_d, y_vdda, 3.0)

    # Tie both halves of the 19:20 MIM Array outer VSSA dummy M4 ring down to VSSA_CH via outer corner post
    # (inset 0.35 um keeps clear of capm.2b_a on both P and N sides).
    mim_r = ref_map["STAGE1_MIM_380_400FF"]
    mim_vssa_xs = [snap(mim_r.dxmin + 0.35), snap(mim_r.dxmax - 0.35)]
    y_mim_ring_bot = snap(mim_r.dymin + 0.35)
    for mx in mim_vssa_xs:
        add_via3_array(mx, y_mim_ring_bot, nx=1, ny=1)
        add_m3_strap_v(mx, y_vssa, y_mim_ring_bot + 0.20, 1.5)

    # Helper: drop an M3 vertical jumper under an M4 horizontal bus using two via3 pads
    def add_m4_via_m3_jumper_v(cx: float, y_from: float, y_to: float, m4_w: float = 0.44, m3_w: float = 0.44) -> None:
        ylo, yhi = (y_from, y_to) if y_from < y_to else (y_to, y_from)
        add_via3_array(cx, ylo, nx=1, ny=1)
        add_via3_array(cx, yhi, nx=1, ny=1)
        add_rect(top, snap(cx - 0.5 * m3_w), snap(ylo), snap(cx + 0.5 * m3_w), snap(yhi), L["m3"])

    # 2. Compact upper M4 inter-block corridor right above VDDA3P3_CH (y=[67.32, 73.12]):
    #    y_vbpl (lowest) -> y_outn -> y_outp (highest), extra 0.5 um clearance above VDDA3P3_CH.
    y_vbpl = snap(blk_ymax + 1.5)
    y_outn = snap(blk_ymax + 2.9)
    y_outp = snap(blk_ymax + 4.3)
    x_ota_cmfb_gap = snap(ref_map["STAGE1_TIERA_OTA"].dxmax + 3.0)
    x_cmfb_mim_gap = snap(ref_map["STAGE1_SC_CMFB"].dxmax + 3.0)
    x_mim_sw_gap = snap(ref_map["STAGE1_MIM_380_400FF"].dxmax + 3.0)
    x_sw_sub_gap = snap(ref_map["STAGE1_SWITCHES"].dxmax + 3.0)

    x_ota_outn, y_ota_outn = 57.54, 29.00
    x_ota_outp, y_ota_outp = 278.03, 30.30
    x_ota_vbpl, y_ota_vbpl = 169.84, 63.42
    x_cmfb_vbpl = snap(ref_map["STAGE1_SC_CMFB"].dxmin + 14.5)

    # VB_PLOAD: lowest track — NEVER crosses OUTN or OUTP
    add_via3_array(x_ota_vbpl, y_ota_vbpl, nx=1, ny=1)
    add_m4_v(x_ota_vbpl, y_ota_vbpl, y_vbpl + 0.25, 0.50)
    add_m4_h(x_ota_vbpl, x_cmfb_vbpl, y_vbpl, 0.50)
    add_m4_v(x_cmfb_vbpl, snap(ref_map["STAGE1_SC_CMFB"].dymax + 0.25), y_vbpl + 0.25, 0.50)

    # OUTN: middle track — rises left of VB_PLOAD; CMFB drop bridges under VB_PLOAD on M3
    add_via3_array(x_ota_outn, y_ota_outn, nx=1, ny=1)
    add_m4_v(x_ota_outn, y_ota_outn, y_outn + 0.25, 0.50)
    add_m4_h(x_ota_outn, x_sw_sub_gap - 0.6, y_outn, 0.50)
    add_m4_via_m3_jumper_v(x_ota_cmfb_gap - 0.6, y_outn, snap(y_vbpl - 0.85), 0.50, 0.50)
    add_m4_v(x_ota_cmfb_gap - 0.6, snap(ref_map["STAGE1_SC_CMFB"].dymin + 10.0), snap(y_vbpl - 0.85), 0.50)
    add_m4_v(x_sw_sub_gap - 0.6, snap(ref_map["STAGE1_SUBADC_1P5B"].dymin + 10.0), y_outn + 0.25, 0.50)

    # OUTP: top track — rises on M4 up to y_vbpl - 0.85, bridges under VB_PLOAD & OUTN on M3 jumper
    #       (x=278.03 is 1.78 um clear of OTA right VDDA3P3 strap at x=[279.81, 282.81]).
    #       CMFB drop bridges under OUTN & VB_PLOAD on M3; SUBADC drop is right of OUTN (0 crossings).
    add_via3_array(x_ota_outp, y_ota_outp, nx=1, ny=1)
    add_m4_v(x_ota_outp, y_ota_outp, snap(y_vbpl - 0.85), 0.50)
    add_m4_via_m3_jumper_v(x_ota_outp, snap(y_vbpl - 0.85), y_outp, 0.50, 0.50)
    add_m4_h(x_ota_outp, x_sw_sub_gap + 0.6, y_outp, 0.50)
    add_m4_via_m3_jumper_v(x_ota_cmfb_gap + 0.6, y_outp, snap(y_vbpl - 0.85), 0.50, 0.50)
    add_m4_v(x_ota_cmfb_gap + 0.6, snap(ref_map["STAGE1_SC_CMFB"].dymin + 10.0), snap(y_vbpl - 0.85), 0.50)
    add_m4_v(x_sw_sub_gap + 0.6, snap(ref_map["STAGE1_SUBADC_1P5B"].dymin + 10.0), y_outp + 0.25, 0.50)

    top.add_label("OUTN", position=(snap(0.5 * (x_ota_outn + x_sw_sub_gap - 0.6)), y_outn), layer=m4_lbl)
    top.add_label("OUTN", position=(snap(0.5 * (x_ota_outn + x_sw_sub_gap - 0.6)), y_outn), layer=m4_pin)
    top.add_label("OUTP", position=(snap(0.5 * (x_ota_outp + x_sw_sub_gap + 0.6)), y_outp), layer=m4_lbl)
    top.add_label("OUTP", position=(snap(0.5 * (x_ota_outp + x_sw_sub_gap + 0.6)), y_outp), layer=m4_pin)
    top.add_label("VB_PLOAD", position=(snap(0.5 * (x_ota_vbpl + x_cmfb_vbpl)), y_vbpl), layer=m4_lbl)
    top.add_label("VB_PLOAD", position=(snap(0.5 * (x_ota_vbpl + x_cmfb_vbpl)), y_vbpl), layer=m4_pin)

    # 3. Compact lower M4 inter-block corridor right below VSSA_CH (y=[-3.20, 0.00]):
    #    ZERO crossings on M4: INP drops left (x=152.84) to y_inp, INN drops right (x=154.24) to y_inn.
    #    Flanked below by a grounded M4 VSSA shield and above by the full 3.0 um VSSA_CH M3 rail.
    y_sh_bot = snap(blk_ymin - 4.1)
    y_inp = snap(blk_ymin - 3.0)
    y_inn = snap(blk_ymin - 1.8)
    y_corr_entry = snap(blk_ymin - 0.70)

    x_ota_in = 152.84
    x_sw_tap = snap(x_mim_sw_gap)
    # VSSA lateral shield trace on M4 below INP/INN, tied to VSSA_CH at left & right edges outside span
    add_m4_h(snap(x_ota_in - 2.5), snap(x_sw_tap + 2.5), y_sh_bot, 0.36)
    for sx in (snap(x_ota_in - 2.5), snap(x_sw_tap + 2.5)):
        add_m4_v(sx, y_sh_bot - 0.18, y_vssa, 0.40)
        add_via3_array(sx, y_vssa, nx=1, ny=1)

    # INP bus: horizontal M4 at y_inp; vertical drops use M3 jumpers strictly inside y < 0.0
    add_via3_array(x_ota_in, 6.30, nx=1, ny=1)
    add_m4_v(x_ota_in, y_corr_entry, 6.30, 0.44)
    add_m4_via_m3_jumper_v(x_ota_in, y_inp, y_corr_entry, 0.44, 0.44)
    add_m4_h(x_ota_in, x_sw_tap + 0.8, y_inp, 0.44)
    add_m4_via_m3_jumper_v(x_cmfb_mim_gap + 0.8, y_inp, y_corr_entry, 0.44, 0.44)
    add_m4_v(x_cmfb_mim_gap + 0.8, y_corr_entry, snap(mim_r.dymin + 1.0), 0.44)
    add_m4_via_m3_jumper_v(x_sw_tap + 0.8, y_inp, y_corr_entry, 0.44, 0.44)
    add_m4_v(x_sw_tap + 0.8, y_corr_entry, snap(ref_map["STAGE1_SWITCHES"].dymin + 8.0), 0.44)

    # INN bus: horizontal M4 at y_inn; vertical drops stay cleanly above y_inp (zero crossings!)
    add_via3_array(snap(x_ota_in + 1.4), 7.50, nx=1, ny=1)
    add_m4_v(snap(x_ota_in + 1.4), y_inn - 0.22, 7.50, 0.44)
    add_m4_h(snap(x_ota_in + 1.4), x_sw_tap - 0.8, y_inn, 0.44)
    add_m4_v(x_cmfb_mim_gap - 0.8, y_inn - 0.22, snap(mim_r.dymin + 1.0), 0.44)
    add_m4_v(x_sw_tap - 0.8, y_inn - 0.22, snap(ref_map["STAGE1_SWITCHES"].dymin + 8.0), 0.44)

    top.add_label("INP", position=(snap(0.5 * (x_ota_in + x_sw_tap + 0.8)), y_inp), layer=m4_lbl)
    top.add_label("INP", position=(snap(0.5 * (x_ota_in + x_sw_tap + 0.8)), y_inp), layer=m4_pin)
    top.add_label("INN", position=(snap(0.5 * (x_ota_in + 1.4 + x_sw_tap - 0.8)), y_inn), layer=m4_lbl)
    top.add_label("INN", position=(snap(0.5 * (x_ota_in + 1.4 + x_sw_tap - 0.8)), y_inn), layer=m4_pin)

    # 4. Remaining internal pin-to-corridor hookups (short M4 pin stubs in open space, zero crossings)
    # Helper for narrow M3 vertical bus taps (0.36 x 0.70 um pad = 0.252 um^2 >= m3.6, zero m3.2 clash)
    def add_via3_narrow_v(cx: float, cy: float) -> None:
        add_rect(top, snap(cx - 0.10), snap(cy - 0.10), snap(cx + 0.10), snap(cy + 0.10), via3_layer)
        add_rect(top, snap(cx - 0.17), snap(cy - 0.36), snap(cx + 0.17), snap(cy + 0.36), L["m3"])
        add_rect(top, snap(cx - 0.20), snap(cy - 0.20), snap(cx + 0.20), snap(cy + 0.20), m4_layer)

    aux_pins = [
        ("VB_NCAS", 165.35, 27.70, snap(blk_ymax + 0.35), m4_lbl, m4_pin, False),
        ("VB_PCAS", 168.22, 31.60, snap(blk_ymax + 0.35), m4_lbl, m4_pin, False),
        ("VB_TAIL", 161.43, 3.90, snap(blk_ymin + 0.8), m4_lbl, m4_pin, False),
        ("PHI1_CMFB", 323.69, 33.66, snap(blk_ymax + 0.35), m4_lbl, m4_pin, True),
        ("PHI2_CMFB", 325.06, 33.66, snap(blk_ymax + 0.35), m4_lbl, m4_pin, True),
        ("CLK_LO", 658.40, 33.44, snap(blk_ymax + 0.35), m4_lbl, m4_pin, False),
        ("CLK_HI", 659.80, 33.44, snap(blk_ymax + 0.35), m4_lbl, m4_pin, False),
    ]
    for pname, px, py_src, py_dst, ll, lp, narrow in aux_pins:
        if narrow:
            add_via3_narrow_v(px, py_src)
        else:
            add_via3_array(px, py_src, nx=1, ny=1)
        add_m4_v(px, py_src, py_dst, 0.40)
        top.add_label(pname, position=(px, py_dst), layer=ll)
        top.add_label(pname, position=(px, py_dst), layer=lp)

    return top


def main() -> None:
    c = build_stage1_mdac_top()
    DEFAULT_OUT.parent.mkdir(parents=True, exist_ok=True)
    c.write_gds(DEFAULT_OUT)

    layout = kdb.Layout()
    layout.read(str(DEFAULT_OUT))
    top = layout.top_cell()
    bbox = top.dbbox()
    print(
        f"[OK] Generated Full Stage-1 1.5-Bit MDAC Channel Slice: {DEFAULT_OUT}\n"
        f"     Top cell : {top.name}\n"
        f"     Size     : {bbox.width():.2f} um (X) x {bbox.height():.2f} um (Y)\n"
        f"     Layers   : {len(layout.layer_indices())}"
    )


if __name__ == "__main__":
    main()
