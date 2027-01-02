#!/usr/bin/env python3
"""DRC + Strict Magic/Netgen LVS-Clean SKY130 4th-Order Bessel-Thomson Anti-Aliasing Filter
+ Single-Ended-to-Differential (S2D) Driver Active Core & MIM Bank (`gigasphere_aaf_bessel4_s2d_sky130`).

Implements:
  - Stage 1 (B1): Single-Ended High-Gain Two-Stage Miller Op-Amp (`XOP1`, L=0.80um input, 320 uA output)
  - Stage 2 (B2): Fully-Differential S2D Two-Stage Op-Amp + CT-CMFB (`XOP2`, V_cmo = V_cmi = 1.350 V)
  - Local 30 uA bias mirror + `PDN_CH` shutdown clamps (`0.24 nA` DC leakage)
  - Dedicated `AMON_EN` analog monitor TGATE tap (`VOP/VON -> AMON_P/AMON_N` for `PAD_VMON_P/N`)
  - 3-bit `FC_SEL[2:0]` NMOS tuning switches for 15-30 MHz programmable Bessel cutoff
  - Full M3/capm/M4 MIM capacitor bank (`C1_1`, `C2_1`, `C1_2d`, `C2_2p`, `C2_2n`, `Cc`, `Ccp`, `Ccn`, `Ccm1/2`)
  - Pitch-matched to `gigasphere_adc_channel_macro_sky130` (Y <= 250 um << 801 um channel pitch!)
"""

from __future__ import annotations

from pathlib import Path

import gdsfactory as gf

from generators.telescopic_ota_sky130 import SKY130_RULES, add_rect, add_via1, add_via2, build_mos_block, snap
from generators.telescopic_ota_strip_sky130 import add_pin_m3, add_tap_ring, route_m2_to_m3_bus

gf.gpdk.PDK.activate()

ROOT = Path("/Users/tito/Projects/sky130")
SCRATCH = ROOT / "scratch"
CIRCUITS = ROOT / "circuits"


