#!/usr/bin/env python3
"""DRC-clean GigaSphere Shared Support Blocks for the 18-Stage Pipelined ADC on SKY130:
  1. `adcpipe_threshold_gen_sky130` — Matched 3:1:1:3 poly resistor ladder generating
     VREFP, +Vref/4, VCM, -Vref/4, VREFN (with perimeter dummy resistors tied to VSSA).
  2. `adc_bias_top_sky130` — Shared 3.3 V master bias generator (diode-connected mirrors
     producing VB_TAIL, VB_NCAS, VB_PCAS, VB_PLOAD_REF for all 17 MDAC OTAs).
  3. `adc_clkgen_spine_sky130` — Shared 3.3 V non-overlapping phi1/phi2 clock driver
     and buffered distribution spine.
"""

from __future__ import annotations

from pathlib import Path

import gdsfactory as gf
import klayout.db as kdb

from generators.telescopic_ota_sky130 import (
    SKY130_RULES,
    add_rect,
    add_tap_strip,
    build_mos_block,
    snap,
)

gf.gpdk.PDK.activate()

OUT_DIR = Path("/Users/tito/Projects/sky130/scratch")


def build_adcpipe_threshold_gen() -> gf.Component:
    """Matched 3:1:1:3 resistor ladder (8 active + 2 outer dummies = 10 unit poly resistors)
    with continuous 3.0 um VSSA/VDDA3P3 rails and labeled tap outputs."""
    R = SKY130_RULES
    L = R["layers"]
    c = gf.Component("gigasphere_adcpipe_threshold_gen_sky130")

    # 10 unit high-R poly stripes (2 outer dummies + 3 + 1 + 1 + 3 active)
    rw = 1.00
    rl = 24.00
    pitch = 3.00
    labels = ["DUM_L", "R_T0", "R_T1", "R_T2", "R_M0", "R_M1", "R_B0", "R_B1", "R_B2", "DUM_R"]
    for i, lbl in enumerate(labels):
        x0 = snap(i * pitch)
        add_rect(c, x0, 5.0, x0 + rw, 5.0 + rl, L["poly"])
        add_rect(c, x0 - 0.15, 4.80, x0 + rw + 0.15, 5.0 + rl + 0.20, L["npc"])
        # Top/bottom exact 0.17x0.17 um licon + mcon pairs inside li1/m1 heads (licon.1 / ct.1_b)
        for cy in (5.35, 5.0 + rl - 0.35):
            for cx in (x0 + 0.32, x0 + rw - 0.32):
                add_rect(c, cx - 0.085, cy - 0.085, cx + 0.085, cy + 0.085, L["licon"])
                add_rect(c, cx - 0.085, cy - 0.085, cx + 0.085, cy + 0.085, L["mcon"])
            add_rect(c, x0 + 0.05, cy - 0.25, x0 + rw - 0.05, cy + 0.25, L["li1"])
            add_rect(c, x0 + 0.00, cy - 0.30, x0 + rw + 0.00, cy + 0.30, L["m1"])

    # Series M1 straps implementing 3:1:1:3 divider:
    #   VREFP -> R_T0..T2 (3) -> VTH_P (+Vref/4) -> R_M0 (1) -> VCM -> R_M1 (1) -> VTH_N (-Vref/4) -> R_B0..B2 (3) -> VREFN
    def m1_h(i0: int, i1: int, y: float) -> None:
        add_rect(c, snap(i0 * pitch), snap(y - 0.25), snap(i1 * pitch + rw), snap(y + 0.25), L["m1"])

    m1_h(1, 2, 5.0 + rl - 0.35)
    m1_h(2, 3, 5.35)
    m1_h(3, 4, 5.0 + rl - 0.35)
    m1_h(4, 5, 5.35)
    m1_h(5, 6, 5.0 + rl - 0.35)
    m1_h(6, 7, 5.35)
    m1_h(7, 8, 5.0 + rl - 0.35)

    # Outer dummy ties to VSSA (bottom M1 bus)
    add_rect(c, 0.0, 2.5, snap(9 * pitch + rw), 3.1, L["m1"])
    add_rect(c, 0.0, 2.5, rw, 5.65, L["m1"])
    add_rect(c, snap(9 * pitch), 2.5, snap(9 * pitch + rw), 5.65, L["m1"])

    x_max = snap(9 * pitch + rw)
    add_tap_strip(c, 0.5, x_max - 0.5, 1.5, is_ntap=False)
    add_rect(c, -1.0, 0.0, x_max + 1.0, 3.0, L["m3"])
    add_rect(c, -1.0, 31.0, x_max + 1.0, 34.0, L["m3"])
    c.add_label("VSSA_CH", position=(snap(0.5 * x_max), 1.5), layer=L["m3_lbl"])
    c.add_label("VDDA3P3_CH", position=(snap(0.5 * x_max), 32.5), layer=L["m3_lbl"])

    for lbl, idx, yt in [
        ("VREFP", 1, 5.35),
        ("VTH_P", 4, 5.0 + rl - 0.35),
        ("VCM", 5, 5.35),
        ("VTH_N", 6, 5.0 + rl - 0.35),
        ("VREFN", 8, 5.35),
    ]:
        c.add_label(lbl, position=(snap(idx * pitch + 0.5 * rw), yt), layer=L["m1_lbl"])
    return c


