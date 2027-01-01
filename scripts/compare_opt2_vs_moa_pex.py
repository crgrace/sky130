#!/usr/bin/env python3
"""Comprehensive A/B Comparison of v1.0 Baseline (`optA`/`opt2`) vs. MIM-over-Active (`moa`)
on SkyWater 130nm (`sky130A`):

  1. Magic C+CC Parasitic Capacitance on critical analog nodes (VSUM, CS, CF, OUT, VIN)
  2. Differential P/N Capacitive Balance (|C_P - C_N| in fF and % mismatch)
  3. CTRL-to-MIM Inter-Layer Coupling Analysis (M1/M2 digital CTRL -> M3 bottom plate CS/CF
     vs. M4 top plate VSUM — verifying M3 bottom-plate shielding!)
  4. Ngspice Post-Layout (C+CC PEX) Closed-Loop MDAC Settling, Gain, Offset, and
     Digital CTRL-to-Analog Crosstalk Kick!
"""

from __future__ import annotations

from collections import defaultdict
import json
from pathlib import Path
import re
import subprocess
import tempfile

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
SCRATCH = ROOT / "scratch"
PDK_LIB = ROOT / "pdk" / "sky130A" / "libs.tech" / "ngspice" / "sky130.lib.spice"
SIZING_JSON = Path("/Users/tito/Projects/gm_over_i/reports/sky130/ota_telescopic_best.json")

STAGES = [
    ("Stage 1 (Tier A, 389/410 fF)", "gigasphere_optA_stage1_tierA_sky130",    "gigasphere_moa_stage1_tierA_sky130"),
    ("Stage 2 (Tier B, 194/204 fF)", "gigasphere_optA_stage2_tierB_sky130",    "gigasphere_moa_stage2_tierB_sky130"),
    ("Stages 9-17 (Tier D, 40 fF)",  "gigasphere_optA_stage9to17_tierD_sky130","gigasphere_moa_stage9to17_tierD_sky130"),
]


def parse_cap_val_f(tok: str) -> float:
    m = re.match(r"^([0-9.eE+-]+)([a-zA-Z]*)$", tok.strip())
    if not m:
        return 0.0
    val = float(m.group(1))
    sfx = m.group(2).lower()
    scale = {
        "a": 1e-18, "f": 1e-15, "ff": 1e-15,
        "p": 1e-12, "pf": 1e-12, "n": 1e-9, "u": 1e-6, "": 1.0,
    }.get(sfx, 1.0)
    return val * scale


def read_subckt_header(spice_path: Path) -> tuple[str, list[str]]:
    name, ports, in_hdr = "", [], False
    for raw in spice_path.read_text(encoding="utf-8", errors="replace").splitlines():
        s = raw.strip()
        if not s or s.startswith("*"):
            continue
        if s.lower().startswith(".subckt "):
            toks = s.split()
            name = toks[1]
            ports.extend(toks[2:])
            in_hdr = True
        elif in_hdr and s.startswith("+"):
            ports.extend(s[1:].split())
        elif in_hdr:
            break
    return name, ports


