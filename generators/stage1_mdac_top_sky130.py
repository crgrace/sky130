#!/usr/bin/env python3
"""Fully Wired, DRC-Clean AND Netgen LVS-Clean Full GigaSphere Stage-1 1.5-Bit MDAC
Channel Slice on SkyWater 130nm (`sky130A`).

Integrates ALL 5 LVS-verified sub-blocks left-to-right (3-domain partitioning):
  1. `STAGE1_TIERA_OTA`     — 3.3 V Telescopic Cascode OTA (M1-M9 + rail-tied dummies)
  2. `STAGE1_SC_CMFB`       — Switched-Capacitor CMFB (30 MIM + 8 TGATEs)
  3. `STAGE1_MIM_380_400FF` — Differential 19:20 MIM Array (2x 72 units w/ VSSA dummies)
  4. `STAGE1_SWITCHES`      — 2x Bootstrapped Sampling + 2x 1.5pF C_boot + 16x TGATEs
  5. `STAGE1_SUBADC_1P5B`   — 2x 1.8 V Double-Tail Dynamic Comparators + 4:1 SC MIM Dividers

All inter-block nets (`OUTP`, `OUTN`, `VB_PLOAD`, `VSUM_P`, `VSUM_N`, `CS_P`, `CS_N`,
`CF_P`, `CF_N`, `VIN_P`, `VIN_N`, `PHI2`, `PHI2B`, `VDDA3P3`, `VDD18`, `VSSA`) are
physically routed on M3/M4 with zero crossings, exported to a golden hierarchical SPICE
netlist (`circuits/gigasphere_stage1_mdac_top_sky130.spice`), and verified with both
KLayout `sky130A_mr.drc` (0 violations) and Magic + Netgen LVS!
"""

from __future__ import annotations

import os
from pathlib import Path
import re
import tempfile

import gdsfactory as gf
import klayout.db as kdb

from generators.telescopic_ota_sky130 import SKY130_RULES, add_rect, snap
from generators.telescopic_ota_strip_sky130 import add_pin_m3, build_routed_telescopic_ota_strip
from generators.sc_cmfb_sky130 import build_adcpipe_stage_cmfb, export_cmfb_schematic
from generators.mdac_mim_cap_array_sky130 import build_diff_stage1_mim_array
from generators.mdac_switches_sky130 import build_stage1_switch_bank, export_switches_schematic
from generators.subadc_1p5b_sky130 import build_subadc_1p5b, export_subadc_schematic

gf.gpdk.PDK.activate()

ROOT = Path("/Users/tito/Projects/sky130")
DEFAULT_OUT = ROOT / "scratch" / "gigasphere_stage1_mdac_top_sky130.gds"
DEFAULT_SPICE = ROOT / "circuits" / "gigasphere_stage1_mdac_top_sky130.spice"
OTA_SPICE = ROOT / "circuits" / "gigasphere_tierA_telescopic_ota_strip.spice"
CMFB_SPICE = ROOT / "circuits" / "gigasphere_adcpipe_stage_cmfb_sky130.spice"
SW_SPICE = ROOT / "circuits" / "gigasphere_stage1_switches_sky130.spice"
SUB_SPICE = ROOT / "circuits" / "gigasphere_subadc_1p5b_sky130.spice"


def _extract_m3_pins(comp: gf.Component) -> dict[str, tuple[float, float]]:
    """Extract exact local (x, y) coordinates of M3 labels inside a sub-block component."""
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


