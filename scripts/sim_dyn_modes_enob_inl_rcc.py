#!/usr/bin/env python3
"""Post-Layout Magic C+CC (4 SPI Dynamic-Bias Modes) & R+C+CC (TT Lowest-Power)
18-Stage K=3 GigaSphere ADC Simulation:
  - Extracts true 7-point large-signal nonlinear MDAC transfer curves (Vin_diff = -0.45..+0.45 V)
    at 65 MS/s (t_eval = 7.0 ns) directly from Magic PEX netlists in ngspice.
  - Evaluates full 18-stage K=3 pipeline with Phase-A (linear radix, N_cal=6) and
    Phase-B (linear + 5th-order Legendre nonlinear) calibration:
      * SNDR (dB), SFDR (dB), ENOB (bits) via 4096-pt coherent sine FFT (3.6 Vpp-diff)
      * Static Peak |INL| & Peak |DNL| (in 12-bit and 14-bit LSBs) via deterministic full-scale ramp
      * Full-cycle average 18-stage Power (mW) & Walden FoM (fJ/conv-step)
  - Compares C+CC across all 4 SPI modes (00_static, 01_sleep, 10_boost, 11_both) AND
    compares C+CC vs Magic `extresist` R+C+CC at TT (27C) in lowest-power mode (`11_both`).
"""

from __future__ import annotations

import argparse
from concurrent.futures import ProcessPoolExecutor
import json
from pathlib import Path
import subprocess
import tempfile

import numpy as np
from numpy.polynomial.legendre import legfit, legval

from scripts.compare_opt2_vs_moa_pex import PDK_LIB, SIZING_JSON, read_subckt_header
from scripts.sim_adc_cryo_m200c import solve_1v8_bias_temp
from scripts.sim_ams_enob_comparison import compute_fft_metrics
from scripts.sim_crowbar_and_exp3_pex import solve_biasgen_lscaled

ROOT = Path(__file__).resolve().parents[1]
SCRATCH = ROOT / "scratch"

VIN_SWEEP = [-0.45, -0.30, -0.15, 0.0, 0.15, 0.30, 0.45]
VIN_SWEEP_18 = [-0.25, -0.15, -0.075, 0.0, 0.075, 0.15, 0.25]


