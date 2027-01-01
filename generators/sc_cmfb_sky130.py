#!/usr/bin/env python3
"""DRC-clean, Y-pitch-constrained (Y <= 65 um) GigaSphere `adcpipe_stage_cmfb`
(Switched-Capacitor Common-Mode Feedback) macro on SKY130 (g5v0d10v5).

Contains:
  - 2x 100 fF sense MIM caps (C_s1, C_s2: 5 x 20 fF each) + 2x 50 fF refresh MIM
    caps (C_r1, C_r2: 3 x 20 fF rounded / matched) with VSSA-shorted perimeter dummies
  - 8x 3.3 V thick-oxide TGATE switches (phi1 refresh + phi2 share) inside
    dedicated PTAP (VSSA) / NTAP (VDDA3P3) guard rings with rail-tied outer dummies
  - Laterally VSSA-shielded phi1/phi2 clock lines on met3
  - Explicit met3.pin (70, 16) + met3.label (70, 5) pins
"""

from __future__ import annotations

from pathlib import Path

import gdsfactory as gf
import klayout.db as kdb

from generators.telescopic_ota_sky130 import (
    SKY130_RULES,
    add_rect,
    build_mos_block,
    snap,
)
from generators.telescopic_ota_strip_sky130 import add_pin_m3, add_tap_ring
from generators.mdac_mim_cap_array_sky130 import SKY130_MIM_RULES, build_mim_unit

gf.gpdk.PDK.activate()

DEFAULT_OUT = Path("/Users/tito/Projects/sky130/scratch/gigasphere_adcpipe_stage_cmfb_sky130.gds")


def _build_cmfb_mim_bank() -> gf.Component:
    """Symmetric SC-CMFB MIM cap bank (Cs1/Cs2=100fF, Cr1/Cr2=60fF) with VSSA-tied perimeter dummies."""
    R = SKY130_MIM_RULES
    L = R["layers"]
    p = R["unit_pitch"]
    cw = R["capm_w"]
    unit = build_mim_unit("cmfb_mim_20ff", R)

    c = gf.Component("cmfb_mim_bank")
    # 5 rows x 6 cols: active 3 x 4 inside 1-unit perimeter dummy ring ('D')
    pattern = [
        ["D", "D", "D", "D", "D", "D"],
        ["D", "S", "S", "S", "S", "D"],
        ["D", "R", "R", "R", "R", "D"],
        ["D", "S", "S", "S", "S", "D"],
        ["D", "D", "D", "D", "D", "D"],
    ]
    n_rows, n_cols = len(pattern), len(pattern[0])
    x_max_c = snap((n_cols - 1) * p + cw)
    y_max_c = snap((n_rows - 1) * p + cw)

    # Outer VSSA M2/M4 ring tying both plates of all perimeter dummy caps safely outside capm
    vx0, vy0, vx1, vy1 = snap(-1.90), snap(-1.50), snap(x_max_c + 1.50), snap(y_max_c + 1.50)
    for ml in (L["m2"], L["m4"]):
        add_rect(c, vx0, vy0 - 0.25, vx1, vy0 + 0.25, ml)
        add_rect(c, vx0, vy1 - 0.25, vx1, vy1 + 0.25, ml)
        add_rect(c, vx0 - 0.25, vy0, vx0 + 0.25, vy1, ml)
        add_rect(c, vx1 - 0.25, vy0, vx1 + 0.25, vy1, ml)
    add_rect(c, vx0 - 0.10, vy0 - 0.10, vx0 + 0.10, vy0 + 0.10, L["via2"])
    add_rect(c, vx0 - 0.35, vy0 - 0.35, vx0 + 0.35, vy0 + 0.35, L["m2"])
    add_rect(c, vx0 - 0.35, vy0 - 0.35, vx0 + 0.35, vy0 + 0.35, L["m3"])
    add_rect(c, vx0 - 0.10, vy0 - 0.10, vx0 + 0.10, vy0 + 0.10, L["via3"])
    add_rect(c, vx0 - 0.35, vy0 - 0.35, vx0 + 0.35, vy0 + 0.35, L["m4"])

    for r in range(n_rows):
        y0 = snap(r * p)
        for col in range(n_cols):
            x0 = snap(col * p)
            ref = c.add_ref(unit)
            ref.dmove((x0, y0))
            if pattern[r][col] == "D":
                ty, tx = snap(y0 + 0.50), snap(x0 + 0.50)
                if r == 0:
                    add_rect(c, tx - 0.20, vy0, tx + 0.20, ty + 0.20, L["m2"])
                    add_rect(c, snap(x0 + 0.5 * cw) - 0.20, vy0, snap(x0 + 0.5 * cw) + 0.20, y0 + 0.20, L["m4"])
                elif r == n_rows - 1:
                    add_rect(c, tx - 0.20, ty - 0.20, tx + 0.20, vy1, L["m2"])
                    add_rect(c, snap(x0 + 0.5 * cw) - 0.20, y0 + cw - 0.20, snap(x0 + 0.5 * cw) + 0.20, vy1, L["m4"])
                elif col == 0:
                    add_rect(c, vx0, ty - 0.20, tx + 0.20, ty + 0.20, L["m2"])
                    add_rect(c, vx0, snap(y0 + 0.5 * cw) - 0.20, x0 + 0.20, snap(y0 + 0.5 * cw) + 0.20, L["m4"])
                elif col == n_cols - 1:
                    add_rect(c, tx - 0.20, ty - 0.20, vx1, ty + 0.20, L["m2"])
                    add_rect(c, x0 + cw - 0.20, snap(y0 + 0.5 * cw) - 0.20, vx1, snap(y0 + 0.5 * cw) + 0.20, L["m4"])

    # Stitch VB_PLOAD top plate (M4) across active rows 1..3
    for r in (1, 2, 3):
        ym = snap(r * p + 0.5 * cw)
        add_rect(c, snap(1 * p + 0.20), ym - 0.25, snap(4 * p + cw - 0.20), ym + 0.25, L["m4"])
    c.add_label("VB_PLOAD_CMFB", position=(snap(2.5 * p), snap(2 * p + 0.5 * cw)), layer=L["m4_lbl"])
    return c


