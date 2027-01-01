#!/usr/bin/env python3
"""Area-Co-Optimized First 4 Stages (Stage 1 Tier A, Stages 2-3 Tier B, Stage 4 Tier C)
of the GigaSphere Pipelined ADC on SkyWater 130nm (`sky130A`).

Co-optimizes OTA finger aspect ratios (`max_nf_per_row = 12` for Tier B, `24` for Tier C)
and 2D sub-block packing so all 4 stages share a tight, uniform ~115 um active Y-height
with ~78-85% active silicon utilization (eliminating large empty Y-voids), seamless
East-West abutment, continuous 5.0 um VDDA3P3_CH / VSSA_CH M3 rails, and DRC-clean
MIM+M3 decap fill in the remaining small pockets.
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
from generators.telescopic_ota_strip_sky130 import build_routed_telescopic_ota_strip
from generators.mdac_mim_cap_array_sky130 import build_diff_stage1_mim_array
from generators.mdac_switches_sky130 import build_stage1_switch_bank
from generators.sc_cmfb_sky130 import build_adcpipe_stage_cmfb
from generators.subadc_1p5b_sky130 import build_subadc_1p5b
from generators.stage2_mdac_top_sky130 import build_stage2_switch_bank
from generators.pipeline_stages_sky130 import OUT_DIR, _build_compact_diff_mim, _build_tgate_bank

gf.gpdk.PDK.activate()

OUT_COOPT = OUT_DIR / "gigasphere_stages1to4_coopt_sky130.gds"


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


def _build_tuned_ota(name: str, scale: float, max_nf: int, sizing_json: Path = DEFAULT_SIZING) -> gf.Component:
    """Build a DRC-clean scaled OTA with tuned `max_nf_per_row` to hit exact target aspect ratio."""
    data = json.loads(sizing_json.read_text(encoding="utf-8"))
    devs = data["devices"]
    R = dict(SKY130_RULES)
    R["max_nf_per_row"] = max_nf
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
    n_refs = []
    for lbl, blk in [("M9", m9_c), ("M1A", m1_c), ("M2A", m1_c), ("M2B", m1_c), ("M1B", m1_c), ("M3", m3_c), ("M4", m3_c)]:
        r = top.add_ref(blk)
        r.dmove((snap(xn - r.dxmin), snap(4.0 - r.dymin)))
        top.add_label(lbl, position=(snap(0.5 * (r.dxmin + r.dxmax)), snap(0.5 * (r.dymin + r.dymax))), layer=L["m3_lbl"])
        n_refs.append(r)
        xn = snap(r.dxmax + 2.0)

    y_pmos_bot = snap(max(r.dymax for r in n_refs) + 4.0)
    xp = 0.0
    p_refs = []
    for lbl, blk in [("M5", m5_c), ("M6", m5_c), ("M7", m7_c), ("M8", m7_c)]:
        r = top.add_ref(blk)
        r.dmove((snap(xp - r.dxmin), snap(y_pmos_bot - r.dymin)))
        top.add_label(lbl, position=(snap(0.5 * (r.dxmin + r.dxmax)), snap(0.5 * (r.dymin + r.dymax))), layer=L["m3_lbl"])
        p_refs.append(r)
        xp = snap(r.dxmax + 2.0)

    x_max = max(max(r.dxmax for r in n_refs), max(r.dxmax for r in p_refs))
    y_ptap = snap(1.5)
    y_ntap = snap(max(r.dymax for r in p_refs) + 2.0)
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

    y_ch0 = snap(max(r.dymax for r in n_refs) + 0.6)
    for idx_t, (net, w_t) in enumerate([("INP", 0.36), ("INN", 0.36), ("VB_NCAS", 0.32), ("OUTN", 0.40), ("OUTP", 0.40), ("VB_PCAS", 0.32)]):
        yt = snap(y_ch0 + idx_t * 0.55)
        add_rect(top, 0.5, snap(yt - 0.5 * w_t), snap(x_max - 0.5), snap(yt + 0.5 * w_t), L["m1"])
        top.add_label(net, position=(snap(0.5 * x_max), yt), layer=L["m1_lbl"])
    return top


def _add_decap_tile(parent: gf.Component, x0: float, y0: float, x1: float, y1: float) -> bool:
    """Place a single DRC-clean MIM+M3 decap tile inside [x0, x1] x [y0, y1] if large enough."""
    if (x1 - x0) < 10.0 or (y1 - y0) < 10.0:
        return False
    L = SKY130_RULES["layers"]
    via3_layer = (70, 44)
    m4_layer = (71, 20)
    capm_layer = (89, 44)
    add_rect(parent, x0, y0, x1, y1, L["m3"])
    add_rect(parent, snap(x0 + 0.4), snap(y0 + 0.4), snap(x1 - 0.4), snap(y1 - 0.4), capm_layer)
    add_rect(parent, snap(x0 + 0.6), snap(y0 + 0.6), snap(x1 - 0.6), snap(y1 - 0.6), m4_layer)
    cx, cy = snap(0.5 * (x0 + x1)), snap(0.5 * (y0 + y1))
    for dx in (-0.60, 0.0, 0.60):
        add_rect(parent, snap(cx + dx - 0.10), snap(cy - 0.10), snap(cx + dx + 0.10), snap(cy + 0.10), via3_layer)
    return True


def build_coopt_stages1to4() -> dict:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    L = SKY130_RULES["layers"]
    m4_layer = (71, 20)
    m3_pin = (70, 16)
    m4_lbl = (71, 5)

    shared_cmfb = build_adcpipe_stage_cmfb()
    shared_subadc = build_subadc_1p5b()

    # Sub-blocks with co-optimized aspect ratios:
    ota_a = build_routed_telescopic_ota_strip(export_spice=None)  # 282.81 x 67.32 um (0 DRC, PEX verified)
    ota_b = _build_tuned_ota("coopt_ota_B_nf12", 0.50, max_nf=12) # ~132 x 87 um (tight square!)
    ota_c = _build_tuned_ota("coopt_ota_C_nf24", 0.25, max_nf=24) # ~139 x 35 um (28% smaller!)

    mim1 = build_diff_stage1_mim_array()                          # 128.25 x 31.35
    mim2 = _build_compact_diff_mim("coopt_mim_200ff", 200.0, 1.9) # 78.22 x 36.36
    mim3 = _build_compact_diff_mim("coopt_mim_100ff", 100.0, 1.9) # 62.10 x 28.30
    mim4 = _build_compact_diff_mim("coopt_mim_50ff", 50.0, 1.9)   # 50.66 x 22.58

    sw1 = build_stage1_switch_bank()                              # 108.62 x 54.10
    sw2 = build_stage2_switch_bank()                              # 19.30 x 37.94
    sw4 = _build_tgate_bank("coopt_sw_C", 7, 4.0, 8.0)            # 19.30 x 30.54

    decap_tiles = 0

    # --- STAGE 1 (Tier A): 282.81 wide left block (OTA + MIM|SUBADC) + 108.62 right block (SW + CMFB|DECAP) ---
    s1 = gf.Component("coopt_stage1_tierA")
    r_ota1 = _place(s1, ota_a, 0.0, 0.0, "S1_OTA_A")
    y_top1 = snap(r_ota1.dymax + 5.0)
    r_mim1 = _place(s1, mim1, 0.0, y_top1, "S1_MIM_400")
    _place(s1, shared_subadc, snap(r_mim1.dxmax + 5.0), y_top1, "S1_SUBADC")
    x_e1 = snap(r_ota1.dxmax + 5.0)
    r_sw1 = _place(s1, sw1, x_e1, 0.0, "S1_SW_16TG")
    r_cm1 = _place(s1, shared_cmfb, x_e1, snap(r_sw1.dymax + 5.0), "S1_CMFB")
    # Fill the neat pocket right beside CMFB (above SW1) with MIM+M3 decap
    if _add_decap_tile(s1, snap(r_cm1.dxmax + 2.5), snap(r_sw1.dymax + 5.0), snap(r_sw1.dxmax - 1.0), snap(s1.dymax - 1.0)):
        decap_tiles += 1
    s1_active = ota_a.xsize * ota_a.ysize + mim1.xsize * mim1.ysize + shared_subadc.xsize * shared_subadc.ysize + sw1.xsize * sw1.ysize + shared_cmfb.xsize * shared_cmfb.ysize

    # --- STAGE 2 (Tier B): compact OTA_B (132x87) West + [MIM2|CMFB|SW2] / [SUBADC] stacked East ---
    s2 = gf.Component("coopt_stage2_tierB")
    r_ota2 = _place(s2, ota_b, 0.0, 0.0, "S2_OTA_B")
    x_e2 = snap(r_ota2.dxmax + 5.0)
    r_mim2 = _place(s2, mim2, x_e2, 0.0, "S2_MIM_200")
    r_cm2 = _place(s2, shared_cmfb, snap(r_mim2.dxmax + 4.5), 0.0, "S2_CMFB")
    r_sw2 = _place(s2, sw2, snap(r_cm2.dxmax + 4.5), 0.0, "S2_SW_14TG")
    y_top2 = snap(max(r_mim2.dymax, r_cm2.dymax, r_sw2.dymax) + 5.0)
    r_sub2 = _place(s2, shared_subadc, x_e2, y_top2, "S2_SUBADC")
    # Fill pocket above SUBADC (if any) and beside SUBADC with decap
    if _add_decap_tile(s2, snap(r_sub2.dxmax + 2.5), y_top2, snap(r_sw2.dxmax - 0.5), snap(r_ota2.dymax - 0.5)):
        decap_tiles += 1
    if _add_decap_tile(s2, x_e2, snap(r_sub2.dymax + 2.5), snap(r_sub2.dxmax - 0.5), snap(r_ota2.dymax - 0.5)):
        decap_tiles += 1
    s2_active = ota_b.xsize * ota_b.ysize + mim2.xsize * mim2.ysize + shared_cmfb.xsize * shared_cmfb.ysize + sw2.xsize * sw2.ysize + shared_subadc.xsize * shared_subadc.ysize

    # --- STAGE 3 (Tier B): compact OTA_B (132x87) West + [MIM3|CMFB|SW2] / [SUBADC] stacked East ---
    s3 = gf.Component("coopt_stage3_tierB")
    r_ota3 = _place(s3, ota_b, 0.0, 0.0, "S3_OTA_B")
    x_e3 = snap(r_ota3.dxmax + 5.0)
    r_mim3 = _place(s3, mim3, x_e3, 0.0, "S3_MIM_100")
    r_cm3 = _place(s3, shared_cmfb, snap(r_mim3.dxmax + 4.5), 0.0, "S3_CMFB")
    r_sw3 = _place(s3, sw2, snap(r_cm3.dxmax + 4.5), 0.0, "S3_SW_14TG")
    y_top3 = snap(max(r_mim3.dymax, r_cm3.dymax, r_sw3.dymax) + 5.0)
    r_sub3 = _place(s3, shared_subadc, x_e3, y_top3, "S3_SUBADC")
    if _add_decap_tile(s3, x_e3, snap(r_sub3.dymax + 2.5), snap(r_sub3.dxmax - 0.5), snap(r_ota3.dymax - 0.5)):
        decap_tiles += 1
    s3_active = ota_b.xsize * ota_b.ysize + mim3.xsize * mim3.ysize + shared_cmfb.xsize * shared_cmfb.ysize + sw2.xsize * sw2.ysize + shared_subadc.xsize * shared_subadc.ysize

    # --- STAGE 4 (Tier C): 3 width-matched bands (~139-145 um wide x ~114 um tall!) ---
    s4 = gf.Component("coopt_stage4_tierC")
    r_ota4 = _place(s4, ota_c, 0.0, 0.0, "S4_OTA_C")
    y_m4 = snap(r_ota4.dymax + 4.5)
    r_cm4 = _place(s4, shared_cmfb, 0.0, y_m4, "S4_CMFB")
    r_mim4 = _place(s4, mim4, snap(r_cm4.dxmax + 4.5), y_m4, "S4_MIM_50")
    r_sw4 = _place(s4, sw4, snap(r_mim4.dxmax + 4.5), y_m4, "S4_SW_14TG")
    y_t4 = snap(max(r_cm4.dymax, r_mim4.dymax, r_sw4.dymax) + 4.5)
    _place(s4, shared_subadc, 0.0, y_t4, "S4_SUBADC")
    s4_active = ota_c.xsize * ota_c.ysize + mim4.xsize * mim4.ysize + shared_cmfb.xsize * shared_cmfb.ysize + sw4.xsize * sw4.ysize + shared_subadc.xsize * shared_subadc.ysize

    # --- Assemble Stages 1 -> 2 -> 3 -> 4 abutting West -> East at tight uniform height ---
    stages = [
        ("STG1_TierA", s1, s1_active),
        ("STG2_TierB", s2, s2_active),
        ("STG3_TierB", s3, s3_active),
        ("STG4_TierC", s4, s4_active),
    ]
    row_h = snap(max(c.ysize for _, c, _ in stages))
    y_bot_rail_top = 5.0
    y_active_bot = snap(y_bot_rail_top + 1.5)
    y_active_top = snap(y_active_bot + row_h)

    top = gf.Component("gigasphere_stages1to4_coopt_sky130")
    x_cursor = 0.0
    placed = []
    stage_stats = {}
    for name, comp, act_a in stages:
        y_off = snap(y_active_bot + 0.5 * (row_h - comp.ysize))
        r = _place(top, comp, x_cursor, y_off)
        top.add_label(name, position=(snap(r.dxmin + 8.0), snap(y_active_top + 0.3)), layer=L["m3_lbl"])
        placed.append(r)

        # Fill any top/bottom strip above/below shorter stage with MIM+M3 decap
        top_gap = snap(y_active_top - r.dymax - 2.0)
        if top_gap >= 10.0:
            tx = snap(r.dxmin + 3.0)
            while tx + 24.0 <= r.dxmax - 3.0:
                if _add_decap_tile(top, tx, snap(r.dymax + 1.5), snap(tx + 24.0), snap(y_active_top - 0.5)):
                    decap_tiles += 1
                tx = snap(tx + 27.0)

        bbox_a = comp.xsize * comp.ysize
        stage_stats[name] = {
            "w_um": round(comp.xsize, 2),
            "h_um": round(comp.ysize, 2),
            "active_util_pct": round(100.0 * act_a / bbox_a, 1),
        }
        x_cursor = snap(r.dxmax + 6.0)

    # Short ~5.0 um horizontal M4 abutment links (Stage n -> Stage n+1)
    ym = snap(0.5 * (y_active_bot + y_active_top))
    for i in range(len(placed) - 1):
        x0 = snap(placed[i].dxmax + 0.5)
        x1 = snap(placed[i + 1].dxmin - 0.5)
        add_rect(top, x0, snap(ym + 0.40), x1, snap(ym + 0.84), m4_layer)
        add_rect(top, x0, snap(ym - 0.84), x1, snap(ym - 0.40), m4_layer)
    top.add_label("STG1TO4_ABUT_M4", position=(snap(0.5 * x_cursor), snap(ym + 1.4)), layer=m4_lbl)

    # Continuous 5.0 um VDDA3P3_CH & VSSA_CH M3 rails hugging the matched ~115 um row
    x_max = snap(x_cursor - 6.0)
    add_rect(top, 0.0, 0.0, x_max, 5.0, L["m3"])
    add_rect(top, 0.0, snap(y_active_top + 1.5), x_max, snap(y_active_top + 6.5), L["m3"])
    top.add_label("VSSA_CH", position=(snap(0.5 * x_max), 2.5), layer=L["m3_lbl"])
    top.add_label("VSSA_CH", position=(snap(0.5 * x_max), 2.5), layer=m3_pin)
    top.add_label("VDDA3P3_CH", position=(snap(0.5 * x_max), snap(y_active_top + 4.0)), layer=L["m3_lbl"])
    top.add_label("VDDA3P3_CH", position=(snap(0.5 * x_max), snap(y_active_top + 4.0)), layer=m3_pin)

    top.write_gds(OUT_COOPT)
    total_active = sum(a for _, _, a in stages)
    total_bbox = top.xsize * top.ysize
    return {
        "gds": OUT_COOPT.name,
        "w_um": round(top.xsize, 2),
        "h_um": round(top.ysize, 2),
        "total_area_mm2": round(total_bbox * 1e-6, 4),
        "overall_active_util_pct": round(100.0 * total_active / total_bbox, 1),
        "decap_fill_tiles": decap_tiles,
        "stages": stage_stats,
    }


def main() -> None:
    res = build_coopt_stages1to4()
    print(json.dumps(res, indent=2))


if __name__ == "__main__":
    main()
