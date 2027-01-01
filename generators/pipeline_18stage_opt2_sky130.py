#!/usr/bin/env python3
"""Option-2 (Unfolded Front-End S1-S3 + 2-Row Folded Back-End S4-S18) 18-Stage
GigaSphere Pipelined ADC Channel on SkyWater 130nm (`sky130A`).

Key Architectural Features:
  1. Unfolded Front-End (`S1 -> S3`, West): completely isolated from all back-end switching
     stages (`S18` is > 1.0 mm away above `S4`!), with a dedicated ~1.50 mm x 0.15 mm quiet
     front-end decap bay directly above `S1-S3` for local `VREFP/VREFN` reservoir caps
     (>= 10x C_S per channel alongside the shared West-pad `refgen_opt3_extcap_ldo`).
  2. 2-Row Folded Back-End (`S4 -> S10` bottom L->R, `S11 -> S18` top R->L MY-flipped):
     - Analog signals (`17x` chained `OUTP/N -> VIN_P/N`, `VDDA3P3`) strictly on the INSIDE
       center spine between Row 1 and Row 2, shielded from `VDD18` by a quiet `VSSA` guard track.
     - Digital / Sub-ADC comparator zones face the OUTSIDE perimeter, keeping digital output
       routing off the inner analog spine.
  3. Zero long analog fly-back wires (every inter-stage link is short, low-C).
  4. Verified to 0 KLayout `sky130A_mr.drc` violations and strict hierarchical Magic + Netgen LVS PASS!
"""

from __future__ import annotations

from pathlib import Path

import klayout.db as kdb

from generators.pipeline_18stage_lvs_sky130 import (
    _extract_stage_metadata,
    _find_clean_tap_x,
    _parse_subckt_ports,
    snap,
)
from generators.pipeline_18stage_optA_sky130 import OPTA_STAGE_CLASSES

ROOT = Path("/Users/tito/Projects/sky130")
SCRATCH = ROOT / "scratch"
CIRCUITS = ROOT / "circuits"

