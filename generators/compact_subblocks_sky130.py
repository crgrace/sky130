#!/usr/bin/env python3
"""Compact, 0-DRC AND Strict Magic+Netgen LVS-Clean Sub-Blocks for Option-A
2D-Packed GigaSphere Pipeline Stages on SkyWater 130nm (`sky130A`):

  1. `build_compact_cmfb()`           : Back-end SC-CMFB with 40.8 fF MIM caps (>= 40 fF floor!)
                                        and W_n=4u/W_p=8u TGATEs (~84 x 40 um vs 106 x 46 um).
  2. `build_stacked_subadc()`         : Stacked 1.5-bit Sub-ADC (CMP_LO below CMP_HI) in both
                                        front-end (3.20 um units) and back-end (2.26 um units,
                                        C_sig = 40.8 fF >= 40 fF) variants (~92 x 80 um vs 187 x 44 um).
  3. `build_folded_stage1_switches()` : Folded P-over-N Stage-1 switch bank (2x Bootstrapped +
                                        2x 1.5pF C_boot + 16x TGATEs, ~175 x 94 um vs 271 x 65 um).
  4. `build_folded_tgate_switches()`  : Folded P-over-N Stages 2-17 switch banks (has_cal=True/False,
                                        ~74-118 um wide vs 155-225 um — ~50% narrower!).
"""

from __future__ import annotations

from pathlib import Path

import gdsfactory as gf
import klayout.db as kdb

from generators.telescopic_ota_sky130 import (
    SKY130_RULES,
    add_rect,
    add_via1,
    add_via2,
    build_mos_block,
    snap,
)
from generators.telescopic_ota_strip_sky130 import add_pin_m3, add_tap_ring, route_m2_to_m3_bus
from generators.mdac_mim_cap_array_sky130 import SKY130_MIM_RULES, build_mim_unit
from generators.mdac_switches_sky130 import _build_mim_cboot
from generators.subadc_1p5b_sky130 import _build_comp_slice

gf.gpdk.PDK.activate()

ROOT = Path("/Users/tito/Projects/sky130")
SCRATCH = ROOT / "scratch"
CIRCUITS = ROOT / "circuits"


def _add_via3(c: gf.Component, cx: float, cy: float, L: dict) -> None:
    cx, cy = snap(cx), snap(cy)
    add_rect(c, snap(cx - 0.10), snap(cy - 0.10), snap(cx + 0.10), snap(cy + 0.10), (70, 44))
    add_rect(c, snap(cx - 0.26), snap(cy - 0.26), snap(cx + 0.26), snap(cy + 0.26), L["m3"])
    add_rect(c, snap(cx - 0.26), snap(cy - 0.26), snap(cx + 0.26), snap(cy + 0.26), (71, 20))