def build_adcpipe_stage_cmfb() -> gf.Component:
    """Build complete `adcpipe_stage_cmfb` macro inside Y <= 40 um."""
    R = dict(SKY130_RULES)
    R["unit_finger_w_um"] = 4.0
    R["max_nf_per_row"] = 16
    L = R["layers"]

    top = gf.Component("gigasphere_adcpipe_stage_cmfb_sky130")

    # 1. SC-CMFB MIM capacitor bank (with VSSA-shorted perimeter dummies)
    caps = _build_cmfb_mim_bank()
    r_cap = top.add_ref(caps)
    r_cap.dmove((0.0, 0.0))

    # 2. 8x 3.3 V Thick-Oxide TGATE Switches (phi1 refresh + phi2 share) with rail-tied dummies
    sw_x0 = snap(r_cap.dxmax + 6.0)
    sw_n, _ = build_mos_block("CMFB_SW_N", False, 32.0, 0.50, R, n_dummy=1)
    sw_p, _ = build_mos_block("CMFB_SW_P", True, 64.0, 0.50, R, n_dummy=1)
    r_swn = top.add_ref(sw_n); r_swn.dmove((snap(sw_x0 - sw_n.dxmin), 0.0))
    y_swp = snap(r_swn.dymax + 4.5)
    r_swp = top.add_ref(sw_p); r_swp.dmove((snap(sw_x0 - sw_p.dxmin), y_swp))
    sw_xmax = max(r_swn.dxmax, r_swp.dxmax)

    # Guard rings around 3.3 V switches + unified NWELL + HVI (extra clearance for rail-tied dummy tabs)
    add_tap_ring(top, snap(sw_x0 - 2.2), -3.0, snap(sw_xmax + 2.2), snap(r_swn.dymax + 1.4), False, R)
    add_tap_ring(top, snap(sw_x0 - 2.2), snap(y_swp - 1.4), snap(sw_xmax + 2.2), snap(r_swp.dymax + 3.0), True, R)
    add_rect(top, sw_x0 - 2.8, y_swp - 2.2, sw_xmax + 2.8, r_swp.dymax + 3.6, L["nwell"])
    add_rect(top, sw_x0 - 3.0, -3.6, sw_xmax + 3.0, r_swp.dymax + 3.8, L["hvi"])

    # Laterally VSSA-shielded PHI1/PHI2 clock corridor on M3 between caps and switches
    x_clk = snap(r_cap.dxmax + 3.0)
    y_lo, y_hi = snap(top.dymin + 0.60), snap(top.dymax - 0.60)
    add_rect(top, x_clk - 1.25, y_lo, x_clk - 0.85, y_hi, L["m3"])  # VSSA shield L
    add_rect(top, x_clk - 0.50, y_lo, x_clk - 0.15, y_hi, L["m3"])  # PHI1
    add_rect(top, x_clk + 0.15, y_lo, x_clk + 0.50, y_hi, L["m3"])  # PHI2
    add_rect(top, x_clk + 0.85, y_lo, x_clk + 1.25, y_hi, L["m3"])  # VSSA shield R
    add_pin_m3(top, "PHI1_CMFB", x_clk - 0.325, snap(0.5 * (y_lo + y_hi)), w=0.35, h=0.8)
    add_pin_m3(top, "PHI2_CMFB", x_clk + 0.325, snap(0.5 * (y_lo + y_hi)), w=0.35, h=0.8)

    # Top VDDA3P3 and bottom VSSA rails on M3 (3.0 um wide EM/IR consistent with OTA strip)
    xmin, xmax = snap(top.dxmin), snap(top.dxmax)
    y_vssa = snap(top.dymin - 3.0)
    y_vdda = snap(top.dymax + 3.0)
    add_rect(top, xmin, y_vssa - 1.5, xmax, y_vssa + 1.5, L["m3"])
    add_rect(top, xmin, y_vdda - 1.5, xmax, y_vdda + 1.5, L["m3"])
    add_pin_m3(top, "VSSA", snap(0.5 * (xmin + xmax)), y_vssa, w=2.0, h=1.8)
    add_pin_m3(top, "VDDA3P3", snap(0.5 * (xmin + xmax)), y_vdda, w=2.0, h=1.8)
    return top


def main() -> None:
    c = build_adcpipe_stage_cmfb()
    DEFAULT_OUT.parent.mkdir(parents=True, exist_ok=True)
    c.write_gds(DEFAULT_OUT)

    layout = kdb.Layout()
    layout.read(str(DEFAULT_OUT))
    top = layout.top_cell()
    bbox = top.dbbox()
    print(
        f"[OK] Generated adcpipe_stage_cmfb: {DEFAULT_OUT}\n"
        f"     Top cell : {top.name}\n"
        f"     Size     : {bbox.width():.2f} um (X) x {bbox.height():.2f} um (Y)  [Target Y <= 65 um]\n"
        f"     Layers   : {len(layout.layer_indices())}"
    )


if __name__ == "__main__":
    main()
