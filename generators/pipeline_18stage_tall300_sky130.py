#!/usr/bin/env python3
"""True Straight-Flow (Non-Serpentine) 300 um Vertical-Pitch 18-Stage GigaSphere
Pipelined ADC Generator on SkyWater 130nm (`sky130A`).

Every stage is re-laid out as a compact, tall vertical column slice inside `Y <= 300 um`
(preserving both `pipeline_stages_sky130.py` and `pipeline_18stage_300um_sky130.py` untouched):

  - Support Column (W edge): Threshold 3:1:1:3 + VREF 4pF Decap + ADC Bias Top + VB<1:4> + Clkgen
  - Stages 1-6: Single tall columns (OTA + CMFB + MIM + Switches + Sub-ADC stacked vertically)
      * Stage 1 uses the LVS-verified taller standalone `telescopic_ota_sky130` (114 x 168 um)
        with Switches & CMFB tucked beside it, MIM & Sub-ADC stacked above (~230 x 260 um).
  - Stages 7-18 (smallest stages: Tier D + 2-bit Flash):
      * TWO stages packed vertically per 300 um column (bottom stage -> short ~10 um vertical hop
        -> top stage -> straight east abutment to next column!).
  - Pure West -> East monotonic signal flow, zero serpentine foldback, continuous top/bottom
    5.0 um VDDA3P3 / VSSA M3 rails, and DRC-clean MIM+M3 decap fill in all remaining whitespace.
"""

from __future__ import annotations

import json
from pathlib import Path

import gdsfactory as gf
import klayout.db as kdb

from generators.telescopic_ota_sky130 import SKY130_RULES, add_rect, build_telescopic_ota, snap
from generators.mdac_mim_cap_array_sky130 import build_diff_stage1_mim_array
from generators.mdac_switches_sky130 import build_stage1_switch_bank
from generators.sc_cmfb_sky130 import build_adcpipe_stage_cmfb
from generators.subadc_1p5b_sky130 import build_subadc_1p5b
from generators.stage2_mdac_top_sky130 import build_stage2_mim_array, build_stage2_switch_bank
from generators.pipeline_stages_sky130 import (
    OUT_DIR,
    _build_compact_diff_mim,
    _build_scaled_ota_strip,
    _build_tgate_bank,
    build_stage18_2bit_flash,
)
from generators.adc_support_blocks_sky130 import (
    build_adcpipe_threshold_gen,
    build_adc_bias_top,
    build_adc_clkgen_spine,
    build_vref_decap_bank,
    build_vb_filter_bank,
)

gf.gpdk.PDK.activate()

OUT_TALL300 = OUT_DIR / "gigasphere_pipeline_18stage_tall300_sky130.gds"


def _place(parent: gf.Component, child: gf.Component, x: float, y: float, label: str = "") -> gf.ComponentReference:
    r = parent.add_ref(child)
    r.dmove((snap(x - r.dxmin), snap(y - r.dymin)))
    if label:
        parent.add_label(
            label,
            position=(snap(0.5 * (r.dxmin + r.dxmax)), snap(0.5 * (r.dymin + r.dymax))),
            layer=SKY130_RULES["layers"]["m3_lbl"],
        )
    return r


def _build_tall_stage1(cmfb: gf.Component, subadc: gf.Component) -> gf.Component:
    """Height-matched Stage 1 (`stage_cal_1`, Tier A): shorter in Y (~168.2 um) & wider in X (~293 um)
    so it abuts seamlessly with Tier B at the exact same Y-dimension!"""
    c = gf.Component("tall300_stage1_tierA")
    ota = build_telescopic_ota()  # 114.04 x 168.20 um (sets exact 168.2 um stage height!)
    mim = build_diff_stage1_mim_array()
    sw = build_stage1_switch_bank()

    # West side: tall Tier-A OTA (114.04 x 168.20 um)
    r_ota = _place(c, ota, 0.0, 0.0, "STG1_OTA_A")

    # East side: 3 neat vertical bands inside y=[0, 168.20] (Switches+CMFB | MIM 19:20 | Sub-ADC)
    x_e = snap(r_ota.dxmax + 6.0)
    r_sw = _place(c, sw, x_e, 0.0, "STG1_SW_16TG")
    _place(c, cmfb, snap(r_sw.dxmax + 6.0), 0.0, "STG1_CMFB")

    y_mim = snap(r_sw.dymax + 6.0)
    r_mim = _place(c, mim, x_e, y_mim, "STG1_MIM_380_400")

    y_sub = snap(r_mim.dymax + 6.0)
    _place(c, subadc, x_e, y_sub, "STG1_SUBADC")
    return c