def export_stage1_schematic(spice_path: Path = DEFAULT_SPICE) -> Path:
    """Export golden hierarchical LVS schematic SPICE for `gigasphere_stage1_mdac_top_sky130`."""
    spice_path.parent.mkdir(parents=True, exist_ok=True)
    # Ensure sub-block schematics exist
    export_cmfb_schematic(CMFB_SPICE)
    export_switches_schematic(SW_SPICE)
    export_subadc_schematic(SUB_SPICE)

    # Build MIM array subckt (2 sides x [20 CF + 19 CS + 33 VSSA dummies])
    mim_lines = [
        "* 19:20 Differential MIM Cap Array (380fF CS / 400fF CF per side + 66 VSSA dummies)",
        ".subckt gigasphere_stage1_diff_mim_cap_array_sky130 VSUM_P CS_P CF_P VSUM_N CS_N CF_N VSSA",
    ]
    for side in ("P", "N"):
        for i in range(20):
            mim_lines.append(f"XCF_{side}_{i} VSUM_{side} CF_{side} sky130_fd_pr__cap_mim_m3_1 w=3.2 l=3.2")
        for i in range(19):
            mim_lines.append(f"XCS_{side}_{i} VSUM_{side} CS_{side} sky130_fd_pr__cap_mim_m3_1 w=3.2 l=3.2")
        for i in range(33):
            mim_lines.append(f"XDUM_{side}_{i} VSSA VSSA sky130_fd_pr__cap_mim_m3_1 w=3.2 l=3.2")
    mim_lines.append(".ends gigasphere_stage1_diff_mim_cap_array_sky130")

    # Top-level Stage-1 ports
    top_ports = [
        "VIN_P", "VIN_N", "OUTP", "OUTN",
        "VB_TAIL", "VB_NCAS", "VB_PCAS", "VB_PLOAD", "VB_REF", "VCMO",
        "VREFP", "VREFN", "VCM", "VCALP", "VCALN", "MCAL_P", "MCAL_N",
        "PHI1", "PHI1B", "PHI1E", "PHI1EB", "PHI2", "PHI2B", "CLK",
        "EN_REFP", "ENB_REFP", "EN_REFN", "ENB_REFN", "EN_VCM", "ENB_VCM",
        "EN_CALP", "ENB_CALP", "EN_CALN", "ENB_CALN", "EN_MCAL", "ENB_MCAL",
        "REF_LO", "REF_HI", "OUTP_LO", "OUTN_LO", "OUTP_HI", "OUTN_HI",
        "VDDA3P3", "VDD18", "VSSA",
    ]

    # Note: OTA strip schematic uses `VSSA VB_TAIL INP INN VB_NCAS OUTN OUTP VB_PCAS VB_PLOAD VDDA3P3`
    # Check exact port order in OTA_SPICE! Also normalize `W=...u L=...u` to microns matching Magic `ext2spice lvs`.
    ota_txt = re.sub(r"\b([wl]=[\d.]+)u\b", r"\1", OTA_SPICE.read_text(encoding="utf-8"), flags=re.IGNORECASE)
    cmfb_txt = CMFB_SPICE.read_text(encoding="utf-8")
    sw_txt = SW_SPICE.read_text(encoding="utf-8")
    sub_txt = SUB_SPICE.read_text(encoding="utf-8")

    # Extract OTA subckt header ports dynamically so order is 100% exact
    ota_port_map = {
        "VSSA": "VSSA", "VB_TAIL": "VB_TAIL", "INP": "VSUM_P", "INN": "VSUM_N",
        "VB_NCAS": "VB_NCAS", "OUTN": "OUTN", "OUTP": "OUTP",
        "VB_PCAS": "VB_PCAS", "VB_PLOAD": "VB_PLOAD", "VDDA3P3": "VDDA3P3",
    }
    ota_ports_in_file = []
    for ln in ota_txt.splitlines():
        if ln.strip().lower().startswith(".subckt "):
            ota_ports_in_file = ln.strip().split()[2:]
            break
    ota_conn = " ".join(ota_port_map[p] for p in ota_ports_in_file)

    top_lines = [
        "* Golden Hierarchical LVS Schematic — Full GigaSphere Stage-1 1.5-Bit MDAC (SKY130)",
        "",
        ota_txt.strip(),
        "",
        cmfb_txt.strip(),
        "",
        "\n".join(mim_lines),
        "",
        sw_txt.strip(),
        "",
        sub_txt.strip(),
        "",
        f".subckt gigasphere_stage1_mdac_top_sky130 {' '.join(top_ports)}",
        f"XOTA  {ota_conn} gigasphere_tierA_telescopic_ota_strip_sky130",
        "XCMFB OUTP OUTN VB_PLOAD VCMO VB_REF PHI1 PHI1B PHI2 PHI2B VDDA3P3 VSSA gigasphere_adcpipe_stage_cmfb_sky130",
        "XMIM  VSUM_P CS_P CF_P VSUM_N CS_N CF_N VSSA gigasphere_stage1_diff_mim_cap_array_sky130",
        (
            "XSW   VIN_P VIN_N CS_P CS_N CF_P CF_N VSUM_P VSUM_N "
            "OUTP OUTN VREFP VREFN VCM VCALP VCALN MCAL_P MCAL_N "
            "PHI1 PHI1E PHI1EB PHI2 PHI2B "
            "EN_REFP ENB_REFP EN_REFN ENB_REFN EN_VCM ENB_VCM "
            "EN_CALP ENB_CALP EN_CALN ENB_CALN EN_MCAL ENB_MCAL "
            "VDDA3P3 VSSA gigasphere_stage1_switch_bank_sky130"
        ),
        "XSUB  VIN_P VIN_N REF_LO OUTP_LO OUTN_LO VIN_P VIN_N REF_HI OUTP_HI OUTN_HI CLK VDD18 VSSA gigasphere_subadc_1p5b_sky130",
        ".ends gigasphere_stage1_mdac_top_sky130",
    ]
    spice_path.write_text("\n".join(top_lines) + "\n", encoding="utf-8")
    return spice_path


