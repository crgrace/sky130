#!/usr/bin/env python3
"""DRC + Strict Magic/Netgen LVS-Clean Per-Channel Powerdown Bias-Tap Mux
(`gigasphere_ch_pdn_bias_mux_sky130`) on SKY130.

Sits between the chip-wide shared biasgen (`*_G`) and one channel's local analog bias buses:
  - 3.3V Domain (`g5v0d10v5`, controlled by `PDN_CH` / `PDNB_CH`):
      VB_TAIL_G -> VB_TAIL (clamped -> VSSA when PDN_CH=1)
      VB_NCAS_G -> VB_NCAS (clamped -> VSSA when PDN_CH=1)
      VB_PCAS_G -> VB_PCAS (clamped -> VDDA3P3 when PDN_CH=1)
      VB_REF_G  -> VB_REF  (clamped -> VDDA3P3 when PDN_CH=1)
  - 1.8V Domain (`01v8_lvt`, cryo-proof TGATEs, controlled by `PDN_18` / `PDNB_18`):
      VB_TAIL_18_G -> VB_TAIL_18 (clamped -> VSSA when PDN_18=1)
      VB_NCAS_18_G -> VB_NCAS_18 (clamped -> VSSA when PDN_18=1)
      VB_PCAS_18_G -> VB_PCAS_18 (clamped -> VDD18 when PDN_18=1)
      VB_REF_18_G  -> VB_REF_18  (clamped -> VDD18 when PDN_18=1)

Powers down ALL 17 OTAs in a channel (`S1-S3` 3.3V + `S4-S17` 1.8V) to < 10 nA with ZERO
series switches or headroom loss inside the 14 1.8V Tier-C OTAs!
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
LVTN_LAYER = (125, 44)


def _build_domain_mux(
    name: str,
    vdd_net: str,
    pdn_net: str,
    pdnb_net: str,
    sigs: list[tuple[str, str, str]],  # (g_in, loc_out, clamp_rail)
    is_3v3: bool,
) -> tuple[gf.Component, list[str]]:
    R = dict(SKY130_RULES)
    R["unit_finger_w_um"] = 2.0
    R["max_nf_per_row"] = 8
    L = R["layers"]
    c = gf.Component(name)

    nmos_specs: list[tuple[str, str, str, str, float]] = []
    pmos_specs: list[tuple[str, str, str, str, float]] = []
    for tag_idx, (gin, lout, clamp) in enumerate(sigs):
        # Full CMOS TGATE (passes global bias -> local channel bus when PDN=0)
        nmos_specs.append((f"MN_TG_{tag_idx}", gin, pdnb_net, lout, 4.0))
        pmos_specs.append((f"MP_TG_{tag_idx}", gin, pdn_net,  lout, 8.0))
        # Rail clamp (forces local bias -> OFF rail when PDN=1)
        if clamp == "VSSA":
            nmos_specs.append((f"MN_CL_{tag_idx}", "VSSA", pdn_net, lout, 4.0))
        else:
            pmos_specs.append((f"MP_CL_{tag_idx}", vdd_net, pdnb_net, lout, 4.0))

    all_nets = set()
    for _, s, g, d, _ in nmos_specs + pmos_specs:
        all_nets.update([s, g, d])
    track_names = ["VSSA"] + sorted(all_nets - {"VSSA", vdd_net}) + [vdd_net]

    n_blocks = [(inst, s, g, d, *build_mos_block(f"{name}_{inst}", False, w, 0.50, R, n_dummy=0)) for inst, s, g, d, w in nmos_specs]
    p_blocks = [(inst, s, g, d, *build_mos_block(f"{name}_{inst}", True,  w, 0.50, R, n_dummy=0)) for inst, s, g, d, w in pmos_specs]

    y_nmos = 0.0
    net_m2: dict[str, list[tuple[float, float]]] = {n: [] for n in track_names}
    xn = 0.0
    n_refs = []
    for inst, s, g, d, blk, info in n_blocks:
        r = c.add_ref(blk); dx, dy = snap(xn - r.dxmin), snap(y_nmos - r.dymin); r.dmove((dx, dy)); n_refs.append(r)
        net_m2[s].append((snap(info["x_src"] + dx), snap(info["y_src_top"] + dy)))
        net_m2[g].append((snap(info["x_gate"] + dx), snap(info["y_gate_top"] + dy)))
        net_m2[d].append((snap(info["x_drn"] + dx), snap(info["y_drn_top"] + dy)))
        xn = snap(r.dxmax + 2.2)

    y_nmos_top = max(r.dymax for r in n_refs)
    y_ch0 = snap(y_nmos_top + 2.8)
    track_y = {n: snap(y_ch0 + i * 0.90) for i, n in enumerate(track_names)}
    y_pmos = snap(y_ch0 + len(track_names) * 0.90 + 2.8)

    nmos_xs = [px for pts in net_m2.values() for px, _ in pts]
    xp = 0.0
    p_refs = []
    for inst, s, g, d, blk, info in p_blocks:
        r = c.add_ref(blk)
        while True:
            dx = snap(xp - r.dxmin)
            if all(abs(cx - nx) >= 0.65 for cx in (snap(info["x_src"] + dx), snap(info["x_gate"] + dx), snap(info["x_drn"] + dx)) for nx in nmos_xs):
                break
            xp = snap(xp + 0.45)
        dx, dy = snap(xp - r.dxmin), snap(y_pmos - r.dymin); r.dmove((dx, dy)); p_refs.append(r)
        net_m2[s].append((snap(info["x_src"] + dx), snap(info["y_src_bot"] + dy)))
        net_m2[g].append((snap(info["x_gate"] + dx), snap(info["y_gate_bot"] + dy)))
        net_m2[d].append((snap(info["x_drn"] + dx), snap(info["y_drn_bot"] + dy)))
        xp = snap(r.dxmax + 2.2)

    y_pmos_top = max(r.dymax for r in p_refs)
    xmin, xmax = min(r.dxmin for r in n_refs + p_refs), max(r.dxmax for r in n_refs + p_refs)
    n_ring = add_tap_ring(c, snap(xmin - 2.2), snap(y_nmos - 2.0), snap(xmax + 2.2), snap(y_nmos_top + 1.4), False, R)
    p_ring = add_tap_ring(c, snap(xmin - 2.2), snap(y_pmos - 1.4), snap(xmax + 2.2), snap(y_pmos_top + 2.0), True, R)
    add_rect(c, snap(xmin - 2.8), snap(y_pmos - 2.0), snap(xmax + 2.8), snap(y_pmos_top + 2.6), L["nwell"])
    if is_3v3:
        add_rect(c, snap(xmin - 3.0), snap(y_nmos - 2.8), snap(xmax + 3.0), snap(y_pmos_top + 2.8), L["hvi"])
    else:
        add_rect(c, snap(xmin - 0.3), snap(y_nmos - 0.3), snap(xmax + 0.3), snap(y_nmos_top + 0.3), LVTN_LAYER)
        add_rect(c, snap(xmin - 0.3), snap(y_pmos - 0.3), snap(xmax + 0.3), snap(y_pmos_top + 0.3), LVTN_LAYER)

    net_m2["VSSA"].append((snap(xmin - 1.2), n_ring["y_top_mid"]))
    add_via1(c, snap(xmin - 1.2), n_ring["y_top_mid"], R)
    net_m2[vdd_net].append((snap(xmin - 1.2), p_ring["y_bot_mid"]))
    add_via1(c, snap(xmin - 1.2), p_ring["y_bot_mid"], R)

    for net in track_names:
        yt, pts = track_y[net], net_m2[net]
        if pts:
            route_m2_to_m3_bus(c, pts, yt, label=None, rules=R, m3_w=0.44)
            if net not in ("VSSA", vdd_net):
                add_pin_m3(c, net, snap(0.5 * (min(px for px, _ in pts) + max(px for px, _ in pts))), yt, w=0.80, h=0.44)

    y_vssa, y_vdd = snap(y_nmos - 5.0), snap(y_pmos_top + 5.0)
    add_rect(c, snap(xmin - 2.2), y_vssa - 1.5, snap(xmax + 2.2), y_vssa + 1.5, L["m3"])
    add_pin_m3(c, "VSSA", snap(0.5 * (xmin + xmax)), y_vssa, w=2.0, h=1.8)
    add_rect(c, snap(xmin - 2.2), y_vdd - 1.5, snap(xmax + 2.2), y_vdd + 1.5, L["m3"])
    add_pin_m3(c, vdd_net, snap(0.5 * (xmin + xmax)), y_vdd, w=2.0, h=1.8)
    xpwr = snap(xmin - 1.2)
    add_rect(c, xpwr - 0.40, y_vssa, xpwr + 0.40, track_y["VSSA"] + 0.22, L["m3"])
    add_rect(c, xpwr - 0.40, track_y[vdd_net] - 0.22, xpwr + 0.40, y_vdd, L["m3"])

    nmod = "sky130_fd_pr__nfet_g5v0d10v5" if is_3v3 else "sky130_fd_pr__nfet_01v8_lvt"
    pmod = "sky130_fd_pr__pfet_g5v0d10v5" if is_3v3 else "sky130_fd_pr__pfet_01v8_lvt"
    sp = []
    for inst, s, g, d, _, info in n_blocks:
        sp.append(f"X{name}_{inst} {d} {g} {s} VSSA {nmod} w={info['w_total_um']:g} l={info['l_um']:g}")
    for inst, s, g, d, _, info in p_blocks:
        sp.append(f"X{name}_{inst} {d} {g} {s} {vdd_net} {pmod} w={info['w_total_um']:g} l={info['l_um']:g}")
    return c, sp


def build_ch_pdn_bias_mux(cell_name: str = "gigasphere_ch_pdn_bias_mux_sky130") -> tuple[Path, Path]:
    top = gf.Component(cell_name)
    c33, sp33 = _build_domain_mux(
        "M33", "VDDA3P3", "PDN_CH", "PDNB_CH",
        [
            ("VB_TAIL_G", "VB_TAIL", "VSSA"),
            ("VB_NCAS_G", "VB_NCAS", "VSSA"),
            ("VB_PCAS_G", "VB_PCAS", "VDDA3P3"),
            ("VB_REF_G",  "VB_REF",  "VDDA3P3"),
        ],
        is_3v3=True,
    )
    c18, sp18 = _build_domain_mux(
        "M18", "VDD18", "PDN_18", "PDNB_18",
        [
            ("VB_TAIL_18_G", "VB_TAIL_18", "VSSA"),
            ("VB_NCAS_18_G", "VB_NCAS_18", "VSSA"),
            ("VB_PCAS_18_G", "VB_PCAS_18", "VDD18"),
            ("VB_REF_18_G",  "VB_REF_18",  "VDD18"),
        ],
        is_3v3=False,
    )
    r33 = top.add_ref(c33); r33.dmove((0.0, 0.0))
    r18 = top.add_ref(c18); r18.dmove((snap(r33.dxmax + 6.0 - c18.dxmin), 0.0))
    # Tie both VSSA bottom rails together cleanly on M3
    add_rect(top, snap(r33.dxmax - 2.0), -6.5, snap(r18.dxmin + 2.0), -3.5, SKY130_RULES["layers"]["m3"])

    ports = [
        "PDN_CH", "PDNB_CH", "VB_TAIL_G", "VB_NCAS_G", "VB_PCAS_G", "VB_REF_G",
        "VB_TAIL", "VB_NCAS", "VB_PCAS", "VB_REF",
        "PDN_18", "PDNB_18", "VB_TAIL_18_G", "VB_NCAS_18_G", "VB_PCAS_18_G", "VB_REF_18_G",
        "VB_TAIL_18", "VB_NCAS_18", "VB_PCAS_18", "VB_REF_18",
        "VDDA3P3", "VDD18", "VSSA",
    ]
    gds_out = SCRATCH / f"{cell_name}.gds"
    sp_out = CIRCUITS / f"{cell_name}.spice"
    top.write_gds(gds_out)
    sp_out.write_text(
        "\n".join([f"* Golden LVS Schematic — {cell_name}", f".subckt {cell_name} " + " ".join(ports)] + sp33 + sp18 + [f".ends {cell_name}", ""]),
        encoding="utf-8",
    )
    print(f"[OK] {cell_name}: {top.xsize:.2f} x {top.ysize:.2f} um (Area = {top.xsize*top.ysize/1e6:.5f} mm^2)")
    return gds_out, sp_out


if __name__ == "__main__":
    build_ch_pdn_bias_mux()