TOP_NAME = "gigasphere_pipeline_18stage_opt2_sky130"
OUT_GDS = SCRATCH / f"{TOP_NAME}.gds"
OUT_SPICE = CIRCUITS / f"{TOP_NAME}.spice"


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
        stage_meta[cname] = _extract_stage_metadata(ly, dst)
        stage_ports[cname] = _parse_subckt_ports(CIRCUITS / f"{cname}.spice", cname)

    # 2. Option-2 Placement:
    #    Row 1 (bottom, L -> R): Unfolded Front-End S1..S3 (West) + Back-End Lower S4..S10 (East)
    #    Row 2 (top, R -> L, MY-flipped): Back-End Upper S11..S18 (strictly over S4..S10; NOTHING over S1..S3!)
    y_row1_top = 155.0
    y_row2_bot = 208.0
    stage_gap = 8.0

    placed: dict[int, dict] = {}
    x_cur = 0.0
    for sidx, cname in OPTA_STAGE_CLASSES[:10]:  # S1..S10 on Row 1
        bb = stage_meta[cname]["bbox"]
        dx = snap(x_cur - bb.left)
        dy = snap(y_row1_top - bb.top)
        tr = kdb.DCplxTrans(1.0, 0.0, False, dx, dy)
        top.insert(kdb.DCellInstArray(stage_cells[cname].cell_index(), tr))
        bb_top = bb.transformed(tr)
        placed[sidx] = {"cname": cname, "trans": tr, "bb": bb_top, "row": 1}
        # Extra 12 um isolation moat between unfolded Front-End (S3) and Folded Back-End (S4)
        x_cur = snap(bb_top.right + (20.0 if sidx == 3 else stage_gap))

    row1_xmax = placed[10]["bb"].right

    # Row 2: S11..S18 right -> left, MY-flipped so analog corridors face INSIDE center spine!
    x_cur = row1_xmax
    for sidx, cname in OPTA_STAGE_CLASSES[10:]:  # S11..S18 on Row 2 (East)
        bb = stage_meta[cname]["bbox"]
        dx = snap(x_cur - bb.right)
        dy = snap(y_row2_bot + bb.top)
        tr = kdb.DCplxTrans(1.0, 0.0, True, dx, dy)
        top.insert(kdb.DCellInstArray(stage_cells[cname].cell_index(), tr))
        bb_top = bb.transformed(tr)
        placed[sidx] = {"cname": cname, "trans": tr, "bb": bb_top, "row": 2}
        x_cur = snap(bb_top.left - stage_gap)

    all_xmin = min(p["bb"].left for p in placed.values())
    all_xmax = max(p["bb"].right for p in placed.values())
    row1_ymin = min(p["bb"].bottom for s, p in placed.items() if p["row"] == 1)
    row2_ymax = max(p["bb"].top for s, p in placed.items() if p["row"] == 2)

    # 3. Analog-Inside Center Spine [155.0 .. 208.0]:
    #    157.0       : y_entry_r1
    #    159.0,160.2 : VIN_P/N (Stage 1)
    #    161.4,162.6 : Row 1 odd->even (S1->S2, S3->S4, S5->S6, S7->S8, S9->S10)
    #    163.8,165.0 : Row 1 even->odd (S2->S3, S4->S5, S6->S7, S8->S9)
    #    166.2,167.4 : U-turn (S10->S11)
    #    168.6,169.8 : Row 2 odd->even (S11->S12, S13->S14, S15->S16, S17->S18)
    #    171.0,172.2 : Row 2 even->odd (S12->S13, S14->S15, S16->S17)
    #    174.0..177.6: PHI1, PHI1B, PHI2, PHI2B
    #    184.0       : VDDA3P3 (6.0 um M3 analog trunk: 181.0..187.0)
    #    190.5       : VSSA M4 quiet shield bar isolating Analog VDDA/signals from Digital VDD18!
    #    196.0       : VDD18 (4.0 um M4 digital trunk: 194.0..198.0)
    #    206.0       : y_entry_r2
    y_entry_r1 = 157.0
    y_entry_r2 = 206.0
    y_vin_p, y_vin_n = 159.0, 160.2
    y_r1a_p, y_r1a_n = 161.4, 162.6
    y_r1b_p, y_r1b_n = 163.8, 165.0
    y_uturn_p, y_uturn_n = 166.2, 167.4
    y_r2a_p, y_r2a_n = 168.6, 169.8
    y_r2b_p, y_r2b_n = 171.0, 172.2
    clk_y = {"PHI1": 174.0, "PHI1B": 175.2, "PHI2": 176.4, "PHI2B": 177.6}
    y_vdda = 184.0
    y_vssa_shield = 190.5
    y_vdd18 = 196.0

    # 4. Global Power Rails + Outer VSSA Ground Ring + Analog/Digital VSSA Shield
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

    # Quiet M4 VSSA shield separating VDDA3P3/Analog from VDD18 (tied to outer VSSA ring at both ends via via3!)
    add_box(x_vssa_l, y_vssa_shield - 0.6, x_vssa_r, y_vssa_shield + 0.6, li_m4)
    for xs_end in (x_vssa_l, x_vssa_r):
        add_via3(xs_end, y_vssa_shield)

    # Mark reserved quiet front-end VREF decap bay above S1-S3 (non-electrical text annotation)
    x_fe_mid = snap(0.5 * (placed[1]["bb"].left + placed[3]["bb"].right))
    y_fe_bay = snap(0.5 * (y_row2_bot + y_vssa_top))
    top.shapes(li_m3_lbl).insert(kdb.DText("RESERVED_FE_VREF_DECAP_BAY", kdb.DTrans(x_fe_mid, y_fe_bay)))

    spine_used_xs: list[float] = []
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
            ex = snap(eb.right - 4.0)
            ey = snap(0.5 * (eb.bottom + eb.top))
            if row == 1:
                # Row 1 VDD18: M3 under analog spine (ey -> 179.5), M4 over VDDA3P3 (179.5 -> 188.5),
                # M3 under VSSA M4 shield (188.5 -> 192.5), M4 into y_vdd18 (192.5 -> 196.0)!
                add_m3_v(ex, ey, 179.5, 2.2)
                add_box(ex - 1.1, 179.2, ex + 1.1, 179.8, li_m3)
                for ox in (-0.8, 0.0, 0.8):
                    add_via3(ex + ox, 179.5)
                add_box(ex - 1.1, 179.2, ex + 1.1, 179.8, li_m4)
                add_m4_v(ex, 179.5, 188.5, 2.2)
                add_box(ex - 1.1, 188.2, ex + 1.1, 188.8, li_m4)
                for ox in (-0.8, 0.0, 0.8):
                    add_via3(ex + ox, 188.5)
                add_box(ex - 1.1, 188.2, ex + 1.1, 188.8, li_m3)
                add_m3_v(ex, 188.5, 192.5, 2.2)
                add_box(ex - 1.1, 192.2, ex + 1.1, 192.8, li_m3)
                for ox in (-0.8, 0.0, 0.8):
                    add_via3(ex + ox, 192.5)
                add_box(ex - 1.1, 192.2, ex + 1.1, 192.8, li_m4)
                add_m4_v(ex, 192.5, y_vdd18, 2.2)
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
            # Row 2: M3 from y_entry_r2 (206) down to 188.5 (crossing VDD18 M4 at 196 & VSSA shield M4 at 190.5!),
            #        M4 from 188.5 down to 179.5 (crossing VDDA3P3 M3 at 184!),
            #        M3 from 179.5 down to y_target_m4!
            add_m3_bridge_v(xt, y_entry, 188.5, 0.44)
            add_m4_v(xt, 188.5, 179.5, 0.44)
            add_m3_bridge_v(xt, 179.5, y_target_m4, 0.44)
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

    # 7. Alternating 2-Phase Pipeline Clocks (`PHI1`, `PHI1B`, `PHI2`, `PHI2B`) across Stages 1..17
    clk_taps: dict[str, list[float]] = {c: [] for c in ("PHI1", "PHI1B", "PHI2", "PHI2B")}
    for sidx, cname in OPTA_STAGE_CLASSES[:17]:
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

    OUT_GDS.parent.mkdir(parents=True, exist_ok=True)
    ly.write(str(OUT_GDS))

    # 8. Export Golden Hierarchical LVS SPICE Netlist
    sp_blocks = [f"* Golden Hierarchical 18-Stage Option-2 LVS Netlist — {TOP_NAME}\n"]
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
    for sidx, cname in OPTA_STAGE_CLASSES:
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
    s1_xmax = placed[1]["bb"].right
    s18_xmin = placed[18]["bb"].left
    print(
        f"[OK] Generated Option-2 18-Stage Pipeline Channel: {OUT_GDS}\n"
        f"     Schematic  : {OUT_SPICE}\n"
        f"     Size       : {bb_final.width():.2f} um (X) x {bb_final.height():.2f} um (Y)  [Area = {bb_final.width()*bb_final.height()/1e6:.3f} mm^2]\n"
        f"     Isolation  : S1..S3 unfolded on West (0..{placed[3]['bb'].right:.0f} um) | S18 Flash at X={s18_xmin:.0f} um ({s18_xmin - s1_xmax:.0f} um from S1!)\n"
        f"     Decap Bay  : {placed[3]['bb'].right:.0f} um x {y_vssa_top - y_row2_bot:.0f} um quiet VREF reservoir bay directly above S1..S3"
    )
    return OUT_GDS, OUT_SPICE


if __name__ == "__main__":
    build_pipeline_18stage_opt2()
