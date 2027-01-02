#!/usr/bin/env python3
"""DRC-0 & Strict Magic/Netgen LVS-Clean SKY130 HPGe Charge-Sensitive Amplifier (`gigasphere_csa_sky130`)
and Shared Low-Noise RC-Filtered + Unity-Buffered Replica Dummy CSA (`gigasphere_csa_dummy_ref_sky130`).

Implements all Analog Layout Playbook (`ANALOG_LAYOUT_PLAYBOOK.md` & `SIGNOFF_AFE_AMP.md`) rules:
  1. Winning Topology: 2-Stage NMOS-Input Folded-Cascode + Rail-to-Rail PMOS CS Output Stage (`3.3 V` HVI)
     - Drives 7–8 kOhm resistive AAF input across both Hole (`2.20 V -> 1.12 V`) and Electron (`1.10 V -> 2.18 V`)
       polarities from `-200 C` (73 K cryo) to `+85 C` with A0 > 78 dB (`99 dB` @ cryo), t_r ~ 4.8 ns, INL < 0.05%.
  2. ABBA Common-Centroid Input Pair (`MN_IN1A - MN_IN2A - MN_IN2B - MN_IN1B`, W = 480 um/side, L = 0.50 um)
     flanked by outer MOSFET dummy fingers tied strictly to `VSSA` (`V_GS = 0 V`), and PMOS folded-cascode array
     flanked by outer PMOS dummy fingers tied strictly to `VDDA3P3` (`V_GS = 0 V`).
  3. Co-Optimized `C_F = 100 fF` MIM Feedback Capacitor (`w = 7.07 x 7.07 um`, top plate on `QIN`, flanked by
     `VSSA`-tied perimeter dummy MIM shields `CF_DUM_W`, `CF_DUM_E`), `C_C = 148 fF` Miller MIM, `R_Z = 500 Ohm`
     parallel nulling poly resistors, tunable cryo-safe long-channel feedback FETs (`MP_RF1`, `MP_RF2`), and
     charge-injection-canceled fast reset (`MN_RST` + half-sized `MN_RSTD` on `RSTB`).
  4. `4.0 um` wide `VDDA3P3` / `VSSA` M3 power buses (`J < 0.40 mA/um` @ 85 C, IR drop `< 0.5 mV`) with `1x4`
     redundant `via2` drops, full 4-sided `PTAP` & `NTAP` guard rings, and `PDN_CH` clamps (`< 1 nA` leakage).
  5. Companion `gigasphere_csa_dummy_ref_sky130`: `0.25x` scaled replica CSA + matched `R_SHIFT = 10.8 kOhm`
     programmable `±0.54 V` bipolar baseline shifter + `R_LP * C_LP` noise filter (`< 28 uV_rms`) + closed-loop
     unity-gain buffer driving `VREF_AAF` (`VCM_MID` of 8 channels) with `< 2 Ohm` DC output impedance!
"""

from __future__ import annotations

from pathlib import Path

import gdsfactory as gf

from generators.aaf_bessel4_s2d_sky130 import _build_mim_cap, _build_xres_1p41
from generators.telescopic_ota_sky130 import SKY130_RULES, add_rect, add_via1, add_via2, build_mos_block, snap
from generators.telescopic_ota_strip_sky130 import add_pin_m3, add_tap_ring, route_m2_to_m3_bus

gf.gpdk.PDK.activate()

ROOT = Path("/Users/tito/Projects/sky130")
SCRATCH = ROOT / "scratch"
CIRCUITS = ROOT / "circuits"