def _sim_stage_point(args: tuple) -> dict:
    sp_str, vin_diff, cl_f, b_hi, b_mid, b_lo, mode, is_1v8 = args
    sp = Path(sp_str).resolve()
    sname, ports = read_subckt_header(sp)
    vdd_val = 1.8 if is_1v8 else 3.3
    vcm_val = 0.90 if is_1v8 else 1.35
    vcmo_val = 0.90 if is_1v8 else 1.65
    vrefp_val = 1.25 if is_1v8 else 1.85
    vrefn_val = 0.55 if is_1v8 else 0.85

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
    vt_hi, vt_mid, vt_lo = b_hi["v_b_tail"], b_mid["v_b_tail"], b_lo["v_b_tail"]
    vp_hi, vp_mid, vp_lo = b_hi["v_b_pload"], b_mid["v_b_pload"], b_lo["v_b_pload"]

    if is_1v8 or mode == "00_static":
        vbt_src = f"Vb_tail vbtail 0 DC {vt_mid:.5f}"
        vbp_src = f"Vb_pff vbp_ff 0 DC {vp_mid:.5f}"
    elif mode == "01_sleep":
        vbt_src = f"Vb_tail vbtail 0 PWL(0 {vt_mid:.5f} 8.0n {vt_mid:.5f} 8.2n {vt_lo:.5f} 15.6n {vt_lo:.5f} 15.8n {vt_mid:.5f} 31n {vt_mid:.5f})"
        vbp_src = f"Vb_pff vbp_ff 0 PWL(0 {vp_mid:.5f} 8.0n {vp_mid:.5f} 8.2n {vp_lo:.5f} 15.6n {vp_lo:.5f} 15.8n {vp_mid:.5f} 31n {vp_mid:.5f})"
    elif mode == "10_boost":
        vbt_src = f"Vb_tail vbtail 0 PWL(0 {vt_mid:.5f} 15.7n {vt_mid:.5f} 15.9n {vt_hi:.5f} 17.6n {vt_hi:.5f} 17.8n {vt_mid:.5f} 31n {vt_mid:.5f})"
        vbp_src = f"Vb_pff vbp_ff 0 PWL(0 {vp_mid:.5f} 15.7n {vp_mid:.5f} 15.9n {vp_hi:.5f} 17.6n {vp_hi:.5f} 17.8n {vp_mid:.5f} 31n {vp_mid:.5f})"
    else:  # 11_both (Symmetric M9 + M7/M8: Sleep 0.20x on PHI1 -> 2.20x Boost for 1.8 ns -> 0.85x Linear settle!)
        vbt_src = f"Vb_tail vbtail 0 PWL(0 {vt_mid:.5f} 8.0n {vt_mid:.5f} 8.2n {vt_lo:.5f} 15.6n {vt_lo:.5f} 15.8n {vt_hi:.5f} 17.6n {vt_hi:.5f} 17.8n {vt_mid:.5f} 31n {vt_mid:.5f})"
        vbp_src = f"Vb_pff vbp_ff 0 PWL(0 {vp_mid:.5f} 8.0n {vp_mid:.5f} 8.2n {vp_lo:.5f} 15.6n {vp_lo:.5f} 15.8n {vp_hi:.5f} 17.6n {vp_hi:.5f} 17.8n {vp_mid:.5f} 31n {vp_mid:.5f})"

    pwr_src = "VDD18" if is_1v8 else "VDD"
    with tempfile.TemporaryDirectory() as td:
        tdp = Path(td)
        (tdp / ".spiceinit").write_text("set ngbehavior=hsa\nset ng_nomodcheck\n", encoding="utf-8")
        tr_f = tdp / "tr.txt"
        deck = f"""* MDAC Nonlinear PEX Sim ({sname}, mode={mode}, Vin={vin_diff:+.3f}V)
.lib "{PDK_LIB}" tt
.temp 27
.options method=gear trtol=7 reltol=1e-3 abstol=1e-11 vntol=1e-5 gmin=1e-12 rshunt=1e12
.include "{sp}"
VDD   vdd   0 DC 3.3
VDD18 vdd18 0 DC 1.8
VSS   vss   0 DC 0
{vbt_src}
{vbp_src}
Vb_ncas vbncas 0 DC {b_mid['v_b_ncas']:.5f}
Vb_pcas vbpcas 0 DC {b_mid['v_b_pcas']:.5f}
Vb_ref  vbref  0 DC {vp_mid:.5f}
V_vcmo  vcmo   0 DC {vcmo_val:.3f}
V_vcm   vcm    0 DC {vcm_val:.3f}
V_vrefp vrefp  0 DC {vrefp_val:.3f}
V_vrefn vrefn  0 DC {vrefn_val:.3f}
V_reflo ref_lo 0 DC {vcm_val - 0.125:.4f}
V_refhi ref_hi 0 DC {vcm_val + 0.125:.4f}
Bcmfb vbp_raw 0 V = min(max(v(vbp_ff) + 6.0*(0.5*(v(outp) + v(outn)) - {vcmo_val:.3f}), {0.20 if is_1v8 else 1.0}), {1.50 if is_1v8 else 2.8})
Rcmfb vbp_raw vbpload 1k
Ccmfb vbpload 0 1p
Vinp vinp 0 DC {vcm_val + 0.5*vin_diff:.5f}
Vinn vinn 0 DC {vcm_val - 0.5*vin_diff:.5f}
Vphi1   phi1   0 PULSE(0 {vdd_val} 8.0n 60p 60p 7.8n 50.0n)
Vphi1b  phi1b  0 PULSE({vdd_val} 0 8.0n 60p 60p 7.8n 50.0n)
Vphi1e  phi1e  0 PULSE(0 {vdd_val} 8.0n 60p 60p 7.6n 50.0n)
Vphi1eb phi1eb 0 PULSE({vdd_val} 0 8.0n 60p 60p 7.6n 50.0n)
Vphi2   phi2   0 PULSE({vdd_val} 0 7.8n 60p 60p 8.2n 50.0n)
Vphi2b  phi2b  0 PULSE(0 {vdd_val} 7.8n 60p 60p 8.2n 50.0n)
Vclk_c  clk_c  0 PULSE(0 1.8 1.0n 50p 50p 2.0n 50.0n)
Vforce_cm force_cm 0 DC {vdd_val}
Vcal_en cal_en 0 DC 0
Vcal_sel cal_sel 0 DC 0
Vmcal_en mcal_en 0 DC 0
.ic v(vbpload)={vp_mid:.5f} v(outp)={vcmo_val:.3f} v(outn)={vcmo_val:.3f}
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
        if np.sum(m_cyc) < 2:
            raise RuntimeError(f"Transient aborted early: {sname} mode={mode} vin={vin_diff} t_max={t[-1] if len(t) else 0}")
        i_avg = float(np.trapezoid(idd[m_cyc], t[m_cyc]) / (t[m_cyc][-1] - t[m_cyc][0]))
        return {
            "vin": vin_diff,
            "v_65m": float(np.interp(23.0e-9, t, vod)),
            "i_avg_ua": i_avg * 1e6,
        }


def _fit_stage_poly(pts: list[dict], vref_pex: float) -> tuple[np.poly1d, float, float]:
    xs = np.array([p["vin"] / vref_pex for p in pts])
    ys = np.array([p["v_65m"] for p in pts])
    coeffs = np.polyfit(xs, ys, deg=5)
    poly = np.poly1d(coeffs)
    # Small-signal linear slope around 0 (dVout/dVin)
    g_lin = float((poly(0.1) - poly(-0.1)) / (0.2 * vref_pex))
    # Cubic compression at full scale (u = 0.9) relative to linear
    v_fs = float(0.5 * (poly(0.9) - poly(-0.9)))
    v_lin = g_lin * 0.9 * vref_pex
    nl_pct = (v_fs - v_lin) / max(abs(v_lin), 1e-6) * 100.0
    return poly, g_lin, nl_pct


def evaluate_18stage_adc(
    s1_poly: np.poly1d,
    s2_poly: np.poly1d,
    g_s3: float,
    g_be: float,
    vpp_diff: float = 3.6,
    n_cal_lin: int = 6,
    seed: int = 42,
) -> dict:
    """Run 4096-pt coherent sine FFT (SNDR, SFDR, ENOB) AND 32,768-pt deterministic ramp (12b & 14b INL/DNL)
    on the full 18-stage K=3 pipeline with Phase-A (linear radix) and Phase-B (Legendre nonlinear) calibration.
    """
    rng = np.random.default_rng(seed)
    vref = 0.5 * vpp_diff
    scale_v = vref / 0.50

    g_s1_nom = float((s1_poly(0.1) - s1_poly(-0.1)) / (0.2 * 0.50))
    g_s2_nom = float((s2_poly(0.1) - s2_poly(-0.1)) / (0.2 * 0.50))

    # Fixed instance mismatch realization (0.3% 1-sigma MIM mismatch)
    mm_vec = 1.0 + rng.normal(0.0, 0.003, size=17)
    g_actual = []
    g_nom = []
    ktc_uv = []
    for st in range(1, 18):
        mm = mm_vec[st - 1]
        if st == 1:
            g_actual.append(g_s1_nom * mm); g_nom.append(g_s1_nom); ktc_uv.append(95.0)
        elif st == 2:
            g_actual.append(g_s2_nom * mm); g_nom.append(g_s2_nom); ktc_uv.append(135.0)
        elif st == 3:
            g_actual.append(g_s3 * mm); g_nom.append(g_s3); ktc_uv.append(135.0)
        else:
            g_actual.append(g_be * mm); g_nom.append(g_be); ktc_uv.append(198.0)

    def _run_adc(vin_arr: np.ndarray, add_noise: bool) -> tuple[np.ndarray, np.ndarray]:
        n = len(vin_arr)
        v_cur = vin_arr.copy()
        bits = np.zeros((17, n), dtype=np.int32)
        local_rng = np.random.default_rng(seed + 7)
        for idx in range(17):
            st = idx + 1
            in_1v8 = st > 3
            ref_cur = 0.5 * vref if in_1v8 else vref
            th = 0.25 * ref_cur
            d = np.where(v_cur > th, 1, np.where(v_cur < -th, -1, 0))
            v_eff = v_cur - d * (0.5 * ref_cur)
            if st == 1:
                u = np.clip(v_eff / ref_cur, -0.95, 0.95)
                v_next = s1_poly(u) * scale_v * (g_actual[idx] / g_s1_nom)
                noise_uv = np.hypot(ktc_uv[idx], 65.0)
            elif st == 2:
                u = np.clip(v_eff / ref_cur, -0.95, 0.95)
                v_next = s2_poly(u) * scale_v * (g_actual[idx] / g_s2_nom)
                noise_uv = np.hypot(ktc_uv[idx], 85.0)
            else:
                v_next = g_actual[idx] * v_eff
                noise_uv = ktc_uv[idx]
            if add_noise:
                v_cur = v_next + local_rng.normal(0.0, noise_uv * 1e-6, size=n)
            else:
                v_cur = v_next
            bits[idx] = d
        ref_18 = 0.5 * vref
        b18 = np.where(v_cur > 0.5 * ref_18, 1.5, np.where(v_cur > 0.0, 0.5, np.where(v_cur > -0.5 * ref_18, -0.5, -1.5)))
        return bits, b18

    # Nominal weights for uncalibrated tail stages
    w_nom = np.ones(18)
    for idx in range(16, -1, -1):
        w_nom[idx] = w_nom[idx + 1] * g_nom[idx] * (2.0 if (idx + 1) == 3 else 1.0)
    w_nom /= w_nom[0]

    # 1. Coherent 4096-pt Sine FFT (with thermal noise)
    n_fft = 4096
    bin_sig = 197
    vin_sine = 0.94 * vref * np.sin(2.0 * np.pi * bin_sig * np.arange(n_fft) / n_fft)
    bits_s, b18_s = _run_adc(vin_sine, add_noise=True)

    tail_s = np.sum([bits_s[i] * w_nom[i] for i in range(n_cal_lin, 17)], axis=0) + b18_s * w_nom[17]
    A_lin = np.column_stack([bits_s[i] for i in range(n_cal_lin)] + [tail_s, np.ones(n_fft)])
    w_lin, *_ = np.linalg.lstsq(A_lin, vin_sine, rcond=None)
    y_pha = A_lin @ w_lin

    # Phase-B: 5th-order Legendre polynomial nonlinear correction
    u_pha = np.clip(y_pha / vref, -1.0, 1.0)
    leg_c = legfit(u_pha, vin_sine, deg=5)
    y_phb = legval(u_pha, leg_c)

    m_a = compute_fft_metrics(y_pha, bin_sig)
    m_b = compute_fft_metrics(y_phb, bin_sig)

    # 2. Deterministic Full-Scale Ramp (262,144 points across ±0.92 * Vref -> 64 hits/code @ 12b) for Static INL / DNL
    n_ramp = 262144
    fs_span = 0.92 * vref
    vin_ramp = np.linspace(-fs_span, fs_span, n_ramp)
    bits_r, b18_r = _run_adc(vin_ramp, add_noise=False)
    tail_r = np.sum([bits_r[i] * w_nom[i] for i in range(n_cal_lin, 17)], axis=0) + b18_r * w_nom[17]
    A_r = np.column_stack([bits_r[i] for i in range(n_cal_lin)] + [tail_r, np.ones(n_ramp)])
    y_r_pha = A_r @ w_lin
    y_r_phb = legval(np.clip(y_r_pha / vref, -1.0, 1.0), leg_c)

    # Compute endpoint-corrected INL & DNL in LSBs for both 12-bit and 14-bit resolution
    err_v = y_r_phb - vin_ramp
    # Remove residual gain/offset endpoint line
    p_fit = np.polyfit(vin_ramp, err_v, 1)
    inl_v = err_v - np.polyval(p_fit, vin_ramp)

    def _inl_dnl_lsb(n_bits: int) -> tuple[float, float]:
        lsb = (2.0 * vref) / (2 ** n_bits)
        inl_max = float(np.max(np.abs(inl_v)) / lsb)
        # Code-histogram DNL on quantized output across active ramp range
        codes = np.floor((y_r_phb + vref) / lsb).astype(np.int64)
        c_lo = int(np.percentile(codes, 2)) + 2
        c_hi = int(np.percentile(codes, 98)) - 2
        counts = np.bincount(codes[(codes >= c_lo) & (codes <= c_hi)] - c_lo, minlength=(c_hi - c_lo + 1))
        mean_cnt = float(np.mean(counts))
        dnl = (counts - mean_cnt) / max(mean_cnt, 1e-9)
        dnl_max = float(np.max(np.abs(dnl)))
        return round(inl_max, 3), round(dnl_max, 3)

    inl12, dnl12 = _inl_dnl_lsb(12)
    inl14, dnl14 = _inl_dnl_lsb(14)

    return {
        "sndr_a": round(m_a["sndr_db"], 2),
        "enob_a": round(m_a["enob"], 2),
        "sndr_b": round(m_b["sndr_db"], 2),
        "sfdr_b": round(m_b["sfdr_db"], 2),
        "enob_b": round(m_b["enob"], 2),
        "inl_12b": inl12,
        "dnl_12b": dnl12,
        "inl_14b": inl14,
        "dnl_14b": dnl14,
    }


def run_suite(ext_tag: str, modes: list[str]) -> dict:
    s = json.loads(SIZING_JSON.read_text(encoding="utf-8"))
    b_hi = solve_biasgen_lscaled(2.20, s, l_scale=0.55)
    b_nom = solve_biasgen_lscaled(1.50, s, l_scale=0.55)
    b_set = solve_biasgen_lscaled(1.15, s, l_scale=0.55)
    b_lo = solve_biasgen_lscaled(0.20, s, l_scale=0.55)
    # Optimal 1.8V LVT Tier-C cascode-centered bias @ 27C (G_65M = 1.849 V/V!)
    b18 = solve_1v8_bias_temp(180.0, 27.0)
    b18["v_b_ncas"] = 1.22
    b18["v_b_pcas"] = 0.58

    s1_sp = SCRATCH / f"gigasphere_moa_stage1_tierA_sky130_pex_{ext_tag}.spice"
    s2_sp = SCRATCH / f"gigasphere_moa_stage2_tierB_sky130_pex_{ext_tag}.spice"
    s3_sp = SCRATCH / f"gigasphere_moa_stage3_tierB_1x_handoff_sky130_pex_{ext_tag}.spice"
    s4_sp = SCRATCH / f"gigasphere_moa_stage4to17_tierC_1v8_sky130_pex_{ext_tag}.spice"

    # First evaluate S3 (1x handoff) and S4..S17 (1.8V Tier-C) — static across modes (except S3 follows dynamic mode!)
    tasks = []
    # Tier-C 1.8V (2-pt gain + avg power)
    for dv in (-0.15, +0.15):
        tasks.append((str(s4_sp), dv, 85e-15, b18, b18, b18, "00_static", True))
    # For each mode: 7-pt S1, 7-pt S2, 2-pt S3
    for m in modes:
        b_mid = b_set if m in ("10_boost", "11_both") else b_nom
        for dv in VIN_SWEEP:
            tasks.append((str(s1_sp), dv, 200e-15, b_hi, b_mid, b_lo, m, False))
        for dv in VIN_SWEEP:
            tasks.append((str(s2_sp), dv, 120e-15, b_hi, b_mid, b_lo, m, False))
        for dv in (-0.20, +0.20):
            tasks.append((str(s3_sp), dv, 85e-15, b_hi, b_mid, b_lo, m, False))

    with ProcessPoolExecutor(max_workers=8) as ex:
        raw = list(ex.map(_sim_stage_point, tasks))

    # Unpack Tier-C
    r4m, r4p = raw[0], raw[1]
    g_be = (r4p["v_65m"] - r4m["v_65m"]) / 0.30
    p_be_14 = 14.0 * 0.5 * (r4m["i_avg_ua"] + r4p["i_avg_ua"]) * 1.8 * 1e-3
    idx = 2
    out = {"ext": ext_tag, "g_be_1v8": round(g_be, 4), "p_be_14_mW": round(p_be_14, 3), "modes": {}}

    for m in modes:
        p_s1 = raw[idx:idx + len(VIN_SWEEP)]; idx += len(VIN_SWEEP)
        p_s2 = raw[idx:idx + len(VIN_SWEEP)]; idx += len(VIN_SWEEP)
        r3m, r3p = raw[idx], raw[idx + 1]; idx += 2

        s1_poly, g_s1, nl_s1 = _fit_stage_poly(p_s1, 0.50)
        s2_poly, g_s2, nl_s2 = _fit_stage_poly(p_s2, 0.50)
        g_s3 = (r3p["v_65m"] - r3m["v_65m"]) / 0.40

        p1_mw = float(np.mean([p["i_avg_ua"] for p in p_s1])) * 3.3 * 1e-3
        p2_mw = float(np.mean([p["i_avg_ua"] for p in p_s2])) * 3.3 * 1e-3
        p3_mw = 0.5 * (r3m["i_avg_ua"] + r3p["i_avg_ua"]) * 3.3 * 1e-3
        p_tot_mw = p1_mw + p2_mw + p3_mw + p_be_14

        met = evaluate_18stage_adc(s1_poly, s2_poly, g_s3=g_s3, g_be=g_be, vpp_diff=3.6, n_cal_lin=6, seed=42)
        fom_fj = (p_tot_mw * 1e-3) / (65e6 * (2 ** met["enob_b"])) * 1e15

        out["modes"][m] = {
            "g_s1": round(g_s1, 4), "nl_s1_pct": round(nl_s1, 3),
            "g_s2": round(g_s2, 4), "nl_s2_pct": round(nl_s2, 3),
            "g_s3": round(g_s3, 4),
            "p_s1_mW": round(p1_mw, 3), "p_s2_mW": round(p2_mw, 3), "p_s3_mW": round(p3_mw, 3),
            "p_18st_mW": round(p_tot_mw, 3),
            "fom_fj": round(fom_fj, 2),
            **met,
        }
    return out


def _print_table(title: str, res: dict) -> None:
    print(f"\n=== {title} (ext={res['ext'].upper()}, Tier-C 1.8V G={res['g_be_1v8']:.3f}, P_14={res['p_be_14_mW']:.2f} mW) ===")
    hdr = f"{'Mode':<11} {'G_S1':>6} {'NL1%':>6} {'G_S2':>6} {'P_18st':>8} {'SNDR_A':>7} {'SNDR_B':>7} {'SFDR_B':>7} {'ENOB_B':>7} {'INL12':>7} {'DNL12':>7} {'INL14':>7} {'FoM':>7}"
    print(hdr)
    print("-" * len(hdr))
    for m, v in res["modes"].items():
        print(
            f"{m:<11} {v['g_s1']:>6.3f} {v['nl_s1_pct']:>+6.2f} {v['g_s2']:>6.3f} "
            f"{v['p_18st_mW']:>6.2f}mW {v['sndr_a']:>6.2f}dB {v['sndr_b']:>6.2f}dB {v['sfdr_b']:>6.1f}dB "
            f"{v['enob_b']:>6.2f}b {v['inl_12b']:>6.2f}L {v['dnl_12b']:>6.2f}L {v['inl_14b']:>6.2f}L {v['fom_fj']:>5.1f}fJ"
        )


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--phase", choices=["ccc", "rcc", "both"], default="ccc")
    args = ap.parse_args()

    out_json = SCRATCH / "dyn_modes_enob_inl_rcc_report.json"
    saved = json.loads(out_json.read_text(encoding="utf-8")) if out_json.exists() else {}

    if args.phase in ("ccc", "both"):
        r_ccc = run_suite("ccc", ["00_static", "01_sleep", "10_boost", "11_both"])
        _print_table("C+CC PEX — ALL 4 SPI DYNAMIC-BIAS MODES @ 65 MS/s (TT, 27C)", r_ccc)
        saved["ccc"] = r_ccc

    if args.phase in ("rcc", "both"):
        r_rcc = run_suite("rcc", ["01_sleep", "11_both"])
        _print_table("R+C+CC (extresist) PEX — LOWEST-POWER MODES (01_sleep & 11_both) @ 65 MS/s (TT, 27C)", r_rcc)
        saved["rcc"] = r_rcc

    out_json.write_text(json.dumps(saved, indent=2), encoding="utf-8")
    print(f"\nSaved -> {out_json}")


if __name__ == "__main__":
    main()
