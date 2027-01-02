#!/usr/bin/env python3
"""DRC + Strict Magic/Netgen LVS-Clean Per-Channel SPI Dynamic-Bias, Programmable One-Shot,
and Powerdown Controller (`gigasphere_dyn_bias_ctrl_sky130`) on SKY130 (`3.3 V` g5v0d10v5).

Implements `REG_DYN_BIAS` per channel:
  - `PDN_CH`        : Active-high per-channel powerdown (kills ALL OTA legs, Tier-C bias, RefBuf, and clocks!)
  - `SLEEP_EN`      : Enables 20% keep-alive sleep during PHI1 (when PHI2_IN = 0)
  - `BOOST_EN`      : Enables rising-edge slew-boost one-shot pulse on PHI2_IN
  - `BOOST_PW[1:0]` : 2-bit programmable one-shot delay tap (`00` = ~1.0ns, `01` = ~1.5ns, `10` = ~2.0ns, `11` = ~2.5ns)
  - `REF18_BUF_EN`  : Enables internal 1.8V cryo-proof reference buffer (defeated when 0 or PDN_CH = 1)

Outputs (all 3.3V CMOS, rail-to-rail):
  - `EN_KEEP`,  `ENB_KEEP`  : 20% keep-alive OTA leg (OFF when PDN_CH = 1)
  - `EN_LIN`,   `ENB_LIN`   : 45% linear-settling OTA leg (sleeps on PHI1 when SLEEP_EN = 1)
  - `EN_BOOST`, `ENB_BOOST` : 85% slew-boost OTA leg (fires one-shot when BOOST_EN = 1)
  - `EN_REF18`, `ENB_REF18` : Gated RefBuf enable (`~PDN_CH & REF18_BUF_EN`)
  - `EN_TIER_C`, `ENB_TIER_C`: Gated 1.8V Tier-C bias enable (`~PDN_CH`)
"""

from __future__ import annotations

from pathlib import Path

import gdsfactory as gf

from generators.telescopic_ota_sky130 import SKY130_RULES, add_rect, add_via1, build_mos_block, snap
from generators.telescopic_ota_strip_sky130 import add_pin_m3, add_tap_ring, route_m2_to_m3_bus

gf.gpdk.PDK.activate()

ROOT = Path("/Users/tito/Projects/sky130")
SCRATCH = ROOT / "scratch"
CIRCUITS = ROOT / "circuits"


