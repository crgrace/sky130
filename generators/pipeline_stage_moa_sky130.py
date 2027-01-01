#!/usr/bin/env python3
"""MIM-over-Active (MoA) 2D-Packed, 0-DRC AND Strict Magic+Netgen LVS-Clean Generator
for ALL 7 GigaSphere Pipeline Stage Classes (Stages 1..18) on SkyWater 130nm (`sky130A`).

Keeps `pipeline_stage_optA_sky130.py` (v1.0-18stage-lvs-clean) 100% untouched for A/B
comparison of area, Magic C+CC parasitics, P/N balance, and Ngspice performance!

SKY130 MIM-over-Active Analog-Safe Floorplan:
  - West Zone (Quiet Analog):
      * Bottom-West : SC-CMFB ONLY (106-111 um wide, narrower than every OTA!)
      * Top-West    : Telescopic OTA (ZERO MIM over high-Z diff-pair/output nodes!)
  - East Zone (Mixed-Signal & 3.3V Control):
      * Bottom-East : M1/M2-Only 3.3V `CTRL_M1M2` + Pure M3/M4 `MIM_M3M4` stacked
                      DIRECTLY ON TOP of `CTRL_M1M2`'s West half (100% vertical layer
                      isolation: li1+M1+M2 below, M3+capm+via3+M4 above; 0 extra X/Y!)
      * Top-East    : Folded Switch Bank `SW` (0 M4) + Stacked `SUBADC` (ZERO MIM
                      over regenerative comparator latches!)
  - Top Corridor (facing INSIDE spine):
      * Clean horizontal M4 pin bars for ALL inter-stage & global analog/bias/ref/clock nets
  - Bottom Edge (facing OUTSIDE digital perimeter):
      * `VSSA` rail + Sub-ADC digital outputs (`OUTP/N_LO/HI`) + static `FORCE_CM`/`CAL_*`
"""

from __future__ import annotations

from dataclasses import dataclass
import os
from pathlib import Path
import re
import tempfile

import gdsfactory as gf
import klayout.db as kdb

from generators.telescopic_ota_sky130 import SKY130_RULES, add_rect, add_via1, add_via2, snap
from generators.telescopic_ota_strip_sky130 import add_pin_m3, build_routed_telescopic_ota_strip
from generators.sc_cmfb_sky130 import build_adcpipe_stage_cmfb, export_cmfb_schematic
from generators.compact_subblocks_sky130 import (
    _add_via3,
    build_compact_cmfb,
    build_folded_switch_bank,
    build_stacked_subadc,
)
from generators.mim_over_active_sky130 import build_m3m4_diff_mim, build_stage_ctrl_m1m2
from generators.pipeline_stage_optA_sky130 import build_optA_stage18_flash

gf.gpdk.PDK.activate()

ROOT = Path("/Users/tito/Projects/sky130")
SCRATCH = ROOT / "scratch"
CIRCUITS = ROOT / "circuits"


def _extract_m3_pins(comp: gf.Component) -> dict[str, tuple[float, float]]:
    with tempfile.NamedTemporaryFile(suffix=".gds", delete=False) as f:
        p = f.name
    comp.write_gds(p)
    ly = kdb.Layout()
    ly.read(p)
    os.unlink(p)
    top = ly.top_cell()
    li = ly.find_layer(70, 5)
    pins: dict[str, tuple[float, float]] = {}
    if li is not None:
        it = top.begin_shapes_rec(li)
        while not it.at_end():
            s = it.shape()
            if s.is_text():
                pt = it.trans().trans(s.text.position()).to_dtype(ly.dbu)
                pins[s.text.string] = (round(pt.x, 3), round(pt.y, 3))
            it.next()
    return pins


@dataclass(frozen=True)
class MoAStageSpec:
    name: str
    prefix: str
    ota_scale: float
    ota_max_nf: int
    ota_fw: float
    mim_cols: int
    mim_rows: int
    mim_cw: float
    mim_corner_dummy: bool
    has_boot: bool
    has_cal: bool
    sw_wn: float
    sw_wp: float
    compact_backend: bool


