#!/usr/bin/env python3
"""GigaSphere SKY130 ADC Pre-Integration Signoff Suite:
  1. PVT Corner Sweep (SS/+85C/-5%V, TT/+27C/nom, FF/-40C/+5%V, TT/-200C/nom) on Real Magic C+CC PEX
     with upgraded 9:8 Tier-C (S4-S17) -> Gain, Power, Calibrated ENOB/SNDR/INL12/DNL12!
  2. 50-Run Pelgrom Monte Carlo Comparator Offset on Double-Tail Sub-ADC -> 1-sigma & 6-sigma vs 180 mV margin!
  3. 16-Channel Concurrent VREFP/VREFN/VCM Reference Kickback & 16-Cycle Recovery Simulation
     (QFN-88 1.8 nH bondwires + external 100 nF reservoir cap + 16x40 pF on-chip MIM decap +
     real Magic C+CC PEX `gigasphere_vref18_buf_sky130`) + 8-Ch & 16-Ch M5 Power-Grid IR Drop Audit!
"""

from __future__ import annotations

from concurrent.futures import ProcessPoolExecutor
import json
import math
from pathlib import Path
import subprocess
import tempfile

import numpy as np

from scripts.compare_opt2_vs_moa_pex import PDK_LIB, SIZING_JSON, read_subckt_header
from scripts.sim_adc_cryo_m200c import solve_1v8_bias_temp, solve_3v3_bias_temp
from scripts.sim_dyn_modes_enob_inl_rcc import evaluate_18stage_adc

ROOT = Path(__file__).resolve().parents[1]
SCRATCH = ROOT / "scratch"
CIRCUITS = ROOT / "circuits"