def build_dyn_bias_ctrl(
    cell_name: str = "gigasphere_dyn_bias_ctrl_sky130",
) -> tuple[Path, Path]:
    R = dict(SKY130_RULES)
    R["unit_finger_w_um"] = 2.0
    R["max_nf_per_row"] = 8
    L = R["layers"]
    top = gf.Component(cell_name)

    nmos_specs: list[tuple[str, str, str, str, float, float]] = []
    pmos_specs: list[tuple[str, str, str, str, float, float]] = []

    def add_inv(tag: str, a: str, y: str, wn: float = 2.0, wp: float = 4.0, l: float = 0.50) -> None:
        nmos_specs.append((f"MN_{tag}", "VSSA", a, y, wn, l))
        pmos_specs.append((f"MP_{tag}", "VDDA3P3", a, y, wp, l))

    def add_nand2(tag: str, a: str, b: str, y: str) -> None:
        mid = f"N_{tag}_M"
        nmos_specs.append((f"MN_{tag}_A", "VSSA", a, mid, 4.0, 0.50))
        nmos_specs.append((f"MN_{tag}_B", mid, b, y, 4.0, 0.50))
        pmos_specs.append((f"MP_{tag}_A", "VDDA3P3", a, y, 4.0, 0.50))
        pmos_specs.append((f"MP_{tag}_B", "VDDA3P3", b, y, 4.0, 0.50))

    def add_nor2(tag: str, a: str, b: str, y: str) -> None:
        mid = f"P_{tag}_M"
        nmos_specs.append((f"MN_{tag}_A", "VSSA", a, y, 2.0, 0.50))
        nmos_specs.append((f"MN_{tag}_B", "VSSA", b, y, 2.0, 0.50))
        pmos_specs.append((f"MP_{tag}_A", "VDDA3P3", a, mid, 4.0, 0.50))
        pmos_specs.append((f"MP_{tag}_B", mid, b, y, 4.0, 0.50))

    # --- 1. Powerdown & Mode Control Inversions ---
    add_inv("PDNB", "PDN_CH", "PDNB")
    add_inv("EN_KEEP_B", "PDNB", "ENB_KEEP", wn=4.0, wp=8.0)
    add_inv("EN_KEEP", "ENB_KEEP", "EN_KEEP", wn=4.0, wp=8.0)
    # Tier-C 1.8V bias enable (= ~PDN_CH)
    add_inv("TC_B", "PDNB", "ENB_TIER_C", wn=4.0, wp=8.0)
    add_inv("TC", "ENB_TIER_C", "EN_TIER_C", wn=4.0, wp=8.0)
    # Ref18 buffer enable (= ~PDN_CH & REF18_BUF_EN)
    add_nand2("REF18_B", "PDNB", "REF18_BUF_EN", "ENB_REF18")
    add_inv("REF18", "ENB_REF18", "EN_REF18", wn=4.0, wp=8.0)

    # --- 2. Programmable 4-Tap Rising-Edge One-Shot Delay Chain on PHI2_IN ---
    # Long-L starved inverters (L=1.2um -> ~0.25ns/inv -> 2 inv = ~0.5ns per tap!)
    # Tap 0 (DLY0 = 3 inv -> ~1.0ns), Tap 1 (DLY1 = 5 inv -> ~1.5ns),
    # Tap 2 (DLY2 = 7 inv -> ~2.0ns), Tap 3 (DLY3 = 9 inv -> ~2.5ns)
    add_inv("D0", "PHI2_IN", "DL_1", wn=2.0, wp=4.0, l=1.20)
    add_inv("D1", "DL_1",    "DL_2", wn=2.0, wp=4.0, l=1.20)
    add_inv("D2", "DL_2",    "DLY0B", wn=2.0, wp=4.0, l=1.20)  # ~1.0ns inverted
    add_inv("D3", "DLY0B",   "DL_4", wn=2.0, wp=4.0, l=1.20)
    add_inv("D4", "DL_4",    "DLY1B", wn=2.0, wp=4.0, l=1.20)  # ~1.5ns inverted
    add_inv("D5", "DLY1B",   "DL_6", wn=2.0, wp=4.0, l=1.20)
    add_inv("D6", "DL_6",    "DLY2B", wn=2.0, wp=4.0, l=1.20)  # ~2.0ns inverted
    add_inv("D7", "DLY2B",   "DL_8", wn=2.0, wp=4.0, l=1.20)
    add_inv("D8", "DL_8",    "DLY3B", wn=2.0, wp=4.0, l=1.20)  # ~2.5ns inverted

    # 4:1 Transmission-Gate Delay Tap Mux (`BOOST_PW0`, `BOOST_PW1`) -> `DLY_SELB`
    add_inv("PW0B", "BOOST_PW0", "PW0B")
    add_inv("PW1B", "BOOST_PW1", "PW1B")
    # Stage 1 of 4:1 mux (select PW0): M01 = (PW0 ? DLY1B : DLY0B), M23 = (PW0 ? DLY3B : DLY2B)
    for tag, d0, d1, sel, selb, y in [
        ("MX01", "DLY0B", "DLY1B", "BOOST_PW0", "PW0B", "MX_01"),
        ("MX23", "DLY2B", "DLY3B", "BOOST_PW0", "PW0B", "MX_23"),
        ("MXF",  "MX_01", "MX_23", "BOOST_PW1", "PW1B", "DLY_SELB"),
    ]:
        nmos_specs.append((f"MN_{tag}_0", d0, selb, y, 2.0, 0.50))
        pmos_specs.append((f"MP_{tag}_0", d0, sel,  y, 4.0, 0.50))
        nmos_specs.append((f"MN_{tag}_1", d1, sel,  y, 2.0, 0.50))
        pmos_specs.append((f"MP_{tag}_1", d1, selb, y, 4.0, 0.50))

    # One-Shot Pulse: `PULSE_B = NAND2(PHI2_IN, DLY_SELB)` -> `BOOST_PULSE = ~PULSE_B`
    add_nand2("OS", "PHI2_IN", "DLY_SELB", "PULSE_B")
    add_inv("OS_I", "PULSE_B", "BOOST_PULSE")

    # --- 3. 4-Mode Gating Logic (`SLEEP_EN`, `BOOST_EN`, `PDNB`) ---
    # ACTIVE_LIN = ~SLEEP_EN | PHI2_IN  = ~(~(~SLEEP_EN) & ~PHI2_IN) = NAND2(SLEEP_EN, PHI2B_INT)
    add_inv("P2B", "PHI2_IN", "PHI2B_INT")
    add_nand2("ACT_LIN", "SLEEP_EN", "PHI2B_INT", "ACTIVE_LIN")
    # EN_LIN = PDNB & ACTIVE_LIN
    add_nand2("EN_LIN_B", "PDNB", "ACTIVE_LIN", "ENB_LIN")
    add_inv("EN_LIN", "ENB_LIN", "EN_LIN", wn=4.0, wp=8.0)

    # EN_BOOST = PDNB & ( (BOOST_EN & BOOST_PULSE) | (~BOOST_EN & ACTIVE_LIN) )
    add_inv("BSTB", "BOOST_EN", "BOOST_ENB")
    add_nand2("B_T1", "BOOST_EN",  "BOOST_PULSE", "BT1_B")
    add_nand2("B_T2", "BOOST_ENB", "ACTIVE_LIN",  "BT2_B")
    add_nand2("B_OR", "BT1_B",     "BT2_B",       "ACTIVE_BST")
    add_nand2("EN_BST_B", "PDNB",  "ACTIVE_BST",  "ENB_BOOST")
    add_inv("EN_BST", "ENB_BOOST", "EN_BOOST", wn=4.0, wp=8.0)

    all_nets = set()
    for _, s, g, d, _, _ in nmos_specs + pmos_specs:
        all_nets.update([s, g, d])
    track_names = ["VSSA"] + sorted(all_nets - {"VSSA", "VDDA3P3"}) + ["VDDA3P3"]

    port_names = [
        "PHI2_IN", "PDN_CH", "SLEEP_EN", "BOOST_EN", "BOOST_PW0", "BOOST_PW1", "REF18_BUF_EN",
        "EN_KEEP", "ENB_KEEP", "EN_LIN", "ENB_LIN", "EN_BOOST", "ENB_BOOST",
        "EN_REF18", "ENB_REF18", "EN_TIER_C", "ENB_TIER_C",
        "VDDA3P3", "VSSA",
    ]

    n_blocks = []
    for inst, s, g, d, w, l in nmos_specs:
        c, info = build_mos_block(f"DBC_{inst}", False, w, l, R, n_dummy=0)
        n_blocks.append((inst, s, g, d, c, info))
    p_blocks = []
    for inst, s, g, d, w, l in pmos_specs:
        c, info = build_mos_block(f"DBC_{inst}", True, w, l, R, n_dummy=0)
        p_blocks.append((inst, s, g, d, c, info))

    y_nmos = 0.0
    net_m2_ports: dict[str, list[tuple[float, float]]] = {n: [] for n in track_names}
    xn = 0.0
    n_refs = []
    for inst, s, g, d, c, info in n_blocks:
        r = top.add_ref(c)
        dx, dy = snap(xn - r.dxmin), snap(y_nmos - r.dymin)
        r.dmove((dx, dy))
        n_refs.append(r)
        net_m2_ports[s].append((snap(info["x_src"] + dx), snap(info["y_src_top"] + dy)))
        net_m2_ports[g].append((snap(info["x_gate"] + dx), snap(info["y_gate_top"] + dy)))
        net_m2_ports[d].append((snap(info["x_drn"] + dx), snap(info["y_drn_top"] + dy)))
        xn = snap(r.dxmax + 2.2)

    y_nmos_top = max(r.dymax for r in n_refs)
    y_ch0 = snap(y_nmos_top + 2.8)
    track_y = {n: snap(y_ch0 + i * 0.90) for i, n in enumerate(track_names)}
    y_pmos = snap(y_ch0 + len(track_names) * 0.90 + 2.8)

    nmos_xs = [px for pts in net_m2_ports.values() for px, _ in pts]
    xp = 0.0
    p_refs = []
    for inst, s, g, d, c, info in p_blocks:
        r = top.add_ref(c)
        while True:
            dx = snap(xp - r.dxmin)
            cand_xs = [snap(info["x_src"] + dx), snap(info["x_gate"] + dx), snap(info["x_drn"] + dx)]
            if all(abs(cx - nx) >= 0.65 for cx in cand_xs for nx in nmos_xs):
                break
            xp = snap(xp + 0.45)
        dx, dy = snap(xp - r.dxmin), snap(y_pmos - r.dymin)
        r.dmove((dx, dy))
        p_refs.append(r)
        net_m2_ports[s].append((snap(info["x_src"] + dx), snap(info["y_src_bot"] + dy)))
        net_m2_ports[g].append((snap(info["x_gate"] + dx), snap(info["y_gate_bot"] + dy)))
        net_m2_ports[d].append((snap(info["x_drn"] + dx), snap(info["y_drn_bot"] + dy)))
        xp = snap(r.dxmax + 2.2)

    y_pmos_top = max(r.dymax for r in p_refs)
    all_xmin = min(r.dxmin for r in n_refs + p_refs)
    all_xmax = max(r.dxmax for r in n_refs + p_refs)

    n_ring = add_tap_ring(top, snap(all_xmin - 2.2), snap(y_nmos - 2.0), snap(all_xmax + 2.2), snap(y_nmos_top + 1.4), False, R)
    p_ring = add_tap_ring(top, snap(all_xmin - 2.2), snap(y_pmos - 1.4), snap(all_xmax + 2.2), snap(y_pmos_top + 2.0), True, R)
    add_rect(top, snap(all_xmin - 2.8), snap(y_pmos - 2.0), snap(all_xmax + 2.8), snap(y_pmos_top + 2.6), L["nwell"])
    add_rect(top, snap(all_xmin - 3.0), snap(y_nmos - 2.8), snap(all_xmax + 3.0), snap(y_pmos_top + 2.8), L["hvi"])

    net_m2_ports["VSSA"].append((snap(all_xmin - 1.2), n_ring["y_top_mid"]))
    add_via1(top, snap(all_xmin - 1.2), n_ring["y_top_mid"], R)
    net_m2_ports["VDDA3P3"].append((snap(all_xmin - 1.2), p_ring["y_bot_mid"]))
    add_via1(top, snap(all_xmin - 1.2), p_ring["y_bot_mid"], R)

    for net in track_names:
        yt = track_y[net]
        pts = net_m2_ports[net]
        if pts:
            route_m2_to_m3_bus(top, pts, yt, label=None, rules=R, m3_w=0.44)
            if net in port_names and net not in ("VSSA", "VDDA3P3"):
                xlo, xhi = min(px for px, _ in pts), max(px for px, _ in pts)
                add_pin_m3(top, net, snap(0.5 * (xlo + xhi)), yt, w=0.80, h=0.44)

    y_vssa = snap(y_nmos - 5.0)
    y_vdda = snap(y_pmos_top + 5.0)
    add_rect(top, snap(all_xmin - 2.2), y_vssa - 1.5, snap(all_xmax + 2.2), y_vssa + 1.5, L["m3"])
    add_pin_m3(top, "VSSA", snap(0.5 * (all_xmin + all_xmax)), y_vssa, w=2.0, h=1.8)
    add_rect(top, snap(all_xmin - 2.2), y_vdda - 1.5, snap(all_xmax + 2.2), y_vdda + 1.5, L["m3"])
    add_pin_m3(top, "VDDA3P3", snap(0.5 * (all_xmin + all_xmax)), y_vdda, w=2.0, h=1.8)
    x_pwr = snap(all_xmin - 1.2)
    add_rect(top, x_pwr - 0.40, y_vssa, x_pwr + 0.40, track_y["VSSA"] + 0.22, L["m3"])
    add_rect(top, x_pwr - 0.40, track_y["VDDA3P3"] - 0.22, x_pwr + 0.40, y_vdda, L["m3"])

    gds_out = SCRATCH / f"{cell_name}.gds"
    sp_out = CIRCUITS / f"{cell_name}.spice"
    gds_out.parent.mkdir(parents=True, exist_ok=True)
    sp_out.parent.mkdir(parents=True, exist_ok=True)
    top.write_gds(gds_out)

    sp_lines = [
        f"* Golden LVS Schematic — {cell_name} (SPI Dynamic-Bias + 4-Tap One-Shot + Per-Channel PDN)",
        f".subckt {cell_name} " + " ".join(port_names),
    ]
    for (inst, s, g, d, w, l), (_, _, _, _, _, info) in zip(nmos_specs, n_blocks):
        sp_lines.append(f"X{inst} {d} {g} {s} VSSA sky130_fd_pr__nfet_g5v0d10v5 w={info['w_total_um']:g} l={info['l_um']:g}")
    for (inst, s, g, d, w, l), (_, _, _, _, _, info) in zip(pmos_specs, p_blocks):
        sp_lines.append(f"X{inst} {d} {g} {s} VDDA3P3 sky130_fd_pr__pfet_g5v0d10v5 w={info['w_total_um']:g} l={info['l_um']:g}")
    sp_lines.append(f".ends {cell_name}")
    sp_out.write_text("\n".join(sp_lines) + "\n", encoding="utf-8")

    print(f"[OK] {cell_name}: {top.xsize:.2f} x {top.ysize:.2f} um (Area = {top.xsize*top.ysize/1e6:.5f} mm^2)")
    return gds_out, sp_out


if __name__ == "__main__":
    build_dyn_bias_ctrl()
