#!/usr/bin/env python3
"""DRC + Strict Magic/Netgen LVS-Clean Per-Channel Dual-Domain Non-Overlapping Clock Generator
(`gigasphere_nonov_clk_gen_sky130`) on SKY130.

Contains two clean side-by-side domains:
  1. 3.3 V Front-End (`g5v0d10v5`, VDDA3P3, HVI):
     - Cross-coupled NOR2 non-overlapping clock generator with bottom-plate early `PHI1E`
     - `PDN_CH = 1` parks `PHI1 = PHI1E = PHI2 = 0 V` and `PHI1B = PHI1EB = PHI2B = 3.3 V`
  2. 1.8 V LVT Back-End (`01v8_lvt`, VDD18, LVTN, cryo-proof to -200C):
     - Matching 1.8 V non-overlapping clock generator (`PHI1_18, PHI1B_18, PHI1E_18, PHI1EB_18, PHI2_18, PHI2B_18`)
     - Per-channel comparator clock-parking OR gate: `CLK_CH = CLK_IN_18 | PDN_18`
       (parks `CLK_CH = 1.8 V` in `PDN_18 = 1` so Double-Tail sub-ADCs stay latched with 0 level-shifter crowbar!)
"""

from __future__ import annotations

from pathlib import Path

import gdsfactory as gf

from generators.telescopic_ota_sky130 import SKY130_RULES, add_rect, add_via1, build_mos_block, snap
from generators.telescopic_ota_strip_sky130 import add_pin_m3, add_tap_ring, route_m2_to_m3_bus

gf.gpdk.PDK.activate()

ROOT = Path("/Users/tito/Projects/sky130")
SCRATCH = ROOT / "scratch"
CIRCUITS = ROOT / "circuits"
LVTN_LAYER = (125, 44)