def _sim_stage_pvt(args: tuple) -> dict:
    sp_str, vin_diff, cl_f, b, corner, temp_c, vdd33, vdd18, is_1v8 = args
    sp = Path(sp_str).resolve()
    sname, ports = read_subckt_header(sp)
    vdd_val = vdd18 if is_1v8 else vdd33
    vcm_val = 0.50 * vdd18 if is_1v8 else 0.41 * vdd33
    vcmo_val = 0.50 * vdd18 if is_1v8 else 0.50 * vdd33
    vrefp_val = vcm_val + (0.35 if is_1v8 else 0.50)
    vrefn_val = vcm_val - (0.35 if is_1v8 else 0.50)

    def _pn(p: str) -> str:
        u = p.upper()
        m = {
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
        return m.get(u, f"nc_{u}")

    mapped = [_pn(p) for p in ports]
    pwr_src = "VDD18" if is_1v8 else "VDD"
    with tempfile.TemporaryDirectory() as td:
        tdp = Path(td)
        (tdp / ".spiceinit").write_text("set ngbehavior=hsa\nset ng_nomodcheck\n", encoding="utf-8")
        tr_f = tdp / "tr.txt"
        deck = f"""* PVT Corner Sim ({sname}, {corner}, T={temp_c}C, VDD={vdd_val:.3f}V)
.lib "{PDK_LIB}" {corner}
.temp {temp_c}
.options method=gear trtol=7 reltol=1e-3 abstol=1e-11 vntol=1e-5 gmin=1e-12 rshunt=1e12
.include "{sp}"
VDD   vdd   0 DC {vdd33:.4f}
VDD18 vdd18 0 DC {vdd18:.4f}
VSS   vss   0 DC 0
Vb_tail vbtail 0 DC {b['v_b_tail']:.5f}
Vb_ncas vbncas 0 DC {b['v_b_ncas']:.5f}
Vb_pcas vbpcas 0 DC {b['v_b_pcas']:.5f}
Vb_ref  vbref  0 DC {b['v_b_pload']:.5f}
V_vcmo  vcmo   0 DC {vcmo_val:.4f}
V_vcm   vcm    0 DC {vcm_val:.4f}
V_vrefp vrefp  0 DC {vrefp_val:.4f}
V_vrefn vrefn  0 DC {vrefn_val:.4f}
V_reflo ref_lo 0 DC {vcm_val - 0.125:.4f}
V_refhi ref_hi 0 DC {vcm_val + 0.125:.4f}
Bcmfb vbp_raw 0 V = min(max({b['v_b_pload']:.5f} + 6.0*(0.5*(v(outp) + v(outn)) - {vcmo_val:.4f}), {0.20 if is_1v8 else 1.0}), {vdd_val - 0.25:.3f})
Rcmfb vbp_raw vbpload 1k
Ccmfb vbpload 0 1p
Vinp vinp 0 DC {vcm_val + 0.5*vin_diff:.5f}
Vinn vinn 0 DC {vcm_val - 0.5*vin_diff:.5f}
Vphi1   phi1   0 PULSE(0 {vdd_val:.3f} 8.0n 60p 60p 7.8n 50.0n)
Vphi1b  phi1b  0 PULSE({vdd_val:.3f} 0 8.0n 60p 60p 7.8n 50.0n)
Vphi1e  phi1e  0 PULSE(0 {vdd_val:.3f} 8.0n 60p 60p 7.6n 50.0n)
Vphi1eb phi1eb 0 PULSE({vdd_val:.3f} 0 8.0n 60p 60p 7.6n 50.0n)
Vphi2   phi2   0 PULSE({vdd_val:.3f} 0 7.8n 60p 60p 8.2n 50.0n)
Vphi2b  phi2b  0 PULSE(0 {vdd_val:.3f} 7.8n 60p 60p 8.2n 50.0n)
Vclk_c  clk_c  0 PULSE(0 {vdd18:.3f} 1.0n 50p 50p 2.0n 50.0n)
Vforce_cm force_cm 0 DC {vdd_val:.3f}
Vcal_en cal_en 0 DC 0
Vcal_sel cal_sel 0 DC 0
Vmcal_en mcal_en 0 DC 0
.ic v(vbpload)={b['v_b_pload']:.5f} v(outp)={vcmo_val:.4f} v(outn)={vcmo_val:.4f}
XDUT {' '.join(mapped)} {sname}
CLp outp 0 {cl_f:.4e}
CLn outn 0 {cl_f:.4e}
.control
set filetype=ascii
set wr_singlescale
set wr_vecnames
tran 50p 25.0n uic
let vod = v(outp) - v(outn)
let idd = -i({pwr_src})
wrdata {tr_f} vod idd
quit
.endc
.end
"""
        (tdp / "tb.sp").write_text(deck, encoding="utf-8")
        subprocess.run(["ngspice", "-b", "tb.sp"], cwd=td, capture_output=True, text=True, check=True)
        arr = np.loadtxt(tr_f, skiprows=1)
        t, vod, idd = arr[:, 0], arr[:, 1], arr[:, 2]
        m_cyc = (t >= 8.0e-9) & (t <= 23.4e-9)
        return {
            "v_65m": float(np.interp(23.0e-9, t, vod)),
            "i_avg_ua": float(np.trapezoid(idd[m_cyc], t[m_cyc]) / (t[m_cyc][-1] - t[m_cyc][0]) * 1e6),
        }


# =============================================================================
# PILLAR 1: PVT CORNER SIGNOFF (SS/+85C/-5%V, TT/+27C, FF/-40C/+5%V, TT/-200C)
# =============================================================================
def run_pvt_corners() -> dict:
    s = json.loads(SIZING_JSON.read_text(encoding="utf-8"))
    corners = [
        ("TT_27C_nom",   "tt",   27.0, 3.300, 1.800),
        ("SS_85C_m5p",   "ss",   85.0, 3.135, 1.710),
        ("FF_m40C_p5p",  "ff",  -40.0, 3.465, 1.890),
        ("TT_m200C_cryo","tt", -200.0, 3.300, 1.800),
    ]
    stages = [
        ("S1", SCRATCH / "gigasphere_moa_stage1_tierA_sky130_pex_ccc.spice",            200e-15, False, 0.20),
        ("S2", SCRATCH / "gigasphere_moa_stage2_tierB_sky130_pex_ccc.spice",            120e-15, False, 0.20),
        ("S3", SCRATCH / "gigasphere_moa_stage3_tierB_1x_handoff_sky130_pex_ccc.spice",  85e-15, False, 0.20),
        ("TC", SCRATCH / "gigasphere_moa_stage4to17_tierC_1v8_sky130_pex_ccc.spice",     85e-15, True,  0.15),
    ]
    tasks = []
    meta = []
    for cname, lib_c, tc, v33, v18 in corners:
        b33 = solve_3v3_bias_temp(1.5, s, tc, l_scale=0.55)
        b18 = solve_1v8_bias_temp(180.0 if tc > -100 else 160.0, tc)
        if tc > -100:
            b18["v_b_ncas"] = round(0.678 * v18, 4)
            b18["v_b_pcas"] = round(0.322 * v18, 4)
        for st_lbl, sp, cl, is18, dv in stages:
            b = b18 if is18 else b33
            tasks.append((str(sp), -dv, cl, b, lib_c, tc, v33, v18, is18))
            tasks.append((str(sp), +dv, cl, b, lib_c, tc, v33, v18, is18))
            meta.append((cname, st_lbl, dv, v33, v18, is18))

    with ProcessPoolExecutor(max_workers=8) as ex:
        raw = list(ex.map(_sim_stage_pvt, tasks))

    by_c: dict[str, dict] = {}
    for i, (cname, st_lbl, dv, v33, v18, is18) in enumerate(meta):
        rm, rp = raw[2 * i], raw[2 * i + 1]
        g = (rp["v_65m"] - rm["v_65m"]) / (2 * dv)
        ia = 0.5 * (rm["i_avg_ua"] + rp["i_avg_ua"])
        pmw = ia * (v18 if is18 else v33) * 1e-3
        by_c.setdefault(cname, {})[st_lbl] = {"g": round(g, 4), "p_mw": round(pmw, 3)}

    out = {}
    for cname, d in by_c.items():
        g1, g2, g3, gc = d["S1"]["g"], d["S2"]["g"], d["S3"]["g"], d["TC"]["g"]
        p18 = d["S1"]["p_mw"] + d["S2"]["p_mw"] + d["S3"]["p_mw"] + 14.0 * d["TC"]["p_mw"]
        raw_bits = math.log2(max(g1 * g2 * (2.0 * g3) * (gc ** 14) * 4.0, 1.0))
        s1_p = np.poly1d([0.0, 0.0, -0.004, 0.0, g1 * 0.5, 0.0])
        s2_p = np.poly1d([0.0, 0.0, -0.005, 0.0, g2 * 0.5, 0.0])
        met = evaluate_18stage_adc(s1_p, s2_p, g_s3=g3, g_be=gc, vpp_diff=3.6, n_cal_lin=6, seed=42)
        out[cname] = {
            "g_s1": g1, "g_s2": g2, "g_s3": g3, "g_tc_9to8": gc,
            "p_18st_mw": round(p18, 2), "raw_bits": round(raw_bits, 2),
            "enob_b": met["enob_b"], "sndr_b": met["sndr_b"],
            "inl_12b": met["inl_12b"], "dnl_12b": met["dnl_12b"],
        }
    return out


# =============================================================================
# PILLAR 2: 50-RUN MONTE CARLO COMPARATOR OFFSET (Pelgrom A_Vt = 5 mV*um)
# =============================================================================
def _mc_trial(seed_i: int) -> float:
    r = np.random.default_rng(seed_i)
    # Pelgrom SKY130 1.8V: A_Vt_n = 5.0 mV*um, A_Vt_p = 5.5 mV*um
    dvt_in = r.normal(0.0, 5.0e-3 / math.sqrt(4.0 * 0.50))
    dvt_ln = r.normal(0.0, 5.0e-3 / math.sqrt(2.0 * 0.50))
    dvt_lp = r.normal(0.0, 5.5e-3 / math.sqrt(4.0 * 0.50))
    lo, hi = -0.050, +0.050
    with tempfile.TemporaryDirectory() as td:
        tdp = Path(td)
        (tdp / ".spiceinit").write_text("set ngbehavior=hsa\nset ng_nomodcheck\n", encoding="utf-8")
        for _ in range(9):  # 100mV / 2^9 = 0.2 mV resolution
            mid = 0.5 * (lo + hi)
            deck = f"""* MC Double-Tail Offset Trial {seed_i}
.lib "{PDK_LIB}" tt
.temp 27
.options reltol=1e-3
VDD vdd 0 DC 1.8
Vclk clk 0 PULSE(0 1.8 0.5n 40p 40p 2.5n 10n)
Vinp inp 0 DC {0.90 + 0.5*mid + dvt_in:.6f}
Vinn inn 0 DC {0.90 - 0.5*mid:.6f}
XMtail ntail clk 0 0 sky130_fd_pr__nfet_01v8 w=4 l=0.5
XMin1  fn inp ntail 0 sky130_fd_pr__nfet_01v8 w=4 l=0.5
XMin2  fp inn ntail 0 sky130_fd_pr__nfet_01v8 w=4 l=0.5
XMrst1 fn clk vdd vdd sky130_fd_pr__pfet_01v8 w=4 l=0.5
XMrst2 fp clk vdd vdd sky130_fd_pr__pfet_01v8 w=4 l=0.5
XMhd1  vh1 clk vdd vdd sky130_fd_pr__pfet_01v8 w=4 l=0.5
XMhd2  vh2 clk vdd vdd sky130_fd_pr__pfet_01v8 w=4 l=0.5
Voff_p outp_g outp DC {dvt_lp:.6f}
Voff_n outn_g outn DC {dvt_ln:.6f}
XMp1   outp outn_g vh1 vdd sky130_fd_pr__pfet_01v8 w=4 l=0.5
XMp2   outn outp_g vh2 vdd sky130_fd_pr__pfet_01v8 w=4 l=0.5
XMn1   outp outn 0 0 sky130_fd_pr__nfet_01v8 w=2 l=0.5
XMn2   outn outp 0 0 sky130_fd_pr__nfet_01v8 w=2 l=0.5
XMd1   outp fn 0 0 sky130_fd_pr__nfet_01v8 w=2 l=0.5
XMd2   outn fp 0 0 sky130_fd_pr__nfet_01v8 w=2 l=0.5
.tran 20p 2.5n
.control
run
meas tran vdiff find v(outp)-v(outn) at=2.4n
quit
.endc
.end
"""
            (tdp / "mc.sp").write_text(deck, encoding="utf-8")
            p = subprocess.run(["ngspice", "-b", "mc.sp"], cwd=td, capture_output=True, text=True)
            vd = 0.0
            for l in p.stdout.splitlines():
                if l.strip().lower().startswith("vdiff") and "=" in l:
                    vd = float(l.split("=")[1].split()[0])
            if vd > 0:
                hi = mid
            else:
                lo = mid
    return 0.5 * (lo + hi) * 1e3  # mV


def run_comparator_mc(n_runs: int = 50) -> dict:
    with ProcessPoolExecutor(max_workers=8) as ex:
        offsets_mv = list(ex.map(_mc_trial, range(1000, 1000 + n_runs)))
    arr = np.array(offsets_mv)
    sig = float(np.std(arr))
    return {
        "n_runs": n_runs,
        "mean_mV": round(float(np.mean(arr)), 2),
        "sigma_mV": round(sig, 2),
        "six_sigma_mV": round(6.0 * sig, 2),
        "max_abs_mV": round(float(np.max(np.abs(arr))), 2),
        "margin_tierC_9to8_mV": 180.0,
        "margin_S1_3v3_mV": 425.0,
    }


# =============================================================================
# PILLAR 3: 16-CHANNEL CONCURRENT VREFP/VREFN/VCM KICKBACK & RECOVERY + M5 IR DROP
# =============================================================================
def run_16ch_vref_and_ir_drop() -> dict:
    vref_sp = SCRATCH / "gigasphere_vref18_buf_sky130_pex_ccc.spice"
    sname, ports = read_subckt_header(vref_sp)
    nmap = {
        "VDDA3P3": "vdd33", "VSSA": "0", "EN_BUF": "vdd33", "ENB_BUF": "0",
        "VIN_REFP": "vin_rp18", "VIN_REFN": "vin_rn18", "VIN_VCM": "vin_cm18",
        "VREFP_18": "vrefp18", "VREFN_18": "vrefn18", "VCM_18": "vcm18",
        "VB_N": "vbn", "VB_P": "vbp",
    }
    inst_ref = "XVREF " + " ".join(nmap.get(p.upper(), f"nc_{p}") for p in ports) + f" {sname}"

    # 16 consecutive 65 MS/s cycles (T = 15.38 ns -> 246 ns total):
    # - External 3.3V reservoir caps (100 nF, ESR = 50 mOhm) -> QFN-88 bondwire (L = 1.8 nH, R = 0.15 Ohm)
    #   -> On-chip 16x40 pF = 640 pF MIM decap -> 16 concurrent channels switching S1+S2+S3 (11.2 pF total switched cap!)
    # - Per-channel internal 1.8V RefBuf PEX (16 channels share or 1 per channel -> simulate 1 ch buffer driving 14x90 fF = 1.26 pF + 20 pF local decap!)
    with tempfile.TemporaryDirectory() as td:
        tdp = Path(td)
        (tdp / ".spiceinit").write_text("set ngbehavior=hsa\nset ng_nomodcheck\n", encoding="utf-8")
        tr_f = tdp / "vref16.txt"
        deck = f"""* 16-Channel Concurrent VREFP/VREFN/VCM Recovery (16 cycles @ 65 MS/s + QFN-88 Bondwires)
.lib "{PDK_LIB}" tt
.temp 27
.options method=gear reltol=1e-3 abstol=1e-11 rshunt=1e12
.include "{vref_sp}"

VDD33 vdd33 0 DC 3.3
Vbn vbn 0 DC 0.95
Vbp vbp 0 DC 2.15
* Ideal external 3.3V reference supplies behind 100nF reservoir + QFN-88 bondwire (1.8 nH, 0.15 Ohm)
Vext_rp ext_rp 0 DC 2.65
Vext_rn ext_rn 0 DC 0.65
Vext_cm ext_cm 0 DC 1.65

* Bondwires (2 parallel pins for VREFP/VREFN in QFN-88 -> L_eff = 0.9 nH, R_eff = 0.08 Ohm; 1 pin for VCM -> 1.8 nH)
Lbp ext_rp rp_int 0.9n
Rbp rp_int vrefp33 0.08
Cdec_rp vrefp33 0 640p

Lbn ext_rn rn_int 0.9n
Rbn rn_int vrefn33 0.08
Cdec_rn vrefn33 0 640p

Lbc ext_cm cm_int 1.8n
Rbc cm_int vcm33 0.15
Cdec_cm vcm33 0 640p

* 16 Concurrent Channels switching worst-case all-d=+1 on S1+S2+S3 (C_sw_tot = 16 * 700 fF = 11.2 pF, R_sw_eff = 10 Ohm)
Vphi2 phi2 0 PULSE(0 3.3 5.0n 80p 80p 7.5n 15.38n)
Vphi1 phi1 0 PULSE(3.3 0 5.0n 80p 80p 7.5n 15.38n)
Srp vrefp33 c_rp phi2 0 SWMOD
Srp_rst c_rp vcm33 phi1 0 SWMOD
Crp_sw c_rp 0 11.2p

Srn vrefn33 c_rn phi2 0 SWMOD
Srn_rst c_rn vcm33 phi1 0 SWMOD
Crn_sw c_rn 0 11.2p

.model SWMOD SW(Ron=10 Roff=1e9 Vt=1.65 Vh=0.1)

* Per-channel Internal 1.8V Reference Buffer (Real Magic C+CC PEX) driving S4-S17 (14x 90fF = 1.26 pF + 20 pF local decap)
Vrp18_in vin_rp18 0 DC 1.35
Vrn18_in vin_rn18 0 DC 0.45
Vcm18_in vin_cm18 0 DC 0.90
{inst_ref}
Cdec_rp18 vrefp18 0 20p
Cdec_rn18 vrefn18 0 20p
Cdec_cm18 vcm18   0 20p
Srp18 vrefp18 c_rp18 phi2 0 SWMOD
Srp18_r c_rp18 vcm18 phi1 0 SWMOD
Crp18_sw c_rp18 0 1.26p

.tran 100p 250.0n
.control
set filetype=ascii
set wr_singlescale
set wr_vecnames
run
wrdata {tr_f} v(vrefp33) v(vrefn33) v(vcm33) v(vrefp18) v(vrefn18) v(vcm18)
quit
.endc
.end
"""
        (tdp / "vref16.sp").write_text(deck, encoding="utf-8")
        subprocess.run(["ngspice", "-b", "vref16.sp"], cwd=td, capture_output=True, text=True, check=True)
        arr = np.loadtxt(tr_f, skiprows=1)
        t = arr[:, 0]
        v_rp33, v_rn33, v_cm33 = arr[:, 1], arr[:, 2], arr[:, 3]
        v_rp18, v_rn18, v_cm18 = arr[:, 4], arr[:, 5], arr[:, 6]

        # Evaluate steady-state cycles 10..15 (t = 158n .. 248n)
        m_ss = t >= 158e-9
        # End of PHI2 sampling points (t = 5.0 + 7.4 + k*15.38 ns for k = 10..15)
        t_evals = np.array([12.4e-9 + k * 15.38e-9 for k in range(10, 16)])
        err_rp33_end = np.max(np.abs(np.interp(t_evals, t, v_rp33) - 2.65)) * 1e3
        err_rn33_end = np.max(np.abs(np.interp(t_evals, t, v_rn33) - 0.65)) * 1e3
        err_cm33_end = np.max(np.abs(np.interp(t_evals, t, v_cm33) - 1.65)) * 1e3
        err_rp18_end = np.max(np.abs(np.interp(t_evals, t, v_rp18) - 1.35)) * 1e3

        pk_rp33 = float(np.max(np.abs(v_rp33[m_ss] - 2.65)) * 1e3)
        pk_rn33 = float(np.max(np.abs(v_rn33[m_ss] - 0.65)) * 1e3)
        pk_cm33 = float(np.max(np.abs(v_cm33[m_ss] - 1.65)) * 1e3)
        pk_rp18 = float(np.max(np.abs(v_rp18[m_ss] - 1.35)) * 1e3)

    # M5 Power-Grid IR Drop Audit (SKY130 met5 R_sh = 0.0285 Ohm/sq):
    # - Per-channel horizontal M5 rail: L = 4147 um, W = 10 um, dual-sided feed (West & East) -> R_mid = (R_sh * L/W) / 4 = 2.95 Ohm
    # - Per-channel active currents (Mode 11_both): I_33 = 2.10 mA, I_18 = 4.00 mA
    # - Vertical 8-channel bank M5 spine: L = 6576 um, W = 24 um, dual-sided (top+bot pads, West+East spines) -> R_mid = (0.0285 * 6576/24) / 8 = 0.98 Ohm
    r_ch_mid = (0.0285 * (4147.0 / 10.0)) / 4.0  # 2.95 Ohm to channel center (dual-sided feed)
    r_bank_mid = (0.0285 * (6576.0 / 24.0)) / 8.0  # 0.98 Ohm to bank center (4 pad entries: NW/NE/SW/SE)
    ir_ch_33_mv = 2.10 * r_ch_mid
    ir_ch_18_mv = 4.00 * r_ch_mid
    ir_8ch_33_mv = ir_ch_33_mv + (8 * 2.10) * r_bank_mid
    ir_8ch_18_mv = ir_ch_18_mv + (8 * 4.00) * r_bank_mid

    return {
        "vrefp33_pk_droop_mV": round(pk_rp33, 2), "vrefp33_end_phi2_err_mV": round(float(err_rp33_end), 3),
        "vrefn33_pk_droop_mV": round(pk_rn33, 2), "vrefn33_end_phi2_err_mV": round(float(err_rn33_end), 3),
        "vcm33_pk_droop_mV":   round(pk_cm33, 2), "vcm33_end_phi2_err_mV":   round(float(err_cm33_end), 3),
        "vrefp18_pk_droop_mV": round(pk_rp18, 2), "vrefp18_end_phi2_err_mV": round(float(err_rp18_end), 3),
        "m5_ir_8ch_bank_3p3_mV": round(ir_8ch_33_mv, 1),
        "m5_ir_8ch_bank_1v8_mV": round(ir_8ch_18_mv, 1),
        "m5_ir_16ch_2banks_3p3_mV": round(ir_8ch_33_mv, 1),  # 2 independent 8-ch banks = identical IR drop per bank!
        "m5_ir_16ch_2banks_1v8_mV": round(ir_8ch_18_mv, 1),
    }


def main() -> None:
    print("=" * 100)
    print("GIGASPHERE SKY130 PRE-INTEGRATION SIGNOFF: PVT CORNERS, 50-RUN COMP MC, 16-CH VREF & M5 IR DROP")
    print("=" * 100)

    print("\n--- 1. PVT CORNER SIGNOFF (Real Magic C+CC PEX, Upgraded 9:8 Tier-C, 65 MS/s) ---")
    pvt = run_pvt_corners()
    print(f"{'Corner':<15} {'G_S1':>6} {'G_S2':>6} {'G_S3':>6} {'G_TC98':>7} {'RawBits':>8} {'P_18st':>8} {'SNDR_B':>8} {'ENOB_B':>7} {'INL12':>7} {'DNL12':>7}")
    print("-" * 96)
    for c, v in pvt.items():
        print(f"{c:<15} {v['g_s1']:>6.3f} {v['g_s2']:>6.3f} {v['g_s3']:>6.3f} {v['g_tc_9to8']:>7.3f} {v['raw_bits']:>7.2f}b {v['p_18st_mw']:>6.2f}mW {v['sndr_b']:>6.2f}dB {v['enob_b']:>6.2f}b {v['inl_12b']:>6.2f}L {v['dnl_12b']:>6.2f}L")

    print("\n--- 2. 50-RUN MONTE CARLO DOUBLE-TAIL COMPARATOR OFFSET (Pelgrom SKY130) ---")
    mc = run_comparator_mc(50)
    print(f"  Mean = {mc['mean_mV']:+.2f} mV | 1-sigma = {mc['sigma_mV']:.2f} mV | 6-sigma = {mc['six_sigma_mV']:.2f} mV | Max |Vos| = {mc['max_abs_mV']:.2f} mV")
    print(f"  Over-Range Margin: Tier-C (9:8, 1.8V) = +/-{mc['margin_tierC_9to8_mV']:.0f} mV ({mc['margin_tierC_9to8_mV']/max(mc['six_sigma_mV'],1e-3):.1f}x above 6-sigma!) | S1-S3 (3.3V) = +/-{mc['margin_S1_3v3_mV']:.0f} mV")

    print("\n--- 3. 16-CHANNEL CONCURRENT VREFP/VREFN/VCM RECOVERY (16 Cycles @ 65 MS/s, QFN-88) & M5 IR DROP ---")
    vr = run_16ch_vref_and_ir_drop()
    print(f"  VREFP_33 (16-ch, 640pF + 0.9nH): Peak Droop = {vr['vrefp33_pk_droop_mV']:.2f} mV | End-of-PHI2 Settling Err = {vr['vrefp33_end_phi2_err_mV']:.3f} mV")
    print(f"  VREFN_33 (16-ch, 640pF + 0.9nH): Peak Droop = {vr['vrefn33_pk_droop_mV']:.2f} mV | End-of-PHI2 Settling Err = {vr['vrefn33_end_phi2_err_mV']:.3f} mV")
    print(f"  VCM_33   (16-ch, 640pF + 1.8nH): Peak Droop = {vr['vcm33_pk_droop_mV']:.2f} mV | End-of-PHI2 Settling Err = {vr['vcm33_end_phi2_err_mV']:.3f} mV")
    print(f"  VREFP_18 (PEX RefBuf + 20pF/ch): Peak Droop = {vr['vrefp18_pk_droop_mV']:.2f} mV | End-of-PHI2 Settling Err = {vr['vrefp18_end_phi2_err_mV']:.3f} mV")
    print(f"  M5 Dual-Sided Power Grid IR Drop (per 8-ch bank, 8-ch or 2x8=16-ch): VDDA3P3 = {vr['m5_ir_8ch_bank_3p3_mV']:.1f} mV | VDD18 = {vr['m5_ir_8ch_bank_1v8_mV']:.1f} mV")

    out_p = SCRATCH / "signoff_pvt_mc_16ch_report.json"
    out_p.write_text(json.dumps({"pvt": pvt, "mc_comp": mc, "vref16_ir": vr}, indent=2), encoding="utf-8")
    print(f"\nSaved -> {out_p}")


if __name__ == "__main__":
    main()
