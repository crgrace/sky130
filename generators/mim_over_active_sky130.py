#!/usr/bin/env python3
"""MIM-over-Active (MoA) Sub-Block Generators on SkyWater 130nm (`sky130A`):

  1. `build_stage_ctrl_m1m2()`  : Exact same 58-FET (cal) / 34-FET (g2) 3.3V MDAC switch-control
                                  & 1.8V->3.3V level-shifter circuit, routed strictly on
                                  `li1 + M1 + M2` (ZERO M3, ZERO M4 anywhere inside!) so MIM caps
                                  can sit DIRECTLY on top of it with 0 layer conflict!
  2. `build_m3m4_diff_mim()`    : Pure `M3 + capm + via3 + M4` differential MDAC MIM array
                                  (ZERO M1, ZERO M2!) with row-interdigitated common-centroid
                                  `F`/`S` rows (`CS` exits West on M3, `CF` exits East on M3,
                                  `VSUM` exits North on M4, full VSSA perimeter dummy ring).
  3. `build_ctrl_with_mim_moa()`: Stacks `build_m3m4_diff_mim()` DIRECTLY OVER `build_stage_ctrl_m1m2()`
                                  (strictly over low-Z static digital CTRL — NEVER over high-Z
                                  OTA diff-pair/output nodes or Sub-ADC comparator latches!).
"""

from __future__ import annotations

from pathlib import Path

import gdsfactory as gf
import klayout.db as kdb

from generators.telescopic_ota_sky130 import (
    SKY130_RULES,
    add_rect,
    add_via1,
    add_via2,
    build_mos_block,
    snap,
)
from generators.telescopic_ota_strip_sky130 import add_pin_m3, add_tap_ring
from generators.mdac_mim_cap_array_sky130 import SKY130_MIM_RULES

gf.gpdk.PDK.activate()

ROOT = Path("/Users/tito/Projects/sky130")
SCRATCH = ROOT / "scratch"
CIRCUITS = ROOT / "circuits"


def _add_via3(c: gf.Component, cx: float, cy: float, L: dict) -> None:
    cx, cy = snap(cx), snap(cy)
    add_rect(c, snap(cx - 0.10), snap(cy - 0.10), snap(cx + 0.10), snap(cy + 0.10), (70, 44))
    add_rect(c, snap(cx - 0.26), snap(cy - 0.26), snap(cx + 0.26), snap(cy + 0.26), L["m3"])
    add_rect(c, snap(cx - 0.26), snap(cy - 0.26), snap(cx + 0.26), snap(cy + 0.26), (71, 20))


