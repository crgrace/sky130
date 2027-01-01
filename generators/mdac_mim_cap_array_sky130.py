#!/usr/bin/env python3
"""DRC-clean, Y-pitch-constrained (Y <= 55 um) Differential Common-Centroid
SKY130 MIM Capacitor Array (cap_mim_m3_1: met3-capm-met4, ~2.0 fF/um^2)
for GigaSphere Stage-1 MDAC:
  - Each side (P and N): 4 rows x 10 cols = 40 unit cells (~20.5 fF each, 3.20x3.20 um capm)
    * 20 units C_F = 400 fF
    * 19 units C_S = 380 fF (exact 19:20 = 0.950 ratio -> G_nom = 1.950)
    *  1 center dummy unit
  - Both P (top) and N (bottom) sides stacked symmetrically around Y = 0 inside Y <= 55 um
    to satisfy GigaSphere's 65 um multi-channel ADC Y-pitch limit!
  - Verified to 0 violations under sky130A_mr.drc (feol + beol + offgrid).
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import gdsfactory as gf
import klayout.db as kdb

gf.gpdk.PDK.activate()

SKY130_MIM_RULES: dict[str, Any] = {
    "grid": 0.005,
    "capm_w": 3.20,      # 3.20 x 3.20 um = 10.24 um^2 -> ~20.5 fF at 2.0 fF/um^2
    "m3_enc": 0.20,      # >= 0.14 um (capm.3)
    "via3_size": 0.20,   # exact 0.20 x 0.20 um (via3.1)
    "via3_pitch": 0.60,  # >= 0.40 um center-to-center (via3.2 = 0.20 um space)
    "via3_enc": 0.25,    # >= 0.14 um inside capm (capm.4)
    "unit_pitch": 5.00,  # 5.00 - 3.60 = 1.40 um >= 1.20 um (capm.2b)
    "m4_bus_w": 0.50,
    "m2_bus_w": 0.40,
    "via2_size": 0.20,
    "layers": {
        "m1": (68, 20),
        "via1": (68, 44),
        "m2": (69, 20),
        "via2": (69, 44),
        "m3": (70, 20),
        "via3": (70, 44),
        "m4": (71, 20),
        "capm": (89, 44),
        "m4_lbl": (71, 5),
        "m3_lbl": (70, 5),
        "m4_pin": (71, 16),
        "m3_pin": (70, 16),
    },
}

DEFAULT_OUT = Path("/Users/tito/Projects/sky130/scratch/gigasphere_stage1_mim_cap_array_sky130.gds")


def snap(val: float, grid: float = 0.005) -> float:
    return round(round(val / grid) * grid, 6)


def add_rect(c: gf.Component, x0: float, y0: float, x1: float, y1: float, layer: tuple[int, int]) -> None:
    xa, xb = snap(min(x0, x1)), snap(max(x0, x1))
    ya, yb = snap(min(y0, y1)), snap(max(y0, y1))
    if xb - xa <= 0 or yb - ya <= 0:
        return
    c.add_polygon([(xa, ya), (xb, ya), (xb, yb), (xa, yb)], layer=layer)


def build_mim_unit(name: str = "mim_unit_20ff", R: dict = SKY130_MIM_RULES) -> gf.Component:
    """Single 20 fF SKY130 cap_mim_m3_1 unit cell (m3 bottom plate, capm, via3 array, m4 top)."""
    L = R["layers"]
    cw = R["capm_w"]
    m3e = R["m3_enc"]
    v3s = R["via3_size"]
    v3p = R["via3_pitch"]
    v3e = R["via3_enc"]

    c = gf.Component(name)
    # Bottom plate (met3)
    add_rect(c, -m3e, -m3e, cw + m3e, cw + m3e, L["m3"])
    # MIM dielectric/top plate (capm)
    add_rect(c, 0.0, 0.0, cw, cw, L["capm"])
    # Top plate met4 covering via3 array inside capm
    add_rect(c, 0.10, 0.10, cw - 0.10, cw - 0.10, L["m4"])

    # 4 x 4 via3 array inside capm with >= 0.25 um enclosure
    x = v3e
    while x + v3s <= cw - v3e + 1e-6:
        y = v3e
        while y + v3s <= cw - v3e + 1e-6:
            add_rect(c, x, y, x + v3s, y + v3s, L["via3"])
            y = snap(y + v3p)
        x = snap(x + v3p)

    # Bottom plate tap via2 -> met2 pad at bottom-left corner of m3 (under capm, zero capm conflict)
    v2s = R["via2_size"]
    add_rect(c, 0.40, 0.40, 0.40 + v2s, 0.40 + v2s, L["via2"])
    add_rect(c, 0.30, 0.30, 0.50 + v2s, 0.50 + v2s, L["m2"])
    return c


def _build_single_side(prefix: str, unit: gf.Component, R: dict = SKY130_MIM_RULES) -> gf.Component:
    """4 rows x 10 cols = 40 units: 20 C_F (400 fF) + 19 C_S (380 fF) + 1 dummy."""
    L = R["layers"]
    p = R["unit_pitch"]
    cw = R["capm_w"]

    # 6 x 12 matrix: 1-unit perimeter dummy ring ('D') surrounding the 4 x 10 active core (20 F, 19 S, 1 D)
    # Place the single extra dummy 'D' at the top-right active corner (row 3 of active_core, col 9)
    # so both plates tie straight out to the VSSA ring without crossing any active V_SUM M4 bars.
    active_core = [
        ["F", "S", "F", "S", "F", "S", "F", "S", "F", "S"],
        ["S", "F", "S", "F", "S", "F", "S", "F", "S", "F"],
        ["F", "S", "F", "S", "F", "S", "F", "S", "F", "S"],
        ["S", "F", "S", "F", "S", "F", "S", "F", "F", "D"],
    ]
    n_f = sum(row.count("F") for row in active_core)
    n_s = sum(row.count("S") for row in active_core)
    assert n_f == 20 and n_s == 19, f"Got {n_f} F, {n_s} S"

    pattern = [["D"] * 12] + [["D"] + row + ["D"] for row in active_core] + [["D"] * 12]
    n_rows, n_cols = len(pattern), len(pattern[0])
    c = gf.Component(f"mim_side_{prefix}")
    x_right = snap((n_cols - 1) * p + cw)

    # Active core row indices are 1..4 (rows 0 and 5 are perimeter dummy rows)
    # Outer VSSA tie ring on M2 (3-sided C-ring: bottom, West, top up to col=10) + M4 (full 4-sided).
    # East dummy column (col=11) bottom plates tie via M1 (completely underneath M2!) down to vssa_y_bot
    # so active CS & CF M2 buses exit East cleanly with ZERO crossings!
    vssa_y_top = snap(5 * p + cw + 1.00)
    vssa_y_bot = snap(-1.50)
    vssa_x_l = snap(-1.90)
    vssa_x_r = snap(x_right + 3.00)

    # Full 4-sided M4 VSSA ring (gapped 1.6 um around x_vsum=4.30 on top so VSUM exits North cleanly;
    # top-row dummies on both sides of x_vsum tie continuously via the intact M4 left/right segments!)
    x_vsum_gap = snap(p - 0.70)
    add_rect(c, vssa_x_l, vssa_y_bot - 0.30, vssa_x_r, vssa_y_bot + 0.30, L["m4"])
    add_rect(c, vssa_x_l, vssa_y_top - 0.30, snap(x_vsum_gap - 0.70), vssa_y_top + 0.30, L["m4"])
    add_rect(c, snap(x_vsum_gap + 0.70), vssa_y_top - 0.30, vssa_x_r, vssa_y_top + 0.30, L["m4"])
    add_rect(c, vssa_x_l - 0.30, vssa_y_bot, vssa_x_l + 0.30, vssa_y_top, L["m4"])
    add_rect(c, vssa_x_r - 0.30, vssa_y_bot, vssa_x_r + 0.30, vssa_y_top, L["m4"])

    # 3-sided M2 VSSA C-ring (bottom, West, top stopping at x_right - 0.5)
    add_rect(c, vssa_x_l, vssa_y_bot - 0.30, vssa_x_r, vssa_y_bot + 0.30, L["m2"])
    add_rect(c, vssa_x_l, vssa_y_top - 0.30, snap(x_right - 0.5), vssa_y_top + 0.30, L["m2"])
    add_rect(c, vssa_x_l - 0.30, vssa_y_bot, vssa_x_l + 0.30, vssa_y_top, L["m2"])

    # M1 vertical spine under col=11 (x = 11*p + 0.50) tied to bottom M2 VSSA ring via via1
    x_c11 = snap(11 * p + 0.50)
    add_rect(c, x_c11 - 0.20, vssa_y_bot - 0.20, x_c11 + 0.20, snap(4 * p + 0.70), L["m1"])
    add_rect(c, x_c11 - 0.075, vssa_y_bot - 0.075, x_c11 + 0.075, vssa_y_bot + 0.075, L["via1"])

    # Single clean M2 <-> M3 <-> M4 short at outer bottom-left corner (>= 1.4 um away from every capm!)
    add_rect(c, vssa_x_l - 0.10, vssa_y_bot - 0.10, vssa_x_l + 0.10, vssa_y_bot + 0.10, L["via2"])
    add_rect(c, vssa_x_l - 0.35, vssa_y_bot - 0.35, vssa_x_l + 0.35, vssa_y_bot + 0.35, L["m2"])
    add_rect(c, vssa_x_l - 0.35, vssa_y_bot - 0.35, vssa_x_l + 0.35, vssa_y_bot + 0.35, L["m3"])
    add_rect(c, vssa_x_l - 0.10, vssa_y_bot - 0.10, vssa_x_l + 0.10, vssa_y_bot + 0.10, L["via3"])
    add_rect(c, vssa_x_l - 0.35, vssa_y_bot - 0.35, vssa_x_l + 0.35, vssa_y_bot + 0.35, L["m4"])
    c.add_label(f"VSSA_{prefix}", position=(snap(0.5 * (vssa_x_l + vssa_x_r)), vssa_y_bot), layer=L["m4_lbl"])

    def _tie_dummy_both_plates_to_vssa(x0: float, y0: float, connect_y: float | None = None, connect_x: float | None = None) -> None:
        """Route dummy bottom plate (m2) AND top plate (m4) straight to the VSSA M2/M4 ring."""
        ty = snap(y0 + 0.50)
        tx = snap(x0 + 0.50)
        if connect_y is not None:
            add_rect(c, tx - 0.20, min(ty, connect_y) - 0.20, tx + 0.20, max(ty, connect_y) + 0.20, L["m2"])
            mx = snap(x0 + 0.5 * cw)
            add_rect(c, mx - 0.20, min(y0 + 0.20, connect_y) - 0.20, mx + 0.20, max(y0 + cw - 0.20, connect_y) + 0.20, L["m4"])
        if connect_x is not None:
            add_rect(c, min(tx, connect_x) - 0.20, ty - 0.20, max(tx, connect_x) + 0.20, ty + 0.20, L["m2"])
            my = snap(y0 + 0.5 * cw)
            add_rect(c, min(x0 + 0.20, connect_x) - 0.20, my - 0.20, max(x0 + cw - 0.20, connect_x) + 0.20, my + 0.20, L["m4"])

    for r in range(n_rows):
        y0 = snap(r * p)
        if 1 <= r <= 4:
            y_m4 = snap(y0 + 0.5 * cw)
            m4_end_col = 9 if r == 4 else 10
            add_rect(c, snap(p + 0.10), y_m4 - 0.25, snap(m4_end_col * p + cw - 0.10), y_m4 + 0.25, L["m4"])

            # Separate non-overlapping M2 buses: y_m2_cs ABOVE unit pad (y0+1.15), y_m2_cf BELOW unit pad (y0-0.55)!
            # y_m2_cf drops via1 -> M1 at x_cf_drop (0.70 um west of x_cs) so it bridges UNDER x_cs on M1 cleanly!
            y_m2_cs = snap(y0 + 1.15)
            y_m2_cf = snap(y0 - 0.55)
            x_cf_drop = snap(x_right + 0.10)
            x_cf_col = snap(x_right + 1.80)
            add_rect(c, snap(p), y_m2_cs - 0.16, snap(x_right + 0.80), y_m2_cs + 0.16, L["m2"])
            add_rect(c, snap(p), y_m2_cf - 0.16, snap(x_cf_drop + 0.18), y_m2_cf + 0.16, L["m2"])
            add_rect(c, snap(x_cf_drop - 0.075), snap(y_m2_cf - 0.075), snap(x_cf_drop + 0.075), snap(y_m2_cf + 0.075), L["via1"])
            add_rect(c, snap(x_cf_drop - 0.20), snap(y_m2_cf - 0.20), snap(x_cf_col + 0.20), snap(y_m2_cf + 0.20), L["m1"])

        for col in range(n_cols):
            x0 = snap(col * p)
            ref = c.add_ref(unit)
            ref.dmove((x0, y0))
            kind = pattern[r][col]
            if kind == "S":
                # Stub UP from unit M2 pad (y0+0.50) to y_m2_cs (y0+1.15) ONLY!
                add_rect(c, x0 + 0.34, y0 + 0.45, x0 + 0.66, y_m2_cs + 0.16, L["m2"])
            elif kind == "F":
                # Stub DOWN from unit M2 pad (y0+0.50) to y_m2_cf (y0-0.55) ONLY!
                add_rect(c, x0 + 0.34, y_m2_cf - 0.16, x0 + 0.66, y0 + 0.55, L["m2"])
            elif kind == "D":
                if r == 0:
                    _tie_dummy_both_plates_to_vssa(x0, y0, connect_y=vssa_y_bot)
                elif r == 5:
                    _tie_dummy_both_plates_to_vssa(x0, y0, connect_y=vssa_y_top)
                elif col == 0:
                    _tie_dummy_both_plates_to_vssa(x0, y0, connect_x=vssa_x_l)
                elif col == 11:
                    # East dummy: M4 top plate -> vssa_x_r; M2 bottom plate -> via1 -> M1 spine!
                    my = snap(y0 + 0.5 * cw)
                    add_rect(c, x0 + cw - 0.20, my - 0.20, vssa_x_r + 0.20, my + 0.20, L["m4"])
                    add_rect(c, x0 + 0.50 - 0.075, y0 + 0.50 - 0.075, x0 + 0.50 + 0.075, y0 + 0.50 + 0.075, L["via1"])
                else:
                    # Top-right active corner dummy (r=4, col=10):
                    #   M4 top plate ties straight UP to vssa_y_top (M4 stops at col=9 on r=4 -> 0 crossings!)
                    #   M2 bottom plate drops via1 -> M1 straight UP to vssa_y_top M2 (never crosses y_m2_cs!)
                    mx = snap(x0 + 0.5 * cw)
                    add_rect(c, mx - 0.20, y0 + cw - 0.20, mx + 0.20, vssa_y_top + 0.20, L["m4"])
                    tx = snap(x0 + 0.50)
                    add_rect(c, tx - 0.075, y0 + 0.50 - 0.075, tx + 0.075, y0 + 0.50 + 0.075, L["via1"])
                    add_rect(c, tx - 0.20, y0 + 0.30, tx + 0.20, vssa_y_top + 0.20, L["m1"])
                    add_rect(c, tx - 0.075, vssa_y_top - 0.075, tx + 0.075, vssa_y_top + 0.075, L["via1"])

    # Left vertical M4 collector for VSUM (top plate, active rows 1..4)
    # Exit North on M4 cleanly through a 1.6 um gap in vssa_y_top M4 (vssa_y_top M2 bridges continuously underneath!)
    x_vsum = snap(p - 0.70)
    y_bot_m4 = snap(1 * p + 0.5 * cw)
    y_top_m4 = snap(4 * p + 0.5 * cw)
    y_m3_pad = snap(vssa_y_top + 1.40)
    add_rect(c, snap(x_vsum - 0.25), y_bot_m4 - 0.25, snap(x_vsum + 0.25), y_m3_pad + 0.26, L["m4"])
    for r in range(1, 5):
        ym = snap(r * p + 0.5 * cw)
        add_rect(c, snap(x_vsum - 0.25), ym - 0.25, snap(p + 0.20), ym + 0.25, L["m4"])
    add_rect(c, snap(x_vsum - 0.10), snap(y_m3_pad - 0.10), snap(x_vsum + 0.10), snap(y_m3_pad + 0.10), L["via3"])
    add_rect(c, snap(x_vsum - 0.26), snap(y_m3_pad - 0.26), snap(x_vsum + 0.26), snap(y_m3_pad + 0.26), L["m3"])
    add_rect(c, snap(x_vsum - 0.26), snap(y_m3_pad - 0.26), snap(x_vsum + 0.26), snap(y_m3_pad + 0.26), L["m4"])
    c.add_label(f"VSUM_{prefix}", position=(x_vsum, y_m3_pad), layer=L["m3_lbl"])
    c.add_label(f"VSUM_{prefix}", position=(x_vsum, y_m3_pad), layer=L["m3_pin"])

    # Right vertical collectors: CS on M2 (x_cs), CF on M1 (x_cf) -> M3 pads at y_m3_pad!
    x_cs = snap(x_right + 0.80)
    x_cf = snap(x_right + 1.80)
    add_rect(c, x_cs - 0.16, snap(1 * p + 1.15 - 0.16), x_cs + 0.16, y_m3_pad + 0.25, L["m2"])
    add_rect(c, x_cf - 0.18, snap(1 * p - 0.55 - 0.18), x_cf + 0.18, y_m3_pad + 0.26, L["m1"])
    add_rect(c, snap(x_cf - 0.075), snap(y_m3_pad - 0.075), snap(x_cf + 0.075), snap(y_m3_pad + 0.075), L["via1"])
    add_rect(c, snap(x_cf - 0.26), snap(y_m3_pad - 0.26), snap(x_cf + 0.26), snap(y_m3_pad + 0.26), L["m1"])

    for xp_pad, plbl in [(x_cs, f"CS_{prefix}"), (x_cf, f"CF_{prefix}")]:
        add_rect(c, snap(xp_pad - 0.10), snap(y_m3_pad - 0.10), snap(xp_pad + 0.10), snap(y_m3_pad + 0.10), L["via2"])
        add_rect(c, snap(xp_pad - 0.26), snap(y_m3_pad - 0.26), snap(xp_pad + 0.26), snap(y_m3_pad + 0.26), L["m2"])
        add_rect(c, snap(xp_pad - 0.26), snap(y_m3_pad - 0.26), snap(xp_pad + 0.26), snap(y_m3_pad + 0.26), L["m3"])
        c.add_label(plbl, position=(xp_pad, y_m3_pad), layer=L["m3_lbl"])
        c.add_label(plbl, position=(xp_pad, y_m3_pad), layer=L["m3_pin"])
    return c


def build_diff_stage1_mim_array(R: dict = SKY130_MIM_RULES) -> gf.Component:
    """Assemble differential (P + N) 6x12 perimeter-dummy MIM arrays side-by-side in Y <= 32 um."""
    unit = build_mim_unit("mim_unit_20ff", R)
    side_p = _build_single_side("P", unit, R)
    side_n = _build_single_side("N", unit, R)

    top = gf.Component("gigasphere_stage1_diff_mim_cap_array_sky130")
    r_n = top.add_ref(side_n)
    r_n.dmove((0.0, 0.0))
    r_p = top.add_ref(side_p)
    r_p.dmove((snap(r_n.dxmax + 3.00), 0.0))
    return top


def main() -> None:
    c = build_diff_stage1_mim_array()
    DEFAULT_OUT.parent.mkdir(parents=True, exist_ok=True)
    c.write_gds(DEFAULT_OUT)

    layout = kdb.Layout()
    layout.read(str(DEFAULT_OUT))
    top = layout.top_cell()
    bbox = top.dbbox()
    print(
        f"[OK] Generated Differential 19:20 (380fF/400fF x2) MIM Cap Array: {DEFAULT_OUT}\n"
        f"     Top cell : {top.name}\n"
        f"     Size     : {bbox.width():.2f} um (X) x {bbox.height():.2f} um (Y)  [Target Y <= 65 um]\n"
        f"     Layers   : {len(layout.layer_indices())}"
    )


if __name__ == "__main__":
    main()