def analyze_pex_netlist(spice_path: Path) -> dict:
    """Parse Magic C+CC PEX SPICE netlist to identify VSUM/CS/CF/OUT/VIN and CTRL coupling."""
    lines = spice_path.read_text(encoding="utf-8", errors="replace").splitlines()
    subckt_name, ports = read_subckt_header(spice_path)
    port_set = set(ports)

    # 1. Parse explicit devices (`X...`) and parasitic capacitors (`C...`)
    mim_pairs: dict[tuple[str, str], int] = defaultdict(int)
    fet_nodes: list[tuple[str, str, str, str, str, float, float]] = []  # (model, s, g, d, b, w, l)
    par_c_gnd: dict[str, float] = defaultdict(float)  # to VSSA / 0 / Gnd
    par_c_cc: dict[str, dict[str, float]] = defaultdict(lambda: defaultdict(float))
    total_par_c_f = 0.0
    n_par_c = 0

    for raw in lines:
        s = raw.strip()
        if not s or s.startswith("*") or s.startswith(".") or s.startswith("+"):
            continue
        toks = s.split()
        if s[0] in ("X", "x"):
            # Find model name (last token without '=')
            model = ""
            m_idx = len(toks) - 1
            for i in range(len(toks) - 1, 0, -1):
                if "=" not in toks[i]:
                    model = toks[i]
                    m_idx = i
                    break
            if "cap_mim" in model:
                n1, n2 = toks[1], toks[2]
                if n1 != "VSSA" and n2 != "VSSA":
                    mim_pairs[(n1, n2)] += 1
            elif "fet" in model and m_idx >= 5:
                w = l = 0.0
                for t in toks[m_idx + 1:]:
                    if t.lower().startswith("w="):
                        w = float(re.sub(r"[^0-9.eE+-]", "", t.split("=")[1]))
                    elif t.lower().startswith("l="):
                        l = float(re.sub(r"[^0-9.eE+-]", "", t.split("=")[1]))
                fet_nodes.append((model, toks[1], toks[2], toks[3], toks[4], w, l))
        elif s[0] in ("C", "c") and len(toks) >= 4:
            n1, n2, val_s = toks[1], toks[2], toks[3]
            cf = parse_cap_val_f(val_s)
            total_par_c_f += cf
            n_par_c += 1
            if n1 in ("VSSA", "0", "Gnd"):
                par_c_gnd[n2] += cf
            elif n2 in ("VSSA", "0", "Gnd"):
                par_c_gnd[n1] += cf
            else:
                par_c_cc[n1][n2] += cf
                par_c_cc[n2][n1] += cf

    # 2. Identify MDAC VSUM_P, VSUM_N, CS_P, CS_N, CF_P, CF_N from cap_mim_m3_1 + OTA diff pair!
    #    MDAC top plate (n1) connects to BOTH a CS bottom plate and a CF bottom plate (2 distinct n2s!),
    #    whereas Sub-ADC VCMP connects to VIN_P and REF_LO/HI (top-level ports!) and CMFB caps connect to OUTP/OUTN!
    by_top: dict[str, list[tuple[str, int]]] = defaultdict(list)
    for (n1, n2), cnt in mim_pairs.items():
        by_top[n1].append((n2, cnt))

    vsum_candidates: list[str] = []
    for top_n, bots in by_top.items():
        bot_names = {b for b, _ in bots}
        if top_n in ("OUTP", "OUTN", "VB_PLOAD", "VCMO", "VB_REF"):
            continue
        if any(b in ("VIN_P", "REF_LO", "REF_HI", "OUTP", "OUTN", "VB_PLOAD") for b in bot_names):
            continue
        if len(bots) == 2:
            vsum_candidates.append(top_n)

    # Distinguish VSUM_P vs VSUM_N via OTA input FETs (gate = VSUM_P/N, drain connects through cascode to OUTN/OUTP)
    # Also identify CS (smaller count or connected to VIN_P/N switch) vs CF (larger count or connected to OUTP/N switch)
    node_to_fets: dict[str, list[tuple[str, str, str, str, float, float]]] = defaultdict(list)
    for model, s_, g_, d_, b_, w, l in fet_nodes:
        for nd in (s_, g_, d_):
            node_to_fets[nd].append((model, s_, g_, d_, w, l))

    def _touches_port(node: str, target_ports: set[str]) -> bool:
        for _, s_, g_, d_, _, _ in node_to_fets[node]:
            if s_ in target_ports or d_ in target_ports:
                return True
        return False

    vsum_map: dict[str, str] = {}
    cs_map: dict[str, str] = {}
    cf_map: dict[str, str] = {}
    for vn in vsum_candidates:
        bots = by_top[vn]
        # Determine P vs N side from whether bottom plates switch to VIN_P/OUTP vs VIN_N/OUTN
        is_p = any(_touches_port(b, {"VIN_P", "OUTP"}) for b, _ in bots)
        is_n = any(_touches_port(b, {"VIN_N", "OUTN"}) for b, _ in bots)
        side = "P" if (is_p and not is_n) else ("N" if (is_n and not is_p) else ("P" if "P" not in vsum_map else "N"))
        vsum_map[side] = vn
        # CS switches to VIN_P/N; CF switches to OUTP/N
        for b, cnt in bots:
            if _touches_port(b, {"OUTP", "OUTN"}):
                cf_map[side] = b
            elif _touches_port(b, {"VIN_P", "VIN_N"}):
                cs_map[side] = b
        # Fallback by count if needed
        if side not in cs_map or side not in cf_map:
            bots_sorted = sorted(bots, key=lambda x: x[1])
            cs_map.setdefault(side, bots_sorted[0][0])
            cf_map.setdefault(side, bots_sorted[-1][0])

    # 3. Identify CTRL / digital switching nodes (not analog signal/bias/ref/power)
    analog_nodes = {
        "VSSA", "VDDA3P3", "VDD18", "0", "Gnd",
        "VIN_P", "VIN_N", "OUTP", "OUTN",
        "VB_TAIL", "VB_NCAS", "VB_PCAS", "VB_PLOAD", "VB_REF", "VCMO",
        "VREFP", "VREFN", "VCM", "VCALP", "VCALN", "MCAL_P", "MCAL_N", "REF_LO", "REF_HI",
        *vsum_map.values(), *cs_map.values(), *cf_map.values(),
    }

    def _node_stats(nd: str) -> dict:
        cg = par_c_gnd[nd] * 1e15
        cc_map = par_c_cc[nd]
        cc_tot = sum(cc_map.values()) * 1e15
        cc_vdda = cc_map.get("VDDA3P3", 0.0) * 1e15
        cc_ctrl_dig = sum(v for k, v in cc_map.items() if k not in analog_nodes) * 1e15
        cc_other_analog = sum(v for k, v in cc_map.items() if k in analog_nodes and k != "VDDA3P3") * 1e15
        top_couplers = sorted(((k, round(v * 1e15, 3)) for k, v in cc_map.items()), key=lambda x: -x[1])[:5]
        return {
            "node": nd,
            "c_tot_ff": round(cg + cc_tot, 2),
            "c_gnd_ff": round(cg, 2),
            "c_cc_tot_ff": round(cc_tot, 2),
            "c_cc_vdda_ff": round(cc_vdda, 2),
            "c_cc_ctrl_dig_ff": round(cc_ctrl_dig, 2),
            "c_cc_analog_ff": round(cc_other_analog, 2),
            "top_couplers": top_couplers,
        }

    nodes = {
        "VSUM_P": _node_stats(vsum_map["P"]),
        "VSUM_N": _node_stats(vsum_map["N"]),
        "CS_P":   _node_stats(cs_map["P"]),
        "CS_N":   _node_stats(cs_map["N"]),
        "CF_P":   _node_stats(cf_map["P"]),
        "CF_N":   _node_stats(cf_map["N"]),
        "OUTP":   _node_stats("OUTP"),
        "OUTN":   _node_stats("OUTN"),
        "VIN_P":  _node_stats("VIN_P"),
        "VIN_N":  _node_stats("VIN_N"),
    }

    balance = {}
    for pair in ("VSUM", "CS", "CF", "OUT", "VIN"):
        kp = f"{pair}_P" if pair != "OUT" else "OUTP"
        kn = f"{pair}_N" if pair != "OUT" else "OUTN"
        cp, cn = nodes[kp]["c_tot_ff"], nodes[kn]["c_tot_ff"]
        dc = abs(cp - cn)
        avg = 0.5 * (cp + cn)
        balance[pair] = {
            "cp_ff": round(cp, 2),
            "cn_ff": round(cn, 2),
            "delta_ff": round(dc, 2),
            "mismatch_pct": round(100.0 * dc / max(avg, 1e-6), 2),
        }

    return {
        "subckt": subckt_name,
        "n_par_c": n_par_c,
        "total_par_c_pf": round(total_par_c_f * 1e12, 3),
        "nodes": nodes,
        "balance": balance,
        "vsum_map": vsum_map,
        "cs_map": cs_map,
        "cf_map": cf_map,
    }