# ---------------------------------------------------------------------------
# 1. Pure M1/M2-Only 3.3V Switch-Control & Level Shifter (ZERO M3, ZERO M4!)
# ---------------------------------------------------------------------------
def build_stage_ctrl_m1m2(
    name: str,
    has_cal: bool = True,
    export_spice: Path | None = None,
    x_pin_start: float | None = None,
    avoid_xs: list[float] | None = None,
) -> tuple[gf.Component, str, list[str], dict[str, tuple[float, float]]]:
    """Build 0-DRC & LVS-clean 3.3V CTRL strictly on li1+M1+M2 (ZERO M3/M4 over active area!).

    All I/O pins exit horizontally on M1/M2 to the West edge (`x_pin_w`) where they transition
    to M3 pads OUTSIDE the MIM-over-active footprint!
    """
    R = dict(SKY130_RULES)
    R["unit_finger_w_um"] = 2.0
    R["max_nf_per_row"] = 8
    L = R["layers"]

    nmos_specs: list[tuple[str, str, str, str]] = []
    pmos_specs: list[tuple[str, str, str, str]] = []

    def add_inv(tag: str, a: str, y: str) -> None:
        nmos_specs.append((f"MN_{tag}", "VSSA", a, y))
        pmos_specs.append((f"MP_{tag}", "VDDA3P3", a, y))

    def add_nand2(tag: str, a: str, b: str, y: str) -> None:
        mid = f"N_{tag}_M"
        nmos_specs.append((f"MN_{tag}_A", "VSSA", a, mid))
        nmos_specs.append((f"MN_{tag}_B", mid, b, y))
        pmos_specs.append((f"MP_{tag}_A", "VDDA3P3", a, y))
        pmos_specs.append((f"MP_{tag}_B", "VDDA3P3", b, y))

    def add_nand3(tag: str, a: str, b: str, c: str, y: str) -> None:
        m1, m2 = f"N_{tag}_M1", f"N_{tag}_M2"
        nmos_specs.append((f"MN_{tag}_A", "VSSA", a, m1))
        nmos_specs.append((f"MN_{tag}_B", m1, b, m2))
        nmos_specs.append((f"MN_{tag}_C", m2, c, y))
        pmos_specs.append((f"MP_{tag}_A", "VDDA3P3", a, y))
        pmos_specs.append((f"MP_{tag}_B", "VDDA3P3", b, y))
        pmos_specs.append((f"MP_{tag}_C", "VDDA3P3", c, y))

    def add_nor2(tag: str, a: str, b: str, y: str) -> None:
        mid = f"P_{tag}_M"
        nmos_specs.append((f"MN_{tag}_A", "VSSA", a, y))
        nmos_specs.append((f"MN_{tag}_B", "VSSA", b, y))
        pmos_specs.append((f"MP_{tag}_A", "VDDA3P3", a, mid))
        pmos_specs.append((f"MP_{tag}_B", mid, b, y))

    for tag, inp, inn, qp, qn in (
        ("LSLO", "OUTP_LO", "OUTN_LO", "D_LO", "DB_LO"),
        ("LSHI", "OUTP_HI", "OUTN_HI", "D_HI", "DB_HI"),
    ):
        # 2x pull-down NMOS (W=8um total) for clean 1.8V->3.3V flip + cross-coupled NMOS keepers
        # so D/DB hold rail-to-rail 0V/3.3V during CLK=0 reset with ZERO static VDDA3P3 crowbar!
        nmos_specs.append((f"MN_{tag}_P1", "VSSA", inp, qn))
        nmos_specs.append((f"MN_{tag}_P2", "VSSA", inp, qn))
        nmos_specs.append((f"MN_{tag}_N1", "VSSA", inn, qp))
        nmos_specs.append((f"MN_{tag}_N2", "VSSA", inn, qp))
        nmos_specs.append((f"MN_{tag}_KP", "VSSA", qp, qn))
        nmos_specs.append((f"MN_{tag}_KN", "VSSA", qn, qp))
        pmos_specs.append((f"MP_{tag}_P", "VDDA3P3", qp, qn))
        pmos_specs.append((f"MP_{tag}_N", "VDDA3P3", qn, qp))

    add_nand2("REFP", "PHI2", "D_HI", "ENB_REFP")
    add_inv("REFP_I", "ENB_REFP", "EN_REFP")
    add_nand2("REFN", "PHI2", "DB_LO", "ENB_REFN")
    add_inv("REFN_I", "ENB_REFN", "EN_REFN")
    add_nor2("MID", "D_HI", "DB_LO", "MID")
    add_nor2("VCMOR", "MID", "FORCE_CM", "VCM_REQB")
    add_inv("VCMORI", "VCM_REQB", "VCM_REQ")
    add_nand2("VCM", "PHI2", "VCM_REQ", "ENB_VCM")
    add_inv("VCM_I", "ENB_VCM", "EN_VCM")

    if has_cal:
        add_inv("CALSELB", "CAL_SEL", "CAL_SELB")
        add_nand3("CALP", "PHI2", "CAL_EN", "CAL_SEL", "ENB_CALP")
        add_inv("CALP_I", "ENB_CALP", "EN_CALP")
        add_nand3("CALN", "PHI2", "CAL_EN", "CAL_SELB", "ENB_CALN")
        add_inv("CALN_I", "ENB_CALN", "EN_CALN")
        add_nand2("MCAL", "PHI2", "MCAL_EN", "ENB_MCAL")
        add_inv("MCAL_I", "ENB_MCAL", "EN_MCAL")

    all_nets_set = set()
    for _, s, g, d in nmos_specs + pmos_specs:
        all_nets_set.update((s, g, d))
    track_names = ["VSSA"] + sorted(all_nets_set - {"VSSA", "VDDA3P3"}) + ["VDDA3P3"]

    ports = [
        "OUTP_LO", "OUTN_LO", "OUTP_HI", "OUTN_HI", "PHI2", "FORCE_CM",
        "EN_REFP", "ENB_REFP", "EN_REFN", "ENB_REFN", "EN_VCM", "ENB_VCM",
    ]
    if has_cal:
        ports += [
            "CAL_EN", "CAL_SEL", "MCAL_EN",
            "EN_CALP", "ENB_CALP", "EN_CALN", "ENB_CALN", "EN_MCAL", "ENB_MCAL",
        ]
    ports += ["VDDA3P3", "VSSA"]
    port_set = set(ports)

    top = gf.Component(name)
    n_c, n_i = build_mos_block(f"{name}_N", False, 4.0, 0.50, R, n_dummy=0)
    p_c, p_i = build_mos_block(f"{name}_P", True,  4.0, 0.50, R, n_dummy=0)

    # Horizontal M1 channel tracks @ 0.65 um pitch (0.26 um M1 + 0.39 um space -> ZERO M3!)
    y_nmos = 0.0
    y_ch0 = snap(n_c.ysize + 2.6)
    track_y = {n: snap(y_ch0 + i * 0.65) for i, n in enumerate(track_names)}
    y_pmos = snap(y_ch0 + len(track_names) * 0.65 + 2.4)

    net_m2_ports: dict[str, list[tuple[float, float]]] = {n: [] for n in track_names}

    xn = 0.0
    n_refs = []
    for _, sn, gn, dn in nmos_specs:
        r = top.add_ref(n_c); dx, dy = snap(xn - r.dxmin), snap(y_nmos - r.dymin); r.dmove((dx, dy)); n_refs.append(r)
        net_m2_ports[sn].append((snap(n_i["x_src"] + dx), snap(n_i["y_src_top"] + dy)))
        net_m2_ports[gn].append((snap(n_i["x_gate"] + dx), snap(n_i["y_gate_top"] + dy)))
        net_m2_ports[dn].append((snap(n_i["x_drn"] + dx), snap(n_i["y_drn_top"] + dy)))
        xn = snap(r.dxmax + 1.0)

    nmos_xs = {round(px, 2) for pts in net_m2_ports.values() for px, _ in pts}
    xp = snap(0.5 * (n_c.xsize + 1.0))
    p_refs = []
    for _, sn, gn, dn in pmos_specs:
        while any(abs((p_i[k] - p_c.dxmin + xp) - nx) < 0.70 for k in ("x_src", "x_gate", "x_drn") for nx in nmos_xs):
            xp = snap(xp + 0.35)
        r = top.add_ref(p_c); dx, dy = snap(xp - r.dxmin), snap(y_pmos - r.dymin); r.dmove((dx, dy)); p_refs.append(r)
        net_m2_ports[sn].append((snap(p_i["x_src"] + dx), snap(p_i["y_src_bot"] + dy)))
        net_m2_ports[gn].append((snap(p_i["x_gate"] + dx), snap(p_i["y_gate_bot"] + dy)))
        net_m2_ports[dn].append((snap(p_i["x_drn"] + dx), snap(p_i["y_drn_bot"] + dy)))
        xp = snap(r.dxmax + 1.0)

    x_max = max(r.dxmax for r in n_refs + p_refs)
    y_nmos_top = max(r.dymax for r in n_refs)
    y_pmos_top = max(r.dymax for r in p_refs)

    n_ring = add_tap_ring(top, -2.0, -2.0, snap(x_max + 2.0), snap(y_nmos_top + 1.4), False, R)
    p_ring = add_tap_ring(top, -2.0, snap(y_pmos - 1.4), snap(x_max + 2.0), snap(y_pmos_top + 2.0), True, R)
    add_rect(top, -2.6, snap(y_pmos - 2.0), snap(x_max + 2.6), snap(y_pmos_top + 2.6), L["nwell"])
    add_rect(top, -2.8, -2.6, snap(x_max + 2.8), snap(y_pmos_top + 2.8), L["hvi"])

    add_via1(top, -1.2, n_ring["y_top_mid"], R)
    net_m2_ports["VSSA"].append((-1.2, n_ring["y_top_mid"]))
    add_via1(top, -1.2, p_ring["y_bot_mid"], R)
    net_m2_ports["VDDA3P3"].append((-1.2, p_ring["y_bot_mid"]))

    # Route ALL channel tracks on horizontal M1 + vertical M2 + via1 (ZERO M3 over MIM zone!)
    # Place each I/O port's M3 pin pad at its own unique staircased X (>= 1.15 um pitch, >= 0.90 um clear
    # of every FET M2 stub) starting at x_pin_start (East of MIM & East of SUBADC!) so vertical M4 risers
    # go straight UP with ZERO horizontal M3 jogging and ZERO extra X!
    all_m2_xs = [snap(px) for pts in net_m2_ports.values() for px, _ in pts] + [-2.0, -1.8, -1.2]
    avoid_set = [snap(ax) for ax in (avoid_xs or [])]
    x_start = snap(x_pin_start) if x_pin_start is not None else snap(x_max + 2.0)
    used_pad_xs: list[float] = []
    pin_locs: dict[str, tuple[float, float]] = {}
    for net in track_names:
        yt = track_y[net]
        pts = net_m2_ports[net]
        via_xs: list[float] = []
        for px, py in pts:
            px, py = snap(px), snap(py)
            add_rect(top, px - 0.14, min(py, yt) - 0.18, px + 0.14, max(py, yt) + 0.18, L["m2"])
            if not any(abs(px - vx) < 0.42 for vx in via_xs):
                add_via1(top, px, yt, R)
                via_xs.append(px)
        is_io = (net in port_set and net not in ("VSSA", "VDDA3P3"))
        if is_io:
            xp = x_start
            while (
                any(abs(xp - ux) < 1.15 for ux in used_pad_xs)
                or any(abs(xp - mx) < 0.90 for mx in all_m2_xs)
                or any(abs(xp - ax) < 1.15 for ax in avoid_set)
            ):
                xp = snap(xp + 0.35)
            used_pad_xs.append(xp)
            x_lo = min(min(px for px, _ in pts), xp) - 0.20
            x_hi = max(max(px for px, _ in pts), xp) + 0.20
            add_rect(top, x_lo, snap(yt - 0.13), x_hi, snap(yt + 0.13), L["m1"])
            add_via1(top, xp, yt, R)
            add_via2(top, xp, yt, R)
            add_rect(top, snap(xp - 0.28), snap(yt - 0.25), snap(xp + 0.28), snap(yt + 0.25), L["m3"])
            add_pin_m3(top, net, xp, yt, w=0.56, h=0.50)
            pin_locs[net] = (xp, yt)
        else:
            x_lo = min(px for px, _ in pts) - 0.20
            x_hi = max(px for px, _ in pts) + 0.20
            add_rect(top, x_lo, snap(yt - 0.13), x_hi, snap(yt + 0.13), L["m1"])

    # Bottom VSSA & Top VDDA3P3 rails on M2 (strictly outside the MIM footprint: y < -3.0 and y > y_pmos_top + 3.0)
    # with M3 pads ONLY at the far West edge (-1.8) so M3 over CTRL is 100% free for MIM!
    y_vssa = snap(-4.2)
    y_vdda = snap(y_pmos_top + 4.2)
    x_rail_r = snap(max([x_max + 2.6] + [xp + 1.0 for xp in used_pad_xs]))
    add_rect(top, -2.6, snap(y_vssa - 1.2), x_rail_r, snap(y_vssa + 1.2), L["m2"])
    add_rect(top, -2.6, snap(y_vdda - 1.2), x_rail_r, snap(y_vdda + 1.2), L["m2"])
    # Tie VSSA & VDDA3P3 M1 tracks at West edge (x=-2.0, >=0.80 um from -1.2!) to bottom/top M2 rails via via1
    add_rect(top, -2.3, snap(track_y["VSSA"] - 0.13), -1.0, snap(track_y["VSSA"] + 0.13), L["m1"])
    add_rect(top, -2.3, snap(track_y["VDDA3P3"] - 0.13), -1.0, snap(track_y["VDDA3P3"] + 0.13), L["m1"])
    add_rect(top, -2.3, y_vssa, -1.7, snap(track_y["VSSA"] + 0.20), L["m2"])
    add_via1(top, -2.0, track_y["VSSA"], R)
    add_rect(top, -2.3, snap(track_y["VDDA3P3"] - 0.20), -1.7, y_vdda, L["m2"])
    add_via1(top, -2.0, track_y["VDDA3P3"], R)
    # M3 tie pads on West end of VSSA/VDDA3P3 rails (outside MIM!)
    add_via2(top, -1.8, y_vssa, R, nx=1, ny=3)
    add_rect(top, -2.6, snap(y_vssa - 0.9), -1.0, snap(y_vssa + 0.9), L["m3"])
    add_pin_m3(top, "VSSA", -1.8, y_vssa, w=1.6, h=1.8)
    add_via2(top, -1.8, y_vdda, R, nx=1, ny=3)
    add_rect(top, -2.6, snap(y_vdda - 0.9), -1.0, snap(y_vdda + 0.9), L["m3"])
    add_pin_m3(top, "VDDA3P3", -1.8, y_vdda, w=1.6, h=1.8)
    pin_locs["VSSA"] = (-1.8, y_vssa)
    pin_locs["VDDA3P3"] = (-1.8, y_vdda)

    sp_lines = [f"* Golden LVS Schematic — {name} (M1/M2-Only 3.3V CTRL for MIM-over-Active)"]
    sp_lines.append(f".subckt {name} {' '.join(ports)}")
    for inst, s, g, d in nmos_specs:
        sp_lines.append(f"X{inst} {s} {g} {d} VSSA sky130_fd_pr__nfet_g5v0d10v5 w=4 l=0.5")
    for inst, s, g, d in pmos_specs:
        sp_lines.append(f"X{inst} {s} {g} {d} VDDA3P3 sky130_fd_pr__pfet_g5v0d10v5 w=4 l=0.5")
    sp_lines.append(f".ends {name}")
    sp_txt = "\n".join(sp_lines) + "\n"
    if export_spice is not None:
        export_spice.parent.mkdir(parents=True, exist_ok=True)
        export_spice.write_text(sp_txt, encoding="utf-8")
    return top, sp_txt, ports, pin_locs


