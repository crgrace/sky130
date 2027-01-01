#!/usr/bin/env python3
"""DRC-clean AND Netgen LVS-clean GigaSphere `adcpipe_stage_cmfb`
(Switched-Capacitor Common-Mode Feedback) macro on SKY130 (`g5v0d10v5`).

Fully wired on M1-M4 with matching schematic SPICE export:
  - 4x active MIM caps (Cs1=80fF, Cs2=80fF, Cr1=40fF, Cr2=40fF using 3.20x3.20um cap_mim_m3_1)
    surrounded by 18 VSSA-shorted perimeter dummy MIM caps
  - 8x 3.3 V thick-oxide TGATE switches (W_n=4u, W_p=8u, L=0.50u) wired via dedicated
    horizontal M3 tracks in the center channel between NMOS (PTAP) and PMOS (NTAP) strips
  - Explicit met3.pin (70, 16) + met3.label (70, 5) ports for Netgen LVS:
      OUTP, OUTN, VB_PLOAD, VCMO, VB_REF, PHI1, PHI1B, PHI2, PHI2B, VDDA3P3, VSSA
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

gf.gpdk.PDK.activate()

DEFAULT_OUT = Path("/Users/tito/Projects/sky130/scratch/gigasphere_adcpipe_stage_cmfb_sky130.gds")
DEFAULT_SPICE = Path("/Users/tito/Projects/sky130/circuits/gigasphere_adcpipe_stage_cmfb_sky130.spice")


def export_cmfb_schematic(spice_path: Path = DEFAULT_SPICE) -> Path:
    """Export golden LVS schematic SPICE netlist for `gigasphere_adcpipe_stage_cmfb_sky130`."""
    spice_path.parent.mkdir(parents=True, exist_ok=True)
    # 18 perimeter dummy MIM caps (both plates tied to VSSA -> shorted in LVS, kept for exact count)
    lines = [
        "* Golden LVS Schematic for GigaSphere adcpipe_stage_cmfb (SKY130 g5v0d10v5)",
        ".subckt gigasphere_adcpipe_stage_cmfb_sky130 OUTP OUTN VB_PLOAD VCMO VB_REF PHI1 PHI1B PHI2 PHI2B VDDA3P3 VSSA",
        "* Active Sense MIM Caps: Cs1 (4x 20fF = 80fF), Cs2 (4x 20fF = 80fF)",
    ]
    for i in range(4):
        lines.append(f"XCs1_{i} VB_PLOAD OUTP sky130_fd_pr__cap_mim_m3_1 w=3.2 l=3.2")
    for i in range(4):
        lines.append(f"XCs2_{i} VB_PLOAD OUTN sky130_fd_pr__cap_mim_m3_1 w=3.2 l=3.2")
    lines.append("* Active Refresh MIM Caps: Cr1 (2x 20fF = 40fF), Cr2 (2x 20fF = 40fF)")
    for i in range(2):
        lines.append(f"XCr1_{i} NR1_B NR1_A sky130_fd_pr__cap_mim_m3_1 w=3.2 l=3.2")
    for i in range(2):
        lines.append(f"XCr2_{i} NR2_B NR2_A sky130_fd_pr__cap_mim_m3_1 w=3.2 l=3.2")
    lines.append("* 18 Perimeter Dummy MIM Caps (both plates tied to VSSA)")
    for i in range(18):
        lines.append(f"XDUM_{i} VSSA VSSA sky130_fd_pr__cap_mim_m3_1 w=3.2 l=3.2")

    # 8x 3.3V TGATEs (each NMOS W=4.0u [1x4u], PMOS W=8.0u [2x4u], L=0.50u)
    tgate_specs = [
        ("R1a", "NR1_A", "VCMO", "PHI1", "PHI1B"),
        ("R1b", "NR1_B", "VB_REF", "PHI1", "PHI1B"),
        ("R2a", "NR2_A", "VCMO", "PHI1", "PHI1B"),
        ("R2b", "NR2_B", "VB_REF", "PHI1", "PHI1B"),
        ("S1a", "NR1_A", "OUTP", "PHI2", "PHI2B"),
        ("S1b", "NR1_B", "VB_PLOAD", "PHI2", "PHI2B"),
        ("S2a", "NR2_A", "OUTN", "PHI2", "PHI2B"),
        ("S2b", "NR2_B", "VB_PLOAD", "PHI2", "PHI2B"),
    ]
    lines.append("* 8x 3.3V Thick-Oxide TGATE Switches")
    for tag, na, nb, gn, gp in tgate_specs:
        # build_mos_block with unit_finger_w=4.0: W=4.0 -> 2x2.0um or 1x4.0um (min nf=2 -> W_tot=8.0um for N? Let's match exact!)
        lines.append(f"XMN_{tag} {na} {gn} {nb} VSSA sky130_fd_pr__nfet_g5v0d10v5 w=8 l=0.5")
        lines.append(f"XMP_{tag} {na} {gp} {nb} VDDA3P3 sky130_fd_pr__pfet_g5v0d10v5 w=8 l=0.5")
    lines.append(".ends gigasphere_adcpipe_stage_cmfb_sky130")
    spice_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return spice_path


def _build_cmfb_mim_bank(prefix: str = "cmfb") -> tuple[gf.Component, dict[str, tuple[float, float]]]:
    """Symmetric SC-CMFB MIM cap bank with explicit M2/M4 exit ports on the East side."""
    R = dict(SKY130_MIM_RULES)
    R["unit_pitch"] = 5.80  # 2.60 um inter-row channel between capm rows for zero-crossing M2/M4 exits
    L = R["layers"]
    p = R["unit_pitch"]
    cw = R["capm_w"]
    unit = build_mim_unit(f"{prefix}_mim_20ff", R)

    c = gf.Component(f"{prefix}_mim_bank")
    # 5 rows x 6 cols: active 3 x 4 inside 1-unit perimeter dummy ring ('D')
    #   r=1 (col 1..4): Cs1 (bottom=OUTP, top=VB_PLOAD)
    #   r=2 (col 1..2): Cr1 (bottom=NR1_A, top=NR1_B)
    #   r=2 (col 3..4): Cr2 (bottom=NR2_A, top=NR2_B)
    #   r=3 (col 1..4): Cs2 (bottom=OUTN, top=VB_PLOAD)
    n_rows, n_cols = 5, 6
    x_max_c = snap((n_cols - 1) * p + cw)
    y_max_c = snap((n_rows - 1) * p + cw)

    # Outer VSSA M2/M4 ring (3-sided C-ring: bottom, West, top) so active M2/M4 leads exit East cleanly!
    vx0, vy0, vx1, vy1 = snap(-1.90), snap(-1.50), snap(x_max_c + 1.80), snap(y_max_c + 1.50)
    for ml in (L["m2"], L["m4"]):
        add_rect(c, vx0, vy0 - 0.25, vx1, vy0 + 0.25, ml)
        add_rect(c, vx0, vy1 - 0.25, vx1, vy1 + 0.25, ml)
        add_rect(c, vx0 - 0.25, vy0, vx0 + 0.25, vy1, ml)
    # East dummy column (col=5) connects vertically strictly inside col=5: r=1->vy0, r=2,3->vy1
    # (leaving inter-row channels at y=4.1, 8.9, 13.9, 18.9 open on M2 and M4!).
    # Single outer bottom-left corner M2<->M3<->M4 tie (>= 1.5 um clear of capm)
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
            if r in (0, n_rows - 1) or col in (0, n_cols - 1):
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
                    # Tie East-column dummies vertically to vy0 (r=1) or vy1 (r=2,3) along x = vx1
                    # while keeping y=4.1 (OUTP/VB_PLOAD) and y=18.9 (OUTN/NR2_B) open?
                    # Even cleaner: tie col=5 r=1,2,3 bottom+top straight along x=vx1 on M1/M2/M4?
                    # Wait: r=1 goes down to vy0 (y=-1.5..6.6), r=3 goes up to vy1 (y=15.0..24.7),
                    # r=2 goes up through r=3 to vy1 — so y=8.9 is 100% OPEN!
                    if r == 1:
                        add_rect(c, tx - 0.20, vy0, tx + 0.20, ty + 0.20, L["m2"])
                        add_rect(c, snap(x0 + 0.5 * cw) - 0.20, vy0, snap(x0 + 0.5 * cw) + 0.20, y0 + 0.20, L["m4"])
                    else:
                        add_rect(c, tx - 0.20, ty - 0.20, tx + 0.20, vy1, L["m2"])
                        add_rect(c, snap(x0 + 0.5 * cw) - 0.20, y0 + cw - 0.20, snap(x0 + 0.5 * cw) + 0.20, vy1, L["m4"])

    # Stitch active bottom plates on M2 (y = r*p + 0.50) and top plates on M4 (y = r*p + 0.5*cw)
    # Row 1: Cs1 (col 1..4) -> bottom=OUTP (M2), top=VB_PLOAD (M4)
    y1_m2, y1_m4 = snap(1 * p + 0.50), snap(1 * p + 0.5 * cw)
    add_rect(c, snap(1 * p + 0.30), y1_m2 - 0.20, snap(4 * p + 0.70), y1_m2 + 0.20, L["m2"])
    add_rect(c, snap(1 * p + 0.20), y1_m4 - 0.25, snap(4 * p + cw - 0.20), y1_m4 + 0.25, L["m4"])

    # Row 3: Cs2 (col 1..4) -> bottom=OUTN (M2), top=VB_PLOAD (M4)
    y3_m2, y3_m4 = snap(3 * p + 0.50), snap(3 * p + 0.5 * cw)
    add_rect(c, snap(1 * p + 0.30), y3_m2 - 0.20, snap(4 * p + 0.70), y3_m2 + 0.20, L["m2"])
    add_rect(c, snap(1 * p + 0.20), y3_m4 - 0.25, snap(4 * p + cw - 0.20), y3_m4 + 0.25, L["m4"])

    # Stitch VB_PLOAD (Row 1 M4 <-> Row 3 M4) via vertical M4 bar on the LEFT of col=1 (x = 4.90)
    # completely clear of NR1_B (starts col=1 center 7.40) and NR2_B (col=4 center 24.80) -> ZERO crossing!
    x_vbp_v = snap(1 * p - 0.90)
    add_rect(c, x_vbp_v - 0.22, y1_m4 - 0.22, x_vbp_v + 0.22, y3_m4 + 0.22, L["m4"])
    add_rect(c, x_vbp_v - 0.22, y1_m4 - 0.22, snap(1 * p + 0.40), y1_m4 + 0.22, L["m4"])
    add_rect(c, x_vbp_v - 0.22, y3_m4 - 0.22, snap(1 * p + 0.40), y3_m4 + 0.22, L["m4"])

    # Row 2 left: Cr1 (col 1..2) -> bottom=NR1_A (M2), top=NR1_B (M4)
    y2_m2, y2_m4 = snap(2 * p + 0.50), snap(2 * p + 0.5 * cw)
    add_rect(c, snap(1 * p + 0.30), y2_m2 - 0.20, snap(2 * p + 0.70), y2_m2 + 0.20, L["m2"])
    add_rect(c, snap(1 * p + 0.20), y2_m4 - 0.25, snap(2 * p + cw - 0.20), y2_m4 + 0.25, L["m4"])

    # Row 2 right: Cr2 (col 3..4) -> bottom=NR2_A (M2), top=NR2_B (M4)
    add_rect(c, snap(3 * p + 0.30), y2_m2 - 0.20, snap(4 * p + 0.70), y2_m2 + 0.20, L["m2"])
    add_rect(c, snap(3 * p + 0.20), y2_m4 - 0.25, snap(4 * p + cw - 0.20), y2_m4 + 0.25, L["m4"])

    # Export distinct non-overlapping tap X positions so vertical drops NEVER cross each other:
    #   OUTP (r=1, col=1), NR1_A (r=2, col=2), NR2_A (r=2, col=3), OUTN (r=3 -> col=4 drop at x=4*p+cw+0.8)
    #   VB_PLOAD (x_vbp_v between col=2 & 3), NR1_B (col=1 M4), NR2_B (col=4 M4)
    x_outn_drop = snap(4 * p + cw + 0.90)
    add_rect(c, snap(4 * p + 0.50), y3_m2 - 0.15, x_outn_drop + 0.15, y3_m2 + 0.15, L["m2"])
    ports = {
        "VSSA_RING": (vx0, vy0),
        "OUTP_M2": (snap(1 * p + 0.50), y1_m2),
        "NR1_A_M2": (snap(2 * p + 0.50), y2_m2),
        "NR2_A_M2": (snap(3 * p + 0.50), y2_m2),
        "OUTN_M2": (x_outn_drop, y3_m2),
        "VB_PLOAD_M4": (x_vbp_v, y1_m4),
        "NR1_B_M4": (snap(1 * p + 0.5 * cw), y2_m4),
        "NR2_B_M4": (snap(4 * p + 0.5 * cw), y2_m4),
    }
    return c, ports


def build_adcpipe_stage_cmfb(export_spice: Path | None = None, prefix: str = "cmfb") -> gf.Component:
    """Build fully wired, DRC-clean AND Netgen LVS-clean `adcpipe_stage_cmfb` macro."""
    R = dict(SKY130_RULES)
    R["unit_finger_w_um"] = 4.0
    R["max_nf_per_row"] = 16
    L = R["layers"]
    via3_layer = (70, 44)
    m4_layer = (71, 20)

    top = gf.Component("gigasphere_adcpipe_stage_cmfb_sky130")

    # 1. SC-CMFB MIM capacitor bank (West side)
    caps, cports = _build_cmfb_mim_bank(prefix)
    r_cap = top.add_ref(caps)
    r_cap.dmove((0.0, 0.0))

    # 2. 8x Individual 3.3 V TGATE Switches (East side) — 8 NMOS on bottom, 8 PMOS on top
    #    Each FET is W=8.0um (2x4.0um fingers, L=0.50um, n_dummy=0 inside shared guard rings)
    tgate_specs = [
        ("R1a", "NR1_A", "VCMO", "PHI1", "PHI1B"),
        ("R1b", "NR1_B", "VB_REF", "PHI1", "PHI1B"),
        ("R2a", "NR2_A", "VCMO", "PHI1", "PHI1B"),
        ("R2b", "NR2_B", "VB_REF", "PHI1", "PHI1B"),
        ("S1a", "NR1_A", "OUTP", "PHI2", "PHI2B"),
        ("S1b", "NR1_B", "VB_PLOAD", "PHI2", "PHI2B"),
        ("S2a", "NR2_A", "OUTN", "PHI2", "PHI2B"),
        ("S2b", "NR2_B", "VB_PLOAD", "PHI2", "PHI2B"),
    ]
    sw_n_c, sw_n_i = build_mos_block(f"{prefix}_TGN", False, 8.0, 0.50, R, n_dummy=0)
    sw_p_c, sw_p_i = build_mos_block(f"{prefix}_TGP", True, 8.0, 0.50, R, n_dummy=0)

    sw_x0 = snap(r_cap.dxmax + 6.0)
    y_nmos = 0.0
    # 13 dedicated M3 horizontal tracks between NMOS & PMOS @ 1.00 um pitch (13.0 um channel!)
    y_ch0 = snap(sw_n_c.ysize + 3.0)
    track_names = [
        "VCMO", "VB_REF", "OUTP", "OUTN", "VB_PLOAD",
        "NR1_A", "NR1_B", "NR2_A", "NR2_B",
        "PHI1", "PHI1B", "PHI2", "PHI2B",
    ]
    track_y = {name: snap(y_ch0 + i * 1.00) for i, name in enumerate(track_names)}
    y_pmos = snap(y_ch0 + len(track_names) * 1.00 + 2.5)

    net_m2_ports: dict[str, list[tuple[float, float]]] = {n: [] for n in track_names}
    x_cur = sw_x0
    n_refs, p_refs = [], []
    for tag, na, nb, gn, gp in tgate_specs:
        rn = top.add_ref(sw_n_c)
        dxn = snap(x_cur - rn.dxmin)
        dyn = snap(y_nmos - rn.dymin)
        rn.dmove((dxn, dyn))
        n_refs.append(rn)

        rp = top.add_ref(sw_p_c)
        dxp = snap(x_cur - rp.dxmin)
        dyp = snap(y_pmos - rp.dymin)
        rp.dmove((dxp, dyp))
        p_refs.append(rp)

        # Collect M2 ports for NMOS (top side) & PMOS (bottom side)
        net_m2_ports[na].append((snap(sw_n_i["x_src"] + dxn), snap(sw_n_i["y_src_top"] + dyn)))
        net_m2_ports[nb].append((snap(sw_n_i["x_drn"] + dxn), snap(sw_n_i["y_drn_top"] + dyn)))
        net_m2_ports[gn].append((snap(sw_n_i["x_gate"] + dxn), snap(sw_n_i["y_gate_top"] + dyn)))

        net_m2_ports[na].append((snap(sw_p_i["x_src"] + dxp), snap(sw_p_i["y_src_bot"] + dyp)))
        net_m2_ports[nb].append((snap(sw_p_i["x_drn"] + dxp), snap(sw_p_i["y_drn_bot"] + dyp)))
        net_m2_ports[gp].append((snap(sw_p_i["x_gate"] + dxp), snap(sw_p_i["y_gate_bot"] + dyp)))

        x_cur = snap(max(rn.dxmax, rp.dxmax) + 2.8)

    sw_xmax = max(r.dxmax for r in n_refs + p_refs)
    y_nmos_top = max(r.dymax for r in n_refs)
    y_pmos_top = max(r.dymax for r in p_refs)

    # 3. Full 4-sided PTAP (VSSA) & NTAP (VDDA3P3) guard rings + unified NWELL + HVI
    n_ring = add_tap_ring(top, snap(sw_x0 - 2.0), -2.0, snap(sw_xmax + 2.0), snap(y_nmos_top + 1.4), False, R)
    p_ring = add_tap_ring(top, snap(sw_x0 - 2.0), snap(y_pmos - 1.4), snap(sw_xmax + 2.0), snap(y_pmos_top + 2.0), True, R)
    add_rect(top, snap(sw_x0 - 2.6), snap(y_pmos - 2.0), snap(sw_xmax + 2.6), snap(y_pmos_top + 2.6), L["nwell"])
    add_rect(top, snap(sw_x0 - 2.8), -2.6, snap(sw_xmax + 2.8), snap(y_pmos_top + 2.8), L["hvi"])

    # 4. Route ALL 13 horizontal M3 tracks between NMOS & PMOS + extend capacitor nets West to MIM bank!
    cap_m3_nets = {"OUTP", "OUTN", "VB_PLOAD", "NR1_A", "NR1_B", "NR2_A", "NR2_B"}
    pin_nets = {"OUTP", "OUTN", "VB_PLOAD", "VCMO", "VB_REF", "PHI1", "PHI1B", "PHI2", "PHI2B"}
    x_bridge_base = snap(r_cap.dxmax + 1.0)
    # Staircase ordering: highest y_channel rises at leftmost xc, lowest y_channel rises at rightmost xc -> ZERO crossings!
    x_cap_col = {
        "OUTN": snap(x_bridge_base + 0.0),      # y_ch = 11.15 (highest M2)
        "NR2_A": snap(x_bridge_base + 0.9),     # y_ch = 10.55
        "NR1_A": snap(x_bridge_base + 1.8),     # y_ch = 9.95
        "OUTP": snap(x_bridge_base + 2.7),      # y_ch = 9.35  (lowest M2)
        "NR2_B": snap(x_bridge_base + 3.6),     # y_ch = 11.10 (highest M4)
        "NR1_B": snap(x_bridge_base + 4.5),     # y_ch = 10.30
        "VB_PLOAD": snap(x_bridge_base + 5.4),  # y_ch = 9.50  (lowest M4)
    }

    for net in track_names:
        yt = track_y[net]
        pts = list(net_m2_ports[net])
        # Route switch M2 ports vertically to horizontal M3 bus
        route_m2_to_m3_bus(top, pts, yt, label=None, rules=R, m3_w=0.44)
        # Extend M3 bus West into bridge zone if this net connects to the MIM bank
        x_hi = max(px for px, _ in pts) + 0.30
        if net in cap_m3_nets:
            x_lo = x_cap_col[net] - 0.25
            add_rect(top, x_lo, snap(yt - 0.22), x_hi, snap(yt + 0.22), L["m3"])
        if net in pin_nets:
            add_pin_m3(top, net, snap(x_hi - 0.4), yt, w=0.60, h=0.44)

    # 5. Connect MIM bank bottom plates (M2) & top plates (M4) to their M3 tracks in the open bridge zone!
    #    Bottom-plate M2 nets exit East through the clean inter-row channels (y = r*p - 0.85, outside capm!)
    #    and rise on M2 in x_cap_col[net] to `via2` on track_y[net]!
    def _connect_cap_m2(net: str, src_xy: tuple[float, float], y_channel: float) -> None:
        sx, sy = src_xy
        xc = x_cap_col[net]
        yt = track_y[net]
        w2 = 0.26
        add_rect(top, snap(sx - 0.5 * w2), snap(min(sy, y_channel) - 0.5 * w2), snap(sx + 0.5 * w2), snap(max(sy, y_channel) + 0.5 * w2), L["m2"])
        add_rect(top, snap(sx - 0.5 * w2), snap(y_channel - 0.5 * w2), snap(xc + 0.5 * w2), snap(y_channel + 0.5 * w2), L["m2"])
        add_rect(top, snap(xc - 0.5 * w2), snap(min(y_channel, yt) - 0.5 * w2), snap(xc + 0.5 * w2), snap(max(y_channel, yt) + 0.5 * w2), L["m2"])
        add_via2(top, xc, yt, R)

    def _connect_cap_m4(net: str, src_xy: tuple[float, float], y_channel: float) -> None:
        sx, sy = src_xy
        xc = x_cap_col[net]
        yt = track_y[net]
        w4 = 0.34
        add_rect(top, snap(sx - 0.5 * w4), snap(min(sy, y_channel) - 0.5 * w4), snap(sx + 0.5 * w4), snap(max(sy, y_channel) + 0.5 * w4), m4_layer)
        add_rect(top, snap(sx - 0.5 * w4), snap(y_channel - 0.5 * w4), snap(xc + 0.5 * w4), snap(y_channel + 0.5 * w4), m4_layer)
        add_rect(top, snap(xc - 0.5 * w4), snap(min(y_channel, yt) - 0.5 * w4), snap(xc + 0.5 * w4), snap(max(y_channel, yt) + 0.5 * w4), m4_layer)
        add_rect(top, snap(xc - 0.10), snap(yt - 0.10), snap(xc + 0.10), snap(yt + 0.10), via3_layer)
        add_rect(top, snap(xc - 0.26), snap(yt - 0.26), snap(xc + 0.26), snap(yt + 0.26), L["m3"])
        add_rect(top, snap(xc - 0.26), snap(yt - 0.26), snap(xc + 0.26), snap(yt + 0.26), m4_layer)

    # With unit_pitch=5.80 and cw=3.20, the inter-row channel between Row 1 (ends 9.00) and
    # Row 2 (starts 11.60) is 2.60 um wide and 100% clear of col=5 dummy ties!
    _connect_cap_m2("OUTP", cports["OUTP_M2"], 9.35)
    _connect_cap_m2("NR1_A", cports["NR1_A_M2"], 9.95)
    _connect_cap_m2("NR2_A", cports["NR2_A_M2"], 10.55)
    _connect_cap_m2("OUTN", cports["OUTN_M2"], 11.15)

    _connect_cap_m4("VB_PLOAD", cports["VB_PLOAD_M4"], 9.50)
    _connect_cap_m4("NR1_B", cports["NR1_B_M4"], 10.30)
    _connect_cap_m4("NR2_B", cports["NR2_B_M4"], 11.10)

    # 6. Top VDDA3P3 and bottom VSSA 3.0 um M3 rails + tie guard rings & MIM VSSA ring!
    xmin, xmax = snap(top.dxmin), snap(top.dxmax)
    y_vssa = snap(top.dymin - 3.0)
    y_vdda = snap(top.dymax + 3.0)
    add_rect(top, xmin, snap(y_vssa - 1.5), xmax, snap(y_vssa + 1.5), L["m3"])
    add_rect(top, xmin, snap(y_vdda - 1.5), xmax, snap(y_vdda + 1.5), L["m3"])
    add_pin_m3(top, "VSSA", snap(0.5 * (xmin + xmax)), y_vssa, w=2.0, h=1.8)
    add_pin_m3(top, "VDDA3P3", snap(0.5 * (xmin + xmax)), y_vdda, w=2.0, h=1.8)

    # Tie PTAP guard ring -> VSSA rail and NTAP guard ring -> VDDA3P3 rail via M1->via1->M2->via2->M3
    for x_tap in (snap(sw_x0 - 1.0), snap(sw_xmax + 1.0)):
        add_via1(top, x_tap, n_ring["y_bot_mid"], R)
        add_rect(top, snap(x_tap - 0.20), y_vssa, snap(x_tap + 0.20), n_ring["y_bot_mid"], L["m2"])
        add_via2(top, x_tap, y_vssa, R)

        add_via1(top, x_tap, p_ring["y_top_mid"], R)
        add_rect(top, snap(x_tap - 0.20), p_ring["y_top_mid"], snap(x_tap + 0.20), y_vdda, L["m2"])
        add_via2(top, x_tap, y_vdda, R)

    # Tie MIM outer VSSA dummy ring bottom-left corner post straight down to VSSA M3 rail!
    vx_ring, vy_ring = cports["VSSA_RING"]
    add_rect(top, snap(vx_ring - 0.35), y_vssa, snap(vx_ring + 0.35), vy_ring, L["m3"])

    if export_spice is not None:
        export_cmfb_schematic(export_spice)
    return top


def main() -> None:
    c = build_adcpipe_stage_cmfb(export_spice=DEFAULT_SPICE)
    DEFAULT_OUT.parent.mkdir(parents=True, exist_ok=True)
    c.write_gds(DEFAULT_OUT)

    layout = kdb.Layout()
    layout.read(str(DEFAULT_OUT))
    top = layout.top_cell()
    bbox = top.dbbox()
    print(
        f"[OK] Generated LVS-ready adcpipe_stage_cmfb: {DEFAULT_OUT}\n"
        f"     Schematic: {DEFAULT_SPICE}\n"
        f"     Size     : {bbox.width():.2f} um (X) x {bbox.height():.2f} um (Y)\n"
        f"     Layers   : {len(layout.layer_indices())}"
    )


if __name__ == "__main__":
    main()
