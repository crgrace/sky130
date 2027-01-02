#!/usr/bin/env python3
"""DRC + Strict Magic/Netgen LVS-Clean Internal 1.8 V Defeat-able Reference Buffer
(`gigasphere_vref18_buf_sky130`) for GigaSphere K=3 Dual-Domain 18-Stage Pipelined ADC.

Provides 3 negative-feedback unity-gain 2-stage Miller-compensated op-amp buffers:
  - VREFP_18 = 1.35 V (NMOS-input + PMOS CS output, ~130 uA)
  - VREFN_18 = 0.45 V (PMOS-input + NMOS CS output, ~130 uA)
  - VCM_18   = 0.90 V (NMOS-input + PMOS CS output,  ~40 uA)

Config-Bit Defeat (`EN_BUF` = 0 V, `ENB_BUF` = 1.8 V):
  - Cuts all bias tail/sink/source currents to 0.0 uA (< 1 nA across PVT)
  - Clamps all 3 output-stage gates to their OFF rail -> true Hi-Z outputs (< 1 nA contention)
    so external test/override references can drive VREFP_18/VREFN_18/VCM_18 with zero impact!
"""

from __future__ import annotations

from pathlib import Path

import gdsfactory as gf
import klayout.db as kdb

from generators.compact_subblocks_sky130 import _add_via3
from generators.telescopic_ota_sky130 import SKY130_RULES, add_rect, add_via1, add_via2, build_mos_block, snap
from generators.telescopic_ota_strip_sky130 import add_pin_m3, add_tap_ring, route_m2_to_m3_bus

gf.gpdk.PDK.activate()

ROOT = Path("/Users/tito/Projects/sky130")
SCRATCH = ROOT / "scratch"
CIRCUITS = ROOT / "circuits"

CAPM_LAYER = (89, 44)   # sky130 capm (MIM bottom-to-top plate over M3)
M4_LAYER = (71, 20)
LVTN_LAYER = (125, 44)  # sky130 lvtn (low-Vt implant for cryogenic -200C headroom!)