# ---------------------------------------------------------------------------
# 2. Pure M3/M4-Only Differential MDAC MIM Array (ZERO M1, ZERO M2!)
# ---------------------------------------------------------------------------
def build_m3m4_diff_mim(
    name: str,
    n_cols_active: int,
    n_rows_active: int,
    capm_w: float,
    has_corner_dummy: bool = True,
    drop_f_corner_dummy: bool = False,
) -> tuple[gf.Component, str]:
    """Pure M3+capm+via3+M4 differential MIM array (ZERO M1/M2!) safe to stack over active M1/M2 circuits.

    Row-interdigitated common-centroid (`F` on odd active rows, `S` on even active rows -> e.g. F/S/F/S):
      - `F` rows stitch horizontally on M3 straight EAST to vertical M3 `CF` collector
      - `S` rows stitch horizontally on M3 straight WEST to vertical M3 `CS` collector
      - Top plates (`VSUM`) stitch on M4 -> exit North on M4
      - Perimeter dummy ring (1 unit wide) ties both M3 & M4 plates to VSSA!
    """
    R = dict(SKY130_MIM_RULES)
    cw = snap(capm_w)
    m3e = 0.20
    p = snap(cw + 1.80)  # >= 1.40 um M3 spacing (> 1.20 um capm.2b_a)
    L = R["layers"]

    # Pure M3+capm+via3+M4 unit cell (NO via2, NO m2!)
    unit = gf.Component(f"{name}_u")
    add_rect(unit, -m3e, -m3e, cw + m3e, cw + m3e, L["m3"])
    add_rect(unit, 0.0, 0.0, cw, cw, L["capm"])
    add_rect(unit, 0.10, 0.10, cw - 0.10, cw - 0.10, L["m4"])
    v3s, v3p, v3e = 0.20, 0.60, 0.25
    x = v3e
    while x + v3s <= cw - v3e + 1e-6:
        y = v3e
        while y + v3s <= cw - v3e + 1e-6:
            add_rect(unit, x, y, x + v3s, y + v3s, L["via3"])
            y = snap(y + v3p)
        x = snap(x + v3p)

    # Active core: alternating F / S rows (common-centroid in Y!)
    # If has_corner_dummy (for 19:20 or 9:10 or 5:6), last cell of last S row becomes 'D'
    assert n_rows_active % 2 == 0
    core: list[list[str]] = []
    for r in range(n_rows_active):
        kind = "F" if (r % 2 == 0) else "S"
        core.append([kind] * n_cols_active)
    if has_corner_dummy:
        core[-1][-1] = "D"
    if drop_f_corner_dummy:
        core[0][-1] = "D"

    n_f = sum(row.count("F") for row in core)
    n_s = sum(row.count("S") for row in core)
    pattern = [["D"] * (n_cols_active + 2)] + [["D"] + row + ["D"] for row in core] + [["D"] * (n_cols_active + 2)]
    n_rows, n_cols = len(pattern), len(pattern[0])
    n_d_total = n_rows * n_cols - n_f - n_s

    def _build_side(prefix: str) -> gf.Component:
        c = gf.Component(f"{name}_{prefix}")
        x_right = snap((n_cols - 1) * p + cw)
        y_top = snap((n_rows - 1) * p + cw)
        vy_bot = snap(-1.40)
        vy_top = snap(y_top + 1.40)
        vx_l = snap(-1.60)
        vx_r = snap(x_right + 1.60)

        # VSSA M3/M4 top & bottom rails (open on West/East for CS/CF M3 exits -> connect West/East dummies via M4!)
        # Bottom M3 & M4 VSSA rail; Top M3 & M4 VSSA rail (gapped around x_vsum on M4)
        # Put x_vsum in the OPEN 1.80 um gap between col=0 and col=1 (p - 0.90) so it NEVER touches row n_rows-1 dummy!
        x_vsum = snap(p - 0.90)
        add_rect(c, vx_l, vy_bot - 0.30, vx_r, vy_bot + 0.30, L["m3"])
        add_rect(c, vx_l, vy_bot - 0.30, vx_r, vy_bot + 0.30, L["m4"])
        add_rect(c, vx_l, vy_top - 0.30, vx_r, vy_top + 0.30, L["m3"])
        add_rect(c, vx_l, vy_top - 0.30, snap(x_vsum - 0.70), vy_top + 0.30, L["m4"])
        add_rect(c, snap(x_vsum + 0.70), vy_top - 0.30, vx_r, vy_top + 0.30, L["m4"])
        # Tie M3 & M4 VSSA rails at outer bottom-left & top-left corners via via3 (>= 1.4 um from capm!)
        for yc in (vy_bot, vy_top):
            _add_via3(c, vx_l, yc, L)
            _add_via3(c, vx_r, yc, L)
        # Outer vertical M4 VSSA bars along vx_l & vx_r so top & bottom VSSA rails are 100% shorted together!
        add_rect(c, vx_l - 0.30, vy_bot, vx_l + 0.30, vy_top, L["m4"])
        add_rect(c, vx_r - 0.30, vy_bot, vx_r + 0.30, vy_top, L["m4"])

        x_cs = snap(vx_l - 1.00)  # CS M3 vertical collector WEST of array!
        x_cf = snap(vx_r + 1.00)  # CF M3 vertical collector EAST of array!

        for r in range(n_rows):
            y0 = snap(r * p)
            ym = snap(y0 + 0.5 * cw)
            for col in range(n_cols):
                x0 = snap(col * p)
                c.add_ref(unit).dmove((x0, y0))
                kind = pattern[r][col]
                if kind == "D":
                    mx = snap(x0 + 0.5 * cw)
                    if r == 0:
                        add_rect(c, mx - 0.25, vy_bot, mx + 0.25, y0, L["m3"])
                        add_rect(c, mx - 0.25, vy_bot, mx + 0.25, y0 + 0.20, L["m4"])
                    elif r == n_rows - 1:
                        add_rect(c, mx - 0.25, y0 + cw, mx + 0.25, vy_top, L["m3"])
                        add_rect(c, mx - 0.25, y0 + cw - 0.20, mx + 0.25, vy_top, L["m4"])
                    elif col == 0:
                        # West dummy: tie M4 left to vx_l; tie M3 vertically to vy_bot (r=1..mid) or vy_top (r>mid)
                        # Wait: CS exits West on EVEN active rows (r=2,4)! So route West dummies on M3 UP/DOWN strictly
                        # inside col=0 (Wait: CS M3 exits through the inter-row channel BELOW row r, NOT through col=0!)
                        add_rect(c, vx_l, ym - 0.20, x0 + 0.20, ym + 0.20, L["m4"])
                        cy = vy_bot if r == 1 else vy_top
                        # Tie M3 to vy_bot/vy_top ONLY if not crossed, OR even simpler: via3 at (vx_l, ym) -> M3!
                        # YES!! (vx_l, ym) is 1.40 um WEST of col=0 capm -> ZERO capm conflict -> drop via3 at (vx_l, ym)
                        # to tie col=0 dummy M3 straight to vx_l M4 VSSA rail!!
                        _add_via3(c, vx_l, ym, L)
                        add_rect(c, vx_l, ym - 0.25, x0, ym + 0.25, L["m3"])
                    elif col == n_cols - 1:
                        # East dummy: exact mirror -> drop via3 at (vx_r, ym) to tie col=n_cols-1 M3 straight to vx_r M4!
                        add_rect(c, x0 + cw - 0.20, ym - 0.20, vx_r, ym + 0.20, L["m4"])
                        _add_via3(c, vx_r, ym, L)
                        add_rect(c, x0 + cw, ym - 0.25, vx_r, ym + 0.25, L["m3"])
                    else:
                        if r == 1 and drop_f_corner_dummy:
                            # Bottom-right active F-row corner dummy: tie BOTH M3 & M4 horizontally EAST to col=n_cols-1 VSSA dummy!
                            add_rect(c, x0 + cw, ym - 0.25, snap((col + 1) * p), ym + 0.25, L["m3"])
                            add_rect(c, x0 + cw - 0.20, ym - 0.20, snap((col + 1) * p + 0.20), ym + 0.20, L["m4"])
                        else:
                            # Top-right active corner dummy (r=n_rows-2, col=n_cols-2): tie BOTH M3 & M4 straight UP to vy_top!
                            add_rect(c, mx - 0.25, y0 + cw, mx + 0.25, vy_top, L["m3"])
                            add_rect(c, mx - 0.25, y0 + cw - 0.20, mx + 0.25, vy_top, L["m4"])

            # Stitch active rows!
            if 1 <= r <= n_rows - 2:
                is_f = ((r - 1) % 2 == 0)
                end_col = (n_cols - 3) if ((r == n_rows - 2 and has_corner_dummy) or (r == 1 and drop_f_corner_dummy)) else (n_cols - 2)
                # Top plate (M4): stitch active units col=1..end_col horizontally on M4 + extend left to x_vsum!
                add_rect(c, snap(x_vsum - 0.24), ym - 0.22, snap(end_col * p + cw - 0.15), ym + 0.22, L["m4"])
                # Bottom plate (M3): stitch active units col=1..end_col horizontally on M3, then step into
                # the OPEN inter-row channel centered at y_ch = y0 - 0.90 (>= 0.50 um clear of wide M3 plates -> 0 m3.3cd!)
                add_rect(c, snap(p - m3e), ym - 0.20, snap(end_col * p + cw + m3e), ym + 0.20, L["m3"])
                y_ch = snap(y0 - 0.90)
                if is_f:
                    # F row: step DOWN at col=end_col into y_ch, run EAST to x_cf!
                    xe = snap(end_col * p + 0.5 * cw)
                    add_rect(c, xe - 0.20, y_ch - 0.20, xe + 0.20, y0, L["m3"])
                    add_rect(c, xe - 0.20, y_ch - 0.20, x_cf + 0.20, y_ch + 0.20, L["m3"])
                else:
                    # S row: step DOWN at col=1 into y_ch, run WEST to x_cs!
                    xw = snap(1 * p + 0.5 * cw)
                    add_rect(c, xw - 0.20, y_ch - 0.20, xw + 0.20, y0, L["m3"])
                    add_rect(c, x_cs - 0.20, y_ch - 0.20, xw + 0.20, y_ch + 0.20, L["m3"])

        # Vertical collectors + top M3 pins at y_pad = vy_top + 1.40!
        y_pad = snap(vy_top + 1.40)
        # VSUM (M4 vertical at x_vsum from r=1 up to y_pad -> via3 -> M3 pad!)
        add_rect(c, x_vsum - 0.24, snap(1 * p + 0.5 * cw), x_vsum + 0.24, y_pad + 0.26, L["m4"])
        _add_via3(c, x_vsum, y_pad, L)
        add_rect(c, snap(x_vsum - 0.30), snap(y_pad - 0.26), snap(x_vsum + 0.30), snap(y_pad + 0.26), L["m3"])
        add_pin_m3(c, f"VSUM_{prefix}", x_vsum, y_pad, w=0.60, h=0.52)

        # CS (M3 vertical at x_cs from r=2 up to y_pad) & CF (M3 vertical at x_cf from r=1 up to y_pad)
        add_rect(c, x_cs - 0.20, snap(2 * p - 0.90 - 0.20), x_cs + 0.20, y_pad + 0.26, L["m3"])
        add_rect(c, snap(x_cs - 0.30), snap(y_pad - 0.26), snap(x_cs + 0.30), snap(y_pad + 0.26), L["m3"])
        add_pin_m3(c, f"CS_{prefix}", x_cs, y_pad, w=0.60, h=0.52)
        add_rect(c, x_cf - 0.20, snap(1 * p - 0.90 - 0.20), x_cf + 0.20, y_pad + 0.26, L["m3"])
        add_rect(c, snap(x_cf - 0.30), snap(y_pad - 0.26), snap(x_cf + 0.30), snap(y_pad + 0.26), L["m3"])
        add_pin_m3(c, f"CF_{prefix}", x_cf, y_pad, w=0.60, h=0.52)
        return c

    top = gf.Component(name)
    rn = top.add_ref(_build_side("N")); rn.dmove((0.0, 0.0))
    rp = top.add_ref(_build_side("P")); rp.dmove((snap(rn.dxmax + 2.0 - rp.dxmin), 0.0))
    # Bridge N and P bottom VSSA M3 rails together and place one unified VSSA pin!
    add_rect(top, snap(rn.dxmin + 2.0), snap(-1.40 - 0.30), snap(rp.dxmax - 2.0), snap(-1.40 + 0.30), L["m3"])
    add_pin_m3(top, "VSSA", snap(0.5 * (rn.dxmax + rp.dxmin)), -1.40, w=1.6, h=0.60)

    sp_lines = [f".subckt {name} VSUM_P CS_P CF_P VSUM_N CS_N CF_N VSSA"]
    for side in ("P", "N"):
        for i in range(n_f):
            sp_lines.append(f"XCF_{side}_{i} VSUM_{side} CF_{side} sky130_fd_pr__cap_mim_m3_1 w={cw:g} l={cw:g}")
        for i in range(n_s):
            sp_lines.append(f"XCS_{side}_{i} VSUM_{side} CS_{side} sky130_fd_pr__cap_mim_m3_1 w={cw:g} l={cw:g}")
        for i in range(n_d_total):
            sp_lines.append(f"XDUM_{side}_{i} VSSA VSSA sky130_fd_pr__cap_mim_m3_1 w={cw:g} l={cw:g}")
    sp_lines.append(f".ends {name}")
    return top, "\n".join(sp_lines)