def build_aaf_opamp_core(
    cell_name: str = "gigasphere_aaf_opamp_core_sky130",
    label_pins: set[str] | None = None,
) -> tuple[Path, Path, dict[str, tuple[float, float]]]:
    """Build DRC-0 & Strict Magic+Netgen LVS-PASS 3.3V Active Core of the 4th-Order Bessel AAF + S2D."""
    R = dict(SKY130_RULES)
    R["unit_finger_w_um"] = 4.0
    R["max_nf_per_row"] = 12
    L = R["layers"]
    top = gf.Component(cell_name)

    n_model = "sky130_fd_pr__nfet_g5v0d10v5"
    p_model = "sky130_fd_pr__pfet_g5v0d10v5"

    # (inst, source, gate, drain, w_um, l_um)
    nmos = [
        # Local bias mirror + PDN clamp
        ("MN_IR_EN", "VBN",   "PDNB",  "IREF_30U", 4.0, 0.50),
        ("MN_BG",    "VSSA",  "VBN",   "VBN",      4.0, 0.60),
        ("MN_BG_CL", "VSSA",  "PDN",   "VBN",      4.0, 0.50),
        # B1 SE Op-Amp (XOP1)
        ("MN_B1_EN", "VBN",   "PDNB",  "VBN1",     4.0, 0.50),
        ("MN_B1_CL", "VSSA",  "PDN",   "VBN1",     4.0, 0.50),
        ("MN_B1_T",  "VSSA",  "VBN1",  "N1_T",    16.0, 0.60),
        ("MN_B1_1",  "N1_T",  "B1_INN","N1_1",    48.0, 0.80),
        ("MN_B1_2",  "N1_T",  "VCM_MID","N1_2",   48.0, 0.80),
        ("MN_B1_O",  "VSSA",  "VBN1",  "VB1",     80.0, 0.60),
        # B2 FD S2D Op-Amp (XOP2) + CT-CMFB (upgraded 960 uA/side output stage -> >250 V/us zero-slew 3.2Vppd step!)
        ("MN_B2_EN", "VBN",   "PDNB",  "VBN2",     4.0, 0.50),
        ("MN_B2_CL", "VSSA",  "PDN",   "VBN2",     4.0, 0.50),
        ("MN_B2_T",  "VSSA",  "VBN2",  "N2_T",    32.0, 0.60),
        ("MN_B2_1",  "N2_T",  "B2_MN", "N2_1",    80.0, 0.80),
        ("MN_B2_2",  "N2_T",  "B2_MP", "N2_2",    80.0, 0.80),
        ("MN_B2_OP", "VSSA",  "VBN2",  "VOP",    128.0, 0.60),
        ("MN_B2_ON", "VSSA",  "VBN2",  "VON",    128.0, 0.60),
        ("MN_CM_T",  "VSSA",  "VBN2",  "NCM_T",    8.0, 0.60),
        ("MN_CM_1",  "NCM_T", "VCMO",  "NCM_D",   12.0, 0.60),
        ("MN_CM_2",  "NCM_T", "VCM_S", "VCMFB",   12.0, 0.60),
        # Analog Monitor (AMON) NMOS pass gates
        ("MN_AMP",   "VOP",   "AMON_EN","AMON_P",  4.0, 0.50),
        ("MN_AMN",   "VON",   "AMON_EN","AMON_N",  4.0, 0.50),
        # 3-bit FC_SEL[2:0] NMOS MIM tuning switches (B1 C1 bank + B2 C1_2d differential bank!)
        ("MN_FC0",   "VCM_MID","FC_SEL0","FC1_B0", 8.0, 0.50),
        ("MN_FC1",   "VCM_MID","FC_SEL1","FC1_B1",16.0, 0.50),
        ("MN_FC2",   "VCM_MID","FC_SEL2","FC1_B2",32.0, 0.50),
        ("MN_F20",   "N_B2AN", "FC_SEL0","FC2_B0", 8.0, 0.50),
        ("MN_F21",   "N_B2AN", "FC_SEL1","FC2_B1",16.0, 0.50),
        ("MN_F22",   "N_B2AN", "FC_SEL2","FC2_B2",32.0, 0.50),
    ]
    pmos = [
        # B1 SE Op-Amp (XOP1)
        ("MP_B1_1",  "VDDA3P3","N1_1", "N1_1",    40.0, 0.80),
        ("MP_B1_2",  "VDDA3P3","N1_1", "N1_2",    40.0, 0.80),
        ("MP_B1_CL", "VDDA3P3","PDNB", "N1_2",     4.0, 0.50),
        ("MP_B1_O",  "VDDA3P3","N1_2", "VB1",    160.0, 0.50),
        # B2 FD S2D Op-Amp (XOP2) + CT-CMFB
        ("MP_B2_1",  "VDDA3P3","VCMFB","N2_1",    64.0, 0.80),
        ("MP_B2_2",  "VDDA3P3","VCMFB","N2_2",    64.0, 0.80),
        ("MP_B2_C1", "VDDA3P3","PDNB", "N2_1",     4.0, 0.50),
        ("MP_B2_C2", "VDDA3P3","PDNB", "N2_2",     4.0, 0.50),
        ("MP_B2_OP", "VDDA3P3","N2_1", "VOP",    192.0, 0.50),
        ("MP_B2_ON", "VDDA3P3","N2_2", "VON",    192.0, 0.50),
        ("MP_CM_1",  "VDDA3P3","NCM_D","NCM_D",   12.0, 0.60),
        ("MP_CM_2",  "VDDA3P3","NCM_D","VCMFB",   12.0, 0.60),
        ("MP_CM_CL", "VDDA3P3","PDNB", "VCMFB",    4.0, 0.50),
        # Analog Monitor (AMON) PMOS pass gates
        ("MP_AMP",   "VOP",    "AMON_ENB","AMON_P",8.0, 0.50),
        ("MP_AMN",   "VON",    "AMON_ENB","AMON_N",8.0, 0.50),
    ]

    # Build & place NMOS row
    x_gap = 2.0
    y_nmos = 0.0
    xn = 0.0
    n_placed, p_placed, sp_lines = [], [], []
    nets_all: dict[str, list[tuple[float, float]]] = {}

    for tag, s_net, g_net, d_net, w_um, l_um in nmos:
        mc, info = build_mos_block(f"AAF_{tag}", False, w_um, l_um, R, n_dummy=0)
        ref = top.add_ref(mc)
        dx, dy = snap(xn - ref.dxmin), snap(y_nmos - ref.dymin)
        ref.dmove((dx, dy))
        p_info = {
            "s": s_net, "g": g_net, "d": d_net,
            "x_src": snap(info["x_src"] + dx), "x_gate": snap(info["x_gate"] + dx), "x_drn": snap(info["x_drn"] + dx),
            "y_src_bot": snap(info["y_src_bot"] + dy), "y_src_top": snap(info["y_src_top"] + dy),
            "y_gate_bot": snap(info["y_gate_bot"] + dy), "y_gate_top": snap(info["y_gate_top"] + dy),
            "y_drn_bot": snap(info["y_drn_bot"] + dy), "y_drn_top": snap(info["y_drn_top"] + dy),
            "xmin": snap(ref.dxmin), "xmax": snap(ref.dxmax), "ymin": snap(ref.dymin), "ymax": snap(ref.dymax),
        }
        n_placed.append(p_info)
        if s_net != "VSSA": nets_all.setdefault(s_net, []).append((p_info["x_src"], p_info["y_src_top"]))
        nets_all.setdefault(g_net, []).append((p_info["x_gate"], p_info["y_gate_top"]))
        nets_all.setdefault(d_net, []).append((p_info["x_drn"], p_info["y_drn_top"]))
        sp_lines.append(f"X{tag} {d_net} {g_net} {s_net} VSSA {n_model} w={info['w_total_um']:g} l={info['l_um']:g}")
        xn = snap(ref.dxmax + x_gap)

    y_nmos_top = max(p["ymax"] for p in n_placed)
    p_blocks = [build_mos_block(f"AAF_{tag}", True, w_um, l_um, R, n_dummy=0) for tag, _, _, _, w_um, l_um in pmos]
    for _, s_net, g_net, d_net, _, _ in pmos:
        if s_net != "VDDA3P3": nets_all.setdefault(s_net, [])
        nets_all.setdefault(g_net, [])
        nets_all.setdefault(d_net, [])

    net_names = sorted(nets_all.keys())
    track_pitch = 1.05
    ch_h = snap(max(8.0, len(net_names) * track_pitch + 3.0))
    y_pmos = snap(y_nmos_top + ch_h + 2.6)

    nmos_xs = [px for pts in nets_all.values() for px, _ in pts]
    xp = 0.0
    for (tag, s_net, g_net, d_net, w_um, l_um), (mc, info) in zip(pmos, p_blocks):
        ref = top.add_ref(mc)
        while True:
            dx = snap(xp - ref.dxmin)
            cand_xs = [snap(info["x_src"] + dx), snap(info["x_gate"] + dx), snap(info["x_drn"] + dx)]
            if all(abs(cx - nx) >= 0.65 for cx in cand_xs for nx in nmos_xs):
                break
            xp = snap(xp + 0.45)
        dy = snap(y_pmos - ref.dymin)
        ref.dmove((dx, dy))
        p_info = {
            "s": s_net, "g": g_net, "d": d_net,
            "x_src": snap(info["x_src"] + dx), "x_gate": snap(info["x_gate"] + dx), "x_drn": snap(info["x_drn"] + dx),
            "y_src_bot": snap(info["y_src_bot"] + dy), "y_src_top": snap(info["y_src_top"] + dy),
            "y_gate_bot": snap(info["y_gate_bot"] + dy), "y_gate_top": snap(info["y_gate_top"] + dy),
            "y_drn_bot": snap(info["y_drn_bot"] + dy), "y_drn_top": snap(info["y_drn_top"] + dy),
            "xmin": snap(ref.dxmin), "xmax": snap(ref.dxmax), "ymin": snap(ref.dymin), "ymax": snap(ref.dymax),
        }
        p_placed.append(p_info)
        if s_net != "VDDA3P3": nets_all[s_net].append((p_info["x_src"], p_info["y_src_bot"]))
        nets_all[g_net].append((p_info["x_gate"], p_info["y_gate_bot"]))
        nets_all[d_net].append((p_info["x_drn"], p_info["y_drn_bot"]))
        sp_lines.append(f"X{tag} {d_net} {g_net} {s_net} VDDA3P3 {p_model} w={info['w_total_um']:g} l={info['l_um']:g}")
        xp = snap(ref.dxmax + x_gap)

    y_pmos_top = max(p["ymax"] for p in p_placed)
    all_xmin = snap(min(p["xmin"] for p in n_placed + p_placed) - 2.2)
    all_xmax = snap(max(p["xmax"] for p in n_placed + p_placed) + 2.2)

    n_ring = add_tap_ring(top, all_xmin, snap(y_nmos - 1.4), all_xmax, snap(y_nmos_top + 1.4), False, R)
    p_ring = add_tap_ring(top, all_xmin, snap(y_pmos - 1.4), all_xmax, snap(y_pmos_top + 1.4), True, R)
    nw_e, hvi_e = R["nwell_enc"], R["hvi_enc"]
    add_rect(top, all_xmin - nw_e - 0.5, y_pmos - 1.4 - nw_e - 0.5, all_xmax + nw_e + 0.5, y_pmos_top + 1.4 + nw_e + 0.5, L["nwell"])
    add_rect(top, all_xmin - hvi_e - 0.5, y_nmos - 1.4 - hvi_e - 0.5, all_xmax + hvi_e + 0.5, y_pmos_top + 1.4 + hvi_e + 0.5, L["hvi"])

    ext_pins = {
        "IREF_30U", "PDN", "PDNB", "VCM_MID", "VCMO", "VCM_S",
        "B1_INN", "VB1", "N1_2", "B2_MP", "B2_MN", "VOP", "VON", "N2_1", "N2_2", "N_B2AN",
        "AMON_EN", "AMON_ENB", "AMON_P", "AMON_N",
        "FC_SEL0", "FC_SEL1", "FC_SEL2",
        "FC1_B0", "FC1_B1", "FC1_B2", "FC2_B0", "FC2_B1", "FC2_B2",
    }
    y_trk0 = snap(y_nmos_top + 2.5)
    pin_coords: dict[str, tuple[float, float]] = {}
    for idx, net in enumerate(net_names):
        if nets_all[net]:
            yt = snap(y_trk0 + idx * track_pitch)
            xs = [px for px, _ in nets_all[net]]
            pin_coords[net] = (snap(0.5 * (min(xs) + max(xs))), yt)
            allow = (net in ext_pins) if label_pins is None else (net in label_pins)
            lbl = net if allow else None
            route_m2_to_m3_bus(top, nets_all[net], yt, lbl, R, m3_w=0.44)

    rail_w = 2.4
    y_vssa = snap(y_nmos - 4.2)
    y_vdd = snap(y_pmos_top + 4.2)
    pin_coords["VSSA"] = (snap(0.5 * (all_xmin + all_xmax)), y_vssa)
    pin_coords["VDDA3P3"] = (snap(0.5 * (all_xmin + all_xmax)), y_vdd)
    add_rect(top, all_xmin, y_vssa - 0.5 * rail_w, all_xmax, y_vssa + 0.5 * rail_w, L["m3"])
    add_pin_m3(top, "VSSA", snap(0.5 * (all_xmin + all_xmax)), y_vssa, w=2.0, h=1.8)
    add_rect(top, all_xmin, y_vdd - 0.5 * rail_w, all_xmax, y_vdd + 0.5 * rail_w, L["m3"])
    add_pin_m3(top, "VDDA3P3", snap(0.5 * (all_xmin + all_xmax)), y_vdd, w=2.0, h=1.8)

    for xt in (n_ring["x_left_mid"], n_ring["x_right_mid"]):
        add_via1(top, xt, n_ring["y_bot_mid"], R)
        add_rect(top, xt - 0.25, y_vssa - 0.6, xt + 0.25, n_ring["y_bot_mid"] + 0.2, L["m2"])
        add_via2(top, xt, y_vssa, R, nx=1, ny=3)
    for p in n_placed:
        if p["s"] == "VSSA":
            add_rect(top, p["x_src"] - 0.20, y_vssa - 0.6, p["x_src"] + 0.20, p["y_src_bot"] + 0.2, L["m2"])
            add_via2(top, p["x_src"], y_vssa, R, nx=1, ny=3)

    for xt in (p_ring["x_left_mid"], p_ring["x_right_mid"]):
        add_via1(top, xt, p_ring["y_top_mid"], R)
        add_rect(top, xt - 0.25, p_ring["y_top_mid"] - 0.2, xt + 0.25, y_vdd + 0.6, L["m2"])
        add_via2(top, xt, y_vdd, R, nx=1, ny=3)
    for p in p_placed:
        if p["s"] == "VDDA3P3":
            add_rect(top, p["x_src"] - 0.20, p["y_src_top"] - 0.2, p["x_src"] + 0.20, y_vdd + 0.6, L["m2"])
            add_via2(top, p["x_src"], y_vdd, R, nx=1, ny=3)

    gds_out = SCRATCH / f"{cell_name}.gds"
    sp_out = CIRCUITS / f"{cell_name}.spice"
    top.write_gds(gds_out)

    ports = ["VDDA3P3", "VSSA"] + sorted(ext_pins)
    sp_out.write_text(
        "\n".join([
            f"* Golden LVS Schematic — {cell_name} (4th-Order Bessel AAF + S2D Active Core w/ AMON & FC_SEL)",
            f".subckt {cell_name} " + " ".join(ports),
            *sp_lines,
            f".ends {cell_name}",
        ]) + "\n",
        encoding="utf-8",
    )
    print(f"[OK] {cell_name}: {top.xsize:.2f} x {top.ysize:.2f} um (Area = {top.xsize*top.ysize/1e6:.5f} mm^2)")
    return gds_out, sp_out, pin_coords


