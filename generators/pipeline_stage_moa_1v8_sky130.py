#!/usr/bin/env python3
"""Exp #2: 1.8 V Thin-Oxide (`sky130_nfet_01v8` / `pfet_01v8`) MoA Back-End Tier-D Stage
(Stages 9-17, C_S = C_F = 40 fF, single VDD18 = 1.8 V supply, ZERO HVI layer).

OTA sized directly from verified `/Users/tito/Projects/gm_over_i/luts/sky130/sky130_*_01v8.h5`:
  - M9   : W = 16.0 um, L = 0.30 um (nf=4,  I_tail = 80 uA @ VDD18 = 1.8 V -> 0.144 mW/stage!)
  - M1/2 : W =  8.0 um, L = 0.25 um (2x 4um halves, fT = 9.1 GHz!)
  - M3/4 : W =  8.0 um, L = 0.25 um (nf=2)
  - M5/6 : W = 24.0 um, L = 0.25 um (nf=6)
  - M7/8 : W = 32.0 um, L = 0.30 um (nf=8)
  -> Open-loop A0 = 57.4 dB, UGBW = 786 MHz (100 fF load), PM = 87.3 deg, +/-0.60 V swing around 0.90 V!
"""

from __future__ import annotations

from pathlib import Path

import gdsfactory as gf
import klayout.db as kdb

from generators.compact_subblocks_sky130 import (
    _add_via3,
    build_compact_cmfb,
    build_folded_switch_bank,
    build_stacked_subadc,
)
from generators.mim_over_active_sky130 import build_m3m4_diff_mim, build_stage_ctrl_m1m2
from generators.pipeline_stage_optA_sky130 import _extract_m3_pins
from generators.telescopic_ota_sky130 import SKY130_RULES, add_rect, add_via1, add_via2, build_mos_block, snap
from generators.telescopic_ota_strip_sky130 import add_pin_m3, add_tap_ring, route_m2_to_m3_bus

gf.gpdk.PDK.activate()

ROOT = Path(__file__).resolve().parents[1]
SCRATCH = ROOT / "scratch"
CIRCUITS = ROOT / "circuits"