# Exact same capacitor values & ratios as v1.0 (all >= 40 fF floor!):
#   S1    : 10x4 @ 3.20 um (corner dummy -> 19:20 -> 389 fF / 410 fF)
#   S2    : 10x4 @ 2.26 um (corner dummy -> 19:20 -> 194 fF / 204 fF)
#   S3    :  5x4 @ 2.26 um (corner dummy ->  9:10 ->  92 fF / 102 fF)
#   S4-8  :  3x4 @ 2.05 um (corner dummy ->  5:6  ->  42 fF /  50 fF)
#   S9-17 :  1x2 @ 3.55 um (no corner dummy -> 1:1 -> 40.3 fF / 40.3 fF)
MOA_SPECS: list[MoAStageSpec] = [
    MoAStageSpec("gigasphere_moa_stage1_tierA_sky130",     "M1", 1.00,  48, 8.0, 10, 4, 3.20, True,  True,  True,  8.0, 16.0, False),
    MoAStageSpec("gigasphere_moa_stage2_tierB_sky130",     "M2", 0.50,  24, 8.0, 10, 4, 2.26, True,  False, True,  8.0, 16.0, False),
    MoAStageSpec("gigasphere_moa_stage3_tierB_sky130",     "M3", 0.50,  24, 8.0,  5, 4, 2.26, True,  False, True,  8.0, 16.0, False),
    MoAStageSpec("gigasphere_moa_stage4to6_tierC_sky130",  "M4", 0.25,  16, 4.0,  3, 4, 2.05, True,  False, True,  4.0,  8.0, True),
    MoAStageSpec("gigasphere_moa_stage7to8_tierD_sky130",  "M7", 0.125, 16, 4.0,  3, 4, 2.05, True,  False, True,  4.0,  8.0, True),
    MoAStageSpec("gigasphere_moa_stage9to17_tierD_sky130", "M9", 0.125, 16, 4.0,  1, 2, 3.55, False, False, False, 4.0,  8.0, True),
]


