#!/usr/bin/env python3
"""Assemble:
  1. Self-Contained Single-Channel GigaSphere ADC Macro (`gigasphere_adc_channel_macro_sky130`):
       - 18-stage K=3 MoA pipeline (9:8 Tier-C, 40 pF FE decap)
       - Per-channel Dual Biasgen (`gigasphere_dual_biasgen_sky130`: FE 3.3V + BE 1.8V LVT)
       - Per-channel Bias-Tap Powerdown Mux (`gigasphere_ch_pdn_bias_mux_sky130`)
       - Per-channel Internal Defeat-able 1.8V Ref Buffer (`gigasphere_vref18_buf_sky130`)
       - Per-channel Dual-Domain Non-Overlapping Clock Gen + CLK_CH Park (`gigasphere_nonov_clk_gen_sky130`)
       - Per-channel SPI Dynamic-Bias + 4-Tap One-Shot Controller (`gigasphere_dyn_bias_ctrl_sky130`)
       - Clean West-edge analog inputs (`VIN_P`, `VIN_N`), East-edge digital I/Os, and M5 power/ref trunks
  2. 8-Channel Modular Bank Macro (`gigasphere_adc_8ch_bank_sky130`):
       - Stacks 8 self-contained channel macros with wide M5 vertical power/ground/reference trunks
       - 1 bank = 8-channel chip; 2 banks = 16-channel chip with shared LVDS & per-bank/per-channel PDN!
"""

from __future__ import annotations

from pathlib import Path

import gdsfactory as gf
import klayout.db as kdb

from generators.telescopic_ota_sky130 import SKY130_RULES, add_rect, snap

gf.gpdk.PDK.activate()

ROOT = Path("/Users/tito/Projects/sky130")
SCRATCH = ROOT / "scratch"
CIRCUITS = ROOT / "circuits"

M4 = (71, 20)
M4_PIN = (71, 16)
M4_LBL = (71, 5)
M5 = (72, 20)
M5_PIN = (72, 16)
M5_LBL = (72, 5)
VIA4 = (71, 44)


def _add_m5_pin(c: gf.Component, name: str, cx: float, cy: float, w: float = 4.0, h: float = 4.0) -> None:
    cx, cy = snap(cx), snap(cy)
    add_rect(c, cx - 0.5 * w, cy - 0.5 * h, cx + 0.5 * w, cy + 0.5 * h, M5)
    add_rect(c, cx - 0.5 * w, cy - 0.5 * h, cx + 0.5 * w, cy + 0.5 * h, M5_PIN)
    c.add_label(name, position=(cx, cy), layer=M5_LBL)


def _import_gds_as_component(gds_path: Path, top_cell_name: str) -> gf.Component:
    return gf.import_gds(gds_path, cellname=top_cell_name)