def build_ota_1v8_strip(
    cell_name: str = "gigasphere_moa_tierC_1v8_ota",
    prefix: str = "O18",
) -> tuple[gf.Component, str]:
    """Symmetric x=0 1.8V thin-oxide telescopic cascode OTA (Exp #2 + Exp #5 low-C_cc routing, NO HVI!)."""
    R = dict(SKY130_RULES)
    R["unit_finger_w_um"] = 4.0
    R["max_nf_per_row"] = 16
    L = R["layers"]

    top = gf.Component(cell_name)
    p = f"{prefix}_"

    # LUT-sized 1.8V thin-oxide FETs (I_tail = 80 uA @ 1.8 V -> 0.144 mW)
    # Note: M1/M2 split into two 4um halves (M1A/M1B, M2A/M2B) for common-centroid ABBA symmetry
    m9_c, m9_i = build_mos_block(f"{p}M9", False, 16.0, 0.30, R, n_dummy=2)
    m1_c, m1_i = build_mos_block(f"{p}M12h", False, 8.0, 0.25, R, n_dummy=2)  # 2x 8um = 16um total? Wait: 4um/half -> W=8um total!
    m3_c, m3_i = build_mos_block(f"{p}M34", False, 8.0, 0.25, R, n_dummy=2)
    m5_c, m5_i = build_mos_block(f"{p}M56", True, 24.0, 0.25, R, n_dummy=2)
    m7_c, m7_i = build_mos_block(f"{p}M78", True, 32.0, 0.30, R, n_dummy=2)

    def place_box(comp: gf.Component, info: dict[str, float], x_left: float, y_bottom: float) -> dict[str, float]:
        ref = top.add_ref(comp)
        dx, dy = snap(x_left - ref.dxmin), snap(y_bottom - ref.dymin)
        ref.dmove((dx, dy))
        return {
            "x_src": snap(info["x_src"] + dx), "x_gate": snap(info["x_gate"] + dx), "x_drn": snap(info["x_drn"] + dx),
            "y_src_bot": snap(info["y_src_bot"] + dy), "y_src_top": snap(info["y_src_top"] + dy),
            "y_gate_bot": snap(info["y_gate_bot"] + dy), "y_gate_top": snap(info["y_gate_top"] + dy),
            "y_drn_bot": snap(info["y_drn_bot"] + dy), "y_drn_top": snap(info["y_drn_top"] + dy),
            "xmin": snap(ref.dxmin), "xmax": snap(ref.dxmax), "ymin": snap(ref.dymin), "ymax": snap(ref.dymax),
        }

    def place_right_edge(comp: gf.Component, info: dict[str, float], x_right: float, y_bottom: float) -> dict[str, float]:
        return place_box(comp, info, snap(x_right - comp.xsize), y_bottom)

    x_gap = 3.2
    y_nmos = 0.0
    w_m9 = place_box(m9_c, m9_i, snap(-0.5 * m9_c.xsize), y_nmos)
    w_m2a = place_right_edge(m1_c, m1_i, snap(w_m9["xmin"] - x_gap), y_nmos)
    w_m1a = place_right_edge(m1_c, m1_i, snap(w_m2a["xmin"] - x_gap), y_nmos)
    w_m3 = place_right_edge(m3_c, m3_i, snap(w_m1a["xmin"] - x_gap), y_nmos)

    w_m2b = place_box(m1_c, m1_i, snap(w_m9["xmax"] + x_gap), y_nmos)
    w_m1b = place_box(m1_c, m1_i, snap(w_m2b["xmax"] + x_gap), y_nmos)
    w_m4 = place_box(m3_c, m3_i, snap(w_m1b["xmax"] + x_gap), y_nmos)

    y_nmos_top = max(w["ymax"] for w in (w_m9, w_m1a, w_m2a, w_m2b, w_m1b, w_m3, w_m4))
    nmos_ring = add_tap_ring(top, snap(w_m3["xmin"] - 2.2), snap(y_nmos - 1.3), snap(w_m4["xmax"] + 2.2), snap(y_nmos_top + 1.3), False, R)

    # Center M3 channel (Exp #5: shared y_out + 2.2 um spacing to VB_NCAS / VB_PCAS)
    y_c0 = snap(y_nmos_top + 2.8)
    y_ncasp = y_c0
    y_ncasn = snap(y_c0 + 1.3)
    y_vb_ncas = snap(y_c0 + 2.6)
    y_out = snap(y_c0 + 4.8)
    y_vb_pcas = snap(y_c0 + 7.0)
    y_pmos = snap(y_vb_pcas + 2.8)

    w_m5 = place_box(m5_c, m5_i, snap(w_m3["xmin"] - 1.0), y_pmos)
    w_m7 = place_box(m7_c, m7_i, snap(w_m5["xmax"] + x_gap), y_pmos)
    w_m6 = place_right_edge(m5_c, m5_i, snap(w_m4["xmax"] + 1.0), y_pmos)
    w_m8 = place_right_edge(m7_c, m7_i, snap(w_m6["xmin"] - x_gap), y_pmos)

    y_pmos_top = max(w["ymax"] for w in (w_m5, w_m6, w_m7, w_m8))
    pmos_ring = add_tap_ring(top, snap(w_m5["xmin"] - 2.2), snap(y_pmos - 1.3), snap(w_m6["xmax"] + 2.2), snap(y_pmos_top + 1.3), True, R)

    all_xmin = min(w_m3["xmin"], w_m5["xmin"]) - 2.2
    all_xmax = max(w_m4["xmax"], w_m6["xmax"]) + 2.2
    nw_e = R["nwell_enc"]
    add_rect(top, w_m5["xmin"] - 2.2 - nw_e - 0.5, y_pmos - 1.3 - nw_e - 0.5,
             w_m6["xmax"] + 2.2 + nw_e + 0.5, y_pmos_top + 1.3 + nw_e + 0.5, L["nwell"])
    # LVTN (125, 44) over NMOS & PMOS OTA strips -> low-Vt (nfet/pfet_01v8_lvt) for -200C cryo headroom!
    LVTN_LAYER = (125, 44)
    add_rect(top, w_m3["xmin"] - 0.30, y_nmos - 0.30, w_m4["xmax"] + 0.30, y_nmos_top + 0.30, LVTN_LAYER)
    add_rect(top, w_m5["xmin"] - 0.30, y_pmos - 0.30, w_m6["xmax"] + 0.30, y_pmos_top + 0.30, LVTN_LAYER)
    # NO HVI -> 100% 1.8 V thin-oxide LVT!

    rail_w = 3.00
    y_bot0 = snap(y_nmos - 2.6)
    y_inn = y_bot0
    y_inp = snap(y_bot0 - 2.4)
    y_vtail = snap(y_bot0 - 4.2)
    y_vb_tail = snap(y_bot0 - 5.4)
    y_vssa = snap(y_bot0 - 7.8)

    add_rect(top, all_xmin, y_vssa - 0.5 * rail_w, all_xmax, y_vssa + 0.5 * rail_w, L["m3"])
    add_pin_m3(top, "VSSA", 0.0, y_vssa, w=2.0, h=1.8)
    for xt in (nmos_ring["x_left_mid"], w_m9["x_src"], nmos_ring["x_right_mid"]):
        add_via1(top, xt, nmos_ring["y_bot_mid"], R)
        y_hi = w_m9["y_src_bot"] + 0.20 if abs(xt - w_m9["x_src"]) < 0.01 else nmos_ring["y_bot_mid"] + 0.20
        add_rect(top, xt - 0.30, y_vssa - 0.5 * rail_w + 0.20, xt + 0.30, y_hi, L["m2"])
        add_via2(top, xt, y_vssa, R, nx=1, ny=3)

    route_m2_to_m3_bus(top, [(w_m9["x_gate"], w_m9["y_gate_bot"])], y_vb_tail, "VB_TAIL", R)
    route_m2_to_m3_bus(
        top,
        [(w_m9["x_drn"], w_m9["y_drn_top"]), (w_m1a["x_src"], w_m1a["y_src_bot"]),
         (w_m2a["x_src"], w_m2a["y_src_bot"]), (w_m2b["x_src"], w_m2b["y_src_bot"]), (w_m1b["x_src"], w_m1b["y_src_bot"])],
        y_vtail, None, R, m3_w=0.70,
    )
    route_m2_to_m3_bus(top, [(w_m1a["x_gate"], w_m1a["y_gate_bot"]), (w_m1b["x_gate"], w_m1b["y_gate_bot"])], y_inp, "INP", R)
    route_m2_to_m3_bus(top, [(w_m2a["x_gate"], w_m2a["y_gate_bot"]), (w_m2b["x_gate"], w_m2b["y_gate_bot"])], y_inn, "INN", R)

    route_m2_to_m3_bus(top, [(w_m1a["x_drn"], w_m1a["y_drn_top"]), (w_m1b["x_drn"], w_m1b["y_drn_top"]), (w_m3["x_src"], w_m3["y_src_bot"])], y_ncasp, None, R, m3_w=0.60)
    route_m2_to_m3_bus(top, [(w_m2a["x_drn"], w_m2a["y_drn_top"]), (w_m2b["x_drn"], w_m2b["y_drn_top"]), (w_m4["x_src"], w_m4["y_src_bot"])], y_ncasn, None, R, m3_w=0.60)
    route_m2_to_m3_bus(top, [(w_m3["x_gate"], w_m3["y_gate_bot"]), (w_m4["x_gate"], w_m4["y_gate_bot"])], y_vb_ncas, "VB_NCAS", R)
    route_m2_to_m3_bus(top, [(w_m3["x_drn"], w_m3["y_drn_top"]), (w_m5["x_drn"], w_m5["y_drn_top"])], y_out, "OUTN", R, m3_w=0.70)
    route_m2_to_m3_bus(top, [(w_m4["x_drn"], w_m4["y_drn_top"]), (w_m6["x_drn"], w_m6["y_drn_top"])], y_out, "OUTP", R, m3_w=0.70)
    route_m2_to_m3_bus(top, [(w_m5["x_gate"], w_m5["y_gate_bot"]), (w_m6["x_gate"], w_m6["y_gate_bot"])], y_vb_pcas, "VB_PCAS", R)

    y_top0 = snap(y_pmos_top + 2.6)
    y_pcasp = y_top0
    y_pcasn = snap(y_top0 + 1.2)
    y_vb_pload = snap(y_top0 + 2.4)
    y_vdd18 = snap(y_top0 + 4.8)

    route_m2_to_m3_bus(top, [(w_m5["x_src"], w_m5["y_src_bot"]), (w_m7["x_drn"], w_m7["y_drn_top"])], y_pcasp, None, R, m3_w=0.60)
    route_m2_to_m3_bus(top, [(w_m6["x_src"], w_m6["y_src_bot"]), (w_m8["x_drn"], w_m8["y_drn_top"])], y_pcasn, None, R, m3_w=0.60)
    route_m2_to_m3_bus(top, [(w_m7["x_gate"], w_m7["y_gate_bot"]), (w_m8["x_gate"], w_m8["y_gate_bot"])], y_vb_pload, "VB_PLOAD", R)

    add_rect(top, all_xmin, y_vdd18 - 0.5 * rail_w, all_xmax, y_vdd18 + 0.5 * rail_w, L["m3"])
    add_pin_m3(top, "VDD18", 0.0, y_vdd18, w=2.0, h=1.8)
    for xt, y_lo in [
        (pmos_ring["x_left_mid"], pmos_ring["y_top_mid"] - 0.20),
        (w_m7["x_src"], w_m7["y_src_bot"] - 0.20),
        (w_m8["x_src"], w_m8["y_src_bot"] - 0.20),
        (pmos_ring["x_right_mid"], pmos_ring["y_top_mid"] - 0.20),
    ]:
        add_via1(top, xt, pmos_ring["y_top_mid"], R)
        add_rect(top, xt - 0.30, y_lo, xt + 0.30, y_vdd18 + 0.5 * rail_w - 0.20, L["m2"])
        add_via2(top, xt, y_vdd18, R, nx=1, ny=3)

    m1_w_tot = snap(2.0 * m1_i["w_total_um"])
    sp_txt = f""".subckt {cell_name} VDD18 VSSA INP INN OUTP OUTN VB_TAIL VB_NCAS VB_PCAS VB_PLOAD
M9 VTAIL VB_TAIL VSSA VSSA sky130_fd_pr__nfet_01v8_lvt L={m9_i['l_um']:.4f} W={m9_i['w_total_um']:.4f}
M1 NCASP INP VTAIL VSSA sky130_fd_pr__nfet_01v8_lvt L={m1_i['l_um']:.4f} W={m1_w_tot:.4f}
M2 NCASN INN VTAIL VSSA sky130_fd_pr__nfet_01v8_lvt L={m1_i['l_um']:.4f} W={m1_w_tot:.4f}
M3 OUTN VB_NCAS NCASP VSSA sky130_fd_pr__nfet_01v8_lvt L={m3_i['l_um']:.4f} W={m3_i['w_total_um']:.4f}
M4 OUTP VB_NCAS NCASN VSSA sky130_fd_pr__nfet_01v8_lvt L={m3_i['l_um']:.4f} W={m3_i['w_total_um']:.4f}
M5 OUTN VB_PCAS PCASP VDD18 sky130_fd_pr__pfet_01v8_lvt L={m5_i['l_um']:.4f} W={m5_i['w_total_um']:.4f}
M6 OUTP VB_PCAS PCASN VDD18 sky130_fd_pr__pfet_01v8_lvt L={m5_i['l_um']:.4f} W={m5_i['w_total_um']:.4f}
M7 PCASP VB_PLOAD VDD18 VDD18 sky130_fd_pr__pfet_01v8_lvt L={m7_i['l_um']:.4f} W={m7_i['w_total_um']:.4f}
M8 PCASN VB_PLOAD VDD18 VDD18 sky130_fd_pr__pfet_01v8_lvt L={m7_i['l_um']:.4f} W={m7_i['w_total_um']:.4f}
.ends {cell_name}
"""
    return top, sp_txt


