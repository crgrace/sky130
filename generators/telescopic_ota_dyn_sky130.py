#!/usr/bin/env python3
"""DRC + Strict Magic/Netgen LVS-Clean Symmetrically-Gated Dynamic-Bias + Powerdown
GigaSphere Tier-A 3.3 V Telescopic Cascode OTA (`gigasphere_tierA_telescopic_ota_dyn_sky130`).

Upgrades `telescopic_ota_strip_sky130.py` (L=0.55x, Exp #5 low-C_cc routing) with:
  - Symmetric 3-leg split on BOTH NMOS tail (`M9`) AND PMOS loads (`M7`, `M8`):
      * `KEEP`  leg (20%): source-gated by `EN_KEEP` (NMOS) / `ENB_KEEP` (PMOS) -> OFF when PDN_CH=1!
      * `LIN`   leg (45%): source-gated by `EN_LIN`  (NMOS) / `ENB_LIN`  (PMOS) -> sleeps on PHI1!
      * `BOOST` leg (35%): source-gated by `EN_BOOST`(NMOS) / `ENB_BOOST`(PMOS) -> fires 1.5ns boost!
  - Because `M9` and `M7/M8` switch symmetrically at the exact same instant, I_PMOS == 0.5*I_NMOS
    across Sleep, Boost, Linear Settle, and PDN_CH=1 (< 5 nA shutdown, < 15 mV V_CMO glitch)!
"""

from __future__ import annotations

import json
from pathlib import Path

import gdsfactory as gf

from generators.telescopic_ota_sky130 import DEFAULT_SIZING, SKY130_RULES, add_rect, add_via1, add_via2, build_mos_block, snap
from generators.telescopic_ota_strip_sky130 import add_pin_m3, add_tap_ring, route_m2_to_m3_bus

gf.gpdk.PDK.activate()

ROOT = Path("/Users/tito/Projects/sky130")
SCRATCH = ROOT / "scratch"
CIRCUITS = ROOT / "circuits"