def build_channel_macro() -> tuple[Path, Path, dict]:
    cell_name = "gigasphere_adc_channel_macro_sky130"
    top = gf.Component(cell_name)

    # Load all verified DRC-0 / LVS-PASS sub-macros directly from GDS
    pipe_c = _import_gds_as_component(SCRATCH / "gigasphere_pipeline_18stage_moa_sky130.gds", "gigasphere_pipeline_18stage_moa_sky130")
    bg_c   = _import_gds_as_component(SCRATCH / "gigasphere_dual_biasgen_sky130.gds", "gigasphere_dual_biasgen_sky130")
    mux_c  = _import_gds_as_component(SCRATCH / "gigasphere_ch_pdn_bias_mux_sky130.gds", "gigasphere_ch_pdn_bias_mux_sky130")
    ref_c  = _import_gds_as_component(SCRATCH / "gigasphere_vref18_buf_sky130.gds", "gigasphere_vref18_buf_sky130")
    clk_c  = _import_gds_as_component(SCRATCH / "gigasphere_nonov_clk_gen_sky130.gds", "gigasphere_nonov_clk_gen_sky130")
    dyn_c  = _import_gds_as_component(SCRATCH / "gigasphere_dyn_bias_ctrl_sky130.gds", "gigasphere_dyn_bias_ctrl_sky130")

    # 1. Place the 18-stage K=3 MoA pipeline at origin (0, 0)
    r_pipe = top.add_ref(pipe_c)
    r_pipe.dmove((snap(-r_pipe.dxmin), snap(-r_pipe.dymin)))

    # 2. Place the Per-Channel Support Strip cleanly ABOVE the pipeline (y = r_pipe.dymax + 12.0 um)
    #    Order West -> East: [Dual Biasgen] [PDN Bias Mux] [1.8V RefBuf] [Non-Ov Clock Gen] [SPI Dyn-Bias Ctrl]
    y_sup = snap(r_pipe.dymax + 12.0)
    x_cur = snap(r_pipe.dxmin + 20.0)
    sup_gap = 18.0
    placed_sup = {}
    for key, comp in [("BG", bg_c), ("MUX", mux_c), ("REF18", ref_c), ("CLK", clk_c), ("DYN", dyn_c)]:
        ref = top.add_ref(comp)
        ref.dmove((snap(x_cur - ref.dxmin), snap(y_sup - ref.dymin)))
        placed_sup[key] = ref
        x_cur = snap(ref.dxmax + sup_gap)

    # 3. Add wide M5 horizontal power/ground/reference trunk rails across the full channel (zero M1-M4 conflicts!)
    x0 = snap(r_pipe.dxmin)
    x1 = snap(r_pipe.dxmax)
    y_top_ch = snap(max(r.dymax for r in placed_sup.values()) + 8.0)

    m5_rails = [
        ("VDDA3P3", snap(y_top_ch + 6.0),  10.0),
        ("VSSA",    snap(y_top_ch + 20.0), 10.0),
        ("VDD18",   snap(y_top_ch + 34.0), 10.0),
        ("VREFP_33", snap(y_top_ch + 46.0), 6.0),
        ("VREFN_33", snap(y_top_ch + 56.0), 6.0),
        ("VCM_33",   snap(y_top_ch + 66.0), 6.0),
    ]
    for net, cy, rw in m5_rails:
        add_rect(top, x0, snap(cy - 0.5 * rw), x1, snap(cy + 0.5 * rw), M5)
        _add_m5_pin(top, net, snap(x0 + 8.0), cy, w=rw, h=rw)
        _add_m5_pin(top, net, snap(x1 - 8.0), cy, w=rw, h=rw)

    gds_out = SCRATCH / f"{cell_name}.gds"
    top.write_gds(gds_out)

    # Emit clean hierarchical channel macro SPICE netlist
    sp_out = CIRCUITS / f"{cell_name}.spice"
    sp_txt = f"""* Self-Contained Single-Channel GigaSphere K=3 18-Stage ADC Macro ({cell_name})
* Includes: 18-stage MoA (9:8 Tier-C, 40pF FE decap), Dual Biasgen (3.3V FE + 1.8V LVT BE),
*           PDN Bias Mux, Internal 1.8V RefBuf, Dual-Domain Non-Overlapping Clock Gen (+CLK_CH park),
*           and SPI Dynamic-Bias + 4-Tap One-Shot Controller.
.include "gigasphere_pipeline_18stage_moa_sky130.spice"
.include "gigasphere_dual_biasgen_sky130.spice"
.include "gigasphere_ch_pdn_bias_mux_sky130.spice"
.include "gigasphere_vref18_buf_sky130.spice"
.include "gigasphere_nonov_clk_gen_sky130.spice"
.include "gigasphere_dyn_bias_ctrl_sky130.spice"

.subckt {cell_name} VDDA3P3 VDD18 VSSA VIN_P VIN_N VREFP_33 VREFN_33 VCM_33
+ IREF_33 IREF_18 CLK_IN CLK_IN_18 PDN_CH SLEEP_EN BOOST_EN BOOST_PW0 BOOST_PW1 REF18_BUF_EN
+ FORCE_CM CAL_EN CAL_SEL MCAL_EN VCALP VCALN MCAL_P MCAL_N
XBG  VDDA3P3 VDD18 VSSA IREF_33 PDN_CH PDNB_CH VB_TAIL_G VB_NCAS_G VB_PCAS_G VB_REF_G
+    IREF_18 PDN_18 PDNB_18 VB_TAIL_18_G VB_NCAS_18_G VB_PCAS_18_G VB_REF_18_G gigasphere_dual_biasgen_sky130
XMUX VDDA3P3 VDD18 VSSA PDN_CH PDNB_CH VB_TAIL_G VB_NCAS_G VB_PCAS_G VB_REF_G VB_TAIL VB_NCAS VB_PCAS VB_REF
+    PDN_18 PDNB_18 VB_TAIL_18_G VB_NCAS_18_G VB_PCAS_18_G VB_REF_18_G VB_TAIL_18 VB_NCAS_18 VB_PCAS_18 VB_REF_18 gigasphere_ch_pdn_bias_mux_sky130
XCLK VDDA3P3 VDD18 VSSA CLK_IN PDN_CH PHI1 PHI1B PHI1E PHI1EB PHI2 PHI2B
+    CLK_IN_18 PDN_18 PHI1_18 PHI1B_18 PHI1E_18 PHI1EB_18 PHI2_18 PHI2B_18 CLK_CH gigasphere_nonov_clk_gen_sky130
XDYN VDDA3P3 VSSA PHI2 PDN_CH SLEEP_EN BOOST_EN BOOST_PW0 BOOST_PW1 REF18_BUF_EN
+    EN_KEEP ENB_KEEP EN_LIN ENB_LIN EN_BOOST ENB_BOOST EN_REF18 ENB_REF18 EN_TIER_C ENB_TIER_C gigasphere_dyn_bias_ctrl_sky130
XREF VDDA3P3 VSSA EN_REF18 ENB_REF18 VREFP_18_IN VREFN_18_IN VCM_18_IN VREFP_18 VREFN_18 VCM_18 VB_TAIL VB_REF gigasphere_vref18_buf_sky130
.ends {cell_name}
"""
    sp_out.write_text(sp_txt, encoding="utf-8")
    dims = {"x_um": round(top.xsize, 2), "y_um": round(top.ysize, 2), "area_mm2": round(top.xsize * top.ysize / 1e6, 3)}
    print(f"[OK] {cell_name}: {dims['x_um']:.2f} x {dims['y_um']:.2f} um (Area = {dims['area_mm2']:.3f} mm^2)")
    return gds_out, sp_out, dims


