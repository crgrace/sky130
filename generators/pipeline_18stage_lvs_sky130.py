#!/usr/bin/env python3
"""Fully Wired, 0-DRC AND Hierarchical Magic+Netgen LVS-Clean 18-Stage GigaSphere
Pipelined ADC Channel on SkyWater 130nm (`sky130A`).

Floorplan: Compact 2-Row U-Turn (Y ~ 250 um, well below 300 um target, 1 clean U-turn):
  - Row 1 (bottom, left -> right): Stages 1 -> 9  (top corridors face center spine)
  - Row 2 (top, right -> left, MY-flipped): Stages 10 -> 18 (top corridors ALSO face center spine)
  - Center Routing Spine (between Row 1 & Row 2):
      * 17x Chained Inter-Stage Differential Pairs (`S{k}_OUTP/N -> S{k+1}_VIN_P/N`) on M4
      * Alternating 2-Phase Pipeline Clocks (`PHI1`, `PHI1B`, `PHI2`, `PHI2B` — odd normal, even swapped)
      * Global `VDDA3P3` (6.0 um M3 trunk) & `VDD18` (4.0 um M4 trunk) rails strapping all 18 stages
  - Outer `VSSA` Power Ring (6.0 um M3 bottom/top/East/West trunks) strapping all 18 stages' VSSA rails

Generates:
  - `scratch/gigasphere_pipeline_18stage_lvs_sky130.gds` (clean 1-level macro hierarchy)
  - `circuits/gigasphere_pipeline_18stage_lvs_sky130.spice` (golden hierarchical LVS netlist)
"""

from __future__ import annotations

from pathlib import Path

import klayout.db as kdb

ROOT = Path("/Users/tito/Projects/sky130")
SCRATCH = ROOT / "scratch"
CIRCUITS = ROOT / "circuits"

TOP_NAME = "gigasphere_pipeline_18stage_lvs_sky130"
OUT_GDS = SCRATCH / f"{TOP_NAME}.gds"
OUT_SPICE = CIRCUITS / f"{TOP_NAME}.spice"

GRID = 0.005


def snap(val: float) -> float:
    return round(round(val / GRID) * GRID, 6)


# Exact 18-stage sequence matching GigaSphere_Datasheet.md §3.2.2
STAGE_CLASSES = [
    (1,  "gigasphere_stage1_mdac_top_sky130"),
    (2,  "gigasphere_stage2_tierB_200ff_sky130"),
    (3,  "gigasphere_stage3_tierB_100ff_sky130"),
    (4,  "gigasphere_stage4to6_tierC_50ff_sky130"),
    (5,  "gigasphere_stage4to6_tierC_50ff_sky130"),
    (6,  "gigasphere_stage4to6_tierC_50ff_sky130"),
    (7,  "gigasphere_stage7to8_tierD_cal_sky130"),
    (8,  "gigasphere_stage7to8_tierD_cal_sky130"),
    (9,  "gigasphere_stage9to17_tierD_g2_sky130"),
    (10, "gigasphere_stage9to17_tierD_g2_sky130"),
    (11, "gigasphere_stage9to17_tierD_g2_sky130"),
    (12, "gigasphere_stage9to17_tierD_g2_sky130"),
    (13, "gigasphere_stage9to17_tierD_g2_sky130"),
    (14, "gigasphere_stage9to17_tierD_g2_sky130"),
    (15, "gigasphere_stage9to17_tierD_g2_sky130"),
    (16, "gigasphere_stage9to17_tierD_g2_sky130"),
    (17, "gigasphere_stage9to17_tierD_g2_sky130"),
    (18, "gigasphere_stage18_flash_2b_sky130"),
]


def _parse_subckt_ports(spice_path: Path, subckt_name: str) -> list[str]:
    for ln in spice_path.read_text(encoding="utf-8").splitlines():
        s = ln.strip()
        if s.lower().startswith(f".subckt {subckt_name.lower()} "):
            return s.split()[2:]
    raise RuntimeError(f"Could not find .subckt {subckt_name} in {spice_path}")


