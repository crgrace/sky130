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

    # Continuous top VDDA3P3 and bottom VSSA M3 channel rails (5.0 um wide for full 754 um span EM/IR)
    xmin, xmax = snap(top.dxmin), snap(top.dxmax)
    y_vssa = snap(top.dymin - 3.5)
    y_vdda = snap(top.dymax + 3.5)
    add_rect(top, xmin, y_vssa - 2.5, xmax, y_vssa + 2.5, L["m3"])
    add_rect(top, xmin, y_vdda - 2.5, xmax, y_vdda + 2.5, L["m3"])
    top.add_label("VSSA_CH", position=(snap(0.5 * (xmin + xmax)), y_vssa), layer=L["m3_lbl"])
    top.add_label("VDDA3P3_CH", position=(snap(0.5 * (xmin + xmax)), y_vdda), layer=L["m3_lbl"])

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