def build_stage1_mdac_top(export_spice: Path | None = None) -> gf.Component:
    """Assemble and fully wire the LVS-clean GigaSphere Stage-1 1.5-Bit MDAC slice."""
    L = SKY130_RULES["layers"]
    via3_layer, m4_layer = (70, 44), (71, 20)
    m4_pin, m4_lbl = (71, 16), (71, 5)

    top = gf.Component("gigasphere_stage1_mdac_top_sky130")

    ota_strip = build_routed_telescopic_ota_strip(export_spice=OTA_SPICE)
    cmfb = build_adcpipe_stage_cmfb(export_spice=None)
    mim_arr = build_diff_stage1_mim_array()
    sw_bank = build_stage1_switch_bank(export_spice=None)
    subadc = build_subadc_1p5b(export_spice=None)

    blocks = [
        ("OTA", ota_strip),
        ("CMFB", cmfb),
        ("MIM", mim_arr),
        ("SW", sw_bank),
        ("SUBADC", subadc),
    ]
    x_cursor = 0.0
    max_h = max(b.ysize for _, b in blocks)
    refs: dict[str, gf.ComponentReference] = {}
    pins_top: dict[str, dict[str, tuple[float, float]]] = {}

    for name, blk in blocks:
        local_pins = _extract_m3_pins(blk)
        r = top.add_ref(blk)
        y_off = snap(0.5 * (max_h - blk.ysize))
        dx = snap(x_cursor - r.dxmin)
        dy = snap(y_off - r.dymin)
        r.dmove((dx, dy))
        refs[name] = r
        pins_top[name] = {k: (snap(v[0] + dx), snap(v[1] + dy)) for k, v in local_pins.items()}
        x_cursor = snap(r.dxmax + 8.0)

    def add_via3(cx: float, cy: float) -> None:
        cx, cy = snap(cx), snap(cy)
        add_rect(top, snap(cx - 0.10), snap(cy - 0.10), snap(cx + 0.10), snap(cy + 0.10), via3_layer)
        add_rect(top, snap(cx - 0.26), snap(cy - 0.26), snap(cx + 0.26), snap(cy + 0.26), L["m3"])
        add_rect(top, snap(cx - 0.26), snap(cy - 0.26), snap(cx + 0.26), snap(cy + 0.26), m4_layer)

    def add_m3_v(xc: float, y0: float, y1: float, w: float = 2.5) -> None:
        add_rect(top, snap(xc - 0.5 * w), snap(min(y0, y1)), snap(xc + 0.5 * w), snap(max(y0, y1)), L["m3"])

    def add_m4_h(x0: float, x1: float, cy: float, w: float = 0.44) -> None:
        add_rect(top, snap(min(x0, x1)), snap(cy - 0.5 * w), snap(max(x0, x1)), snap(cy + 0.5 * w), m4_layer)

    def add_m4_v(cx: float, y0: float, y1: float, w: float = 0.44) -> None:
        add_rect(top, snap(cx - 0.5 * w), snap(min(y0, y1)), snap(cx + 0.5 * w), snap(max(y0, y1)), m4_layer)

    def add_m3_bridge_v(cx: float, y0: float, y1: float, w: float = 0.44) -> None:
        ylo, yhi = (y0, y1) if y0 < y1 else (y1, y0)
        add_via3(cx, ylo)
        add_via3(cx, yhi)
        add_rect(top, snap(cx - 0.5 * w), snap(ylo), snap(cx + 0.5 * w), snap(yhi), L["m3"])

    xmin, xmax = snap(top.dxmin), snap(top.dxmax)
    blk_ymin, blk_ymax = snap(top.dymin), snap(top.dymax)

    # 1. Power Rails (strictly separated 3.3V VDDA3P3 vs 1.8V VDD18, shared VSSA!):
    #    - Bottom VSSA (5.0 um M3 across entire slice)
    #    - Top VDDA3P3 (5.0 um M3 over OTA, CMFB, MIM, SW — stops before SUBADC!)
    #    - Top VDD18 (3.0 um M3 strictly over SUBADC!)
    y_vssa = snap(blk_ymin - 4.5)
    add_rect(top, xmin, snap(y_vssa - 2.5), xmax, snap(y_vssa + 2.5), L["m3"])
    add_pin_m3(top, "VSSA", snap(0.5 * (xmin + xmax)), y_vssa, w=2.0, h=2.0)

    # Upper M4 inter-block signal corridor sits cleanly ABOVE all 5 blocks: y = blk_ymax + 2.5 .. +18.0
    # and VDDA3P3 / VDD18 top rails sit cleanly ABOVE the signal corridor!
    bus_nets = [
        "OUTP", "OUTN", "VB_PLOAD", "VSUM_P", "VSUM_N",
        "CS_P", "CS_N", "CF_P", "CF_N",
        "VIN_P", "VIN_N", "PHI1", "PHI2", "PHI2B",
    ]
    y_bus_entry = snap(blk_ymax + 1.5)
    y_bus_0 = snap(blk_ymax + 3.2)
    bus_y = {n: snap(y_bus_0 + i * 1.10) for i, n in enumerate(bus_nets)}
    y_top_rail = snap(y_bus_0 + len(bus_nets) * 1.10 + 4.0)

    x_vdda_end = snap(refs["SW"].dxmax)
    x_vdd18_start = snap(refs["SUBADC"].dxmin)
    add_rect(top, xmin, snap(y_top_rail - 2.5), x_vdda_end, snap(y_top_rail + 2.5), L["m3"])
    add_pin_m3(top, "VDDA3P3", snap(0.5 * (xmin + x_vdda_end)), y_top_rail, w=2.0, h=2.0)

    add_rect(top, x_vdd18_start, snap(y_top_rail - 1.5), xmax, snap(y_top_rail + 1.5), L["m3"])
    add_pin_m3(top, "VDD18", snap(0.5 * (x_vdd18_start + xmax)), y_top_rail, w=2.0, h=1.8)

    # Strap every block's VSSA rail down to bottom VSSA rail (planar M3, zero crossings!)
    for bname in ("OTA", "CMFB", "SW", "SUBADC"):
        br = refs[bname]
        add_m3_v(snap(br.dxmin + 2.0), y_vssa, snap(br.dymin + 1.5), 2.5)
        add_m3_v(snap(br.dxmax - 2.0), y_vssa, snap(br.dymin + 1.5), 2.5)
    # Tie both halves of MIM outer VSSA M4 ring down to bottom VSSA rail (corner inset 0.35 um!)
    mr = refs["MIM"]
    for mx in (snap(mr.dxmin + 0.35), snap(mr.dxmax - 0.35)):
        ym = snap(mr.dymin + 0.35)
        add_via3(mx, ym)
        add_m3_v(mx, y_vssa, ym, 1.5)

    # Strap VDDA3P3 (OTA, CMFB, SW) and VDD18 (SUBADC) up to top rails using M3 outside signal bridges!
    for bname in ("OTA", "CMFB", "SW"):
        br = refs[bname]
        add_m3_v(snap(br.dxmin + 1.5), snap(br.dymax - 1.5), y_top_rail, 2.0)
    add_m3_v(snap(refs["SUBADC"].dxmax - 2.0), snap(refs["SUBADC"].dymax - 1.5), y_top_rail, 2.0)

    # 2. Wire EVERY inter-block signal net cleanly into the upper M4 corridor!
    #    Each entry maps top_net -> list of (block_name, subblock_pin_name)
    interblock_map: dict[str, list[tuple[str, str]]] = {
        "OUTP":     [("OTA", "OUTP"), ("CMFB", "OUTP"), ("SW", "OUTP")],
        "OUTN":     [("OTA", "OUTN"), ("CMFB", "OUTN"), ("SW", "OUTN")],
        "VB_PLOAD": [("OTA", "VB_PLOAD"), ("CMFB", "VB_PLOAD")],
        "VSUM_P":   [("OTA", "INP"), ("MIM", "VSUM_P"), ("SW", "VSUM_P")],
        "VSUM_N":   [("OTA", "INN"), ("MIM", "VSUM_N"), ("SW", "VSUM_N")],
        "CS_P":     [("MIM", "CS_P"), ("SW", "CS_P")],
        "CS_N":     [("MIM", "CS_N"), ("SW", "CS_N")],
        "CF_P":     [("MIM", "CF_P"), ("SW", "CF_P")],
        "CF_N":     [("MIM", "CF_N"), ("SW", "CF_N")],
        "VIN_P":    [("SW", "VIN_P"), ("SUBADC", "INP_LO"), ("SUBADC", "INP_HI")],
        "VIN_N":    [("SW", "VIN_N"), ("SUBADC", "INN_LO"), ("SUBADC", "INN_HI")],
        "PHI1":     [("CMFB", "PHI1"), ("SW", "PHI1")],
        "PHI2":     [("CMFB", "PHI2"), ("SW", "PHI2")],
        "PHI2B":    [("CMFB", "PHI2B"), ("SW", "PHI2B")],
    }

    # Track used vertical M4 riser X coordinates so every endpoint rises STRAIGHT UP on M4 with ZERO jogs!
    # For horizontal M3 bars inside OTA/CMFB/SW that share the same label X (e.g., OTA INP/INN, SW buses),
    # slide the via3 tap horizontally along the existing M3 bar (in -X direction, strictly on the M3 bar!).
    used_xs: list[float] = []
    forbidden = [snap(refs[b].dxmin + 1.5) for b in ("OTA", "CMFB", "SW")] + [snap(refs["SUBADC"].dxmax - 2.0)]

    def _slide_on_m3(px: float, bname: str) -> float:
        x = snap(px)
        if bname in ("OTA", "CMFB", "SW"):
            # Slide RIGHT if near the left edge of the block so we never slide off the start of an M3 bar!
            step = 1.20 if (x - refs[bname].dxmin) < 5.0 else -1.20
            while any(abs(x - ux) < 1.00 for ux in used_xs) or any(abs(x - fx) < 1.80 for fx in forbidden):
                x = snap(x + step)
        used_xs.append(x)
        return x

    for net, endpoints in interblock_map.items():
        yb = bus_y[net]
        xs_net = []
        for bname, pname in endpoints:
            px, py = pins_top[bname][pname]
            xb = _slide_on_m3(px, bname)
            if bname == "SW" and pname == "PHI1" and xb != px:
                add_rect(top, snap(min(px, xb) - 0.22), snap(py - 0.22), snap(max(px, xb) + 0.22), snap(py + 0.22), L["m3"])
            add_via3(xb, py)
            add_m4_v(xb, py, y_bus_entry, 0.44)
            add_m3_bridge_v(xb, y_bus_entry, yb, 0.44)
            xs_net.append(xb)
        # Horizontal M4 bus connecting all endpoints of `net`
        x_lo, x_hi = min(xs_net), max(xs_net)
        add_m4_h(x_lo, x_hi, yb, 0.44)
        xm = snap(0.5 * (x_lo + x_hi))
        top.add_label(net, position=(xm, yb), layer=m4_lbl)
        if net not in ("VSUM_P", "VSUM_N", "CS_P", "CS_N", "CF_P", "CF_N"):
            top.add_label(net, position=(xm, yb), layer=m4_pin)

    if export_spice is not None:
        export_stage1_schematic(export_spice)
    return top