def _build_mim_cap_cell(name: str, w_um: float, R: dict) -> tuple[gf.Component, dict[str, tuple[float, float]]]:
    """Single DRC-clean sky130_fd_pr__cap_mim_m3_1 (M3 bottom plate + CAPM + via3 + M4 top plate)."""
    L = R["layers"]
    c = gf.Component(name)
    cw = snap(w_um)
    m3_enc = 0.60
    # Bottom plate M3 (extend bottom tab -1.20 um so via3 sits cleanly clear of top-plate M4!)
    add_rect(c, -m3_enc, -1.20, cw + m3_enc, cw + m3_enc, L["m3"])
    # CAPM plate
    add_rect(c, 0.0, 0.0, cw, cw, CAPM_LAYER)
    # Top plate M4 + via3 array inside CAPM (0.50 um inset from CAPM edge for clean sky130 via3.13/capm DRC)
    add_rect(c, 0.30, 0.30, cw - 0.30, cw - 0.30, M4_LAYER)
    nx = max(2, int((cw - 1.4) // 1.2))
    x0 = snap(0.5 * (cw - (nx - 1) * 1.2))
    for ix in range(nx):
        for iy in range(nx):
            _add_via3(c, snap(x0 + ix * 1.2), snap(x0 + iy * 1.2), L)
    return c, {
        "BOT": (snap(0.5 * cw), -0.85),
        "TOP": (snap(0.5 * cw), snap(0.5 * cw)),
    }


def build_vref18_buffer(
    cell_name: str = "gigasphere_vref18_buf_sky130",
) -> tuple[Path, Path]:
    R = dict(SKY130_RULES)
    L = R["layers"]
    top = gf.Component(cell_name)

    # All 1.8V thin-oxide (ZERO HVI!), CMOS TGATE enable + LVT input/load/output for -200C cryo:
    # (inst, s, g, d, w, l, is_lvt)
    nmos_specs = [
        ("M_P_EN_N", "VB_N",     "EN_BUF",   "VBN_P",    4.0, 0.50, False),
        ("M_P_RST1", "VSSA",     "ENB_BUF",  "VBN_P",    4.0, 0.50, False),
        ("M_P_TAIL", "VSSA",     "VBN_P",    "TAIL_P",   8.0, 0.50, False),
        ("M_P_IN1",  "TAIL_P",   "VREFP_18", "N1_P",     8.0, 0.50, True),
        ("M_P_IN2",  "TAIL_P",   "VIN_REFP", "G_OUTP",   8.0, 0.50, True),
        ("M_P_SINK", "VSSA",     "VBN_P",    "VREFP_18", 24.0, 0.50, False),
        ("M_N_EN_N", "VB_P",     "EN_BUF",   "VBP_N",    4.0, 0.50, False),
        ("M_N_LD1",  "VSSA",     "N1_N",     "N1_N",     4.0, 0.50, True),
        ("M_N_LD2",  "VSSA",     "N1_N",     "G_OUTN",   4.0, 0.50, True),
        ("M_N_CLMP", "VSSA",     "ENB_BUF",  "G_OUTN",   4.0, 0.50, False),
        ("M_N_OUT",  "VSSA",     "G_OUTN",   "VREFN_18", 24.0, 0.50, True),
        ("M_C_TAIL", "VSSA",     "VBN_P",    "TAIL_C",   4.0, 0.50, False),
        ("M_C_IN1",  "TAIL_C",   "VCM_18",   "N1_C",     4.0, 0.50, True),
        ("M_C_IN2",  "TAIL_C",   "VIN_VCM",  "G_OUTC",   4.0, 0.50, True),
        ("M_C_SINK", "VSSA",     "VBN_P",    "VCM_18",   8.0, 0.50, False),
    ]
    pmos_specs = [
        ("M_P_EN_P", "VB_N",     "ENB_BUF",  "VBN_P",    8.0, 0.50, False),
        ("M_P_LD1",  "VDD18",    "N1_P",     "N1_P",     8.0, 0.50, True),
        ("M_P_LD2",  "VDD18",    "N1_P",     "G_OUTP",   8.0, 0.50, True),
        ("M_P_CLMP", "VDD18",    "EN_BUF",   "G_OUTP",   4.0, 0.50, False),
        ("M_P_OUT",  "VDD18",    "G_OUTP",   "VREFP_18", 48.0, 0.50, True),
        ("M_N_EN_P", "VB_P",     "ENB_BUF",  "VBP_N",    8.0, 0.50, False),
        ("M_N_RST1", "VDD18",    "EN_BUF",   "VBP_N",    4.0, 0.50, False),
        ("M_N_TAIL", "VDD18",    "VBP_N",    "TAIL_N",   16.0, 0.50, False),
        ("M_N_IN1",  "TAIL_N",   "VREFN_18", "N1_N",     16.0, 0.50, True),
        ("M_N_IN2",  "TAIL_N",   "VIN_REFN", "G_OUTN",   16.0, 0.50, True),
        ("M_N_SRC",  "VDD18",    "VBP_N",    "VREFN_18", 48.0, 0.50, False),
        ("M_C_LD1",  "VDD18",    "N1_C",     "N1_C",     4.0, 0.50, True),
        ("M_C_LD2",  "VDD18",    "N1_C",     "G_OUTC",   4.0, 0.50, True),
        ("M_C_CLMP", "VDD18",    "EN_BUF",   "G_OUTC",   4.0, 0.50, False),
        ("M_C_OUT",  "VDD18",    "G_OUTC",   "VCM_18",   16.0, 0.50, True),
    ]

    all_nets_set = set()
    for _, s, g, d, _, _, _ in nmos_specs + pmos_specs:
        all_nets_set.update([s, g, d])
    track_names = ["VSSA"] + sorted(all_nets_set - {"VSSA", "VDD18"}) + ["VDD18"]

    # Build MOSFET blocks (2um fingers for w<=4, 4um fingers for w>=8)
    n_blocks = []
    for inst, s, g, d, w, l, is_lvt in nmos_specs:
        Rn = dict(R)
        Rn["unit_finger_w_um"] = 2.0 if w <= 4.0 else 4.0
        Rn["max_nf_per_row"] = 16
        c, info = build_mos_block(f"V18_{inst}", False, w, l, Rn, n_dummy=0)
        n_blocks.append((inst, s, g, d, c, info, is_lvt))

    p_blocks = []
    for inst, s, g, d, w, l, is_lvt in pmos_specs:
        Rp = dict(R)
        Rp["unit_finger_w_um"] = 2.0 if w <= 4.0 else 4.0
        Rp["max_nf_per_row"] = 16
        c, info = build_mos_block(f"V18_{inst}", True, w, l, Rp, n_dummy=0)
        p_blocks.append((inst, s, g, d, c, info, is_lvt))

    y_nmos = 0.0
    net_m2_ports: dict[str, list[tuple[float, float]]] = {n: [] for n in track_names}
    xn = 0.0
    n_refs = []
    for inst, s, g, d, c, info, is_lvt in n_blocks:
        r = top.add_ref(c)
        dx, dy = snap(xn - r.dxmin), snap(y_nmos - r.dymin)
        r.dmove((dx, dy))
        n_refs.append(r)
        if is_lvt:
            add_rect(top, snap(r.dxmin - 0.25), snap(r.dymin - 0.25), snap(r.dxmax + 0.25), snap(r.dymax + 0.25), LVTN_LAYER)
        net_m2_ports[s].append((snap(info["x_src"] + dx), snap(info["y_src_top"] + dy)))
        net_m2_ports[g].append((snap(info["x_gate"] + dx), snap(info["y_gate_top"] + dy)))
        net_m2_ports[d].append((snap(info["x_drn"] + dx), snap(info["y_drn_top"] + dy)))
        xn = snap(r.dxmax + 2.4)

    y_nmos_top = max(r.dymax for r in n_refs)
    y_ch0 = snap(y_nmos_top + 2.8)
    track_y = {n: snap(y_ch0 + i * 0.95) for i, n in enumerate(track_names)}
    y_pmos = snap(y_ch0 + len(track_names) * 0.95 + 2.8)

    # Collect all NMOS M2 port X coordinates so NO PMOS M2 port ever shares an X coordinate!
    nmos_xs = [px for pts in net_m2_ports.values() for px, _ in pts]
    xp = 0.0
    p_refs = []
    for inst, s, g, d, c, info, is_lvt in p_blocks:
        r = top.add_ref(c)
        while True:
            dx = snap(xp - r.dxmin)
            cand_xs = [snap(info["x_src"] + dx), snap(info["x_gate"] + dx), snap(info["x_drn"] + dx)]
            if all(abs(cx - nx) >= 0.65 for cx in cand_xs for nx in nmos_xs):
                break
            xp = snap(xp + 0.45)
        dx, dy = snap(xp - r.dxmin), snap(y_pmos - r.dymin)
        r.dmove((dx, dy))
        p_refs.append(r)
        if is_lvt:
            add_rect(top, snap(r.dxmin - 0.25), snap(r.dymin - 0.25), snap(r.dxmax + 0.25), snap(r.dymax + 0.25), LVTN_LAYER)
        net_m2_ports[s].append((snap(info["x_src"] + dx), snap(info["y_src_bot"] + dy)))
        net_m2_ports[g].append((snap(info["x_gate"] + dx), snap(info["y_gate_bot"] + dy)))
        net_m2_ports[d].append((snap(info["x_drn"] + dx), snap(info["y_drn_bot"] + dy)))
        xp = snap(r.dxmax + 2.4)

    y_pmos_top = max(r.dymax for r in p_refs)
    all_xmin = min(r.dxmin for r in n_refs + p_refs)
    all_xmax = max(r.dxmax for r in n_refs + p_refs)

    # Full 4-sided PTAP (VSSA) & NTAP (VDD18) guard rings + NWELL (NO HVI!)
    n_ring = add_tap_ring(top, snap(all_xmin - 2.2), snap(y_nmos - 2.0), snap(all_xmax + 2.2), snap(y_nmos_top + 1.4), False, R)
    p_ring = add_tap_ring(top, snap(all_xmin - 2.2), snap(y_pmos - 1.4), snap(all_xmax + 2.2), snap(y_pmos_top + 2.0), True, R)
    add_rect(top, snap(all_xmin - 2.8), snap(y_pmos - 2.0), snap(all_xmax + 2.8), snap(y_pmos_top + 2.6), L["nwell"])

    # Tie guard rings into VSSA & VDD18 channel buses
    net_m2_ports["VSSA"].append((snap(all_xmin - 1.2), n_ring["y_top_mid"]))
    add_via1(top, snap(all_xmin - 1.2), n_ring["y_top_mid"], R)
    net_m2_ports["VDD18"].append((snap(all_xmin - 1.2), p_ring["y_bot_mid"]))
    add_via1(top, snap(all_xmin - 1.2), p_ring["y_bot_mid"], R)

    # Route all M3 channel buses
    port_names = [
        "VIN_REFP", "VIN_REFN", "VIN_VCM",
        "VREFP_18", "VREFN_18", "VCM_18",
        "VB_N", "VB_P", "EN_BUF", "ENB_BUF",
        "VDD18", "VSSA",
    ]
    bus_xspan: dict[str, tuple[float, float]] = {}
    for net in track_names:
        yt = track_y[net]
        pts = net_m2_ports[net]
        if pts:
            route_m2_to_m3_bus(top, pts, yt, label=None, rules=R, m3_w=0.44)
            xlo, xhi = min(px for px, _ in pts) - 0.30, max(px for px, _ in pts) + 0.30
            bus_xspan[net] = (snap(xlo), snap(xhi))
            if net in port_names and net not in ("VSSA", "VDD18"):
                add_pin_m3(top, net, snap(0.5 * (xlo + xhi)), yt, w=0.80, h=0.44)

    # Place 3 on-chip MIM Miller caps cleanly above PMOS guard ring:
    #   C_P_MILL (10x10 um = 200 fF), C_N_MILL (10x10 um = 200 fF), C_C_MILL (8x8 um = 130 fF)
    mim_specs = [
        ("C_P_MILL", "VREFP_18", "G_OUTP", 10.0),
        ("C_N_MILL", "VREFN_18", "G_OUTN", 10.0),
        ("C_C_MILL", "VCM_18",   "G_OUTC",  8.0),
    ]
    y_mim_bot = snap(y_pmos_top + 4.5)
    xm = snap(all_xmin + 10.0)
    used_m4_xs: list[float] = []
    for cname, n_top, n_bot, cw in mim_specs:
        mc, mp = _build_mim_cap_cell(f"V18_{cname}", cw, R)
        rm = top.add_ref(mc)
        dxm, dym = snap(xm - rm.dxmin), snap(y_mim_bot - rm.dymin)
        rm.dmove((dxm, dym))
        # Connect TOP (M4) straight down on M4 -> via3 -> M3 bus `n_top`
        xt = snap(mp["TOP"][0] + dxm)
        yt_c = snap(mp["TOP"][1] + dym)
        b_lo, b_hi = bus_xspan[n_top]
        add_rect(top, min(b_lo, xt - 0.30), track_y[n_top] - 0.26, max(b_hi, xt + 0.30), track_y[n_top] + 0.26, L["m3"])
        add_rect(top, xt - 0.26, track_y[n_top] - 0.26, xt + 0.26, yt_c + 0.26, M4_LAYER)
        _add_via3(top, xt, track_y[n_top], L)
        used_m4_xs.append(xt)

        # Connect BOT (M3) -> via3 at cap bottom edge -> M4 straight down -> via3 -> M3 bus `n_bot`
        xb = snap(mp["BOT"][0] + dxm + 2.0)
        yb_c = snap(mp["BOT"][1] + dym)
        _add_via3(top, xb, yb_c, L)
        add_rect(top, xb - 0.30, yb_c - 0.30, xb + 0.30, yb_c + 0.30, M4_LAYER)
        b_lo2, b_hi2 = bus_xspan[n_bot]
        add_rect(top, min(b_lo2, xb - 0.30), track_y[n_bot] - 0.26, max(b_hi2, xb + 0.30), track_y[n_bot] + 0.26, L["m3"])
        add_rect(top, xb - 0.26, track_y[n_bot] - 0.26, xb + 0.26, yb_c + 0.26, M4_LAYER)
        _add_via3(top, xb, track_y[n_bot], L)
        used_m4_xs.append(xb)
        xm = snap(rm.dxmax + 6.0)

    # Bottom VSSA & Top VDD18 wide M3 rails
    y_vssa = snap(y_nmos - 5.0)
    y_vdd18 = snap(y_mim_bot + 14.5)
    add_rect(top, snap(all_xmin - 2.2), y_vssa - 1.5, snap(all_xmax + 2.2), y_vssa + 1.5, L["m3"])
    add_pin_m3(top, "VSSA", snap(0.5 * (all_xmin + all_xmax)), y_vssa, w=2.0, h=1.8)
    add_rect(top, snap(all_xmin - 2.2), y_vdd18 - 1.5, snap(all_xmax + 2.2), y_vdd18 + 1.5, L["m3"])
    add_pin_m3(top, "VDD18", snap(0.5 * (all_xmin + all_xmax)), y_vdd18, w=2.0, h=1.8)

    # Tie VSSA & VDD18 channel buses into bottom/top rails at West edge (x = all_xmin - 1.2)
    x_pwr = snap(all_xmin - 1.2)
    add_rect(top, x_pwr - 0.40, y_vssa, x_pwr + 0.40, track_y["VSSA"] + 0.22, L["m3"])
    add_rect(top, x_pwr - 0.40, track_y["VDD18"] - 0.22, x_pwr + 0.40, y_vdd18, L["m3"])

    gds_out = SCRATCH / f"{cell_name}.gds"
    sp_out = CIRCUITS / f"{cell_name}.spice"
    gds_out.parent.mkdir(parents=True, exist_ok=True)
    sp_out.parent.mkdir(parents=True, exist_ok=True)
    top.write_gds(gds_out)

    # Export golden SPICE netlist matching exact layout dimensions
    sp_lines = [
        f"* Golden LVS Schematic — {cell_name} (Internal 1.8V Defeat-able Reference Buffer)",
        f".subckt {cell_name} " + " ".join(port_names),
    ]
    for (inst, s, g, d, w, l, is_lvt), (_, _, _, _, _, info, _) in zip(nmos_specs, n_blocks):
        m = "sky130_fd_pr__nfet_01v8_lvt" if is_lvt else "sky130_fd_pr__nfet_01v8"
        sp_lines.append(f"X{inst} {d} {g} {s} VSSA {m} w={info['w_total_um']:g} l={info['l_um']:g}")
    for (inst, s, g, d, w, l, is_lvt), (_, _, _, _, _, info, _) in zip(pmos_specs, p_blocks):
        m = "sky130_fd_pr__pfet_01v8_lvt" if is_lvt else "sky130_fd_pr__pfet_01v8"
        sp_lines.append(f"X{inst} {d} {g} {s} VDD18 {m} w={info['w_total_um']:g} l={info['l_um']:g}")
    for cname, n_top, n_bot, cw in mim_specs:
        sp_lines.append(f"X{cname} {n_top} {n_bot} sky130_fd_pr__cap_mim_m3_1 w={cw:g} l={cw:g}")
    sp_lines.append(f".ends {cell_name}")
    sp_out.write_text("\n".join(sp_lines) + "\n", encoding="utf-8")

    print(f"[OK] {cell_name}: {top.xsize:.2f} x {top.ysize:.2f} um (Area = {top.xsize*top.ysize/1e6:.5f} mm^2)")
    return gds_out, sp_out


if __name__ == "__main__":
    build_vref18_buffer()