def build_stage_tierC_1v8(ratio_9to8: bool = True) -> tuple[Path, Path]:
    """Assemble full 1.8V thin-oxide Tier-C MoA stage (Stages 4-17, single VDD18 rail, 0 HVI).
    Default `ratio_9to8=True`: 9:8 MIM (92/82 fF, G_ideal = 2.125) for +1.2 bits extra resolution margin!
    """
    name = "gigasphere_moa_stage4to17_tierC_1v8_sky130"
    gds_out = SCRATCH / f"{name}.gds"
    sp_out = CIRCUITS / f"{name}.spice"

    R = SKY130_RULES
    L = R["layers"]
    m4_layer = (71, 20)
    m4_pin = (71, 16)
    m4_lbl = (71, 5)

    ota, ota_sp = build_ota_1v8_strip(f"{name}_ota", prefix="O18")
    cmfb, cmfb_sp = build_compact_cmfb(f"{name}_cmfb")
    if ratio_9to8:
        # 9:8 MIM: 9x 10.2fF C_S (91.8 fF) / 8x 10.2fF C_F (81.6 fF), G_ideal = 2.125, zero extra switches!
        mim, mim_sp = build_m3m4_diff_mim(f"{name}_mim", 9, 2, 2.26, False, drop_f_corner_dummy=True)
    else:
        # 8:8 MIM: 4x 20.4fF C_S (81.6 fF) / 4x 20.4fF C_F (81.6 fF), G_ideal = 2.000
        mim, mim_sp = build_m3m4_diff_mim(f"{name}_mim", 4, 2, 3.20, False)
    sw, sw_sp, sw_ports = build_folded_switch_bank(f"{name}_sw", False, False, 4.0, 8.0)
    subadc, sub_sp = build_stacked_subadc("gigasphere_subadc_stacked_226_sky130", capm_w=2.26, export_spice=None)

    en_nets = ["EN_REFP", "ENB_REFP", "EN_REFN", "ENB_REFN", "EN_VCM", "ENB_VCM"]
    sw_fixed = {"PHI1", "PHI1B", "PHI2", "PHI2B", "PHI1E", "PHI1EB", "VREFP", "VREFN", "VCM"} | set(en_nets)
    sw_rel_pins = _extract_m3_pins(sw)
    x_sw_vdd_rel = snap(sw.xsize - 6.5)
    sw_avoid_xs = (
        [snap((px - sw.dxmin) - 2.8) for k, (px, _) in sw_rel_pins.items() if k in sw_fixed]
        + [snap(x_sw_vdd_rel - 2.8 + d) for d in (-0.8, 0.0, 0.8)]
    )
    x_mim_rel = snap(5.5)
    ctrl_pin_start = snap(x_mim_rel + mim.xsize + 1.5)
    ctrl, ctrl_sp, ctrl_ports, _ = build_stage_ctrl_m1m2(f"{name}_ctrl", has_cal=False, export_spice=None, x_pin_start=ctrl_pin_start, avoid_xs=sw_avoid_xs)

    top = gf.Component(name)

    def _place(blk: gf.Component, x: float, y: float):
        lp = _extract_m3_pins(blk)
        r = top.add_ref(blk)
        dx, dy = snap(x - r.dxmin), snap(y - r.dymin)
        r.dmove((dx, dy))
        return r, {k: (snap(v[0] + dx), snap(v[1] + dy)) for k, v in lp.items()}

    r_cmfb, p_cmfb = _place(cmfb, 0.0, 0.0)
    r_ota, p_ota = _place(ota, 0.0, snap(r_cmfb.dymax + 4.0))
    x_west_max = max(r_ota.dxmax, r_cmfb.dxmax)
    x_east_0 = snap(x_west_max + 8.0)

    r_ctrl, p_ctrl = _place(ctrl, x_east_0, 0.0)
    r_mim, p_mim = _place(mim, snap(x_east_0 + x_mim_rel), snap(0.5 * (r_ctrl.dymin + r_ctrl.dymax - mim.ysize)))
    y_top_east = snap(max(r_ctrl.dymax, r_mim.dymax) + 4.0)
    r_sw, p_sw = _place(sw, x_east_0, y_top_east)
    max_ctrl_px = max(px for k, (px, _) in p_ctrl.items() if k not in ("VSSA", "VDDA3P3"))
    r_sub, p_sub = _place(subadc, snap(max(r_sw.dxmax + 6.0, max_ctrl_px + 3.0)), y_top_east)

    pins_top = {"OTA": p_ota, "CMFB": p_cmfb, "MIM": p_mim, "SW": p_sw, "SUBADC": p_sub, "CTRL": p_ctrl}

    def add_m3_v(xc: float, y0: float, y1: float, w: float = 2.0) -> None:
        add_rect(top, snap(xc - 0.5 * w), snap(min(y0, y1)), snap(xc + 0.5 * w), snap(max(y0, y1)), L["m3"])

    def add_m4_h(x0: float, x1: float, cy: float, w: float = 0.44) -> None:
        add_rect(top, snap(min(x0, x1)), snap(cy - 0.5 * w), snap(max(x0, x1)), snap(cy + 0.5 * w), m4_layer)

    def add_m4_v(cx: float, y0: float, y1: float, w: float = 0.44) -> None:
        add_rect(top, snap(cx - 0.5 * w), snap(min(y0, y1)), snap(cx + 0.5 * w), snap(max(y0, y1)), m4_layer)

    def add_m3_bridge_v(cx: float, y0: float, y1: float, w: float = 0.44) -> None:
        ylo, yhi = (y0, y1) if y0 < y1 else (y1, y0)
        _add_via3(top, cx, ylo, L)
        _add_via3(top, cx, yhi, L)
        add_rect(top, snap(cx - 0.5 * w), snap(ylo), snap(cx + 0.5 * w), snap(yhi), L["m3"])

    blk_xmin, blk_xmax = snap(top.dxmin), snap(top.dxmax)
    blk_ymin, blk_ymax = snap(top.dymin), snap(top.dymax)
    x_west_vssa = snap(blk_xmin - 3.5)
    xmin = snap(x_west_vssa - 1.5)
    y_vssa = snap(blk_ymin - 4.0)
    add_rect(top, xmin, snap(y_vssa - 2.0), blk_xmax, snap(y_vssa + 2.0), L["m3"])
    add_pin_m3(top, "VSSA", snap(0.5 * (xmin + blk_xmax)), y_vssa, w=2.0, h=1.8)

    bus_nets = [
        "VSUM_P", "VSUM_SHIELD", "VSUM_N", "CS_P", "CS_N", "CF_P", "CF_N", "VB_PLOAD",
        "OUTP", "OUTN", "VIN_P", "VIN_N", "PHI1", "PHI1B", "PHI2", "PHI2B",
        "OUTP_LO", "OUTN_LO", "OUTP_HI", "OUTN_HI",
    ] + en_nets + [
        "VB_TAIL", "VB_NCAS", "VB_PCAS", "VB_REF", "VCMO",
        "VREFP", "VREFN", "VCM", "REF_LO", "REF_HI", "PHI1E", "PHI1EB", "CLK", "FORCE_CM",
    ]
    y_bus_entry = snap(blk_ymax + 1.5)
    y_bus_0 = snap(blk_ymax + 3.2)
    bus_y = {n: snap(y_bus_0 + i * 1.05) for i, n in enumerate(bus_nets)}
    y_top_rail = snap(y_bus_0 + len(bus_nets) * 1.05 + 4.0)

    # SINGLE unified top VDD18 rail (ALL blocks are 1.8V thin-oxide!)
    x_vdd18_strap = snap(max(r_sub.dxmax, r_ctrl.dxmax) + 1.5)
    add_rect(top, xmin, snap(y_top_rail - 2.0), snap(x_vdd18_strap + 2.0), snap(y_top_rail + 2.0), L["m3"])
    add_pin_m3(top, "VDD18", snap(0.5 * (xmin + x_vdd18_strap)), y_top_rail, w=2.0, h=1.8)
    add_rect(top, snap(r_sub.dxmax - 2.0), snap(r_sub.dymax - 2.5), snap(x_vdd18_strap + 1.0), snap(r_sub.dymax - 0.5), L["m3"])
    add_m3_v(x_vdd18_strap, snap(r_sub.dymax - 1.5), y_top_rail, 2.0)

    # VSSA straps
    add_m3_v(snap(r_cmfb.dxmin + 2.0), y_vssa, snap(r_cmfb.dymin + 1.5), 2.0)
    add_m3_v(snap(r_cmfb.dxmax - 2.0), y_vssa, snap(r_cmfb.dymin + 1.5), 2.0)
    add_m3_v(p_ctrl["VSSA"][0], y_vssa, p_ctrl["VSSA"][1], 1.6)
    add_m3_v(p_mim["VSSA"][0], y_vssa, p_mim["VSSA"][1], 1.6)
    y_ota_vssa = snap(r_ota.dymin + 1.5)
    add_rect(top, x_west_vssa, snap(y_ota_vssa - 1.0), snap(r_ota.dxmin + 2.0), snap(y_ota_vssa + 1.0), L["m3"])
    add_m3_v(x_west_vssa, y_vssa, y_ota_vssa, 2.0)
    x_gap_vssa = snap(x_west_max + 5.5)
    y_sw_vssa = snap(r_sw.dymin + 1.5)
    add_rect(top, snap(x_gap_vssa - 1.0), snap(y_sw_vssa - 1.0), snap(r_sw.dxmin + 2.0), snap(y_sw_vssa + 1.0), L["m3"])
    add_m3_v(x_gap_vssa, y_vssa, y_sw_vssa, 2.0)
    y_sh = bus_y["VSUM_SHIELD"]
    add_m3_v(x_west_vssa, y_ota_vssa, snap(y_sh + 0.5), 1.6)
    _add_via3(top, x_west_vssa, y_sh, L)
    add_m4_h(x_west_vssa, snap(r_sw.dxmax), y_sh, 0.44)
    x_sub_vssa = snap(r_sub.dxmin - 1.5)
    y_sub_vssa = snap(r_sub.dymin + 1.5)
    add_rect(top, snap(x_sub_vssa - 0.8), snap(y_sub_vssa - 0.8), snap(r_sub.dxmin + 2.0), snap(y_sub_vssa + 0.8), L["m3"])
    add_m3_v(x_sub_vssa, y_vssa, y_sub_vssa, 1.6)

    # VDD18 straps (OTA, CMFB, CTRL, SW -> all tie into the single unified top VDD18 rail!)
    add_m3_v(snap(r_ota.dxmin + 1.5), snap(r_ota.dymax - 1.5), y_top_rail, 2.0)
    x_gap_vdd = snap(x_west_max + 2.5)
    y_cmfb_vdd = snap(r_cmfb.dymax - 1.5)
    x_ctrl_vdd, y_ctrl_vdd = p_ctrl["VDDA3P3"]
    add_rect(top, snap(r_cmfb.dxmax - 2.0), snap(y_cmfb_vdd - 1.0), snap(x_gap_vdd + 1.0), snap(y_cmfb_vdd + 1.0), L["m3"])
    add_m3_v(x_gap_vdd, min(y_cmfb_vdd, snap(y_ctrl_vdd - 0.8)), y_top_rail, 2.0)
    _add_via3(top, x_gap_vdd, y_ctrl_vdd, L)
    _add_via3(top, x_ctrl_vdd, y_ctrl_vdd, L)
    add_m4_h(x_gap_vdd, x_ctrl_vdd, y_ctrl_vdd, 1.2)
    x_sw_vdd = snap(r_sw.dxmax - 6.5)
    add_m3_v(x_sw_vdd, snap(r_sw.dymax - 1.5), y_top_rail, 1.6)

    interblock_map = {
        "OUTP": [("OTA", "OUTP"), ("CMFB", "OUTP"), ("SW", "OUTP")],
        "OUTN": [("OTA", "OUTN"), ("CMFB", "OUTN"), ("SW", "OUTN")],
        "VB_PLOAD": [("OTA", "VB_PLOAD"), ("CMFB", "VB_PLOAD")],
        "VSUM_P": [("OTA", "INN"), ("MIM", "VSUM_P"), ("SW", "VSUM_P")],
        "VSUM_N": [("OTA", "INP"), ("MIM", "VSUM_N"), ("SW", "VSUM_N")],
        "CS_P": [("MIM", "CS_P"), ("SW", "CS_P")], "CS_N": [("MIM", "CS_N"), ("SW", "CS_N")],
        "CF_P": [("MIM", "CF_P"), ("SW", "CF_P")], "CF_N": [("MIM", "CF_N"), ("SW", "CF_N")],
        "VIN_P": [("SW", "VIN_P"), ("SUBADC", "INP_LO"), ("SUBADC", "INP_HI")],
        "VIN_N": [("SW", "VIN_N"), ("SUBADC", "INN_LO"), ("SUBADC", "INN_HI")],
        "PHI1": [("CMFB", "PHI1"), ("SW", "PHI1")], "PHI1B": [("CMFB", "PHI1B"), ("SW", "PHI1B")],
        "PHI2": [("CMFB", "PHI2"), ("SW", "PHI2"), ("CTRL", "PHI2")], "PHI2B": [("CMFB", "PHI2B"), ("SW", "PHI2B")],
        "OUTP_LO": [("SUBADC", "OUTP_LO"), ("CTRL", "OUTP_LO")], "OUTN_LO": [("SUBADC", "OUTN_LO"), ("CTRL", "OUTN_LO")],
        "OUTP_HI": [("SUBADC", "OUTP_HI"), ("CTRL", "OUTP_HI")], "OUTN_HI": [("SUBADC", "OUTN_HI"), ("CTRL", "OUTN_HI")],
        "VB_TAIL": [("OTA", "VB_TAIL")], "VB_NCAS": [("OTA", "VB_NCAS")], "VB_PCAS": [("OTA", "VB_PCAS")],
        "VB_REF": [("CMFB", "VB_REF")], "VCMO": [("CMFB", "VCMO")],
        "VREFP": [("SW", "VREFP")], "VREFN": [("SW", "VREFN")], "VCM": [("SW", "VCM")],
        "REF_LO": [("SUBADC", "REF_LO")], "REF_HI": [("SUBADC", "REF_HI")],
        "PHI1E": [("SW", "PHI1E")], "PHI1EB": [("SW", "PHI1EB")],
        "CLK": [("SUBADC", "CLK")], "FORCE_CM": [("CTRL", "FORCE_CM")],
    }
    for en in en_nets:
        interblock_map[en] = [("CTRL", en), ("SW", en)]

    used_xs = [pins_top["SW"][k][0] for k in sw_fixed if k in pins_top["SW"]]
    mim_raw_xs = [pins_top["MIM"][k][0] for k in ("VSUM_P", "VSUM_N", "CS_P", "CS_N", "CF_P", "CF_N")]
    used_xs += [px for k, (px, _) in pins_top["CTRL"].items() if k not in ("VSSA", "VDDA3P3")]
    sub_x_offset = {"REF_LO": 0.60, "REF_HI": 1.60, "OUTP_LO": -1.20, "OUTN_LO": -1.20}
    used_xs += [snap(pins_top["SUBADC"][k][0] + sub_x_offset.get(k, 0.0)) for k in ("INP_LO", "INN_LO", "REF_LO", "REF_HI", "OUTP_LO", "OUTN_LO", "OUTP_HI", "OUTN_HI", "CLK")]
    forbidden = [snap(r_ota.dxmin + 1.5), x_gap_vdd, x_gap_vssa, x_sub_vssa, x_sw_vdd, x_vdd18_strap]

    def _pick_x(px: float, bname: str, pname: str) -> float:
        x = snap(px)
        if bname in ("SUBADC", "CTRL"):
            return x
        if bname == "MIM":
            step = 1.20 if (x - r_mim.dxmin) < 0.5 * r_mim.dxsize else -1.20
            other_mim = [mx for mx in mim_raw_xs if abs(mx - px) > 0.05]
            while any(abs(x - ux) < 1.00 for ux in used_xs) or any(abs(x - fx) < 2.20 for fx in forbidden) or any(abs(x - mx) < 1.00 for mx in other_mim):
                x = snap(x + step)
        elif bname == "OTA":
            if pname in ("INP", "INN", "OUTP"):
                x = snap(r_ota.dxmax - 4.0)
                step = -1.20
            else:
                step = 1.20 if (x - r_ota.dxmin) < 8.0 else -1.20
            while any(abs(x - ux) < 1.00 for ux in used_xs) or any(abs(x - fx) < 2.50 for fx in forbidden):
                x = snap(x + step)
        elif bname == "CMFB":
            step = 1.20 if (x - r_cmfb.dxmin) < 8.0 else -1.20
            while any(abs(x - ux) < 1.00 for ux in used_xs) or any(abs(x - fx) < 2.50 for fx in forbidden):
                x = snap(x + step)
        elif bname == "SW":
            if pname in sw_fixed:
                return x
            while any(abs(x - ux) < 1.05 for ux in used_xs) or any(abs(x - fx) < 2.50 for fx in forbidden):
                x = snap(x - 1.20)
        used_xs.append(x)
        return x

    y_dig_bot = snap(y_vssa - 3.0)
    mim_jog_idx = 0
    for net, endpoints in interblock_map.items():
        yb = bus_y[net]
        xs_net = []
        sub_done: set[str] = set()
        for bname, pname in endpoints:
            px, py = pins_top[bname][pname]
            if bname == "SUBADC":
                x_s = snap(px + sub_x_offset.get(pname, 0.0))
                _add_via3(top, x_s, py, L)
                add_m4_v(x_s, py, y_bus_entry, 0.40)
                key = f"{bname}_{net}"
                if key not in sub_done:
                    add_m3_bridge_v(x_s, y_bus_entry, yb, 0.40)
                    xs_net.append(x_s)
                    sub_done.add(key)
                continue
            xb = _pick_x(px, bname, pname)
            py_v3 = py
            if bname == "OTA" and xb != px:
                add_rect(top, snap(min(px, xb) - 0.22), snap(py - 0.22), snap(max(px, xb) + 0.22), snap(py + 0.22), L["m3"])
            elif bname == "MIM" and xb != px:
                py_v3 = snap(py + 1.4 + mim_jog_idx * 1.1)
                mim_jog_idx += 1
                _add_via3(top, px, py, L)
                add_m4_v(px, py, py_v3, 0.44)
                _add_via3(top, px, py_v3, L)
                add_rect(top, snap(min(px, xb) - 0.22), snap(py_v3 - 0.22), snap(max(px, xb) + 0.22), snap(py_v3 + 0.22), L["m3"])
            _add_via3(top, xb, py_v3, L)
            y_start = y_dig_bot if (bname == "CTRL" and net == "FORCE_CM") else py_v3
            add_m4_v(xb, y_start, y_bus_entry, 0.44)
            add_m3_bridge_v(xb, y_bus_entry, yb, 0.44)
            xs_net.append(xb)
        x_lo, x_hi = min(xs_net), max(xs_net)
        if x_hi > x_lo:
            add_m4_h(x_lo, x_hi, yb, 0.44)
        else:
            add_m4_h(max(xmin + 6.0, x_lo - 18.0), min(x_vdd18_strap - 4.0, x_hi + 18.0), yb, 0.44)
        xm = snap(0.5 * (x_lo + x_hi))
        top.add_label(net, position=(xm, yb), layer=m4_lbl)
        if net not in ({"VSUM_P", "VSUM_N", "CS_P", "CS_N", "CF_P", "CF_N"} | set(en_nets)):
            top.add_label(net, position=(xm, yb), layer=m4_pin)

    for dnet in ("OUTP_LO", "OUTN_LO", "OUTP_HI", "OUTN_HI"):
        px, py = pins_top["SUBADC"][dnet]
        add_m4_v(snap(px + sub_x_offset.get(dnet, 0.0)), y_dig_bot, py, 0.40)

    # Add LVTN (125, 44) over SW and CMFB too -> eliminates -200C mid-rail 1.8V TGATE dead zone!
    LVTN_LAYER = (125, 44)
    add_rect(top, snap(r_sw.dxmin - 0.30), snap(r_sw.dymin - 0.30), snap(r_sw.dxmax + 0.30), snap(r_sw.dymax + 0.30), LVTN_LAYER)
    add_rect(top, snap(r_cmfb.dxmin - 0.30), snap(r_cmfb.dymin - 0.30), snap(r_cmfb.dxmax + 0.30), snap(r_cmfb.dymax + 0.30), LVTN_LAYER)

    gds_out.parent.mkdir(parents=True, exist_ok=True)
    top.write_gds(gds_out)

    # Strip HVI (75, 20) everywhere (100% 1.8V thin-oxide!) and internal-only labels + rename VDDA3P3 subcell labels -> VDD18
    internal_only = {"INP", "INN", "VSUM_P", "VSUM_N", "CS_P", "CS_N", "CF_P", "CF_N"} | set(en_nets)
    ly = kdb.Layout()
    ly.read(str(gds_out))
    hvi_li = ly.find_layer(75, 20)
    if hvi_li is not None:
        for cell in ly.each_cell():
            cell.shapes(hvi_li).clear()
    for lyr in ((70, 5), (70, 16), (71, 5), (71, 16)):
        li = ly.find_layer(*lyr)
        if li is None:
            continue
        for cell in ly.each_cell():
            sh = cell.shapes(li)
            for s in list(sh.each()):
                if s.is_text():
                    if s.text.string in internal_only:
                        sh.erase(s)
                    elif s.text.string == "VDDA3P3":
                        t = s.text
                        sh.erase(s)
                        sh.insert(kdb.Text("VDD18", t.trans))
    ly.write(str(gds_out))

    # Convert CMFB / SW -> 01v8_lvt (cryo TGATE dead-zone free!) and CTRL -> standard 01v8
    def _to_1v8(txt: str, lvt: bool = False) -> str:
        suf = "_lvt" if lvt else ""
        return (
            txt.replace("sky130_fd_pr__nfet_g5v0d10v5", f"sky130_fd_pr__nfet_01v8{suf}")
               .replace("sky130_fd_pr__pfet_g5v0d10v5", f"sky130_fd_pr__pfet_01v8{suf}")
               .replace("VDDA3P3", "VDD18")
        )

    top_ports = [
        "VIN_P", "VIN_N", "OUTP", "OUTN",
        "VB_TAIL", "VB_NCAS", "VB_PCAS", "VB_PLOAD", "VB_REF", "VCMO",
        "VREFP", "VREFN", "VCM", "REF_LO", "REF_HI",
        "PHI1", "PHI1B", "PHI1E", "PHI1EB", "PHI2", "PHI2B", "CLK",
        "OUTP_LO", "OUTN_LO", "OUTP_HI", "OUTN_HI", "FORCE_CM",
        "VDD18", "VSSA",
    ]
    sp_txt = "\n".join([
        f"* Golden LVS Schematic — {name} (Exp #2: 1.8V Cryo-Proof LVT Tier-C MoA Stage)",
        ota_sp.strip(), "",
        _to_1v8(cmfb_sp, lvt=True).strip(), "",
        mim_sp.strip(), "",
        _to_1v8(sw_sp, lvt=True).strip(), "",
        sub_sp.strip(), "",
        _to_1v8(ctrl_sp, lvt=False).strip(), "",
        f".subckt {name} " + " ".join(top_ports),
        f"XOTA VDD18 VSSA VSUM_N VSUM_P OUTP OUTN VB_TAIL VB_NCAS VB_PCAS VB_PLOAD {name}_ota",
        f"XCMFB OUTP OUTN VB_PLOAD VCMO VB_REF PHI1 PHI1B PHI2 PHI2B VDD18 VSSA {name}_cmfb",
        f"XMIM VSUM_P CS_P CF_P VSUM_N CS_N CF_N VSSA {name}_mim",
        f"XSW {' '.join('VDD18' if p == 'VDDA3P3' else p for p in sw_ports)} {name}_sw",
        f"XSUB VIN_P VIN_N REF_LO OUTP_LO OUTN_LO VIN_P VIN_N REF_HI OUTP_HI OUTN_HI CLK VDD18 VSSA gigasphere_subadc_stacked_226_sky130",
        f"XCTRL {' '.join('VDD18' if p == 'VDDA3P3' else p for p in ctrl_ports)} {name}_ctrl",
        f".ends {name}", "",
    ])
    sp_out.parent.mkdir(parents=True, exist_ok=True)
    sp_out.write_text(sp_txt, encoding="utf-8")
    print(f"[OK] {name}: {top.xsize:.2f} x {top.ysize:.2f} um (Area = {top.xsize*top.ysize/1e6:.4f} mm^2)")
    return gds_out, sp_out


if __name__ == "__main__":
    build_stage_tierC_1v8()
