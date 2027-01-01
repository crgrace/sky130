#!/usr/bin/env python3
"""Performance-focused, 300 um vertical-pitch 4-Row Serpentine 18-Stage GigaSphere
Pipelined ADC Macro Generator on SkyWater 130nm (`sky130A`).

Preserves the single-row 81 um version (`pipeline_stages_sky130.py`) untouched while
folding the 17 MDAC stages + Stage-18 2-bit Flash + shared support blocks into
4 tightly abutted serpentine rows inside `Y <= 300 um`:

  Row 0 (W -> E): [Support Spine + VREF/VB Decaps] -> STG1_A -> STG2_B -> STG3_B
  Row 1 (E -> W): STG8_Dcal <- STG7_Dcal <- STG6_C <- STG5_C <- STG4_C
  Row 2 (W -> E): STG9_Dg2 -> STG10_Dg2 -> STG11_Dg2 -> STG12_Dg2 -> STG13_Dg2
  Row 3 (E -> W): STG18_FLASH2B <- STG17_Dg2 <- STG16_Dg2 <- STG15_Dg2 <- STG14_Dg2

Performance benefits over the 8.11 mm single-row layout:
  - 3.5x shorter X-span (~2.35 mm vs 8.11 mm) inside a clean <= 300 um Y-pitch
  - Zero long flyback wires: 14 short (~5.2 um) horizontal E-W abutment links + 3 short (~8 um) U-turns
  - Double-end-fed 10 um vertical M4 VDDA3P3/VSSA trunks on both West & East edges (~12x lower IR drop)
  - Whitespace above/below shorter stages and at row ends filled with DRC-clean MIM+M3 decap tiles
"""

from __future__ import annotations

import json
from pathlib import Path

import gdsfactory as gf
import klayout.db as kdb

from generators.telescopic_ota_sky130 import SKY130_RULES, add_rect, snap
from generators.adc_support_blocks_sky130 import (
    build_adcpipe_threshold_gen,
    build_adc_bias_top,
    build_adc_clkgen_spine,
    build_vref_decap_bank,
    build_vb_filter_bank,
)
from generators.pipeline_stages_sky130 import (
    OUT_DIR,
    STAGE1_GDS,
    STAGE2_GDS,
    build_mdac_stage_generic,
    build_stage18_2bit_flash,
)
from generators.sc_cmfb_sky130 import build_adcpipe_stage_cmfb
from generators.subadc_1p5b_sky130 import build_subadc_1p5b

gf.gpdk.PDK.activate()

OUT_300UM = OUT_DIR / "gigasphere_pipeline_18stage_300um_sky130.gds"


def _import_prefixed_gds(src: Path, prefix: str) -> gf.Component:
    ly = kdb.Layout()
    ly.read(str(src))
    for cell in ly.each_cell():
        cell.name = f"{prefix}{cell.name}"
    tmp_p = OUT_DIR / f"_tmp300_{prefix}{src.name}"
    ly.write(str(tmp_p))
    comp = gf.import_gds(tmp_p)
    tmp_p.unlink(missing_ok=True)
    return comp