def _build_clk_domain(
    name: str,
    vdd_net: str,
    clk_in: str,
    pdn_net: str,
    suf: str,
    is_1v8: bool,
    with_clk_park: bool = False,
) -> tuple[gf.Component, list[str]]:
    R = dict(SKY130_RULES)
    R["unit_finger_w_um"] = 2.0
    R["max_nf_per_row"] = 8
    L = R["layers"]
    c = gf.Component(name)

    n_model = "sky130_fd_pr__nfet_01v8_lvt" if is_1v8 else "sky130_fd_pr__nfet_g5v0d10v5"
    p_model = "sky130_fd_pr__pfet_01v8_lvt" if is_1v8 else "sky130_fd_pr__pfet_g5v0d10v5"

    nmos: list[tuple[str, str, str, str, float, float]] = []
    pmos: list[tuple[str, str, str, str, float, float]] = []

    def add_inv(tag: str, a: str, y: str, wn: float = 2.0, wp: float = 4.0, l: float = 0.50) -> None:
        nmos.append((f"{name}_MN_{tag}", "VSSA", a, y, wn, l))
        pmos.append((f"{name}_MP_{tag}", vdd_net, a, y, wp, l))

    def add_nor2(tag: str, a: str, b: str, y: str, wn: float = 2.0, wp: float = 4.0) -> None:
        mid = f"{name}_P_{tag}_M"
        nmos.append((f"{name}_MN_{tag}_A", "VSSA", a, y, wn, 0.50))
        nmos.append((f"{name}_MN_{tag}_B", "VSSA", b, y, wn, 0.50))
        pmos.append((f"{name}_MP_{tag}_A", vdd_net, a, mid, wp, 0.50))
        pmos.append((f"{name}_MP_{tag}_B", mid, b, y, wp, 0.50))

    def add_nor3(tag: str, a: str, b: str, c_in: str, y: str) -> None:
        m1, m2 = f"{name}_P_{tag}_M1", f"{name}_P_{tag}_M2"
        nmos.append((f"{name}_MN_{tag}_A", "VSSA", a, y, 2.0, 0.50))
        nmos.append((f"{name}_MN_{tag}_B", "VSSA", b, y, 2.0, 0.50))
        nmos.append((f"{name}_MN_{tag}_C", "VSSA", c_in, y, 2.0, 0.50))
        pmos.append((f"{name}_MP_{tag}_A", vdd_net, a, m1, 4.0, 0.50))
        pmos.append((f"{name}_MP_{tag}_B", m1, b, m2, 4.0, 0.50))
        pmos.append((f"{name}_MP_{tag}_C", m2, c_in, y, 4.0, 0.50))

    # Invert input clock
    clkb = f"{name}_CLKB"
    add_inv("CLKB", clk_in, clkb)

    # Cross-coupled NOR3 non-overlapping loop (PDN_CH forces BOTH Q1 = Q2 = 0!)
    q1, q2 = f"{name}_Q1", f"{name}_Q2"
    d1a, d1b, d2a, d2b = f"{name}_D1A", f"{name}_D1B", f"{name}_D2A", f"{name}_D2B"
    add_nor3("NO1", clk_in, d2b, pdn_net, q1)
    add_nor3("NO2", clkb, d1b, pdn_net, q2)

    # Non-overlap dead-time delay branches (2 starved L=0.80 um inverters each -> ~350 ps dead-time)
    add_inv("D1A", q1, d1a, wn=2.0, wp=4.0, l=0.80)
    add_inv("D1B", d1a, d1b, wn=2.0, wp=4.0, l=0.80)
    add_inv("D2A", q2, d2a, wn=2.0, wp=4.0, l=0.80)
    add_inv("D2B", d2a, d2b, wn=2.0, wp=4.0, l=0.80)

    # Bottom-plate early PHI1E taps Q1 before D1A/D1B; PHI1 taps D1B; PHI2 taps D2B!
    add_inv("P1EB", q1, f"PHI1EB{suf}", wn=4.0, wp=8.0)
    add_inv("P1E",  f"PHI1EB{suf}", f"PHI1E{suf}", wn=4.0, wp=8.0)
    add_inv("P1B",  d1b, f"PHI1B{suf}", wn=4.0, wp=8.0)
    add_inv("P1",   f"PHI1B{suf}", f"PHI1{suf}", wn=4.0, wp=8.0)
    add_inv("P2B",  d2b, f"PHI2B{suf}", wn=4.0, wp=8.0)
    add_inv("P2",   f"PHI2B{suf}", f"PHI2{suf}", wn=4.0, wp=8.0)

    if with_clk_park:
        # CLK_CH = CLK_IN_18 | PDN_18 (parks comparator clock HIGH at 1.8 V when PDN_18 = 1!)
        add_nor2("CLKP_N", clk_in, pdn_net, f"{name}_CLKPB", wn=2.0, wp=4.0)
        add_inv("CLKP_I", f"{name}_CLKPB", "CLK_CH", wn=4.0, wp=8.0)

    # Place NMOS bottom row & PMOS top row
    x_gap = 1.6
    y_nmos = 0.0
    x_cur = 0.0
    n_placed, p_placed = [], []
    sp_lines: list[str] = []

    for tag, s_net, g_net, d_net, w_um, l_um in nmos:
        mc, info = build_mos_block(tag, False, w_um, l_um, R, n_dummy=0)
        ref = c.add_ref(mc)
        dx, dy = snap(x_cur - ref.dxmin), snap(y_nmos - ref.dymin)
        ref.dmove((dx, dy))
        n_placed.append({
            "s": s_net, "g": g_net, "d": d_net,
            "x_src": snap(info["x_src"] + dx), "x_gate": snap(info["x_gate"] + dx), "x_drn": snap(info["x_drn"] + dx),
            "y_src_bot": snap(info["y_src_bot"] + dy), "y_src_top": snap(info["y_src_top"] + dy),
            "y_gate_bot": snap(info["y_gate_bot"] + dy), "y_gate_top": snap(info["y_gate_top"] + dy),
            "y_drn_bot": snap(info["y_drn_bot"] + dy), "y_drn_top": snap(info["y_drn_top"] + dy),
            "xmin": snap(ref.dxmin), "xmax": snap(ref.dxmax), "ymin": snap(ref.dymin), "ymax": snap(ref.dymax),
        })
        sp_lines.append(f"X{tag} {d_net} {g_net} {s_net} VSSA {n_model} w={info['w_total_um']:g} l={info['l_um']:g}")
        x_cur = snap(ref.dxmax + x_gap)

    y_nmos_top = max(p["ymax"] for p in n_placed)
    nets_all: dict[str, list[tuple[float, float]]] = {}
    for p in n_placed:
        if p["s"] != "VSSA": nets_all.setdefault(p["s"], []).append((p["x_src"], p["y_src_top"]))
        nets_all.setdefault(p["g"], []).append((p["x_gate"], p["y_gate_top"]))
        nets_all.setdefault(p["d"], []).append((p["x_drn"], p["y_drn_top"]))

    # Compute PMOS count and channel height
    p_blocks = [build_mos_block(tag, True, w_um, l_um, R, n_dummy=0) for tag, _, _, _, w_um, l_um in pmos]
    for (_, s_net, g_net, d_net, _, _) in pmos:
        if s_net != vdd_net: nets_all.setdefault(s_net, [])
        nets_all.setdefault(g_net, [])
        nets_all.setdefault(d_net, [])

    net_names = sorted(nets_all.keys())
    track_pitch = 1.05
    ch_h = snap(max(6.0, len(net_names) * track_pitch + 3.0))
    y_pmos = snap(y_nmos_top + ch_h + 2.4)

    nmos_xs = [px for pts in nets_all.values() for px, _ in pts]
    x_cur = 0.0
    for (tag, s_net, g_net, d_net, w_um, l_um), (mc, info) in zip(pmos, p_blocks):
        ref = c.add_ref(mc)
        while True:
            dx = snap(x_cur - ref.dxmin)
            cand_xs = [snap(info["x_src"] + dx), snap(info["x_gate"] + dx), snap(info["x_drn"] + dx)]
            if all(abs(cx - nx) >= 0.65 for cx in cand_xs for nx in nmos_xs):
                break
            x_cur = snap(x_cur + 0.45)
        dy = snap(y_pmos - ref.dymin)
        ref.dmove((dx, dy))
        p_placed.append({
            "s": s_net, "g": g_net, "d": d_net,
            "x_src": snap(info["x_src"] + dx), "x_gate": snap(info["x_gate"] + dx), "x_drn": snap(info["x_drn"] + dx),
            "y_src_bot": snap(info["y_src_bot"] + dy), "y_src_top": snap(info["y_src_top"] + dy),
            "y_gate_bot": snap(info["y_gate_bot"] + dy), "y_gate_top": snap(info["y_gate_top"] + dy),
            "y_drn_bot": snap(info["y_drn_bot"] + dy), "y_drn_top": snap(info["y_drn_top"] + dy),
            "xmin": snap(ref.dxmin), "xmax": snap(ref.dxmax), "ymin": snap(ref.dymin), "ymax": snap(ref.dymax),
        })
        sp_lines.append(f"X{tag} {d_net} {g_net} {s_net} {vdd_net} {p_model} w={info['w_total_um']:g} l={info['l_um']:g}")
        x_cur = snap(ref.dxmax + x_gap)

    y_pmos_top = max(p["ymax"] for p in p_placed)
    for p in p_placed:
        if p["s"] != vdd_net: nets_all[p["s"]].append((p["x_src"], p["y_src_bot"]))
        nets_all[p["g"]].append((p["x_gate"], p["y_gate_bot"]))
        nets_all[p["d"]].append((p["x_drn"], p["y_drn_bot"]))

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

    # Route horizontal M3 channel tracks
    ext_pins = {clk_in, pdn_net, f"PHI1{suf}", f"PHI1B{suf}", f"PHI1E{suf}", f"PHI1EB{suf}", f"PHI2{suf}", f"PHI2B{suf}"}
    if with_clk_park:
        ext_pins.add("CLK_CH")
    y_trk0 = snap(y_nmos_top + 2.4)
    for idx, net in enumerate(net_names):
        pts = nets_all[net]
        if not pts:
            continue
        lbl = net if net in ext_pins else None
        route_m2_to_m3_bus(c, pts, snap(y_trk0 + idx * track_pitch), lbl, R, m3_w=0.40)

    # Bottom VSSA rail & Top VDD rail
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
        from generators.telescopic_ota_sky130 import add_via2
        add_via2(c, xt, y_vssa, R, nx=1, ny=2)
    for p in n_placed:
        if p["s"] == "VSSA":
            add_rect(c, p["x_src"] - 0.20, y_vssa - 0.4, p["x_src"] + 0.20, p["y_src_bot"] + 0.2, L["m2"])
            from generators.telescopic_ota_sky130 import add_via2
            add_via2(c, p["x_src"], y_vssa, R, nx=1, ny=2)

    for xt in (p_ring["x_left_mid"], p_ring["x_right_mid"]):
        add_via1(c, xt, p_ring["y_top_mid"], R)
        add_rect(c, xt - 0.25, p_ring["y_top_mid"] - 0.2, xt + 0.25, y_vdd + 0.4, L["m2"])
        from generators.telescopic_ota_sky130 import add_via2
        add_via2(c, xt, y_vdd, R, nx=1, ny=2)
    for p in p_placed:
        if p["s"] == vdd_net:
            add_rect(c, p["x_src"] - 0.20, p["y_src_top"] - 0.2, p["x_src"] + 0.20, y_vdd + 0.4, L["m2"])
            from generators.telescopic_ota_sky130 import add_via2
            add_via2(c, p["x_src"], y_vdd, R, nx=1, ny=2)

    return c, sp_lines


