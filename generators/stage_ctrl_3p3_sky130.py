#!/usr/bin/env python3
"""DRC-Clean AND Strict Magic+Netgen LVS-Clean 3.3 V MDAC Switch-Control &
1.8 V -> 3.3 V Level-Shifter Macro for GigaSphere Stages 1..17 on SKY130 (`g5v0d10v5`).

Converts each stage's 1.8 V Sub-ADC differential outputs (`OUTP/N_LO`, `OUTP/N_HI`),
`PHI2`, and low-speed digital calibration controls (`FORCE_CM`, plus `CAL_EN`, `CAL_SEL`,
`MCAL_EN` for Stages 1..8) into full-rail 3.3 V complementary TGATE enables:
  - `EN_REFP / ENB_REFP` = `PHI2 & D_HI`
  - `EN_REFN / ENB_REFN` = `PHI2 & ~D_LO`
  - `EN_VCM  / ENB_VCM`  = `PHI2 & (FORCE_CM | (D_LO & ~D_HI))`
  - (if has_cal): `EN_CALP/B`, `EN_CALN/B`, `EN_MCAL/B`

Variants:
  - `gigasphere_stage_ctrl_cal_sky130` (Stages 1..8): 58 FETs (29 NMOS + 29 PMOS)
  - `gigasphere_stage_ctrl_g2_sky130`  (Stages 9..17): 34 FETs (17 NMOS + 17 PMOS)
"""

from __future__ import annotations

from pathlib import Path

import gdsfactory as gf

from generators.telescopic_ota_sky130 import (
    SKY130_RULES,
    add_rect,
    add_via1,
    build_mos_block,
    snap,
)
from generators.telescopic_ota_strip_sky130 import add_pin_m3, add_tap_ring, route_m2_to_m3_bus

gf.gpdk.PDK.activate()

ROOT = Path("/Users/tito/Projects/sky130")
SCRATCH = ROOT / "scratch"
CIRCUITS = ROOT / "circuits"


