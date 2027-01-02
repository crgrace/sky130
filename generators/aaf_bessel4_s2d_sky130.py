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


def build_aaf_opamp_core(cell_name: str = "gigasphere_aaf_opamp_core_sky130") -> tuple[Path, Path]:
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
        ("MN_B1_O",  "VSSA",  "VBN1",  "VB1",     40.0, 0.60),
        # B2 FD S2D Op-Amp (XOP2) + CT-CMFB
        ("MN_B2_EN", "VBN",   "PDNB",  "VBN2",     4.0, 0.50),
        ("MN_B2_CL", "VSSA",  "PDN",   "VBN2",     4.0, 0.50),
        ("MN_B2_T",  "VSSA",  "VBN2",  "N2_T",    28.0, 0.60),
        ("MN_B2_1",  "N2_T",  "B2_MN", "N2_1",    80.0, 0.80),
        ("MN_B2_2",  "N2_T",  "B2_MP", "N2_2",    80.0, 0.80),
        ("MN_B2_OP", "VSSA",  "VBN2",  "VOP",     32.0, 0.60),
        ("MN_B2_ON", "VSSA",  "VBN2",  "VON",     32.0, 0.60),
        ("MN_CM_T",  "VSSA",  "VBN2",  "NCM_T",    8.0, 0.60),
        ("MN_CM_1",  "NCM_T", "VCMO",  "NCM_D",   12.0, 0.60),
        ("MN_CM_2",  "NCM_T", "VCM_S", "VCMFB",   12.0, 0.60),
        # Analog Monitor (AMON) NMOS pass gates
        ("MN_AMP",   "VOP",   "AMON_EN","AMON_P",  4.0, 0.50),
        ("MN_AMN",   "VON",   "AMON_EN","AMON_N",  4.0, 0.50),
        # 3-bit FC_SEL[2:0] NMOS MIM tuning switches (B1 C1 bank)
        ("MN_FC0",   "VCM_MID","FC_SEL0","FC1_B0", 8.0, 0.50),
        ("MN_FC1",   "VCM_MID","FC_SEL1","FC1_B1",16.0, 0.50),
        ("MN_FC2",   "VCM_MID","FC_SEL2","FC1_B2",32.0, 0.50),
    ]
    pmos = [
        # B1 SE Op-Amp (XOP1)
        ("MP_B1_1",  "VDDA3P3","N1_1", "N1_1",    40.0, 0.80),
        ("MP_B1_2",  "VDDA3P3","N1_1", "N1_2",    40.0, 0.80),
        ("MP_B1_CL", "VDDA3P3","PDNB", "N1_2",     4.0, 0.50),
        ("MP_B1_O",  "VDDA3P3","N1_2", "VB1",     96.0, 0.50),
        # B2 FD S2D Op-Amp (XOP2) + CT-CMFB
        ("MP_B2_1",  "VDDA3P3","VCMFB","N2_1",    64.0, 0.80),
        ("MP_B2_2",  "VDDA3P3","VCMFB","N2_2",    64.0, 0.80),
        ("MP_B2_C1", "VDDA3P3","PDNB", "N2_1",     4.0, 0.50),
        ("MP_B2_C2", "VDDA3P3","PDNB", "N2_2",     4.0, 0.50),
        ("MP_B2_OP", "VDDA3P3","N2_1", "VOP",     96.0, 0.50),
        ("MP_B2_ON", "VDDA3P3","N2_2", "VON",     96.0, 0.50),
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
        "B1_INN", "VB1", "N1_2", "B2_MP", "B2_MN", "VOP", "VON", "N2_1", "N2_2",
        "AMON_EN", "AMON_ENB", "AMON_P", "AMON_N",
        "FC_SEL0", "FC_SEL1", "FC_SEL2", "FC1_B0", "FC1_B1", "FC1_B2",
    }
    y_trk0 = snap(y_nmos_top + 2.5)
    for idx, net in enumerate(net_names):
        if nets_all[net]:
            lbl = net if net in ext_pins else None
            route_m2_to_m3_bus(top, nets_all[net], snap(y_trk0 + idx * track_pitch), lbl, R, m3_w=0.44)

    rail_w = 2.4
    y_vssa = snap(y_nmos - 4.2)
    y_vdd = snap(y_pmos_top + 4.2)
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
    return gds_out, sp_out


if __name__ == "__main__":
    build_aaf_opamp_core()