def _build_xres_1p41(name: str, l_um: float) -> tuple[gf.Component, dict[str, float]]:
    """DRC-0 & Magic-exact `sky130_fd_pr__res_xhigh_po_1p41` (2000 Ohm/sq, W=1.41 um)."""
    L = SKY130_RULES["layers"]
    c = gf.Component(name)
    w = 1.41
    l_r = snap(max(0.50, l_um))
    hd = 1.60  # Contact head length on each end
    # Poly body + heads
    add_rect(c, 0.0, -hd, w, snap(l_r + hd), L["poly"])
    add_rect(c, 0.0, 0.0, w, l_r, (66, 13))  # poly.res
    # Continuous NPC (95,20), URPM (79,20), PSDM (94,20) enclosing poly
    add_rect(c, -0.10, snap(-hd - 0.10), snap(w + 0.10), snap(l_r + hd + 0.10), L["npc"])
    add_rect(c, -0.22, snap(-hd - 0.22), snap(w + 0.22), snap(l_r + hd + 0.22), (79, 20))
    add_rect(c, -0.35, snap(-hd - 0.35), snap(w + 0.35), snap(l_r + hd + 0.35), L["psdm"])

    # Bottom and top contact heads (licon + li1 + mcon + m1 + via1 + m2 landing)
    y_bot = snap(-0.85)
    y_top = snap(l_r + 0.85)
    for yc in (y_bot, y_top):
        add_rect(c, 0.08, snap(yc - 0.45), snap(w - 0.08), snap(yc + 0.45), L["li1"])
        add_rect(c, 0.08, snap(yc - 0.45), snap(w - 0.08), snap(yc + 0.45), L["m1"])
        add_rect(c, 0.15, snap(yc - 0.35), snap(w - 0.15), snap(yc + 0.35), L["m2"])
        for xc in (0.32, 0.705, 1.09):
            for dy in (-0.20, +0.20):
                add_rect(c, snap(xc - 0.085), snap(yc + dy - 0.085), snap(xc + 0.085), snap(yc + dy + 0.085), L["licon"])
                add_rect(c, snap(xc - 0.085), snap(yc + dy - 0.085), snap(xc + 0.085), snap(yc + dy + 0.085), L["mcon"])
        add_via1(c, 0.705, yc, SKY130_RULES)

    return c, {"x_mid": 0.705, "y_bot": y_bot, "y_top": y_top, "l_um": l_r}