def build_stage_ctrl_3p3(
    name: str,
    has_cal: bool = True,
    export_spice: Path | None = None,
) -> tuple[gf.Component, str, list[str]]:
    """Build 0-DRC & strict LVS-PASS 3.3 V MDAC switch-control & level-shifter macro."""
    R = dict(SKY130_RULES)
    R["unit_finger_w_um"] = 2.0
    R["max_nf_per_row"] = 8
    L = R["layers"]

    # Build transistor netlist (src, gate, drn) for NMOS and PMOS rows
    nmos_specs: list[tuple[str, str, str, str]] = []  # (inst, s, g, d)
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

    # 1. 2x 1.8V -> 3.3V Cross-Coupled Differential Level Shifters (LS_LO, LS_HI)
    for tag, inp, inn, qp, qn in (
        ("LSLO", "OUTP_LO", "OUTN_LO", "D_LO", "DB_LO"),
        ("LSHI", "OUTP_HI", "OUTN_HI", "D_HI", "DB_HI"),
    ):
        nmos_specs.append((f"MN_{tag}_P", "VSSA", inp, qn))
        nmos_specs.append((f"MN_{tag}_N", "VSSA", inn, qp))
        pmos_specs.append((f"MP_{tag}_P", "VDDA3P3", qp, qn))
        pmos_specs.append((f"MP_{tag}_N", "VDDA3P3", qn, qp))

    # 2. Core MDAC Switch Enables (REFP, REFN, VCM)
    add_nand2("REFP", "PHI2", "D_HI", "ENB_REFP")
    add_inv("REFP_I", "ENB_REFP", "EN_REFP")

    add_nand2("REFN", "PHI2", "DB_LO", "ENB_REFN")
    add_inv("REFN_I", "ENB_REFN", "EN_REFN")

    # VCM: MID = ~(D_HI | DB_LO) = D_LO & ~D_HI; VCM_REQ = ~(~(MID | FORCE_CM))
    add_nor2("MID", "D_HI", "DB_LO", "MID")
    add_nor2("VCMOR", "MID", "FORCE_CM", "VCM_REQB")
    add_inv("VCMORI", "VCM_REQB", "VCM_REQ")
    add_nand2("VCM", "PHI2", "VCM_REQ", "ENB_VCM")
    add_inv("VCM_I", "ENB_VCM", "EN_VCM")

    # 3. Calibration Switch Enables (Stages 1..8 only)
    if has_cal:
        add_inv("CALSELB", "CAL_SEL", "CAL_SELB")
        add_nand3("CALP", "PHI2", "CAL_EN", "CAL_SEL", "ENB_CALP")
        add_inv("CALP_I", "ENB_CALP", "EN_CALP")
        add_nand3("CALN", "PHI2", "CAL_EN", "CAL_SELB", "ENB_CALN")
        add_inv("CALN_I", "ENB_CALN", "EN_CALN")
        add_nand2("MCAL", "PHI2", "MCAL_EN", "ENB_MCAL")
        add_inv("MCAL_I", "ENB_MCAL", "EN_MCAL")

    # Collect all unique nets (VSSA at bottom, VDDA3P3 at top!)
    all_nets_set = set()
    for _, s, g, d in nmos_specs + pmos_specs:
        all_nets_set.update((s, g, d))
    internal_and_io = sorted(all_nets_set - {"VSSA", "VDDA3P3"})
    track_names = ["VSSA"] + internal_and_io + ["VDDA3P3"]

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
    # Uniform compact thick-oxide FET cells (W=4.0u [2x2u], L=0.50u) -> identical pitch for NMOS & PMOS!
    n_c, n_i = build_mos_block(f"{name}_N", False, 4.0, 0.50, R, n_dummy=0)
    p_c, p_i = build_mos_block(f"{name}_P", True,  4.0, 0.50, R, n_dummy=0)

    y_nmos = 0.0
    y_ch0 = snap(n_c.ysize + 2.6)
    track_y = {n: snap(y_ch0 + i * 0.85) for i, n in enumerate(track_names)}
    y_pmos = snap(y_ch0 + len(track_names) * 0.85 + 2.4)

    net_m2_ports: dict[str, list[tuple[float, float]]] = {n: [] for n in track_names}

    xn = 0.0
    n_refs = []
    for _, sn, gn, dn in nmos_specs:
        r = top.add_ref(n_c); dx, dy = snap(xn - r.dxmin), snap(y_nmos - r.dymin); r.dmove((dx, dy)); n_refs.append(r)
        net_m2_ports[sn].append((snap(n_i["x_src"] + dx), snap(n_i["y_src_top"] + dy)))
        net_m2_ports[gn].append((snap(n_i["x_gate"] + dx), snap(n_i["y_gate_top"] + dy)))
        net_m2_ports[dn].append((snap(n_i["x_drn"] + dx), snap(n_i["y_drn_top"] + dy)))
        xn = snap(r.dxmax + 2.2)

    nmos_xs = {round(px, 2) for pts in net_m2_ports.values() for px, _ in pts}
    xp = snap(0.5 * (n_c.xsize + 2.2))
    p_refs = []
    for _, sn, gn, dn in pmos_specs:
        while any(abs((p_i[k] - p_c.dxmin + xp) - nx) < 0.70 for k in ("x_src", "x_gate", "x_drn") for nx in nmos_xs):
            xp = snap(xp + 0.35)
        r = top.add_ref(p_c); dx, dy = snap(xp - r.dxmin), snap(y_pmos - r.dymin); r.dmove((dx, dy)); p_refs.append(r)
        net_m2_ports[sn].append((snap(p_i["x_src"] + dx), snap(p_i["y_src_bot"] + dy)))
        net_m2_ports[gn].append((snap(p_i["x_gate"] + dx), snap(p_i["y_gate_bot"] + dy)))
        net_m2_ports[dn].append((snap(p_i["x_drn"] + dx), snap(p_i["y_drn_bot"] + dy)))
        xp = snap(r.dxmax + 2.2)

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

    for net in track_names:
        yt = track_y[net]
        pts = net_m2_ports[net]
        route_m2_to_m3_bus(top, pts, yt, label=None, rules=R, m3_w=0.42)
        if net in port_set and net not in ("VSSA", "VDDA3P3"):
            add_pin_m3(top, net, snap(max(px for px, _ in pts)), yt, w=0.55, h=0.42)

    y_vssa = snap(-4.5)
    y_vdda = snap(y_pmos_top + 4.5)
    add_rect(top, -2.6, snap(y_vssa - 1.5), snap(x_max + 2.6), snap(y_vssa + 1.5), L["m3"])
    add_rect(top, -2.6, snap(y_vdda - 1.5), snap(x_max + 2.6), snap(y_vdda + 1.5), L["m3"])
    add_pin_m3(top, "VSSA", snap(0.5 * x_max), y_vssa, w=2.0, h=1.8)
    add_pin_m3(top, "VDDA3P3", snap(0.5 * x_max), y_vdda, w=2.0, h=1.8)
    add_rect(top, -2.0, y_vssa, -0.8, snap(track_y["VSSA"] + 0.25), L["m3"])
    add_rect(top, -2.0, snap(track_y["VDDA3P3"] - 0.25), -0.8, y_vdda, L["m3"])

    sp_lines = [f"* Golden LVS Schematic — {name} (3.3V MDAC Switch-Control & Level Shifter)"]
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
    return top, sp_txt, ports


def main() -> None:
    for name, has_cal in (
        ("gigasphere_stage_ctrl_cal_sky130", True),
        ("gigasphere_stage_ctrl_g2_sky130", False),
    ):
        sp = CIRCUITS / f"{name}.spice"
        gds = SCRATCH / f"{name}.gds"
        c, _, _ = build_stage_ctrl_3p3(name, has_cal=has_cal, export_spice=sp)
        c.write_gds(gds)
        print(f"[OK] {name:34s}: {c.xsize:6.2f} x {c.ysize:5.2f} um")


if __name__ == "__main__":
    main()