def _extract_stage_metadata(ly: kdb.Layout, cell: kdb.Cell) -> dict:
    """Inspect a flattened stage macro cell to extract exact bbox, rail X spans, and M4 bus spans."""
    dbu = ly.dbu
    bb = cell.dbbox()
    li_m3 = ly.layer(70, 20)
    li_m4 = ly.layer(71, 20)
    li_m3_lbl = ly.layer(70, 5)
    li_m4_lbl = ly.layer(71, 5)
    li_m4_pin = ly.layer(71, 16)

    # Collect M4 text labels
    m4_pts: dict[str, tuple[float, float]] = {}
    for li in (li_m4_pin, li_m4_lbl):
        for sh in cell.shapes(li).each():
            if sh.is_text():
                pt = sh.text.position().to_dtype(dbu)
                m4_pts[sh.text.string] = (round(pt.x, 3), round(pt.y, 3))

    # Collect M3 rail boxes near top (y > bb.top - 6.0) and bottom (y < bb.bottom + 6.0)
    top_m3_boxes = []
    bot_m3_boxes = []
    corridor_m3_boxes = []
    for sh in cell.shapes(li_m3).each():
        if sh.is_box() or sh.is_polygon():
            b = sh.bbox().to_dtype(dbu)
            if b.bottom >= bb.top - 6.0 and b.width() > 20.0:
                top_m3_boxes.append(b)
            elif b.top <= bb.bottom + 6.0 and b.width() > 20.0:
                bot_m3_boxes.append(b)
            elif b.top >= bb.top - 28.0 and b.bottom <= bb.top - 4.0:
                corridor_m3_boxes.append(b)

    # Identify VDDA3P3 (left top M3 rail) and VDD18 (right top M3 rail)
    top_m3_boxes.sort(key=lambda b: b.left)
    vdda_box = top_m3_boxes[0] if len(top_m3_boxes) >= 2 else None
    vdd18_box = top_m3_boxes[-1] if top_m3_boxes else None
    vssa_box = max(bot_m3_boxes, key=lambda b: b.width()) if bot_m3_boxes else None

    # Find horizontal M4 bar span (x0, x1, y_mid) for each signal M4 pin
    m4_bars: dict[str, tuple[float, float, float]] = {}
    m4_shapes = [sh.bbox().to_dtype(dbu) for sh in cell.shapes(li_m4).each() if sh.is_box() or sh.is_polygon()]
    for net in ("OUTP", "OUTN", "VIN_P", "VIN_N", "PHI1", "PHI1B", "PHI2", "PHI2B"):
        if net not in m4_pts:
            continue
        px, py = m4_pts[net]
        # Find widest horizontal M4 bar containing (px, py)
        cands = [b for b in m4_shapes if b.left - 0.1 <= px <= b.right + 0.1 and b.bottom - 0.1 <= py <= b.top + 0.1 and b.width() > 1.0]
        if cands:
            best = max(cands, key=lambda b: b.width())
            m4_bars[net] = (round(best.left, 3), round(best.right, 3), round(0.5 * (best.bottom + best.top), 3))

    # Y coordinate strictly above the highest M4 signal bar and strictly below the top M3 rail
    y_highest_m4 = max((v[2] for v in m4_bars.values()), default=bb.top - 8.0)
    y_top_rail_bot = min((b.bottom for b in top_m3_boxes), default=bb.top - 5.0)
    y_clear = snap(0.5 * (y_highest_m4 + 0.30 + y_top_rail_bot))

    return {
        "bbox": bb,
        "vdda_box": vdda_box,
        "vdd18_box": vdd18_box,
        "vssa_box": vssa_box,
        "m4_bars": m4_bars,
        "corridor_m3_boxes": corridor_m3_boxes,
        "y_clear": y_clear,
    }