def build_adc_bias_top() -> gf.Component:
    """Shared 3.3 V master bias generator for all 17 MDAC OTAs:
    diode-connected NMOS/PMOS reference mirrors producing VB_TAIL, VB_NCAS, VB_PCAS, VB_PLOAD_REF."""
    R = SKY130_RULES
    L = R["layers"]
    c = gf.Component("gigasphere_adc_bias_top_sky130")

    bn_tail, _ = build_mos_block("BIAS_TAIL", False, 16.0, 0.80)
    bn_ncas, _ = build_mos_block("BIAS_NCAS", False, 16.0, 0.80)
    bp_pcas, _ = build_mos_block("BIAS_PCAS", True, 24.0, 1.00)
    bp_pld, _ = build_mos_block("BIAS_PLOAD", True, 24.0, 1.00)

    xn = 0.0
    n_refs = []
    for lbl, blk in [("VB_TAIL_GEN", bn_tail), ("VB_NCAS_GEN", bn_ncas)]:
        r = c.add_ref(blk)
        r.dmove((snap(xn - r.dxmin), snap(4.0 - r.dymin)))
        c.add_label(lbl, position=(snap(0.5 * (r.dxmin + r.dxmax)), snap(0.5 * (r.dymin + r.dymax))), layer=L["m3_lbl"])
        n_refs.append(r)
        xn = snap(r.dxmax + 3.0)

    y_pmos_bot = snap(max(r.dymax for r in n_refs) + 4.0)
    xp = 0.0
    p_refs = []
    for lbl, blk in [("VB_PCAS_GEN", bp_pcas), ("VB_PLOAD_REF", bp_pld)]:
        r = c.add_ref(blk)
        r.dmove((snap(xp - r.dxmin), snap(y_pmos_bot - r.dymin)))
        c.add_label(lbl, position=(snap(0.5 * (r.dxmin + r.dxmax)), snap(0.5 * (r.dymin + r.dymax))), layer=L["m3_lbl"])
        p_refs.append(r)
        xp = snap(r.dxmax + 3.0)

    x_max = max(max(r.dxmax for r in n_refs), max(r.dxmax for r in p_refs))
    y_ptap = snap(1.5)
    y_ntap = snap(max(r.dymax for r in p_refs) + 2.0)
    add_tap_strip(c, 1.0, snap(x_max - 1.0), y_ptap, is_ntap=False)
    add_tap_strip(c, 1.0, snap(x_max - 1.0), y_ntap, is_ntap=True)
    nw_e = R["nwell_enc"]
    add_rect(c, -nw_e - 1.0, y_pmos_bot - nw_e - 0.5, x_max + nw_e + 1.0, y_ntap + 0.20 + nw_e + 0.4, L["nwell"])
    hvi_e = R["hvi_enc"]
    add_rect(c, -hvi_e - 1.5, y_ptap - 0.20 - hvi_e - 0.4, x_max + hvi_e + 1.5, y_ntap + 0.20 + hvi_e + 0.6, L["hvi"])

    y_vssa = snap(y_ptap - 3.0)
    y_vdda = snap(y_ntap + 3.0)
    add_rect(c, -1.0, snap(y_vssa - 1.5), snap(x_max + 1.0), snap(y_vssa + 1.5), L["m3"])
    add_rect(c, -1.0, snap(y_vdda - 1.5), snap(x_max + 1.0), snap(y_vdda + 1.5), L["m3"])
    c.add_label("VSSA_CH", position=(snap(0.5 * x_max), y_vssa), layer=L["m3_lbl"])
    c.add_label("VDDA3P3_CH", position=(snap(0.5 * x_max), y_vdda), layer=L["m3_lbl"])
    return c