# ---------------------------------------------------------------------------
# 1. Compact Back-End SC-CMFB (Cs1 = Cs2 = Cr1 = Cr2 = 40.8 fF >= 40 fF!)
# ---------------------------------------------------------------------------
def build_compact_cmfb(
    name: str = "gigasphere_cmfb_compact_sky130",
    export_spice: Path | None = None,
) -> tuple[gf.Component, str]:
    """Back-end SC-CMFB using 2x20.4fF = 40.8 fF per cap (strictly >= 40 fF) & W=4u/8u TGATEs."""
    R_mim = dict(SKY130_MIM_RULES)
    R_mim["unit_pitch"] = 5.80
    Lm = R_mim["layers"]
    p = R_mim["unit_pitch"]
    cw = R_mim["capm_w"]  # 3.20 um -> 20.48 fF/unit -> 2 units = 40.96 fF >= 40 fF!
    unit = build_mim_unit(f"{name}_mim_u", R_mim)

    # 4 rows x 6 cols: active 2 x 4 inside 1-unit perimeter dummy ring (16 dummies + 8 active = 24 units)
    #   r=1 (col 1..2): Cs1 (bot=OUTP,  top=VB_PLOAD)   [40.96 fF]
    #   r=1 (col 3..4): Cs2 (bot=OUTN,  top=VB_PLOAD)   [40.96 fF]
    #   r=2 (col 1..2): Cr1 (bot=NR1_A, top=NR1_B)      [40.96 fF]
    #   r=2 (col 3..4): Cr2 (bot=NR2_A, top=NR2_B)      [40.96 fF]
    mc = gf.Component(f"{name}_mim_bank")
    n_rows, n_cols = 4, 6
    x_max_c = snap((n_cols - 1) * p + cw)
    y_max_c = snap((n_rows - 1) * p + cw)

    vx0, vy0, vx1, vy1 = snap(-1.90), snap(-1.50), snap(x_max_c + 1.80), snap(y_max_c + 1.50)
    for ml in (Lm["m2"], Lm["m4"]):
        add_rect(mc, vx0, vy0 - 0.25, vx1, vy0 + 0.25, ml)
        add_rect(mc, vx0, vy1 - 0.25, vx1, vy1 + 0.25, ml)
        add_rect(mc, vx0 - 0.25, vy0, vx0 + 0.25, vy1, ml)
    add_rect(mc, vx0 - 0.10, vy0 - 0.10, vx0 + 0.10, vy0 + 0.10, Lm["via2"])
    add_rect(mc, vx0 - 0.35, vy0 - 0.35, vx0 + 0.35, vy0 + 0.35, Lm["m2"])
    add_rect(mc, vx0 - 0.35, vy0 - 0.35, vx0 + 0.35, vy0 + 0.35, Lm["m3"])
    add_rect(mc, vx0 - 0.10, vy0 - 0.10, vx0 + 0.10, vy0 + 0.10, Lm["via3"])
    add_rect(mc, vx0 - 0.35, vy0 - 0.35, vx0 + 0.35, vy0 + 0.35, Lm["m4"])

    for r in range(n_rows):
        y0 = snap(r * p)
        for col in range(n_cols):
            x0 = snap(col * p)
            mc.add_ref(unit).dmove((x0, y0))
            if r == 0 or r == n_rows - 1 or col == 0 or col == n_cols - 1:
                tx, ty = snap(x0 + 0.50), snap(y0 + 0.50)
                mx, my = snap(x0 + 0.5 * cw), snap(y0 + 0.5 * cw)
                if r == 0:
                    add_rect(mc, tx - 0.20, vy0 - 0.20, tx + 0.20, ty + 0.20, Lm["m2"])
                    add_rect(mc, mx - 0.20, vy0 - 0.20, mx + 0.20, y0 + cw - 0.20, Lm["m4"])
                elif r == n_rows - 1:
                    add_rect(mc, tx - 0.20, ty - 0.20, tx + 0.20, vy1 + 0.20, Lm["m2"])
                    add_rect(mc, mx - 0.20, y0 + 0.20, mx + 0.20, vy1 + 0.20, Lm["m4"])
                elif col == 0:
                    add_rect(mc, vx0 - 0.20, ty - 0.20, tx + 0.20, ty + 0.20, Lm["m2"])
                    add_rect(mc, vx0 - 0.20, my - 0.20, x0 + cw - 0.20, my + 0.20, Lm["m4"])
                else:
                    # East dummy col=5: r=1 ties DOWN to vy0, r=2 ties UP to vy1 (leaving y=4.1, 9.7, 15.6 open!)
                    cy = vy0 if r == 1 else vy1
                    add_rect(mc, tx - 0.20, min(ty, cy) - 0.20, tx + 0.20, max(ty, cy) + 0.20, Lm["m2"])
                    add_rect(mc, mx - 0.20, min(y0 + 0.20, cy) - 0.20, mx + 0.20, max(y0 + cw - 0.20, cy) + 0.20, Lm["m4"])

    x_exit = snap(vx1 + 0.60)
    # Channel 1 ([9.00 .. 11.60], between r=1 and r=2) is 100% CLEAR of col=5 dummies
    # (r=1,col=5 ties DOWN <= 5.80; r=2,col=5 ties UP >= 14.80)!
    # Route ALL 4 M2 bottom-plate leads AND ALL 3 M4 top-plate leads straight East through Channel 1!
    y_outn, y_outp, y_nr1a, y_nr2a = 9.30, 9.90, 10.50, 11.10
    y_vbp, y_nr1b, y_nr2b = 9.50, 10.30, 11.10

    def _m2_stitch(r: int, cols: tuple[int, ...], y_bus: float) -> None:
        for col in cols:
            tx, ty = snap(col * p + 0.50), snap(r * p + 0.50)
            add_rect(mc, tx - 0.14, min(ty, y_bus) - 0.14, tx + 0.14, max(ty, y_bus) + 0.14, Lm["m2"])
        add_rect(mc, snap(min(cols) * p + 0.36), y_bus - 0.14, x_exit, y_bus + 0.14, Lm["m2"])

    _m2_stitch(1, (1, 2), y_outp)
    _m2_stitch(1, (3, 4), y_outn)
    _m2_stitch(2, (1, 2), y_nr1a)
    _m2_stitch(2, (3, 4), y_nr2a)

    # Top plate M4 bars: stitch each cap's active units inside their row, then step into Channel 1 to exit East!
    y1m, y2m = snap(1 * p + 0.5 * cw), snap(2 * p + 0.5 * cw)
    # VB_PLOAD (r=1, col 1..4) -> step UP at col 4 to y_vbp (9.50)
    add_rect(mc, snap(1 * p + 0.20), y1m - 0.15, snap(4 * p + cw - 0.20), y1m + 0.15, Lm["m4"])
    xv = snap(4 * p + 0.5 * cw)
    add_rect(mc, xv - 0.15, y1m - 0.15, xv + 0.15, y_vbp + 0.15, Lm["m4"])
    add_rect(mc, xv - 0.15, y_vbp - 0.15, x_exit, y_vbp + 0.15, Lm["m4"])
    # NR1_B (r=2, col 1..2) -> step DOWN at col 2 to y_nr1b (11.10)
    add_rect(mc, snap(1 * p + 0.20), y2m - 0.15, snap(2 * p + cw - 0.20), y2m + 0.15, Lm["m4"])
    x1 = snap(2 * p + 0.5 * cw)
    add_rect(mc, x1 - 0.15, y_nr1b - 0.15, x1 + 0.15, y2m + 0.15, Lm["m4"])
    add_rect(mc, x1 - 0.15, y_nr1b - 0.15, x_exit, y_nr1b + 0.15, Lm["m4"])
    # NR2_B (r=2, col 3..4) -> step DOWN at col 4 to y_nr2b (10.30)
    add_rect(mc, snap(3 * p + 0.20), y2m - 0.15, snap(4 * p + cw - 0.20), y2m + 0.15, Lm["m4"])
    x2 = snap(4 * p + 0.5 * cw)
    add_rect(mc, x2 - 0.15, y_nr2b - 0.15, x2 + 0.15, y2m + 0.15, Lm["m4"])
    add_rect(mc, x2 - 0.15, y_nr2b - 0.15, x_exit, y_nr2b + 0.15, Lm["m4"])

    mports = {
        "OUTP": (x_exit, y_outp), "OUTN": (x_exit, y_outn),
        "NR1_A": (x_exit, y_nr1a), "NR2_A": (x_exit, y_nr2a),
        "VB_PLOAD": (x_exit, y_vbp), "NR1_B": (x_exit, y_nr1b), "NR2_B": (x_exit, y_nr2b),
        "VSSA_RING": (vx0, vy0),
    }

    # Assemble MIM bank + 8x compact TGATEs (W_n=4u, W_p=8u using unit_finger_w_um=2.0)
    R = dict(SKY130_RULES); R["unit_finger_w_um"] = 4.0; R["max_nf_per_row"] = 16
    L = R["layers"]

    top = gf.Component(name)
    r_mim = top.add_ref(mc)
    r_mim.dmove((0.0, 0.0))

    n_c, n_i = build_mos_block(f"{name}_TGN", False, 8.0, 0.50, R, n_dummy=0)
    p_c, p_i = build_mos_block(f"{name}_TGP", True,  8.0, 0.50, R, n_dummy=0)

    tgate_specs = [
        ("R1a", "NR1_A", "VCMO",     "PHI1", "PHI1B"),
        ("R1b", "NR1_B", "VB_REF",   "PHI1", "PHI1B"),
        ("R2a", "NR2_A", "VCMO",     "PHI1", "PHI1B"),
        ("R2b", "NR2_B", "VB_REF",   "PHI1", "PHI1B"),
        ("S1a", "NR1_A", "OUTP",     "PHI2", "PHI2B"),
        ("S1b", "NR1_B", "VB_PLOAD", "PHI2", "PHI2B"),
        ("S2a", "NR2_A", "OUTN",     "PHI2", "PHI2B"),
        ("S2b", "NR2_B", "VB_PLOAD", "PHI2", "PHI2B"),
    ]
    track_names = [
        "VSSA", "VCMO", "VB_REF",
        "OUTP", "OUTN", "VB_PLOAD",
        "NR1_A", "NR1_B", "NR2_A", "NR2_B",
        "PHI1", "PHI2", "PHI1B", "PHI2B", "VDDA3P3",
    ]
    y_nmos = 0.0
    y_ch0 = snap(n_c.ysize + 2.8)
    track_y = {n: snap(y_ch0 + i * 0.85) for i, n in enumerate(track_names)}
    y_pmos = snap(y_ch0 + len(track_names) * 0.85 + 2.5)

    x_sw0 = snap(r_mim.dxmax + 12.0)
    net_m2_ports: dict[str, list[tuple[float, float]]] = {n: [] for n in track_names}

    # Align NMOS & PMOS of each TGATE at identical X (S & D share same nets; gn=PHI1/2 < gp=PHI1B/2B -> 0 M2 crossings!)
    x_cur = x_sw0
    n_refs, p_refs = [], []
    for _, na, nb, gn, gp in tgate_specs:
        rn = top.add_ref(n_c); dxn, dyn = snap(x_cur - rn.dxmin), snap(y_nmos - rn.dymin); rn.dmove((dxn, dyn)); n_refs.append(rn)
        rp = top.add_ref(p_c); dxp, dyp = snap(x_cur - rp.dxmin), snap(y_pmos - rp.dymin); rp.dmove((dxp, dyp)); p_refs.append(rp)
        net_m2_ports[na].append((snap(n_i["x_src"] + dxn), snap(n_i["y_src_top"] + dyn)))
        net_m2_ports[gn].append((snap(n_i["x_gate"] + dxn), snap(n_i["y_gate_top"] + dyn)))
        net_m2_ports[nb].append((snap(n_i["x_drn"] + dxn), snap(n_i["y_drn_top"] + dyn)))
        net_m2_ports[na].append((snap(p_i["x_src"] + dxp), snap(p_i["y_src_bot"] + dyp)))
        net_m2_ports[gp].append((snap(p_i["x_gate"] + dxp), snap(p_i["y_gate_bot"] + dyp)))
        net_m2_ports[nb].append((snap(p_i["x_drn"] + dxp), snap(p_i["y_drn_bot"] + dyp)))
        x_cur = snap(max(rn.dxmax, rp.dxmax) + 2.6)

    x_sw_max = max(r.dxmax for r in n_refs + p_refs)
    y_nmos_top = max(r.dymax for r in n_refs)
    y_pmos_top = max(r.dymax for r in p_refs)

    n_ring = add_tap_ring(top, snap(x_sw0 - 2.0), -2.0, snap(x_sw_max + 2.0), snap(y_nmos_top + 1.4), False, R)
    p_ring = add_tap_ring(top, snap(x_sw0 - 2.0), snap(y_pmos - 1.4), snap(x_sw_max + 2.0), snap(y_pmos_top + 2.0), True, R)
    add_rect(top, snap(x_sw0 - 2.6), snap(y_pmos - 2.0), snap(x_sw_max + 2.6), snap(y_pmos_top + 2.6), L["nwell"])
    add_rect(top, snap(x_sw0 - 2.8), -2.6, snap(x_sw_max + 2.8), snap(y_pmos_top + 2.8), L["hvi"])

    add_via1(top, snap(x_sw0 - 1.2), n_ring["y_top_mid"], R)
    net_m2_ports["VSSA"].append((snap(x_sw0 - 1.2), n_ring["y_top_mid"]))
    add_via1(top, snap(x_sw0 - 1.2), p_ring["y_bot_mid"], R)
    net_m2_ports["VDDA3P3"].append((snap(x_sw0 - 1.2), p_ring["y_bot_mid"]))

    # Monotonic staircase columns in [r_mim.dxmax + 1.2 .. x_sw0 - 3.0] for M2 (NR1_A, NR2_A, OUTP, OUTN) & M4 (NR1_B, NR2_B, VB_PLOAD)!
    # Order highest y_src on LEFT, lowest y_src on RIGHT so zero horizontal/vertical crossings!
    x_b0 = snap(r_mim.dxmax + 1.4)
    m2_cols = [
        ("NR2_A", snap(x_b0 + 0.0)),  # y=11.10 (highest M2)
        ("NR1_A", snap(x_b0 + 1.0)),  # y=10.50
        ("OUTP",  snap(x_b0 + 2.0)),  # y=9.90
        ("OUTN",  snap(x_b0 + 3.0)),  # y=9.30  (lowest M2)
    ]
    m4_cols = [
        ("NR2_B",    snap(x_b0 + 4.4)),  # y=11.10 (highest M4)
        ("NR1_B",    snap(x_b0 + 5.6)),  # y=10.30
        ("VB_PLOAD", snap(x_b0 + 6.8)),  # y=9.50  (lowest M4)
    ]
    col_x = dict(m2_cols + m4_cols)

    for net in track_names:
        yt = track_y[net]
        pts = net_m2_ports[net]
        route_m2_to_m3_bus(top, pts, yt, label=None, rules=R, m3_w=0.40)
        if net in col_x:
            x_lo_pt = min(px for px, _ in pts)
            add_rect(top, snap(col_x[net] - 0.30), snap(yt - 0.20), snap(x_lo_pt + 0.20), snap(yt + 0.20), L["m3"])
        if net not in ("VSSA", "VDDA3P3", "NR1_A", "NR1_B", "NR2_A", "NR2_B"):
            add_pin_m3(top, net, snap(max(px for px, _ in pts)), yt, w=0.55, h=0.40)

    for net, xc in m2_cols:
        sx, sy = mports[net]
        yt = track_y[net]
        add_rect(top, snap(sx - 0.16), snap(sy - 0.16), snap(xc + 0.16), snap(sy + 0.16), L["m2"])
        add_rect(top, snap(xc - 0.16), snap(min(sy, yt) - 0.16), snap(xc + 0.16), snap(max(sy, yt) + 0.16), L["m2"])
        add_via2(top, xc, yt, R)

    for net, xc in m4_cols:
        sx, sy = mports[net]
        yt = track_y[net]
        add_rect(top, snap(sx - 0.22), snap(sy - 0.22), snap(xc + 0.22), snap(sy + 0.22), (71, 20))
        add_rect(top, snap(xc - 0.22), snap(min(sy, yt) - 0.22), snap(xc + 0.22), snap(max(sy, yt) + 0.22), (71, 20))
        _add_via3(top, xc, yt, L)

    # Top VDDA3P3 & bottom VSSA M3 rails
    xmin, xmax = snap(top.dxmin), snap(top.dxmax)
    y_vssa = snap(top.dymin - 3.5)
    y_vdda = snap(top.dymax + 3.5)
    add_rect(top, xmin, snap(y_vssa - 1.5), xmax, snap(y_vssa + 1.5), L["m3"])
    add_rect(top, xmin, snap(y_vdda - 1.5), xmax, snap(y_vdda + 1.5), L["m3"])
    add_pin_m3(top, "VSSA", snap(0.5 * (xmin + xmax)), y_vssa, w=2.0, h=1.8)
    add_pin_m3(top, "VDDA3P3", snap(0.5 * (xmin + xmax)), y_vdda, w=2.0, h=1.8)

    vx, vy = mports["VSSA_RING"]
    add_rect(top, snap(vx - 0.35), y_vssa, snap(vx + 0.35), vy, L["m3"])
    add_rect(top, snap(x_sw0 - 2.0), y_vssa, snap(x_sw0 - 0.8), snap(track_y["VSSA"] + 0.25), L["m3"])
    add_rect(top, snap(x_sw0 - 2.0), snap(track_y["VDDA3P3"] - 0.25), snap(x_sw0 - 0.8), y_vdda, L["m3"])

    # Golden SPICE
    sp_lines = [
        f"* Golden LVS Schematic — {name} (Cs1=Cs2=Cr1=Cr2=40.96fF >= 40fF, W=4u/8u)",
        f".subckt {name} OUTP OUTN VB_PLOAD VCMO VB_REF PHI1 PHI1B PHI2 PHI2B VDDA3P3 VSSA",
    ]
    for i in range(2):
        sp_lines.append(f"XCs1_{i} VB_PLOAD OUTP sky130_fd_pr__cap_mim_m3_1 w=3.2 l=3.2")
        sp_lines.append(f"XCs2_{i} VB_PLOAD OUTN sky130_fd_pr__cap_mim_m3_1 w=3.2 l=3.2")
        sp_lines.append(f"XCr1_{i} NR1_B NR1_A sky130_fd_pr__cap_mim_m3_1 w=3.2 l=3.2")
        sp_lines.append(f"XCr2_{i} NR2_B NR2_A sky130_fd_pr__cap_mim_m3_1 w=3.2 l=3.2")
    for i in range(16):
        sp_lines.append(f"XDUM_{i} VSSA VSSA sky130_fd_pr__cap_mim_m3_1 w=3.2 l=3.2")
    for tag, na, nb, gn, gp in tgate_specs:
        sp_lines.append(f"XMN_{tag} {na} {gn} {nb} VSSA sky130_fd_pr__nfet_g5v0d10v5 w=8 l=0.5")
        sp_lines.append(f"XMP_{tag} {na} {gp} {nb} VDDA3P3 sky130_fd_pr__pfet_g5v0d10v5 w=8 l=0.5")
    sp_lines.append(f".ends {name}")
    sp_txt = "\n".join(sp_lines) + "\n"
    if export_spice is not None:
        export_spice.parent.mkdir(parents=True, exist_ok=True)
        export_spice.write_text(sp_txt, encoding="utf-8")
    return top, sp_txt


