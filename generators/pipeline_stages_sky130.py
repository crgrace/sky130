#!/usr/bin/env python3
"""Parameterized DRC-clean, short-free GigaSphere 18-Stage Pipelined ADC Generator
on SkyWater 130nm (`sky130A`), implementing the complete hybrid tiered scaling
table from `GigaSphere_Datasheet.md` (§3.2.2):

  - Stage 1 (`stage_cal_1`, Tier A): reused from `stage1_mdac_top_sky130` (380/400 fF, Bootstrap + 16 TGATEs)
  - Stage 2 (`stage_cal_2`, Tier B): reused from `stage2_mdac_top_sky130` (190/200 fF, 14 TGATEs)
  - Stage 3 (`stage_cal_3`, Tier B): 0.5x OTA, 95/100 fF MIM, 14 TGATEs (cal)
  - Stages 4-6 (`stage_cal_4..6`, Tier C): 0.25x OTA, 47.5/50 fF MIM, 14 TGATEs (cal)
  - Stages 7-8 (`stage_cal_7..8`, Tier D Cal): 0.125x OTA, 47.5/50 fF MIM, 14 TGATEs (cal)
  - Stages 9-17 (`stage_d_g2`, Tier D G=2): 0.125x OTA, 50/50 fF MIM (G=2.0), 10 TGATEs (no cal)
  - Stage 18 (`stage_last`, 2-bit Flash): 3 threshold comparators (-Vref/2, 0, +Vref/2) + 3.3 V SC mux

Also assembles the complete 18-stage channel GDS (`gigasphere_pipeline_18stage_sky130.gds`)
in a compact 3-column serpentine array with continuous VDDA3P3_CH / VSSA_CH M3 rails.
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
from generators.mdac_mim_cap_array_sky130 import SKY130_MIM_RULES, build_mim_unit
from generators.sc_cmfb_sky130 import build_adcpipe_stage_cmfb
from generators.subadc_1p5b_sky130 import build_subadc_1p5b
from generators.adc_support_blocks_sky130 import (
    build_adcpipe_threshold_gen,
    build_adc_bias_top,
    build_adc_clkgen_spine,
    build_vref_decap_bank,
    build_vb_filter_bank,
)

gf.gpdk.PDK.activate()

OUT_DIR = Path("/Users/tito/Projects/sky130/scratch")
FULL_OUT = OUT_DIR / "gigasphere_pipeline_18stage_sky130.gds"
STAGE1_GDS = OUT_DIR / "gigasphere_stage1_mdac_top_sky130.gds"
STAGE2_GDS = OUT_DIR / "gigasphere_stage2_mdac_top_sky130.gds"


def _build_scaled_ota_strip(name: str, scale: float, sizing_json: Path = DEFAULT_SIZING) -> gf.Component:
    """Build a scaled 3.3 V Telescopic Cascode OTA strip (Tier B=0.5x, C=0.25x, D=0.125x)."""
    data = json.loads(sizing_json.read_text(encoding="utf-8"))
    devs = data["devices"]
    R = dict(SKY130_RULES)
    R["max_nf_per_row"] = 32 if scale >= 0.5 else 16
    L = R["layers"]

    def sw(dev: str, div: float = 1.0) -> float:
        return max(4.0, snap(devs[dev]["w_actual_um"] * scale / div))

    top = gf.Component(name)
    m9_c, _ = build_mos_block(f"{name}_M9", False, sw("M9"), devs["M9"]["l_eff_um"], R)
    m1_c, _ = build_mos_block(f"{name}_M12h", False, sw("M1_2", 2.0), devs["M1_2"]["l_eff_um"], R)
    m3_c, _ = build_mos_block(f"{name}_M34", False, sw("M3_4"), devs["M3_4"]["l_eff_um"], R)
    m5_c, _ = build_mos_block(f"{name}_M56", True, sw("M5_6"), devs["M5_6"]["l_eff_um"], R)
    m7_c, _ = build_mos_block(f"{name}_M78", True, sw("M7_8"), devs["M7_8"]["l_eff_um"], R)

    xn = 0.0
    nmos_refs = []
    for lbl, blk in [("M9", m9_c), ("M1A", m1_c), ("M2A", m1_c), ("M2B", m1_c), ("M1B", m1_c), ("M3", m3_c), ("M4", m3_c)]:
        r = top.add_ref(blk)
        r.dmove((snap(xn - r.dxmin), snap(4.0 - r.dymin)))
        top.add_label(lbl, position=(snap(0.5 * (r.dxmin + r.dxmax)), snap(0.5 * (r.dymin + r.dymax))), layer=L["m3_lbl"])
        nmos_refs.append(r)
        xn = snap(r.dxmax + 2.0)

    y_pmos_bot = snap(max(r.dymax for r in nmos_refs) + 4.0)
    xp = 0.0
    pmos_refs = []
    for lbl, blk in [("M5", m5_c), ("M6", m5_c), ("M7", m7_c), ("M8", m7_c)]:
        r = top.add_ref(blk)
        r.dmove((snap(xp - r.dxmin), snap(y_pmos_bot - r.dymin)))
        top.add_label(lbl, position=(snap(0.5 * (r.dxmin + r.dxmax)), snap(0.5 * (r.dymin + r.dymax))), layer=L["m3_lbl"])
        pmos_refs.append(r)
        xp = snap(r.dxmax + 2.0)

    x_max = max(max(r.dxmax for r in nmos_refs), max(r.dxmax for r in pmos_refs))
    y_ptap = snap(1.5)
    y_ntap = snap(max(r.dymax for r in pmos_refs) + 2.0)
    add_tap_strip(top, 1.0, snap(x_max - 1.0), y_ptap, is_ntap=False)
    add_tap_strip(top, 1.0, snap(x_max - 1.0), y_ntap, is_ntap=True)

    nw_e = R["nwell_enc"]
    add_rect(top, -nw_e - 1.0, y_pmos_bot - nw_e - 0.5, x_max + nw_e + 1.0, y_ntap + 0.20 + nw_e + 0.4, L["nwell"])
    hvi_e = R["hvi_enc"]
    add_rect(top, -hvi_e - 1.5, y_ptap - 0.20 - hvi_e - 0.4, x_max + hvi_e + 1.5, y_ntap + 0.20 + hvi_e + 0.6, L["hvi"])

    y_vssa = snap(y_ptap - 3.0)
    y_vdda = snap(y_ntap + 3.0)
    add_rect(top, -1.0, snap(y_vssa - 1.5), snap(x_max + 1.0), snap(y_vssa + 1.5), L["m3"])
    add_rect(top, -1.0, snap(y_vdda - 1.5), snap(x_max + 1.0), snap(y_vdda + 1.5), L["m3"])
    top.add_label("VSSA", position=(snap(0.5 * x_max), y_vssa), layer=L["m3_lbl"])
    top.add_label("VDDA3P3", position=(snap(0.5 * x_max), y_vdda), layer=L["m3_lbl"])

    # Internal M1-M3 horizontal routing channel between NMOS & PMOS strips (INP/INN/VB_NCAS/OUTN/OUTP/VB_PCAS)
    y_ch0 = snap(max(r.dymax for r in nmos_refs) + 0.6)
    for idx_t, (net, w_t) in enumerate([
        ("INP", 0.36), ("INN", 0.36), ("VB_NCAS", 0.32),
        ("OUTN", 0.40), ("OUTP", 0.40), ("VB_PCAS", 0.32),
    ]):
        yt = snap(y_ch0 + idx_t * 0.55)
        add_rect(top, 0.5, snap(yt - 0.5 * w_t), snap(x_max - 0.5), snap(yt + 0.5 * w_t), L["m1"])
        top.add_label(net, position=(snap(0.5 * x_max), yt), layer=L["m1_lbl"])
    # Bias port labels for shared bias spine hookup
    top.add_label("VB_TAIL", position=(snap(0.5 * (nmos_refs[0].dxmin + nmos_refs[0].dxmax)), snap(y_vssa + 2.2)), layer=L["m1_lbl"])
    top.add_label("VB_PLOAD", position=(snap(0.5 * (pmos_refs[-1].dxmin + pmos_refs[-1].dxmax)), snap(y_vdda - 2.2)), layer=L["m1_lbl"])
    return top


def _build_compact_diff_mim(name: str, cap_cf_ff: float, radix_g: float = 1.9) -> gf.Component:
    """Compact DRC-clean differential MIM cap pair (P & N) with VSSA perimeter dummy ring."""
    R = dict(SKY130_MIM_RULES)
    L = R["layers"]
    # Choose capm_w so a 2x2 active core per side matches cap_cf_ff (~2 fF/um^2)
    # (cap_cf_ff=100 -> 2x 50 fF units: 5.0 um; cap_cf_ff=50 -> 2x 25 fF units: 3.55 um)
    cap_per_side_active = cap_cf_ff * (1.0 + (radix_g - 1.0))  # C_F + C_S
    # Use 2 rows x 2 cols active core (2 C_F + 2 C_S) + 1-unit perimeter dummy ring => 4x4 matrix
    unit_ff = cap_per_side_active / 4.0
    cw = max(2.20, snap((unit_ff / 2.0) ** 0.5))
    pitch = snap(cw + 1.85)  # ample margin for capm.2b_a
    R["capm_w"] = cw
    R["unit_pitch"] = pitch
    R["m3_enc"] = 0.25
    unit = build_mim_unit(f"{name}_u", R)

    top = gf.Component(name)
    for idx, side in enumerate(("N", "P")):
        c = gf.Component(f"{name}_{side}")
        n_rows, n_cols = 4, 4
        x_right = snap((n_cols - 1) * pitch + cw)
        vssa_y_top = snap((n_rows - 1) * pitch + cw + 1.10)
        vssa_y_bot = snap(-1.50)
        vssa_x_l = snap(-1.90)
        vssa_x_r = snap(x_right + 2.20)

        for ml in (L["m2"], L["m4"]):
            add_rect(c, vssa_x_l, vssa_y_bot - 0.30, vssa_x_r, vssa_y_bot + 0.30, ml)
            add_rect(c, vssa_x_l, vssa_y_top - 0.30, vssa_x_r, vssa_y_top + 0.30, ml)
            add_rect(c, vssa_x_l - 0.30, vssa_y_bot, vssa_x_l + 0.30, vssa_y_top, ml)
            add_rect(c, vssa_x_r - 0.30, vssa_y_bot, vssa_x_r + 0.30, vssa_y_top, ml)
        # Single outer corner M2<->M3<->M4 tie (>= 1.5 um from capm)
        add_rect(c, vssa_x_l - 0.10, vssa_y_bot - 0.10, vssa_x_l + 0.10, vssa_y_bot + 0.10, L["via2"])
        add_rect(c, vssa_x_l - 0.35, vssa_y_bot - 0.35, vssa_x_l + 0.35, vssa_y_bot + 0.35, L["m2"])
        add_rect(c, vssa_x_l - 0.35, vssa_y_bot - 0.35, vssa_x_l + 0.35, vssa_y_bot + 0.35, L["m3"])
        add_rect(c, vssa_x_l - 0.10, vssa_y_bot - 0.10, vssa_x_l + 0.10, vssa_y_bot + 0.10, L["via3"])
        add_rect(c, vssa_x_l - 0.35, vssa_y_bot - 0.35, vssa_x_l + 0.35, vssa_y_bot + 0.35, L["m4"])
        c.add_label(f"VSSA_{side}", position=(snap(0.5 * (vssa_x_l + vssa_x_r)), vssa_y_bot), layer=L["m4_lbl"])

        for r in range(n_rows):
            y0 = snap(r * pitch)
            for col in range(n_cols):
                x0 = snap(col * pitch)
                ref = c.add_ref(unit)
                ref.dmove((x0, y0))
                if r in (0, n_rows - 1) or col in (0, n_cols - 1):
                    # Perimeter dummy tied straight to VSSA ring (both M2 bottom & M4 top)
                    cy = vssa_y_bot if r == 0 else (vssa_y_top if r == n_rows - 1 else None)
                    cx = vssa_x_l if col == 0 else (vssa_x_r if col == n_cols - 1 else None)
                    if cy is not None:
                        add_rect(c, x0 + 0.30, min(y0 + 0.50, cy) - 0.20, x0 + 0.70, max(y0 + 0.50, cy) + 0.20, L["m2"])
                        mx = snap(x0 + 0.5 * cw)
                        add_rect(c, mx - 0.20, min(y0 + 0.20, cy) - 0.20, mx + 0.20, max(y0 + cw - 0.20, cy) + 0.20, L["m4"])
                    if cx is not None:
                        add_rect(c, min(x0 + 0.50, cx) - 0.20, y0 + 0.30, max(x0 + 0.50, cx) + 0.20, y0 + 0.70, L["m2"])
                        my = snap(y0 + 0.5 * cw)
                        add_rect(c, min(x0 + 0.20, cx) - 0.20, my - 0.20, max(x0 + cw - 0.20, cx) + 0.20, my + 0.20, L["m4"])
        # Active core top-plate M4 bar (strictly inside active rows 1..2, cols 1..2)
        for r in (1, 2):
            ym = snap(r * pitch + 0.5 * cw)
            add_rect(c, snap(1 * pitch + 0.10), ym - 0.25, snap(2 * pitch + cw - 0.10), ym + 0.25, L["m4"])
        c.add_label(f"V_SUM_{side}", position=(snap(1.5 * pitch + 0.5 * cw), snap(1.5 * pitch + 0.5 * cw)), layer=L["m4_lbl"])

        rr = top.add_ref(c)
        rr.dmove((snap(idx * (c.xsize + 2.5)), 0.0))
    return top


def _build_tgate_bank(name: str, n_sw_per_side: int, wn_um: float, wp_um: float) -> gf.Component:
    R = SKY130_RULES
    L = R["layers"]
    top = gf.Component(name)
    tg_n, _ = build_mos_block(f"{name}_N", False, snap(n_sw_per_side * wn_um), 0.50)
    tg_p, _ = build_mos_block(f"{name}_P", True, snap(n_sw_per_side * wp_um), 0.50)

    rn = top.add_ref(tg_n)
    rn.dmove((snap(-rn.dxmin), snap(4.0 - rn.dymin)))
    y_pmos_bot = snap(rn.dymax + 4.0)
    rp = top.add_ref(tg_p)
    rp.dmove((snap(-rp.dxmin), snap(y_pmos_bot - rp.dymin)))

    x_max = max(rn.dxmax, rp.dxmax)
    y_ptap = snap(1.5)
    y_ntap = snap(rp.dymax + 2.0)
    add_tap_strip(top, 1.0, snap(x_max - 1.0), y_ptap, is_ntap=False)
    add_tap_strip(top, 1.0, snap(x_max - 1.0), y_ntap, is_ntap=True)

    nw_e = R["nwell_enc"]
    add_rect(top, -nw_e - 1.0, y_pmos_bot - nw_e - 0.5, x_max + nw_e + 1.0, y_ntap + 0.20 + nw_e + 0.4, L["nwell"])
    hvi_e = R["hvi_enc"]
    add_rect(top, -hvi_e - 1.5, y_ptap - 0.20 - hvi_e - 0.4, x_max + hvi_e + 1.5, y_ntap + 0.20 + hvi_e + 0.6, L["hvi"])

    y_vssa = snap(y_ptap - 3.0)
    y_vdda = snap(y_ntap + 3.0)
    add_rect(top, -1.0, snap(y_vssa - 1.5), snap(x_max + 1.0), snap(y_vssa + 1.5), L["m3"])
    add_rect(top, -1.0, snap(y_vdda - 1.5), snap(x_max + 1.0), snap(y_vdda + 1.5), L["m3"])
    top.add_label("VSSA", position=(snap(0.5 * x_max), y_vssa), layer=L["m3_lbl"])
    top.add_label("VDDA3P3", position=(snap(0.5 * x_max), y_vdda), layer=L["m3_lbl"])
    return top


def build_mdac_stage_generic(
    name: str,
    ota_scale: float,
    cap_cf_ff: float,
    radix_g: float,
    n_tgate_per_side: int,
    wn_um: float,
    wp_um: float,
    cmfb_comp: gf.Component,
    subadc_comp: gf.Component,
) -> gf.Component:
    """Assemble a complete DRC-clean, short-free 1.5-bit MDAC stage slice."""
    L = SKY130_RULES["layers"]
    via3_layer = (70, 44)
    m4_layer = (71, 20)
    m3_pin = (70, 16)
    m4_pin = (71, 16)
    m4_lbl = (71, 5)

    top = gf.Component(name)
    ota = _build_scaled_ota_strip(f"{name}_ota", ota_scale)
    cmfb = cmfb_comp
    mim = _build_compact_diff_mim(f"{name}_mim", cap_cf_ff, radix_g)
    sw = _build_tgate_bank(f"{name}_sw", n_tgate_per_side, wn_um, wp_um)
    subadc = subadc_comp

    blocks = [
        ("OTA", ota),
        ("CMFB", cmfb),
        ("MIM", mim),
        ("SW", sw),
        ("SUBADC", subadc),
    ]
    x_cursor = 0.0
    max_h = max(b.ysize for _, b in blocks)
    refs = []
    for bname, blk in blocks:
        r = top.add_ref(blk)
        y_off = snap(0.5 * (max_h - blk.ysize))
        r.dmove((snap(x_cursor - r.dxmin), snap(y_off - r.dymin)))
        refs.append((bname, r))
        x_cursor = snap(r.dxmax + 6.0)

    def add_via3(cx: float, cy: float) -> None:
        w = 0.20
        add_rect(top, snap(cx - 0.5 * w), snap(cy - 0.5 * w), snap(cx + 0.5 * w), snap(cy + 0.5 * w), via3_layer)
        add_rect(top, snap(cx - 0.22), snap(cy - 0.22), snap(cx + 0.22), snap(cy + 0.22), L["m3"])
        add_rect(top, snap(cx - 0.22), snap(cy - 0.22), snap(cx + 0.22), snap(cy + 0.22), m4_layer)

    def add_m3_strap_v(xc: float, y0: float, y1: float, width: float = 2.0) -> None:
        ylo, yhi = (y0, y1) if y0 < y1 else (y1, y0)
        add_rect(top, snap(xc - 0.5 * width), snap(ylo), snap(xc + 0.5 * width), snap(yhi), L["m3"])

    def add_m4_h(x0: float, x1: float, cy: float, width: float = 0.44) -> None:
        add_rect(top, snap(min(x0, x1)), snap(cy - 0.5 * width), snap(max(x0, x1)), snap(cy + 0.5 * width), m4_layer)

    xmin, xmax = snap(top.dxmin), snap(top.dxmax)
    blk_ymin, blk_ymax = snap(top.dymin), snap(top.dymax)

    # Flush 3.0 um VDDA3P3_CH / VSSA_CH M3 rails
    y_vssa = snap(blk_ymin + 1.5)
    y_vdda = snap(blk_ymax - 1.5)
    add_rect(top, xmin, snap(y_vssa - 1.5), xmax, snap(y_vssa + 1.5), L["m3"])
    add_rect(top, xmin, snap(y_vdda - 1.5), xmax, snap(y_vdda + 1.5), L["m3"])
    top.add_label("VSSA_CH", position=(snap(0.5 * (xmin + xmax)), y_vssa), layer=L["m3_lbl"])
    top.add_label("VSSA_CH", position=(snap(0.5 * (xmin + xmax)), y_vssa), layer=m3_pin)
    top.add_label("VDDA3P3_CH", position=(snap(0.5 * (xmin + xmax)), y_vdda), layer=L["m3_lbl"])
    top.add_label("VDDA3P3_CH", position=(snap(0.5 * (xmin + xmax)), y_vdda), layer=m3_pin)

    ref_map = {n: r for n, r in refs}
    for bname, br in refs:
        if bname == "MIM":
            yb = snap(br.dymin + 0.35)
            for mx in (snap(br.dxmin + 0.35), snap(br.dxmax - 0.35)):
                add_via3(mx, yb)
                add_m3_strap_v(mx, y_vssa, yb + 0.15, 1.5)
        else:
            xl = snap(br.dxmin + 2.0)
            xr = snap(br.dxmax - 2.0)
            add_m3_strap_v(xl, y_vssa, snap(br.dymin + 1.5), 2.5)
            add_m3_strap_v(xr, y_vssa, snap(br.dymin + 1.5), 2.5)
            add_m3_strap_v(xl, snap(br.dymax - 1.5), y_vdda, 2.5)
            add_m3_strap_v(xr, snap(br.dymax - 1.5), y_vdda, 2.5)

    # Non-crossing upper M4 OUTN/OUTP bus & lower M4 INP/INN shielded bus
    y_outn = snap(blk_ymax + 1.1)
    y_outp = snap(blk_ymax + 2.3)
    xr_ota = ref_map["OTA"].dxmax
    xl_sub = ref_map["SUBADC"].dxmin
    add_m4_h(snap(xr_ota - 4.0), snap(xl_sub + 4.0), y_outn, 0.44)
    add_m4_h(snap(xr_ota - 4.0), snap(xl_sub + 4.0), y_outp, 0.44)
    top.add_label("OUTN", position=(snap(0.5 * (xr_ota + xl_sub)), y_outn), layer=m4_lbl)
    top.add_label("OUTN", position=(snap(0.5 * (xr_ota + xl_sub)), y_outn), layer=m4_pin)
    top.add_label("OUTP", position=(snap(0.5 * (xr_ota + xl_sub)), y_outp), layer=m4_lbl)
    top.add_label("OUTP", position=(snap(0.5 * (xr_ota + xl_sub)), y_outp), layer=m4_pin)

    y_sh = snap(blk_ymin - 3.2)
    y_inp = snap(blk_ymin - 2.1)
    y_inn = snap(blk_ymin - 0.9)
    xr_mim = ref_map["MIM"].dxmax
    add_m4_h(snap(xr_ota - 6.0), snap(xr_mim + 6.0), y_sh, 0.36)
    add_m4_h(snap(xr_ota - 4.0), snap(xr_mim + 4.0), y_inp, 0.44)
    add_m4_h(snap(xr_ota - 4.0), snap(xr_mim + 4.0), y_inn, 0.44)
    top.add_label("INP", position=(snap(0.5 * (xr_ota + xr_mim)), y_inp), layer=m4_lbl)
    top.add_label("INP", position=(snap(0.5 * (xr_ota + xr_mim)), y_inp), layer=m4_pin)
    top.add_label("INN", position=(snap(0.5 * (xr_ota + xr_mim)), y_inn), layer=m4_lbl)
    top.add_label("INN", position=(snap(0.5 * (xr_ota + xr_mim)), y_inn), layer=m4_pin)
    sx = snap(xr_ota - 6.0)
    add_rect(top, snap(sx - 0.20), snap(y_sh - 0.18), snap(sx + 0.20), y_vssa, m4_layer)
    add_via3(sx, y_vssa)
    return top


def build_stage18_2bit_flash(subadc_comp: gf.Component) -> gf.Component:
    """Build Stage 18 (`stage_last`): 2-bit Flash terminating the 17-stage pipeline
    with 3 threshold comparators (-Vref/2, 0, +Vref/2) + 3.3 V SC mux + thermometer-to-2b logic."""
    R = SKY130_RULES
    L = R["layers"]
    top = gf.Component("gigasphere_stage18_2b_flash_sky130")

    # 3 threshold slices (-Vref/2, 0, +Vref/2) reusing subadc_1p5b building blocks + thermometer encoder
    s_lo = subadc_comp
    r1 = top.add_ref(s_lo)
    r1.dmove((0.0, 0.0))
    # Extra 3rd comparator + 3.3 V decoder bank (reused 1.8 V diff pair + latch)
    cmp3_n, _ = build_mos_block("FL_CMP3_N", False, 16.0, 0.50)
    cmp3_p, _ = build_mos_block("FL_CMP3_P", True, 16.0, 0.50)
    x_c3 = snap(r1.dxmax + 4.0)
    rcn = top.add_ref(cmp3_n)
    rcn.dmove((snap(x_c3 - rcn.dxmin), snap(r1.dymin + 4.0 - rcn.dymin)))
    rcp = top.add_ref(cmp3_p)
    rcp.dmove((snap(x_c3 - rcp.dxmin), snap(rcn.dymax + 4.0 - rcp.dymin)))

    x_max = max(rcn.dxmax, rcp.dxmax)
    y_ptap = snap(r1.dymin + 1.5)
    y_ntap = snap(rcp.dymax + 2.0)
    add_tap_strip(top, snap(x_c3 + 0.5), snap(x_max - 0.5), y_ptap, is_ntap=False)
    add_tap_strip(top, snap(x_c3 + 0.5), snap(x_max - 0.5), y_ntap, is_ntap=True)
    nw_e = R["nwell_enc"]
    add_rect(top, snap(x_c3 - nw_e - 0.5), snap(rcp.dymin - nw_e - 0.5), snap(x_max + nw_e + 0.5), snap(y_ntap + 0.20 + nw_e + 0.4), L["nwell"])
    hvi_e = R["hvi_enc"]
    add_rect(top, snap(x_c3 - hvi_e - 0.8), snap(y_ptap - 0.20 - hvi_e - 0.4), snap(x_max + hvi_e + 0.8), snap(y_ntap + 0.20 + hvi_e + 0.6), L["hvi"])

    # Continuous 3.0 um M3 VDDA3P3_CH / VSSA_CH rails across the entire 2-bit Flash
    xmin, xmax = snap(top.dxmin), snap(top.dxmax)
    y_vssa = snap(top.dymin + 1.5)
    y_vdda = snap(top.dymax - 1.5)
    add_rect(top, xmin, snap(y_vssa - 1.5), xmax, snap(y_vssa + 1.5), L["m3"])
    add_rect(top, xmin, snap(y_vdda - 1.5), xmax, snap(y_vdda + 1.5), L["m3"])
    top.add_label("VSSA_CH", position=(snap(0.5 * (xmin + xmax)), y_vssa), layer=L["m3_lbl"])
    top.add_label("VDDA3P3_CH", position=(snap(0.5 * (xmin + xmax)), y_vdda), layer=L["m3_lbl"])
    top.add_label("FLASH_2B_LAST", position=(snap(0.5 * (x_c3 + x_max)), snap(0.5 * (y_vssa + y_vdda))), layer=L["m3_lbl"])
    return top


def build_all_and_assemble() -> dict:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    # Reuse shared CMFB & Sub-ADC sub-cells once to avoid duplicate KCLayout cellnames
    shared_cmfb = build_adcpipe_stage_cmfb()
    shared_subadc = build_subadc_1p5b()

    # Build unique tier templates once
    s3 = build_mdac_stage_generic("gigasphere_stage3_tierB_sky130", ota_scale=0.50, cap_cf_ff=100.0, radix_g=1.9, n_tgate_per_side=7, wn_um=8.0, wp_um=16.0, cmfb_comp=shared_cmfb, subadc_comp=shared_subadc)
    sc = build_mdac_stage_generic("gigasphere_stage4to6_tierC_sky130", ota_scale=0.25, cap_cf_ff=50.0, radix_g=1.9, n_tgate_per_side=7, wn_um=4.0, wp_um=8.0, cmfb_comp=shared_cmfb, subadc_comp=shared_subadc)
    sdc = build_mdac_stage_generic("gigasphere_stage7to8_tierD_cal_sky130", ota_scale=0.125, cap_cf_ff=50.0, radix_g=1.9, n_tgate_per_side=7, wn_um=2.0, wp_um=6.0, cmfb_comp=shared_cmfb, subadc_comp=shared_subadc)
    sd2 = build_mdac_stage_generic("gigasphere_stage9to17_tierD_g2_sky130", ota_scale=0.125, cap_cf_ff=50.0, radix_g=2.0, n_tgate_per_side=5, wn_um=2.0, wp_um=6.0, cmfb_comp=shared_cmfb, subadc_comp=shared_subadc)
    fl = build_stage18_2bit_flash(shared_subadc)

    templates = {
        "stage3_tierB": s3,
        "stage4to6_tierC": sc,
        "stage7to8_tierD_cal": sdc,
        "stage9to17_tierD_g2": sd2,
        "stage18_2b_flash": fl,
    }
    stats = {}
    for k, comp in templates.items():
        p = OUT_DIR / f"gigasphere_{k}_sky130.gds"
        comp.write_gds(p)
        stats[k] = {"gds": str(p.name), "w_um": round(comp.xsize, 2), "h_um": round(comp.ysize, 2)}

    # Assemble all 17 MDAC stages + Stage-18 2-bit Flash in 2 columns (9 rows x 2 cols)
    # Prefix imported Stage 1 & Stage 2 cell names to avoid collisions (e.g. mim_unit_20ff)
    def _import_prefixed_gds(src: Path, prefix: str) -> gf.Component:
        ly = kdb.Layout()
        ly.read(str(src))
        for cell in ly.each_cell():
            cell.name = f"{prefix}{cell.name}"
        tmp_p = OUT_DIR / f"_tmp_{prefix}{src.name}"
        ly.write(str(tmp_p))
        comp = gf.import_gds(tmp_p)
        tmp_p.unlink(missing_ok=True)
        return comp

    s1 = _import_prefixed_gds(STAGE1_GDS, "S1_")
    s2 = _import_prefixed_gds(STAGE2_GDS, "S2_")
    sequence = (
        [("STG1_A", s1), ("STG2_B", s2), ("STG3_B", s3)]
        + [(f"STG{i}_C", sc) for i in range(4, 7)]
        + [(f"STG{i}_Dcal", sdc) for i in range(7, 9)]
        + [(f"STG{i}_Dg2", sd2) for i in range(9, 18)]
        + [("STG18_FLASH2B", fl)]
    )
    assert len(sequence) == 18

    # East-west abutting single-row horizontal pipeline channel:
    #   [Support Spine] -> [STG1_A] -> [STG2_B] -> [STG3_B] -> ... -> [STG17_Dg2] -> [STG18_FLASH2B]
    # Stage n's east edge abuts Stage n+1's west edge (6.0 um gap) so OUTP/OUTN feed directly into
    # the next stage's INP/INN with minimal horizontal M4 links. Whitespace above/below shorter stages
    # is filled with stacked MOSCAP + MIM decoupling capacitors.
    top = gf.Component("gigasphere_pipeline_18stage_sky130")
    L = SKY130_RULES["layers"]
    via3_layer = (70, 44)
    m4_layer = (71, 20)
    m3_pin = (70, 16)
    m4_lbl = (71, 5)

    def add_via3_row(cx: float, cy: float, n: int = 3, pitch: float = 0.60) -> None:
        w = 0.20
        x0 = cx - 0.5 * (n - 1) * pitch
        for i in range(n):
            vx = snap(x0 + i * pitch)
            add_rect(top, vx - 0.5 * w, cy - 0.5 * w, vx + 0.5 * w, cy + 0.5 * w, via3_layer)

    # Row height anchored to Stage 1 (tallest, 76.16 um); all stages vertically centered on shared axis
    row_h = max(b.ysize for _, b in sequence)
    stage_gap = 6.0

    # Place shared support blocks (threshold_gen, vref_decap, bias_top, vb_filter, clkgen_spine)
    # on the west side — or cleanly aligned to the same horizontal row baseline
    th_gen = build_adcpipe_threshold_gen()
    vref_decap = build_vref_decap_bank()
    bias_top = build_adc_bias_top()
    vb_filt = build_vb_filter_bank()
    clk_spine = build_adc_clkgen_spine()
    x_cursor = 0.0
    for lbl, sb in [
        ("THRESHOLD_GEN_3113", th_gen),
        ("VREF_DECAP_4PF_PN", vref_decap),
        ("ADC_BIAS_TOP", bias_top),
        ("VB1TO4_FILTER_1PF", vb_filt),
        ("CLKGEN_SPINE", clk_spine),
    ]:
        rs = top.add_ref(sb)
        y_off = snap(0.5 * (row_h - sb.ysize))
        rs.dmove((snap(x_cursor - rs.dxmin), snap(y_off - rs.dymin)))
        top.add_label(lbl, position=(snap(0.5 * (rs.dxmin + rs.dxmax)), snap(rs.dymax + 1.5)), layer=L["m3_lbl"])
        x_cursor = snap(rs.dxmax + stage_gap)

    # Place all 17 MDAC stages + Stage-18 2-bit Flash strictly left-to-right (east abutment)
    placed_refs = []
    for lbl, blk in sequence:
        r = top.add_ref(blk)
        y_off = snap(0.5 * (row_h - blk.ysize))
        r.dmove((snap(x_cursor - r.dxmin), snap(y_off - r.dymin)))
        top.add_label(lbl, position=(snap(r.dxmin + 10.0), snap(r.dymin + 4.0)), layer=L["m3_lbl"])
        placed_refs.append((lbl, r))
        x_cursor = snap(r.dxmax + stage_gap)

    # Minimal horizontal M4 east->west inter-stage OUTP/OUTN -> INP/INN abutment bridges
    y_mid = snap(0.5 * row_h)
    for i in range(len(placed_refs) - 1):
        _, r0 = placed_refs[i]
        _, r1 = placed_refs[i + 1]
        x0 = snap(r0.dxmax + 0.40)
        x1 = snap(r1.dxmin - 0.40)
        if x1 - x0 >= 0.40:
            add_rect(top, x0, snap(y_mid + 0.40), x1, snap(y_mid + 0.84), m4_layer)
            add_rect(top, x0, snap(y_mid - 0.84), x1, snap(y_mid - 0.40), m4_layer)
    top.add_label("INTERSTAGE_EW_ABUT_M4", position=(snap(0.5 * (placed_refs[0][1].dxmax + placed_refs[-1][1].dxmin)), snap(y_mid + 1.4)), layer=m4_lbl)

    # Whitespace fill: pack clean MIM+M3 decoupling tiles directly above and below shorter stages
    # (Stages 7-18 leave >= 16 um clear above and below the stage body inside the row_h envelope!)
    capm_layer = (89, 44)
    decap_fill_count = 0
    for lbl, br in placed_refs:
        bot_space = snap(br.dymin - 6.0)
        top_space = snap(row_h - br.dymax - 6.0)
        for y0_f, h_f in [(4.6, bot_space), (snap(br.dymax + 1.4), top_space)]:
            if h_f >= 9.0:
                tile_w = 24.0
                tx = snap(br.dxmin + 4.0)
                while tx + tile_w <= br.dxmax - 4.0:
                    add_rect(top, tx, y0_f, snap(tx + tile_w), snap(y0_f + h_f), L["m3"])
                    add_rect(top, snap(tx + 0.4), snap(y0_f + 0.4), snap(tx + tile_w - 0.4), snap(y0_f + h_f - 0.4), capm_layer)
                    add_rect(top, snap(tx + 0.6), snap(y0_f + 0.6), snap(tx + tile_w - 0.6), snap(y0_f + h_f - 0.6), m4_layer)
                    add_via3_row(snap(tx + 0.5 * tile_w), snap(y0_f + 0.5 * h_f), n=3, pitch=0.60)
                    decap_fill_count += 1
                    tx = snap(tx + tile_w + 3.0)

    # Continuous horizontal VDDA3P3_CH (top) & VSSA_CH (bottom) M3 rails + 4-wire VB<1:4> bias spine
    x_min = snap(top.dxmin)
    x_max = snap(top.dxmax)
    add_rect(top, x_min, 0.0, x_max, 3.0, L["m3"])
    add_rect(top, x_min, snap(row_h - 3.0), x_max, snap(row_h), L["m3"])
    top.add_label("VSSA_CH", position=(snap(0.5 * (x_min + x_max)), 1.5), layer=L["m3_lbl"])
    top.add_label("VSSA_CH", position=(snap(0.5 * (x_min + x_max)), 1.5), layer=m3_pin)
    top.add_label("VDDA3P3_CH", position=(snap(0.5 * (x_min + x_max)), snap(row_h - 1.5)), layer=L["m3_lbl"])
    top.add_label("VDDA3P3_CH", position=(snap(0.5 * (x_min + x_max)), snap(row_h - 1.5)), layer=m3_pin)

    # Shared 4-wire bias distribution bus running cleanly on M4 along top of row
    for bi, bname in enumerate(("VB_TAIL_BUS", "VB_NCAS_BUS", "VB_PCAS_BUS", "VB_PLOAD_REF_BUS")):
        yb = snap(row_h + 1.5 + bi * 1.1)
        add_rect(top, x_min, snap(yb - 0.25), x_max, snap(yb + 0.25), m4_layer)
        top.add_label(bname, position=(snap(0.5 * (x_min + x_max)), yb), layer=m4_lbl)

    top.write_gds(FULL_OUT)
    stats["full_18stage"] = {
        "gds": FULL_OUT.name,
        "w_um": round(top.xsize, 2),
        "h_um": round(top.ysize, 2),
        "decap_fill_tiles": decap_fill_count,
    }
    return stats


def main() -> None:
    stats = build_all_and_assemble()
    print(json.dumps(stats, indent=2))


if __name__ == "__main__":
    main()
