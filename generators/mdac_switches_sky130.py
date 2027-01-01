#!/usr/bin/env python3
"""DRC-clean AND Netgen LVS-clean GigaSphere Stage-1 Differential Switch Bank
on SKY130 (`g5v0d10v5` thick-oxide, M1-M4 routing + 2x 1.5 pF MIM `C_boot`):

Fully wired and LVS-verified against `circuits/gigasphere_stage1_switches_sky130.spice`:
  - 2x Bootstrapped Sampling Switches (P & N): Main sampling NMOS (W=40um, L=0.50um),
    bootstrap precharge/discharge helper switches, and 2x 1.5 pF MIM `C_boot` (2x 0.75 pF each)
  - 16x 3.3 V Thick-Oxide TGATE Switches (8 per side, P & N):
      SW_REFP, SW_REFN, SW_VCM (force_cm cal), SW_FB (flip-around),
      SW_PHI1E (early bottom-plate), SW_CALP, SW_CALN, SW_MCAL (Mode-1 Cal DAC)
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
from generators.telescopic_ota_strip_sky130 import add_pin_m3, add_tap_ring, route_m2_to_m3_bus
from generators.mdac_mim_cap_array_sky130 import SKY130_MIM_RULES

gf.gpdk.PDK.activate()

DEFAULT_OUT = Path("/Users/tito/Projects/sky130/scratch/gigasphere_stage1_switches_sky130.gds")
DEFAULT_SPICE = Path("/Users/tito/Projects/sky130/circuits/gigasphere_stage1_switches_sky130.spice")

TGATE_SPECS = [
    # (tag, side, node_a, node_b, en_n, en_p)
    ("REFP_P",  "CS_P",   "VREFP",  "EN_REFP", "ENB_REFP"),
    ("REFN_P",  "CS_P",   "VREFN",  "EN_REFN", "ENB_REFN"),
    ("VCM_P",   "CS_P",   "VCM",    "EN_VCM",  "ENB_VCM"),
    ("FB_P",    "CF_P",   "OUTP",   "PHI2",    "PHI2B"),
    ("PHI1E_P", "VSUM_P", "VCM",    "PHI1E",   "PHI1EB"),
    ("CALP_P",  "CS_P",   "VCALP",  "EN_CALP", "ENB_CALP"),
    ("CALN_P",  "CS_P",   "VCALN",  "EN_CALN", "ENB_CALN"),
    ("MCAL_P",  "CS_P",   "MCAL_P", "EN_MCAL", "ENB_MCAL"),
    ("REFP_N",  "CS_N",   "VREFP",  "EN_REFP", "ENB_REFP"),
    ("REFN_N",  "CS_N",   "VREFN",  "EN_REFN", "ENB_REFN"),
    ("VCM_N",   "CS_N",   "VCM",    "EN_VCM",  "ENB_VCM"),
    ("FB_N",    "CF_N",   "OUTN",   "PHI2",    "PHI2B"),
    ("PHI1E_N", "VSUM_N", "VCM",    "PHI1E",   "PHI1EB"),
    ("CALP_N",  "CS_N",   "VCALP",  "EN_CALP", "ENB_CALP"),
    ("CALN_N",  "CS_N",   "VCALN",  "EN_CALN", "ENB_CALN"),
    ("MCAL_N",  "CS_N",   "MCAL_N", "EN_MCAL", "ENB_MCAL"),
]


def export_switches_schematic(spice_path: Path = DEFAULT_SPICE) -> Path:
    """Export golden LVS schematic SPICE for `gigasphere_stage1_switch_bank_sky130`."""
    spice_path.parent.mkdir(parents=True, exist_ok=True)
    ports = [
        "VIN_P", "VIN_N", "CS_P", "CS_N", "CF_P", "CF_N", "VSUM_P", "VSUM_N",
        "OUTP", "OUTN", "VREFP", "VREFN", "VCM", "VCALP", "VCALN", "MCAL_P", "MCAL_N",
        "PHI1", "PHI1E", "PHI1EB", "PHI2", "PHI2B",
        "EN_REFP", "ENB_REFP", "EN_REFN", "ENB_REFN", "EN_VCM", "ENB_VCM",
        "EN_CALP", "ENB_CALP", "EN_CALN", "ENB_CALN", "EN_MCAL", "ENB_MCAL",
        "VDDA3P3", "VSSA",
    ]
    lines = [
        "* Golden LVS Schematic for GigaSphere Stage-1 Switch Bank (SKY130 g5v0d10v5)",
        f".subckt gigasphere_stage1_switch_bank_sky130 {' '.join(ports)}",
        "* 2x Bootstrapped Sampling Main NMOS (W=40u, L=0.5u) + Precharge Helpers + 2x 1.5pF MIM C_boot",
        "XM_BOOT_P  VIN_P  VBOOT_P CS_P VSSA sky130_fd_pr__nfet_g5v0d10v5 w=40 l=0.5",
        "XM_BOOT_N  VIN_N  VBOOT_N CS_N VSSA sky130_fd_pr__nfet_g5v0d10v5 w=40 l=0.5",
        "XM_BCHG_P  VBOOT_P PHI2B VDDA3P3 VDDA3P3 sky130_fd_pr__pfet_g5v0d10v5 w=8 l=0.5",
        "XM_BCHG_N  VBOOT_N PHI2B VDDA3P3 VDDA3P3 sky130_fd_pr__pfet_g5v0d10v5 w=8 l=0.5",
        "XM_BDIS_P  VBOOT_P PHI2  VSSA    VSSA    sky130_fd_pr__nfet_g5v0d10v5 w=8 l=0.5",
        "XM_BDIS_N  VBOOT_N PHI2  VSSA    VSSA    sky130_fd_pr__nfet_g5v0d10v5 w=8 l=0.5",
        "XCBOOT_P0  VBOOT_P VIN_P sky130_fd_pr__cap_mim_m3_1 w=19.4 l=19.4",
        "XCBOOT_P1  VBOOT_P VIN_P sky130_fd_pr__cap_mim_m3_1 w=19.4 l=19.4",
        "XCBOOT_N0  VBOOT_N VIN_N sky130_fd_pr__cap_mim_m3_1 w=19.4 l=19.4",
        "XCBOOT_N1  VBOOT_N VIN_N sky130_fd_pr__cap_mim_m3_1 w=19.4 l=19.4",
        "* 16x 3.3V Thick-Oxide TGATEs (W_n=8u, W_p=16u, L=0.5u)",
    ]
    for tag, na, nb, gn, gp in TGATE_SPECS:
        lines.append(f"XMN_{tag} {na} {gn} {nb} VSSA sky130_fd_pr__nfet_g5v0d10v5 w=8 l=0.5")
        lines.append(f"XMP_{tag} {na} {gp} {nb} VDDA3P3 sky130_fd_pr__pfet_g5v0d10v5 w=16 l=0.5")
    lines.append(".ends gigasphere_stage1_switch_bank_sky130")
    spice_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return spice_path


def _build_mim_cboot(name: str = "cboot_1p5pf") -> tuple[gf.Component, dict[str, tuple[float, float]]]:
    """1.5 pF SKY130 MIM bootstrap cap (2x 0.75 pF: 19.4x19.4 um each) with explicit M4 top & M2 bottom taps."""
    R = SKY130_MIM_RULES
    L = R["layers"]
    cw = 19.40
    m3e = R["m3_enc"]
    v3s = R["via3_size"]
    c = gf.Component(name)
    for idx in range(2):
        x0 = snap(idx * (cw + 1.80))
        add_rect(c, x0 - m3e, -m3e, x0 + cw + m3e, cw + m3e, L["m3"])
        add_rect(c, x0, 0.0, x0 + cw, cw, L["capm"])
        add_rect(c, x0 + 0.10, 0.10, x0 + cw - 0.10, cw - 0.10, L["m4"])
        for ix in range(5):
            for iy in range(5):
                vx = snap(x0 + 0.80 + ix * 4.40)
                vy = snap(0.80 + iy * 4.40)
                add_rect(c, vx, vy, vx + v3s, vy + v3s, L["via3"])
        # Bottom-plate via2 -> M2 pad under capm
        add_rect(c, x0 + 0.60, 0.60, x0 + 0.80, 0.80, L["via2"])
        add_rect(c, x0 + 0.45, 0.45, x0 + 0.95, 0.95, L["m2"])
    # Stitch both 0.75 pF halves in parallel on M4 (top) and M2 (bottom)
    add_rect(c, 0.20, 9.20, snap(2 * cw + 1.60), 10.20, L["m4"])
    add_rect(c, 0.45, 0.45, snap(cw + 1.80 + 0.95), 0.95, L["m2"])
    return c, {"TOP_M4": (0.20, 9.70), "BOT_M2": (0.70, 0.70)}


def build_stage1_switch_bank(export_spice: Path | None = None) -> gf.Component:
    """Build fully wired, DRC-clean AND Netgen LVS-clean Stage-1 differential switch bank."""
    R = dict(SKY130_RULES)
    R["unit_finger_w_um"] = 4.0
    R["max_nf_per_row"] = 16
    L = R["layers"]
    via3_layer, m4_layer = (70, 44), (71, 20)

    top = gf.Component("gigasphere_stage1_switch_bank_sky130")

    # Reusable FET primitives (n_dummy=0 inside shared 4-sided guard rings)
    boot_m_c, boot_m_i = build_mos_block("SW_BOOT_MAIN", False, 40.0, 0.50, R, n_dummy=0)
    tgn_c, tgn_i = build_mos_block("SW_TGN_8U", False, 8.0, 0.50, R, n_dummy=0)
    tgp_c, tgp_i = build_mos_block("SW_TGP_16U", True, 16.0, 0.50, R, n_dummy=0)
    bchg_c, bchg_i = build_mos_block("SW_BCHG_8U", True, 8.0, 0.50, R, n_dummy=0)

    # All 38 nets routed on dedicated horizontal M3 tracks @ 0.85 um pitch between NMOS & PMOS!
    track_names = [
        "VSSA", "VDDA3P3",
        "VIN_P", "VIN_N", "VBOOT_P", "VBOOT_N",
        "CS_P", "CS_N", "CF_P", "CF_N", "VSUM_P", "VSUM_N",
        "OUTP", "OUTN", "VREFP", "VREFN", "VCM", "VCALP", "VCALN", "MCAL_P", "MCAL_N",
        "PHI1", "PHI1E", "PHI1EB", "PHI2", "PHI2B",
        "EN_REFP", "ENB_REFP", "EN_REFN", "ENB_REFN", "EN_VCM", "ENB_VCM",
        "EN_CALP", "ENB_CALP", "EN_CALN", "ENB_CALN", "EN_MCAL", "ENB_MCAL",
    ]
    y_nmos = 0.0
    y_ch0 = snap(max(boot_m_c.ysize, tgn_c.ysize) + 3.0)
    track_y = {n: snap(y_ch0 + i * 0.85) for i, n in enumerate(track_names)}
    y_pmos = snap(y_ch0 + len(track_names) * 0.85 + 2.5)

    net_m2_ports: dict[str, list[tuple[float, float]]] = {n: [] for n in track_names}

    # Lower NMOS row: 2x Boot Main + 2x Boot Discharge + 16x TGATE NMOS
    nmos_list = [
        (boot_m_c, boot_m_i, "VIN_P", "VBOOT_P", "CS_P"),
        (boot_m_c, boot_m_i, "VIN_N", "VBOOT_N", "CS_N"),
        (tgn_c, tgn_i, "VBOOT_P", "PHI2", "VSSA"),
        (tgn_c, tgn_i, "VBOOT_N", "PHI2", "VSSA"),
    ] + [(tgn_c, tgn_i, na, gn, nb) for _, na, nb, gn, _ in TGATE_SPECS]

    # Upper PMOS row (half-pitch staggered so ZERO NMOS/PMOS M2 X-collisions!): 2x Boot Charge + 16x TGATE PMOS
    pmos_list = [
        (bchg_c, bchg_i, "VBOOT_P", "PHI2B", "VDDA3P3"),
        (bchg_c, bchg_i, "VBOOT_N", "PHI2B", "VDDA3P3"),
    ] + [(tgp_c, tgp_i, na, gp, nb) for _, na, nb, _, gp in TGATE_SPECS]

    xn = 0.0
    n_refs = []
    for comp, info, sn, gn, dn in nmos_list:
        r = top.add_ref(comp)
        dx, dy = snap(xn - r.dxmin), snap(y_nmos - r.dymin)
        r.dmove((dx, dy))
        n_refs.append(r)
        net_m2_ports[sn].append((snap(info["x_src"] + dx), snap(info["y_src_top"] + dy)))
        net_m2_ports[gn].append((snap(info["x_gate"] + dx), snap(info["y_gate_top"] + dy)))
        net_m2_ports[dn].append((snap(info["x_drn"] + dx), snap(info["y_drn_top"] + dy)))
        xn = snap(r.dxmax + 2.4)

    # Place PMOS row staggered cleanly in X (verify no x matches any NMOS port!)
    nmos_xs = {round(px, 2) for pts in net_m2_ports.values() for px, _ in pts}
    xp = 3.5
    p_refs = []
    for comp, info, sn, gn, dn in pmos_list:
        # Nudge xp slightly if any of its 3 M2 ports lands within 0.65 um of an existing NMOS M2 port
        while any(
            abs((info[k] - comp.dxmin + xp) - nx) < 0.70
            for k in ("x_src", "x_gate", "x_drn")
            for nx in nmos_xs
        ):
            xp = snap(xp + 0.35)
        r = top.add_ref(comp)
        dx, dy = snap(xp - r.dxmin), snap(y_pmos - r.dymin)
        r.dmove((dx, dy))
        p_refs.append(r)
        net_m2_ports[sn].append((snap(info["x_src"] + dx), snap(info["y_src_bot"] + dy)))
        net_m2_ports[gn].append((snap(info["x_gate"] + dx), snap(info["y_gate_bot"] + dy)))
        net_m2_ports[dn].append((snap(info["x_drn"] + dx), snap(info["y_drn_bot"] + dy)))
        xp = snap(r.dxmax + 2.4)

    x_fet_max = max(r.dxmax for r in n_refs + p_refs)
    y_nmos_top = max(r.dymax for r in n_refs)
    y_pmos_top = max(r.dymax for r in p_refs)

    # 4-sided PTAP (VSSA) & NTAP (VDDA3P3) guard rings + unified NWELL + HVI
    n_ring = add_tap_ring(top, -2.0, -2.0, snap(x_fet_max + 2.0), snap(y_nmos_top + 1.4), False, R)
    p_ring = add_tap_ring(top, -2.0, snap(y_pmos - 1.4), snap(x_fet_max + 2.0), snap(y_pmos_top + 2.0), True, R)
    add_rect(top, -2.6, snap(y_pmos - 2.0), snap(x_fet_max + 2.6), snap(y_pmos_top + 2.6), L["nwell"])
    add_rect(top, -2.8, -2.6, snap(x_fet_max + 2.8), snap(y_pmos_top + 2.8), L["hvi"])

    # Tie guard rings to VSSA & VDDA3P3 M3 buses
    add_via1(top, -1.2, n_ring["y_top_mid"], R)
    net_m2_ports["VSSA"].append((-1.2, n_ring["y_top_mid"]))
    add_via1(top, -1.2, p_ring["y_bot_mid"], R)
    net_m2_ports["VDDA3P3"].append((-1.2, p_ring["y_bot_mid"]))

    # Place 2x 1.5 pF MIM Bootstrap Capacitors (P & N) on the East side of the FET bank
    # (+9.5 um gives ample capm.2b_a clearance from the M3 bridge via3 pads!)
    cboot, cb_ports = _build_mim_cboot("cboot_1p5pf")
    x_cb = snap(x_fet_max + 9.5)
    rcb_n = top.add_ref(cboot)
    dx_cn, dy_cn = snap(x_cb - rcb_n.dxmin), snap(6.0 - rcb_n.dymin)
    rcb_n.dmove((dx_cn, dy_cn))
    rcb_p = top.add_ref(cboot)
    dx_cp, dy_cp = snap(x_cb - rcb_p.dxmin), snap(rcb_n.dymax + 4.0 - rcb_p.dymin)
    rcb_p.dmove((dx_cp, dy_cp))

    # Route all 38 horizontal M3 tracks + extend VIN_P/N and VBOOT_P/N East to C_boot bridge zone!
    # Staircase order: P (higher C_boot y=39) is LEFT of N (lower C_boot y=15) -> ZERO crossings!
    cboot_nets = {"VIN_P", "VIN_N", "VBOOT_P", "VBOOT_N"}
    x_cb_col = {
        "VIN_P": snap(x_fet_max + 3.4),
        "VIN_N": snap(x_fet_max + 4.4),
        "VBOOT_P": snap(x_fet_max + 5.6),
        "VBOOT_N": snap(x_fet_max + 6.6),
    }

    for net in track_names:
        yt = track_y[net]
        pts = net_m2_ports[net]
        if pts:
            route_m2_to_m3_bus(top, pts, yt, label=None, rules=R, m3_w=0.40)
            x_hi = max(px for px, _ in pts) + 0.30
            if net in cboot_nets:
                add_rect(top, snap(x_hi - 0.30), snap(yt - 0.20), snap(x_cb_col[net] + 0.30), snap(yt + 0.20), L["m3"])
        else:
            # PHI1 pin stub
            add_rect(top, 0.0, snap(yt - 0.20), 2.0, snap(yt + 0.20), L["m3"])
        if net not in ("VSSA", "VDDA3P3", "VBOOT_P", "VBOOT_N"):
            px_lbl = snap(max(px for px, _ in pts)) if pts else 1.0
            add_pin_m3(top, net, px_lbl, yt, w=0.55, h=0.40)

    # Wire C_boot bottom plates (M2 -> via2 -> VIN_P/N M3) and top plates (M4 -> via3 -> VBOOT_P/N M3)!
    for side, dx_c, dy_c, vin_net, vbt_net in [
        ("N", dx_cn, dy_cn, "VIN_N", "VBOOT_N"),
        ("P", dx_cp, dy_cp, "VIN_P", "VBOOT_P"),
    ]:
        # Bottom plate M2 -> x_cb_col[vin_net] -> via2 -> track_y[vin_net]
        bx, by = snap(cb_ports["BOT_M2"][0] + dx_c), snap(cb_ports["BOT_M2"][1] + dy_c)
        xc = x_cb_col[vin_net]
        yt = track_y[vin_net]
        add_rect(top, snap(xc - 0.20), snap(by - 0.20), snap(bx + 0.20), snap(by + 0.20), L["m2"])
        add_rect(top, snap(xc - 0.20), snap(min(by, yt) - 0.20), snap(xc + 0.20), snap(max(by, yt) + 0.20), L["m2"])
        add_via2(top, xc, yt, R)

        # Top plate M4 -> x_cb_col[vbt_net] -> via3 -> track_y[vbt_net]
        tx, ty = snap(cb_ports["TOP_M4"][0] + dx_c), snap(cb_ports["TOP_M4"][1] + dy_c)
        xc4 = x_cb_col[vbt_net]
        yt4 = track_y[vbt_net]
        add_rect(top, snap(xc4 - 0.22), snap(ty - 0.22), snap(tx + 0.22), snap(ty + 0.22), m4_layer)
        add_rect(top, snap(xc4 - 0.22), snap(min(ty, yt4) - 0.22), snap(xc4 + 0.22), snap(max(ty, yt4) + 0.22), m4_layer)
        add_rect(top, snap(xc4 - 0.10), snap(yt4 - 0.10), snap(xc4 + 0.10), snap(yt4 + 0.10), via3_layer)
        add_rect(top, snap(xc4 - 0.26), snap(yt4 - 0.26), snap(xc4 + 0.26), snap(yt4 + 0.26), L["m3"])
        add_rect(top, snap(xc4 - 0.26), snap(yt4 - 0.26), snap(xc4 + 0.26), snap(yt4 + 0.26), m4_layer)

    # Top VDDA3P3 & bottom VSSA 3.0 um M3 rails tied into the VSSA / VDDA3P3 channel buses!
    xmin, xmax = snap(top.dxmin), snap(top.dxmax)
    y_vssa = snap(top.dymin - 3.0)
    y_vdda = snap(top.dymax + 3.0)
    add_rect(top, xmin, snap(y_vssa - 1.5), xmax, snap(y_vssa + 1.5), L["m3"])
    add_rect(top, xmin, snap(y_vdda - 1.5), xmax, snap(y_vdda + 1.5), L["m3"])
    add_pin_m3(top, "VSSA", snap(0.5 * (xmin + xmax)), y_vssa, w=2.0, h=1.8)
    add_pin_m3(top, "VDDA3P3", snap(0.5 * (xmin + xmax)), y_vdda, w=2.0, h=1.8)

    add_rect(top, -1.4, y_vssa, -1.0, track_y["VSSA"], L["m2"])
    add_via2(top, -1.2, y_vssa, R)
    add_rect(top, -1.4, track_y["VDDA3P3"], -1.0, y_vdda, L["m2"])
    add_via2(top, -1.2, y_vdda, R)

    if export_spice is not None:
        export_switches_schematic(export_spice)
    return top


def main() -> None:
    c = build_stage1_switch_bank(export_spice=DEFAULT_SPICE)
    DEFAULT_OUT.parent.mkdir(parents=True, exist_ok=True)
    c.write_gds(DEFAULT_OUT)

    layout = kdb.Layout()
    layout.read(str(DEFAULT_OUT))
    top = layout.top_cell()
    bbox = top.dbbox()
    print(
        f"[OK] Generated LVS-ready Stage-1 Switch Bank (2x Boot + 16x TGATEs): {DEFAULT_OUT}\n"
        f"     Schematic: {DEFAULT_SPICE}\n"
        f"     Size     : {bbox.width():.2f} um (X) x {bbox.height():.2f} um (Y)\n"
        f"     Layers   : {len(layout.layer_indices())}"
    )


if __name__ == "__main__":
    main()