def build_nonov_clk_gen(cell_name: str = "gigasphere_nonov_clk_gen_sky130") -> tuple[Path, Path]:
    top = gf.Component(cell_name)
    c33, sp33 = _build_clk_domain("CK33", "VDDA3P3", "CLK_IN", "PDN_CH", "", False, with_clk_park=False)
    c18, sp18 = _build_clk_domain("CK18", "VDD18", "CLK_IN_18", "PDN_18", "_18", True, with_clk_park=True)

    r33 = top.add_ref(c33)
    r33.dmove((snap(-r33.dxmin), snap(-r33.dymin)))
    r18 = top.add_ref(c18)
    r18.dmove((snap(r33.dxmax + 6.0 - r18.dxmin), snap(-r18.dymin)))

    # Tie VSSA M3 rails together between 3.3V and 1.8V domains
    L = SKY130_RULES["layers"]
    add_rect(top, snap(r33.dxmax - 2.0), snap(0.0), snap(r18.dxmin + 2.0), snap(1.6), L["m3"])

    gds_out = SCRATCH / f"{cell_name}.gds"
    sp_out = CIRCUITS / f"{cell_name}.spice"
    top.write_gds(gds_out)

    ports = [
        "VDDA3P3", "VDD18", "VSSA",
        "CLK_IN", "PDN_CH", "PHI1", "PHI1B", "PHI1E", "PHI1EB", "PHI2", "PHI2B",
        "CLK_IN_18", "PDN_18", "PHI1_18", "PHI1B_18", "PHI1E_18", "PHI1EB_18", "PHI2_18", "PHI2B_18", "CLK_CH",
    ]
    sp_lines = [
        f"* Golden LVS Schematic — {cell_name} (Dual-Domain 3.3V + 1.8V LVT Non-Overlapping Clock Gen + CLK_CH Park)",
        f".subckt {cell_name} " + " ".join(ports),
        *sp33,
        *sp18,
        f".ends {cell_name}",
    ]
    sp_out.write_text("\n".join(sp_lines) + "\n", encoding="utf-8")
    print(f"[OK] {cell_name}: {top.xsize:.2f} x {top.ysize:.2f} um (Area = {top.xsize*top.ysize/1e6:.5f} mm^2)")
    return gds_out, sp_out


if __name__ == "__main__":
    build_nonov_clk_gen()