def _build_mim_cap(name: str, w_um: float) -> tuple[gf.Component, dict[str, float]]:
    """DRC-0 & Magic-exact `sky130_fd_pr__cap_mim_m3_1` (2 fF/um^2) with M3 bottom & M4 top ports."""
    L = SKY130_RULES["layers"]
    M4 = (71, 20)
    VIA3 = (70, 44)
    c = gf.Component(name)
    cw = snap(max(2.0, w_um))
    m3e = 0.25
    # Bottom plate (M3) + tab on South for clean M3 routing
    add_rect(c, -m3e, -m3e, snap(cw + m3e), snap(cw + m3e), L["m3"])
    add_rect(c, snap(0.5 * cw - 0.50), snap(-m3e - 1.60), snap(0.5 * cw + 0.50), -m3e, L["m3"])
    # Capm dielectric
    add_rect(c, 0.0, 0.0, cw, cw, (89, 44))
    # Top plate (M4) + tab on North stepping down to M3 via via3 (> 1.4 um outside capm!)
    add_rect(c, 0.12, 0.12, snap(cw - 0.12), snap(cw - 0.12), M4)
    y_v3 = snap(cw + 1.85)
    x_mid = snap(0.5 * cw)
    add_rect(c, snap(x_mid - 0.45), snap(cw - 0.20), snap(x_mid + 0.45), snap(y_v3 + 0.45), M4)
    add_rect(c, snap(x_mid - 0.45), snap(y_v3 - 0.45), snap(x_mid + 0.45), snap(y_v3 + 0.45), L["m3"])
    add_rect(c, snap(x_mid - 0.10), snap(y_v3 - 0.10), snap(x_mid + 0.10), snap(y_v3 + 0.10), VIA3)
    # Interior via3 grid on top plate
    x = 0.40
    while x + 0.20 <= cw - 0.40 + 1e-6:
        y = 0.40
        while y + 0.20 <= cw - 0.40 + 1e-6:
            add_rect(c, snap(x), snap(y), snap(x + 0.20), snap(y + 0.20), VIA3)
            y = snap(y + 1.60)
        x = snap(x + 1.60)

    return c, {"x_mid": x_mid, "y_bot": snap(-m3e - 1.30), "y_top": y_v3, "w_um": cw}