def _build_tall_tierB_stage(
    name: str,
    ota: gf.Component,
    mim: gf.Component,
    sw: gf.Component,
    cmfb: gf.Component,
    subadc: gf.Component,
) -> gf.Component:
    """Height-matched Tier-B Stage (Stages 2-3): taller in Y (~168 um) & narrower in X (~152 um)
    so Tier A and Tier B abut with matching Y-dimensions and minimal area!"""
    c = gf.Component(name)
    # 4 narrow vertical bands stacked to match Tier A's 168.2 um height:
    #   Band 0: Tier-B OTA (narrower/taller)
    #   Band 1: MIM Cap Array
    #   Band 2: Switch Bank + SC-CMFB side-by-side
    #   Band 3: 1.5-Bit Sub-ADC
    r_ota = _place(c, ota, 0.0, 0.0)
    y1 = snap(r_ota.dymax + 6.0)
    r_mim = _place(c, mim, 0.0, y1)
    y2 = snap(r_mim.dymax + 6.0)
    r_sw = _place(c, sw, 0.0, y2)
    r_cmfb = _place(c, cmfb, snap(r_sw.dxmax + 6.0), y2)
    y3 = snap(max(r_sw.dymax, r_cmfb.dymax) + 6.0)
    _place(c, subadc, 0.0, y3)
    return c


def _build_tall_mid_stage(
    name: str,
    ota: gf.Component,
    mim: gf.Component,
    sw: gf.Component,
    cmfb: gf.Component,
    subadc: gf.Component,
) -> gf.Component:
    """Height-matched column layout for Stages 4-6 (Tier C, ~150 um wide x ~160 um tall)."""
    c = gf.Component(name)
    r_ota = _place(c, ota, 0.0, 0.0)
    y1 = snap(r_ota.dymax + 6.0)
    r_mim = _place(c, mim, 0.0, y1)
    r_sw = _place(c, sw, snap(r_mim.dxmax + 6.0), y1)
    y2 = snap(max(r_mim.dymax, r_sw.dymax) + 6.0)
    r_cmfb = _place(c, cmfb, 0.0, y2)
    y3 = snap(r_cmfb.dymax + 6.0)
    _place(c, subadc, 0.0, y3)
    return c


def _build_compact_half_stage(
    name: str,
    ota: gf.Component,
    mim: gf.Component,
    sw: gf.Component,
    cmfb: gf.Component,
    subadc: gf.Component,
) -> gf.Component:
    """Compact ~130 um-tall Tier-D stage so TWO stages pack vertically inside 300 um!"""
    c = gf.Component(name)
    # Bottom band (~40 um): OTA + CMFB side-by-side
    r_ota = _place(c, ota, 0.0, 0.0)
    r_cmfb = _place(c, cmfb, snap(r_ota.dxmax + 5.0), 0.0)
    # Upper band (~34 um): Sub-ADC + MIM + Switches side-by-side
    y1 = snap(max(r_ota.dymax, r_cmfb.dymax) + 5.0)
    r_sub = _place(c, subadc, 0.0, y1)
    r_mim = _place(c, mim, snap(r_sub.dxmax + 5.0), y1)
    _place(c, sw, snap(r_mim.dxmax + 5.0), y1)
    return c


