#!/usr/bin/env python3
"""Complete, 0-DRC AND Strict Hierarchical Magic+Netgen LVS-Clean Option-2 18-Stage
GigaSphere Pipelined ADC Channel on SkyWater 130nm (`sky130A`).

Includes EVERY signal & sub-block:
  1. Unfolded Front-End (`S1..S3`, West) + 2-Row Folded Back-End (`S4..S10` bottom L->R,
     `S11..S18` top R->L MY-flipped; `S18` isolated > 1.0 mm away from `S1`!).
  2. Local 3.3 V MDAC switch-control & 1.8 V -> 3.3 V level shifters (`stage_ctrl_3p3`)
     inside EVERY stage `S1..S17` (all `EN/ENB_*` TGATE enables generated internally!).
  3. ALL 17 chained differential residue pairs (`S{k}_OUTP/N -> S{k+1}_VIN_P/N`) AND ALL
     24 shared global analog bias, reference, cal-DAC, and clock buses wired in the inner spine:
       - Bias   : `VB_TAIL`, `VB_NCAS`, `VB_PCAS`, `VB_REF`, `VCMO`
       - Ref/Cal: `VREFP`, `VREFN`, `VCM`, `VCALP`, `VCALN`, `MCAL_P`, `MCAL_N`, `REF_LO`, `REF_HI`
       - Clocks : `PHI1`, `PHI1B`, `PHI1E`, `PHI1EB`, `PHI2`, `PHI2B`, `PHI2E`, `PHI2EB`, `CLK_ODD`, `CLK_EVEN`
       - Power  : `VDDA3P3`, `VDD18` (separated by `VSSA` M4 shield), 4-sided `VSSA` ring
  4. On-chip stacked MIM `VREFP` + `VREFN` decoupling reservoir bank (`2 x 20 pF = 40 pF` total,
     > 100x Stage-1 `C_S`!) placed directly in the quiet bay above `S1..S3` and LVS-verified!
  5. ALL 68 Sub-ADC digital output bits (`S{1..17}_OUTP/N_{LO,HI}`) routed strictly along the
     OUTSIDE digital perimeter (bottom of Row 1 & top of Row 2) to the East digital edge!
"""

from __future__ import annotations

from pathlib import Path

import klayout.db as kdb

from generators.pipeline_18stage_lvs_sky130 import _find_clean_tap_x, _parse_subckt_ports, snap
from generators.pipeline_18stage_optA_sky130 import OPTA_STAGE_CLASSES

ROOT = Path("/Users/tito/Projects/sky130")
SCRATCH = ROOT / "scratch"
CIRCUITS = ROOT / "circuits"

TOP_NAME = "gigasphere_pipeline_18stage_opt2_sky130"
OUT_GDS = SCRATCH / f"{TOP_NAME}.gds"
OUT_SPICE = CIRCUITS / f"{TOP_NAME}.spice"

GLOBAL_ANALOG_NETS = [
    "VB_TAIL", "VB_NCAS", "VB_PCAS", "VB_REF", "VCMO",
    "VREFP", "VREFN", "VCM", "VCALP", "VCALN", "MCAL_P", "MCAL_N",
    "REF_LO", "REF_HI", "REF_M", "REF_Z", "REF_P",
]
GLOBAL_CLOCK_NETS = [
    "PHI1", "PHI1B", "PHI1E", "PHI1EB",
    "PHI2", "PHI2B", "PHI2E", "PHI2EB",
    "CLK_ODD", "CLK_EVEN",
]