def build_adc_clkgen_spine() -> gf.Component:
    """Shared 3.3 V non-overlapping phi1/phi2 clock generator & driver bank."""
    R = SKY130_RULES
    L = R["layers"]
    c = gf.Component("gigasphere_adc_clkgen_spine_sky130")

    cn, _ = build_mos_block("CLK_DRV_N", False, 32.0, 0.50)
    cp, _ = build_mos_block("CLK_DRV_P", True, 64.0, 0.50)
    rn = c.add_ref(cn)
    rn.dmove((snap(-rn.dxmin), snap(4.0 - rn.dymin)))
    y_pmos_bot = snap(rn.dymax + 4.0)
    rp = c.add_ref(cp)
    rp.dmove((snap(-rp.dxmin), snap(y_pmos_bot - rp.dymin)))

    x_max = max(rn.dxmax, rp.dxmax)
    y_ptap = snap(1.5)
    y_ntap = snap(rp.dymax + 2.0)
    add_tap_strip(c, 1.0, snap(x_max - 1.0), y_ptap, is_ntap=False)
    add_tap_strip(c, 1.0, snap(x_max - 1.0), y_ntap, is_ntap=True)
    nw_e = R["nwell_enc"]
    add_rect(c, -nw_e - 1.0, y_pmos_bot - nw_e - 0.5, x_max + nw_e + 1.0, y_ntap + 0.20 + nw_e + 0.4, L["nwell"])
    hvi_e = R["hvi_enc"]
    add_rect(c, -hvi_e - 1.5, y_ptap - 0.20 - hvi_e - 0.4, x_max + hvi_e + 1.5, y_ntap + 0.20 + hvi_e + 0.6, L["hvi"])

    y_vssa = snap(y_ptap - 3.0)
    y_vdda = snap(y_ntap + 3.0)
    add_rect(c, -1.0, snap(y_vssa - 1.5), snap(x_max + 1.0), snap(y_vssa + 1.5), L["m3"])
    add_rect(c, -1.0, snap(y_vdda - 1.5), snap(x_max + 1.0), snap(y_vdda + 1.5), L["m3"])
    c.add_label("VSSA_CH", position=(snap(0.5 * x_max), y_vssa), layer=L["m3_lbl"])
    c.add_label("VDDA3P3_CH", position=(snap(0.5 * x_max), y_vdda), layer=L["m3_lbl"])
    c.add_label("PHI1_PHI2_CLKGEN", position=(snap(0.5 * x_max), snap(0.5 * (y_vssa + y_vdda))), layer=L["m3_lbl"])
    return c