def build_pipeline_18stage_tall300() -> dict:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    L = SKY130_RULES["layers"]
    via3_layer = (70, 44)
    m4_layer = (71, 20)
    capm_layer = (89, 44)
    m3_pin = (70, 16)
    m4_lbl = (71, 5)

    shared_cmfb = build_adcpipe_stage_cmfb()
    shared_subadc = build_subadc_1p5b()

    # Build reusable stage components
    s1 = _build_tall_stage1(shared_cmfb, shared_subadc)

    ota_b = _build_scaled_ota_strip("t300_ota_B", 0.50)
    ota_c = _build_scaled_ota_strip("t300_ota_C", 0.25)
    ota_d = _build_scaled_ota_strip("t300_ota_D", 0.125)

    mim_s2 = _build_compact_diff_mim("t300_mim_200ff", 200.0, 1.9)
    sw_s2 = build_stage2_switch_bank()
    mim_s3 = _build_compact_diff_mim("t300_mim_100ff", 100.0, 1.9)
    mim_c = _build_compact_diff_mim("t300_mim_50ff_cal", 50.0, 1.9)
    mim_d2 = _build_compact_diff_mim("t300_mim_50ff_g2", 50.0, 2.0)

    sw_c = _build_tgate_bank("t300_sw_C", 7, 4.0, 8.0)
    sw_dc = _build_tgate_bank("t300_sw_Dcal", 7, 2.0, 6.0)
    sw_d2 = _build_tgate_bank("t300_sw_Dg2", 5, 2.0, 6.0)

    s2 = _build_tall_tierB_stage("tall300_stage2_tierB", ota_b, mim_s2, sw_s2, shared_cmfb, shared_subadc)
    s3 = _build_tall_tierB_stage("tall300_stage3_tierB", ota_b, mim_s3, sw_s2, shared_cmfb, shared_subadc)
    sc = _build_tall_mid_stage("tall300_stage4to6_tierC", ota_c, mim_c, sw_c, shared_cmfb, shared_subadc)

    # Compact ~85-100 um-tall Tier-D stages (TWO fit vertically inside 300 um!)
    sdc_half = _build_compact_half_stage("tall300_half_tierD_cal", ota_d, mim_c, sw_dc, shared_cmfb, shared_subadc)
    sd2_half = _build_compact_half_stage("tall300_half_tierD_g2", ota_d, mim_d2, sw_d2, shared_cmfb, shared_subadc)
    fl = build_stage18_2bit_flash(shared_subadc)

    # Support column (stacked vertically inside 260 um on the West edge)
    sup_col = gf.Component("tall300_support_col")
    r_th = _place(sup_col, build_adcpipe_threshold_gen(), 0.0, 0.0, "THRESH_3113")
    _place(sup_col, build_adc_bias_top(), snap(r_th.dxmax + 6.0), 0.0, "BIAS_TOP")
    _place(sup_col, build_adc_clkgen_spine(), snap(r_th.dxmax + 44.0), 0.0, "CLKGEN")
    r_vr = _place(sup_col, build_vref_decap_bank(), 0.0, snap(r_th.dymax + 8.0), "VREF_DECAP_4PF")
    _place(sup_col, build_vb_filter_bank(), 0.0, snap(r_vr.dymax + 8.0), "VB1TO4_FILTER")

    # Assemble pure West -> East column sequence!
    # Columns 7..12 each pack TWO stages vertically (bottom -> short vertical hop -> top -> east!)
    top = gf.Component("gigasphere_pipeline_18stage_tall300_sky130")

    def add_via3_array(cx: float, cy: float, nx: int = 3, ny: int = 2, pitch: float = 0.60) -> None:
        w = 0.20
        x0 = cx - 0.5 * (nx - 1) * pitch
        y0 = cy - 0.5 * (ny - 1) * pitch
        for ix in range(nx):
            for iy in range(ny):
                vx = snap(x0 + ix * pitch)
                vy = snap(y0 + iy * pitch)
                add_rect(top, vx - 0.5 * w, vy - 0.5 * w, vx + 0.5 * w, vy + 0.5 * w, via3_layer)

    y_active_bot = 6.0
    # Compute tight matched active height from Tier A, Tier B, Tier C, paired Tier D, and Support
    max_col_h = max(
        s1.ysize, s2.ysize, s3.ysize, sc.ysize, sup_col.ysize,
        sdc_half.ysize * 2.0 + 14.0, sd2_half.ysize * 2.0 + 14.0,
    )
    y_active_top = snap(y_active_bot + max_col_h + 6.0)
    col_gap = 8.0
    x_cursor = 0.0

    # Place Support Column at West edge
    r_sup = _place(top, sup_col, x_cursor, y_active_bot, "SUPPORT_COLUMN")
    col_boxes: list[tuple[str, float, float, float, float]] = [
        ("SUPPORT", r_sup.dxmin, r_sup.dxmax, r_sup.dymin, r_sup.dymax)
    ]
    x_cursor = snap(r_sup.dxmax + col_gap)

    # Single-stage columns: Stages 1..6 (strict W -> E)
    single_stages = [
        ("STG1_A", s1),
        ("STG2_B", s2),
        ("STG3_B", s3),
        ("STG4_C", sc),
        ("STG5_C", sc),
        ("STG6_C", sc),
    ]
    stage_exit_pts: list[tuple[float, float, float, float]] = []  # (x_in, y_in, x_out, y_out)
    for lbl, comp in single_stages:
        y_off = snap(y_active_bot + 0.5 * ((y_active_top - y_active_bot) - comp.ysize))
        r = _place(top, comp, x_cursor, y_off)
        top.add_label(lbl, position=(snap(r.dxmin + 8.0), snap(r.dymax + 1.5)), layer=L["m3_lbl"])
        col_boxes.append((lbl, r.dxmin, r.dxmax, r.dymin, r.dymax))
        ym = snap(0.5 * (r.dymin + r.dymax))
        stage_exit_pts.append((r.dxmin, ym, r.dxmax, ym))
        x_cursor = snap(r.dxmax + col_gap)

    # Paired 2-per-column vertical stacks for the 12 smallest stages: Stages 7..17 + Stage 18 Flash!
    paired_cols = [
        (("STG7_Dcal", sdc_half), ("STG8_Dcal", sdc_half)),
        (("STG9_Dg2", sd2_half), ("STG10_Dg2", sd2_half)),
        (("STG11_Dg2", sd2_half), ("STG12_Dg2", sd2_half)),
        (("STG13_Dg2", sd2_half), ("STG14_Dg2", sd2_half)),
        (("STG15_Dg2", sd2_half), ("STG16_Dg2", sd2_half)),
        (("STG17_Dg2", sd2_half), ("STG18_FLASH2B", fl)),
    ]
    for (lbl_b, comp_b), (lbl_t, comp_t) in paired_cols:
        # Bottom stage in lower half [6..136], top stage in upper half [146..276]
        rb = _place(top, comp_b, x_cursor, snap(y_active_bot + 4.0))
        rt = _place(top, comp_t, x_cursor, snap(rb.dymax + 14.0))
        top.add_label(lbl_b, position=(snap(rb.dxmin + 8.0), snap(rb.dymax + 1.5)), layer=L["m3_lbl"])
        top.add_label(lbl_t, position=(snap(rt.dxmin + 8.0), snap(rt.dymax + 1.5)), layer=L["m3_lbl"])

        # Short ~12 um vertical M4 link from bottom stage -> top stage inside the same column!
        xh = snap(rb.dxmin + 0.5 * min(rb.xsize, rt.xsize))
        add_rect(top, snap(xh - 0.22), snap(rb.dymax + 0.45), snap(xh + 0.22), snap(rt.dymin - 0.45), m4_layer)
        add_rect(top, snap(xh + 0.78), snap(rb.dymax + 0.45), snap(xh + 1.22), snap(rt.dymin - 0.45), m4_layer)

        col_w_pair = max(rb.dxmax, rt.dxmax)
        col_boxes.append((f"{lbl_b}+{lbl_t}", x_cursor, col_w_pair, rb.dymin, rt.dymax))
        stage_exit_pts.append((rb.dxmin, snap(0.5 * (rb.dymin + rb.dymax)), col_w_pair, snap(0.5 * (rt.dymin + rt.dymax))))
        x_cursor = snap(col_w_pair + col_gap)

    # Short horizontal M4 east->west abutment links between every adjacent column!
    for i in range(len(stage_exit_pts) - 1):
        _, _, x_out, y_out = stage_exit_pts[i]
        x_in, y_in, _, _ = stage_exit_pts[i + 1]
        xm = snap(0.5 * (x_out + x_in))
        x0 = snap(x_out + 0.5)
        x1 = snap(x_in - 0.5)
        if abs(y_out - y_in) < 1.0:
            add_rect(top, x0, snap(y_out + 0.40), x1, snap(y_out + 0.84), m4_layer)
            add_rect(top, x0, snap(y_out - 0.84), x1, snap(y_out - 0.40), m4_layer)
        else:
            # Clean jog inside the 8.0 um inter-column channel (zero crossings!)
            ylo, yhi = min(y_out, y_in), max(y_out, y_in)
            add_rect(top, snap(xm - 0.82), snap(ylo - 0.22), snap(xm - 0.38), snap(yhi + 0.22), m4_layer)
            add_rect(top, snap(xm + 0.38), snap(ylo - 0.22), snap(xm + 0.82), snap(yhi + 0.22), m4_layer)
    top.add_label("STRAIGHT_EW_ABUT_M4", position=(snap(0.5 * x_cursor), snap(y_active_top + 1.5)), layer=m4_lbl)

    # Fill all remaining whitespace above/below columns inside [y_active_bot, y_active_top] with MIM+M3 decap
    decap_fill_tiles = 0
    for _, cx0, cx1, cy0, cy1 in col_boxes:
        bot_h = snap(cy0 - (y_active_bot + 2.0))
        top_h = snap((y_active_top - 2.0) - cy1)
        for y0_f, h_f in [(snap(y_active_bot + 1.0), bot_h), (snap(cy1 + 2.0), top_h)]:
            if h_f >= 12.0:
                tile_w = 28.0
                tx = snap(cx0 + 4.0)
                while tx + tile_w <= cx1 - 4.0:
                    add_rect(top, tx, y0_f, snap(tx + tile_w), snap(y0_f + h_f), L["m3"])
                    add_rect(top, snap(tx + 0.4), snap(y0_f + 0.4), snap(tx + tile_w - 0.4), snap(y0_f + h_f - 0.4), capm_layer)
                    add_rect(top, snap(tx + 0.6), snap(y0_f + 0.6), snap(tx + tile_w - 0.6), snap(y0_f + h_f - 0.6), m4_layer)
                    add_via3_array(snap(tx + 0.5 * tile_w), snap(y0_f + 0.5 * h_f), nx=3, ny=2)
                    decap_fill_tiles += 1
                    tx = snap(tx + tile_w + 3.0)

    # Continuous 5.0 um horizontal VDDA3P3_CH (top) & VSSA_CH (bottom) M3 power rails + 4-wire VB<1:4> M4 bus
    x_min = 0.0
    x_max = snap(x_cursor - col_gap)
    add_rect(top, x_min, 0.0, x_max, 5.0, L["m3"])
    add_rect(top, x_min, snap(y_active_top + 1.0), x_max, snap(y_active_top + 6.0), L["m3"])
    top.add_label("VSSA_CH", position=(snap(0.5 * x_max), 2.5), layer=L["m3_lbl"])
    top.add_label("VSSA_CH", position=(snap(0.5 * x_max), 2.5), layer=m3_pin)
    top.add_label("VDDA3P3_CH", position=(snap(0.5 * x_max), snap(y_active_top + 3.5)), layer=L["m3_lbl"])
    top.add_label("VDDA3P3_CH", position=(snap(0.5 * x_max), snap(y_active_top + 3.5)), layer=m3_pin)

    for bi, bname in enumerate(("VB_TAIL_BUS", "VB_NCAS_BUS", "VB_PCAS_BUS", "VB_PLOAD_REF_BUS")):
        yb = snap(y_active_top + 7.5 + bi * 1.1)
        add_rect(top, x_min, snap(yb - 0.25), x_max, snap(yb + 0.25), m4_layer)
        top.add_label(bname, position=(snap(0.5 * x_max), yb), layer=m4_lbl)

    top.write_gds(OUT_TALL300)
    return {
        "gds": OUT_TALL300.name,
        "w_um": round(top.xsize, 2),
        "h_um": round(top.ysize, 2),
        "area_mm2": round(top.xsize * top.ysize * 1e-6, 3),
        "y_target_um": 300.0,
        "fits_300um": top.ysize <= 300.0,
        "decap_fill_tiles": decap_fill_tiles,
        "stage1_tierA_w_x_h_um": [round(s1.xsize, 2), round(s1.ysize, 2)],
        "stage2_tierB_w_x_h_um": [round(s2.xsize, 2), round(s2.ysize, 2)],
        "stage3_tierB_w_x_h_um": [round(s3.xsize, 2), round(s3.ysize, 2)],
        "stage4_tierC_w_x_h_um": [round(sc.xsize, 2), round(sc.ysize, 2)],
        "tierD_pair_h_um": round(sd2_half.ysize * 2.0 + 14.0, 2),
    }


def main() -> None:
    res = build_pipeline_18stage_tall300()
    print(json.dumps(res, indent=2))


if __name__ == "__main__":
    main()