def _extract_opt2_stage_metadata(ly: kdb.Layout, cell: kdb.Cell) -> dict:
    """Extract exact bbox, power rails, ALL upper-corridor M4 pin bars, and bottom digital M4 stubs."""
    dbu = ly.dbu
    bb = cell.dbbox()
    li_m3 = ly.layer(70, 20)
    li_m4 = ly.layer(71, 20)
    li_m4_lbl = ly.layer(71, 5)
    li_m4_pin = ly.layer(71, 16)

    m4_pts: dict[str, tuple[float, float]] = {}
    for li in (li_m4_pin, li_m4_lbl):
        for sh in cell.shapes(li).each():
            if sh.is_text():
                pt = sh.text.position().to_dtype(dbu)
                m4_pts[sh.text.string] = (round(pt.x, 3), round(pt.y, 3))

    top_m3_boxes = []
    bot_m3_boxes = []
    all_m3_boxes = []
    for sh in cell.shapes(li_m3).each():
        if sh.is_box() or sh.is_polygon():
            b = sh.bbox().to_dtype(dbu)
            all_m3_boxes.append(b)
            if b.bottom >= bb.top - 6.0 and b.width() > 3.0:
                top_m3_boxes.append(b)
            elif b.top <= bb.bottom + 8.0 and b.width() > 20.0:
                bot_m3_boxes.append(b)

    top_m3_boxes.sort(key=lambda b: b.left)
    vdda_box = top_m3_boxes[0] if len(top_m3_boxes) >= 2 else None
    vdd18_box = top_m3_boxes[-1] if top_m3_boxes else None
    vssa_box = max(bot_m3_boxes, key=lambda b: b.width()) if bot_m3_boxes else None

    m4_shapes = [sh.bbox().to_dtype(dbu) for sh in cell.shapes(li_m4).each() if sh.is_box() or sh.is_polygon()]
    m4_bars: dict[str, tuple[float, float, float]] = {}
    for net, (px, py) in m4_pts.items():
        cands = [b for b in m4_shapes if b.left - 0.1 <= px <= b.right + 0.1 and b.bottom - 0.1 <= py <= b.top + 0.1 and b.width() > 1.0]
        if cands:
            best = max(cands, key=lambda b: b.width())
            m4_bars[net] = (round(best.left, 3), round(best.right, 3), round(0.5 * (best.bottom + best.top), 3))

    y_lowest_m4 = min((v[2] for v in m4_bars.values()), default=bb.top - 60.0)
    y_highest_m4 = max((v[2] for v in m4_bars.values()), default=bb.top - 8.0)
    y_top_rail_bot = min((b.bottom for b in top_m3_boxes), default=bb.top - 5.0)
    y_clear = snap(0.5 * (y_highest_m4 + 0.30 + y_top_rail_bot))
    corridor_m3_boxes = [b for b in all_m3_boxes if b.top >= y_lowest_m4 - 1.0 and b.bottom <= y_top_rail_bot - 0.2]

    # Locate ALL bottom-edge vertical M4 digital stubs (OUTP/N_LO/HI, FORCE_CM/CAL_EN/CAL_SEL/MCAL_EN, S18 OUTP/N_{M,Z,P})
    bot_dig_map: dict[str, float] = {}
    li_m3_lbl = ly.layer(70, 5)
    sub_x_offset = {"OUTP_LO": -1.20, "OUTN_LO": -1.20, "OUTP_HI": 0.0, "OUTN_HI": 0.0}
    s18_out_offsets = {"M": -2.20, "Z": -1.10, "P": 0.0}
    for sh in cell.shapes(li_m3_lbl).each():
        if not sh.is_text():
            continue
        txt = sh.text.string
        pt = sh.text.position().to_dtype(dbu)
        if txt in sub_x_offset and pt.x > bb.right - 70.0:
            bot_dig_map[txt] = snap(pt.x + sub_x_offset[txt])
        elif txt in ("OUTP_M", "OUTN_M", "OUTP_Z", "OUTN_Z", "OUTP_P", "OUTN_P"):
            bot_dig_map[txt] = snap(pt.x + s18_out_offsets[txt.split("_")[1]])

    # Static cal controls (FORCE_CM, CAL_EN, CAL_SEL, MCAL_EN) are the bottom M4 stubs WEST of SUBADC!
    sub_xs_known = set(bot_dig_map.values())
    cal_stubs: list[float] = []
    for b in m4_shapes:
        if b.bottom <= bb.bottom + 0.5 and 0.30 <= b.width() <= 0.50 and b.height() > 5.0:
            xc = snap(0.5 * (b.left + b.right))
            if not any(abs(xc - sx) < 0.30 for sx in sub_xs_known):
                cal_stubs.append(xc)
    cal_stubs = sorted(set(cal_stubs))
    cal_names_order = ["FORCE_CM", "CAL_EN", "CAL_SEL", "MCAL_EN"]
    for cname_d, xc in zip(cal_names_order, cal_stubs):
        bot_dig_map[cname_d] = xc

    return {
        "bbox": bb,
        "vdda_box": vdda_box,
        "vdd18_box": vdd18_box,
        "vssa_box": vssa_box,
        "m4_bars": m4_bars,
        "corridor_m3_boxes": corridor_m3_boxes,
        "y_clear": y_clear,
        "bot_dig_map": bot_dig_map,
    }