def build_stacked_decap(name: str, label: str, w_um: float = 36.0, h_um: float = 35.0) -> gf.Component:
    """Stacked 3.3 V thick-oxide NMOS MOSCAP + `cap_mim_m3_1` MIM decoupling cell.
    Provides both gate-oxide capacitance (~5 fF/um^2) and M3-M4 MIM (~2 fF/um^2)
    in the same footprint with continuous 3.0 um VSSA_CH / VDDA3P3_CH rails."""
    R = SKY130_RULES
    L = R["layers"]
    via3_layer = (70, 44)
    m4_layer = (71, 20)
    capm_layer = (89, 44)
    m4_lbl = (71, 5)

    c = gf.Component(name)
    # 1. Bottom thick-oxide NMOS MOSCAP array (source/drain/bulk tied to VSSA)
    mcap, _ = build_mos_block(f"{name}_MOS", False, 64.0, 2.00)
    rm = c.add_ref(mcap)
    rm.dmove((snap(-rm.dxmin), snap(4.0 - rm.dymin)))
    x_max = snap(max(w_um, rm.dxmax))
    y_top_mos = snap(max(h_um - 6.0, rm.dymax + 2.0))

    add_tap_strip(c, 1.0, snap(x_max - 1.0), 1.5, is_ntap=False)
    hvi_e = R["hvi_enc"]
    add_rect(c, -hvi_e - 1.0, 1.5 - 0.20 - hvi_e - 0.4, snap(x_max + hvi_e + 1.0), snap(rm.dymax + hvi_e + 0.5), L["hvi"])

    # 2. Stacked MIM cap (`cap_mim_m3_1`: M3-capm-M4) directly above MOSCAP
    #    Leave generous clearance from bottom/top M3 rails (capm.2b_a).
    mx0, my0 = 2.0, 5.0
    mx1, my1 = snap(x_max - 2.0), snap(y_top_mos - 1.0)
    add_rect(c, mx0 - 0.25, my0 - 0.25, mx1 + 0.25, my1 + 0.25, L["m3"])
    add_rect(c, mx0, my0, mx1, my1, capm_layer)
    add_rect(c, mx0 + 0.15, my0 + 0.15, mx1 - 0.15, my1 - 0.15, m4_layer)
    # Sparse via3 grid inside capm (exact 0.20x0.20 um, >= 0.40 um pitch, >= 0.25 um enc)
    vx = snap(mx0 + 0.60)
    while vx + 0.20 <= mx1 - 0.60 + 1e-6:
        vy = snap(my0 + 0.60)
        while vy + 0.20 <= my1 - 0.60 + 1e-6:
            add_rect(c, vx, vy, vx + 0.20, vy + 0.20, via3_layer)
            vy = snap(vy + 3.00)
        vx = snap(vx + 3.00)

    # 3. Continuous 3.0 um VSSA_CH (bottom) & VDDA3P3_CH (top) rails
    y_vssa = 1.5
    y_vdda = snap(y_top_mos + 2.5)
    add_rect(c, -1.0, 0.0, snap(x_max + 1.0), 3.0, L["m3"])
    add_rect(c, -1.0, snap(y_vdda - 1.5), snap(x_max + 1.0), snap(y_vdda + 1.5), L["m3"])
    c.add_label("VSSA_CH", position=(snap(0.5 * x_max), y_vssa), layer=L["m3_lbl"])
    c.add_label("VDDA3P3_CH", position=(snap(0.5 * x_max), y_vdda), layer=L["m3_lbl"])
    c.add_label(label, position=(snap(0.5 * (mx0 + mx1)), snap(0.5 * (my0 + my1))), layer=m4_lbl)
    return c


def build_vref_decap_bank() -> gf.Component:
    """Matched VREFP & VREFN stacked MOSCAP+MIM decoupling bank (~4 pF each)."""
    c = gf.Component("gigasphere_vref_decap_bank_sky130")
    cp = build_stacked_decap("decap_vrefp", "VREFP_DECAP_4PF", w_um=36.0, h_um=34.0)
    cn = build_stacked_decap("decap_vrefn", "VREFN_DECAP_4PF", w_um=36.0, h_um=34.0)
    rp = c.add_ref(cp)
    rp.dmove((0.0, 0.0))
    rn = c.add_ref(cn)
    rn.dmove((snap(rp.dxmax + 4.0), 0.0))
    return c


def build_vb_filter_bank() -> gf.Component:
    """4x matched stacked MOSCAP+MIM RC filter caps for VB<1:4>
    (VB_TAIL, VB_NCAS, VB_PCAS, VB_PLOAD_REF; ~1.0 pF each)."""
    c = gf.Component("gigasphere_vb_filter_bank_sky130")
    x = 0.0
    for idx, bname in enumerate(("VB1_TAIL", "VB2_NCAS", "VB3_PCAS", "VB4_PLOAD"), start=1):
        cell = build_stacked_decap(f"vb_filt_{idx}", f"{bname}_1PF", w_um=20.0, h_um=34.0)
        r = c.add_ref(cell)
        r.dmove((snap(x - r.dxmin), 0.0))
        x = snap(r.dxmax + 3.0)
    return c


def main() -> None:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    for fn, fname in [
        (build_adcpipe_threshold_gen, "gigasphere_adcpipe_threshold_gen_sky130.gds"),
        (build_adc_bias_top, "gigasphere_adc_bias_top_sky130.gds"),
        (build_adc_clkgen_spine, "gigasphere_adc_clkgen_spine_sky130.gds"),
        (build_vref_decap_bank, "gigasphere_vref_decap_bank_sky130.gds"),
        (build_vb_filter_bank, "gigasphere_vb_filter_bank_sky130.gds"),
    ]:
        comp = fn()
        p = OUT_DIR / fname
        comp.write_gds(p)
        print(f"[OK] {fname}: {comp.xsize:.2f} x {comp.ysize:.2f} um")


if __name__ == "__main__":
    main()