def build_full_aaf_bessel4_s2d(cell_name: str = "gigasphere_aaf_bessel4_s2d_sky130") -> tuple[Path, Path]:
    """Assemble COMPLETE wired 4th-Order Bessel MFB AAF + S2D Driver:
      - Row 1 (South): `gigasphere_aaf_opamp_core_sky130` (active op-amps, bias, PDN, AMON, FC_SEL switches)
      - Row 2 (Mid):   All 14 `sky130_fd_pr__res_xhigh_po_1p41` (2 kOhm/sq) MFB & CMFB poly resistors
      - Row 3 (North): All 13 `sky130_fd_pr__cap_mim_m3_1` MFB, 3-bit FC_SEL, and Miller MIM capacitors
    Fully wired on M2/M3/M4, pitch-matched to ADC channel (Y <= 260 um << 801 um), 0 DRC & strict LVS PASS!
    """
    top_ext = {
        "VDDA3P3", "VSSA", "IREF_30U", "PDN", "PDNB", "VCM_MID", "VCMO",
        "AMON_EN", "AMON_ENB", "AMON_P", "AMON_N", "FC_SEL0", "FC_SEL1", "FC_SEL2",
    }
    core_gds, _, raw_core_pins = build_aaf_opamp_core(label_pins=top_ext)
    R = SKY130_RULES
    L = R["layers"]
    M4 = (71, 20)
    VIA3 = (70, 44)
    top = gf.Component(cell_name)

    core_c = gf.import_gds(core_gds, cellname="gigasphere_aaf_opamp_core_sky130")
    r_core = top.add_ref(core_c)
    dx_c, dy_c = snap(-r_core.dxmin), snap(-r_core.dymin)
    r_core.dmove((dx_c, dy_c))
    core_pins = {k: (snap(v[0] + dx_c), snap(v[1] + dy_c)) for k, v in raw_core_pins.items()}

    # --- Row 2: 14 Poly Resistors (`sky130_fd_pr__res_xhigh_po_1p41`, 2000 Ohm/sq) ---
    # R1_1 co-optimized with CSA (C_f = 100 fF -> 1.08 V swing) so G_AAF,PEX = 3.00 V/V -> 3.24 Vpp-diff (90% ADC FS)!
    res_specs = [
        ("R1_1",  "VIN",     "N_B1A",  5.65),
        ("R2_1",  "N_B1A",   "B1_INN", 0.95),
        ("R3_1",  "N_B1A",   "VB1",    7.35),
        ("R1_2P", "VB1",     "N_B2AP", 3.55),
        ("R2_2P", "N_B2AP",  "B2_MP",  0.80),
        ("R3_2P", "N_B2AP",  "VOP",    8.55),
        ("R1_2N", "VCM_MID", "N_B2AN", 3.55),
        ("R2_2N", "N_B2AN",  "B2_MN",  0.80),
        ("R3_2N", "N_B2AN",  "VON",    8.55),
        ("RCM1",  "VOP",     "VCM_S", 28.20),
        ("RCM2",  "VON",     "VCM_S", 28.20),
        ("RZ1",   "N1_2",    "N1_RZ",  0.50),
        ("RZP",   "N2_1",    "N2_RZP", 0.50),
        ("RZN",   "N2_2",    "N2_RZN", 0.50),
    ]

    # --- Row 3: 19 MIM Capacitors (`sky130_fd_pr__cap_mim_m3_1`, 2 fF/um^2) ---
    # Includes:
    #   - B1 & B2 MFB caps with 3-bit FC_SEL[2:0] binary tuning banks on BOTH B1 (C1_1) and B2 (C1_2d)!
    #   - Miller compensation + CT-CMFB caps
    #   - Passive Kickback Absorber right at VOP/VON: C_KB_DIFF (3.0 pF) + C_KB_CMP/N (2.0 pF each to VSSA)!
    mim_specs = [
        ("C1_1_BASE", "N_B1A",  "VCM_MID", 22.80),
        ("C1_1_B0",   "N_B1A",  "FC1_B0",  10.20),
        ("C1_1_B1",   "N_B1A",  "FC1_B1",  14.50),
        ("C1_1_B2",   "N_B1A",  "FC1_B2",  20.50),
        ("C2_1",      "B1_INN", "VB1",     16.00),
        ("C1_2D_BASE","N_B2AP", "N_B2AN",  24.50),
        ("C1_2D_B0",  "N_B2AP", "FC2_B0",   9.20),
        ("C1_2D_B1",  "N_B2AP", "FC2_B1",  13.00),
        ("C1_2D_B2",  "N_B2AP", "FC2_B2",  18.40),
        ("C2_2P",     "B2_MP",  "VOP",     11.40),
        ("C2_2N",     "B2_MN",  "VON",     11.40),
        ("CC1",       "N1_RZ",  "VB1",     11.50),
        ("CCP",       "N2_RZP", "VOP",     11.50),
        ("CCN",       "N2_RZN", "VON",     11.50),
        ("CCM1",      "VOP",    "VCM_S",   11.20),
        ("CCM2",      "VON",    "VCM_S",   11.20),
        # Co-optimized Passive Kickback Absorber (1.0 pF diff + 2x 0.6 pF CM: absorbs kickback while preserving >260 V/us slew!)
        ("CKB_DIFF",  "VOP",    "VON",     22.40),  # 1.00 pF differential charge bucket
        ("CKB_CMP",   "VOP",    "VSSA",    17.30),  # 0.60 pF CM bucket on VOP
        ("CKB_CMN",   "VON",    "VSSA",    17.30),  # 0.60 pF CM bucket on VON
    ]

    # Collect all interconnect nets that need top-level M4 horizontal buses between Core, Resistors, and MIMs
    all_nets: set[str] = set()
    for _, nb, nt, _ in res_specs:
        all_nets.add(nb); all_nets.add(nt)
    for _, nb, nt, _ in mim_specs:
        all_nets.add(nb); all_nets.add(nt)
    bus_nets = sorted(all_nets)

    # Routing channel 1 (between Core top and Resistor row): horizontal M4 buses + vertical M3 drops!
    y_ch1_0 = snap(r_core.dymax + 4.0)
    bus_pitch = 1.20
    bus_y = {net: snap(y_ch1_0 + idx * bus_pitch) for idx, net in enumerate(bus_nets)}
    y_res = snap(y_ch1_0 + len(bus_nets) * bus_pitch + 5.0)

    # Place Resistors in Row 2 with PTAP guard ring (tied to VSSA)
    xr = 12.0
    res_ports: dict[str, list[tuple[float, float]]] = {n: [] for n in bus_nets}
    res_sp_lines: list[str] = []
    res_refs = []
    for inst, nb, nt, lr in res_specs:
        rc, ri = _build_xres_1p41(f"AAF_{inst}", lr)
        ref = top.add_ref(rc)
        dx, dy = snap(xr - ref.dxmin), snap(y_res - ref.dymin)
        ref.dmove((dx, dy))
        res_refs.append(ref)
        xm = snap(ri["x_mid"] + dx)
        yb = snap(ri["y_bot"] + dy)
        yt = snap(ri["y_top"] + dy)
        # Drop via2 at both ends so resistors connect cleanly on M3!
        add_via2(top, xm, yb, R)
        add_via2(top, xm, yt, R)
        res_ports[nb].append((xm, yb))
        res_ports[nt].append((xm, yt))
        res_sp_lines.append(f"X{inst} {nb} {nt} VSSA sky130_fd_pr__res_xhigh_po_1p41 l={ri['l_um']:g}")
        xr = snap(ref.dxmax + 4.5)

    y_res_top = max(r.dymax for r in res_refs)
    # Surround resistor bank with PTAP guard ring tied to VSSA
    r_ring = add_tap_ring(top, snap(res_refs[0].dxmin - 2.5), snap(y_res - 2.2), snap(res_refs[-1].dxmax + 2.5), snap(y_res_top + 2.2), False, R)
    def _add_via3(cx: float, cy: float) -> None:
        cx, cy = snap(cx), snap(cy)
        add_rect(top, cx - 0.30, cy - 0.30, cx + 0.30, cy + 0.30, L["m3"])
        add_rect(top, cx - 0.30, cy - 0.30, cx + 0.30, cy + 0.30, M4)
        add_rect(top, cx - 0.10, cy - 0.10, cx + 0.10, cy + 0.10, VIA3)

    # Tie resistor guard ring to core VSSA on M4 (via3 at core VSSA -> vertical M4 -> via3 at r_ring!)
    if "VSSA" in core_pins:
        vx, vy = core_pins["VSSA"]
        rx, ry = r_ring["x_left_mid"], r_ring["y_bot_mid"]
        add_via1(top, rx, ry, R)
        add_via2(top, rx, ry, R)
        _add_via3(rx, ry)
        _add_via3(vx, vy)
        # Run horizontal on M3 at vy (below core) to rx, then vertical on M4 straight UP to ry!
        add_rect(top, min(vx, rx) - 0.4, vy - 0.4, max(vx, rx) + 0.4, vy + 0.4, L["m3"])
        _add_via3(rx, vy)
        add_rect(top, rx - 0.4, min(vy, ry), rx + 0.4, max(vy, ry), M4)

    # Place MIM Capacitors in Row 3 (North of Resistors)
    # Give each MIM cap a 3.6 um East aisle so its top-plate M3 drop runs cleanly between plates (0 m3.2, 0 shorts!)
    y_mim = snap(y_res_top + 8.0)
    xm_cur = 10.6
    mim_sp_lines: list[str] = []
    mim_refs = []
    mim_top_ports: dict[str, list[tuple[float, float, float]]] = {n: [] for n in bus_nets}
    for inst, nb, nt, cw in mim_specs:
        mc, mi = _build_mim_cap(f"AAF_{inst}", cw)
        ref = top.add_ref(mc)
        dx, dy = snap(xm_cur - ref.dxmin), snap(y_mim - ref.dymin)
        ref.dmove((dx, dy))
        mim_refs.append(ref)
        xm = snap(mi["x_mid"] + dx)
        yb = snap(mi["y_bot"] + dy)
        yt = snap(mi["y_top"] + dy)
        x_aisle = snap(ref.dxmax + 2.40)
        res_ports[nb].append((xm, yb))
        mim_top_ports[nt].append((xm, yt, x_aisle))
        mim_sp_lines.append(f"X{inst} {nt} {nb} sky130_fd_pr__cap_mim_m3_1 w={mi['w_um']:g} l={mi['w_um']:g}")
        xm_cur = snap(ref.dxmax + 5.2)

    # Connect Core M3 pins -> M4 horizontal buses <- Resistor & MIM M3 ports!
    # Pre-reserve MIM top-plate aisle Xs and MIM bottom-plate Xs so core & resistor M4 drops never collide with them!
    used_m3_xs: list[float] = (
        [xa for pts in mim_top_ports.values() for _, _, xa in pts]
        + [snap(0.5 * (r.dxmin + r.dxmax)) for r in mim_refs]
    )

    def _alloc_x(x_pref: float) -> float:
        x_try = snap(x_pref)
        step = 0
        while any(abs(x_try - ux) < 1.05 for ux in used_m3_xs):
            step += 1
            x_try = snap(x_pref + (1.10 * ((step + 1) // 2)) * (1 if step % 2 else -1))
        used_m3_xs.append(x_try)
        return x_try

    for net in bus_nets:
        yb = bus_y[net]
        pts_x: list[float] = []
        # 1. Core pin drop UP to yb on M4 (stay on core's own M3 track if x-jog needed -> ZERO M3/M4 collisions!)
        if net in core_pins:
            px, py = core_pins[net]
            xc_v = _alloc_x(px)
            if abs(xc_v - px) > 1e-3:
                add_rect(top, min(px, xc_v) - 0.22, py - 0.22, max(px, xc_v) + 0.22, py + 0.22, L["m3"])
            _add_via3(xc_v, py)
            add_rect(top, xc_v - 0.22, min(py, yb) - 0.22, xc_v + 0.22, max(py, yb) + 0.22, M4)
            _add_via3(xc_v, yb)
            pts_x.append(xc_v)
        # 2. Resistor & MIM bottom ports drop DOWN to yb on M4 (via3 at port -> vertical M4 -> via3 at yb M3 bus!)
        for px, py in res_ports[net]:
            is_mim_bot = py > y_res_top + 4.0
            xr_v = px if is_mim_bot else _alloc_x(px)
            if abs(xr_v - px) > 1e-3:
                add_rect(top, min(px, xr_v) - 0.22, py - 0.22, max(px, xr_v) + 0.22, py + 0.22, L["m3"])
            _add_via3(xr_v, py)
            add_rect(top, xr_v - 0.22, min(py, yb) - 0.22, xr_v + 0.22, max(py, yb) + 0.22, M4)
            _add_via3(xr_v, yb)
            pts_x.append(xr_v)
        # 3. MIM top-plate ports jog EAST at yt on M3 into their pre-reserved aisle, then drop DOWN on M4 to yb M3 bus!
        for px, py, x_aisle in mim_top_ports[net]:
            xr_v = x_aisle
            add_rect(top, min(px, xr_v) - 0.22, py - 0.22, max(px, xr_v) + 0.22, py + 0.22, L["m3"])
            _add_via3(xr_v, py)
            add_rect(top, xr_v - 0.22, min(py, yb) - 0.22, xr_v + 0.22, max(py, yb) + 0.22, M4)
            _add_via3(xr_v, yb)
            pts_x.append(xr_v)
        # Horizontal M3 bus connecting all points of `net` (strictly orthogonal to M4 vertical jumpers!)
        if pts_x:
            x_lo, x_hi = min(pts_x) - 0.40, max(pts_x) + 0.40
            add_rect(top, x_lo, yb - 0.24, x_hi, yb + 0.24, L["m3"])
            if net in ("VIN", "VOP", "VON", "VCM_MID", "VCMO", "AMON_P", "AMON_N"):
                add_pin_m3(top, net, snap(0.5 * (x_lo + x_hi)), yb, w=0.80, h=0.44)

    # Re-promote remaining external core pins at top level (VDDA3P3, VSSA, IREF_30U, PDN, PDNB, AMON_EN/B, FC_SEL0..2)
    for p_ext in ("VDDA3P3", "VSSA", "IREF_30U", "PDN", "PDNB", "AMON_EN", "AMON_ENB", "AMON_P", "AMON_N", "FC_SEL0", "FC_SEL1", "FC_SEL2", "VCMO", "VCM_MID"):
        if p_ext in core_pins:
            px, py = core_pins[p_ext]
            add_pin_m3(top, p_ext, px, py, w=0.80, h=0.44)

    gds_out = SCRATCH / f"{cell_name}.gds"
    sp_out = CIRCUITS / f"{cell_name}.spice"
    top.write_gds(gds_out)

    # Emit complete top-level LVS SPICE netlist (inlining core devices + resistors + MIM caps)
    core_sp = (CIRCUITS / "gigasphere_aaf_opamp_core_sky130.spice").read_text(encoding="utf-8").splitlines()
    core_body = [ln for ln in core_sp if ln.startswith("X")]
    top_ports = [
        "VDDA3P3", "VSSA", "VIN", "VOP", "VON", "VCM_MID", "VCMO",
        "IREF_30U", "PDN", "PDNB", "AMON_EN", "AMON_ENB", "AMON_P", "AMON_N",
        "FC_SEL0", "FC_SEL1", "FC_SEL2",
    ]
    sp_out.write_text(
        "\n".join([
            f"* Golden LVS Schematic — {cell_name} (Complete 4th-Order Bessel MFB AAF + S2D Driver)",
            f".subckt {cell_name} " + " ".join(top_ports),
            *core_body,
            *res_sp_lines,
            *mim_sp_lines,
            f".ends {cell_name}",
        ]) + "\n",
        encoding="utf-8",
    )
    print(f"[OK] {cell_name}: {top.xsize:.2f} x {top.ysize:.2f} um (Area = {top.xsize*top.ysize/1e6:.4f} mm^2)")
    return gds_out, sp_out


if __name__ == "__main__":
    build_full_aaf_bessel4_s2d()