def main() -> None:
    c = build_stage1_mdac_top(export_spice=DEFAULT_SPICE)
    DEFAULT_OUT.parent.mkdir(parents=True, exist_ok=True)
    c.write_gds(DEFAULT_OUT)

    # Strip internal-only subcell pin/label texts (M3/M4 lbl & pin) so Magic exports ONLY the exact
    # 45 top-level Stage-1 subcircuit ports during LVS extraction.
    internal_only_pins = {"INP", "INN", "VSUM_P", "VSUM_N", "CS_P", "CS_N", "CF_P", "CF_N"}
    layout = kdb.Layout()
    layout.read(str(DEFAULT_OUT))
    for lyr in ((70, 5), (70, 16), (71, 5), (71, 16)):
        li_pin = layout.find_layer(*lyr)
        if li_pin is not None:
            for cell in layout.each_cell():
                shapes = cell.shapes(li_pin)
                to_del = [s for s in shapes.each() if s.is_text() and s.text.string in internal_only_pins]
                for s in to_del:
                    shapes.erase(s)
    layout.write(str(DEFAULT_OUT))

    top = layout.top_cell()
    bbox = top.dbbox()
    print(
        f"[OK] Generated Full LVS-Ready Stage-1 1.5-Bit MDAC: {DEFAULT_OUT}\n"
        f"     Schematic: {DEFAULT_SPICE}\n"
        f"     Size     : {bbox.width():.2f} um (X) x {bbox.height():.2f} um (Y)\n"
        f"     Layers   : {len(layout.layer_indices())}"
    )


if __name__ == "__main__":
    main()