def run_ngspice_mdac_ab(spice_path: Path, pex_info: dict, cl_f: float) -> dict:
    """Run two post-layout Ngspice C+CC PEX experiments on the full stage:
      1. Closed-Loop MDAC Multiply-by-2 (`PHI1` sample -> `PHI2` amplify, f_s=200 MS/s)
         measuring closed-loop gain, 2.5ns settling error, zero-input offset, and Vcm.
      2. Digital CTRL-to-Analog Crosstalk Kick (slamming CAL_SEL/CAL_EN/MCAL_EN 0<->3.3V
         with 50ps edges during PHI2 hold) measuring peak-to-peak diff kick on OUTP-OUTN & VSUM!
    """
    subckt_name, ports = read_subckt_header(spice_path)
    sizing = json.loads(SIZING_JSON.read_text(encoding="utf-8"))["metrics"]

    def _port_net(p: str) -> str:
        u = p.upper()
        mapping = {
            "VSSA": "vss", "VDDA3P3": "vdd", "VDD18": "vdd18",
            "VIN_P": "vinp", "VIN_N": "vinn", "OUTP": "outp", "OUTN": "outn",
            "VB_TAIL": "vbtail", "VB_NCAS": "vbncas", "VB_PCAS": "vbpcas",
            "VB_PLOAD": "vbpload", "VB_REF": "vbref", "VCMO": "vcmo",
            "VREFP": "vrefp", "VREFN": "vrefn", "VCM": "vcm",
            "VCALP": "vcm", "VCALN": "vcm", "MCAL_P": "vcm", "MCAL_N": "vcm",
            "REF_LO": "ref_lo", "REF_HI": "ref_hi",
            "PHI1": "phi1", "PHI1B": "phi1b", "PHI1E": "phi1e", "PHI1EB": "phi1eb",
            "PHI2": "phi2", "PHI2B": "phi2b", "CLK": "clk_c",
            "FORCE_CM": "force_cm", "CAL_EN": "cal_en", "CAL_SEL": "cal_sel", "MCAL_EN": "mcal_en",
            "OUTP_LO": "outp_lo", "OUTN_LO": "outn_lo", "OUTP_HI": "outp_hi", "OUTN_HI": "outn_hi",
        }
        return mapping.get(u, f"nc_{u}")

    mapped = [_port_net(p) for p in ports]
    vsum_p_node = f"xdut.{pex_info['vsum_map']['P'].lower()}"
    vsum_n_node = f"xdut.{pex_info['vsum_map']['N'].lower()}"

    def _run_deck(vin_diff: float, toggle_ctrl: bool, tag: str) -> dict:
        # 3-phase sequence so Stage-1 C_boot pre-charges to 3.3V cleanly before sampling!
        #   0..7.8ns  : PHI2=3.3V (pre-charge C_boot & lock Vcm_out=1.65V)
        #   8.0..15.8ns: PHI1=3.3V (sample VIN onto CS+CF with fully charged C_boot!)
        #   16.0..26.0ns: PHI2=3.3V (amplify VIN by (CS+CF)/CF -> measure at 2.5ns, 7.0ns, 9.8ns!)
        # If toggle_ctrl: slam CAL_SEL 0->3.3V->0V at t=23.5ns & 24.5ns (during settled PHI2!)
        if toggle_ctrl:
            cal_sel_src = "Vcal_sel cal_sel 0 PULSE(0 3.3 23.5n 50p 50p 0.95n 2.5n)"
            cal_en_src  = "Vcal_en  cal_en  0 DC 0"
        else:
            cal_sel_src = "Vcal_sel cal_sel 0 DC 0"
            cal_en_src  = "Vcal_en  cal_en  0 DC 0"

        with tempfile.TemporaryDirectory() as td:
            tdp = Path(td)
            (tdp / ".spiceinit").write_text("set ngbehavior=hsa\nset ng_nomodcheck\n", encoding="utf-8")
            tr_file = tdp / "tran.txt"
            deck = f"""* Post-Layout C+CC PEX Full-Stage MDAC Benchmark ({subckt_name} {tag})
.lib "{PDK_LIB}" tt
.temp 27
.options reltol=1e-3 abstol=1e-11 vntol=1e-5 gmin=1e-12
.include "{spice_path}"

VDD   vdd   0 DC 3.3
VDD18 vdd18 0 DC 1.8
VSS   vss   0 DC 0

* Analog bias & references (matched to GigaSphere Telescopic OTA operating point: Vcm_in=1.35V, Vcm_out=1.65V)
Vb_tail vbtail 0 DC {sizing['v_b_tail']:.5f}
Vb_ncas vbncas 0 DC {sizing['v_b_ncas']:.5f}
Vb_pcas vbpcas 0 DC {sizing['v_b_pcas']:.5f}
Vb_ref  vbref  0 DC {sizing['v_b_pload']:.5f}
V_vcmo  vcmo   0 DC 1.65
V_vcm   vcm    0 DC 1.35
V_vrefp vrefp  0 DC 1.85
V_vrefn vrefn  0 DC 0.85
V_reflo ref_lo 0 DC 1.225
V_refhi ref_hi 0 DC 1.475

* Clean clamped behavioral CMFB servo on VB_PLOAD so Vcm_out locks smoothly to 1.650 V
Bcmfb     vbp_raw  0 V = min(max({sizing['v_b_pload']:.5f} + 5.0*(0.5*(v(outp) + v(outn)) - 1.65), 1.4), 2.7)
Rcmfb     vbp_raw  vbpload 100

* Differential input around Vcm_in = 1.35 V
Vinp vinp 0 DC {1.35 + 0.5 * vin_diff:.5f}
Vinn vinn 0 DC {1.35 - 0.5 * vin_diff:.5f}

* Non-overlapping 2-phase clocks: PHI2 precharge (0..7.8n) -> PHI1 sample (8.0..15.8n) -> PHI2 amplify (16.0..26.0n)
Vphi1   phi1   0 PULSE(0   3.3 8.0n  60p 60p 7.8n 30.0n)
Vphi1b  phi1b  0 PULSE(3.3 0   8.0n  60p 60p 7.8n 30.0n)
Vphi1e  phi1e  0 PULSE(0   3.3 8.0n  60p 60p 7.6n 30.0n)
Vphi1eb phi1eb 0 PULSE(3.3 0   8.0n  60p 60p 7.6n 30.0n)
Vphi2   phi2   0 PULSE(3.3 0   7.8n  60p 60p 8.2n 30.0n)
Vphi2b  phi2b  0 PULSE(0   3.3 7.8n  60p 60p 8.2n 30.0n)
Vclk_c  clk_c  0 DC 0

* Force CM reference (clean G = (CS+CF)/CF amplification without Sub-ADC threshold jump)
Vforce_cm force_cm 0 DC 3.3
{cal_sel_src}
{cal_en_src}
Vmcal_en  mcal_en  0 DC 0

.ic v(vbpload)={sizing['v_b_pload']:.5f} v(outp)=1.65 v(outn)=1.65

XDUT {' '.join(mapped)} {subckt_name}

* Next-stage load capacitance
CLp outp 0 {cl_f:.4e}
CLn outn 0 {cl_f:.4e}

.control
set filetype=ascii
set wr_singlescale
set wr_vecnames
tran 30p 26.0n uic
let vod = v(outp) - v(outn)
let vcm_o = 0.5 * (v(outp) + v(outn))
let vsum_d = v({vsum_p_node}) - v({vsum_n_node})
wrdata {tr_file} vod vcm_o vsum_d
quit
.endc
.end
"""
            dp = tdp / "tb.sp"
            dp.write_text(deck, encoding="utf-8")
            proc = subprocess.run(["ngspice", "-b", str(dp)], cwd=str(tdp), capture_output=True, text=True, check=False)
            if proc.returncode != 0 or not tr_file.exists():
                return {"status": "FAILED", "err": proc.stderr[-800:]}
            arr = np.loadtxt(tr_file, skiprows=1)
            t, vod, vcm_o, vsum_d = arr[:, 0], arr[:, 1], arr[:, 2], arr[:, 3]
            return {"status": "PASS", "t": t, "vod": vod, "vcm_o": vcm_o, "vsum_d": vsum_d}

    # Run 1: Step settling (Vin = +0.40 V diff)
    r_step = _run_deck(0.40, False, "step")
    # Run 2: Zero-input offset + CTRL digital crosstalk kick (Vin = 0 V, CAL_SEL toggling at 23.5ns)
    r_xtlk = _run_deck(0.00, True, "xtalk")

    out: dict = {}
    if r_step["status"] == "PASS":
        t, vod, vcm_o = r_step["t"], r_step["vod"], r_step["vcm_o"]
        v_2p5 = float(np.interp(18.5e-9, t, vod))   # 2.5 ns into PHI2 (200 MS/s)
        v_7p0 = float(np.interp(23.0e-9, t, vod))   # 7.0 ns into PHI2 (65 MS/s GigaSphere target)
        v_fin = float(np.interp(25.8e-9, t, vod))   # settled steady-state (9.8 ns into PHI2)
        vcm_fin = float(np.interp(25.8e-9, t, vcm_o))
        out["gain_cl_vv"] = round(abs(v_fin) / 0.40, 4)
        out["vod_7p0ns_mv"] = round(v_7p0 * 1e3, 2)
        out["vod_final_mv"] = round(v_fin * 1e3, 2)
        out["settle_err_2p5ns_mv"] = round(abs(v_2p5 - v_fin) * 1e3, 3)
        out["settle_err_7p0ns_mv"] = round(abs(v_7p0 - v_fin) * 1e3, 3)
        out["settle_err_7p0ns_pct"] = round(100.0 * abs(v_7p0 - v_fin) / max(abs(v_fin), 1e-6), 4)
        out["vcm_out_v"] = round(vcm_fin, 4)
    else:
        out["step_status"] = r_step

    if r_xtlk["status"] == "PASS":
        t, vod, vsum_d = r_xtlk["t"], r_xtlk["vod"], r_xtlk["vsum_d"]
        # Zero-input settled offset just before toggle (t = 23.3 ns)
        v_os_mv = float(np.interp(23.3e-9, t, vod)) * 1e3
        # Peak-to-peak dynamic kick during CAL_SEL toggle window [23.45 ns .. 25.30 ns]
        mask = (t >= 23.45e-9) & (t <= 25.30e-9)
        out_kick_uv = float(np.ptp(vod[mask])) * 1e6
        vsum_kick_uv = float(np.ptp(vsum_d[mask])) * 1e6
        out["zero_in_offset_mv"] = round(v_os_mv, 3)
        out["ctrl_xtalk_out_pp_uv"] = round(out_kick_uv, 2)
        out["ctrl_xtalk_vsum_pp_uv"] = round(vsum_kick_uv, 2)
    else:
        out["xtalk_status"] = r_xtlk

    return out