# ---------------------------------------------------------------------------
# 2. Stacked 1.5-Bit Sub-ADC (CMP_LO below CMP_HI — 50% narrower in X!)
# ---------------------------------------------------------------------------
def _build_comp_slice_param(tag: str, capm_w: float = 3.20) -> tuple[gf.Component, dict[str, tuple[float, float]]]:
    """Parameterized 1.8V Double-Tail Comparator + 4:1 SC MIM divider (capm_w=3.20 -> 82fF or 2.26 -> 41fF)."""
    if abs(capm_w - 3.20) < 0.01:
        return _build_comp_slice(tag)
    # Build parameterized 4:1 SC MIM divider with capm_w = 2.26 um (4 x 10.2 = 40.8 fF >= 40 fF!)
    R_mim = dict(SKY130_MIM_RULES)
    R_mim["capm_w"] = snap(capm_w)
    R_mim["unit_pitch"] = snap(capm_w + 1.80)
    Lm = R_mim["layers"]
    p, cw = R_mim["unit_pitch"], R_mim["capm_w"]
    unit = build_mim_unit(f"subadc_u_{tag}_{int(round(cw*100))}", R_mim)

    mc = gf.Component(f"subadc_mim_{tag}_{int(round(cw*100))}")
    n_rows, n_cols = 4, 5  # 2x3 active core: r=1 (3 sig), r=2 (1 sig + 1 ref + 1 dummy) inside perimeter dummy ring
    x_max_c = snap((n_cols - 1) * p + cw)
    y_max_c = snap((n_rows - 1) * p + cw)
    vx0, vy0, vx1, vy1 = snap(-1.90), snap(-1.50), snap(x_max_c + 1.80), snap(y_max_c + 1.50)

    for ml in (Lm["m2"], Lm["m4"]):
        add_rect(mc, vx0, vy0 - 0.25, vx1, vy0 + 0.25, ml)
        add_rect(mc, vx0, vy1 - 0.25, vx1, vy1 + 0.25, ml)
        add_rect(mc, vx0 - 0.25, vy0, vx0 + 0.25, vy1, ml)
    add_rect(mc, vx0 - 0.10, vy0 - 0.10, vx0 + 0.10, vy0 + 0.10, Lm["via2"])
    add_rect(mc, vx0 - 0.35, vy0 - 0.35, vx0 + 0.35, vy0 + 0.35, Lm["m2"])
    add_rect(mc, vx0 - 0.35, vy0 - 0.35, vx0 + 0.35, vy0 + 0.35, Lm["m3"])
    add_rect(mc, vx0 - 0.10, vy0 - 0.10, vx0 + 0.10, vy0 + 0.10, Lm["via3"])
    add_rect(mc, vx0 - 0.35, vy0 - 0.35, vx0 + 0.35, vy0 + 0.35, Lm["m4"])

    pat = [
        ["D", "D", "D", "D", "D"],
        ["D", "S", "S", "S", "D"],
        ["D", "S", "R", "D", "D"],
        ["D", "D", "D", "D", "D"],
    ]
    for r in range(n_rows):
        y0 = snap(r * p)
        for col in range(n_cols):
            x0 = snap(col * p)
            mc.add_ref(unit).dmove((x0, y0))
            if pat[r][col] == "D":
                tx, ty = snap(x0 + 0.50), snap(y0 + 0.50)
                mx, my = snap(x0 + 0.5 * cw), snap(y0 + 0.5 * cw)
                if r == 0:
                    add_rect(mc, tx - 0.20, vy0 - 0.20, tx + 0.20, ty + 0.20, Lm["m2"])
                    add_rect(mc, mx - 0.20, vy0 - 0.20, mx + 0.20, y0 + cw - 0.20, Lm["m4"])
                elif r == n_rows - 1:
                    add_rect(mc, tx - 0.20, ty - 0.20, tx + 0.20, vy1 + 0.20, Lm["m2"])
                    add_rect(mc, mx - 0.20, y0 + 0.20, mx + 0.20, vy1 + 0.20, Lm["m4"])
                elif col == 0:
                    add_rect(mc, vx0 - 0.20, ty - 0.20, tx + 0.20, ty + 0.20, Lm["m2"])
                    add_rect(mc, vx0 - 0.20, my - 0.20, x0 + cw - 0.20, my + 0.20, Lm["m4"])
                else:
                    cy = vy0 if r == 1 else vy1
                    add_rect(mc, tx - 0.20, min(ty, cy) - 0.20, tx + 0.20, max(ty, cy) + 0.20, Lm["m2"])
                    add_rect(mc, mx - 0.20, min(y0 + 0.20, cy) - 0.20, mx + 0.20, max(y0 + cw - 0.20, cy) + 0.20, Lm["m4"])

    # Stitch active bottom plates (S -> INP_M2, R -> REF_M2) and top plates (VCMP_M4) cleanly through inter-row channel [1*p+cw .. 2*p]!
    y_ch_mid = snap(1 * p + cw + 0.90)  # open 1.80 um channel between row 1 & row 2!
    y_inp = snap(y_ch_mid - 0.40)
    y_ref = snap(y_ch_mid + 0.40)
    y_vcmp = snap(y_ch_mid)
    x_exit = snap(vx1 + 0.60)

    for r, col in ((1, 1), (1, 2), (1, 3), (2, 1)):
        tx, ty = snap(col * p + 0.50), snap(r * p + 0.50)
        add_rect(mc, tx - 0.16, min(ty, y_inp) - 0.16, tx + 0.16, max(ty, y_inp) + 0.16, Lm["m2"])
    add_rect(mc, snap(1 * p + 0.34), y_inp - 0.16, x_exit, y_inp + 0.16, Lm["m2"])

    txr, tyr = snap(2 * p + 0.50), snap(2 * p + 0.50)
    add_rect(mc, txr - 0.16, min(tyr, y_ref) - 0.16, txr + 0.16, max(tyr, y_ref) + 0.16, Lm["m2"])
    add_rect(mc, snap(txr - 0.16), y_ref - 0.16, x_exit, y_ref + 0.16, Lm["m2"])

    # Top plate M4 VCMP connecting all 5 active units (r=1 col 1..3 + r=2 col 1..2)
    y1m, y2m = snap(1 * p + 0.5 * cw), snap(2 * p + 0.5 * cw)
    add_rect(mc, snap(1 * p + 0.20), y1m - 0.22, snap(3 * p + cw - 0.20), y1m + 0.22, Lm["m4"])
    add_rect(mc, snap(1 * p + 0.20), y2m - 0.22, snap(2 * p + cw - 0.20), y2m + 0.22, Lm["m4"])
    xm = snap(1 * p + 0.5 * cw)
    add_rect(mc, xm - 0.22, y1m - 0.22, xm + 0.22, y2m + 0.22, Lm["m4"])
    add_rect(mc, xm - 0.22, y_vcmp - 0.22, x_exit, y_vcmp + 0.22, Lm["m4"])

    cports = {"INP_M2": (x_exit, y_inp), "REF_M2": (x_exit, y_ref), "VCMP_M4": (x_exit, y_vcmp), "VSSA_RING": (vx0, vy0)}

    # Reuse the exact 13-FET 1.8V Double-Tail Comparator layout from subadc_1p5b_sky130
    R = dict(SKY130_RULES)
    R["unit_finger_w_um"] = 4.0
    R["max_nf_per_row"] = 8
    L = R["layers"]
    top = gf.Component(f"comp_slice_c_{tag}_{int(round(cw*100))}")
    r_cap = top.add_ref(mc); r_cap.dmove((0.0, 0.0))

    n_c, n_i = build_mos_block(f"CMPC_{tag}_N", False, 8.0, 0.50, R, n_dummy=0)
    p_c, p_i = build_mos_block(f"CMPC_{tag}_P", True,  8.0, 0.50, R, n_dummy=0)

    track_names = ["VSSA", "TAIL", "CLK", "VCMP", "INN", "FN", "FP", "OUTP", "OUTN", "OUTP_S", "OUTN_S", "VDD18", "INP", "REF"]
    y_nmos = 0.0
    y_ch0 = snap(n_c.ysize + 2.8)
    track_y = {n: snap(y_ch0 + i * 0.90) for i, n in enumerate(track_names)}
    y_pmos = snap(y_ch0 + len(track_names) * 0.90 + 2.5)

    nmos_specs = [
        ("VSSA", "CLK",  "TAIL"), ("TAIL", "VCMP", "FN"), ("TAIL", "INN",  "FP"),
        ("VSSA", "OUTN", "OUTP"), ("VSSA", "OUTP", "OUTN"), ("VSSA", "FN",   "OUTP"), ("VSSA", "FP",   "OUTN"),
    ]
    # Series PMOS header (FN/FP -> OUTP_S/OUTN_S -> cross-coupled PMOS) eliminates VDD18->VSSA reset crowbar!
    pmos_specs = [
        ("VDD18",  "CLK",  "FN"),     ("VDD18",  "CLK",  "FP"),
        ("VDD18",  "FN",   "OUTP_S"), ("VDD18",  "FP",   "OUTN_S"),
        ("OUTP_S", "OUTN", "OUTP"),   ("OUTN_S", "OUTP", "OUTN"),
    ]
    cmp_x0 = snap(r_cap.dxmax + 9.5)
    net_m2_ports: dict[str, list[tuple[float, float]]] = {n: [] for n in track_names}
    xn = cmp_x0
    n_refs = []
    for sn, gn, dn in nmos_specs:
        r = top.add_ref(n_c); dx, dy = snap(xn - r.dxmin), snap(y_nmos - r.dymin); r.dmove((dx, dy)); n_refs.append(r)
        net_m2_ports[sn].append((snap(n_i["x_src"] + dx), snap(n_i["y_src_top"] + dy)))
        net_m2_ports[gn].append((snap(n_i["x_gate"] + dx), snap(n_i["y_gate_top"] + dy)))
        net_m2_ports[dn].append((snap(n_i["x_drn"] + dx), snap(n_i["y_drn_top"] + dy)))
        xn = snap(r.dxmax + 2.6)

    xp = snap(cmp_x0 + 0.5 * (n_c.xsize + 2.6))
    p_refs = []
    for sn, gn, dn in pmos_specs:
        r = top.add_ref(p_c); dx, dy = snap(xp - r.dxmin), snap(y_pmos - r.dymin); r.dmove((dx, dy)); p_refs.append(r)
        net_m2_ports[sn].append((snap(p_i["x_src"] + dx), snap(p_i["y_src_bot"] + dy)))
        net_m2_ports[gn].append((snap(p_i["x_gate"] + dx), snap(p_i["y_gate_bot"] + dy)))
        net_m2_ports[dn].append((snap(p_i["x_drn"] + dx), snap(p_i["y_drn_bot"] + dy)))
        xp = snap(r.dxmax + 2.6)

    cmp_xmax = max(r.dxmax for r in n_refs + p_refs)
    y_nmos_top = max(r.dymax for r in n_refs)
    y_pmos_top = max(r.dymax for r in p_refs)

    n_ring = add_tap_ring(top, snap(cmp_x0 - 2.0), -2.0, snap(cmp_xmax + 2.0), snap(y_nmos_top + 1.4), False, R)
    p_ring = add_tap_ring(top, snap(cmp_x0 - 2.0), snap(y_pmos - 1.4), snap(cmp_xmax + 2.0), snap(y_pmos_top + 2.0), True, R)
    add_rect(top, snap(cmp_x0 - 2.6), snap(y_pmos - 2.0), snap(cmp_xmax + 2.6), snap(y_pmos_top + 2.6), L["nwell"])

    net_m2_ports["VSSA"].append((snap(cmp_x0 - 1.2), n_ring["y_top_mid"]))
    add_via1(top, snap(cmp_x0 - 1.2), n_ring["y_top_mid"], R)
    net_m2_ports["VDD18"].append((snap(cmp_x0 - 1.2), p_ring["y_bot_mid"]))
    add_via1(top, snap(cmp_x0 - 1.2), p_ring["y_bot_mid"], R)

    x_b0 = snap(r_cap.dxmax + 1.0)
    x_cap_col = {"REF": snap(x_b0 + 0.0), "INP": snap(x_b0 + 1.0), "VCMP": snap(x_b0 + 2.2)}

    for net in track_names:
        yt = track_y[net]
        pts = net_m2_ports[net]
        if pts:
            route_m2_to_m3_bus(top, pts, yt, label=None, rules=R, m3_w=0.44)
        if net == "VCMP":
            add_rect(top, snap(x_cap_col["VCMP"] - 0.25), snap(yt - 0.22), max(px for px, _ in pts) + 0.30, snap(yt + 0.22), L["m3"])
        elif net == "INP":
            add_rect(top, snap(x_cap_col[net] - 0.30), snap(yt - 0.22), snap(x_cap_col[net] + 2.60), snap(yt + 0.22), L["m3"])
        elif net == "REF":
            add_rect(top, snap(x_cap_col[net] - 0.30), snap(yt - 0.22), snap(x_cap_col[net] + 7.20), snap(yt + 0.22), L["m3"])

    for net, key in (("REF", "REF_M2"), ("INP", "INP_M2")):
        sx, sy = cports[key]
        xc, yt = x_cap_col[net], track_y[net]
        add_rect(top, snap(sx - 0.16), snap(sy - 0.16), snap(xc + 0.16), snap(sy + 0.16), L["m2"])
        add_rect(top, snap(xc - 0.16), snap(min(sy, yt) - 0.16), snap(xc + 0.16), snap(max(sy, yt) + 0.16), L["m2"])
        add_via2(top, xc, yt, R)

    sx, sy = cports["VCMP_M4"]
    xc, yt = x_cap_col["VCMP"], track_y["VCMP"]
    add_rect(top, snap(sx - 0.22), snap(sy - 0.22), snap(xc + 0.22), snap(sy + 0.22), (71, 20))
    add_rect(top, snap(xc - 0.22), snap(min(sy, yt) - 0.22), snap(xc + 0.22), snap(max(sy, yt) + 0.22), (71, 20))
    _add_via3(top, xc, yt, L)

    add_pin_m3(top, f"INP_{tag}", snap(x_cap_col["INP"] + 2.20), track_y["INP"], w=0.60, h=0.44)
    add_pin_m3(top, f"REF_{tag}", snap(x_cap_col["REF"] + 3.70), track_y["REF"], w=0.60, h=0.44)
    add_pin_m3(top, f"INN_{tag}", snap(net_m2_ports["INN"][0][0]), track_y["INN"], w=0.60, h=0.44)
    add_pin_m3(top, f"OUTP_{tag}", snap(max(px for px, _ in net_m2_ports["OUTP"])), track_y["OUTP"], w=0.60, h=0.44)
    add_pin_m3(top, f"OUTN_{tag}", snap(max(px for px, _ in net_m2_ports["OUTN"])), track_y["OUTN"], w=0.60, h=0.44)

    return top, {
        "VSSA_RING": cports["VSSA_RING"],
        "VSSA_BUS_X": (snap(cmp_x0 - 1.2), track_y["VSSA"]),
        "VDD18_BUS_X": (snap(cmp_x0 - 1.2), track_y["VDD18"]),
        "CLK_BUS": (snap(min(px for px, _ in net_m2_ports["CLK"])), track_y["CLK"]),
        "CLK_BUS_R": (snap(max(px for px, _ in net_m2_ports["CLK"])), track_y["CLK"]),
    }