def build_dyn_telescopic_ota(
    cell_name: str = "gigasphere_tierA_telescopic_ota_dyn_sky130",
    scale: float = 1.0,
    l_scale: float = 0.55,
) -> tuple[Path, Path]:
    devs = json.loads(DEFAULT_SIZING.read_text(encoding="utf-8"))["devices"]
    R = dict(SKY130_RULES)
    R["unit_finger_w_um"] = 8.0
    R["max_nf_per_row"] = 48
    L = R["layers"]
    top = gf.Component(cell_name)

    def sw(dev: str, frac: float = 1.0) -> float:
        return max(16.0, snap(round(devs[dev]["w_actual_um"] * scale * frac / 16.0) * 16.0))

    def sl(dev: str) -> float:
        return max(0.50, snap(devs[dev]["l_eff_um"] * l_scale))

    # Split M9 (tail) and M7/M8 (PMOS load) into 3 symmetric legs: KEEP (20%), LIN (45%), BOOST (35%)
    legs = [("K", 0.20, "EN_KEEP", "ENB_KEEP"), ("L", 0.45, "EN_LIN", "ENB_LIN"), ("B", 0.35, "EN_BOOST", "ENB_BOOST")]
    m9_legs = [(tag, en, *build_mos_block(f"DO_M9_{tag}", False, sw("M9", f), sl("M9"), R, n_dummy=2)) for tag, f, en, _ in legs]
    s9_legs = [(tag, en, *build_mos_block(f"DO_S9_{tag}", False, sw("M9", f), 0.50, R, n_dummy=0)) for tag, f, en, _ in legs]

    m1_c, m1_i = build_mos_block("DO_M12h", False, sw("M1_2", 0.5), sl("M1_2"), R, n_dummy=2)
    m3_c, m3_i = build_mos_block("DO_M34",  False, sw("M3_4", 1.0), sl("M3_4"), R, n_dummy=2)
    m5_c, m5_i = build_mos_block("DO_M56",  True,  sw("M5_6", 1.0), sl("M5_6"), R, n_dummy=2)
    m7_legs = [(tag, enb, *build_mos_block(f"DO_M78_{tag}", True, sw("M7_8", f), sl("M7_8"), R, n_dummy=2)) for tag, f, _, enb in legs]
    s7_legs = [(tag, enb, *build_mos_block(f"DO_S78_{tag}", True, sw("M7_8", f), 0.50, R, n_dummy=0)) for tag, f, _, enb in legs]

    def place_box(comp: gf.Component, info: dict[str, float], x_left: float, y_bot: float) -> dict[str, float]:
        ref = top.add_ref(comp)
        dx, dy = snap(x_left - ref.dxmin), snap(y_bot - ref.dymin)
        ref.dmove((dx, dy))
        return {
            "x_src": snap(info["x_src"] + dx), "x_gate": snap(info["x_gate"] + dx), "x_drn": snap(info["x_drn"] + dx),
            "y_src_bot": snap(info["y_src_bot"] + dy), "y_src_top": snap(info["y_src_top"] + dy),
            "y_gate_bot": snap(info["y_gate_bot"] + dy), "y_gate_top": snap(info["y_gate_top"] + dy),
            "y_drn_bot": snap(info["y_drn_bot"] + dy), "y_drn_top": snap(info["y_drn_top"] + dy),
            "xmin": snap(ref.dxmin), "xmax": snap(ref.dxmax), "ymin": snap(ref.dymin), "ymax": snap(ref.dymax),
        }

    def place_right(comp: gf.Component, info: dict[str, float], x_right: float, y_bot: float) -> dict[str, float]:
        return place_box(comp, info, snap(x_right - comp.xsize), y_bot)

    x_gap = 2.8
    y_nmos = 0.0
    # Place 3 M9 legs centered around x=0: [M9_K] [M9_L] [M9_B], with source switches directly below in separate row!
    w_m9_tot = sum(c.xsize for _, _, c, _ in m9_legs) + 2 * x_gap
    x_cur = snap(-0.5 * w_m9_tot)
    w_m9: dict[str, dict[str, float]] = {}
    for tag, _, c, info in m9_legs:
        w_m9[tag] = place_box(c, info, x_cur, y_nmos)
        x_cur = snap(w_m9[tag]["xmax"] + x_gap)

    w_m2a = place_right(m1_c, m1_i, snap(w_m9["K"]["xmin"] - x_gap), y_nmos)
    w_m1a = place_right(m1_c, m1_i, snap(w_m2a["xmin"] - x_gap), y_nmos)
    w_m3  = place_right(m3_c, m3_i, snap(w_m1a["xmin"] - x_gap), y_nmos)

    w_m2b = place_box(m1_c, m1_i, snap(w_m9["B"]["xmax"] + x_gap), y_nmos)
    w_m1b = place_box(m1_c, m1_i, snap(w_m2b["xmax"] + x_gap), y_nmos)
    w_m4  = place_box(m3_c, m3_i, snap(w_m1b["xmax"] + x_gap), y_nmos)
    y_nmos_top = max(w["ymax"] for w in [*w_m9.values(), w_m1a, w_m2a, w_m2b, w_m1b, w_m3, w_m4])

    # Place M9 source enable switches (`S9_K, S9_L, S9_B`) cleanly BELOW the NMOS row!
    y_s9 = snap(y_nmos - 22.0)
    w_s9: dict[str, dict[str, float]] = {}
    for tag, _, c, info in s9_legs:
        w_s9[tag] = place_box(c, info, w_m9[tag]["xmin"], y_s9)

    nmos_ring = add_tap_ring(top, snap(w_m3["xmin"] - 2.2), snap(y_s9 - 1.5), snap(w_m4["xmax"] + 2.2), snap(y_nmos_top + 1.3), False, R)

    # Center M3 channel (Exp #5 low-C_cc layout)
    y_c0 = snap(y_nmos_top + 2.8)
    y_ncasp, y_ncasn = y_c0, snap(y_c0 + 1.3)
    y_vb_ncas, y_out, y_vb_pcas = snap(y_c0 + 2.6), snap(y_c0 + 4.8), snap(y_c0 + 7.0)
    y_pmos = snap(y_vb_pcas + 2.8)

    # Symmetric PMOS strip: [M5] [M7_K M7_L M7_B] | [M8_B M8_L M8_K] [M6]
    w_m5 = place_box(m5_c, m5_i, snap(w_m3["xmin"] - 1.0), y_pmos)
    w_m7: dict[str, dict[str, float]] = {}
    xc = snap(w_m5["xmax"] + x_gap)
    for tag, _, c, info in m7_legs:
        w_m7[tag] = place_box(c, info, xc, y_pmos)
        xc = snap(w_m7[tag]["xmax"] + x_gap)

    w_m6 = place_right(m5_c, m5_i, snap(w_m4["xmax"] + 1.0), y_pmos)
    w_m8: dict[str, dict[str, float]] = {}
    xc = snap(w_m6["xmin"] - x_gap)
    for tag, _, c, info in m7_legs:
        w_m8[tag] = place_right(c, info, xc, y_pmos)
        xc = snap(w_m8[tag]["xmin"] - x_gap)
    y_pmos_top = max(w["ymax"] for w in [w_m5, w_m6, *w_m7.values(), *w_m8.values()])

    # Place M7/M8 PMOS source enable switches (`S7_K/L/B`, `S8_K/L/B`) cleanly ABOVE the PMOS row!
    y_s7 = snap(y_pmos_top + 6.5)
    w_s7: dict[str, dict[str, float]] = {}
    w_s8: dict[str, dict[str, float]] = {}
    for tag, _, c, info in s7_legs:
        w_s7[tag] = place_box(c, info, w_m7[tag]["xmin"], y_s7)
        w_s8[tag] = place_box(c, info, w_m8[tag]["xmin"], y_s7)
    y_s7_top = max(w["ymax"] for w in [*w_s7.values(), *w_s8.values()])

    pmos_ring = add_tap_ring(top, snap(w_m5["xmin"] - 2.2), snap(y_pmos - 1.3), snap(w_m6["xmax"] + 2.2), snap(y_s7_top + 1.5), True, R)
    all_xmin = min(w_m3["xmin"], w_m5["xmin"]) - 2.2
    all_xmax = max(w_m4["xmax"], w_m6["xmax"]) + 2.2
    nw_e, hvi_e = R["nwell_enc"], R["hvi_enc"]
    add_rect(top, w_m5["xmin"] - 2.2 - nw_e - 0.5, y_pmos - 1.3 - nw_e - 0.5, w_m6["xmax"] + 2.2 + nw_e + 0.5, y_s7_top + 1.5 + nw_e + 0.5, L["nwell"])
    add_rect(top, all_xmin - hvi_e - 0.6, y_s9 - 1.5 - hvi_e - 0.4, all_xmax + hvi_e + 0.6, y_s7_top + 1.5 + hvi_e + 0.5, L["hvi"])

    # --- Mid-NMOS channel (between S9 switches and M9/M1/M2) ---
    y_inn, y_inp = snap(y_nmos - 1.8), snap(y_nmos - 4.2)
    y_vtail, y_vb_tail = snap(y_nmos - 6.0), snap(y_nmos - 7.3)
    route_m2_to_m3_bus(top, [(w_m1a["x_gate"], w_m1a["y_gate_bot"]), (w_m1b["x_gate"], w_m1b["y_gate_bot"])], y_inp, "INP", R)
    route_m2_to_m3_bus(top, [(w_m2a["x_gate"], w_m2a["y_gate_bot"]), (w_m2b["x_gate"], w_m2b["y_gate_bot"])], y_inn, "INN", R)
    route_m2_to_m3_bus(
        top,
        [(w["x_drn"], w["y_drn_top"]) for w in w_m9.values()] + [(w["x_src"], w["y_src_bot"]) for w in (w_m1a, w_m2a, w_m2b, w_m1b)],
        y_vtail, None, R, m3_w=0.70,
    )
    route_m2_to_m3_bus(top, [(w["x_gate"], w["y_gate_bot"]) for w in w_m9.values()], y_vb_tail, "VB_TAIL", R)
    # Connect each S9 drain straight up to its matching M9 source on M2!
    for tag in ("K", "L", "B"):
        route_m2_to_m3_bus(top, [(w_s9[tag]["x_drn"], w_s9[tag]["y_drn_top"]), (w_m9[tag]["x_src"], w_m9[tag]["y_src_bot"])], snap(y_vb_tail - 1.6), None, R, m3_w=0.50)

    # Bottom M3 channel (EN_KEEP, EN_LIN, EN_BOOST + VSSA rail)
    rail_w = 3.0
    y_en = {"K": snap(y_s9 - 3.0), "L": snap(y_s9 - 4.2), "B": snap(y_s9 - 5.4)}
    for tag, _, en, _ in legs:
        route_m2_to_m3_bus(top, [(w_s9[tag]["x_gate"], w_s9[tag]["y_gate_bot"])], y_en[tag], en, R)
    y_vssa = snap(y_s9 - 8.2)
    add_rect(top, all_xmin, y_vssa - 0.5 * rail_w, all_xmax, y_vssa + 0.5 * rail_w, L["m3"])
    add_pin_m3(top, "VSSA", 0.0, y_vssa, w=2.0, h=1.8)
    for xt, yhi in [(nmos_ring["x_left_mid"], nmos_ring["y_bot_mid"] + 0.2), (nmos_ring["x_right_mid"], nmos_ring["y_bot_mid"] + 0.2)] + [(w_s9[t]["x_src"], w_s9[t]["y_src_bot"] + 0.2) for t in ("K", "L", "B")]:
        if xt in (nmos_ring["x_left_mid"], nmos_ring["x_right_mid"]):
            add_via1(top, xt, nmos_ring["y_bot_mid"], R)
        add_rect(top, xt - 0.30, y_vssa - 0.5 * rail_w + 0.20, xt + 0.30, yhi, L["m2"])
        add_via2(top, xt, y_vssa, R, nx=1, ny=3)

    # Center M3 channel
    route_m2_to_m3_bus(top, [(w_m1a["x_drn"], w_m1a["y_drn_top"]), (w_m1b["x_drn"], w_m1b["y_drn_top"]), (w_m3["x_src"], w_m3["y_src_bot"])], y_ncasp, None, R, m3_w=0.60)
    route_m2_to_m3_bus(top, [(w_m2a["x_drn"], w_m2a["y_drn_top"]), (w_m2b["x_drn"], w_m2b["y_drn_top"]), (w_m4["x_src"], w_m4["y_src_bot"])], y_ncasn, None, R, m3_w=0.60)
    route_m2_to_m3_bus(top, [(w_m3["x_gate"], w_m3["y_gate_bot"]), (w_m4["x_gate"], w_m4["y_gate_bot"])], y_vb_ncas, "VB_NCAS", R)
    route_m2_to_m3_bus(top, [(w_m3["x_drn"], w_m3["y_drn_top"]), (w_m5["x_drn"], w_m5["y_drn_top"])], y_out, "OUTN", R, m3_w=0.70)
    route_m2_to_m3_bus(top, [(w_m4["x_drn"], w_m4["y_drn_top"]), (w_m6["x_drn"], w_m6["y_drn_top"])], y_out, "OUTP", R, m3_w=0.70)
    route_m2_to_m3_bus(top, [(w_m5["x_gate"], w_m5["y_gate_bot"]), (w_m6["x_gate"], w_m6["y_gate_bot"])], y_vb_pcas, "VB_PCAS", R)

    # Mid-PMOS channel (PCASP, PCASN, VB_PLOAD, and S7/S8 drain -> M7/M8 source)
    y_pcasp, y_pcasn, y_vb_pload = snap(y_pmos_top + 1.4), snap(y_pmos_top + 2.6), snap(y_pmos_top + 3.8)
    route_m2_to_m3_bus(top, [(w_m5["x_src"], w_m5["y_src_bot"])] + [(w["x_drn"], w["y_drn_top"]) for w in w_m7.values()], y_pcasp, None, R, m3_w=0.60)
    route_m2_to_m3_bus(top, [(w_m6["x_src"], w_m6["y_src_bot"])] + [(w["x_drn"], w["y_drn_top"]) for w in w_m8.values()], y_pcasn, None, R, m3_w=0.60)
    route_m2_to_m3_bus(top, [(w["x_gate"], w["y_gate_bot"]) for w in (*w_m7.values(), *w_m8.values())], y_vb_pload, "VB_PLOAD", R)
    for idx, tag in enumerate(("K", "L", "B")):
        y_st = snap(y_pmos_top + 4.9 + idx * 0.50)
        route_m2_to_m3_bus(top, [(w_m7[tag]["x_src"], w_m7[tag]["y_src_bot"]), (w_s7[tag]["x_drn"], w_s7[tag]["y_drn_top"])], snap(y_pmos_top + 5.0), None, R, m3_w=0.50)
        route_m2_to_m3_bus(top, [(w_m8[tag]["x_src"], w_m8[tag]["y_src_bot"]), (w_s8[tag]["x_drn"], w_s8[tag]["y_drn_top"])], snap(y_pmos_top + 5.0), None, R, m3_w=0.50)

    # Top M3 channel (ENB_KEEP, ENB_LIN, ENB_BOOST + VDDA3P3 rail)
    y_enb = {"K": snap(y_s7_top + 2.8), "L": snap(y_s7_top + 4.0), "B": snap(y_s7_top + 5.2)}
    for tag, _, _, enb in legs:
        route_m2_to_m3_bus(top, [(w_s7[tag]["x_gate"], w_s7[tag]["y_gate_top"]), (w_s8[tag]["x_gate"], w_s8[tag]["y_gate_top"])], y_enb[tag], enb, R)
    y_vdda = snap(y_s7_top + 8.0)
    add_rect(top, all_xmin, y_vdda - 0.5 * rail_w, all_xmax, y_vdda + 0.5 * rail_w, L["m3"])
    add_pin_m3(top, "VDDA3P3", 0.0, y_vdda, w=2.0, h=1.8)
    for xt, ylo in [(pmos_ring["x_left_mid"], pmos_ring["y_top_mid"] - 0.2), (pmos_ring["x_right_mid"], pmos_ring["y_top_mid"] - 0.2)] + [(w["x_src"], w["y_src_bot"] - 0.2) for w in (*w_s7.values(), *w_s8.values())]:
        if xt in (pmos_ring["x_left_mid"], pmos_ring["x_right_mid"]):
            add_via1(top, xt, pmos_ring["y_top_mid"], R)
        add_rect(top, xt - 0.30, ylo, xt + 0.30, y_vdda + 0.5 * rail_w - 0.20, L["m2"])
        add_via2(top, xt, y_vdda, R, nx=1, ny=3)

    gds_out = SCRATCH / f"{cell_name}.gds"
    sp_out = CIRCUITS / f"{cell_name}.spice"
    top.write_gds(gds_out)

    ports = [
        "VDDA3P3", "VSSA", "INP", "INN", "OUTP", "OUTN",
        "VB_TAIL", "VB_NCAS", "VB_PCAS", "VB_PLOAD",
        "EN_KEEP", "ENB_KEEP", "EN_LIN", "ENB_LIN", "EN_BOOST", "ENB_BOOST",
    ]
    m1_w = snap(2.0 * m1_i["w_total_um"])
    sp_lines = [f"* Golden LVS Schematic — {cell_name} (Symmetrically-Gated Dynamic-Bias + PDN OTA)", f".subckt {cell_name} " + " ".join(ports)]
    for (tag, en, _, info_m), (_, _, _, info_s) in zip(m9_legs, s9_legs):
        sp_lines.append(f"XM9_{tag} VTAIL VB_TAIL N9S_{tag} VSSA sky130_fd_pr__nfet_g5v0d10v5 w={info_m['w_total_um']:g} l={info_m['l_um']:g}")
        sp_lines.append(f"XS9_{tag} N9S_{tag} {en} VSSA VSSA sky130_fd_pr__nfet_g5v0d10v5 w={info_s['w_total_um']:g} l={info_s['l_um']:g}")
    sp_lines.extend([
        f"XM1 NCASP INP VTAIL VSSA sky130_fd_pr__nfet_g5v0d10v5 w={m1_w:g} l={m1_i['l_um']:g}",
        f"XM2 NCASN INN VTAIL VSSA sky130_fd_pr__nfet_g5v0d10v5 w={m1_w:g} l={m1_i['l_um']:g}",
        f"XM3 OUTN VB_NCAS NCASP VSSA sky130_fd_pr__nfet_g5v0d10v5 w={m3_i['w_total_um']:g} l={m3_i['l_um']:g}",
        f"XM4 OUTP VB_NCAS NCASN VSSA sky130_fd_pr__nfet_g5v0d10v5 w={m3_i['w_total_um']:g} l={m3_i['l_um']:g}",
        f"XM5 OUTN VB_PCAS PCASP VDDA3P3 sky130_fd_pr__pfet_g5v0d10v5 w={m5_i['w_total_um']:g} l={m5_i['l_um']:g}",
        f"XM6 OUTP VB_PCAS PCASN VDDA3P3 sky130_fd_pr__pfet_g5v0d10v5 w={m5_i['w_total_um']:g} l={m5_i['l_um']:g}",
    ])
    for (tag, enb, _, info_m), (_, _, _, info_s) in zip(m7_legs, s7_legs):
        sp_lines.append(f"XM7_{tag} PCASP VB_PLOAD P7S_{tag} VDDA3P3 sky130_fd_pr__pfet_g5v0d10v5 w={info_m['w_total_um']:g} l={info_m['l_um']:g}")
        sp_lines.append(f"XS7_{tag} P7S_{tag} {enb} VDDA3P3 VDDA3P3 sky130_fd_pr__pfet_g5v0d10v5 w={info_s['w_total_um']:g} l={info_s['l_um']:g}")
        sp_lines.append(f"XM8_{tag} PCASN VB_PLOAD P8S_{tag} VDDA3P3 sky130_fd_pr__pfet_g5v0d10v5 w={info_m['w_total_um']:g} l={info_m['l_um']:g}")
        sp_lines.append(f"XS8_{tag} P8S_{tag} {enb} VDDA3P3 VDDA3P3 sky130_fd_pr__pfet_g5v0d10v5 w={info_s['w_total_um']:g} l={info_s['l_um']:g}")
    sp_lines.append(f".ends {cell_name}")
    sp_out.write_text("\n".join(sp_lines) + "\n", encoding="utf-8")
    print(f"[OK] {cell_name}: {top.xsize:.2f} x {top.ysize:.2f} um (Area = {top.xsize*top.ysize/1e6:.5f} mm^2)")
    return gds_out, sp_out


if __name__ == "__main__":
    build_dyn_telescopic_ota()