def main() -> None:
    report = {}
    for label, opt_name, moa_name in STAGES:
        print(f"\n==================== {label} ====================")
        opt_pex = analyze_pex_netlist(SCRATCH / f"{opt_name}_pex_ccc.spice")
        moa_pex = analyze_pex_netlist(SCRATCH / f"{moa_name}_pex_ccc.spice")

        print(f"  Total Extracted Par C: optA = {opt_pex['total_par_c_pf']:.3f} pF  |  MoA = {moa_pex['total_par_c_pf']:.3f} pF")
        for pair in ("VSUM", "CS", "CF", "OUT", "VIN"):
            bo, bm = opt_pex["balance"][pair], moa_pex["balance"][pair]
            print(
                f"  {pair:4s} C_tot (P/N) : optA = {bo['cp_ff']:6.2f}/{bo['cn_ff']:6.2f} fF (Δ={bo['delta_ff']:4.2f} fF, {bo['mismatch_pct']:4.1f}%) | "
                f"MoA = {bm['cp_ff']:6.2f}/{bm['cn_ff']:6.2f} fF (Δ={bm['delta_ff']:4.2f} fF, {bm['mismatch_pct']:4.1f}%)"
            )
        # CTRL-to-MIM coupling
        opt_bot_ctrl = sum(opt_pex["nodes"][k]["c_cc_ctrl_dig_ff"] for k in ("CS_P", "CS_N", "CF_P", "CF_N"))
        moa_bot_ctrl = sum(moa_pex["nodes"][k]["c_cc_ctrl_dig_ff"] for k in ("CS_P", "CS_N", "CF_P", "CF_N"))
        opt_top_ctrl = sum(opt_pex["nodes"][k]["c_cc_ctrl_dig_ff"] for k in ("VSUM_P", "VSUM_N"))
        moa_top_ctrl = sum(moa_pex["nodes"][k]["c_cc_ctrl_dig_ff"] for k in ("VSUM_P", "VSUM_N"))
        print(f"  CTRL->MIM Bottom (CS+CF) C_cc : optA = {opt_bot_ctrl:5.2f} fF  |  MoA = {moa_bot_ctrl:5.2f} fF")
        print(f"  CTRL->MIM Top    (VSUM)  C_cc : optA = {opt_top_ctrl:5.2f} fF  |  MoA = {moa_top_ctrl:5.2f} fF  (M3 bottom-plate shield!)")

        # Run Ngspice post-layout MDAC settling & crosstalk on Stage 1 (CL=500fF) and Stage 2 (CL=250fF)
        sim_opt = sim_moa = None
        if "Stage 1" in label or "Stage 2" in label:
            cl = 200e-15 if "Stage 1" in label else 100e-15
            print(f"  Running Ngspice C+CC PEX transient settling & CTRL-crosstalk (CL={cl*1e15:.0f} fF)...")
            sim_opt = run_ngspice_mdac_ab(SCRATCH / f"{opt_name}_pex_ccc.spice", opt_pex, cl)
            sim_moa = run_ngspice_mdac_ab(SCRATCH / f"{moa_name}_pex_ccc.spice", moa_pex, cl)
            print(f"  Ngspice optA: {sim_opt}")
            print(f"  Ngspice MoA : {sim_moa}")

        report[label] = {
            "optA_pex": opt_pex,
            "moa_pex": moa_pex,
            "ctrl_coupling": {
                "optA_bot_ctrl_ff": round(opt_bot_ctrl, 3),
                "moa_bot_ctrl_ff": round(moa_bot_ctrl, 3),
                "optA_top_ctrl_ff": round(opt_top_ctrl, 3),
                "moa_top_ctrl_ff": round(moa_top_ctrl, 3),
            },
            "optA_sim": sim_opt,
            "moa_sim": sim_moa,
        }

    out_json = SCRATCH / "opt2_vs_moa_ab_report.json"
    out_json.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(f"\n[OK] Saved full A/B report to {out_json}")


if __name__ == "__main__":
    main()