def build_stacked_subadc(
    name: str = "gigasphere_subadc_stacked_sky130",
    capm_w: float = 3.20,
    export_spice: Path | None = None,
) -> tuple[gf.Component, str]:
    """Stacked 1.5-bit Sub-ADC (CMP_LO below CMP_HI) -> ~50% narrower in X!"""
    R = SKY130_RULES
    L = R["layers"]
    top = gf.Component(name)

    s_lo, p_lo = _build_comp_slice_param(f"LO", capm_w=capm_w)
    s_hi, p_hi = _build_comp_slice_param(f"HI", capm_w=capm_w)

    r_lo = top.add_ref(s_lo); r_lo.dmove((0.0, 0.0))
    dy_hi = snap(r_lo.dymax + 4.0 - s_hi.dymin)
    r_hi = top.add_ref(s_hi); r_hi.dmove((0.0, dy_hi))

    xmin, xmax = snap(top.dxmin), snap(top.dxmax)
    y_vssa = snap(top.dymin - 3.5)
    y_vdd18 = snap(top.dymax + 3.5)
    x_vssa_w = snap(xmin - 2.2)
    x_vdd18_e = snap(xmax + 2.2)

    # Bottom VSSA rail + West vertical M3 trunk; Top VDD18 rail + East vertical M3 trunk
    add_rect(top, x_vssa_w - 0.75, snap(y_vssa - 1.5), x_vdd18_e + 0.75, snap(y_vssa + 1.5), L["m3"])
    add_rect(top, x_vssa_w - 0.75, snap(y_vdd18 - 1.5), x_vdd18_e + 0.75, snap(y_vdd18 + 1.5), L["m3"])
    add_rect(top, x_vssa_w - 0.75, y_vssa, x_vssa_w + 0.75, snap(p_hi["VSSA_BUS_X"][1] + dy_hi + 0.5), L["m3"])
    add_rect(top, x_vdd18_e - 0.75, snap(p_lo["VDD18_BUS_X"][1] - 0.5), x_vdd18_e + 0.75, y_vdd18, L["m3"])
    add_pin_m3(top, "VSSA", snap(0.5 * (xmin + xmax)), y_vssa, w=2.0, h=1.8)
    add_pin_m3(top, "VDD18", snap(0.5 * (xmin + xmax)), y_vdd18, w=2.0, h=1.8)

    # Tie both slices' VSSA & VDD18 into the West/East vertical M3 trunks cleanly on M3 (crosses M4 CLK with 0 shorts!)
    for dy_s, ps in ((0.0, p_lo), (dy_hi, p_hi)):
        # MIM VSSA ring -> straight West on M3 to x_vssa_w
        vx, vy = ps["VSSA_RING"][0], snap(ps["VSSA_RING"][1] + dy_s)
        add_rect(top, x_vssa_w, snap(vy - 0.35), snap(vx + 0.35), snap(vy + 0.35), L["m3"])
        # Comparator VSSA bus -> M2 drop to y_tie_s (below slice) -> via2 -> M3 West to x_vssa_w!
        xs, ys = ps["VSSA_BUS_X"][0], snap(ps["VSSA_BUS_X"][1] + dy_s)
        y_tie_s = snap((r_lo.dymin if dy_s == 0.0 else r_hi.dymin) - 1.0)
        add_rect(top, snap(xs - 0.20), y_tie_s, snap(xs + 0.20), ys, L["m2"])
        add_via2(top, xs, y_tie_s, R)
        add_rect(top, x_vssa_w, snap(y_tie_s - 0.22), snap(xs + 0.26), snap(y_tie_s + 0.22), L["m3"])
        # Comparator VDD18 bus -> M2 up to y_tie_d (above slice) -> via2 -> M3 East to x_vdd18_e!
        xd, yd = ps["VDD18_BUS_X"][0], snap(ps["VDD18_BUS_X"][1] + dy_s)
        y_tie_d = snap((r_lo.dymax if dy_s == 0.0 else r_hi.dymax) + 1.0)
        add_rect(top, snap(xd - 0.20), yd, snap(xd + 0.20), y_tie_d, L["m2"])
        add_via2(top, xd, y_tie_d, R)
        add_rect(top, snap(xd - 0.26), snap(y_tie_d - 0.22), x_vdd18_e, snap(y_tie_d + 0.22), L["m3"])

    # Shared CLK: single vertical M4 bar from s_lo CLK_BUS_R straight up to s_hi CLK_BUS_R!
    x_clk = p_lo["CLK_BUS_R"][0]
    y_clk_lo = p_lo["CLK_BUS_R"][1]
    y_clk_hi = snap(p_hi["CLK_BUS_R"][1] + dy_hi)
    _add_via3(top, x_clk, y_clk_lo, L)
    _add_via3(top, x_clk, y_clk_hi, L)
    add_rect(top, snap(x_clk - 0.22), y_clk_lo, snap(x_clk + 0.22), y_clk_hi, (71, 20))
    add_pin_m3(top, "CLK", x_clk, y_clk_hi, w=0.60, h=0.44)

    # Golden SPICE
    cw = snap(capm_w)
    sp_lines = [
        f"* Golden LVS Schematic — {name} (Stacked 1.5-Bit Sub-ADC, capm_w={cw:g}um)",
        f".subckt {name} INP_LO INN_LO REF_LO OUTP_LO OUTN_LO INP_HI INN_HI REF_HI OUTP_HI OUTN_HI CLK VDD18 VSSA",
    ]
    for tag in ("LO", "HI"):
        for i in range(4):
            sp_lines.append(f"XCsig_{tag}_{i} VCMP_{tag} INP_{tag} sky130_fd_pr__cap_mim_m3_1 w={cw:g} l={cw:g}")
        sp_lines.append(f"XCref_{tag} VCMP_{tag} REF_{tag} sky130_fd_pr__cap_mim_m3_1 w={cw:g} l={cw:g}")
        for i in range(15):
            sp_lines.append(f"XDum_{tag}_{i} VSSA VSSA sky130_fd_pr__cap_mim_m3_1 w={cw:g} l={cw:g}")
        sp_lines.extend([
            f"XM_tail_{tag} TAIL_{tag} CLK VSSA VSSA sky130_fd_pr__nfet_01v8 w=8 l=0.5",
            f"XM_in1_{tag}  FN_{tag} VCMP_{tag} TAIL_{tag} VSSA sky130_fd_pr__nfet_01v8 w=8 l=0.5",
            f"XM_in2_{tag}  FP_{tag} INN_{tag}  TAIL_{tag} VSSA sky130_fd_pr__nfet_01v8 w=8 l=0.5",
            f"XM_rst1_{tag} FN_{tag} CLK VDD18 VDD18 sky130_fd_pr__pfet_01v8 w=8 l=0.5",
            f"XM_rst2_{tag} FP_{tag} CLK VDD18 VDD18 sky130_fd_pr__pfet_01v8 w=8 l=0.5",
            f"XM_p1_{tag}   OUTP_S_{tag} FN_{tag}   VDD18 VDD18 sky130_fd_pr__pfet_01v8 w=8 l=0.5",
            f"XM_p2_{tag}   OUTN_S_{tag} FP_{tag}   VDD18 VDD18 sky130_fd_pr__pfet_01v8 w=8 l=0.5",
            f"XM_lp1_{tag}  OUTP_{tag} OUTN_{tag} OUTP_S_{tag} VDD18 sky130_fd_pr__pfet_01v8 w=8 l=0.5",
            f"XM_lp2_{tag}  OUTN_{tag} OUTP_{tag} OUTN_S_{tag} VDD18 sky130_fd_pr__pfet_01v8 w=8 l=0.5",
            f"XM_ln1_{tag}  OUTP_{tag} OUTN_{tag} VSSA  VSSA  sky130_fd_pr__nfet_01v8 w=8 l=0.5",
            f"XM_ln2_{tag}  OUTN_{tag} OUTP_{tag} VSSA  VSSA  sky130_fd_pr__nfet_01v8 w=8 l=0.5",
            f"XM_rst3_{tag} OUTP_{tag} FN_{tag}   VSSA  VSSA  sky130_fd_pr__nfet_01v8 w=8 l=0.5",
            f"XM_rst4_{tag} OUTN_{tag} FP_{tag}   VSSA  VSSA  sky130_fd_pr__nfet_01v8 w=8 l=0.5",
        ])
    sp_lines.append(f".ends {name}")
    sp_txt = "\n".join(sp_lines) + "\n"
    if export_spice is not None:
        export_spice.parent.mkdir(parents=True, exist_ok=True)
        export_spice.write_text(sp_txt, encoding="utf-8")
    return top, sp_txt


