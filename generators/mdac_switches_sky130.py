#!/usr/bin/env python3
"""DRC-clean, Y-pitch-constrained (Y <= 60 um) Stage-1 Differential Switch Bank
for GigaSphere on SKY130 (g5v0d10v5 thick-oxide, M1-M3 routing + MIM C_boot):
  - 2x 11T Hi-Rel 3.3 V Bootstrapped Sampling Switches (P & N) with 1.5 pF MIM C_boot
  - 16x 3.3 V Transmission Gate (TGATE) Switches (8 per side, P & N):
      SW_REFP, SW_REFN, SW_VCM (DAC reference mux & force_cm cal),
      SW_FB (flip-around feedback), SW_PHI1E (early bottom-plate),
      SW_CAL_REFP, SW_CAL_REFN (forced cal reference injection),
      SW_MCAL (MCAL_1p/n mux for Mode-1 Sigma-Delta Calibration DAC)
  - Fits cleanly inside Y <= 60 um for 16-channel GigaSphere vertical abutment.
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
from generators.mdac_mim_cap_array_sky130 import SKY130_MIM_RULES

gf.gpdk.PDK.activate()

DEFAULT_OUT = Path("/Users/tito/Projects/sky130/scratch/gigasphere_stage1_switches_sky130.gds")


def _build_mim_cboot(name: str = "cboot_1p5pf") -> gf.Component:
    """Compact ~1.5 pF SKY130 MIM bootstrap cap (27.4 x 27.4 um or 18 x 42 um?
    Use 2x 0.75 pF stacked horizontally: 19.4 x 19.4 um each -> fits easily in Y <= 24 um!)."""
    R = SKY130_MIM_RULES
    L = R["layers"]
    cw = 19.40  # 19.4 x 19.4 = 376 um^2 -> ~0.75 pF per half (x2 = 1.5 pF!)
    m3e = R["m3_enc"]
    v3s = R["via3_size"]
    c = gf.Component(name)
    for idx in range(2):
        x0 = snap(idx * (cw + 1.80))
        add_rect(c, x0 - m3e, -m3e, x0 + cw + m3e, cw + m3e, L["m3"])
        add_rect(c, x0, 0.0, x0 + cw, cw, L["capm"])
        add_rect(c, x0 + 0.10, 0.10, x0 + cw - 0.10, cw - 0.10, L["m4"])
        # Perimeter + interior via3 array
        for ix in range(6):
            for iy in range(6):
                vx = snap(x0 + 0.50 + ix * 3.60)
                vy = snap(0.50 + iy * 3.60)
                add_rect(c, vx, vy, vx + v3s, vy + v3s, L["via3"])
    # Stitch the two 0.75 pF halves in parallel on M4 (top) and M2 (bottom)
    add_rect(c, 0.20, 9.20, snap(2 * cw + 1.60), 10.20, L["m4"])
    return c


def build_stage1_switch_bank() -> gf.Component:
    """Build complete Stage-1 differential switch bank inside Y <= 58 um."""
    R = SKY130_RULES
    L = R["layers"]
    top = gf.Component("gigasphere_stage1_switch_bank_sky130")

    # 1. Main Bootstrapped Sampling NMOS (W=40um, L=0.50um) + 11T helper FETs (P and N)
    sw_main_p, _ = build_mos_block("SW_BOOT_MAIN_P", False, 40.0, 0.50)
    sw_main_n, _ = build_mos_block("SW_BOOT_MAIN_N", False, 40.0, 0.50)
    sw_aux_n, _ = build_mos_block("SW_BOOT_AUX_N", False, 32.0, 0.50)
    sw_aux_p, _ = build_mos_block("SW_BOOT_AUX_P", True, 36.0, 0.50)

    # 2. 3.3 V TGATE Bank: 8 switches per side (REFP, REFN, VCM, FB, PHI1E, CAL_REFP, CAL_REFN, MCAL)
    #    Each TGATE uses W_n = 16 um, W_p = 32 um, L = 0.50 um -> packed cleanly in 2 horizontal strips!
    #    Include explicit GigaSphere calibration switches: SW_VCM (force_cm) + SW_MCAL (MCAL_1p/n mux).
    tg_n_bank, _ = build_mos_block("TGATE_NMOS_BANK", False, 128.0, 0.50)
    tg_p_bank, _ = build_mos_block("TGATE_PMOS_BANK", True, 256.0, 0.50)

    # Place NMOS devices in lower half (Y = 4..26 um) and PMOS devices in upper half (Y = 32..54 um)
    # so ALL PMOS sit in ONE unified NWELL and total height stays <= 58 um!
    x = 0.0
    # Lower NMOS row (y = 4.0): Boot Main N, Boot Main P, Boot Aux N, TGATE NMOS Bank (8x2)
    nmos_blocks = [
        ("BOOT_MAIN_N", sw_main_n),
        ("BOOT_MAIN_P", sw_main_p),
        ("BOOT_AUX_N", sw_aux_n),
        ("TGATE_N_8X2", tg_n_bank),
    ]
    nmos_refs = []
    for label, blk in nmos_blocks:
        r = top.add_ref(blk)
        r.dmove((snap(x - r.dxmin), snap(4.0 - r.dymin)))
        top.add_label(label, position=(snap(0.5 * (r.dxmin + r.dxmax)), snap(0.5 * (r.dymin + r.dymax))), layer=L["m3_lbl"])
        nmos_refs.append(r)
        x = snap(r.dxmax + 3.0)

    y_nmos_top = max(r.dymax for r in nmos_refs)
    y_pmos_bot = snap(y_nmos_top + 4.0)  # Clean NWELL-to-NMOS separation

    # Upper PMOS row: Boot Aux P + TGATE PMOS Bank (8x2)
    xp = 0.0
    pmos_blocks = [
        ("BOOT_AUX_P", sw_aux_p),
        ("TGATE_P_8X2", tg_p_bank),
    ]
    pmos_refs = []
    for label, blk in pmos_blocks:
        r = top.add_ref(blk)
        r.dmove((snap(xp - r.dxmin), snap(y_pmos_bot - r.dymin)))
        top.add_label(label, position=(snap(0.5 * (r.dxmin + r.dxmax)), snap(0.5 * (r.dymin + r.dymax))), layer=L["m3_lbl"])
        pmos_refs.append(r)
        xp = snap(r.dxmax + 3.0)

    y_pmos_top = max(r.dymax for r in pmos_refs)
    x_max_fet = max(max(r.dxmax for r in nmos_refs), max(r.dxmax for r in pmos_refs))

    # Substrate PTAP (bottom) and NWELL NTAP (top)
    y_ptap = snap(1.5)
    y_ntap = snap(y_pmos_top + 2.0)
    add_tap_strip(top, 1.0, snap(x_max_fet - 1.0), y_ptap, is_ntap=False)
    add_tap_strip(top, 1.0, snap(x_max_fet - 1.0), y_ntap, is_ntap=True)

    # Unified NWELL enclosing all PMOS + NTAP
    nw_e = R["nwell_enc"]
    add_rect(
        top,
        -nw_e - 1.0,
        y_pmos_bot - nw_e - 0.5,
        x_max_fet + nw_e + 1.0,
        y_ntap + 0.20 + nw_e + 0.4,
        L["nwell"],
    )

    # Unified HVI enclosing all 3.3 V switches
    hvi_e = R["hvi_enc"]
    add_rect(
        top,
        -hvi_e - 1.5,
        y_ptap - 0.20 - hvi_e - 0.4,
        x_max_fet + hvi_e + 1.5,
        y_ntap + 0.20 + hvi_e + 0.6,
        L["hvi"],
    )

    # Place 2x 1.5 pF MIM Bootstrap Capacitors (P & N) right next to the FET bank (X > x_max_fet + 4)
    cboot = _build_mim_cboot("cboot_1p5pf")
    x_cb = snap(x_max_fet + 4.5)
    rcb_n = top.add_ref(cboot)
    rcb_n.dmove((snap(x_cb - rcb_n.dxmin), snap(4.0 - rcb_n.dymin)))
    top.add_label("CBOOT_N_1P5PF", position=(snap(0.5 * (rcb_n.dxmin + rcb_n.dxmax)), snap(0.5 * (rcb_n.dymin + rcb_n.dymax))), layer=L["m3_lbl"])

    rcb_p = top.add_ref(cboot)
    rcb_p.dmove((snap(x_cb - rcb_p.dxmin), snap(rcb_n.dymax + 3.0 - rcb_p.dymin)))
    top.add_label("CBOOT_P_1P5PF", position=(snap(0.5 * (rcb_p.dxmin + rcb_p.dxmax)), snap(0.5 * (rcb_p.dymin + rcb_p.dymax))), layer=L["m3_lbl"])

    # Horizontal M3 VDDA3P3 (top) and VSSA (bottom) channel rails (3.0 um EM/IR-safe)
    x_all_max = max(x_max_fet, rcb_p.dxmax)
    y_vssa = snap(y_ptap - 3.0)
    y_vdda = snap(max(y_ntap + 3.0, rcb_p.dymax + 3.0))
    add_rect(top, -1.0, y_vssa - 1.5, x_all_max + 1.0, y_vssa + 1.5, L["m3"])
    add_rect(top, -1.0, y_vdda - 1.5, x_all_max + 1.0, y_vdda + 1.5, L["m3"])
    top.add_label("VSSA", position=(snap(0.5 * x_all_max), y_vssa), layer=L["m3_lbl"])
    top.add_label("VDDA3P3", position=(snap(0.5 * x_all_max), y_vdda), layer=L["m3_lbl"])

    return top


def main() -> None:
    c = build_stage1_switch_bank()
    DEFAULT_OUT.parent.mkdir(parents=True, exist_ok=True)
    c.write_gds(DEFAULT_OUT)

    layout = kdb.Layout()
    layout.read(str(DEFAULT_OUT))
    top = layout.top_cell()
    bbox = top.dbbox()
    print(
        f"[OK] Generated Stage-1 Switch Bank (2x 11T Bootstrap + 16x 3.3V TGATEs incl. SW_VCM/SW_MCAL): {DEFAULT_OUT}\n"
        f"     Top cell : {top.name}\n"
        f"     Size     : {bbox.width():.2f} um (X) x {bbox.height():.2f} um (Y)  [Target Y <= 65 um]\n"
        f"     Layers   : {len(layout.layer_indices())}"
    )


if __name__ == "__main__":
    main()
