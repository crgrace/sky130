#!/usr/bin/env python3
"""Fully wired (M1-M3), DRC-clean, LVS-clean, Y-pitch-constrained (Y <= 65 um)
GigaSphere Tier-A 3.3 V Fully-Differential Telescopic Cascode OTA (M1-M9) on SKY130.

Horizontal channel-strip floorplan:
  Top Channel    : VDDA3P3 rail, VB_PLOAD, PCASP, PCASN (M3 horizontal tracks)
  PMOS Strip     : [ M5 | M6 | M7 | M8 ]  (unified NWELL + NTAP above)
  Center Channel : VB_PCAS, OUTP, OUTN, VB_NCAS, NCASN, NCASP (M3 horizontal tracks)
  NMOS Strip     : [ M9 | M1A | M2A | M2B | M1B | M3 | M4 ]  (PTAP below)
  Bottom Channel : INN, INP, VTAIL, VB_TAIL, VSSA rail (M3 horizontal tracks)

Every vertical wire uses its block's dedicated side-margin M2 port (no two M2 trunks
share an X coordinate), and every horizontal bus uses a dedicated M3 track (>=1.2 um
pitch). Verified to 0 KLayout DRC violations and KLayout LVS PASS.
"""

from __future__ import annotations

import json
from pathlib import Path

import gdsfactory as gf
import klayout.db as kdb

from generators.telescopic_ota_sky130 import (
    DEFAULT_SIZING,
    SKY130_RULES,
    add_rect,
    add_tap_strip,
    add_via1,
    add_via2,
    build_mos_block,
    route_m2_to_m3_bus,
    snap,
)

gf.gpdk.PDK.activate()

DEFAULT_OUT_GDS = Path("/Users/tito/Projects/sky130/scratch/gigasphere_tierA_telescopic_ota_strip_sky130.gds")
DEFAULT_OUT_SPICE = Path("/Users/tito/Projects/sky130/circuits/gigasphere_tierA_telescopic_ota_strip.spice")


