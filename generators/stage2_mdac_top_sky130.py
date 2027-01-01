#!/usr/bin/env python3
"""DRC-clean, short-free GigaSphere Stage-2 1.5-Bit MDAC Channel Slice (`stage_cal_2`, Tier B)
on SkyWater 130nm (`sky130A`), faithfully matching the GigaSphere datasheet & schematic:

Differences from Stage 1 (`stage_cal_1`, Tier A):
  - Tier B `3.3 V` Telescopic OTA: 0.5x scaled widths/current (~325 uA vs ~650 uA)
  - 0.5x scaled 19:20 MIM cap array (`capm_w = 2.25 um` -> ~10.1 fF/unit):
      20 C_F (~202 fF) + 19 C_S (~192 fF) + 1 top-right corner dummy + full perimeter VSSA dummy ring
  - 3.3 V TGATE-only switch bank (NO 11T bootstrap switch, NO 1.5 pF C_boot, NO SW_MCAL):
      7x2 = 14 TGATEs (SW_REFP, SW_REFN, SW_VCM [force_cm cal], SW_FB, SW_PHI1E, SW_CAL_REFP, SW_CAL_REFN)
      scaled 0.5x (W_n = 8 um, W_p = 16 um, L = 0.50 um)
  - Reuses `adcpipe_stage_cmfb` and `subadc_1p5b` (alternating clock: samples phi2, holds phi1)
  - Same anti-short M3/via3/M4 top-level architecture as Stage 1 (flush 3.0 um VDDA3P3_CH / VSSA_CH)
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
from generators.mdac_mim_cap_array_sky130 import SKY130_MIM_RULES, build_diff_stage1_mim_array
from generators.sc_cmfb_sky130 import build_adcpipe_stage_cmfb
from generators.subadc_1p5b_sky130 import build_subadc_1p5b

gf.gpdk.PDK.activate()

DEFAULT_OUT = Path("/Users/tito/Projects/sky130/scratch/gigasphere_stage2_mdac_top_sky130.gds")


def build_tierB_ota_strip(sizing_json: Path = DEFAULT_SIZING) -> gf.Component:
    """Compact 0.5x-scaled Tier-B 3.3 V Telescopic Cascode OTA strip (~325 uA, symmetric x=0)."""
    data = json.loads(sizing_json.read_text(encoding="utf-8"))
    devs = data["devices"]
    R = dict(SKY130_RULES)
    R["max_nf_per_row"] = 32
    L = R["layers"]

    top = gf.Component("tierB_telescopic_ota_strip_sky130")

    # Scale widths by 0.5x relative to Tier A (min 2 fingers handled by build_mos_block)
    def half_w(name: str, div: float = 2.0) -> float:
        return max(4.0, snap(devs[name]["w_actual_um"] / div))

    m9_c, _ = build_mos_block("TB_M9", False, half_w("M9", 2.0), devs["M9"]["l_eff_um"], R)
    m1_c, _ = build_mos_block("TB_M12h", False, half_w("M1_2", 4.0), devs["M1_2"]["l_eff_um"], R)
    m3_c, _ = build_mos_block("TB_M34", False, half_w("M3_4", 2.0), devs["M3_4"]["l_eff_um"], R)
    m5_c, _ = build_mos_block("TB_M56", True, half_w("M5_6", 2.0), devs["M5_6"]["l_eff_um"], R)
    m7_c, _ = build_mos_block("TB_M78", True, half_w("M7_8", 2.0), devs["M7_8"]["l_eff_um"], R)

    # Lower NMOS strip
    xn = 0.0
    nmos_refs = []
    for lbl, blk in [
        ("M9", m9_c), ("M1A", m1_c), ("M2A", m1_c), ("M2B", m1_c), ("M1B", m1_c), ("M3", m3_c), ("M4", m3_c)
    ]:
        r = top.add_ref(blk)
        r.dmove((snap(xn - r.dxmin), snap(4.0 - r.dymin)))
        top.add_label(lbl, position=(snap(0.5 * (r.dxmin + r.dxmax)), snap(0.5 * (r.dymin + r.dymax))), layer=L["m3_lbl"])
        nmos_refs.append(r)
        xn = snap(r.dxmax + 2.2)

    y_nmos_top = max(r.dymax for r in nmos_refs)
    y_pmos_bot = snap(y_nmos_top + 4.0)

    # Upper PMOS strip
    xp = 0.0
    pmos_refs = []
    for lbl, blk in [("M5", m5_c), ("M6", m5_c), ("M7", m7_c), ("M8", m7_c)]:
        r = top.add_ref(blk)
        r.dmove((snap(xp - r.dxmin), snap(y_pmos_bot - r.dymin)))
        top.add_label(lbl, position=(snap(0.5 * (r.dxmin + r.dxmax)), snap(0.5 * (r.dymin + r.dymax))), layer=L["m3_lbl"])
        pmos_refs.append(r)
        xp = snap(r.dxmax + 2.2)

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

    # Horizontal M3 VSSA (bottom) and VDDA3P3 (top) rails (3.0 um EM/IR-safe)
    y_vssa = snap(y_ptap - 3.0)
    y_vdda = snap(y_ntap + 3.0)
    add_rect(top, -1.0, snap(y_vssa - 1.5), snap(x_max + 1.0), snap(y_vssa + 1.5), L["m3"])
    add_rect(top, -1.0, snap(y_vdda - 1.5), snap(x_max + 1.0), snap(y_vdda + 1.5), L["m3"])
    top.add_label("VSSA", position=(snap(0.5 * x_max), y_vssa), layer=L["m3_lbl"])
    top.add_label("VDDA3P3", position=(snap(0.5 * x_max), y_vdda), layer=L["m3_lbl"])

    return top


def build_stage2_mim_array() -> gf.Component:
    """0.5x-scaled 19:20 Differential MIM Cap Array (190 fF C_S / 200 fF C_F per side)."""
    R2 = dict(SKY130_MIM_RULES)
    R2["capm_w"] = 2.25       # 2.25 x 2.25 = 5.06 um^2 -> ~10.1 fF/unit (20 F ~202 fF, 19 S ~192 fF)
    R2["unit_pitch"] = 4.35   # extra margin over capm.2b_a (via3/m3 post clearance to capm)
    R2["m3_enc"] = 0.25
    return build_diff_stage1_mim_array(R2)


def build_stage2_switch_bank() -> gf.Component:
    """Stage-2 3.3 V TGATE-only switch bank (NO bootstrap switch, NO C_boot, NO SW_MCAL):
    7x2 = 14 TGATEs (REFP, REFN, VCM [force_cm cal], FB, PHI1E, CAL_REFP, CAL_REFN),
    0.5x scaled (W_n = 8 um, W_p = 16 um, L = 0.50 um)."""
    R = SKY130_RULES
    L = R["layers"]
    top = gf.Component("gigasphere_stage2_switch_bank_sky130")

    tg_n, _ = build_mos_block("STG2_TG_N", False, 56.0, 0.50)   # 7 * 8 um
    tg_p, _ = build_mos_block("STG2_TG_P", True, 112.0, 0.50)   # 7 * 16 um

    rn = top.add_ref(tg_n)
    rn.dmove((snap(-rn.dxmin), snap(4.0 - rn.dymin)))
    top.add_label("TGATE_N_7X2_STG2", position=(snap(0.5 * (rn.dxmin + rn.dxmax)), snap(0.5 * (rn.dymin + rn.dymax))), layer=L["m3_lbl"])

    y_pmos_bot = snap(rn.dymax + 4.0)
    rp = top.add_ref(tg_p)
    rp.dmove((snap(-rp.dxmin), snap(y_pmos_bot - rp.dymin)))
    top.add_label("TGATE_P_7X2_STG2", position=(snap(0.5 * (rp.dxmin + rp.dxmax)), snap(0.5 * (rp.dymin + rp.dymax))), layer=L["m3_lbl"])

    x_max = max(rn.dxmax, rp.dxmax)
    y_ptap = snap(1.5)
    y_ntap = snap(rp.dymax + 2.0)
    add_tap_strip(top, 1.0, snap(x_max - 1.0), y_ptap, is_ntap=False)
    add_tap_strip(top, 1.0, snap(x_max - 1.0), y_ntap, is_ntap=True)

    nw_e = R["nwell_enc"]
    add_rect(top, -nw_e - 1.0, y_pmos_bot - nw_e - 0.5, x_max + nw_e + 1.0, y_ntap + 0.20 + nw_e + 0.4, L["nwell"])
    hvi_e = R["hvi_enc"]
    add_rect(top, -hvi_e - 1.5, y_ptap - 0.20 - hvi_e - 0.4, x_max + hvi_e + 1.5, y_ntap + 0.20 + hvi_e + 0.6, L["hvi"])

    # Horizontal M3 VSSA (bottom) and VDDA3P3 (top) rails (3.0 um EM/IR-safe)
    y_vssa = snap(y_ptap - 3.0)
    y_vdda = snap(y_ntap + 3.0)
    add_rect(top, -1.0, snap(y_vssa - 1.5), snap(x_max + 1.0), snap(y_vssa + 1.5), L["m3"])
    add_rect(top, -1.0, snap(y_vdda - 1.5), snap(x_max + 1.0), snap(y_vdda + 1.5), L["m3"])
    top.add_label("VSSA", position=(snap(0.5 * x_max), y_vssa), layer=L["m3_lbl"])
    top.add_label("VDDA3P3", position=(snap(0.5 * x_max), y_vdda), layer=L["m3_lbl"])

    return top


def build_stage2_mdac_top() -> gf.Component:
    """Assemble full GigaSphere Stage-2 1.5-Bit MDAC slice (`stage_cal_2`, Tier B)."""
    L = SKY130_RULES["layers"]
    via3_layer = (70, 44)
    m4_layer = (71, 20)
    m3_pin = (70, 16)
    m4_pin = (71, 16)
    m4_lbl = (71, 5)

    top = gf.Component("gigasphere_stage2_mdac_top_sky130")

    ota_b = build_tierB_ota_strip()
    cmfb = build_adcpipe_stage_cmfb()
    mim_b = build_stage2_mim_array()
    sw_b = build_stage2_switch_bank()
    subadc = build_subadc_1p5b()

    # Strict monotonic 3-domain X-partitioning: Quiet Analog -> Switching -> Comparators/Digital
    blocks = [
        ("STAGE2_TIERB_OTA", ota_b),
        ("STAGE2_SC_CMFB", cmfb),
        ("STAGE2_MIM_190_200FF", mim_b),
        ("STAGE2_SWITCHES_TGATE", sw_b),
        ("STAGE2_SUBADC_1P5B", subadc),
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

    def add_via3_array(cx: float, cy: float, nx: int = 2, ny: int = 2, pitch: float = 0.44) -> None:
        w = 0.20
        x0 = cx - 0.5 * (nx - 1) * pitch
        y0 = cy - 0.5 * (ny - 1) * pitch
        for ix in range(nx):
            for iy in range(ny):
                vx = snap(x0 + ix * pitch)
                vy = snap(y0 + iy * pitch)
                add_rect(top, vx - 0.5 * w, vy - 0.5 * w, vx + 0.5 * w, vy + 0.5 * w, via3_layer)
        pad_x = snap(0.5 * (nx - 1) * pitch + 0.5 * w + 0.12)
        pad_y = snap(0.5 * (ny - 1) * pitch + 0.5 * w + 0.12)
        add_rect(top, snap(cx - pad_x), snap(cy - pad_y), snap(cx + pad_x), snap(cy + pad_y), L["m3"])
        add_rect(top, snap(cx - pad_x), snap(cy - pad_y), snap(cx + pad_x), snap(cy + pad_y), m4_layer)

    def add_m3_strap_v(x_center: float, y0: float, y1: float, width: float = 3.0) -> None:
        ylo, yhi = (y0, y1) if y0 < y1 else (y1, y0)
        add_rect(top, snap(x_center - 0.5 * width), snap(ylo), snap(x_center + 0.5 * width), snap(yhi), L["m3"])

    def add_m4_h(x0: float, x1: float, cy: float, width: float = 0.44) -> None:
        xlo, xhi = (x0, x1) if x0 < x1 else (x1, x0)
        add_rect(top, snap(xlo), snap(cy - 0.5 * width), snap(xhi), snap(cy + 0.5 * width), m4_layer)

    xmin, xmax = snap(top.dxmin), snap(top.dxmax)
    blk_ymin, blk_ymax = snap(top.dymin), snap(top.dymax)

    # Flush 3.0 um VDDA3P3_CH / VSSA_CH M3 rails along top/bottom of Stage-2 slice
    y_vssa = snap(blk_ymin + 1.5)
    y_vdda = snap(blk_ymax - 1.5)
    add_rect(top, xmin, snap(y_vssa - 1.5), xmax, snap(y_vssa + 1.5), L["m3"])
    add_rect(top, xmin, snap(y_vdda - 1.5), xmax, snap(y_vdda + 1.5), L["m3"])
    top.add_label("VSSA_CH", position=(snap(0.5 * (xmin + xmax)), y_vssa), layer=L["m3_lbl"])
    top.add_label("VSSA_CH", position=(snap(0.5 * (xmin + xmax)), y_vssa), layer=m3_pin)
    top.add_label("VDDA3P3_CH", position=(snap(0.5 * (xmin + xmax)), y_vdda), layer=L["m3_lbl"])
    top.add_label("VDDA3P3_CH", position=(snap(0.5 * (xmin + xmax)), y_vdda), layer=m3_pin)

    # Redundant 3.0 um vertical M3 straps from each sub-block's rails into VDDA3P3_CH / VSSA_CH
    ref_map = {n: r for n, r in refs}
    for bname, blk_ref in refs:
        if "MIM" in bname:
            # Tie both halves of the 19:20 MIM array outer VSSA dummy M4 ring down to VSSA_CH
            # Land strictly at outer corner (inset 0.35 um, well clear of capm.2b_a)
            y_ring_bot = snap(blk_ref.dymin + 0.35)
            for mx in (snap(blk_ref.dxmin + 0.35), snap(blk_ref.dxmax - 0.35)):
                add_via3_array(mx, y_ring_bot, nx=1, ny=1)
                add_m3_strap_v(mx, y_vssa, y_ring_bot + 0.20, 1.5)
        else:
            xl = snap(blk_ref.dxmin + 2.0)
            xr = snap(blk_ref.dxmax - 2.0)
            add_m3_strap_v(xl, y_vssa, snap(blk_ref.dymin + 1.5), 3.0)
            add_m3_strap_v(xr, y_vssa, snap(blk_ref.dymin + 1.5), 3.0)
            add_m3_strap_v(xl, snap(blk_ref.dymax - 1.5), y_vdda, 3.0)
            add_m3_strap_v(xr, snap(blk_ref.dymax - 1.5), y_vdda, 3.0)

    # Dedicated non-crossing upper M4 differential output corridor (OUTN / OUTP)
    # and lower M4 shielded summing-node corridor (INP / INN + VSSA shield)
    y_outn = snap(blk_ymax + 1.1)
    y_outp = snap(blk_ymax + 2.3)
    x_ota_r = ref_map["STAGE2_TIERB_OTA"].dxmax
    x_sub_l = ref_map["STAGE2_SUBADC_1P5B"].dxmin
    add_m4_h(snap(x_ota_r - 5.0), snap(x_sub_l + 5.0), y_outn, 0.44)
    add_m4_h(snap(x_ota_r - 5.0), snap(x_sub_l + 5.0), y_outp, 0.44)
    top.add_label("OUTN", position=(snap(0.5 * (x_ota_r + x_sub_l)), y_outn), layer=m4_lbl)
    top.add_label("OUTN", position=(snap(0.5 * (x_ota_r + x_sub_l)), y_outn), layer=m4_pin)
    top.add_label("OUTP", position=(snap(0.5 * (x_ota_r + x_sub_l)), y_outp), layer=m4_lbl)
    top.add_label("OUTP", position=(snap(0.5 * (x_ota_r + x_sub_l)), y_outp), layer=m4_pin)

    y_sh_bot = snap(blk_ymin - 3.2)
    y_inp = snap(blk_ymin - 2.1)
    y_inn = snap(blk_ymin - 0.9)
    x_mim_r = ref_map["STAGE2_MIM_190_200FF"].dxmax
    add_m4_h(snap(x_ota_r - 8.0), snap(x_mim_r + 8.0), y_sh_bot, 0.36)
    add_m4_h(snap(x_ota_r - 5.0), snap(x_mim_r + 5.0), y_inp, 0.44)
    add_m4_h(snap(x_ota_r - 5.0), snap(x_mim_r + 5.0), y_inn, 0.44)
    top.add_label("INP", position=(snap(0.5 * (x_ota_r + x_mim_r)), y_inp), layer=m4_lbl)
    top.add_label("INP", position=(snap(0.5 * (x_ota_r + x_mim_r)), y_inp), layer=m4_pin)
    top.add_label("INN", position=(snap(0.5 * (x_ota_r + x_mim_r)), y_inn), layer=m4_lbl)
    top.add_label("INN", position=(snap(0.5 * (x_ota_r + x_mim_r)), y_inn), layer=m4_pin)

    # Tie VSSA shield end to VSSA_CH outside INP/INN span
    sx = snap(x_ota_r - 8.0)
    add_rect(top, snap(sx - 0.20), snap(y_sh_bot - 0.18), snap(sx + 0.20), y_vssa, m4_layer)
    add_via3_array(sx, y_vssa, nx=1, ny=1)

    return top


def main() -> None:
    c = build_stage2_mdac_top()
    DEFAULT_OUT.parent.mkdir(parents=True, exist_ok=True)
    c.write_gds(DEFAULT_OUT)

    layout = kdb.Layout()
    layout.read(str(DEFAULT_OUT))
    top = layout.top_cell()
    bbox = top.dbbox()
    print(
        f"[OK] Generated Full Stage-2 1.5-Bit MDAC Channel Slice (Tier B): {DEFAULT_OUT}\n"
        f"     Top cell : {top.name}\n"
        f"     Size     : {bbox.width():.2f} um (X) x {bbox.height():.2f} um (Y)\n"
        f"     Layers   : {len(layout.layer_indices())}"
    )


if __name__ == "__main__":
    main()