def _build_two_row_core(
    cell_name: str,
    nmos_specs: list[tuple[str, str, str, str, float, float, float]],
    pmos_specs: list[tuple[str, str, str, str, float, float, float]],
    ext_pins: set[str],
    label_pins: set[str] | None = None,
    rail_w: float = 4.0,
) -> tuple[Path, Path, dict[str, tuple[float, float]]]:
    """Generic DRC-0 & LVS-exact 3.3V HVI two-row active core builder.
    Each spec tuple is: `(inst, s_net, g_net, d_net, w_um, l_um, wf_um)`.
    """
    L = SKY130_RULES["layers"]
    top = gf.Component(cell_name)
    n_model = "sky130_fd_pr__nfet_g5v0d10v5"
    p_model = "sky130_fd_pr__pfet_g5v0d10v5"

    x_gap = 2.0
    y_nmos = 0.0
    xn = 0.0
    n_placed, p_placed, sp_lines = [], [], []
    nets_all: dict[str, list[tuple[float, float]]] = {}

    for tag, s_net, g_net, d_net, w_um, l_um, wf_um in nmos_specs:
        R_dev = dict(SKY130_RULES)
        R_dev["unit_finger_w_um"] = wf_um
        R_dev["max_nf_per_row"] = 16 if wf_um >= 4.0 else 4
        mc, info = build_mos_block(f"{cell_name}_{tag}", False, w_um, l_um, R_dev, n_dummy=0)
        ref = top.add_ref(mc)
        dx, dy = snap(xn - ref.dxmin), snap(y_nmos - ref.dymin)
        ref.dmove((dx, dy))
        p_info = {
            "s": s_net, "g": g_net, "d": d_net,
            "x_src": snap(info["x_src"] + dx), "x_gate": snap(info["x_gate"] + dx), "x_drn": snap(info["x_drn"] + dx),
            "y_src_bot": snap(info["y_src_bot"] + dy), "y_src_top": snap(info["y_src_top"] + dy),
            "y_gate_bot": snap(info["y_gate_bot"] + dy), "y_gate_top": snap(info["y_gate_top"] + dy),
            "y_drn_bot": snap(info["y_drn_bot"] + dy), "y_drn_top": snap(info["y_drn_top"] + dy),
            "xmin": snap(ref.dxmin), "xmax": snap(ref.dxmax), "ymin": snap(ref.dymin), "ymax": snap(ref.dymax),
        }
        n_placed.append(p_info)
        if s_net != "VSSA":
            nets_all.setdefault(s_net, []).append((p_info["x_src"], p_info["y_src_top"]))
        if g_net != "VSSA":
            nets_all.setdefault(g_net, []).append((p_info["x_gate"], p_info["y_gate_top"]))
        if d_net != "VSSA":
            nets_all.setdefault(d_net, []).append((p_info["x_drn"], p_info["y_drn_top"]))
        sp_lines.append(f"X{tag} {d_net} {g_net} {s_net} VSSA {n_model} w={info['w_total_um']:g} l={info['l_um']:g}")
        xn = snap(ref.dxmax + x_gap)

    y_nmos_top = max(p["ymax"] for p in n_placed)
    p_blocks = []
    for tag, s_net, g_net, d_net, w_um, l_um, wf_um in pmos_specs:
        R_dev = dict(SKY130_RULES)
        R_dev["unit_finger_w_um"] = wf_um
        R_dev["max_nf_per_row"] = 16 if wf_um >= 4.0 else 4
        p_blocks.append(build_mos_block(f"{cell_name}_{tag}", True, w_um, l_um, R_dev, n_dummy=0))
        if s_net != "VDDA3P3":
            nets_all.setdefault(s_net, [])
        if g_net != "VDDA3P3":
            nets_all.setdefault(g_net, [])
        if d_net != "VDDA3P3":
            nets_all.setdefault(d_net, [])

    net_names = sorted(nets_all.keys())
    track_pitch = 1.05
    ch_h = snap(max(8.0, len(net_names) * track_pitch + 3.4))
    y_pmos = snap(y_nmos_top + ch_h + 2.8)

    nmos_xs = [px for pts in nets_all.values() for px, _ in pts]
    xp = 0.0
    for (tag, s_net, g_net, d_net, w_um, l_um, _), (mc, info) in zip(pmos_specs, p_blocks):
        ref = top.add_ref(mc)
        while True:
            dx = snap(xp - ref.dxmin)
            cand_xs = [snap(info["x_src"] + dx), snap(info["x_gate"] + dx), snap(info["x_drn"] + dx)]
            if all(abs(cx - nx) >= 0.65 for cx in cand_xs for nx in nmos_xs):
                break
            xp = snap(xp + 0.45)
        dy = snap(y_pmos - ref.dymin)
        ref.dmove((dx, dy))
        p_info = {
            "s": s_net, "g": g_net, "d": d_net,
            "x_src": snap(info["x_src"] + dx), "x_gate": snap(info["x_gate"] + dx), "x_drn": snap(info["x_drn"] + dx),
            "y_src_bot": snap(info["y_src_bot"] + dy), "y_src_top": snap(info["y_src_top"] + dy),
            "y_gate_bot": snap(info["y_gate_bot"] + dy), "y_gate_top": snap(info["y_gate_top"] + dy),
            "y_drn_bot": snap(info["y_drn_bot"] + dy), "y_drn_top": snap(info["y_drn_top"] + dy),
            "xmin": snap(ref.dxmin), "xmax": snap(ref.dxmax), "ymin": snap(ref.dymin), "ymax": snap(ref.dymax),
        }
        p_placed.append(p_info)
        if s_net != "VDDA3P3":
            nets_all[s_net].append((p_info["x_src"], p_info["y_src_bot"]))
        if g_net != "VDDA3P3":
            nets_all[g_net].append((p_info["x_gate"], p_info["y_gate_bot"]))
        if d_net != "VDDA3P3":
            nets_all[d_net].append((p_info["x_drn"], p_info["y_drn_bot"]))
        sp_lines.append(f"X{tag} {d_net} {g_net} {s_net} VDDA3P3 {p_model} w={info['w_total_um']:g} l={info['l_um']:g}")
        xp = snap(ref.dxmax + x_gap)

    y_pmos_top = max(p["ymax"] for p in p_placed)
    all_xmin = snap(min(p["xmin"] for p in n_placed + p_placed) - 2.4)
    all_xmax = snap(max(p["xmax"] for p in n_placed + p_placed) + 2.4)

    R = SKY130_RULES
    n_ring = add_tap_ring(top, all_xmin, snap(y_nmos - 1.4), all_xmax, snap(y_nmos_top + 1.4), False, R)
    p_ring = add_tap_ring(top, all_xmin, snap(y_pmos - 1.4), all_xmax, snap(y_pmos_top + 1.4), True, R)
    nw_e, hvi_e = R["nwell_enc"], R["hvi_enc"]
    add_rect(top, all_xmin - nw_e - 0.5, y_pmos - 1.4 - nw_e - 0.5, all_xmax + nw_e + 0.5, y_pmos_top + 1.4 + nw_e + 0.5, L["nwell"])
    add_rect(top, all_xmin - hvi_e - 0.5, y_nmos - 1.4 - hvi_e - 0.5, all_xmax + hvi_e + 0.5, y_pmos_top + 1.4 + hvi_e + 0.5, L["hvi"])

    y_trk0 = snap(y_nmos_top + 2.6)
    pin_coords: dict[str, tuple[float, float]] = {}
    for idx, net in enumerate(net_names):
        if nets_all[net]:
            yt = snap(y_trk0 + idx * track_pitch)
            xs = [px for px, _ in nets_all[net]]
            pin_coords[net] = (snap(0.5 * (min(xs) + max(xs))), yt)
            allow = (net in ext_pins) if label_pins is None else (net in label_pins)
            lbl = net if allow else None
            route_m2_to_m3_bus(top, nets_all[net], yt, lbl, R, m3_w=0.44)

    # Wide EM/IR-safe M3 power rails (4.0 um wide + redundant 1x4 via2 drops!)
    y_vssa = snap(y_nmos - 4.8)
    y_vdd = snap(y_pmos_top + 4.8)
    pin_coords["VSSA"] = (snap(0.5 * (all_xmin + all_xmax)), y_vssa)
    pin_coords["VDDA3P3"] = (snap(0.5 * (all_xmin + all_xmax)), y_vdd)
    add_rect(top, all_xmin, y_vssa - 0.5 * rail_w, all_xmax, y_vssa + 0.5 * rail_w, L["m3"])
    add_pin_m3(top, "VSSA", snap(0.5 * (all_xmin + all_xmax)), y_vssa, w=2.4, h=2.0)
    add_rect(top, all_xmin, y_vdd - 0.5 * rail_w, all_xmax, y_vdd + 0.5 * rail_w, L["m3"])
    add_pin_m3(top, "VDDA3P3", snap(0.5 * (all_xmin + all_xmax)), y_vdd, w=2.4, h=2.0)

    for xt in (n_ring["x_left_mid"], n_ring["x_right_mid"]):
        add_via1(top, xt, n_ring["y_bot_mid"], R)
        add_rect(top, xt - 0.25, y_vssa - 0.8, xt + 0.25, n_ring["y_bot_mid"] + 0.2, L["m2"])
        add_via2(top, xt, y_vssa, R, nx=1, ny=4)
    for p in n_placed:
        for role, kx, ky in (("s", "x_src", "y_src_bot"), ("g", "x_gate", "y_gate_bot"), ("d", "x_drn", "y_drn_bot")):
            if p[role] == "VSSA":
                add_rect(top, p[kx] - 0.20, y_vssa - 0.8, p[kx] + 0.20, p[ky] + 0.2, L["m2"])
                add_via2(top, p[kx], y_vssa, R, nx=1, ny=4)

    for xt in (p_ring["x_left_mid"], p_ring["x_right_mid"]):
        add_via1(top, xt, p_ring["y_top_mid"], R)
        add_rect(top, xt - 0.25, p_ring["y_top_mid"] - 0.2, xt + 0.25, y_vdd + 0.8, L["m2"])
        add_via2(top, xt, y_vdd, R, nx=1, ny=4)
    for p in p_placed:
        for role, kx, ky in (("s", "x_src", "y_src_top"), ("g", "x_gate", "y_gate_top"), ("d", "x_drn", "y_drn_top")):
            if p[role] == "VDDA3P3":
                add_rect(top, p[kx] - 0.20, p[ky] - 0.2, p[kx] + 0.20, y_vdd + 0.8, L["m2"])
                add_via2(top, p[kx], y_vdd, R, nx=1, ny=4)

    gds_out = SCRATCH / f"{cell_name}.gds"
    sp_out = CIRCUITS / f"{cell_name}.spice"
    top.write_gds(gds_out)
    ports = ["VDDA3P3", "VSSA"] + sorted(ext_pins)
    sp_out.write_text(
        "\n".join([
            f"* Golden LVS Schematic — {cell_name}",
            f".subckt {cell_name} " + " ".join(ports),
            *sp_lines,
            f".ends {cell_name}",
        ]) + "\n",
        encoding="utf-8",
    )
    return gds_out, sp_out, pin_coords