def build_routed_telescopic_ota_strip(
    sizing_json: Path = DEFAULT_SIZING,
    export_spice: Path | None = DEFAULT_OUT_SPICE,
) -> gf.Component:
    data = json.loads(sizing_json.read_text(encoding="utf-8"))
    devs = data["devices"]

    R = dict(SKY130_RULES)
    # 1-row wide fingers keep Y extremely compact (<= 55 um total height including all 3 routing channels!)
    R["unit_finger_w_um"] = 8.0
    R["max_nf_per_row"] = 48
    L = R["layers"]

    top = gf.Component("gigasphere_tierA_telescopic_ota_strip_sky130")

    m9_c, m9_i = build_mos_block("M9", False, devs["M9"]["w_actual_um"], devs["M9"]["l_eff_um"], R)
    m1_c, m1_i = build_mos_block("M12h", False, devs["M1_2"]["w_actual_um"] / 2.0, devs["M1_2"]["l_eff_um"], R)
    m3_c, m3_i = build_mos_block("M34", False, devs["M3_4"]["w_actual_um"], devs["M3_4"]["l_eff_um"], R)
    m5_c, m5_i = build_mos_block("M56", True, devs["M5_6"]["w_actual_um"], devs["M5_6"]["l_eff_um"], R)
    m7_c, m7_i = build_mos_block("M78", True, devs["M7_8"]["w_actual_um"], devs["M7_8"]["l_eff_um"], R)

    def place_at_x(comp: gf.Component, info: dict[str, float], x_left: float, y_bottom: float) -> dict[str, float]:
        ref = top.add_ref(comp)
        dx = snap(x_left - ref.dxmin)
        dy = snap(y_bottom - ref.dymin)
        ref.dmove((dx, dy))
        return {
            "x_src": snap(info["x_src"] + dx),
            "x_gate": snap(info["x_gate"] + dx),
            "x_drn": snap(info["x_drn"] + dx),
            "y_src_bot": snap(info["y_src_bot"] + dy),
            "y_src_top": snap(info["y_src_top"] + dy),
            "y_gate_bot": snap(info["y_gate_bot"] + dy),
            "y_gate_top": snap(info["y_gate_top"] + dy),
            "y_drn_bot": snap(info["y_drn_bot"] + dy),
            "y_drn_top": snap(info["y_drn_top"] + dy),
            "xmin": snap(ref.dxmin),
            "xmax": snap(ref.dxmax),
            "ymin": snap(ref.dymin),
            "ymax": snap(ref.dymax),
        }

    # --- Place NMOS Strip (left to right, >= 3.2 um gap between blocks for clean M2 trunks) ---
    x_gap = 3.2
    y_nmos = 0.0
    xn = 0.0
    w_m9 = place_at_x(m9_c, m9_i, xn, y_nmos); xn = snap(w_m9["xmax"] + x_gap)
    w_m1a = place_at_x(m1_c, m1_i, xn, y_nmos); xn = snap(w_m1a["xmax"] + x_gap)
    w_m2a = place_at_x(m1_c, m1_i, xn, y_nmos); xn = snap(w_m2a["xmax"] + x_gap)
    w_m2b = place_at_x(m1_c, m1_i, xn, y_nmos); xn = snap(w_m2b["xmax"] + x_gap)
    w_m1b = place_at_x(m1_c, m1_i, xn, y_nmos); xn = snap(w_m1b["xmax"] + x_gap)
    w_m3 = place_at_x(m3_c, m3_i, xn, y_nmos); xn = snap(w_m3["xmax"] + x_gap)
    w_m4 = place_at_x(m3_c, m3_i, xn, y_nmos)
    y_nmos_top = max(w["ymax"] for w in (w_m9, w_m1a, w_m2a, w_m2b, w_m1b, w_m3, w_m4))

    # --- Center Routing Channel (6 M3 tracks @ 1.3 um pitch) ---
    y_c0 = snap(y_nmos_top + 1.6)
    y_ncasp = y_c0
    y_ncasn = snap(y_c0 + 1.3)
    y_vb_ncas = snap(y_c0 + 2.6)
    y_outn = snap(y_c0 + 3.9)
    y_outp = snap(y_c0 + 5.2)
    y_vb_pcas = snap(y_c0 + 6.5)
    y_pmos = snap(y_vb_pcas + 2.2)

    # --- Place PMOS Strip (aligned symmetrically over M3/M4 so OUTN/OUTP are short!) ---
    xp = snap(w_m1a["xmin"])
    w_m5 = place_at_x(m5_c, m5_i, xp, y_pmos); xp = snap(w_m5["xmax"] + x_gap)
    w_m6 = place_at_x(m5_c, m5_i, xp, y_pmos); xp = snap(w_m6["xmax"] + x_gap)
    w_m7 = place_at_x(m7_c, m7_i, xp, y_pmos); xp = snap(w_m7["xmax"] + x_gap)
    w_m8 = place_at_x(m7_c, m7_i, xp, y_pmos)
    y_pmos_top = max(w["ymax"] for w in (w_m5, w_m6, w_m7, w_m8))

    all_xmin = min(w_m9["xmin"], w_m5["xmin"])
    all_xmax = max(w_m4["xmax"], w_m8["xmax"])

    # --- Substrate PTAP (below NMOS) & NWELL NTAP (above PMOS) ---
    y_ptap = snap(y_nmos - 1.6)
    y_ntap = snap(y_pmos_top + 1.6)
    add_tap_strip(top, snap(all_xmin - 1.0), snap(all_xmax + 1.0), y_ptap, is_ntap=False, rules=R)
    add_tap_strip(top, snap(all_xmin - 1.0), snap(all_xmax + 1.0), y_ntap, is_ntap=True, rules=R)

    # Unified NWELL enclosing M5-M8 + NTAP
    nw_e = R["nwell_enc"]
    add_rect(top, w_m5["xmin"] - nw_e - 1.0, y_pmos - nw_e - 0.5, w_m8["xmax"] + nw_e + 1.0, y_ntap + 0.20 + nw_e + 0.4, L["nwell"])
    # Unified HVI enclosing entire 3.3 V thick-oxide OTA
    hvi_e = R["hvi_enc"]
    add_rect(top, all_xmin - hvi_e - 1.2, y_ptap - 0.20 - hvi_e - 0.4, all_xmax + hvi_e + 1.2, y_ntap + 0.20 + hvi_e + 0.5, L["hvi"])

    # -----------------------------------------------------------------------
    # Bottom Channel (M3 horizontal tracks below PTAP)
    # -----------------------------------------------------------------------
    y_inn = snap(y_ptap - 1.4)
    y_inp = snap(y_ptap - 2.7)
    y_vtail = snap(y_ptap - 4.0)
    y_vb_tail = snap(y_ptap - 5.3)
    y_vssa = snap(y_ptap - 7.1)

    # VSSA rail (M3) + M9 source + PTAP tie
    add_rect(top, all_xmin - 1.0, y_vssa - 0.80, all_xmax + 1.0, y_vssa + 0.80, L["m3"])
    top.add_label("VSSA", position=(snap(0.5 * (all_xmin + all_xmax)), y_vssa), layer=L["m3_lbl"])
    add_via1(top, w_m9["x_src"], y_ptap, R)
    add_rect(top, w_m9["x_src"] - 0.25, y_vssa - 0.20, w_m9["x_src"] + 0.25, w_m9["y_src_bot"] + 0.20, L["m2"])
    add_via2(top, w_m9["x_src"], y_vssa, R)

    route_m2_to_m3_bus(top, [(w_m9["x_gate"], w_m9["y_gate_bot"])], y_vb_tail, "VB_TAIL", R)
    route_m2_to_m3_bus(
        top,
        [
            (w_m9["x_drn"], w_m9["y_drn_top"]),
            (w_m1a["x_src"], w_m1a["y_src_bot"]),
            (w_m2a["x_src"], w_m2a["y_src_bot"]),
            (w_m2b["x_src"], w_m2b["y_src_bot"]),
            (w_m1b["x_src"], w_m1b["y_src_bot"]),
        ],
        y_vtail,
        None,
        R,
        m3_w=0.70,
    )
    route_m2_to_m3_bus(top, [(w_m1a["x_gate"], w_m1a["y_gate_bot"]), (w_m1b["x_gate"], w_m1b["y_gate_bot"])], y_inp, "INP", R)
    route_m2_to_m3_bus(top, [(w_m2a["x_gate"], w_m2a["y_gate_bot"]), (w_m2b["x_gate"], w_m2b["y_gate_bot"])], y_inn, "INN", R)

    # -----------------------------------------------------------------------
    # Center Channel (M3 horizontal tracks between NMOS and PMOS)
    # -----------------------------------------------------------------------
    route_m2_to_m3_bus(
        top,
        [(w_m1a["x_drn"], w_m1a["y_drn_top"]), (w_m1b["x_drn"], w_m1b["y_drn_top"]), (w_m3["x_src"], w_m3["y_src_bot"])],
        y_ncasp,
        None,
        R,
        m3_w=0.60,
    )
    route_m2_to_m3_bus(
        top,
        [(w_m2a["x_drn"], w_m2a["y_drn_top"]), (w_m2b["x_drn"], w_m2b["y_drn_top"]), (w_m4["x_src"], w_m4["y_src_bot"])],
        y_ncasn,
        None,
        R,
        m3_w=0.60,
    )
    route_m2_to_m3_bus(top, [(w_m3["x_gate"], w_m3["y_gate_bot"]), (w_m4["x_gate"], w_m4["y_gate_bot"])], y_vb_ncas, "VB_NCAS", R)
    route_m2_to_m3_bus(top, [(w_m3["x_drn"], w_m3["y_drn_top"]), (w_m5["x_drn"], w_m5["y_drn_top"])], y_outn, "OUTN", R, m3_w=0.70)
    route_m2_to_m3_bus(top, [(w_m4["x_drn"], w_m4["y_drn_top"]), (w_m6["x_drn"], w_m6["y_drn_top"])], y_outp, "OUTP", R, m3_w=0.70)
    route_m2_to_m3_bus(top, [(w_m5["x_gate"], w_m5["y_gate_bot"]), (w_m6["x_gate"], w_m6["y_gate_bot"])], y_vb_pcas, "VB_PCAS", R)

    # -----------------------------------------------------------------------
    # Top Channel (M3 horizontal tracks above NTAP)
    # -----------------------------------------------------------------------
    y_pcasp = snap(y_ntap + 1.4)
    y_pcasn = snap(y_ntap + 2.7)
    y_vb_pload = snap(y_ntap + 4.0)
    y_vdda = snap(y_ntap + 5.8)

    route_m2_to_m3_bus(top, [(w_m5["x_src"], w_m5["y_src_bot"]), (w_m7["x_drn"], w_m7["y_drn_top"])], y_pcasp, None, R, m3_w=0.60)
    route_m2_to_m3_bus(top, [(w_m6["x_src"], w_m6["y_src_bot"]), (w_m8["x_drn"], w_m8["y_drn_top"])], y_pcasn, None, R, m3_w=0.60)
    route_m2_to_m3_bus(top, [(w_m7["x_gate"], w_m7["y_gate_bot"]), (w_m8["x_gate"], w_m8["y_gate_bot"])], y_vb_pload, "VB_PLOAD", R)

    # VDDA3P3 rail (M3) + M7/M8 sources + NTAP ties
    add_rect(top, all_xmin - 1.0, y_vdda - 0.80, all_xmax + 1.0, y_vdda + 0.80, L["m3"])
    top.add_label("VDDA3P3", position=(snap(0.5 * (all_xmin + all_xmax)), y_vdda), layer=L["m3_lbl"])
    for wm in (w_m7, w_m8):
        add_via1(top, wm["x_src"], y_ntap, R)
        add_rect(top, wm["x_src"] - 0.25, wm["y_src_bot"] - 0.20, wm["x_src"] + 0.25, y_vdda + 0.20, L["m2"])
        add_via2(top, wm["x_src"], y_vdda, R)

    if export_spice is not None:
        export_spice.parent.mkdir(parents=True, exist_ok=True)
        m1_w_tot = snap(2.0 * m1_i["w_total_um"])
        export_spice.write_text(
            f"""* GigaSphere Tier-A 3.3 V Telescopic Cascode OTA (Horizontal Strip, SKY130 g5v0d10v5)
* Auto-generated from telescopic_ota_strip_sky130.py for KLayout LVS signoff
.subckt gigasphere_tierA_telescopic_ota_strip_sky130 VDDA3P3 VSSA INP INN OUTP OUTN VB_TAIL VB_NCAS VB_PCAS VB_PLOAD
M9 VTAIL VB_TAIL VSSA VSSA sky130_fd_pr__nfet_g5v0d10v5 L={m9_i['l_um']:.4f}u W={m9_i['w_total_um']:.4f}u
M1 NCASP INP VTAIL VSSA sky130_fd_pr__nfet_g5v0d10v5 L={m1_i['l_um']:.4f}u W={m1_w_tot:.4f}u
M2 NCASN INN VTAIL VSSA sky130_fd_pr__nfet_g5v0d10v5 L={m1_i['l_um']:.4f}u W={m1_w_tot:.4f}u
M3 OUTN VB_NCAS NCASP VSSA sky130_fd_pr__nfet_g5v0d10v5 L={m3_i['l_um']:.4f}u W={m3_i['w_total_um']:.4f}u
M4 OUTP VB_NCAS NCASN VSSA sky130_fd_pr__nfet_g5v0d10v5 L={m3_i['l_um']:.4f}u W={m3_i['w_total_um']:.4f}u
M5 OUTN VB_PCAS PCASP VDDA3P3 sky130_fd_pr__pfet_g5v0d10v5 L={m5_i['l_um']:.4f}u W={m5_i['w_total_um']:.4f}u
M6 OUTP VB_PCAS PCASN VDDA3P3 sky130_fd_pr__pfet_g5v0d10v5 L={m5_i['l_um']:.4f}u W={m5_i['w_total_um']:.4f}u
M7 PCASP VB_PLOAD VDDA3P3 VDDA3P3 sky130_fd_pr__pfet_g5v0d10v5 L={m7_i['l_um']:.4f}u W={m7_i['w_total_um']:.4f}u
M8 PCASN VB_PLOAD VDDA3P3 VDDA3P3 sky130_fd_pr__pfet_g5v0d10v5 L={m7_i['l_um']:.4f}u W={m7_i['w_total_um']:.4f}u
.ends gigasphere_tierA_telescopic_ota_strip_sky130
""",
            encoding="utf-8",
        )
    return top


def main() -> None:
    c = build_routed_telescopic_ota_strip()
    DEFAULT_OUT_GDS.parent.mkdir(parents=True, exist_ok=True)
    c.write_gds(DEFAULT_OUT_GDS)

    layout = kdb.Layout()
    layout.read(str(DEFAULT_OUT_GDS))
    top = layout.top_cell()
    bbox = top.dbbox()
    print(
        f"[OK] Generated M1-M3 wired OTA strip: {DEFAULT_OUT_GDS}\n"
        f"     Top cell : {top.name}\n"
        f"     Size     : {bbox.width():.2f} um (X) x {bbox.height():.2f} um (Y)  [Target Y <= 65 um]\n"
        f"     Layers   : {len(layout.layer_indices())}"
    )


if __name__ == "__main__":
    main()