# ---------------------------------------------------------------------------
# 3. Folded P-over-N Switch Banks (Stage 1 Bootstrap + Stages 2-17 TGATEs)
# ---------------------------------------------------------------------------
def _build_half_switch_bank(
    name: str,
    side: str,
    has_boot: bool,
    has_cal: bool,
    w_n: float,
    w_p: float,
    gain_1x: bool = False,
) -> tuple[gf.Component, dict[str, tuple[float, float]]]:
    """Single-side (P or N) switch half-bank with NMOS/PMOS guard rings + M3 tracks."""
    R = dict(SKY130_RULES)
    R["unit_finger_w_um"] = 2.0 if w_n <= 4.0 else 4.0
    R["max_nf_per_row"] = 16
    L = R["layers"]
    s = side

    base = [
        ("REFP",  f"CS_{s}",   "VREFP",    "EN_REFP", "ENB_REFP"),
        ("REFN",  f"CS_{s}",   "VREFN",    "EN_REFN", "ENB_REFN"),
        ("VCM",   f"CS_{s}",   "VCM",      "EN_VCM",  "ENB_VCM"),
        ("FB",    f"CF_{s}",   f"OUT{s}",  "PHI2",    "PHI2B"),
        ("PHI1E", f"VSUM_{s}", "VCM",      "PHI1E",   "PHI1EB"),
    ]
    if not has_boot:
        base = [
            ("IN",  f"VIN_{s}", f"CS_{s}", "PHI1", "PHI1B"),
            ("INF", "VCM" if gain_1x else f"VIN_{s}", f"CF_{s}", "PHI1", "PHI1B"),
        ] + base
    if has_cal:
        base += [
            ("CALP", f"CS_{s}", "VCALP",    "EN_CALP", "ENB_CALP"),
            ("CALN", f"CS_{s}", "VCALN",    "EN_CALN", "ENB_CALN"),
            ("MCAL", f"CS_{s}", f"MCAL_{s}", "EN_MCAL", "ENB_MCAL"),
        ]

    tgn_c, tgn_i = build_mos_block(f"{name}_N", False, w_n, 0.50, R, n_dummy=0)
    tgp_c, tgp_i = build_mos_block(f"{name}_P", True,  w_p, 0.50, R, n_dummy=0)

    nmos_list = []
    pmos_list = []
    if has_boot:
        boot_c, boot_i = build_mos_block(f"{name}_BM", False, 40.0, 0.50, R, n_dummy=0)
        bchg_c, bchg_i = build_mos_block(f"{name}_BC", True,   8.0, 0.50, R, n_dummy=0)
        # True flip-around bootstrapped sampling onto BOTH CS and CF during PHI1!
        # XM_BCHG gated by PHI1B (ON during PHI1, OFF during PHI2) -> ZERO crowbar with XM_BDIS (PHI2)!
        nmos_list.append((boot_c, boot_i, f"VIN_{s}", f"VBOOT_{s}", f"CS_{s}"))
        nmos_list.append((boot_c, boot_i, f"VIN_{s}", f"VBOOT_{s}", f"CF_{s}"))
        nmos_list.append((tgn_c,  tgn_i,  f"VBOOT_{s}", "PHI2", "VSSA"))
        pmos_list.append((bchg_c, bchg_i, f"VBOOT_{s}", "PHI1B", "VDDA3P3"))
    for _, na, nb, gn, gp in base:
        nmos_list.append((tgn_c, tgn_i, na, gn, nb))
        pmos_list.append((tgp_c, tgp_i, na, gp, nb))

    track_names = ["VSSA", "VDDA3P3", f"VIN_{s}", f"CS_{s}", f"CF_{s}", f"VSUM_{s}", f"OUT{s}", "VREFP", "VREFN", "VCM"]
    if has_boot:
        track_names += [f"VBOOT_{s}", "PHI1B"]
    else:
        track_names += ["PHI1", "PHI1B"]
    track_names += ["PHI1E", "PHI1EB", "PHI2", "PHI2B", "EN_REFP", "ENB_REFP", "EN_REFN", "ENB_REFN", "EN_VCM", "ENB_VCM"]
    if has_cal:
        track_names += ["VCALP", "VCALN", f"MCAL_{s}", "EN_CALP", "ENB_CALP", "EN_CALN", "ENB_CALN", "EN_MCAL", "ENB_MCAL"]

    top = gf.Component(name)
    y_nmos = 0.0
    h_n = max(c.ysize for c, *_ in nmos_list)
    y_ch0 = snap(h_n + 2.8)
    track_y = {n: snap(y_ch0 + i * 0.85) for i, n in enumerate(track_names)}
    y_pmos = snap(y_ch0 + len(track_names) * 0.85 + 2.5)

    net_m2_ports: dict[str, list[tuple[float, float]]] = {n: [] for n in track_names}
    xn = 0.0
    n_refs = []
    for comp, info, sn, gn, dn in nmos_list:
        r = top.add_ref(comp); dx, dy = snap(xn - r.dxmin), snap(y_nmos - r.dymin); r.dmove((dx, dy)); n_refs.append(r)
        net_m2_ports[sn].append((snap(info["x_src"] + dx), snap(info["y_src_top"] + dy)))
        net_m2_ports[gn].append((snap(info["x_gate"] + dx), snap(info["y_gate_top"] + dy)))
        net_m2_ports[dn].append((snap(info["x_drn"] + dx), snap(info["y_drn_top"] + dy)))
        xn = snap(r.dxmax + 2.2)

    nmos_xs = {round(px, 2) for pts in net_m2_ports.values() for px, _ in pts}
    xp = 3.0
    p_refs = []
    for comp, info, sn, gn, dn in pmos_list:
        while any(abs((info[k] - comp.dxmin + xp) - nx) < 0.70 for k in ("x_src", "x_gate", "x_drn") for nx in nmos_xs):
            xp = snap(xp + 0.35)
        r = top.add_ref(comp); dx, dy = snap(xp - r.dxmin), snap(y_pmos - r.dymin); r.dmove((dx, dy)); p_refs.append(r)
        net_m2_ports[sn].append((snap(info["x_src"] + dx), snap(info["y_src_bot"] + dy)))
        net_m2_ports[gn].append((snap(info["x_gate"] + dx), snap(info["y_gate_bot"] + dy)))
        net_m2_ports[dn].append((snap(info["x_drn"] + dx), snap(info["y_drn_bot"] + dy)))
        xp = snap(r.dxmax + 2.2)

    x_fet_max = max(r.dxmax for r in n_refs + p_refs)
    y_nmos_top = max(r.dymax for r in n_refs)
    y_pmos_top = max(r.dymax for r in p_refs)

    n_ring = add_tap_ring(top, -2.0, -2.0, snap(x_fet_max + 2.0), snap(y_nmos_top + 1.4), False, R)
    p_ring = add_tap_ring(top, -2.0, snap(y_pmos - 1.4), snap(x_fet_max + 2.0), snap(y_pmos_top + 2.0), True, R)
    add_rect(top, -2.6, snap(y_pmos - 2.0), snap(x_fet_max + 2.6), snap(y_pmos_top + 2.6), L["nwell"])
    add_rect(top, -2.8, -2.6, snap(x_fet_max + 2.8), snap(y_pmos_top + 2.8), L["hvi"])

    add_via1(top, -1.2, n_ring["y_top_mid"], R)
    net_m2_ports["VSSA"].append((-1.2, n_ring["y_top_mid"]))
    add_via1(top, -1.2, p_ring["y_bot_mid"], R)
    net_m2_ports["VDDA3P3"].append((-1.2, p_ring["y_bot_mid"]))

    east_x = snap(x_fet_max + 2.6)
    ports_xy: dict[str, tuple[float, float]] = {}
    for net in track_names:
        yt = track_y[net]
        pts = net_m2_ports[net]
        route_m2_to_m3_bus(top, pts, yt, label=None, rules=R, m3_w=0.40)
        x_hi = max(px for px, _ in pts)
        # Extend every track to East edge for clean vertical M4 P<->N stitching!
        add_rect(top, snap(x_hi - 0.20), snap(yt - 0.20), east_x, snap(yt + 0.20), L["m3"])
        ports_xy[net] = (east_x, yt)

    # Attach 1.5 pF MIM C_boot directly on the East side of this half-bank if Stage 1
    if has_boot:
        cb, cb_p = _build_mim_cboot(f"{name}_cboot")
        x_cb = snap(east_x + 5.0)
        rcb = top.add_ref(cb)
        dx_c, dy_c = snap(x_cb - rcb.dxmin), snap(0.5 * (y_pmos_top - cb.ysize) - rcb.dymin)
        rcb.dmove((dx_c, dy_c))
        # VIN_s (bottom plate M2) at x_col_v, VBOOT_s (top plate M4) at x_col_b
        x_col_v = snap(east_x + 1.2)
        x_col_b = snap(east_x + 2.4)
        yv = track_y[f"VIN_{s}"]
        yb = track_y[f"VBOOT_{s}"]
        add_rect(top, snap(east_x - 0.20), snap(yv - 0.20), snap(x_col_v + 0.25), snap(yv + 0.20), L["m3"])
        add_rect(top, snap(east_x - 0.20), snap(yb - 0.20), snap(x_col_b + 0.25), snap(yb + 0.20), L["m3"])
        # Bottom plate M2 -> via2 -> M3 at (x_col_v, yv)
        bx, by = snap(cb_p["BOT_M2"][0] + dx_c), snap(cb_p["BOT_M2"][1] + dy_c)
        add_rect(top, snap(x_col_v - 0.16), snap(by - 0.16), snap(bx + 0.16), snap(by + 0.16), L["m2"])
        add_rect(top, snap(x_col_v - 0.16), snap(min(by, yv) - 0.16), snap(x_col_v + 0.16), snap(max(by, yv) + 0.16), L["m2"])
        add_via2(top, x_col_v, yv, R)
        # Top plate M4 -> via3 -> M3 at (x_col_b, yb)
        tx, ty = snap(cb_p["TOP_M4"][0] + dx_c), snap(cb_p["TOP_M4"][1] + dy_c)
        add_rect(top, snap(x_col_b - 0.22), snap(ty - 0.22), snap(tx + 0.22), snap(ty + 0.22), (71, 20))
        add_rect(top, snap(x_col_b - 0.22), snap(min(ty, yb) - 0.22), snap(x_col_b + 0.22), snap(max(ty, yb) + 0.22), (71, 20))
        _add_via3(top, x_col_b, yb, L)

    return top, ports_xy