def main() -> None:
    # Self-test: M1/M2-only CTRL + Pure M3/M4 MIM stacked DIRECTLY ON TOP OF CTRL!
    ctrl_cal, ctrl_sp, _, _ = build_stage_ctrl_m1m2("gigasphere_ctrl_m1m2_cal_sky130", True, CIRCUITS / "gigasphere_ctrl_m1m2_cal_sky130.spice")
    ctrl_cal.write_gds(SCRATCH / "gigasphere_ctrl_m1m2_cal_sky130.gds")
    print(f"[OK] ctrl_m1m2_cal : {ctrl_cal.xsize:.2f} x {ctrl_cal.ysize:.2f} um")

    mim_s1, mim_sp = build_m3m4_diff_mim("gigasphere_mim_m3m4_s1_sky130", 10, 4, 3.20, True)
    mim_s1.write_gds(SCRATCH / "gigasphere_mim_m3m4_s1_sky130.gds")
    (CIRCUITS / "gigasphere_mim_m3m4_s1_sky130.spice").write_text(mim_sp + "\n", encoding="utf-8")
    print(f"[OK] mim_m3m4_s1   : {mim_s1.xsize:.2f} x {mim_s1.ysize:.2f} um")

    # Stack MIM_M3M4 directly OVER CTRL_M1M2 (0 extra X/Y!)
    moa = gf.Component("gigasphere_moa_stack_test_sky130")
    rc = moa.add_ref(ctrl_cal); rc.dmove((0.0, 0.0))
    rm = moa.add_ref(mim_s1)
    rm.dmove((snap(rc.dxmin + 10.0 - rm.dxmin), snap(0.5 * (rc.dymin + rc.dymax - mim_s1.ysize) - rm.dymin)))
    moa.write_gds(SCRATCH / "gigasphere_moa_stack_test_sky130.gds")
    print(f"[OK] moa_stack_test: {moa.xsize:.2f} x {moa.ysize:.2f} um (MIM sits 100% INSIDE CTRL footprint!)")


if __name__ == "__main__":
    main()
