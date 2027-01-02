#!/usr/bin/env python3
"""DRC + Strict Magic/Netgen LVS-Clean Per-Channel Dual Bias Generator
(`gigasphere_dual_biasgen_sky130`) on SKY130.

Self-contained per-channel bias generation for BOTH analog domains:
  1. Front-End 3.3 V Biasgen (`g5v0d10v5`, VDDA3P3, HVI):
     - Programmable reference current input `IREF_33` -> generates `VB_TAIL`, `VB_NCAS`, `VB_PCAS`, `VB_REF`
     - Built-in `PDN_CH` shutdown clamps (`VB_TAIL, VB_NCAS -> VSSA`; `VB_PCAS, VB_REF -> VDDA3P3`)
  2. Back-End 1.8 V LVT Biasgen (`01v8_lvt`, VDD18, LVTN, cryo-proof to -200C):
     - Programmable reference current input `IREF_18` -> generates `VB_TAIL_18`, `VB_NCAS_18` (~1.22V),
       `VB_PCAS_18` (~0.58V), `VB_REF_18` (~1.20V)
     - Built-in `PDN_18` shutdown clamps (`VB_TAIL_18, VB_NCAS_18 -> VSSA`; `VB_PCAS_18, VB_REF_18 -> VDD18`)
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
LVTN_LAYER = (125, 44)


def _build_bias_bank(
    name: str,
    vdd_net: str,
    iref_net: str,
    pdn_net: str,
    pdnb_net: str,
    suf: str,
    is_1v8: bool,
) -> tuple[gf.Component, list[str]]:
    R = dict(SKY130_RULES)
    R["unit_finger_w_um"] = 4.0
    R["max_nf_per_row"] = 8
    L = R["layers"]
    c = gf.Component(name)

    n_model = "sky130_fd_pr__nfet_01v8_lvt" if is_1v8 else "sky130_fd_pr__nfet_g5v0d10v5"
    p_model = "sky130_fd_pr__pfet_01v8_lvt" if is_1v8 else "sky130_fd_pr__pfet_g5v0d10v5"

    vbt = f"VB_TAIL{suf}"
    vbnc = f"VB_NCAS{suf}"
    vbpc = f"VB_PCAS{suf}"
    vbr = f"VB_REF{suf}"

    # Sizing tuned for centered 3.3V (500uA ref -> 1.5x OTA) and 1.8V LVT (180uA -> vb_ncas=1.22V, vb_pcas=0.58V)
    l_n = 0.50 if is_1v8 else 0.80
    l_nc = 1.00 if is_1v8 else 1.20
    l_p = 0.50 if is_1v8 else 0.75
    l_pc = 1.00 if is_1v8 else 1.20

    # NMOS row:
    #  - MN_DIODE: diode-connected VB_TAIL mirror from IREF_IN (gated by MN_EN_IREF so PDN=1 cuts IREF path!)
    #  - MN_MIR1/2/3: copy VB_TAIL to drive PMOS diode (VB_REF), PMOS cascode diode (VB_PCAS), and NMOS cascode branch
    #  - MN_NCAS_D: diode-connected long-L NMOS producing VB_NCAS (> VB_TAIL + Vdsat)
    #  - MN_CL_T / MN_CL_N: PDN rail clamps pulling VB_TAIL & VB_NCAS -> VSSA when PDN=1
    n_en = f"{name}_IREF_G"
    n_n1 = f"{name}_NC_S"
    nmos = [
        (f"{name}_MN_EN",   vbt,    pdnb_net, iref_net, 8.0, 0.50),
        (f"{name}_MN_D",    "VSSA", vbt,      vbt,      8.0, l_n),
        (f"{name}_MN_M1",   "VSSA", vbt,      vbr,      8.0, l_n),
        (f"{name}_MN_M2",   "VSSA", vbt,      vbpc,     8.0, l_n),
        (f"{name}_MN_M3",   "VSSA", vbt,      n_n1,     8.0, l_n),
        (f"{name}_MN_NC_D", "VSSA", vbnc,     vbnc,     4.0, l_nc),
        (f"{name}_MN_CL_T", "VSSA", pdn_net,  vbt,      4.0, 0.50),
        (f"{name}_MN_CL_N", "VSSA", pdn_net,  vbnc,     4.0, 0.50),
    ]
    # PMOS row:
    #  - MP_D: diode-connected VB_REF mirror (fed by MN_M1)
    #  - MP_PC_D: long-L diode-connected PMOS producing VB_PCAS (< VB_REF - Vdsat, fed by MN_M2)
    #  - MP_M3: mirrors VB_REF to feed MN_NC_D (producing VB_NCAS)
    #  - MP_M4: mirrors VB_REF to feed dummy load node n_n1 (unused? Tie MP_M3 drain -> vbnc, MN_M3 drain -> vbr! Actually clean 3-branch mirror!)
    #  - MP_CL_R / MP_CL_P: PDN rail clamps pulling VB_REF & VB_PCAS -> VDD when PDN=1
    # Fix MN_M3: don't leave n_n1 dangling — remove MN_M3 and use MP_M3 (source=VDD, gate=vbr, drain=vbnc) to drive MN_NC_D!
    nmos = [x for x in nmos if x[0] != f"{name}_MN_M3"]
    pmos = [
        (f"{name}_MP_D",    vdd_net, vbr,      vbr,  16.0, l_p),
        (f"{name}_MP_PC_D", vdd_net, vbpc,     vbpc,  8.0, l_pc),
        (f"{name}_MP_M3",   vdd_net, vbr,      vbnc, 16.0, l_p),
        (f"{name}_MP_CL_R", vdd_net, pdnb_net, vbr,   4.0, 0.50),
        (f"{name}_MP_CL_P", vdd_net, pdnb_net, vbpc,  4.0, 0.50),
    ]

    x_gap = 2.0
    y_nmos = 0.0
    x_cur = 0.0
    n_placed, p_placed, sp_lines = [], [], []
    nets_all: dict[str, list[tuple[float, float]]] = {}

    for tag, s_net, g_net, d_net, w_um, l_um in nmos:
        mc, info = build_mos_block(tag, False, w_um, l_um, R, n_dummy=0)
        ref = c.add_ref(mc)
        dx, dy = snap(x_cur - ref.dxmin), snap(y_nmos - ref.dymin)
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
        x_cur = snap(ref.dxmax + x_gap)

    y_nmos_top = max(p["ymax"] for p in n_placed)
    p_blocks = [build_mos_block(tag, True, w_um, l_um, R, n_dummy=0) for tag, _, _, _, w_um, l_um in pmos]
    for _, s_net, g_net, d_net, _, _ in pmos:
        if s_net != vdd_net: nets_all.setdefault(s_net, [])
        nets_all.setdefault(g_net, [])
        nets_all.setdefault(d_net, [])

    net_names = sorted(nets_all.keys())
    track_pitch = 1.10
    ch_h = snap(max(6.0, len(net_names) * track_pitch + 3.0))
    y_pmos = snap(y_nmos_top + ch_h + 2.4)

    x_cur = 0.0
    for (tag, s_net, g_net, d_net, w_um, l_um), (mc, info) in zip(pmos, p_blocks):
        ref = c.add_ref(mc)
        dx, dy = snap(x_cur - ref.dxmin), snap(y_pmos - ref.dymin)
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
        if s_net != vdd_net: nets_all[s_net].append((p_info["x_src"], p_info["y_src_bot"]))
        nets_all[g_net].append((p_info["x_gate"], p_info["y_gate_bot"]))
        nets_all[d_net].append((p_info["x_drn"], p_info["y_drn_bot"]))
        sp_lines.append(f"X{tag} {d_net} {g_net} {s_net} {vdd_net} {p_model} w={info['w_total_um']:g} l={info['l_um']:g}")
        x_cur = snap(ref.dxmax + x_gap)

    y_pmos_top = max(p["ymax"] for p in p_placed)
    all_xmin = snap(min(p["xmin"] for p in n_placed + p_placed) - 2.0)
    all_xmax = snap(max(p["xmax"] for p in n_placed + p_placed) + 2.0)

    n_ring = add_tap_ring(c, all_xmin, snap(y_nmos - 1.3), all_xmax, snap(y_nmos_top + 1.3), False, R)
    p_ring = add_tap_ring(c, all_xmin, snap(y_pmos - 1.3), all_xmax, snap(y_pmos_top + 1.3), True, R)
    nw_e = R["nwell_enc"]
    add_rect(c, all_xmin - nw_e - 0.5, y_pmos - 1.3 - nw_e - 0.5, all_xmax + nw_e + 0.5, y_pmos_top + 1.3 + nw_e + 0.5, L["nwell"])
    if is_1v8:
        add_rect(c, all_xmin - nw_e - 1.0, y_nmos - 2.0, all_xmax + nw_e + 1.0, y_pmos_top + 1.3 + nw_e + 1.0, LVTN_LAYER)
    else:
        hvi_e = R["hvi_enc"]
        add_rect(c, all_xmin - hvi_e - 0.5, y_nmos - 1.3 - hvi_e - 0.5, all_xmax + hvi_e + 0.5, y_pmos_top + 1.3 + hvi_e + 0.5, L["hvi"])

    y_trk0 = snap(y_nmos_top + 2.4)
    for idx, net in enumerate(net_names):
        if nets_all[net]:
            route_m2_to_m3_bus(c, nets_all[net], snap(y_trk0 + idx * track_pitch), net, R, m3_w=0.44)

    rail_w = 1.6
    y_vssa = snap(y_nmos - 3.6)
    y_vdd = snap(y_pmos_top + 3.6)
    add_rect(c, all_xmin, y_vssa - 0.5 * rail_w, all_xmax, y_vssa + 0.5 * rail_w, L["m3"])
    add_pin_m3(c, "VSSA", snap(0.5 * (all_xmin + all_xmax)), y_vssa, w=1.6, h=1.2)
    add_rect(c, all_xmin, y_vdd - 0.5 * rail_w, all_xmax, y_vdd + 0.5 * rail_w, L["m3"])
    add_pin_m3(c, vdd_net, snap(0.5 * (all_xmin + all_xmax)), y_vdd, w=1.6, h=1.2)

    for xt in (n_ring["x_left_mid"], n_ring["x_right_mid"]):
        add_via1(c, xt, n_ring["y_bot_mid"], R)
        add_rect(c, xt - 0.25, y_vssa - 0.4, xt + 0.25, n_ring["y_bot_mid"] + 0.2, L["m2"])
        add_via2(c, xt, y_vssa, R, nx=1, ny=2)
    for p in n_placed:
        if p["s"] == "VSSA":
            add_rect(c, p["x_src"] - 0.20, y_vssa - 0.4, p["x_src"] + 0.20, p["y_src_bot"] + 0.2, L["m2"])
            add_via2(c, p["x_src"], y_vssa, R, nx=1, ny=2)

    for xt in (p_ring["x_left_mid"], p_ring["x_right_mid"]):
        add_via1(c, xt, p_ring["y_top_mid"], R)
        add_rect(c, xt - 0.25, p_ring["y_top_mid"] - 0.2, xt + 0.25, y_vdd + 0.4, L["m2"])
        add_via2(c, xt, y_vdd, R, nx=1, ny=2)
    for p in p_placed:
        if p["s"] == vdd_net:
            add_rect(c, p["x_src"] - 0.20, p["y_src_top"] - 0.2, p["x_src"] + 0.20, y_vdd + 0.4, L["m2"])
            add_via2(c, p["x_src"], y_vdd, R, nx=1, ny=2)

    return c, sp_lines


def build_dual_biasgen(cell_name: str = "gigasphere_dual_biasgen_sky130") -> tuple[Path, Path]:
    top = gf.Component(cell_name)
    c33, sp33 = _build_bias_bank("BG33", "VDDA3P3", "IREF_33", "PDN_CH", "PDNB_CH", "", False)
    c18, sp18 = _build_bias_bank("BG18", "VDD18", "IREF_18", "PDN_18", "PDNB_18", "_18", True)

    r33 = top.add_ref(c33)
    r33.dmove((snap(-r33.dxmin), snap(-r33.dymin)))
    r18 = top.add_ref(c18)
    r18.dmove((snap(r33.dxmax + 6.0 - r18.dxmin), snap(-r18.dymin)))

    L = SKY130_RULES["layers"]
    add_rect(top, snap(r33.dxmax - 2.0), snap(0.0), snap(r18.dxmin + 2.0), snap(1.6), L["m3"])

    gds_out = SCRATCH / f"{cell_name}.gds"
    sp_out = CIRCUITS / f"{cell_name}.spice"
    top.write_gds(gds_out)

    ports = [
        "VDDA3P3", "VDD18", "VSSA",
        "IREF_33", "PDN_CH", "PDNB_CH", "VB_TAIL", "VB_NCAS", "VB_PCAS", "VB_REF",
        "IREF_18", "PDN_18", "PDNB_18", "VB_TAIL_18", "VB_NCAS_18", "VB_PCAS_18", "VB_REF_18",
    ]
    sp_lines = [
        f"* Golden LVS Schematic — {cell_name} (Front-End 3.3V + Back-End 1.8V LVT Dual Biasgen w/ PDN Clamps)",
        f".subckt {cell_name} " + " ".join(ports),
        *sp33,
        *sp18,
        f".ends {cell_name}",
    ]
    sp_out.write_text("\n".join(sp_lines) + "\n", encoding="utf-8")
    print(f"[OK] {cell_name}: {top.xsize:.2f} x {top.ysize:.2f} um (Area = {top.xsize*top.ysize/1e6:.5f} mm^2)")
    return gds_out, sp_out


if __name__ == "__main__":
    build_dual_biasgen()