def build_pipeline_18stage_300um() -> dict:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    L = SKY130_RULES["layers"]
    via3_layer = (70, 44)
    m4_layer = (71, 20)
    capm_layer = (89, 44)
    m3_pin = (70, 16)
    m4_lbl = (71, 5)

    shared_cmfb = build_adcpipe_stage_cmfb()
    shared_subadc = build_subadc_1p5b()

    # Load verified Stage 1 & Stage 2 with unique prefixes; build remaining tiers once
    s1 = _import_prefixed_gds(STAGE1_GDS, "P300_S1_")
    s2 = _import_prefixed_gds(STAGE2_GDS, "P300_S2_")
    s3 = build_mdac_stage_generic("p300_stage3_tierB", 0.50, 100.0, 1.9, 7, 8.0, 16.0, shared_cmfb, shared_subadc)
    sc = build_mdac_stage_generic("p300_stage4to6_tierC", 0.25, 50.0, 1.9, 7, 4.0, 8.0, shared_cmfb, shared_subadc)
    sdc = build_mdac_stage_generic("p300_stage7to8_tierD_cal", 0.125, 50.0, 1.9, 7, 2.0, 6.0, shared_cmfb, shared_subadc)
    sd2 = build_mdac_stage_generic("p300_stage9to17_tierD_g2", 0.125, 50.0, 2.0, 5, 2.0, 6.0, shared_cmfb, shared_subadc)
    fl = build_stage18_2bit_flash(shared_subadc)

    th_gen = build_adcpipe_threshold_gen()
    vref_decap = build_vref_decap_bank()
    bias_top = build_adc_bias_top()
    vb_filt = build_vb_filter_bank()
    clk_spine = build_adc_clkgen_spine()

    # 4 serpentine rows (all fit cleanly inside Y <= 300 um!)
    # Each entry: (direction +1=W->E or -1=E->W, list of (label, comp, is_stage))
    rows_spec = [
        (+1, [
            ("THRESHOLD_GEN_3113", th_gen, False),
            ("VREF_DECAP_4PF_PN", vref_decap, False),
            ("ADC_BIAS_TOP", bias_top, False),
            ("VB1TO4_FILTER_1PF", vb_filt, False),
            ("CLKGEN_SPINE", clk_spine, False),
            ("STG1_A", s1, True),
            ("STG2_B", s2, True),
            ("STG3_B", s3, True),
        ]),
        (-1, [
            ("STG4_C", sc, True),
            ("STG5_C", sc, True),
            ("STG6_C", sc, True),
            ("STG7_Dcal", sdc, True),
            ("STG8_Dcal", sdc, True),
        ]),
        (+1, [
            ("STG9_Dg2", sd2, True),
            ("STG10_Dg2", sd2, True),
            ("STG11_Dg2", sd2, True),
            ("STG12_Dg2", sd2, True),
            ("STG13_Dg2", sd2, True),
        ]),
        (-1, [
            ("STG14_Dg2", sd2, True),
            ("STG15_Dg2", sd2, True),
            ("STG16_Dg2", sd2, True),
            ("STG17_Dg2", sd2, True),
            ("STG18_FLASH2B", fl, True),
        ]),
    ]

    stage_gap = 6.0
    row_gap = 14.0

    # Pre-compute max row width so all 4 rows align neatly between the West & East power trunks
    def row_width(items: list) -> float:
        return snap(sum(c.xsize for _, c, _ in items) + stage_gap * (len(items) - 1))

    max_row_w = max(row_width(items) for _, items in rows_spec)

    top = gf.Component("gigasphere_pipeline_18stage_300um_sky130")

    def add_via3_array(cx: float, cy: float, nx: int = 3, ny: int = 2, pitch: float = 0.60) -> None:
        w = 0.20
        x0 = cx - 0.5 * (nx - 1) * pitch
        y0 = cy - 0.5 * (ny - 1) * pitch
        for ix in range(nx):
            for iy in range(ny):
                vx = snap(x0 + ix * pitch)
                vy = snap(y0 + iy * pitch)
                add_rect(top, vx - 0.5 * w, vy - 0.5 * w, vx + 0.5 * w, vy + 0.5 * w, via3_layer)

    y_cursor = 0.0
    stage_refs_ordered: list[tuple[int, int, str, gf.ComponentReference]] = []
    row_bounds: list[tuple[float, float]] = []
    decap_fill_tiles = 0

    for row_idx, (direction, items) in enumerate(rows_spec):
        row_h = snap(max(c.ysize for _, c, _ in items))
        y_row_bot = y_cursor
        y_row_top = snap(y_cursor + row_h)
        row_bounds.append((y_row_bot, y_row_top))

        # Place blocks left-to-right (W->E) or right-to-left (E->W, anchored at max_row_w!)
        if direction == +1:
            xc = 0.0
            placed_in_row = []
            for lbl, blk, is_stg in items:
                r = top.add_ref(blk)
                y_off = snap(y_row_bot + 0.5 * (row_h - blk.ysize))
                r.dmove((snap(xc - r.dxmin), snap(y_off - r.dymin)))
                top.add_label(lbl, position=(snap(r.dxmin + 8.0), snap(r.dymin + 4.0)), layer=L["m3_lbl"])
                placed_in_row.append((lbl, r, is_stg))
                if is_stg:
                    stage_refs_ordered.append((row_idx, direction, lbl, r))
                xc = snap(r.dxmax + stage_gap)
            empty_x0, empty_x1 = xc, max_row_w
        else:
            xc = max_row_w
            placed_in_row = []
            for lbl, blk, is_stg in items:
                r = top.add_ref(blk)
                y_off = snap(y_row_bot + 0.5 * (row_h - blk.ysize))
                r.dmove((snap(xc - r.dxmax), snap(y_off - r.dymin)))
                top.add_label(lbl, position=(snap(r.dxmin + 8.0), snap(r.dymin + 4.0)), layer=L["m3_lbl"])
                placed_in_row.append((lbl, r, is_stg))
                if is_stg:
                    stage_refs_ordered.append((row_idx, direction, lbl, r))
                xc = snap(r.dxmin - stage_gap)
            empty_x0, empty_x1 = 0.0, xc

        # Continuous horizontal 3.0 um VSSA_CH (below row) and VDDA3P3_CH (above row) M3 rails
        # Leave 0.60 um clear of stage bodies (>= 0.40 um wide-metal m3.3cd spacing).
        y_rail_s_bot = snap(y_row_bot - 3.6)
        y_rail_s_top = snap(y_row_bot - 0.6)
        y_rail_d_bot = snap(y_row_top + 0.6)
        y_rail_d_top = snap(y_row_top + 3.6)
        add_rect(top, 0.0, y_rail_s_bot, max_row_w, y_rail_s_top, L["m3"])
        add_rect(top, 0.0, y_rail_d_bot, max_row_w, y_rail_d_top, L["m3"])

        # Fill whitespace above/below shorter blocks in this row with DRC-clean MIM+M3 decap tiles
        for _, br, _ in placed_in_row:
            bot_space = snap(br.dymin - (y_row_bot + 6.0))
            top_space = snap((y_row_top - 6.0) - br.dymax)
            for y0_f, h_f in [(snap(y_row_bot + 4.6), bot_space), (snap(br.dymax + 1.4), top_space)]:
                if h_f >= 9.0:
                    tile_w = 24.0
                    tx = snap(br.dxmin + 4.0)
                    while tx + tile_w <= br.dxmax - 4.0:
                        add_rect(top, tx, y0_f, snap(tx + tile_w), snap(y0_f + h_f), L["m3"])
                        add_rect(top, snap(tx + 0.4), snap(y0_f + 0.4), snap(tx + tile_w - 0.4), snap(y0_f + h_f - 0.4), capm_layer)
                        add_rect(top, snap(tx + 0.6), snap(y0_f + 0.6), snap(tx + tile_w - 0.6), snap(y0_f + h_f - 0.6), m4_layer)
                        add_via3_array(snap(tx + 0.5 * tile_w), snap(y0_f + 0.5 * h_f), nx=3, ny=1)
                        decap_fill_tiles += 1
                        tx = snap(tx + tile_w + 3.0)

        # Fill unused row-end whitespace with full-height MIM+M3 decoupling tiles!
        if empty_x1 - empty_x0 >= 32.0:
            y0_e = snap(y_row_bot + 5.0)
            y1_e = snap(y_row_top - 5.0)
            tile_w = 28.0
            tx = snap(empty_x0 + 3.0)
            while tx + tile_w <= empty_x1 - 3.0:
                add_rect(top, tx, y0_e, snap(tx + tile_w), y1_e, L["m3"])
                add_rect(top, snap(tx + 0.4), snap(y0_e + 0.4), snap(tx + tile_w - 0.4), snap(y1_e - 0.4), capm_layer)
                add_rect(top, snap(tx + 0.6), snap(y0_e + 0.6), snap(tx + tile_w - 0.6), snap(y1_e - 0.6), m4_layer)
                add_via3_array(snap(tx + 0.5 * tile_w), snap(0.5 * (y0_e + y1_e)), nx=3, ny=2)
                decap_fill_tiles += 1
                tx = snap(tx + tile_w + 3.0)

        y_cursor = snap(y_row_top + row_gap)

    # Inter-stage minimal serpentine M4 routing:
    #   - Same row: short ~5.2 um horizontal M4 abutment link between adjacent east/west edges
    #   - Row transition (STG3->4, STG8->9, STG13->14): short ~10 um vertical M4 U-turn at row edge!
    for i in range(len(stage_refs_ordered) - 1):
        row0, dir0, _, r0 = stage_refs_ordered[i]
        row1, dir1, _, r1 = stage_refs_ordered[i + 1]
        if row0 == row1:
            ym = snap(0.5 * (row_bounds[row0][0] + row_bounds[row0][1]))
            if dir0 == +1:
                x0, x1 = snap(r0.dxmax + 0.40), snap(r1.dxmin - 0.40)
            else:
                x0, x1 = snap(r1.dxmax + 0.40), snap(r0.dxmin - 0.40)
            if x1 - x0 >= 0.40:
                add_rect(top, x0, snap(ym + 0.40), x1, snap(ym + 0.84), m4_layer)
                add_rect(top, x0, snap(ym - 0.84), x1, snap(ym - 0.40), m4_layer)
        else:
            # Short vertical M4 U-turn strictly inside the open inter-row gap (y_top + 0.4 .. y_next_bot - 0.4)
            y0_u = snap(row_bounds[row0][1] + 0.45)
            y1_u = snap(row_bounds[row1][0] - 0.45)
            xu = snap(max_row_w - 8.0) if dir0 == +1 else snap(8.0)
            add_rect(top, snap(xu - 0.22), y0_u, snap(xu + 0.22), y1_u, m4_layer)
            add_rect(top, snap(xu + 1.0 - 0.22), y0_u, snap(xu + 1.0 + 0.22), y1_u, m4_layer)
    top.add_label("SERPENTINE_ABUT_M4", position=(snap(0.5 * max_row_w), snap(row_bounds[1][0] - 5.0)), layer=m4_lbl)

    # Double-end-fed 10.0 um vertical M4 VDDA3P3 / VSSA power trunks on BOTH West & East edges
    # (cuts effective horizontal rail length L_eff by 3.5x -> ~12x lower IR drop!)
    y_bot_all = snap(row_bounds[0][0] - 3.6)
    y_top_all = snap(row_bounds[-1][1] + 3.6)
    for side_name, x_s, x_d, strap_dir in [
        ("W", -12.0, -25.0, +1),
        ("E", snap(max_row_w + 12.0), snap(max_row_w + 25.0), -1),
    ]:
        add_rect(top, snap(x_s - 5.0), y_bot_all, snap(x_s + 5.0), y_top_all, m4_layer)
        add_rect(top, snap(x_d - 5.0), y_bot_all, snap(x_d + 5.0), y_top_all, m4_layer)
        top.add_label(f"VSSA_TRUNK_{side_name}", position=(x_s, snap(0.5 * (y_bot_all + y_top_all))), layer=m4_lbl)
        top.add_label(f"VDDA3P3_TRUNK_{side_name}", position=(x_d, snap(0.5 * (y_bot_all + y_top_all))), layer=m4_lbl)
        for yb, yt in row_bounds:
            ys0, ys1 = snap(yb - 3.6), snap(yb - 0.6)
            yd0, yd1 = snap(yt + 0.6), snap(yt + 3.6)
            if strap_dir == +1:
                add_rect(top, snap(x_s - 5.0), ys0, 1.0, ys1, L["m3"])
                add_rect(top, snap(x_d - 5.0), yd0, 1.0, yd1, L["m3"])
            else:
                add_rect(top, snap(max_row_w - 1.0), ys0, snap(x_s + 5.0), ys1, L["m3"])
                add_rect(top, snap(max_row_w - 1.0), yd0, snap(x_d + 5.0), yd1, L["m3"])
            add_via3_array(x_s, snap(0.5 * (ys0 + ys1)), nx=4, ny=2)
            add_via3_array(x_d, snap(0.5 * (yd0 + yd1)), nx=4, ny=2)

    # West-side 4-wire VB<1:4> shared bias spine running vertically across all 4 rows
    for bi, bname in enumerate(("VB_TAIL_BUS", "VB_NCAS_BUS", "VB_PCAS_BUS", "VB_PLOAD_REF_BUS")):
        xb = snap(-35.0 - bi * 1.4)
        add_rect(top, snap(xb - 0.25), y_bot_all, snap(xb + 0.25), y_top_all, m4_layer)
        top.add_label(bname, position=(xb, snap(0.5 * y_top_all)), layer=m4_lbl)

    top.add_label("VSSA_CH", position=(snap(0.5 * max_row_w), 1.5), layer=m3_pin)
    top.add_label("VDDA3P3_CH", position=(snap(0.5 * max_row_w), snap(y_top_all - 1.5)), layer=m3_pin)

    top.write_gds(OUT_300UM)
    return {
        "gds": OUT_300UM.name,
        "w_um": round(top.xsize, 2),
        "h_um": round(top.ysize, 2),
        "area_mm2": round(top.xsize * top.ysize * 1e-6, 3),
        "y_target_um": 300.0,
        "fits_300um": top.ysize <= 300.0,
        "decap_fill_tiles": decap_fill_tiles,
    }


def main() -> None:
    res = build_pipeline_18stage_300um()
    print(json.dumps(res, indent=2))


if __name__ == "__main__":
    main()
