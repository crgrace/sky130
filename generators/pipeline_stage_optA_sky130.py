#!/usr/bin/env python3
"""Option-A 2D-Packed, 0-DRC AND Strict Magic+Netgen LVS-Clean Generator for ALL 7
GigaSphere Pipeline Stage Classes (Stages 1..18) on SkyWater 130nm (`sky130A`),
including local 3.3 V MDAC switch-control & 1.8 V -> 3.3 V level-shifter logic!

2D Stage Floorplan:
  - West Zone:
      * Bottom-West : MIM Array + SC-CMFB side-by-side
      * Top-West    : Telescopic OTA (M1-M3 only -> 0 M4)
  - East Zone:
      * Bottom-East : Folded P-over-N Switch Bank + Stacked 1.5-Bit Sub-ADC
      * Top-East    : 3.3 V MDAC Switch-Control & Level Shifter (`stage_ctrl_3p3`, M1-M3 only -> 0 M4)
                      converting Sub-ADC `OUTP/N_LO/HI` + `PHI2` + `FORCE_CM` (+ cal bits) into all
                      complementary `EN/ENB_*` TGATE enables locally!
  - Top Corridor (facing INSIDE spine):
      * Clean horizontal M4 pin bars for ALL inter-stage & global analog/bias/ref/clock nets
  - Bottom Edge (facing OUTSIDE digital perimeter):
      * `VSSA` rail + Sub-ADC digital output M4 pins (`OUTP/N_LO/HI`, `OUTP/N_{M,Z,P}` on S18)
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
from generators.pipeline_stage_lvs_sky130 import (
    CORE_19_20,
    CORE_9_10,
    CORE_5_6,
    CORE_1_1,
    build_param_diff_mim_array,
)
from generators.compact_subblocks_sky130 import (
    _add_via3,
    _build_comp_slice_param,
    build_compact_cmfb,
    build_folded_switch_bank,
    build_stacked_subadc,
)
from generators.stage_ctrl_3p3_sky130 import build_stage_ctrl_3p3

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
class OptAStageSpec:
    name: str
    prefix: str
    ota_scale: float
    ota_max_nf: int
    ota_fw: float
    mim_core: list[list[str]]
    mim_cw: float
    has_boot: bool
    has_cal: bool
    sw_wn: float
    sw_wp: float
    compact_backend: bool


OPTA_SPECS: list[OptAStageSpec] = [
    OptAStageSpec("gigasphere_optA_stage1_tierA_sky130",    "A1", 1.00,  48, 8.0, CORE_19_20, 3.20, True,  True,  8.0, 16.0, False),
    OptAStageSpec("gigasphere_optA_stage2_tierB_sky130",    "A2", 0.50,  24, 8.0, CORE_19_20, 2.26, False, True,  8.0, 16.0, False),
    OptAStageSpec("gigasphere_optA_stage3_tierB_sky130",    "A3", 0.50,  24, 8.0, CORE_9_10,  2.26, False, True,  8.0, 16.0, False),
    OptAStageSpec("gigasphere_optA_stage4to6_tierC_sky130", "A4", 0.25,  16, 4.0, CORE_5_6,   2.05, False, True,  4.0,  8.0, True),
    OptAStageSpec("gigasphere_optA_stage7to8_tierD_sky130", "A7", 0.125, 16, 4.0, CORE_5_6,   2.05, False, True,  4.0,  8.0, True),
    OptAStageSpec("gigasphere_optA_stage9to17_tierD_sky130","A9", 0.125, 16, 4.0, CORE_1_1,   3.55, False, False, 4.0,  8.0, True),
]


def build_optA_stage(
    spec: OptAStageSpec,
    cmfb_fe: tuple[gf.Component, str],
    cmfb_be: tuple[gf.Component, str],
    sub_fe: tuple[gf.Component, str],
    sub_be: tuple[gf.Component, str],
    ctrl_cal: tuple[gf.Component, str, list[str]],
    ctrl_g2: tuple[gf.Component, str, list[str]],
) -> tuple[Path, Path]:
    """Assemble 2D-packed Option-A MDAC stage with local 3.3V switch-control logic."""
    L = SKY130_RULES["layers"]
    m4_layer, m4_pin, m4_lbl = (71, 20), (71, 16), (71, 5)

    gds_out = SCRATCH / f"{spec.name}.gds"
    spice_out = CIRCUITS / f"{spec.name}.spice"
    ota_sp = SCRATCH / f"{spec.name}_ota.spice"

    ota_cell = f"{spec.name}_ota"
    mim_cell = f"{spec.name}_mim"
    sw_cell = f"{spec.name}_sw"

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
    mim, mim_sp_txt = build_param_diff_mim_array(mim_cell, spec.mim_core, spec.mim_cw)
    sw, sw_sp_txt, sw_ports = build_folded_switch_bank(sw_cell, spec.has_boot, spec.has_cal, spec.sw_wn, spec.sw_wp)
    subadc, sub_sp_txt = sub_be if spec.compact_backend else sub_fe
    sub_cell = "gigasphere_subadc_stacked_226_sky130" if spec.compact_backend else "gigasphere_subadc_stacked_320_sky130"
    ctrl, ctrl_sp_txt, ctrl_ports = ctrl_cal if spec.has_cal else ctrl_g2
    ctrl_cell = "gigasphere_stage_ctrl_cal_sky130" if spec.has_cal else "gigasphere_stage_ctrl_g2_sky130"

    top = gf.Component(spec.name)

    def _place(blk: gf.Component, x: float, y: float) -> tuple[gf.ComponentReference, dict[str, tuple[float, float]]]:
        lp = _extract_m3_pins(blk)
        r = top.add_ref(blk)
        dx, dy = snap(x - r.dxmin), snap(y - r.dymin)
        r.dmove((dx, dy))
        return r, {k: (snap(v[0] + dx), snap(v[1] + dy)) for k, v in lp.items()}

    # 2D Placement:
    #   Bottom-West : MIM + CMFB
    #   Top-West    : OTA (M1-M3 only)
    #   Bottom-East : Folded SW + Stacked SUBADC
    #   Top-East    : 3.3V Switch-Control & Level Shifter CTRL (M1-M3 only -> 0 M4!)
    r_mim, p_mim = _place(mim, 0.0, 0.0)
    r_cmfb, p_cmfb = _place(cmfb, snap(r_mim.dxmax + 5.0), 0.0)
    y_ota = snap(max(r_mim.dymax, r_cmfb.dymax) + 4.0)
    r_ota, p_ota = _place(ota, 0.0, y_ota)

    x_west_max = max(r_ota.dxmax, r_cmfb.dxmax)
    r_sw, p_sw = _place(sw, snap(x_west_max + 8.0), 0.0)
    r_sub, p_sub = _place(subadc, snap(r_sw.dxmax + 6.0), 0.0)
    y_ctrl = snap(max(r_sw.dymax, r_sub.dymax) + 4.0)
    r_ctrl, p_ctrl = _place(ctrl, snap(r_sw.dxmin), y_ctrl)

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

    # Power rails: Bottom shared VSSA (+ outer digital pin zone below), Top separated VDDA3P3 & VDD18
    x_west_vssa = snap(blk_xmin - 3.5)
    xmin = snap(x_west_vssa - 1.5)
    xmax = blk_xmax
    y_vssa = snap(blk_ymin - 4.0)
    add_rect(top, xmin, snap(y_vssa - 2.0), xmax, snap(y_vssa + 2.0), L["m3"])
    add_pin_m3(top, "VSSA", snap(0.5 * (xmin + xmax)), y_vssa, w=2.0, h=1.8)

    # Upper M4 routing corridor: ALL internal inter-block nets + ALL global bias/ref/clock pin bars!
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
    y_bus_0 = snap(blk_ymax + 3.2)
    bus_y = {n: snap(y_bus_0 + i * 1.05) for i, n in enumerate(bus_nets)}
    y_top_rail = snap(y_bus_0 + len(bus_nets) * 1.05 + 4.0)

    # VDDA3P3 covers OTA..CTRL (stops cleanly before SUBADC's right-side VDD18 vertical strap!)
    x_vdd18_strap = snap(max(r_sub.dxmax, r_ctrl.dxmax) + 1.5)
    x_vdda_end = snap(x_vdd18_strap - 4.0)
    x_vdd18_start = snap(x_vdd18_strap - 2.0)
    add_rect(top, xmin, snap(y_top_rail - 2.0), x_vdda_end, snap(y_top_rail + 2.0), L["m3"])
    add_pin_m3(top, "VDDA3P3", snap(0.5 * (xmin + x_vdda_end)), y_top_rail, w=2.0, h=1.8)
    add_rect(top, x_vdd18_start, snap(y_top_rail - 1.5), snap(x_vdd18_strap + 2.0), snap(y_top_rail + 1.5), L["m3"])
    add_pin_m3(top, "VDD18", x_vdd18_strap, y_top_rail, w=2.0, h=1.8)
    # Connect SUBADC top VDD18 rail horizontally East to x_vdd18_strap
    add_rect(top, snap(r_sub.dxmax - 2.0), snap(r_sub.dymax - 2.5), snap(x_vdd18_strap + 1.0), snap(r_sub.dymax - 0.5), L["m3"])

    # Strap VSSA rails down to bottom VSSA rail (pure M3, 0 crossings!)
    for bname in ("CMFB", "SW", "SUBADC"):
        br = refs[bname]
        add_m3_v(snap(br.dxmin + 2.0), y_vssa, snap(br.dymin + 1.5), 2.0)
        add_m3_v(snap(br.dxmax - 2.0), y_vssa, snap(br.dymin + 1.5), 2.0)
    for mx in (snap(r_mim.dxmin + 0.35), snap(r_mim.dxmax - 0.35)):
        ym = snap(r_mim.dymin + 0.35)
        _add_via3(top, mx, ym, L)
        add_m3_v(mx, y_vssa, ym, 1.5)
    # OTA bottom VSSA -> West trunk
    y_ota_vssa = snap(r_ota.dymin + 1.5)
    add_rect(top, x_west_vssa, snap(y_ota_vssa - 1.0), snap(r_ota.dxmin + 2.0), snap(y_ota_vssa + 1.0), L["m3"])
    add_m3_v(x_west_vssa, y_vssa, y_ota_vssa, 2.0)
    # CTRL bottom VSSA -> gap West of SW (x_gap_vssa = x_west_max + 5.5) down to y_vssa!
    x_gap_vssa = snap(x_west_max + 5.5)
    y_ctrl_vssa = snap(r_ctrl.dymin + 1.5)
    add_rect(top, snap(x_gap_vssa - 1.0), snap(y_ctrl_vssa - 1.0), snap(r_ctrl.dxmin + 2.0), snap(y_ctrl_vssa + 1.0), L["m3"])
    add_m3_v(x_gap_vssa, y_vssa, y_ctrl_vssa, 2.0)

    # Strap VDDA3P3 (OTA, CMFB, SW, CTRL) & VDD18 (SUBADC) up to top rails (pure M3, 0 crossings!)
    add_m3_v(snap(r_ota.dxmin + 1.5), snap(r_ota.dymax - 1.5), y_top_rail, 2.0)
    x_gap_vdda = snap(x_west_max + 2.5)
    y_cmfb_vdda = snap(r_cmfb.dymax - 1.5)
    add_rect(top, snap(r_cmfb.dxmax - 2.0), snap(y_cmfb_vdda - 1.0), snap(x_gap_vdda + 1.0), snap(y_cmfb_vdda + 1.0), L["m3"])
    add_m3_v(x_gap_vdda, y_cmfb_vdda, y_top_rail, 2.0)
    # SW top VDDA3P3 -> jump straight UP on M4 at r_sw.dxmin + 1.5 to CTRL top VDDA3P3 (CTRL has 0 M4!) -> y_top_rail!
    x_sw_vdda = snap(r_sw.dxmin + 0.8)
    y_sw_vdda = snap(r_sw.dymax - 1.5)
    y_ctrl_vdda = snap(r_ctrl.dymax - 1.5)
    _add_via3(top, x_sw_vdda, y_sw_vdda, L)
    _add_via3(top, x_sw_vdda, y_ctrl_vdda, L)
    add_m4_v(x_sw_vdda, y_sw_vdda, y_ctrl_vdda, 1.2)
    add_m3_v(x_sw_vdda, y_ctrl_vdda, y_top_rail, 1.6)

    # Inter-block signal routing map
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
        # Sub-ADC -> CTRL (1.8V -> 3.3V level shifters)
        "OUTP_LO":  [("SUBADC", "OUTP_LO"), ("CTRL", "OUTP_LO")],
        "OUTN_LO":  [("SUBADC", "OUTN_LO"), ("CTRL", "OUTN_LO")],
        "OUTP_HI":  [("SUBADC", "OUTP_HI"), ("CTRL", "OUTP_HI")],
        "OUTN_HI":  [("SUBADC", "OUTN_HI"), ("CTRL", "OUTN_HI")],
        # Global bias / ref / clock pin bars in upper M4 corridor (for 18-stage spine hookup!)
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
    # Local 3.3V switch enables: CTRL -> SW (completely internal to stage!)
    for en in en_nets:
        interblock_map[en] = [("CTRL", en), ("SW", en)]
    # Static digital calibration controls: CTRL -> empty SW<->SUBADC gap -> bottom OUTSIDE digital edge!
    for cn in cal_dig_nets:
        interblock_map[cn] = [("CTRL", cn)]

    used_xs: list[float] = []
    for pname in ("VSUM_P", "VSUM_N", "CS_P", "CS_N", "CF_P", "CF_N"):
        used_xs.append(pins_top["MIM"][pname][0])
    # Pre-register SW West-stitch shared pins (PHI1/1B/2/2B, PHI1E/B, VREFP/N, VCM, VCALP/N, EN_*)
    sw_fixed = {"PHI1", "PHI1B", "PHI2", "PHI2B", "PHI1E", "PHI1EB", "VREFP", "VREFN", "VCM", "VCALP", "VCALN"} | set(en_nets)
    for pname in sw_fixed:
        if pname in pins_top["SW"]:
            used_xs.append(pins_top["SW"][pname][0])
    sub_x_offset = {"REF_LO": 0.60, "REF_HI": 1.60, "OUTP_LO": -1.20, "OUTN_LO": -1.20}
    # Pre-register empty SW<->SUBADC gap columns used for static cal control drops to bottom OUTSIDE edge
    cal_gap_x = {cn: snap(r_sw.dxmax + 1.2 + idx * 1.15) for idx, cn in enumerate(cal_dig_nets)}
    for gx in cal_gap_x.values():
        used_xs.append(gx)
    # Pre-register SUBADC fixed pins (WITH their exact sub_x_offset!) so CTRL/SW risers never collide!
    for pname in ("INP_LO", "INN_LO", "REF_LO", "REF_HI", "OUTP_LO", "OUTN_LO", "OUTP_HI", "OUTN_HI", "CLK"):
        if pname in pins_top["SUBADC"]:
            used_xs.append(snap(pins_top["SUBADC"][pname][0] + sub_x_offset.get(pname, 0.0)))

    forbidden = [
        snap(r_ota.dxmin + 1.5),
        x_gap_vdda,
        x_gap_vssa,
        x_sw_vdda,
        x_vdd18_strap,
    ]
    # Note: SUBADC VDD18 vertical M3 strap at x_vdd18_strap
    add_m3_v(x_vdd18_strap, snap(r_sub.dymax - 1.5), y_top_rail, 2.0)

    def _pick_x(px: float, bname: str, pname: str) -> float:
        x = snap(px)
        if bname == "SUBADC":
            return x
        if bname in ("OTA", "CMFB", "CTRL"):
            thresh = 35.0 if bname == "CTRL" else 8.0
            step = 1.20 if (x - refs[bname].dxmin) < thresh else -1.20
            while any(abs(x - ux) < 1.00 for ux in used_xs) or any(abs(x - fx) < 2.50 for fx in forbidden):
                x = snap(x + step)
        elif bname == "SW":
            if pname in sw_fixed:
                return x
            while any(abs(x - ux) < 1.05 for ux in used_xs) or any(abs(x - fx) < 2.50 for fx in forbidden):
                x = snap(x - 1.20)
        used_xs.append(x)
        return x

    # Special clean X offsets for stacked SUBADC LO vs HI distinct-net pins (so LO M4 riser NEVER touches HI M4 riser!):
    #   REF_LO  : px - 0.55 (on REF M3 bar [x_b0-0.3 .. x_b0+1.2], pin at x_b0+0.50 -> x_b0-0.05!)
    #   REF_HI  : px + 0.45 (x_b0+0.95 -> 1.00 um clear of REF_LO!)
    #   OUTP_LO : px - 1.20 (on long OUTP M3 bar) | OUTP_HI : px
    #   OUTN_LO : px - 1.20 (on long OUTN M3 bar) | OUTN_HI : px
    sub_x_offset = {"REF_LO": 0.60, "REF_HI": 1.60, "OUTP_LO": -1.20, "OUTN_LO": -1.20}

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
            if bname in ("OTA", "CTRL") and xb != px:
                add_rect(top, snap(min(px, xb) - 0.22), snap(py - 0.22), snap(max(px, xb) + 0.22), snap(py + 0.22), L["m3"])
            _add_via3(top, xb, py, L)
            add_m4_v(xb, py, y_bus_entry, 0.44)
            add_m3_bridge_v(xb, y_bus_entry, yb, 0.44)
            xs_net.append(xb)
        x_lo, x_hi = min(xs_net), max(xs_net)
        if net in cal_gap_x:
            gx = cal_gap_x[net]
            add_m4_h(min(x_lo, gx), max(x_hi, gx), yb, 0.40)
            add_m3_bridge_v(gx, y_bus_entry, yb, 0.40)
            add_m4_v(gx, snap(y_vssa - 3.0), y_bus_entry, 0.40)
            top.add_label(f"{net}_BOT", position=(gx, snap(y_vssa - 3.0)), layer=m4_lbl)
        elif x_hi > x_lo:
            add_m4_h(x_lo, x_hi, yb, 0.44)
        else:
            add_m4_h(max(xmin + 6.0, x_lo - 18.0), min(x_vdda_end - 4.0, x_hi + 18.0), yb, 0.44)
        xm = snap(0.5 * (x_lo + x_hi))
        top.add_label(net, position=(xm, yb), layer=m4_lbl)
        internal_stage_nets = {"VSUM_P", "VSUM_N", "CS_P", "CS_N", "CF_P", "CF_N"} | set(en_nets)
        if net not in internal_stage_nets:
            top.add_label(net, position=(xm, yb), layer=m4_pin)

    # Also route Sub-ADC digital outputs (OUTP_LO, OUTN_LO, OUTP_HI, OUTN_HI) DOWN to bottom OUTSIDE edge
    # on M4 (passing right over bottom VSSA M3 rail cleanly with ZERO crossings!) so Option 2 can bus all
    # 74 digital bits strictly along the OUTSIDE perimeter!
    y_dig_bot = snap(y_vssa - 3.0)
    for idx_d, dnet in enumerate(("OUTP_LO", "OUTN_LO", "OUTP_HI", "OUTN_HI")):
        px, py = pins_top["SUBADC"][dnet]
        x_d = snap(px + sub_x_offset.get(dnet, 0.0))
        add_m4_v(x_d, y_dig_bot, py, 0.40)
        top.add_label(f"{dnet}_EXT", position=(x_d, y_dig_bot), layer=m4_lbl)

    # VIN_N parasitic C balance plate (M2 over grounded M1 VSSA in empty space directly above SUBADC)
    # Equalizes VIN_P vs VIN_N parasitic load from ~28 fF mismatch down to < 3 fF!
    R_bal = SKY130_RULES
    x_inn_sub = snap(pins_top["SUBADC"]["INN_LO"][0])
    bal_w = 48.0 if not spec.compact_backend else 40.0
    bal_x0 = snap(max(r_sub.dxmin + 3.0, min(x_inn_sub - 0.5 * bal_w, r_sub.dxmax - bal_w - 3.0)))
    bal_x1 = snap(bal_x0 + bal_w)
    bal_y0 = snap(r_sub.dymax + 2.2)
    bal_y1 = snap(bal_y0 + 4.0)
    # M1 VSSA shield under M2 -> tie West into empty SW<->SUBADC gap (r_sub.dxmin - 1.5, clear of VDD18!) down to y_vssa!
    add_rect(top, snap(bal_x0 - 0.4), snap(bal_y0 - 0.4), snap(bal_x1 + 0.4), snap(bal_y1 + 0.4), L["m1"])
    x_v_tie = snap(r_sub.dxmin - 1.5)
    y_v_tie = snap(0.5 * (bal_y0 + bal_y1))
    add_rect(top, snap(x_v_tie - 0.5), snap(y_v_tie - 0.4), bal_x0, snap(y_v_tie + 0.4), L["m1"])
    add_via1(top, x_v_tie, y_v_tie, R_bal)
    add_via2(top, x_v_tie, y_v_tie, R_bal)
    add_m3_v(x_v_tie, y_vssa, snap(y_v_tie + 0.5), 1.4)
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
                for s in [s for s in sh.each() if s.is_text() and (s.text.string in internal_only or s.text.string.endswith("_EXT") or s.text.string.endswith("_BOT"))]:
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
        f"* Golden Hierarchical LVS Schematic — {spec.name} (Option-A + Local 3.3V Switch Control)",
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


def build_optA_stage18_flash() -> tuple[Path, Path]:
    """Compact 2D-stacked Stage 18 2-Bit Flash with top M4 CLK/REF/VIN pins & bottom digital outputs."""
    name = "gigasphere_optA_stage18_flash_sky130"
    gds_out = SCRATCH / f"{name}.gds"
    spice_out = CIRCUITS / f"{name}.spice"
    R = SKY130_RULES
    L = R["layers"]
    m4_layer, m4_pin, m4_lbl = (71, 20), (71, 16), (71, 5)

    top = gf.Component(name)
    tags = ("M", "Z", "P")
    refs = []
    y_cur = 0.0
    for tag in tags:
        sc, sp = _build_comp_slice_param(tag, capm_w=2.26)
        r = top.add_ref(sc)
        dx, dy = snap(0.0 - r.dxmin), snap(y_cur - r.dymin)
        r.dmove((dx, dy))
        refs.append((tag, r, dx, dy, sp, _extract_m3_pins(sc)))
        y_cur = snap(r.dymax + 4.0)

    xmin, xmax = snap(top.dxmin), snap(top.dxmax)
    x_vssa_w = snap(xmin - 2.2)
    x_vdd18_e = snap(xmax + 2.2)
    y_vssa = snap(top.dymin - 3.5)
    y_clk_top = snap(top.dymax + 2.2)
    y_vin_p = snap(top.dymax + 3.4)
    y_vin_n = snap(top.dymax + 4.6)
    y_ref_m = snap(top.dymax + 5.8)
    y_ref_z = snap(top.dymax + 7.0)
    y_ref_p = snap(top.dymax + 8.2)
    y_vdd18 = snap(top.dymax + 12.0)

    add_rect(top, x_vssa_w - 0.75, snap(y_vssa - 1.5), x_vdd18_e + 0.75, snap(y_vssa + 1.5), L["m3"])
    add_rect(top, x_vssa_w - 0.75, snap(y_vdd18 - 1.5), x_vdd18_e + 0.75, snap(y_vdd18 + 1.5), L["m3"])
    add_rect(top, x_vssa_w - 0.75, y_vssa, x_vssa_w + 0.75, snap(refs[-1][1].dymax), L["m3"])
    add_rect(top, x_vdd18_e - 0.75, snap(refs[0][1].dymin), x_vdd18_e + 0.75, y_vdd18, L["m3"])
    add_pin_m3(top, "VSSA", snap(0.5 * (xmin + xmax)), y_vssa, w=2.0, h=1.8)
    add_pin_m3(top, "VDD18", snap(0.5 * (xmin + xmax)), y_vdd18, w=2.0, h=1.8)

    clk_ys = []
    for tag, r, dx, dy, sp, lpins in refs:
        vx, vy = snap(sp["VSSA_RING"][0] + dx), snap(sp["VSSA_RING"][1] + dy)
        add_rect(top, x_vssa_w, snap(vy - 0.35), snap(vx + 0.35), snap(vy + 0.35), L["m3"])
        xs, ys = snap(sp["VSSA_BUS_X"][0] + dx), snap(sp["VSSA_BUS_X"][1] + dy)
        y_ts = snap(r.dymin - 1.0)
        add_rect(top, snap(xs - 0.20), y_ts, snap(xs + 0.20), ys, L["m2"])
        add_via2(top, xs, y_ts, R)
        add_rect(top, x_vssa_w, snap(y_ts - 0.22), snap(xs + 0.26), snap(y_ts + 0.22), L["m3"])
        xd, yd = snap(sp["VDD18_BUS_X"][0] + dx), snap(sp["VDD18_BUS_X"][1] + dy)
        y_td = snap(r.dymax + 1.0)
        add_rect(top, snap(xd - 0.20), yd, snap(xd + 0.20), y_td, L["m2"])
        add_via2(top, xd, y_td, R)
        add_rect(top, snap(xd - 0.26), snap(y_td - 0.22), x_vdd18_e, snap(y_td + 0.22), L["m3"])
        cx, cy = snap(sp["CLK_BUS_R"][0] + dx), snap(sp["CLK_BUS_R"][1] + dy)
        _add_via3(top, cx, cy, L)
        clk_ys.append((cx, cy))

    # Shared CLK single vertical M4 bar up to y_clk_top horizontal M4 bar (goes WEST, clear of INN on East!)
    x_clk = clk_ys[0][0]
    add_rect(top, snap(x_clk - 0.22), clk_ys[0][1], snap(x_clk + 0.22), y_clk_top, m4_layer)
    add_rect(top, snap(x_clk - 12.0), snap(y_clk_top - 0.22), snap(x_clk + 0.22), snap(y_clk_top + 0.22), m4_layer)
    top.add_label("CLK", position=(snap(x_clk - 6.0), y_clk_top), layer=m4_lbl)
    top.add_label("CLK", position=(snap(x_clk - 6.0), y_clk_top), layer=m4_pin)

    # Shared VIN_P & VIN_N vertical M4 bars up to horizontal M4 pin bars (VIN_N goes EAST, clear of CLK on West!)
    for net, pfx, yb in (("VIN_P", "INP", y_vin_p), ("VIN_N", "INN", y_vin_n)):
        px0 = snap(refs[0][5][f"{pfx}_{tags[0]}"][0] + refs[0][2])
        for tag, _, dx, dy, _, lpins in refs:
            px, py = snap(lpins[f"{pfx}_{tag}"][0] + dx), snap(lpins[f"{pfx}_{tag}"][1] + dy)
            _add_via3(top, px, py, L)
        y_bot = snap(refs[0][5][f"{pfx}_{tags[0]}"][1] + refs[0][3])
        add_rect(top, snap(px0 - 0.22), y_bot, snap(px0 + 0.22), yb, m4_layer)
        x_h0, x_h1 = (snap(px0 - 0.22), snap(px0 + 14.0)) if net == "VIN_N" else (snap(px0 - 12.0), snap(px0 + 0.22))
        add_rect(top, x_h0, snap(yb - 0.22), x_h1, snap(yb + 0.22), m4_layer)
        xm = snap(0.5 * (x_h0 + x_h1))
        top.add_label(net, position=(xm, yb), layer=m4_lbl)
        top.add_label(net, position=(xm, yb), layer=m4_pin)

    # Expose REF_M, REF_Z, REF_P as clean horizontal M4 pin bars in top corridor (staggered East of VCMP M4!)
    ref_offsets = {"M": 3.00, "Z": 1.80, "P": 0.60}
    ref_ys = {"M": y_ref_m, "Z": y_ref_z, "P": y_ref_p}
    for tag, _, dx, dy, _, lpins in refs:
        px, py = snap(lpins[f"REF_{tag}"][0] + dx + ref_offsets[tag]), snap(lpins[f"REF_{tag}"][1] + dy)
        yb = ref_ys[tag]
        _add_via3(top, px, py, L)
        add_rect(top, snap(px - 0.20), py, snap(px + 0.20), yb, m4_layer)
        add_rect(top, snap(px - 0.20), snap(yb - 0.20), snap(px + 14.0), snap(yb + 0.20), m4_layer)
        top.add_label(f"REF_{tag}", position=(snap(px + 7.0), yb), layer=m4_lbl)
        top.add_label(f"REF_{tag}", position=(snap(px + 7.0), yb), layer=m4_pin)

    # Expose ALL 6 Flash Digital Outputs (OUTP/N_{M,Z,P}) as vertical M4 stubs on BOTTOM OUTSIDE edge!
    y_dig_bot = snap(y_vssa - 3.0)
    out_offsets = {"M": -2.20, "Z": -1.10, "P": 0.0}
    for tag, _, dx, dy, _, lpins in refs:
        for pfx in ("OUTP", "OUTN"):
            px, py = snap(lpins[f"{pfx}_{tag}"][0] + dx + out_offsets[tag]), snap(lpins[f"{pfx}_{tag}"][1] + dy)
            _add_via3(top, px, py, L)
            add_rect(top, snap(px - 0.20), y_dig_bot, snap(px + 0.20), py, m4_layer)

    gds_out.parent.mkdir(parents=True, exist_ok=True)
    top.write_gds(gds_out)

    internal_in = {f"{p}_{t}" for p in ("INP", "INN") for t in tags}
    ly = kdb.Layout()
    ly.read(str(gds_out))
    for lyr in ((70, 5), (70, 16)):
        li = ly.find_layer(*lyr)
        if li is not None:
            for cell in ly.each_cell():
                sh = cell.shapes(li)
                for s in [s for s in sh.each() if s.is_text() and s.text.string in internal_in]:
                    sh.erase(s)
    ly.write(str(gds_out))

    flash_ports = [
        "VIN_P", "VIN_N", "REF_M", "REF_Z", "REF_P",
        "OUTP_M", "OUTN_M", "OUTP_Z", "OUTN_Z", "OUTP_P", "OUTN_P",
        "CLK", "VDD18", "VSSA",
    ]
    sp_lines = [f".subckt {name} {' '.join(flash_ports)}"]
    for tag in tags:
        for i in range(4):
            sp_lines.append(f"XCsig_{tag}_{i} VCMP_{tag} VIN_P sky130_fd_pr__cap_mim_m3_1 w=2.26 l=2.26")
        sp_lines.append(f"XCref_{tag} VCMP_{tag} REF_{tag} sky130_fd_pr__cap_mim_m3_1 w=2.26 l=2.26")
        for i in range(15):
            sp_lines.append(f"XDum_{tag}_{i} VSSA VSSA sky130_fd_pr__cap_mim_m3_1 w=2.26 l=2.26")
        sp_lines.extend([
            f"XM_tail_{tag} TAIL_{tag} CLK VSSA VSSA sky130_fd_pr__nfet_01v8 w=8 l=0.5",
            f"XM_in1_{tag}  FN_{tag} VCMP_{tag} TAIL_{tag} VSSA sky130_fd_pr__nfet_01v8 w=8 l=0.5",
            f"XM_in2_{tag}  FP_{tag} VIN_N      TAIL_{tag} VSSA sky130_fd_pr__nfet_01v8 w=8 l=0.5",
            f"XM_rst1_{tag} FN_{tag} CLK VDD18 VDD18 sky130_fd_pr__pfet_01v8 w=8 l=0.5",
            f"XM_rst2_{tag} FP_{tag} CLK VDD18 VDD18 sky130_fd_pr__pfet_01v8 w=8 l=0.5",
            f"XM_p1_{tag}   OUTP_S_{tag} FN_{tag}   VDD18 VDD18 sky130_fd_pr__pfet_01v8 w=8 l=0.5",
            f"XM_p2_{tag}   OUTN_S_{tag} FP_{tag}   VDD18 VDD18 sky130_fd_pr__pfet_01v8 w=8 l=0.5",
            f"XM_lp1_{tag}  OUTP_{tag} OUTN_{tag} OUTP_S_{tag} VDD18 sky130_fd_pr__pfet_01v8 w=8 l=0.5",
            f"XM_lp2_{tag}  OUTN_{tag} OUTP_{tag} OUTN_S_{tag} VDD18 sky130_fd_pr__pfet_01v8 w=8 l=0.5",
            f"XM_ln1_{tag}  OUTP_{tag} OUTN_{tag} VSSA  VSSA  sky130_fd_pr__nfet_01v8 w=8 l=0.5",
            f"XM_ln2_{tag}  OUTN_{tag} OUTP_{tag} VSSA  VSSA  sky130_fd_pr__nfet_01v8 w=8 l=0.5",
            f"XM_rst3_{tag} OUTP_{tag} FN_{tag}   VSSA  VSSA  sky130_fd_pr__nfet_01v8 w=8 l=0.5",
            f"XM_rst4_{tag} OUTN_{tag} FP_{tag}   VSSA  VSSA  sky130_fd_pr__nfet_01v8 w=8 l=0.5",
        ])
    sp_lines.append(f".ends {name}")
    spice_out.write_text("\n".join(sp_lines) + "\n", encoding="utf-8")
    bbox = ly.top_cell().dbbox()
    print(f"[OK] {name:40s}: {bbox.width():6.2f} x {bbox.height():6.2f} um")
    return gds_out, spice_out


def main() -> None:
    cmfb_fe_sp = CIRCUITS / "gigasphere_adcpipe_stage_cmfb_sky130.spice"
    export_cmfb_schematic(cmfb_fe_sp)
    cmfb_fe = (build_adcpipe_stage_cmfb(export_spice=None), cmfb_fe_sp.read_text(encoding="utf-8"))
    cmfb_be = build_compact_cmfb("gigasphere_cmfb_compact_sky130", None)
    sub_fe = build_stacked_subadc("gigasphere_subadc_stacked_320_sky130", 3.20, None)
    sub_be = build_stacked_subadc("gigasphere_subadc_stacked_226_sky130", 2.26, None)
    ctrl_cal = build_stage_ctrl_3p3("gigasphere_stage_ctrl_cal_sky130", True, None)
    ctrl_g2 = build_stage_ctrl_3p3("gigasphere_stage_ctrl_g2_sky130", False, None)

    for spec in OPTA_SPECS:
        build_optA_stage(spec, cmfb_fe, cmfb_be, sub_fe, sub_be, ctrl_cal, ctrl_g2)
    build_optA_stage18_flash()


if __name__ == "__main__":
    main()