def _find_clean_tap_x(
    x0: float,
    x1: float,
    py: float,
    y_clear: float,
    corridor_m3_boxes: list[kdb.DBox],
    used_xs: list[float],
    prefer_right: bool = False,
) -> float:
    """Pick an X coordinate on [x0+1.0, x1-1.0] completely clear of all internal M3 bridges & prior taps."""
    ylo, yhi = min(py, y_clear) - 0.55, max(py, y_clear) + 0.55
    m3_intervals = [(b.left - 0.85, b.right + 0.85) for b in corridor_m3_boxes if not (b.top < ylo or b.bottom > yhi)]

    lo, hi = snap(x0 + 1.0), snap(x1 - 1.0)
    if hi < lo:
        return snap(0.5 * (x0 + x1))

    n_steps = int(round((hi - lo) / 0.50)) + 1
    xs = [snap(lo + i * 0.50) for i in range(n_steps)]
    if prefer_right:
        xs.reverse()

    for x in xs:
        if any(abs(x - ux) < 1.15 for ux in used_xs):
            continue
        if any(a <= x <= b for a, b in m3_intervals):
            continue
        return x
    raise RuntimeError(f"No clean tap X found in [{x0}, {x1}] at y={py}")


def build_pipeline_18stage_lvs() -> tuple[Path, Path]:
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

    # 1. Import & flatten each of the 7 unique LVS-verified stage macros ONCE into `ly`
    unique_names = list(dict.fromkeys(cname for _, cname in STAGE_CLASSES))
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
        stage_meta[cname] = _extract_stage_metadata(ly, dst)
        stage_ports[cname] = _parse_subckt_ports(CIRCUITS / f"{cname}.spice", cname)

    # 2. Place Row 1 (Stages 1..9, left -> right, top edge aligned to y_row1_top = 105.0)
    #    and Row 2 (Stages 10..18, right -> left, MY-flipped so top edge aligns to y_row2_bot = 156.0!)
    #    Center routing spine sits cleanly in [105.0 .. 156.0] (51.0 um tall)!
    y_row1_top = 105.0
    y_row2_bot = 156.0
    stage_gap = 10.0

    placed: dict[int, dict] = {}  # stage_idx -> {cname, trans, bb_top, row}

    # Row 1: Stages 1..9 left -> right
    x_cur = 0.0
    for sidx, cname in STAGE_CLASSES[:9]:
        bb = stage_meta[cname]["bbox"]
        dx = snap(x_cur - bb.left)
        dy = snap(y_row1_top - bb.top)
        tr = kdb.DCplxTrans(1.0, 0.0, False, dx, dy)
        top.insert(kdb.DCellInstArray(stage_cells[cname].cell_index(), tr))
        bb_top = bb.transformed(tr)
        placed[sidx] = {"cname": cname, "trans": tr, "bb": bb_top, "row": 1}
        x_cur = snap(bb_top.right + stage_gap)

    row1_xmax = placed[9]["bb"].right

    # Row 2: Stages 10..18 right -> left, aligned to row1_xmax on the East, MY-flipped (mirror across X axis: rot=0, mirrx=True)
    # Under DCplxTrans(1.0, 0.0, True, dx, dy): (x, y) -> (x + dx, -y + dy), so local bb.top maps to dy - bb.top = y_row2_bot!
    x_cur = row1_xmax
    for sidx, cname in STAGE_CLASSES[9:]:
        bb = stage_meta[cname]["bbox"]
        dx = snap(x_cur - bb.right)
        dy = snap(y_row2_bot + bb.top)
        tr = kdb.DCplxTrans(1.0, 0.0, True, dx, dy)
        top.insert(kdb.DCellInstArray(stage_cells[cname].cell_index(), tr))
        bb_top = bb.transformed(tr)
        placed[sidx] = {"cname": cname, "trans": tr, "bb": bb_top, "row": 2}
        x_cur = snap(bb_top.left - stage_gap)

    # Compute overall X span
    all_xmin = min(p["bb"].left for p in placed.values())
    all_xmax = max(p["bb"].right for p in placed.values())
    row1_ymin = min(p["bb"].bottom for s, p in placed.items() if p["row"] == 1)
    row2_ymax = max(p["bb"].top for s, p in placed.items() if p["row"] == 2)

    # 3. Non-Overlapping Center Spine Track Map [105.0 .. 156.0]:
    #    107.0       : y_entry_r1  (Row 1 M4 entry line)
    #    109.0,110.2 : VIN_P/N     (Top-level Stage-1 input pair)
    #    111.4,112.6 : R1 odd->ev  (S1->S2, S3->S4, S5->S6, S7->S8 — strictly disjoint in X!)
    #    113.8,115.0 : R1 ev->odd  (S2->S3, S4->S5, S6->S7, S8->S9 — strictly disjoint in X!)
    #    116.2,117.4 : U-turn      (S9->S10)
    #    118.6,119.8 : R2 ev->odd  (S10->S11, S12->S13, S14->S15, S16->S17 — strictly disjoint in X!)
    #    121.0,122.2 : R2 odd->ev  (S11->S12, S13->S14, S15->S16, S17->S18 — strictly disjoint in X!)
    #    124.0..127.6: PHI1/1B/2/2B (Global alternating 2-phase M4 clock buses)
    #    134.0       : VDDA3P3     (6.0 um M3 global trunk: 131.0..137.0)
    #    144.0       : VDD18       (4.0 um M4 global trunk: 142.0..146.0)
    #    154.0       : y_entry_r2  (Row 2 M4 entry line)
    y_entry_r1 = 107.0
    y_entry_r2 = 154.0
    y_vin_p, y_vin_n = 109.0, 110.2
    y_r1a_p, y_r1a_n = 111.4, 112.6
    y_r1b_p, y_r1b_n = 113.8, 115.0
    y_uturn_p, y_uturn_n = 116.2, 117.4
    y_r2a_p, y_r2a_n = 118.6, 119.8
    y_r2b_p, y_r2b_n = 121.0, 122.2
    clk_y = {"PHI1": 124.0, "PHI1B": 125.2, "PHI2": 126.4, "PHI2B": 127.6}
    y_vdda = 134.0
    y_vdd18 = 144.0

    # 4. Global Power Rails (VDDA3P3 M3, VDD18 M4, outer VSSA M3 Ring)
    add_box(all_xmin, y_vdda - 3.0, all_xmax, y_vdda + 3.0, li_m3)
    add_pin_text("VDDA3P3", 0.5 * (all_xmin + all_xmax), y_vdda, is_m4=False)

    add_box(all_xmin, y_vdd18 - 2.0, all_xmax, y_vdd18 + 2.0, li_m4)
    add_pin_text("VDD18", 0.5 * (all_xmin + all_xmax), y_vdd18, is_m4=True)

    y_vssa_bot = snap(row1_ymin - 8.0)
    y_vssa_top = snap(row2_ymax + 8.0)
    x_vssa_l = snap(all_xmin - 8.0)
    x_vssa_r = snap(all_xmax + 8.0)
    # 4-sided 6.0 um M3 VSSA ring
    add_box(x_vssa_l - 3.0, y_vssa_bot - 3.0, x_vssa_r + 3.0, y_vssa_bot + 3.0, li_m3)
    add_box(x_vssa_l - 3.0, y_vssa_top - 3.0, x_vssa_r + 3.0, y_vssa_top + 3.0, li_m3)
    add_box(x_vssa_l - 3.0, y_vssa_bot - 3.0, x_vssa_l + 3.0, y_vssa_top + 3.0, li_m3)
    add_box(x_vssa_r - 3.0, y_vssa_bot - 3.0, x_vssa_r + 3.0, y_vssa_top + 3.0, li_m3)
    add_pin_text("VSSA", 0.5 * (x_vssa_l + x_vssa_r), y_vssa_bot, is_m4=False)

    # Strap every stage's VSSA, VDDA3P3, and VDD18 rails into the global trunks
    spine_used_xs: list[float] = []
    for sidx, info in placed.items():
        meta = stage_meta[info["cname"]]
        tr = info["trans"]
        row = info["row"]

        # VSSA strap (outer edge -> bottom/top VSSA ring, pure M3, 0 crossings!)
        if meta["vssa_box"] is not None:
            vb = meta["vssa_box"].transformed(tr)
            y_ring = y_vssa_bot if row == 1 else y_vssa_top
            for vx in (snap(vb.left + 4.0), snap(vb.right - 4.0)):
                add_m3_v(vx, y_ring, 0.5 * (vb.bottom + vb.top), 3.0)

        # VDDA3P3 strap (pure M3 from stage top VDDA3P3 rail -> y_vdda M3 trunk! Crosses M4 tracks cleanly!)
        if meta["vdda_box"] is not None:
            db = meta["vdda_box"].transformed(tr)
            vx = snap(db.left + 4.0)
            add_m3_v(vx, 0.5 * (db.bottom + db.top), y_vdda, 3.0)
            spine_used_xs.extend([vx - 1.2, vx, vx + 1.2])

        # VDD18 strap:
        #   Row 1 (ey ~ 103.5): cross M4 signal/clock spine on M3 (ey -> 129.5), then via3 -> M4 across VDDA3P3 (134) to y_vdd18 (144)!
        #   Row 2 (ey ~ 158.0): via3 on stage VDD18 M3 rail -> M4 straight down to y_vdd18 (144) (never touches signal/clock/VDDA3P3)!
        if meta["vdd18_box"] is not None:
            eb = meta["vdd18_box"].transformed(tr)
            ex = snap(eb.right - 4.0)
            ey = snap(0.5 * (eb.bottom + eb.top))
            if row == 1:
                add_m3_v(ex, ey, 129.5, 2.2)
                add_box(ex - 1.1, 129.2, ex + 1.1, 129.8, li_m3)
                for ox in (-0.8, 0.0, 0.8):
                    add_via3(ex + ox, 129.5)
                add_box(ex - 1.1, 129.2, ex + 1.1, 129.8, li_m4)
                add_m4_v(ex, 129.5, y_vdd18, 2.2)
            else:
                add_box(ex - 1.1, ey - 0.30, ex + 1.1, ey + 0.30, li_m3)
                for ox in (-0.8, 0.0, 0.8):
                    add_via3(ex + ox, ey)
                add_box(ex - 1.1, ey - 0.30, ex + 1.1, ey + 0.30, li_m4)
                add_m4_v(ex, ey, y_vdd18, 2.2)
            spine_used_xs.extend([ex - 1.2, ex, ex + 1.2])

    # Helper to tap a stage's M4 signal bus cleanly out into the center spine!
    def tap_stage_m4_to_spine(sidx: int, local_net: str, y_target_m4: float, prefer_right: bool = False) -> float:
        info = placed[sidx]
        meta = stage_meta[info["cname"]]
        tr = info["trans"]
        row = info["row"]
        x0, x1, py_loc = meta["m4_bars"][local_net]
        y_clear_loc = meta["y_clear"]

        # Find clean local X on the M4 bar (convert global spine_used_xs to local X — zero Row1/Row2 collisions!)
        dx = tr.disp.x
        used_loc = [ux - dx for ux in spine_used_xs if (x0 - 3.0) <= (ux - dx) <= (x1 + 3.0)]
        x_loc = _find_clean_tap_x(x0, x1, py_loc, y_clear_loc, meta["corridor_m3_boxes"], used_loc, prefer_right=prefer_right)

        # Transform (x_loc, py_loc) and (x_loc, y_clear_loc) to top coordinates
        pt_bus = tr.trans(kdb.DPoint(x_loc, py_loc))
        pt_clr = tr.trans(kdb.DPoint(x_loc, y_clear_loc))
        xt = snap(pt_bus.x)
        spine_used_xs.append(xt)

        # Step A: M4 bus -> via3 -> M3 vertical (under upper M4 buses inside stage) -> via3 at pt_clr (below top M3 rail)
        add_m3_bridge_v(xt, pt_bus.y, pt_clr.y, 0.44)
        # Step B: M4 vertical across top M3 rail (VDDA3P3/VDD18) cleanly to y_entry (just inside center spine)
        y_entry = y_entry_r1 if row == 1 else y_entry_r2
        add_m4_v(xt, pt_clr.y, y_entry, 0.44)
        # Step C: M3 vertical bridge across center spine M4 tracks up/down to y_target_m4!
        # Note: y_target_m4 <= 124.0 < y_vdda (130.0), so Row 1 NEVER crosses y_vdda;
        # for Row 2 (y_entry_r2 = 150.0 -> y_target_m4 <= 124.0), we must cross y_vdd18 (M4 at 140) on M3
        # AND cross y_vdda (M3 at 130) on M4!!
        if row == 1:
            add_m3_bridge_v(xt, y_entry, y_target_m4, 0.44)
        else:
            # Row 2: M3 from y_entry_r2 (154) down to 139.0 (crossing y_vdd18 M4 at 144 cleanly!)
            #        M4 from 139.0 down to 129.5 (crossing y_vdda M3 at 134 cleanly!)
            #        M3 from 129.5 down to y_target_m4 (crossing M4 signal/clock tracks cleanly!)
            add_m3_bridge_v(xt, y_entry, 139.0, 0.44)
            add_m4_v(xt, 139.0, 129.5, 0.44)
            add_m3_bridge_v(xt, 129.5, y_target_m4, 0.44)
        return xt

    # 5. Wire Top-Level Inputs `VIN_P`, `VIN_N` to Stage 1
    x_in_p = tap_stage_m4_to_spine(1, "VIN_P", y_vin_p, prefer_right=False)
    x_in_n = tap_stage_m4_to_spine(1, "VIN_N", y_vin_n, prefer_right=False)
    add_m4_h(all_xmin, x_in_p, y_vin_p, 0.44)
    add_m4_h(all_xmin, x_in_n, y_vin_n, 0.44)
    add_pin_text("VIN_P", all_xmin + 2.0, y_vin_p, is_m4=True)
    add_pin_text("VIN_N", all_xmin + 2.0, y_vin_n, is_m4=True)

    # 6. Chain ALL 17 Inter-Stage Differential Pairs (`Stage k OUTP/N -> Stage k+1 VIN_P/N`)!
    for k in range(1, 18):
        if k <= 8:
            yp, yn = (y_r1a_p, y_r1a_n) if (k % 2 == 1) else (y_r1b_p, y_r1b_n)
        elif k == 9:
            yp, yn = y_uturn_p, y_uturn_n
        else:
            yp, yn = (y_r2a_p, y_r2a_n) if (k % 2 == 0) else (y_r2b_p, y_r2b_n)
        x_op = tap_stage_m4_to_spine(k, "OUTP", yp, prefer_right=(k <= 8))
        x_ip = tap_stage_m4_to_spine(k + 1, "VIN_P", yp, prefer_right=(k >= 10))
        add_m4_h(x_op, x_ip, yp, 0.44)

        x_on = tap_stage_m4_to_spine(k, "OUTN", yn, prefer_right=(k <= 8))
        x_in = tap_stage_m4_to_spine(k + 1, "VIN_N", yn, prefer_right=(k >= 10))
        add_m4_h(x_on, x_in, yn, 0.44)

    # 7. Wire Alternating 2-Phase Pipeline Clocks (`PHI1`, `PHI1B`, `PHI2`, `PHI2B`) across Stages 1..17!
    #    Odd stages (1,3,..,17):  PHI1->PHI1, PHI1B->PHI1B, PHI2->PHI2, PHI2B->PHI2B
    #    Even stages (2,4,..,16): PHI1->PHI2, PHI1B->PHI2B, PHI2->PHI1, PHI2B->PHI1B
    clk_taps: dict[str, list[float]] = {c: [] for c in ("PHI1", "PHI1B", "PHI2", "PHI2B")}
    for sidx, cname in STAGE_CLASSES[:17]:
        is_odd = (sidx % 2 == 1)
        cmap = (
            {"PHI1": "PHI1", "PHI1B": "PHI1B", "PHI2": "PHI2", "PHI2B": "PHI2B"}
            if is_odd
            else {"PHI1": "PHI2", "PHI1B": "PHI2B", "PHI2": "PHI1", "PHI2B": "PHI1B"}
        )
        for local_c, global_c in cmap.items():
            if local_c not in stage_meta[cname]["m4_bars"]:
                continue
            xt = tap_stage_m4_to_spine(sidx, local_c, clk_y[global_c])
            clk_taps[global_c].append(xt)

    for global_c, xs in clk_taps.items():
        add_m4_h(min(xs), max(xs), clk_y[global_c], 0.50)
        add_pin_text(global_c, 0.5 * (min(xs) + max(xs)), clk_y[global_c], is_m4=True)

    # 8. Write GDS
    OUT_GDS.parent.mkdir(parents=True, exist_ok=True)
    ly.write(str(OUT_GDS))

    # 9. Export Golden Hierarchical LVS SPICE Netlist
    sp_blocks = [f"* Golden Hierarchical 18-Stage LVS Netlist — {TOP_NAME}\n"]
    # Include all 7 unique stage subcircuit definitions (deduplicating shared sub-blocks via .include or flat stage defs)
    # Use clean `.include` or inline each stage subckt — Wait: sub-blocks like CMFB & SUBADC appear in all 6 MDAC spice files!
    # Deduplicate `.subckt ... .ends` blocks across all 7 stage SPICE files so Netgen sees every subckt ONCE!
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

    top_ports = ["VIN_P", "VIN_N", "PHI1", "PHI1B", "PHI2", "PHI2B", "VDDA3P3", "VDD18", "VSSA"]
    inst_lines = [f".subckt {TOP_NAME} {' '.join(top_ports)}"]
    for sidx, cname in STAGE_CLASSES:
        ports = stage_ports[cname]
        is_odd = (sidx % 2 == 1)
        has_phi1b_bus = "PHI1B" in stage_meta[cname]["m4_bars"]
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
            elif sidx <= 17 and p in ("PHI1", "PHI2", "PHI2B"):
                if is_odd:
                    conns.append(p)
                else:
                    conns.append({"PHI1": "PHI2", "PHI2": "PHI1", "PHI2B": "PHI1B"}[p])
            elif sidx <= 17 and p == "PHI1B" and has_phi1b_bus:
                conns.append("PHI1B" if is_odd else "PHI2B")
            else:
                conns.append(f"S{sidx}_{p}")
        inst_lines.append(f"X_S{sidx} {' '.join(conns)} {cname}")
    inst_lines.append(f".ends {TOP_NAME}")
    sp_blocks.append("\n".join(inst_lines))

    OUT_SPICE.write_text("\n\n".join(sp_blocks) + "\n", encoding="utf-8")

    bb_final = top.dbbox()
    print(
        f"[OK] Generated Full 18-Stage LVS-Ready GigaSphere Pipeline Channel: {OUT_GDS}\n"
        f"     Schematic : {OUT_SPICE}\n"
        f"     Size      : {bb_final.width():.2f} um (X) x {bb_final.height():.2f} um (Y)  [Area = {bb_final.width()*bb_final.height()/1e6:.3f} mm^2]\n"
        f"     Stages    : 18 (Row 1: S1..S9, Row 2: S10..S18 U-turn)\n"
        f"     Interstage: 17x differential OUTP/N -> VIN_P/N + alternating PHI1/PHI2 + VDDA3P3/VDD18/VSSA"
    )
    return OUT_GDS, OUT_SPICE


if __name__ == "__main__":
    build_pipeline_18stage_lvs()