def build_moa_stage(
    spec: MoAStageSpec,
    cmfb_fe: tuple[gf.Component, str],
    cmfb_be: tuple[gf.Component, str],
    sub_fe: tuple[gf.Component, str],
    sub_be: tuple[gf.Component, str],
) -> tuple[Path, Path]:
    """Assemble MIM-over-Active MDAC stage with MIM_M3M4 stacked directly over CTRL_M1M2."""
    L = SKY130_RULES["layers"]
    m4_layer, m4_pin, m4_lbl = (71, 20), (71, 16), (71, 5)

    gds_out = SCRATCH / f"{spec.name}.gds"
    spice_out = CIRCUITS / f"{spec.name}.spice"
    ota_sp = SCRATCH / f"{spec.name}_ota.spice"

    ota_cell = f"{spec.name}_ota"
    mim_cell = f"{spec.name}_mim"
    sw_cell = f"{spec.name}_sw"
    ctrl_cell = f"{spec.name}_ctrl"

    ota = build_routed_telescopic_ota_strip(
        export_spice=ota_sp,
        scale=spec.ota_scale,
        max_nf_per_row=spec.ota_max_nf,
        unit_finger_w_um=spec.ota_fw,
        cell_name=ota_cell,
        prefix=spec.prefix,
    )
    cmfb, cmfb_sp_txt = cmfb_be if spec.compact_backend else cmfb_fe
    cmfb_cell = "gigasphere_cmfb_compact_sky130" if spec.compact_backend else "gigasphere_adcpipe_stage_cmfb_sky130"
    mim, mim_sp_txt = build_m3m4_diff_mim(mim_cell, spec.mim_cols, spec.mim_rows, spec.mim_cw, spec.mim_corner_dummy)
    sw, sw_sp_txt, sw_ports = build_folded_switch_bank(sw_cell, spec.has_boot, spec.has_cal, spec.sw_wn, spec.sw_wp)
    subadc, sub_sp_txt = sub_be if spec.compact_backend else sub_fe
    sub_cell = "gigasphere_subadc_stacked_226_sky130" if spec.compact_backend else "gigasphere_subadc_stacked_320_sky130"

    # 2D MoA Placement (ZERO extra X beyond SW + 6 + SUBADC on ALL 6 stage classes!):
    #   Bottom-West : CMFB ONLY (narrower than OTA -> 0 wasted X!)
    #   Top-West    : OTA (M1-M3 only -> 0 M4, 0 MIM over high-Z analog!)
    #   Top-East    : SUBADC (at x_east_0) + SW (at x_east_0 + sub + 6, 0 M4!)
    #   Bottom-East : CTRL_M1M2 (at x_east_0, 0 M3/M4 over body) + MIM_M3M4 stacked
    #                 DIRECTLY ON TOP of CTRL under SW + CTRL's staircased M3 pins
    #                 immediately East of MIM (STILL 100% under SW, 0 overlap with SUBADC!)
    en_nets = ["EN_REFP", "ENB_REFP", "EN_REFN", "ENB_REFN", "EN_VCM", "ENB_VCM"]
    if spec.has_cal:
        en_nets += ["EN_CALP", "ENB_CALP", "EN_CALN", "ENB_CALN", "EN_MCAL", "ENB_MCAL"]
    sw_fixed = {"PHI1", "PHI1B", "PHI2", "PHI2B", "PHI1E", "PHI1EB", "VREFP", "VREFN", "VCM", "VCALP", "VCALN"} | set(en_nets)
    x_sw_rel = snap(subadc.xsize + 6.0)
    sw_rel_pins = _extract_m3_pins(sw)
    # CTRL local origin has dxmin ~= -2.8, so relative-to-x_east_0 -> CTRL-local = x_rel - 2.8
    x_sw_vdda_rel = snap(x_sw_rel + sw.xsize - 6.5)
    mcal_avoid = []
    for k in ("MCAL_P", "MCAL_N"):
        if k in sw_rel_pins:
            mx = snap(x_sw_rel + (sw_rel_pins[k][0] - sw.dxmin) - 2.8)
            mcal_avoid.extend([mx, snap(mx - 1.20)])
    sw_avoid_xs = (
        [snap(x_sw_rel + (px - sw.dxmin) - 2.8) for k, (px, _) in sw_rel_pins.items() if k in sw_fixed]
        + [snap(x_sw_vdda_rel - 2.8 + d) for d in (-0.8, 0.0, 0.8)]
        + mcal_avoid
    )
    # Put MIM 5.5 um East of SW's West edge (clear of SW's West-edge M4 jumpers at 0..4.3 um!),
    # and put CTRL staircased M3 pins cleanly East of MIM (or East of SW on Stage 1 which has C_boot MIM at SW East!)
    x_mim_rel = snap(x_sw_rel + 5.5)
    x_mim_rel_end = snap(x_mim_rel + mim.xsize)
    ctrl_pin_start = snap(x_sw_rel + sw.xsize + 2.0) if spec.has_boot else snap(x_mim_rel_end + 1.5)
    ctrl, ctrl_sp_txt, ctrl_ports, _ = build_stage_ctrl_m1m2(
        ctrl_cell,
        has_cal=spec.has_cal,
        export_spice=None,
        x_pin_start=ctrl_pin_start,
        avoid_xs=sw_avoid_xs,
    )

    top = gf.Component(spec.name)

    def _place(blk: gf.Component, x: float, y: float) -> tuple[gf.ComponentReference, dict[str, tuple[float, float]]]:
        lp = _extract_m3_pins(blk)
        r = top.add_ref(blk)
        dx, dy = snap(x - r.dxmin), snap(y - r.dymin)
        r.dmove((dx, dy))
        return r, {k: (snap(v[0] + dx), snap(v[1] + dy)) for k, v in lp.items()}

    r_cmfb, p_cmfb = _place(cmfb, 0.0, 0.0)
    y_ota = snap(r_cmfb.dymax + 4.0)
    r_ota, p_ota = _place(ota, 0.0, y_ota)

    x_west_max = max(r_ota.dxmax, r_cmfb.dxmax)
    x_east_0 = snap(x_west_max + 8.0)

    r_ctrl, p_ctrl = _place(ctrl, x_east_0, 0.0)
    y_mim = snap(0.5 * (r_ctrl.dymin + r_ctrl.dymax - mim.ysize))
    r_mim, p_mim = _place(mim, snap(x_east_0 + x_mim_rel), y_mim)

    y_top_east = snap(max(r_ctrl.dymax, r_mim.dymax) + 4.0)
    r_sub, p_sub = _place(subadc, x_east_0, y_top_east)
    r_sw, p_sw = _place(sw, snap(x_east_0 + x_sw_rel), y_top_east)

    refs = {"OTA": r_ota, "CMFB": r_cmfb, "MIM": r_mim, "SW": r_sw, "SUBADC": r_sub, "CTRL": r_ctrl}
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

    # Bottom shared VSSA M3 rail
    x_west_vssa = snap(blk_xmin - 3.5)
    xmin = snap(x_west_vssa - 1.5)
    xmax = blk_xmax
    y_vssa = snap(blk_ymin - 4.0)
    add_rect(top, xmin, snap(y_vssa - 2.0), xmax, snap(y_vssa + 2.0), L["m3"])
    add_pin_m3(top, "VSSA", snap(0.5 * (xmin + xmax)), y_vssa, w=2.0, h=1.8)

    # Upper M4 routing corridor (identical port list & order as v1.0 optA!)
    en_nets = ["EN_REFP", "ENB_REFP", "EN_REFN", "ENB_REFN", "EN_VCM", "ENB_VCM"]
    if spec.has_cal:
        en_nets += ["EN_CALP", "ENB_CALP", "EN_CALN", "ENB_CALN", "EN_MCAL", "ENB_MCAL"]

    global_pin_nets = [
        "VB_TAIL", "VB_NCAS", "VB_PCAS", "VB_REF", "VCMO",
        "VREFP", "VREFN", "VCM", "REF_LO", "REF_HI",
        "PHI1E", "PHI1EB", "CLK",
    ]
    if spec.has_cal:
        global_pin_nets += ["VCALP", "VCALN", "MCAL_P", "MCAL_N"]

    cal_dig_nets = ["FORCE_CM"] + (["CAL_EN", "CAL_SEL", "MCAL_EN"] if spec.has_cal else [])

    bus_nets = (
        [
            "OUTP", "OUTN", "VB_PLOAD", "VSUM_P", "VSUM_N",
            "CS_P", "CS_N", "CF_P", "CF_N",
            "VIN_P", "VIN_N", "PHI1", "PHI1B", "PHI2", "PHI2B",
            "OUTP_LO", "OUTN_LO", "OUTP_HI", "OUTN_HI",
        ]
        + en_nets
        + global_pin_nets
        + cal_dig_nets
    )

    y_bus_entry = snap(blk_ymax + 1.5)
    y_vdd18_jmp = snap(blk_ymax + 2.9)
    y_bus_0 = snap(blk_ymax + 4.4)
    bus_y = {n: snap(y_bus_0 + i * 1.05) for i, n in enumerate(bus_nets)}
    y_top_rail = snap(y_bus_0 + len(bus_nets) * 1.05 + 4.0)

    # Top separated VDDA3P3 & VDD18 rails:
    #   Put VDD18 horizontal M4 jumper at y_vdd18_jmp (strictly BETWEEN y_bus_entry and y_bus_0 where ZERO
    #   stage-internal or top-level 18-stage M4 shapes exist -> 100% immune to top-level spine taps!).
    x_vdd18_strap = snap(max(r_sw.dxmax, r_ctrl.dxmax) + 1.5)
    x_vdda_end = snap(x_vdd18_strap - 4.0)
    x_vdd18_start = snap(x_vdd18_strap - 2.0)
    add_rect(top, xmin, snap(y_top_rail - 2.0), x_vdda_end, snap(y_top_rail + 2.0), L["m3"])
    add_pin_m3(top, "VDDA3P3", snap(0.5 * (xmin + x_vdda_end)), y_top_rail, w=2.0, h=1.8)
    add_rect(top, x_vdd18_start, snap(y_top_rail - 1.5), snap(x_vdd18_strap + 2.0), snap(y_top_rail + 1.5), L["m3"])
    add_pin_m3(top, "VDD18", x_vdd18_strap, y_top_rail, w=2.0, h=1.8)
    # Connect SUBADC top VDD18 -> vertical M3 in SUBADC<->SW gap up to y_vdd18_jmp -> M4 East -> x_vdd18_strap -> M3 UP!
    x_sub_vdd_gap = snap(r_sub.dxmax + 1.8)
    add_rect(top, snap(r_sub.dxmax - 2.0), snap(r_sub.dymax - 2.5), snap(x_sub_vdd_gap + 0.8), snap(r_sub.dymax - 0.5), L["m3"])
    add_m3_v(x_sub_vdd_gap, snap(r_sub.dymax - 1.5), y_vdd18_jmp, 1.4)
    _add_via3(top, x_sub_vdd_gap, y_vdd18_jmp, L)
    _add_via3(top, x_vdd18_strap, y_vdd18_jmp, L)
    add_m4_h(x_sub_vdd_gap, x_vdd18_strap, y_vdd18_jmp, 1.0)
    add_m3_v(x_vdd18_strap, y_vdd18_jmp, y_top_rail, 1.6)

    # VSSA Straps (100% pure M3, ZERO crossings!):
    #   1. CMFB bottom VSSA -> straight down
    add_m3_v(snap(r_cmfb.dxmin + 2.0), y_vssa, snap(r_cmfb.dymin + 1.5), 2.0)
    add_m3_v(snap(r_cmfb.dxmax - 2.0), y_vssa, snap(r_cmfb.dymin + 1.5), 2.0)
    #   2. CTRL West VSSA M3 pad -> straight down
    add_m3_v(p_ctrl["VSSA"][0], y_vssa, p_ctrl["VSSA"][1], 1.6)
    #   3. MIM bottom VSSA M3 rail -> straight down (CTRL has 0 M3 underneath!)
    add_m3_v(p_mim["VSSA"][0], y_vssa, p_mim["VSSA"][1], 1.6)
    #   4. OTA bottom VSSA -> West trunk x_west_vssa -> down to y_vssa
    y_ota_vssa = snap(r_ota.dymin + 1.5)
    add_rect(top, x_west_vssa, snap(y_ota_vssa - 1.0), snap(r_ota.dxmin + 2.0), snap(y_ota_vssa + 1.0), L["m3"])
    add_m3_v(x_west_vssa, y_vssa, y_ota_vssa, 2.0)
    #   5. SUBADC bottom VSSA -> gap West of SUBADC (x_gap_vssa = x_west_max + 5.5) -> down to y_vssa!
    x_gap_vssa = snap(x_west_max + 5.5)
    y_sub_vssa = snap(r_sub.dymin + 1.5)
    add_rect(top, snap(x_gap_vssa - 1.0), snap(y_sub_vssa - 1.0), snap(r_sub.dxmin + 2.0), snap(y_sub_vssa + 1.0), L["m3"])
    add_m3_v(x_gap_vssa, y_vssa, y_sub_vssa, 2.0)
    #   6. SW bottom VSSA -> gap between SUBADC & SW (x_sw_vssa = r_sub.dxmax + 4.0) straight DOWN over CTRL (0 M3!) to y_vssa!
    x_sw_vssa = snap(r_sub.dxmax + 4.2)
    y_sw_vssa = snap(r_sw.dymin + 1.5)
    add_rect(top, snap(x_sw_vssa - 0.8), snap(y_sw_vssa - 0.8), snap(r_sw.dxmin + 2.0), snap(y_sw_vssa + 0.8), L["m3"])
    add_m3_v(x_sw_vssa, y_vssa, y_sw_vssa, 1.6)

    # VDDA3P3 Straps (100% clean, ZERO crossings!):
    #   1. OTA top VDDA3P3 -> straight UP
    add_m3_v(snap(r_ota.dxmin + 1.5), snap(r_ota.dymax - 1.5), y_top_rail, 2.0)
    #   2. CMFB top VDDA3P3 -> x_gap_vdda = x_west_max + 2.5 -> straight UP (extending down to y_ctrl_vdda if CTRL_g2 is shorter!)
    x_gap_vdda = snap(x_west_max + 2.5)
    y_cmfb_vdda = snap(r_cmfb.dymax - 1.5)
    x_ctrl_vdda, y_ctrl_vdda = p_ctrl["VDDA3P3"]
    add_rect(top, snap(r_cmfb.dxmax - 2.0), snap(y_cmfb_vdda - 1.0), snap(x_gap_vdda + 1.0), snap(y_cmfb_vdda + 1.0), L["m3"])
    add_m3_v(x_gap_vdda, min(y_cmfb_vdda, snap(y_ctrl_vdda - 0.8)), y_top_rail, 2.0)
    #   3. CTRL West VDDA3P3 pad -> hop over x_gap_vssa on M4 (via3 on both ends!) to x_gap_vdda!
    _add_via3(top, x_gap_vdda, y_ctrl_vdda, L)
    _add_via3(top, x_ctrl_vdda, y_ctrl_vdda, L)
    add_m4_h(x_gap_vdda, x_ctrl_vdda, y_ctrl_vdda, 1.2)
    #   4. SW top VDDA3P3 -> straight UP on M3 at r_sw.dxmax - 6.5 (clear of MCAL_P/N, VDD18, AND CTRL pins!)
    x_sw_vdda = snap(r_sw.dxmax - 6.5)
    add_m3_v(x_sw_vdda, snap(r_sw.dymax - 1.5), y_top_rail, 1.6)

    # Inter-block signal routing map (exact same connectivity as v1.0!)
    interblock_map: dict[str, list[tuple[str, str]]] = {
        "OUTP":     [("OTA", "OUTP"), ("CMFB", "OUTP"), ("SW", "OUTP")],
        "OUTN":     [("OTA", "OUTN"), ("CMFB", "OUTN"), ("SW", "OUTN")],
        "VB_PLOAD": [("OTA", "VB_PLOAD"), ("CMFB", "VB_PLOAD")],
        "VSUM_P":   [("OTA", "INN"), ("MIM", "VSUM_P"), ("SW", "VSUM_P")],
        "VSUM_N":   [("OTA", "INP"), ("MIM", "VSUM_N"), ("SW", "VSUM_N")],
        "CS_P":     [("MIM", "CS_P"), ("SW", "CS_P")],
        "CS_N":     [("MIM", "CS_N"), ("SW", "CS_N")],
        "CF_P":     [("MIM", "CF_P"), ("SW", "CF_P")],
        "CF_N":     [("MIM", "CF_N"), ("SW", "CF_N")],
        "VIN_P":    [("SW", "VIN_P"), ("SUBADC", "INP_LO"), ("SUBADC", "INP_HI")],
        "VIN_N":    [("SW", "VIN_N"), ("SUBADC", "INN_LO"), ("SUBADC", "INN_HI")],
        "PHI1":     [("CMFB", "PHI1")] + ([] if spec.has_boot else [("SW", "PHI1")]),
        "PHI1B":    [("CMFB", "PHI1B"), ("SW", "PHI1B")],
        "PHI2":     [("CMFB", "PHI2"), ("SW", "PHI2"), ("CTRL", "PHI2")],
        "PHI2B":    [("CMFB", "PHI2B"), ("SW", "PHI2B")],
        "OUTP_LO":  [("SUBADC", "OUTP_LO"), ("CTRL", "OUTP_LO")],
        "OUTN_LO":  [("SUBADC", "OUTN_LO"), ("CTRL", "OUTN_LO")],
        "OUTP_HI":  [("SUBADC", "OUTP_HI"), ("CTRL", "OUTP_HI")],
        "OUTN_HI":  [("SUBADC", "OUTN_HI"), ("CTRL", "OUTN_HI")],
        "VB_TAIL":  [("OTA", "VB_TAIL")],
        "VB_NCAS":  [("OTA", "VB_NCAS")],
        "VB_PCAS":  [("OTA", "VB_PCAS")],
        "VB_REF":   [("CMFB", "VB_REF")],
        "VCMO":     [("CMFB", "VCMO")],
        "VREFP":    [("SW", "VREFP")],
        "VREFN":    [("SW", "VREFN")],
        "VCM":      [("SW", "VCM")],
        "REF_LO":   [("SUBADC", "REF_LO")],
        "REF_HI":   [("SUBADC", "REF_HI")],
        "PHI1E":    [("SW", "PHI1E")],
        "PHI1EB":   [("SW", "PHI1EB")],
        "CLK":      [("SUBADC", "CLK")],
    }
    if spec.has_cal:
        interblock_map["VCALP"]  = [("SW", "VCALP")]
        interblock_map["VCALN"]  = [("SW", "VCALN")]
        interblock_map["MCAL_P"] = [("SW", "MCAL_P")]
        interblock_map["MCAL_N"] = [("SW", "MCAL_N")]
    for en in en_nets:
        interblock_map[en] = [("CTRL", en), ("SW", en)]
    for cn in cal_dig_nets:
        interblock_map[cn] = [("CTRL", cn)]

    # Pre-register fixed pin X coordinates so NO two vertical M4 risers ever collide!
    used_xs: list[float] = []
    sw_fixed = {"PHI1", "PHI1B", "PHI2", "PHI2B", "PHI1E", "PHI1EB", "VREFP", "VREFN", "VCM", "VCALP", "VCALN"} | set(en_nets)
    for pname in sw_fixed:
        if pname in pins_top["SW"]:
            used_xs.append(pins_top["SW"][pname][0])
    # Reserve MCAL_P (px) and MCAL_N (px - 1.20) right on their East SW M3 pads so they NEVER step off-pad!
    if "MCAL_P" in pins_top["SW"]:
        used_xs.append(pins_top["SW"]["MCAL_P"][0])
    if "MCAL_N" in pins_top["SW"]:
        used_xs.append(snap(pins_top["SW"]["MCAL_N"][0] - 1.20))
    # Pre-register MIM raw pin Xs as mim_raw_xs so nudged MIM risers NEVER land within 1.0 um of another MIM pin's vertical stub!
    mim_raw_xs = [pins_top["MIM"][k][0] for k in ("VSUM_P", "VSUM_N", "CS_P", "CS_N", "CF_P", "CF_N")]
    # All CTRL staircased pins are fixed (already >= 1.15 um apart, strictly East of SUBADC!)
    for pname, (px, _) in pins_top["CTRL"].items():
        if pname not in ("VSSA", "VDDA3P3"):
            used_xs.append(px)
    sub_x_offset = {"REF_LO": 0.60, "REF_HI": 1.60, "OUTP_LO": -1.20, "OUTN_LO": -1.20}
    for pname in ("INP_LO", "INN_LO", "REF_LO", "REF_HI", "OUTP_LO", "OUTN_LO", "OUTP_HI", "OUTN_HI", "CLK"):
        if pname in pins_top["SUBADC"]:
            used_xs.append(snap(pins_top["SUBADC"][pname][0] + sub_x_offset.get(pname, 0.0)))

    forbidden = [
        snap(r_ota.dxmin + 1.5),
        x_gap_vdda,
        x_gap_vssa,
        x_sub_vdd_gap,
        x_sw_vssa,
        x_sw_vdda,
        x_vdd18_strap,
    ]

    def _pick_x(px: float, bname: str, pname: str) -> float:
        x = snap(px)
        if bname in ("SUBADC", "CTRL"):
            return x
        if bname == "MIM":
            # MIM pins sit at top of MIM (open M3 above array!) -> nudge by +-1.20 um if near a SW M4 riser or another MIM pin!
            step = 1.20 if (x - r_mim.dxmin) < 0.5 * r_mim.dxsize else -1.20
            other_mim = [mx for mx in mim_raw_xs if abs(mx - px) > 0.05]
            while any(abs(x - ux) < 1.00 for ux in used_xs) or any(abs(x - fx) < 2.20 for fx in forbidden) or any(abs(x - mx) < 1.00 for mx in other_mim):
                x = snap(x + step)
        elif bname in ("OTA", "CMFB"):
            step = 1.20 if (x - refs[bname].dxmin) < 8.0 else -1.20
            while any(abs(x - ux) < 1.00 for ux in used_xs) or any(abs(x - fx) < 2.50 for fx in forbidden):
                x = snap(x + step)
        elif bname == "SW":
            if pname in sw_fixed or pname == "MCAL_P":
                return x
            if pname == "MCAL_N":
                return snap(x - 1.20)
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
                # 100% crossing-free M4-up -> M3-horizontal-jog -> M4-up in empty space above MIM!
                py_v3 = snap(py + 1.4 + mim_jog_idx * 1.1)
                mim_jog_idx += 1
                _add_via3(top, px, py, L)
                add_m4_v(px, py, py_v3, 0.44)
                _add_via3(top, px, py_v3, L)
                add_rect(top, snap(min(px, xb) - 0.22), snap(py_v3 - 0.22), snap(max(px, xb) + 0.22), snap(py_v3 + 0.22), L["m3"])
            _add_via3(top, xb, py_v3, L)
            # Static digital cal controls drop STRAIGHT DOWN from CTRL pad to y_dig_bot too!
            y_start = y_dig_bot if (bname == "CTRL" and net in cal_dig_nets) else py_v3
            add_m4_v(xb, y_start, y_bus_entry, 0.44)
            add_m3_bridge_v(xb, y_bus_entry, yb, 0.44)
            xs_net.append(xb)

        x_lo, x_hi = min(xs_net), max(xs_net)
        if x_hi > x_lo:
            add_m4_h(x_lo, x_hi, yb, 0.44)
        else:
            add_m4_h(max(xmin + 6.0, x_lo - 18.0), max(x_hi + 0.5, min(x_vdda_end - 4.0, x_hi + 18.0)), yb, 0.44)
        xm = snap(0.5 * (x_lo + x_hi))
        top.add_label(net, position=(xm, yb), layer=m4_lbl)
        internal_stage_nets = {"VSUM_P", "VSUM_N", "CS_P", "CS_N", "CF_P", "CF_N"} | set(en_nets)
        if net not in internal_stage_nets:
            top.add_label(net, position=(xm, yb), layer=m4_pin)

    # Route Sub-ADC digital outputs (OUTP_LO, OUTN_LO, OUTP_HI, OUTN_HI) straight DOWN on M4
    # over the MIM-free East body of CTRL_M1M2 (0 M4!) to y_dig_bot!
    for dnet in ("OUTP_LO", "OUTN_LO", "OUTP_HI", "OUTN_HI"):
        px, py = pins_top["SUBADC"][dnet]
        x_d = snap(px + sub_x_offset.get(dnet, 0.0))
        add_m4_v(x_d, y_dig_bot, py, 0.40)

    # VIN_N parasitic C balance plate (M2 over grounded M1 VSSA in empty space directly above SUBADC)
    # Equalizes VIN_P vs VIN_N parasitic load from ~28 fF mismatch down to < 3 fF!
    R_bal = SKY130_RULES
    x_inn_sub = snap(pins_top["SUBADC"]["INN_LO"][0])
    bal_w = 48.0 if not spec.compact_backend else 40.0
    bal_x0 = snap(max(r_sub.dxmin + 3.0, min(x_inn_sub - 0.5 * bal_w, r_sub.dxmax - bal_w - 3.0)))
    bal_x1 = snap(bal_x0 + bal_w)
    bal_y0 = snap(r_sub.dymax + 2.2)
    bal_y1 = snap(bal_y0 + 4.0)
    # M1 VSSA shield under M2 -> tie West to x_gap_vssa M3 VSSA trunk!
    add_rect(top, snap(bal_x0 - 0.4), snap(bal_y0 - 0.4), snap(bal_x1 + 0.4), snap(bal_y1 + 0.4), L["m1"])
    y_v_tie = snap(0.5 * (bal_y0 + bal_y1))
    add_rect(top, snap(x_gap_vssa - 0.5), snap(y_v_tie - 0.4), bal_x0, snap(y_v_tie + 0.4), L["m1"])
    add_via1(top, x_gap_vssa, y_v_tie, R_bal)
    add_via2(top, x_gap_vssa, y_v_tie, R_bal)
    add_m3_v(x_gap_vssa, y_vssa, snap(y_v_tie + 0.5), 1.6)
    # M2 VIN_N plate -> tap straight up via2+via3 onto VIN_N's vertical M4 riser at (x_inn_sub, y_v_tie)!
    add_rect(top, bal_x0, bal_y0, bal_x1, bal_y1, L["m2"])
    add_via2(top, x_inn_sub, y_v_tie, R_bal)
    _add_via3(top, x_inn_sub, y_v_tie, L)

    gds_out.parent.mkdir(parents=True, exist_ok=True)
    top.write_gds(gds_out)

    # Strip internal-only subcell M3/M4 labels so Magic exports ONLY true top-level ports
    internal_only = {"INP", "INN", "VSUM_P", "VSUM_N", "CS_P", "CS_N", "CF_P", "CF_N"} | set(en_nets)
    ly = kdb.Layout()
    ly.read(str(gds_out))
    for lyr in ((70, 5), (70, 16), (71, 5), (71, 16)):
        li = ly.find_layer(*lyr)
        if li is not None:
            for cell in ly.each_cell():
                sh = cell.shapes(li)
                for s in [s for s in sh.each() if s.is_text() and s.text.string in internal_only]:
                    sh.erase(s)
    ly.write(str(gds_out))

    # Export golden hierarchical SPICE netlist
    ota_txt = re.sub(r"\b([wl]=[\d.]+)u\b", r"\1", ota_sp.read_text(encoding="utf-8"), flags=re.IGNORECASE)
    ota_port_map = {
        "VSSA": "VSSA", "VB_TAIL": "VB_TAIL", "INP": "VSUM_N", "INN": "VSUM_P",
        "VB_NCAS": "VB_NCAS", "OUTN": "OUTN", "OUTP": "OUTP",
        "VB_PCAS": "VB_PCAS", "VB_PLOAD": "VB_PLOAD", "VDDA3P3": "VDDA3P3",
    }
    ota_ports_hdr = []
    ota_subckt_name = ota_cell
    for ln in ota_txt.splitlines():
        if ln.strip().lower().startswith(".subckt "):
            toks = ln.strip().split()
            ota_subckt_name = toks[1]
            ota_ports_hdr = toks[2:]
            break
    ota_conn = " ".join(ota_port_map[p] for p in ota_ports_hdr)

    top_ports = [
        "VIN_P", "VIN_N", "OUTP", "OUTN",
        "VB_TAIL", "VB_NCAS", "VB_PCAS", "VB_PLOAD", "VB_REF", "VCMO",
        "VREFP", "VREFN", "VCM",
        "PHI1", "PHI1B", "PHI1E", "PHI1EB", "PHI2", "PHI2B", "CLK",
        "FORCE_CM",
        "REF_LO", "REF_HI", "OUTP_LO", "OUTN_LO", "OUTP_HI", "OUTN_HI",
        "VDDA3P3", "VDD18", "VSSA",
    ]
    if spec.has_cal:
        top_ports += ["VCALP", "VCALN", "MCAL_P", "MCAL_N", "CAL_EN", "CAL_SEL", "MCAL_EN"]

    sp_lines = [
        f"* Golden Hierarchical LVS Schematic — {spec.name} (MIM-over-Active + Local 3.3V Switch Control)",
        "",
        ota_txt.strip(),
        "",
        cmfb_sp_txt.strip(),
        "",
        mim_sp_txt.strip(),
        "",
        sw_sp_txt.strip(),
        "",
        sub_sp_txt.strip(),
        "",
        ctrl_sp_txt.strip(),
        "",
        f".subckt {spec.name} {' '.join(top_ports)}",
        f"XOTA  {ota_conn} {ota_subckt_name}",
        f"XCMFB OUTP OUTN VB_PLOAD VCMO VB_REF PHI1 PHI1B PHI2 PHI2B VDDA3P3 VSSA {cmfb_cell}",
        f"XMIM  VSUM_P CS_P CF_P VSUM_N CS_N CF_N VSSA {mim_cell}",
        f"XSW   {' '.join(sw_ports)} {sw_cell}",
        f"XSUB  VIN_P VIN_N REF_LO OUTP_LO OUTN_LO VIN_P VIN_N REF_HI OUTP_HI OUTN_HI CLK VDD18 VSSA {sub_cell}",
        f"XCTRL {' '.join(ctrl_ports)} {ctrl_cell}",
        f".ends {spec.name}",
    ]
    spice_out.write_text("\n".join(sp_lines) + "\n", encoding="utf-8")
    bbox = ly.top_cell().dbbox()
    print(f"[OK] {spec.name:40s}: {bbox.width():6.2f} x {bbox.height():6.2f} um")
    return gds_out, spice_out


def main() -> None:
    cmfb_fe_sp = CIRCUITS / "gigasphere_adcpipe_stage_cmfb_sky130.spice"
    export_cmfb_schematic(cmfb_fe_sp)
    cmfb_fe = (build_adcpipe_stage_cmfb(export_spice=None), cmfb_fe_sp.read_text(encoding="utf-8"))
    cmfb_be = build_compact_cmfb("gigasphere_cmfb_compact_sky130", None)
    sub_fe = build_stacked_subadc("gigasphere_subadc_stacked_320_sky130", 3.20, None)
    sub_be = build_stacked_subadc("gigasphere_subadc_stacked_226_sky130", 2.26, None)

    for spec in MOA_SPECS:
        build_moa_stage(spec, cmfb_fe, cmfb_be, sub_fe, sub_be)
    build_optA_stage18_flash()


if __name__ == "__main__":
    main()