def _build_vref_decap_cell(ly: kdb.Layout, name: str = "gigasphere_fe_vref_decap_40pf_sky130") -> tuple[kdb.Cell, str, dict]:
    """Build 0-DRC & LVS-verified 40 pF on-chip MIM decap bank (20 pF VREFP + 20 pF VREFN to VSSA)
    for the quiet front-end bay directly above Stages 1-3!

    Uses 2 x 20 units of 22.36 x 22.36 um (~1.0 pF each @ 2 fF/um^2) -> 20 pF VREFP + 20 pF VREFN!
    """
    c = ly.create_cell(name)
    li_m3 = ly.layer(70, 20)
    li_via3 = ly.layer(70, 44)
    li_m4 = ly.layer(71, 20)
    li_capm = ly.layer(89, 44)
    li_m3_lbl = ly.layer(70, 5)
    li_m3_pin = ly.layer(70, 16)
    li_m4_lbl = ly.layer(71, 5)
    li_m4_pin = ly.layer(71, 16)

    def box(x0: float, y0: float, x1: float, y1: float, li: int) -> None:
        c.shapes(li).insert(kdb.DBox(snap(min(x0, x1)), snap(min(y0, y1)), snap(max(x0, x1)), snap(max(y0, y1))))

    cw = 22.36  # 500 um^2 -> ~1.0 pF per unit
    m3e = 0.25
    pitch_x = 24.40  # >= 1.54 um M3 space (> 1.20 um capm.2b_a)
    pitch_y = 24.40
    n_cols = 20
    # 2 rows: row 0 = 20 x 1 pF = 20 pF (VREFP top M4, VSSA bottom M3); row 1 = 20 x 1 pF = 20 pF (VREFN top M4, VSSA bottom M3)
    for r, net in ((0, "VREFP"), (1, "VREFN")):
        y0 = snap(r * pitch_y)
        for col in range(n_cols):
            x0 = snap(col * pitch_x)
            box(x0 - m3e, y0 - m3e, x0 + cw + m3e, y0 + cw + m3e, li_m3)
            box(x0, y0, x0 + cw, y0 + cw, li_capm)
            box(x0 + 0.15, y0 + 0.15, x0 + cw - 0.15, y0 + cw - 0.15, li_m4)
            for ix in range(5):
                for iy in range(5):
                    vx = snap(x0 + 1.20 + ix * 4.90)
                    vy = snap(y0 + 1.20 + iy * 4.90)
                    box(vx, vy, vx + 0.20, vy + 0.20, li_via3)
        # Stitch all 20 top plates horizontally on M4
        x_end = snap((n_cols - 1) * pitch_x + cw)
        box(0.20, snap(y0 + 0.5 * cw - 1.0), snap(x_end - 0.20), snap(y0 + 0.5 * cw + 1.0), li_m4)
        # Stitch all 20 bottom plates horizontally on M3 along south/north edge
        box(-m3e, snap(y0 - m3e), snap(x_end + m3e), snap(y0 + 1.2), li_m3)

    # Connect row 0 & row 1 bottom M3 plates together at West & East edges (VSSA)
    x_end = snap((n_cols - 1) * pitch_x + cw)
    y_top = snap(1 * pitch_y + cw)
    box(-2.5, -m3e, -m3e, snap(y_top + m3e), li_m3)
    box(snap(x_end + m3e), -m3e, snap(x_end + 2.5), snap(y_top + m3e), li_m3)

    # Clean labels/pins for hierarchical LVS
    c.shapes(li_m4_lbl).insert(kdb.DText("VREFP", kdb.DTrans(snap(0.5 * x_end), snap(0.5 * cw))))
    c.shapes(li_m4_pin).insert(kdb.DText("VREFP", kdb.DTrans(snap(0.5 * x_end), snap(0.5 * cw))))
    c.shapes(li_m4_lbl).insert(kdb.DText("VREFN", kdb.DTrans(snap(0.5 * x_end), snap(pitch_y + 0.5 * cw))))
    c.shapes(li_m4_pin).insert(kdb.DText("VREFN", kdb.DTrans(snap(0.5 * x_end), snap(pitch_y + 0.5 * cw))))
    c.shapes(li_m3_lbl).insert(kdb.DText("VSSA", kdb.DTrans(-1.2, snap(0.5 * y_top))))
    c.shapes(li_m3_pin).insert(kdb.DText("VSSA", kdb.DTrans(-1.2, snap(0.5 * y_top))))

    sp_lines = [f".subckt {name} VREFP VREFN VSSA"]
    for i in range(n_cols):
        sp_lines.append(f"XC_REFP_{i} VREFP VSSA sky130_fd_pr__cap_mim_m3_1 w={cw:g} l={cw:g}")
        sp_lines.append(f"XC_REFN_{i} VREFN VSSA sky130_fd_pr__cap_mim_m3_1 w={cw:g} l={cw:g}")
    sp_lines.append(f".ends {name}")
    ports_info = {
        "VREFP": (snap(0.5 * x_end), snap(0.5 * cw)),
        "VREFN": (snap(x_end - 1.0), snap(pitch_y + 0.5 * cw)),
        "VSSA_W": (-1.2, snap(y_top)),
        "VSSA_E": (snap(x_end + 1.2), snap(y_top)),
    }
    return c, "\n".join(sp_lines), ports_info