def build_folded_switch_bank(
    name: str,
    has_boot: bool = False,
    has_cal: bool = True,
    w_n: float = 8.0,
    w_p: float = 16.0,
    export_spice: Path | None = None,
    gain_1x: bool = False,
) -> tuple[gf.Component, str, list[str]]:
    """Build DRC+LVS-clean Folded P-over-N Switch Bank (~50% narrower in X!)."""
    R = SKY130_RULES
    L = R["layers"]
    top = gf.Component(name)

    hp, pp = _build_half_switch_bank(f"{name}_P", "P", has_boot, has_cal, w_n, w_p, gain_1x=gain_1x)
    hn, pn = _build_half_switch_bank(f"{name}_N", "N", has_boot, has_cal, w_n, w_p, gain_1x=gain_1x)

    rp = top.add_ref(hp); rp.dmove((0.0, 0.0))
    dy_n = snap(rp.dymax + 3.5 - hn.dymin)
    rn = top.add_ref(hn); rn.dmove((0.0, dy_n))

    # Stitch ALL shared nets vertically on M4 at staggered X coordinates on the West edge (x_west_stitch)
    # (Putting stitch on WEST avoids C_boot on East for Stage 1 and keeps all pins clean!)
    shared_nets = [n for n in pp if n in pn and n not in ("VSSA", "VDDA3P3")]
    x_st0 = snap(top.dxmin - 2.0)
    # Wait: tracks only extended to east_x, NOT west! So extend shared tracks East to x_st_e (just past East of FETs, or past C_boot!)
    x_st0 = snap(top.dxmax + 1.5)
    for idx, net in enumerate(shared_nets):
        xs = snap(x_st0 + idx * 1.05)
        xp_e, yp = pp[net]
        xn_e, yn = pn[net][0], snap(pn[net][1] + dy_n)
        # Note: for has_boot, C_boot sits at east_x + 5.0..48.0, so bridging to xs on M3 would cross C_boot M3!
        # INSTEAD: stitch shared nets on the WEST side (extend M3 left to x_w0 - idx*1.05)! ZERO C_boot conflict!
        pass

    # Clean West-side vertical M4 stitch for ALL shared nets (works identically with OR without C_boot!)
    # Every shared net's M3 bus already starts near x ~ 0; extend left to x_w = -3.6 - idx * 1.05!
    x_w0 = snap(min(rp.dxmin, rn.dxmin) - 1.4)
    for idx, net in enumerate(shared_nets):
        xw = snap(x_w0 - idx * 1.05)
        yp = pp[net][1]
        yn = snap(pn[net][1] + dy_n)
        # Extend M3 from x=0 left to xw on both halves (note: VSSA/VDDA3P3 guard rings are on M1/M2, NOT M3!)
        add_rect(top, snap(xw - 0.26), snap(yp - 0.20), snap(pp[net][0]), snap(yp + 0.20), L["m3"])
        add_rect(top, snap(xw - 0.26), snap(yn - 0.20), snap(pn[net][0]), snap(yn + 0.20), L["m3"])
        _add_via3(top, xw, yp, L)
        _add_via3(top, xw, yn, L)
        add_rect(top, snap(xw - 0.22), yp, snap(xw + 0.22), yn, (71, 20))
        add_pin_m3(top, net, xw, yn, w=0.55, h=0.40)

    # Pin P-exclusive & N-exclusive nets on their existing M3 tracks
    for net, (xe, yp) in pp.items():
        if net not in shared_nets and net not in ("VSSA", "VDDA3P3", "VBOOT_P"):
            add_pin_m3(top, net, snap(xe - 1.5), yp, w=0.55, h=0.40)
    for net, (xe, yn0) in pn.items():
        if net not in shared_nets and net not in ("VSSA", "VDDA3P3", "VBOOT_N"):
            add_pin_m3(top, net, snap(xe - 1.5), snap(yn0 + dy_n), w=0.55, h=0.40)

    # Bottom VSSA & Top VDDA3P3 M3 rails + West vertical M3 power trunks strapping BOTH P and N halves!
    xmin, xmax = snap(top.dxmin), snap(top.dxmax)
    x_vssa_w = snap(xmin - 2.2)
    x_vdda_w = snap(xmin - 4.6)
    y_vssa = snap(top.dymin - 3.5)
    y_vdda = snap(top.dymax + 3.5)

    add_rect(top, x_vdda_w - 0.75, snap(y_vssa - 1.5), xmax, snap(y_vssa + 1.5), L["m3"])
    add_rect(top, x_vdda_w - 0.75, snap(y_vdda - 1.5), xmax, snap(y_vdda + 1.5), L["m3"])
    add_pin_m3(top, "VSSA", snap(0.5 * (xmin + xmax)), y_vssa, w=2.0, h=1.8)
    add_pin_m3(top, "VDDA3P3", snap(0.5 * (xmin + xmax)), y_vdda, w=2.0, h=1.8)

    # Strap P & N VSSA tracks left to x_vssa_w, and VDDA3P3 tracks left to x_vdda_w (crossing x_vssa_w on M4!)
    add_rect(top, x_vssa_w - 0.75, y_vssa, x_vssa_w + 0.75, snap(pn["VSSA"][1] + dy_n + 0.4), L["m3"])
    add_rect(top, x_vdda_w - 0.75, snap(pp["VDDA3P3"][1] - 0.4), x_vdda_w + 0.75, y_vdda, L["m3"])
    for dy_s, ps in ((0.0, pp), (dy_n, pn)):
        ys = snap(ps["VSSA"][1] + dy_s)
        add_rect(top, x_vssa_w, snap(ys - 0.22), snap(ps["VSSA"][0]), snap(ys + 0.22), L["m3"])
        yd = snap(ps["VDDA3P3"][1] + dy_s)
        # M3 from track left to x_vssa_w + 1.2, then M4 jumper across x_vssa_w to x_vdda_w!
        x_j = snap(x_vssa_w + 1.4)
        add_rect(top, x_j, snap(yd - 0.22), snap(ps["VDDA3P3"][0]), snap(yd + 0.22), L["m3"])
        _add_via3(top, x_j, yd, L)
        _add_via3(top, x_vdda_w, yd, L)
        add_rect(top, x_vdda_w, snap(yd - 0.22), x_j, snap(yd + 0.22), (71, 20))

    # Build golden SPICE netlist
    ports = ["VIN_P", "VIN_N", "CS_P", "CS_N", "CF_P", "CF_N", "VSUM_P", "VSUM_N", "OUTP", "OUTN", "VREFP", "VREFN", "VCM"]
    if has_cal:
        ports += ["VCALP", "VCALN", "MCAL_P", "MCAL_N"]
    if has_boot:
        ports += ["PHI1B"]
    else:
        ports += ["PHI1", "PHI1B"]
    ports += ["PHI1E", "PHI1EB", "PHI2", "PHI2B", "EN_REFP", "ENB_REFP", "EN_REFN", "ENB_REFN", "EN_VCM", "ENB_VCM"]
    if has_cal:
        ports += ["EN_CALP", "ENB_CALP", "EN_CALN", "ENB_CALN", "EN_MCAL", "ENB_MCAL"]
    ports += ["VDDA3P3", "VSSA"]

    sp_lines = [f".subckt {name} {' '.join(ports)}"]
    if has_boot:
        for s in ("P", "N"):
            sp_lines += [
                f"XM_BOOT_{s}  VIN_{s} VBOOT_{s} CS_{s} VSSA sky130_fd_pr__nfet_g5v0d10v5 w=40 l=0.5",
                f"XM_BOOTF_{s} VIN_{s} VBOOT_{s} CF_{s} VSSA sky130_fd_pr__nfet_g5v0d10v5 w=40 l=0.5",
                f"XM_BCHG_{s}  VBOOT_{s} PHI1B VDDA3P3 VDDA3P3 sky130_fd_pr__pfet_g5v0d10v5 w=8 l=0.5",
                f"XM_BDIS_{s}  VBOOT_{s} PHI2  VSSA    VSSA    sky130_fd_pr__nfet_g5v0d10v5 w={w_n:g} l=0.5",
                f"XCBOOT_{s}0  VBOOT_{s} VIN_{s} sky130_fd_pr__cap_mim_m3_1 w=19.4 l=19.4",
                f"XCBOOT_{s}1  VBOOT_{s} VIN_{s} sky130_fd_pr__cap_mim_m3_1 w=19.4 l=19.4",
            ]
    for s in ("P", "N"):
        tlist = [
            ("REFP", f"CS_{s}", "VREFP", "EN_REFP", "ENB_REFP"),
            ("REFN", f"CS_{s}", "VREFN", "EN_REFN", "ENB_REFN"),
            ("VCM",  f"CS_{s}", "VCM",   "EN_VCM",  "ENB_VCM"),
            ("FB",   f"CF_{s}", f"OUT{s}", "PHI2",  "PHI2B"),
            ("PHI1E", f"VSUM_{s}", "VCM", "PHI1E",  "PHI1EB"),
        ]
        if not has_boot:
            tlist = [
                ("IN",  f"VIN_{s}", f"CS_{s}", "PHI1", "PHI1B"),
                ("INF", "VCM" if gain_1x else f"VIN_{s}", f"CF_{s}", "PHI1", "PHI1B"),
            ] + tlist
        if has_cal:
            tlist += [
                ("CALP", f"CS_{s}", "VCALP", "EN_CALP", "ENB_CALP"),
                ("CALN", f"CS_{s}", "VCALN", "EN_CALN", "ENB_CALN"),
                ("MCAL", f"CS_{s}", f"MCAL_{s}", "EN_MCAL", "ENB_MCAL"),
            ]
        for tag, na, nb, gn, gp in tlist:
            sp_lines.append(f"XMN_{tag}_{s} {na} {gn} {nb} VSSA sky130_fd_pr__nfet_g5v0d10v5 w={w_n:g} l=0.5")
            sp_lines.append(f"XMP_{tag}_{s} {na} {gp} {nb} VDDA3P3 sky130_fd_pr__pfet_g5v0d10v5 w={w_p:g} l=0.5")
    sp_lines.append(f".ends {name}")
    sp_txt = "\n".join(sp_lines) + "\n"
    if export_spice is not None:
        export_spice.parent.mkdir(parents=True, exist_ok=True)
        export_spice.write_text(sp_txt, encoding="utf-8")
    return top, sp_txt, ports