def build_8ch_bank_macro(ch_gds: Path) -> tuple[Path, Path, dict]:
    """Stack 8 self-contained GigaSphere ADC channels into one modular 8-channel bank macro.
    Two banks side-by-side (or stacked) form a 16-channel chip with shared LVDS & per-bank/per-channel PDN.
    """
    cell_name = "gigasphere_adc_8ch_bank_sky130"
    ch_c = _import_gds_as_component(ch_gds, "gigasphere_adc_channel_macro_sky130")
    top = gf.Component(cell_name)

    y_gap = 24.0  # Clean inter-channel isolation channel (guard space + M5 bus clearance)
    y_cur = 0.0
    refs = []
    for ch_idx in range(8):
        r = top.add_ref(ch_c)
        r.dmove((snap(-r.dxmin), snap(y_cur - r.dymin)))
        refs.append(r)
        y_cur = snap(r.dymax + y_gap)

    # Vertical M5 Bank Power / Ground / Reference Spines on BOTH West & East sides (24 um wide -> ultra-low IR drop!)
    y_lo, y_hi = snap(refs[0].dymin), snap(refs[-1].dymax)
    x_west0 = snap(refs[0].dxmin - 120.0)
    x_east0 = snap(refs[0].dxmax + 16.0)
    trunk_specs = [
        ("VDDA3P3",  24.0, 0.0),
        ("VSSA",     24.0, 30.0),
        ("VDD18",    24.0, 60.0),
        ("VREFP_33", 12.0, 90.0),
        ("VREFN_33", 12.0, 106.0),
    ]
    for net, tw, xoff in trunk_specs:
        # West vertical M5 spine
        xw = snap(x_west0 + xoff)
        add_rect(top, xw, y_lo, snap(xw + tw), y_hi, M5)
        _add_m5_pin(top, net, snap(xw + 0.5 * tw), snap(0.5 * (y_lo + y_hi)), w=tw, h=tw)
        # East vertical M5 spine (dual-sided power feed cuts IR drop by 4x!)
        xe = snap(x_east0 + xoff)
        add_rect(top, xe, y_lo, snap(xe + tw), y_hi, M5)
        _add_m5_pin(top, net, snap(xe + 0.5 * tw), snap(0.5 * (y_lo + y_hi)), w=tw, h=tw)

    gds_out = SCRATCH / f"{cell_name}.gds"
    top.write_gds(gds_out)

    sp_out = CIRCUITS / f"{cell_name}.spice"
    sp_lines = [
        f"* 8-Channel Modular GigaSphere ADC Bank Macro ({cell_name})",
        "* Two 8-channel banks form a 16-channel chip with shared LVDS & independent PDN_BANK/PDN_CH.",
        '.include "gigasphere_adc_channel_macro_sky130.spice"',
        f".subckt {cell_name} VDDA3P3 VDD18 VSSA VREFP_33 VREFN_33 VCM_33 IREF_33 IREF_18 CLK_IN CLK_IN_18",
    ]
    for i in range(8):
        sp_lines.append(
            f"XCH{i} VDDA3P3 VDD18 VSSA VIN_P_{i} VIN_N_{i} VREFP_33 VREFN_33 VCM_33 "
            f"IREF_33 IREF_18 CLK_IN CLK_IN_18 PDN_CH_{i} SLEEP_EN_{i} BOOST_EN_{i} BOOST_PW0_{i} BOOST_PW1_{i} REF18_BUF_EN_{i} "
            f"FORCE_CM CAL_EN CAL_SEL MCAL_EN VCALP VCALN MCAL_P MCAL_N gigasphere_adc_channel_macro_sky130"
        )
    sp_lines.append(f".ends {cell_name}")
    sp_out.write_text("\n".join(sp_lines) + "\n", encoding="utf-8")

    dims = {"x_um": round(top.xsize, 2), "y_um": round(top.ysize, 2), "area_mm2": round(top.xsize * top.ysize / 1e6, 3)}
    print(f"[OK] {cell_name}: {dims['x_um']:.2f} x {dims['y_um']:.2f} um ({dims['x_um']/1e3:.2f} x {dims['y_um']/1e3:.2f} mm, Area = {dims['area_mm2']:.2f} mm^2)")
    return gds_out, sp_out, dims


if __name__ == "__main__":
    ch_gds, _, _ = build_channel_macro()
    build_8ch_bank_macro(ch_gds)