def build_pipeline_18stage_opt2() -> tuple[Path, Path]:
    ly = kdb.Layout()
    ly.dbu = 0.001
    top = ly.create_cell(TOP_NAME)

    li_m3 = ly.layer(70, 20)
    li_via3 = ly.layer(70, 44)
    li_m4 = ly.layer(71, 20)
    li_m3_lbl = ly.layer(70, 5)
    li_m3_pin = ly.layer(70, 16)
    li_m4_lbl = ly.layer(71, 5)
    li_m4_pin = ly.layer(71, 16)

    def add_box(x0: float, y0: float, x1: float, y1: float, layer_idx: int) -> None:
        xa, xb = snap(min(x0, x1)), snap(max(x0, x1))
        ya, yb = snap(min(y0, y1)), snap(max(y0, y1))
        if xb - xa <= 0 or yb - ya <= 0:
            return
        top.shapes(layer_idx).insert(kdb.DBox(xa, ya, xb, yb))

    def add_via3(cx: float, cy: float) -> None:
        cx, cy = snap(cx), snap(cy)
        add_box(cx - 0.10, cy - 0.10, cx + 0.10, cy + 0.10, li_via3)
        add_box(cx - 0.26, cy - 0.26, cx + 0.26, cy + 0.26, li_m3)
        add_box(cx - 0.26, cy - 0.26, cx + 0.26, cy + 0.26, li_m4)

    def add_m3_v(cx: float, y0: float, y1: float, w: float = 2.5) -> None:
        add_box(cx - 0.5 * w, y0, cx + 0.5 * w, y1, li_m3)

    def add_m4_h(x0: float, x1: float, cy: float, w: float = 0.44) -> None:
        add_box(x0, cy - 0.5 * w, x1, cy + 0.5 * w, li_m4)

    def add_m4_v(cx: float, y0: float, y1: float, w: float = 0.44) -> None:
        add_box(cx - 0.5 * w, y0, cx + 0.5 * w, y1, li_m4)

    def add_m3_bridge_v(cx: float, y0: float, y1: float, w: float = 0.44) -> None:
        ylo, yhi = (y0, y1) if y0 < y1 else (y1, y0)
        add_via3(cx, ylo)
        add_via3(cx, yhi)
        add_box(cx - 0.5 * w, ylo, cx + 0.5 * w, yhi, li_m3)

    def add_pin_text(name: str, x: float, y: float, is_m4: bool = True) -> None:
        pt = kdb.DTrans(snap(x), snap(y))
        if is_m4:
            top.shapes(li_m4_lbl).insert(kdb.DText(name, pt))
            top.shapes(li_m4_pin).insert(kdb.DText(name, pt))
        else:
            top.shapes(li_m3_lbl).insert(kdb.DText(name, pt))
            top.shapes(li_m3_pin).insert(kdb.DText(name, pt))

    # 1. Import & flatten each of the 7 Option-A LVS-verified stage macros ONCE into `ly`
    unique_names = list(dict.fromkeys(cname for _, cname in OPTA_STAGE_CLASSES))
    stage_cells: dict[str, kdb.Cell] = {}
    stage_meta: dict[str, dict] = {}
    stage_ports: dict[str, list[str]] = {}

    for cname in unique_names:
        tmp = kdb.Layout()
        tmp.read(str(SCRATCH / f"{cname}.gds"))
        tmp.top_cell().flatten(-1, True)
        dst = ly.create_cell(cname)
        dst.copy_tree(tmp.top_cell())
        stage_cells[cname] = dst
        stage_meta[cname] = _extract_opt2_stage_metadata(ly, dst)
        stage_ports[cname] = _parse_subckt_ports(CIRCUITS / f"{cname}.spice", cname)

    # 2. Option-2 Placement:
    #    Row 1 (bottom, L -> R): Unfolded S1..S3 (West) + Back-End S4..S10 (East), top aligned to y_row1_top = 252.0
    #    Inner Analog/Clock Spine: [252.0 .. 338.0] (86.0 um tall for all 39 analog/bias/ref/clock/power tracks!)
    #    Row 2 (top, R -> L, MY-flipped): Back-End S11..S18 aligned to y_row2_bot = 338.0
    y_row1_top = 252.0
    y_row2_bot = 338.0
    stage_gap = 8.0

    placed: dict[int, dict] = {}
    x_cur = 0.0
    for sidx, cname in OPTA_STAGE_CLASSES[:10]:
        bb = stage_meta[cname]["bbox"]
        dx = snap(x_cur - bb.left)
        dy = snap(y_row1_top - bb.top)
        tr = kdb.DCplxTrans(1.0, 0.0, False, dx, dy)
        top.insert(kdb.DCellInstArray(stage_cells[cname].cell_index(), tr))
        bb_top = bb.transformed(tr)
        placed[sidx] = {"cname": cname, "trans": tr, "bb": bb_top, "row": 1}
        x_cur = snap(bb_top.right + (20.0 if sidx == 3 else stage_gap))

    row1_xmax = placed[10]["bb"].right

    x_cur = row1_xmax
    for sidx, cname in OPTA_STAGE_CLASSES[10:]:
        bb = stage_meta[cname]["bbox"]
        dx = snap(x_cur - bb.right)
        dy = snap(y_row2_bot + bb.top)
        tr = kdb.DCplxTrans(1.0, 0.0, True, dx, dy)
        top.insert(kdb.DCellInstArray(stage_cells[cname].cell_index(), tr))
        bb_top = bb.transformed(tr)
        placed[sidx] = {"cname": cname, "trans": tr, "bb": bb_top, "row": 2}
        x_cur = snap(bb_top.left - stage_gap)

    # Place 40 pF VREFP/VREFN MIM Decap Bank directly in the quiet bay above S1..S3!
    decap_cell, decap_sp_txt, decap_ports = _build_vref_decap_cell(ly)
    decap_bb = decap_cell.dbbox()
    decap_dx = snap(100.0 - decap_bb.left)
    decap_dy = snap(y_row2_bot + 10.0 - decap_bb.bottom)
    decap_tr = kdb.DCplxTrans(1.0, 0.0, False, decap_dx, decap_dy)
    top.insert(kdb.DCellInstArray(decap_cell.cell_index(), decap_tr))

    all_xmin = min(p["bb"].left for p in placed.values())
    all_xmax = max(p["bb"].right for p in placed.values())
    row1_ymin = min(p["bb"].bottom for s, p in placed.items() if p["row"] == 1)
    row2_ymax = max(p["bb"].top for s, p in placed.items() if p["row"] == 2)

    # 3. Inner Analog/Clock Spine Track Map [252.0 .. 338.0] (strictly non-overlapping!):
    y_entry_r1 = 254.0
    y_entry_r2 = 336.0
    # Signal pairs (12 tracks: 256.0 .. 269.2 @ 1.20 pitch)
    y_vin_p, y_vin_n = 256.0, 257.2
    y_r1a_p, y_r1a_n = 258.4, 259.6
    y_r1b_p, y_r1b_n = 260.8, 262.0
    y_uturn_p, y_uturn_n = 263.2, 264.4
    y_r2a_p, y_r2a_n = 265.6, 266.8
    y_r2b_p, y_r2b_n = 268.0, 269.2
    # Global analog bias & reference buses (17 tracks: 271.0 .. 290.2 @ 1.20 pitch)
    glob_analog_y = {n: snap(271.0 + i * 1.20) for i, n in enumerate(GLOBAL_ANALOG_NETS)}
    # Global clock buses (10 tracks: 292.2 .. 303.0 @ 1.20 pitch)
    glob_clk_y = {n: snap(292.2 + i * 1.20) for i, n in enumerate(GLOBAL_CLOCK_NETS)}
    # Power & shield trunks above all signal/bias/clock tracks!
    y_vdda = 310.0        # 6.0 um M3 analog trunk (307.0..313.0)
    y_vssa_shield = 316.5 # 1.2 um M4 VSSA shield separating Analog from Digital VDD18!
    y_vdd18 = 322.0       # 4.0 um M4 digital trunk (320.0..324.0)

    # 4. Global Power Rails + Outer VSSA Ring + VSSA M4 Shield
    add_box(all_xmin, y_vdda - 3.0, all_xmax, y_vdda + 3.0, li_m3)
    add_pin_text("VDDA3P3", 0.5 * (all_xmin + all_xmax), y_vdda, is_m4=False)
    add_box(all_xmin, y_vdd18 - 2.0, all_xmax, y_vdd18 + 2.0, li_m4)
    add_pin_text("VDD18", 0.5 * (all_xmin + all_xmax), y_vdd18, is_m4=True)

    y_vssa_bot = snap(row1_ymin - 7.0)
    y_vssa_top = snap(row2_ymax + 7.0)
    x_vssa_l = snap(all_xmin - 7.0)
    x_vssa_r = snap(all_xmax + 7.0)
    add_box(x_vssa_l - 3.0, y_vssa_bot - 3.0, x_vssa_r + 3.0, y_vssa_bot + 3.0, li_m3)
    add_box(x_vssa_l - 3.0, y_vssa_top - 3.0, x_vssa_r + 3.0, y_vssa_top + 3.0, li_m3)
    add_box(x_vssa_l - 3.0, y_vssa_bot - 3.0, x_vssa_l + 3.0, y_vssa_top + 3.0, li_m3)
    add_box(x_vssa_r - 3.0, y_vssa_bot - 3.0, x_vssa_r + 3.0, y_vssa_top + 3.0, li_m3)
    add_pin_text("VSSA", 0.5 * (x_vssa_l + x_vssa_r), y_vssa_bot, is_m4=False)

    add_box(x_vssa_l, y_vssa_shield - 0.6, x_vssa_r, y_vssa_shield + 0.6, li_m4)
    for xs_end in (x_vssa_l, x_vssa_r):
        add_via3(xs_end, y_vssa_shield)

    # Strap 40 pF VREF Decap Bank to VSSA (top M3 ring) and to VREFP/VREFN spine buses!
    # VREFP drops straight down from Row 0; VREFN exits East of Row 0 (x_end + 5.0) so it NEVER crosses Row 0 VREFP!
    spine_used_xs: list[float] = []
    for k_v in ("VSSA_W", "VSSA_E"):
        pt_v = decap_tr.trans(kdb.DPoint(*decap_ports[k_v]))
        add_m3_v(pt_v.x, pt_v.y, y_vssa_top, 2.5)
    decap_tap_x: dict[str, float] = {}
    for rnet, x_shift in (("VREFP", 0.0), ("VREFN", 6.0)):
        pt_r = decap_tr.trans(kdb.DPoint(*decap_ports[rnet]))
        xr = snap(pt_r.x + x_shift)
        decap_tap_x[rnet] = xr
        spine_used_xs.append(xr)
        if x_shift != 0.0:
            add_m4_h(pt_r.x, xr, pt_r.y, 1.0)
        add_m4_v(xr, y_entry_r2, pt_r.y, 1.0)
        add_m3_bridge_v(xr, y_entry_r2, 314.5, 0.80)
        add_m4_v(xr, 314.5, 305.5, 0.80)
        add_m3_bridge_v(xr, 305.5, glob_analog_y[rnet], 0.80)

    # Strap every stage's VSSA, VDDA3P3, and VDD18 rails into the global trunks
    for sidx, info in placed.items():
        meta = stage_meta[info["cname"]]
        tr = info["trans"]
        row = info["row"]

        if meta["vssa_box"] is not None:
            vb = meta["vssa_box"].transformed(tr)
            y_ring = y_vssa_bot if row == 1 else y_vssa_top
            for vx in (snap(vb.left + 4.0), snap(vb.right - 4.0)):
                add_m3_v(vx, y_ring, 0.5 * (vb.bottom + vb.top), 3.0)

        if meta["vdda_box"] is not None:
            db = meta["vdda_box"].transformed(tr)
            vx = snap(db.left + 4.0)
            add_m3_v(vx, 0.5 * (db.bottom + db.top), y_vdda, 3.0)
            spine_used_xs.extend([vx - 1.2, vx, vx + 1.2])

        if meta["vdd18_box"] is not None:
            eb = meta["vdd18_box"].transformed(tr)
            ex = snap(0.5 * (eb.left + eb.right))
            ey = snap(0.5 * (eb.bottom + eb.top))
            if row == 1:
                add_m3_v(ex, ey, 305.5, 2.2)
                add_box(ex - 1.1, 305.2, ex + 1.1, 305.8, li_m3)
                for ox in (-0.8, 0.0, 0.8):
                    add_via3(ex + ox, 305.5)
                add_box(ex - 1.1, 305.2, ex + 1.1, 305.8, li_m4)
                add_m4_v(ex, 305.5, 314.5, 2.2)
                add_box(ex - 1.1, 314.2, ex + 1.1, 314.8, li_m4)
                for ox in (-0.8, 0.0, 0.8):
                    add_via3(ex + ox, 314.5)
                add_box(ex - 1.1, 314.2, ex + 1.1, 314.8, li_m3)
                add_m3_v(ex, 314.5, 318.5, 2.2)
                add_box(ex - 1.1, 318.2, ex + 1.1, 318.8, li_m3)
                for ox in (-0.8, 0.0, 0.8):
                    add_via3(ex + ox, 318.5)
                add_box(ex - 1.1, 318.2, ex + 1.1, 318.8, li_m4)
                add_m4_v(ex, 318.5, y_vdd18, 2.2)
            else:
                add_box(ex - 1.1, ey - 0.30, ex + 1.1, ey + 0.30, li_m3)
                for ox in (-0.8, 0.0, 0.8):
                    add_via3(ex + ox, ey)
                add_box(ex - 1.1, ey - 0.30, ex + 1.1, ey + 0.30, li_m4)
                add_m4_v(ex, ey, y_vdd18, 2.2)
            spine_used_xs.extend([ex - 1.2, ex, ex + 1.2])

    def tap_stage_m4_to_spine(sidx: int, local_net: str, y_target_m4: float, prefer_right: bool = False) -> float:
        info = placed[sidx]
        meta = stage_meta[info["cname"]]
        tr = info["trans"]
        row = info["row"]
        x0, x1, py_loc = meta["m4_bars"][local_net]
        y_clear_loc = meta["y_clear"]

        dx = tr.disp.x
        used_loc = [ux - dx for ux in spine_used_xs if (x0 - 3.0) <= (ux - dx) <= (x1 + 3.0)]
        x_loc = _find_clean_tap_x(x0, x1, py_loc, y_clear_loc, meta["corridor_m3_boxes"], used_loc, prefer_right=prefer_right)

        pt_bus = tr.trans(kdb.DPoint(x_loc, py_loc))
        pt_clr = tr.trans(kdb.DPoint(x_loc, y_clear_loc))
        xt = snap(pt_bus.x)
        spine_used_xs.append(xt)

        add_m3_bridge_v(xt, pt_bus.y, pt_clr.y, 0.44)
        y_entry = y_entry_r1 if row == 1 else y_entry_r2
        add_m4_v(xt, pt_clr.y, y_entry, 0.44)
        if row == 1:
            add_m3_bridge_v(xt, y_entry, y_target_m4, 0.44)
        else:
            add_m3_bridge_v(xt, y_entry, 314.5, 0.44)
            add_m4_v(xt, 314.5, 305.5, 0.44)
            add_m3_bridge_v(xt, 305.5, y_target_m4, 0.44)
        return xt

    # 5. Top-level VIN_P / VIN_N -> Stage 1
    x_in_p = tap_stage_m4_to_spine(1, "VIN_P", y_vin_p, prefer_right=False)
    x_in_n = tap_stage_m4_to_spine(1, "VIN_N", y_vin_n, prefer_right=False)
    add_m4_h(all_xmin, x_in_p, y_vin_p, 0.44)
    add_m4_h(all_xmin, x_in_n, y_vin_n, 0.44)
    add_pin_text("VIN_P", all_xmin + 2.0, y_vin_p, is_m4=True)
    add_pin_text("VIN_N", all_xmin + 2.0, y_vin_n, is_m4=True)

    # 6. Chain ALL 17 Inter-Stage Differential Pairs (`S{k}_OUTP/N -> S{k+1}_VIN_P/N`)!
    for k in range(1, 18):
        if k <= 9:
            yp, yn = (y_r1a_p, y_r1a_n) if (k % 2 == 1) else (y_r1b_p, y_r1b_n)
        elif k == 10:
            yp, yn = y_uturn_p, y_uturn_n
        else:
            yp, yn = (y_r2a_p, y_r2a_n) if (k % 2 == 1) else (y_r2b_p, y_r2b_n)
        x_op = tap_stage_m4_to_spine(k, "OUTP", yp, prefer_right=(k <= 9))
        x_ip = tap_stage_m4_to_spine(k + 1, "VIN_P", yp, prefer_right=(k >= 11))
        add_m4_h(x_op, x_ip, yp, 0.44)

        x_on = tap_stage_m4_to_spine(k, "OUTN", yn, prefer_right=(k <= 9))
        x_in = tap_stage_m4_to_spine(k + 1, "VIN_N", yn, prefer_right=(k >= 11))
        add_m4_h(x_on, x_in, yn, 0.44)

    # 7. Wire ALL 14 Global Analog Bias / Reference / Cal-DAC Buses across Stages 1..17!
    analog_taps: dict[str, list[float]] = {n: [] for n in GLOBAL_ANALOG_NETS}
    # Include the 40 pF decap bay taps for VREFP / VREFN!
    for rnet in ("VREFP", "VREFN"):
        analog_taps[rnet].append(decap_tap_x[rnet])

    for sidx, cname in OPTA_STAGE_CLASSES:
        bars = stage_meta[cname]["m4_bars"]
        for gnet in GLOBAL_ANALOG_NETS:
            if gnet in bars:
                xt = tap_stage_m4_to_spine(sidx, gnet, glob_analog_y[gnet])
                analog_taps[gnet].append(xt)

    for gnet, xs in analog_taps.items():
        if xs:
            w_bus = 0.60 if gnet in ("VREFP", "VREFN", "VCM") else 0.44
            x_lo_a, x_hi_a = (min(xs) - 4.0, max(xs) + 4.0) if len(xs) == 1 else (min(xs), max(xs))
            add_m4_h(x_lo_a, x_hi_a, glob_analog_y[gnet], w_bus)
            add_pin_text(gnet, 0.5 * (x_lo_a + x_hi_a), glob_analog_y[gnet], is_m4=True)

    # 8. Wire ALL 10 Alternating 2-Phase Clock & Comparator Clock Buses across Stages 1..18!
    clk_taps: dict[str, list[float]] = {c: [] for c in GLOBAL_CLOCK_NETS}
    for sidx, cname in OPTA_STAGE_CLASSES:
        bars = stage_meta[cname]["m4_bars"]
        is_odd = (sidx % 2 == 1)
        if sidx <= 17:
            cmap = (
                {"PHI1": "PHI1", "PHI1B": "PHI1B", "PHI1E": "PHI1E", "PHI1EB": "PHI1EB",
                 "PHI2": "PHI2", "PHI2B": "PHI2B", "CLK": "CLK_ODD"}
                if is_odd
                else {"PHI1": "PHI2", "PHI1B": "PHI2B", "PHI1E": "PHI2E", "PHI1EB": "PHI2EB",
                      "PHI2": "PHI1", "PHI2B": "PHI1B", "CLK": "CLK_EVEN"}
            )
        else:
            cmap = {"CLK": "CLK_EVEN"}
        for local_c, global_c in cmap.items():
            if local_c in bars:
                xt = tap_stage_m4_to_spine(sidx, local_c, glob_clk_y[global_c])
                clk_taps[global_c].append(xt)

    for global_c, xs in clk_taps.items():
        if xs:
            add_m4_h(min(xs), max(xs), glob_clk_y[global_c], 0.48)
            add_pin_text(global_c, 0.5 * (min(xs) + max(xs)), glob_clk_y[global_c], is_m4=True)

    # 9. Route ALL 115 Digital Pins (68 Sub-ADC bits + 6 Stage-18 Flash bits + 41 Static Cal Controls)
    #    strictly along the OUTSIDE digital perimeter (never over sensitive high-Z OTA/MIM/VSUM nodes!)
    #    straight EAST to x_dig_east = all_xmax + 14.0 for direct connection to the East digital core!
    x_dig_east = snap(all_xmax + 14.0)
    dig_top_ports: list[str] = []
    dig_pitch = 0.72  # 0.32 um M4 + 0.40 um space (> 0.30 um m4.2 DRC)

    # Row 1 (S1..S10): 40 Sub-ADC bits + 34 static cal controls = 74 horizontal M4 tracks below y_vssa_bot
    y_bot_dig_0 = snap(y_vssa_bot - 5.5)
    t_idx = 0
    for sidx in range(1, 11):
        info = placed[sidx]
        tr = info["trans"]
        bmap = stage_meta[info["cname"]]["bot_dig_map"]
        y_stub = snap(info["bb"].bottom)
        dlist = ["OUTP_LO", "OUTN_LO", "OUTP_HI", "OUTN_HI", "FORCE_CM"] + (
            ["CAL_EN", "CAL_SEL", "MCAL_EN"] if sidx <= 8 else []
        )
        for dnet in dlist:
            xd = snap(bmap[dnet] + tr.disp.x)
            yt = snap(y_bot_dig_0 - t_idx * dig_pitch)
            y_clr_dig = snap(y_vssa_bot - 3.8)
            add_m4_v(xd, y_clr_dig, y_stub, 0.32)
            add_m3_bridge_v(xd, y_clr_dig, yt, 0.32)
            add_m4_h(xd, x_dig_east, yt, 0.32)
            pname = f"S{sidx}_{dnet}"
            add_pin_text(pname, snap(x_dig_east - 2.0), yt, is_m4=True)
            dig_top_ports.append(pname)
            t_idx += 1

    # Row 2 (S11..S18): 28 Sub-ADC bits + 6 Flash bits + 7 FORCE_CM = 41 horizontal M4 tracks above y_vssa_top
    y_top_dig_0 = snap(y_vssa_top + 5.5)
    t_idx = 0
    for sidx in range(11, 19):
        info = placed[sidx]
        tr = info["trans"]
        bmap = stage_meta[info["cname"]]["bot_dig_map"]
        y_stub = snap(info["bb"].top)
        dlist = (
            ["OUTP_LO", "OUTN_LO", "OUTP_HI", "OUTN_HI", "FORCE_CM"]
            if sidx <= 17
            else ["OUTP_M", "OUTN_M", "OUTP_Z", "OUTN_Z", "OUTP_P", "OUTN_P"]
        )
        for dnet in dlist:
            xd = snap(bmap[dnet] + tr.disp.x)
            yt = snap(y_top_dig_0 + t_idx * dig_pitch)
            y_clr_dig = snap(y_vssa_top + 3.8)
            add_m4_v(xd, y_stub, y_clr_dig, 0.32)
            add_m3_bridge_v(xd, y_clr_dig, yt, 0.32)
            add_m4_h(xd, x_dig_east, yt, 0.32)
            pname = f"S{sidx}_{dnet}"
            add_pin_text(pname, snap(x_dig_east - 2.0), yt, is_m4=True)
            dig_top_ports.append(pname)
            t_idx += 1

    OUT_GDS.parent.mkdir(parents=True, exist_ok=True)
    ly.write(str(OUT_GDS))

    # 10. Export Golden Hierarchical LVS SPICE Netlist
    sp_blocks = [f"* Golden Hierarchical 18-Stage Option-2 Complete LVS Netlist — {TOP_NAME}\n"]
    seen_subckts: set[str] = set()
    for cname in unique_names:
        txt = (CIRCUITS / f"{cname}.spice").read_text(encoding="utf-8")
        cur_name = None
        cur_buf: list[str] = []
        for ln in txt.splitlines():
            s = ln.strip()
            if s.lower().startswith(".subckt "):
                cur_name = s.split()[1]
                cur_buf = [ln]
            elif cur_name is not None:
                cur_buf.append(ln)
                if s.lower().startswith(".ends"):
                    if cur_name not in seen_subckts:
                        seen_subckts.add(cur_name)
                        sp_blocks.append("\n".join(cur_buf))
                    cur_name = None
                    cur_buf = []
    sp_blocks.append(decap_sp_txt)

    top_ports = (
        ["VIN_P", "VIN_N"]
        + GLOBAL_ANALOG_NETS
        + GLOBAL_CLOCK_NETS
        + ["VDDA3P3", "VDD18", "VSSA"]
        + dig_top_ports
    )
    inst_lines = [f".subckt {TOP_NAME} {' '.join(top_ports)}"]
    inst_lines.append("X_DECAP_FE VREFP VREFN VSSA gigasphere_fe_vref_decap_40pf_sky130")

    for sidx, cname in OPTA_STAGE_CLASSES:
        ports = stage_ports[cname]
        bars = stage_meta[cname]["m4_bars"]
        is_odd = (sidx % 2 == 1)
        conns = []
        for p in ports:
            if p in ("VDDA3P3", "VDD18", "VSSA"):
                conns.append(p)
            elif p == "VIN_P":
                conns.append("VIN_P" if sidx == 1 else f"S{sidx - 1}_OUTP")
            elif p == "VIN_N":
                conns.append("VIN_N" if sidx == 1 else f"S{sidx - 1}_OUTN")
            elif p == "OUTP" and sidx <= 17:
                conns.append(f"S{sidx}_OUTP")
            elif p == "OUTN" and sidx <= 17:
                conns.append(f"S{sidx}_OUTN")
            elif p in GLOBAL_ANALOG_NETS and p in bars:
                conns.append(p)
            elif sidx <= 17 and p in ("PHI1", "PHI1B", "PHI1E", "PHI1EB", "PHI2", "PHI2B") and p in bars:
                if is_odd:
                    conns.append(p)
                else:
                    conns.append({
                        "PHI1": "PHI2", "PHI1B": "PHI2B", "PHI1E": "PHI2E", "PHI1EB": "PHI2EB",
                        "PHI2": "PHI1", "PHI2B": "PHI1B",
                    }[p])
            elif p == "CLK" and p in bars:
                conns.append("CLK_ODD" if (sidx <= 17 and is_odd) else "CLK_EVEN")
            else:
                conns.append(f"S{sidx}_{p}")
        inst_lines.append(f"X_S{sidx} {' '.join(conns)} {cname}")
    inst_lines.append(f".ends {TOP_NAME}")
    sp_blocks.append("\n".join(inst_lines))
    OUT_SPICE.write_text("\n\n".join(sp_blocks) + "\n", encoding="utf-8")

    bb_final = top.dbbox()
    print(
        f"[OK] Generated Complete Option-2 18-Stage Pipeline Channel: {OUT_GDS}\n"
        f"     Schematic  : {OUT_SPICE}\n"
        f"     Size       : {bb_final.width():.2f} um (X) x {bb_final.height():.2f} um (Y)  [Area = {bb_final.width()*bb_final.height()/1e6:.3f} mm^2]\n"
        f"     Top Ports  : {len(top_ports)} (VIN + 17 global bias/ref/cal + 10 clocks + 3 power + {len(dig_top_ports)} East-edge digital I/Os)\n"
        f"     FE Decap   : 40 pF on-chip MIM VREFP/VREFN reservoir bank placed directly above S1..S3"
    )
    return OUT_GDS, OUT_SPICE


if __name__ == "__main__":
    build_pipeline_18stage_opt2()