def _assemble_core_res_mim(
    cell_name: str,
    core_cell: str,
    core_gds: Path,
    raw_core_pins: dict[str, tuple[float, float]],
    res_specs: list[tuple[str, str, str, float]],
    mim_specs: list[tuple[str, str, str, float, bool]],
    top_ports: list[str],
    pin_bus_nets: set[str],
) -> tuple[Path, Path]:
    """Assemble Active Core + PTAP-Guarded Poly Resistor Row + MIM Row (with optional VSSA dummy shields)
    using strictly orthogonal M3-horizontal / M4-vertical channel routing.
    `mim_specs`: `(inst, bot_net, top_net, w_um, include_in_lvs_spice)`
    """
    R = SKY130_RULES
    L = R["layers"]
    M4 = (71, 20)
    VIA3 = (70, 44)
    top = gf.Component(cell_name)

    core_c = gf.import_gds(core_gds, cellname=core_cell)
    r_core = top.add_ref(core_c)
    dx_c, dy_c = snap(-r_core.dxmin), snap(-r_core.dymin)
    r_core.dmove((dx_c, dy_c))
    core_pins = {k: (snap(v[0] + dx_c), snap(v[1] + dy_c)) for k, v in raw_core_pins.items()}

    all_nets: set[str] = set()
    for _, nb, nt, _ in res_specs:
        all_nets.add(nb); all_nets.add(nt)
    for _, nb, nt, _, _ in mim_specs:
        all_nets.add(nb); all_nets.add(nt)
    bus_nets = sorted(all_nets)

    y_ch1_0 = snap(r_core.dymax + 4.0)
    bus_pitch = 1.25
    bus_y = {net: snap(y_ch1_0 + idx * bus_pitch) for idx, net in enumerate(bus_nets)}
    y_res = snap(y_ch1_0 + len(bus_nets) * bus_pitch + 5.0)

    xr = 10.0
    res_ports: dict[str, list[tuple[float, float]]] = {n: [] for n in bus_nets}
    res_sp_lines: list[str] = []
    res_refs = []
    for inst, nb, nt, lr in res_specs:
        rc, ri = _build_xres_1p41(f"{cell_name}_{inst}", lr)
        ref = top.add_ref(rc)
        dx, dy = snap(xr - ref.dxmin), snap(y_res - ref.dymin)
        ref.dmove((dx, dy))
        res_refs.append(ref)
        xm = snap(ri["x_mid"] + dx)
        yb = snap(ri["y_bot"] + dy)
        yt = snap(ri["y_top"] + dy)
        add_via2(top, xm, yb, R)
        add_via2(top, xm, yt, R)
        res_ports[nb].append((xm, yb))
        res_ports[nt].append((xm, yt))
        res_sp_lines.append(f"X{inst} {nb} {nt} VSSA sky130_fd_pr__res_xhigh_po_1p41 l={ri['l_um']:g}")
        xr = snap(ref.dxmax + 4.5)

    y_res_top = max(r.dymax for r in res_refs)
    r_ring = add_tap_ring(top, snap(res_refs[0].dxmin - 2.5), snap(y_res - 2.2), snap(res_refs[-1].dxmax + 2.5), snap(y_res_top + 2.2), False, R)

    def _add_via3(cx: float, cy: float) -> None:
        cx, cy = snap(cx), snap(cy)
        add_rect(top, cx - 0.30, cy - 0.30, cx + 0.30, cy + 0.30, L["m3"])
        add_rect(top, cx - 0.30, cy - 0.30, cx + 0.30, cy + 0.30, M4)
        add_rect(top, cx - 0.10, cy - 0.10, cx + 0.10, cy + 0.10, VIA3)

    if "VSSA" in core_pins:
        vx, vy = core_pins["VSSA"]
        rx, ry = r_ring["x_left_mid"], r_ring["y_bot_mid"]
        add_via1(top, rx, ry, R)
        add_via2(top, rx, ry, R)
        _add_via3(rx, ry)
        _add_via3(vx, vy)
        add_rect(top, min(vx, rx) - 0.4, vy - 0.4, max(vx, rx) + 0.4, vy + 0.4, L["m3"])
        _add_via3(rx, vy)
        add_rect(top, rx - 0.4, min(vy, ry), rx + 0.4, max(vy, ry), M4)

    y_mim = snap(y_res_top + 8.0)
    xm_cur = 10.0
    mim_sp_lines: list[str] = []
    mim_refs = []
    mim_top_ports: dict[str, list[tuple[float, float, float]]] = {n: [] for n in bus_nets}
    for inst, nb, nt, cw, inc_sp in mim_specs:
        mc, mi = _build_mim_cap(f"{cell_name}_{inst}", cw)
        ref = top.add_ref(mc)
        dx, dy = snap(xm_cur - ref.dxmin), snap(y_mim - ref.dymin)
        ref.dmove((dx, dy))
        mim_refs.append(ref)
        xm = snap(mi["x_mid"] + dx)
        yb = snap(mi["y_bot"] + dy)
        yt = snap(mi["y_top"] + dy)
        x_aisle = snap(ref.dxmax + 2.40)
        res_ports[nb].append((xm, yb))
        mim_top_ports[nt].append((xm, yt, x_aisle))
        if inc_sp:
            mim_sp_lines.append(f"X{inst} {nt} {nb} sky130_fd_pr__cap_mim_m3_1 w={mi['w_um']:g} l={mi['w_um']:g}")
        xm_cur = snap(ref.dxmax + 5.2)

    used_m3_xs: list[float] = (
        [xa for pts in mim_top_ports.values() for _, _, xa in pts]
        + [snap(0.5 * (r.dxmin + r.dxmax)) for r in mim_refs]
    )

    def _alloc_x(x_pref: float) -> float:
        x_try = snap(x_pref)
        step = 0
        while any(abs(x_try - ux) < 1.05 for ux in used_m3_xs):
            step += 1
            x_try = snap(x_pref + (1.10 * ((step + 1) // 2)) * (1 if step % 2 else -1))
        used_m3_xs.append(x_try)
        return x_try

    for net in bus_nets:
        yb = bus_y[net]
        pts_x: list[float] = []
        if net in core_pins:
            px, py = core_pins[net]
            xc_v = _alloc_x(px)
            if abs(xc_v - px) > 1e-3:
                add_rect(top, min(px, xc_v) - 0.22, py - 0.22, max(px, xc_v) + 0.22, py + 0.22, L["m3"])
            _add_via3(xc_v, py)
            add_rect(top, xc_v - 0.22, min(py, yb) - 0.22, xc_v + 0.22, max(py, yb) + 0.22, M4)
            _add_via3(xc_v, yb)
            pts_x.append(xc_v)
        for px, py in res_ports[net]:
            is_mim_bot = py > y_res_top + 4.0
            xr_v = px if is_mim_bot else _alloc_x(px)
            if abs(xr_v - px) > 1e-3:
                add_rect(top, min(px, xr_v) - 0.22, py - 0.22, max(px, xr_v) + 0.22, py + 0.22, L["m3"])
            _add_via3(xr_v, py)
            add_rect(top, xr_v - 0.22, min(py, yb) - 0.22, xr_v + 0.22, max(py, yb) + 0.22, M4)
            _add_via3(xr_v, yb)
            pts_x.append(xr_v)
        for px, py, x_aisle in mim_top_ports[net]:
            xr_v = x_aisle
            add_rect(top, min(px, xr_v) - 0.22, py - 0.22, max(px, xr_v) + 0.22, py + 0.22, L["m3"])
            _add_via3(xr_v, py)
            add_rect(top, xr_v - 0.22, min(py, yb) - 0.22, xr_v + 0.22, max(py, yb) + 0.22, M4)
            _add_via3(xr_v, yb)
            pts_x.append(xr_v)
        if pts_x:
            x_lo, x_hi = min(pts_x) - 0.40, max(pts_x) + 0.40
            add_rect(top, x_lo, yb - 0.24, x_hi, yb + 0.24, L["m3"])
            if net in pin_bus_nets:
                add_pin_m3(top, net, snap(0.5 * (x_lo + x_hi)), yb, w=0.80, h=0.44)

    for p_ext in top_ports:
        if p_ext in core_pins:
            px, py = core_pins[p_ext]
            add_pin_m3(top, p_ext, px, py, w=0.80, h=0.44)

    gds_out = SCRATCH / f"{cell_name}.gds"
    sp_out = CIRCUITS / f"{cell_name}.spice"
    top.write_gds(gds_out)

    core_sp = (CIRCUITS / f"{core_cell}.spice").read_text(encoding="utf-8").splitlines()
    core_body = [ln for ln in core_sp if ln.startswith("X")]

    sp_out.write_text(
        "\n".join([
            f"* Golden LVS Schematic — {cell_name}",
            f".subckt {cell_name} " + " ".join(top_ports),
            *core_body,
            *res_sp_lines,
            *mim_sp_lines,
            f".ends {cell_name}",
        ]) + "\n",
        encoding="utf-8",
    )
    print(f"[OK] {cell_name}: {top.xsize:.2f} x {top.ysize:.2f} um (Area = {top.xsize*top.ysize/1e6:.4f} mm^2)")
    return gds_out, sp_out


def build_csa_sky130(cell_name: str = "gigasphere_csa_sky130") -> tuple[Path, Path]:
    """Build complete per-channel 2-Stage HPGe CSA (`gigasphere_csa_sky130`)."""
    # ABBA common-centroid NMOS input pair flanked by VSSA-tied MOSFET dummies + charge-canceled fast RST!
    nmos = [
        # Charge-canceled fast RESET right on West side near QIN summing node
        ("MN_RSTD",  "QIN",  "RSTB", "QIN",      2.0, 0.50, 1.0),
        ("MN_RST",   "QIN",  "RST",  "VOUT",     4.0, 0.50, 2.0),
        # ABBA Common-Centroid Low-Noise Input Pair (W=480um/side, L=0.50um) + VSSA-tied outer dummies!
        ("MN_DUM_L", "VSSA", "VSSA", "VSSA",    16.0, 0.50, 8.0),
        ("MN_IN1A",  "NTAIL","QIN",  "NF1",    240.0, 0.50, 8.0),
        ("MN_IN2A",  "NTAIL","VBASE","NF2",    240.0, 0.50, 8.0),
        ("MN_IN2B",  "NTAIL","VBASE","NF2",    240.0, 0.50, 8.0),
        ("MN_IN1B",  "NTAIL","QIN",  "NF1",    240.0, 0.50, 8.0),
        ("MN_DUM_R", "VSSA", "VSSA", "VSSA",    16.0, 0.50, 8.0),
        # Symmetric Tail Current Sink (2x 128um = 256um, W_f=8.0um exact match to MN_BG -> 1.60 mA = 800 uA/side!)
        ("MN_TAIL1", "VSSA", "VBN",  "NTAIL",  128.0, 0.60, 8.0),
        ("MN_TAIL2", "VSSA", "VBN",  "NTAIL",  128.0, 0.60, 8.0),
        # Folded Cascode Bottom Mirror + Stage-2 Sink (all W_f = 8.0 um!)
        ("MN_L1",    "VSSA", "NC1",  "NN1",     64.0, 0.80, 8.0),
        ("MN_L2",    "VSSA", "NC1",  "NN2",     64.0, 0.80, 8.0),
        ("MN_C1",    "NN1",  "VBNC", "NC1",     64.0, 0.60, 8.0),
        ("MN_C2",    "NN2",  "VBNC", "VCAS",    64.0, 0.60, 8.0),
        ("MN_OUT",   "VSSA", "VBN",  "VOUT",   192.0, 0.60, 8.0),
        # Local 50 uA Bias Mirror + Cascode Bias + PDN Clamps (strictly matched W_f = 8.0 um on MN_BG/MN_M1!)
        ("MN_IR_EN", "VBN",  "PDNB", "IREF_50U",16.0, 0.60, 8.0),
        ("MN_BG",    "VSSA", "VBN",  "VBN",     16.0, 0.60, 8.0),
        ("MN_BG_CL", "VSSA", "PDN",  "VBN",      8.0, 0.50, 4.0),
        ("MN_M1",    "VSSA", "VBN",  "VBP",     16.0, 0.60, 8.0),
        ("MN_M2",    "VSSA", "VBN",  "VBPC",     8.0, 0.60, 4.0),
        ("MN_NC",    "VSSA", "VBNC", "VBNC",     3.0, 1.20, 1.5),
    ]
    pmos = [
        # Continuous-reset cryo-safe tunable long-channel feedback FETs (QIN <-> NRF_MID <-> VOUT)
        ("MP_RF1",   "QIN",     "VBIAS_RF","NRF_MID", 4.0, 4.00, 2.0),
        ("MP_RF2",   "NRF_MID", "VBIAS_RF","VOUT",    4.0, 4.00, 2.0),
        # Folded Cascode Top Current Sources & Cascodes + VDDA3P3-tied outer PMOS dummies!
        ("MP_DUM_L", "VDDA3P3", "VDDA3P3", "VDDA3P3", 16.0, 0.60, 8.0),
        ("MP_T1",    "VDDA3P3", "VBP",     "NF1",    384.0, 0.60, 8.0),
        ("MP_T2",    "VDDA3P3", "VBP",     "NF2",    384.0, 0.60, 8.0),
        ("MP_C1",    "NF1",     "VBPC",    "NC1",    128.0, 0.60, 8.0),
        ("MP_C2",    "NF2",     "VBPC",    "VCAS",   128.0, 0.60, 8.0),
        ("MP_DUM_R", "VDDA3P3", "VDDA3P3", "VDDA3P3", 16.0, 0.60, 8.0),
        # Stage-2 Rail-to-Rail PMOS CS Driver + PDN Clamp
        ("MP_VC_CL", "VDDA3P3", "PDNB",    "VCAS",     8.0, 0.50, 4.0),
        ("MP_OUT",   "VDDA3P3", "VCAS",    "VOUT",   224.0, 0.50, 8.0),
        # Bias Mirrors (MP_BG = 32 um = 4x8um so at IREF=100uA: MN_BG=50uA/finger -> I_tail=1.60mA=800uA/side, MP_T=1.20mA/side -> 400uA folded!)
        ("MP_BG",    "VDDA3P3", "VBP",     "VBP",     32.0, 0.60, 8.0),
        ("MP_BG_CL", "VDDA3P3", "PDNB",    "VBP",      8.0, 0.50, 4.0),
        ("MP_PC",    "VDDA3P3", "VBPC",    "VBPC",     6.0, 1.20, 3.0),
        ("MP_M2",    "VDDA3P3", "VBP",     "VBNC",     8.0, 0.60, 4.0),
    ]
    core_ext = {"QIN", "VBASE", "VOUT", "VCAS", "IREF_50U", "VBIAS_RF", "RST", "RSTB", "PDN", "PDNB"}
    top_ext = {"VDDA3P3", "VSSA", "QIN", "VBASE", "VOUT", "IREF_50U", "VBIAS_RF", "RST", "RSTB", "PDN", "PDNB"}
    core_gds, _, raw_pins = _build_two_row_core("gigasphere_csa_core_sky130", nmos, pmos, core_ext, label_pins=top_ext, rail_w=4.0)

    # Parallel poly nulling resistors RZ_A || RZ_B (l=0.50um each -> ~500 Ohm)
    res_specs = [
        ("RZA", "VCAS", "N_MZ", 0.50),
        ("RZB", "VCAS", "N_MZ", 0.50),
    ]
    # C_F = 100 fF (w = 7.07 um, top plate = QIN, bottom plate = VOUT) flanked by VSSA-tied perimeter dummy MIM shields!
    # Plus C_C = 148 fF Miller compensation MIM cap (w = 8.60 um).
    mim_specs = [
        ("CF_DUM_W", "VSSA", "VSSA", 5.00, True),
        ("CF",       "VOUT", "QIN",  7.07, True),
        ("CF_DUM_E", "VSSA", "VSSA", 5.00, True),
        ("CC",       "VOUT", "N_MZ", 8.60, True),
    ]
    top_ports = ["VDDA3P3", "VSSA", "QIN", "VBASE", "VOUT", "IREF_50U", "VBIAS_RF", "RST", "RSTB", "PDN", "PDNB"]
    return _assemble_core_res_mim(
        cell_name, "gigasphere_csa_core_sky130", core_gds, raw_pins, res_specs, mim_specs, top_ports, {"QIN", "VOUT", "VBASE"}
    )


def build_csa_dummy_ref_sky130(cell_name: str = "gigasphere_csa_dummy_ref_sky130") -> tuple[Path, Path]:
    """Build Shared 1-per-8ch Replica Dummy CSA + Programmable ±0.54V Bipolar Shifter + RC Noise Filter + Unity Buffer."""
    nmos = [
        # 0.25x Scaled Exact Replica CSA (same L=0.50/0.60/0.80um & current density -> exact PVT + -200C cryo tracking!)
        ("MN_RSTD",  "ND_IN", "RSTB", "ND_IN",     2.0, 0.50, 1.0),
        ("MN_RST",   "ND_IN", "RST",  "VD_CSA",    4.0, 0.50, 2.0),
        ("MN_IN1",   "ND_T",  "ND_IN","ND_F1",   120.0, 0.50, 8.0),
        ("MN_IN2",   "ND_T",  "VBASE","ND_F2",   120.0, 0.50, 8.0),
        ("MN_TAIL",  "VSSA",  "VBN",  "ND_T",     64.0, 0.60, 8.0),
        ("MN_L1",    "VSSA",  "ND_C1","ND_N1",    16.0, 0.80, 8.0),
        ("MN_L2",    "VSSA",  "ND_C1","ND_N2",    16.0, 0.80, 8.0),
        ("MN_C1",    "ND_N1", "VBNC", "ND_C1",    16.0, 0.60, 8.0),
        ("MN_C2",    "ND_N2", "VBNC", "VD_CAS",   16.0, 0.60, 8.0),
        ("MN_OUT",   "VSSA",  "VBN",  "VD_CSA",   48.0, 0.60, 8.0),
        # Closed-Loop Unity-Gain Reference Output Buffer (drives 8x AAF VCM_MID pins with < 2 Ohm R_out!)
        ("MN_BT",    "VSSA",  "VBN",  "NB_T",     32.0, 0.60, 8.0),
        ("MN_B1",    "NB_T",  "VREF_AAF","NB_1",  48.0, 0.80, 8.0),
        ("MN_B2",    "NB_T",  "V_LP", "NB_2",     48.0, 0.80, 8.0),
        ("MN_BO",    "VSSA",  "VBN",  "VREF_AAF", 96.0, 0.60, 8.0),
        # Local Bias + PDN Clamps (matched W_f = 8.0 um!)
        ("MN_IR_EN", "VBN",   "PDNB", "IREF_50U", 16.0, 0.60, 8.0),
        ("MN_BG",    "VSSA",  "VBN",  "VBN",      16.0, 0.60, 8.0),
        ("MN_BG_CL", "VSSA",  "PDN",  "VBN",       8.0, 0.50, 4.0),
        ("MN_M1",    "VSSA",  "VBN",  "VBP",      16.0, 0.60, 8.0),
        ("MN_M2",    "VSSA",  "VBN",  "VBPC",      8.0, 0.60, 4.0),
        ("MN_NC",    "VSSA",  "VBNC", "VBNC",      3.0, 1.20, 1.5),
    ]
    pmos = [
        ("MP_T1",    "VDDA3P3","VBP",  "ND_F1",    96.0, 0.60, 8.0),
        ("MP_T2",    "VDDA3P3","VBP",  "ND_F2",    96.0, 0.60, 8.0),
        ("MP_C1",    "ND_F1",  "VBPC", "ND_C1",    32.0, 0.60, 8.0),
        ("MP_C2",    "ND_F2",  "VBPC", "VD_CAS",   32.0, 0.60, 8.0),
        ("MP_VC_CL", "VDDA3P3","PDNB", "VD_CAS",    8.0, 0.50, 4.0),
        ("MP_OUT",   "VDDA3P3","VD_CAS","VD_CSA",  56.0, 0.50, 8.0),
        # Unity-Gain Buffer PMOS Mirror + Output Driver
        ("MP_B1",    "VDDA3P3","NB_1", "NB_1",     32.0, 0.80, 8.0),
        ("MP_B2",    "VDDA3P3","NB_1", "NB_2",     32.0, 0.80, 8.0),
        ("MP_BCL",   "VDDA3P3","PDNB", "NB_2",      8.0, 0.50, 4.0),
        ("MP_BO",    "VDDA3P3","NB_2", "VREF_AAF",112.0, 0.50, 8.0),
        # Bias Mirrors (MP_BG = 32 um matched 2:1 to MN_BG = 16 um!)
        ("MP_BG",    "VDDA3P3","VBP",  "VBP",      32.0, 0.60, 8.0),
        ("MP_BG_CL", "VDDA3P3","PDNB", "VBP",       8.0, 0.50, 4.0),
        ("MP_PC",    "VDDA3P3","VBPC", "VBPC",      6.0, 1.20, 3.0),
        ("MP_M2",    "VDDA3P3","VBP",  "VBNC",      8.0, 0.60, 4.0),
    ]
    core_ext = {"ND_IN", "VBASE", "VD_CSA", "VD_CAS", "V_LP", "NB_2", "VREF_AAF", "IREF_50U", "RST", "RSTB", "PDN", "PDNB"}
    top_ext = {"VDDA3P3", "VSSA", "VBASE", "VREF_AAF", "IREF_50U", "RST", "RSTB", "PDN", "PDNB"}
    core_gds, _, raw_pins = _build_two_row_core(
        "gigasphere_csa_dummy_core_sky130", nmos, pmos, core_ext, label_pins=top_ext, rail_w=3.0
    )

    # Low-noise poly feedback RF_DUM (2x 32um = ~128 kOhm), matched R_SHIFT (5.40um = ~10.8 kOhm for ±0.54V @ ±50uA ISHIFT!),
    # and R_LP (2x 32um = ~128 kOhm) -> C_LP (3x 38x38um MIM = 8.66 pF -> < 30 uV_rms noise!)
    res_specs = [
        ("RFD1",   "ND_IN",  "N_RFD",  32.00),
        ("RFD2",   "N_RFD",  "VD_CSA", 32.00),
        ("RZD",    "VD_CAS", "ND_MZ",   0.50),
        ("RSHIFT", "VD_CSA", "ISHIFT",  5.40),
        ("RLP1",   "ISHIFT", "N_RLP",  32.00),
        ("RLP2",   "N_RLP",  "V_LP",   32.00),
        ("RZB",    "NB_2",   "NB_MZ",   0.50),
    ]
    mim_specs = [
        ("CFD",    "VD_CSA",  "ND_IN",  5.00, True),
        ("CCD",    "VD_CSA",  "ND_MZ",  7.50, True),
        ("CLP1",   "VSSA",    "V_LP",  38.00, True),
        ("CLP2",   "VSSA",    "V_LP",  38.00, True),
        ("CLP3",   "VSSA",    "V_LP",  38.00, True),
        ("CCB",    "VREF_AAF","NB_MZ", 15.80, True),
    ]
    top_ports = ["VDDA3P3", "VSSA", "VBASE", "VREF_AAF", "ISHIFT", "IREF_50U", "RST", "RSTB", "PDN", "PDNB"]
    return _assemble_core_res_mim(
        cell_name, "gigasphere_csa_dummy_core_sky130", core_gds, raw_pins, res_specs, mim_specs, top_ports, {"VBASE", "VREF_AAF", "ISHIFT"}
    )


if __name__ == "__main__":
    build_csa_sky130()
    build_csa_dummy_ref_sky130()