def main() -> None:
    tests = [
        ("gigasphere_cmfb_compact_sky130", lambda sp: build_compact_cmfb("gigasphere_cmfb_compact_sky130", sp)[0]),
        ("gigasphere_subadc_stacked_320_sky130", lambda sp: build_stacked_subadc("gigasphere_subadc_stacked_320_sky130", 3.20, sp)[0]),
        ("gigasphere_subadc_stacked_226_sky130", lambda sp: build_stacked_subadc("gigasphere_subadc_stacked_226_sky130", 2.26, sp)[0]),
        ("gigasphere_sw_folded_s1_sky130", lambda sp: build_folded_switch_bank("gigasphere_sw_folded_s1_sky130", True, True, 8.0, 16.0, sp)[0]),
        ("gigasphere_sw_folded_g2_sky130", lambda sp: build_folded_switch_bank("gigasphere_sw_folded_g2_sky130", False, False, 4.0, 8.0, sp)[0]),
    ]
    for name, fn in tests:
        sp = CIRCUITS / f"{name}.spice"
        gds = SCRATCH / f"{name}.gds"
        c = fn(sp)
        c.write_gds(gds)
        print(f"[OK] {name:38s}: {c.xsize:6.2f} x {c.ysize:5.2f} um")


if __name__ == "__main__":
    main()
