#!/usr/bin/env python3
"""Full 18-Stage Calibrated AMS ENOB Progression Across Every Experiment (65 MS/s):
  1. Original Baseline (`opt2` non-MoA, L=1.00x, 1.0x nominal bias)   [from ams_enob_comparison.json]
  2. MoA Baseline (`moa`, L=1.00x, 1.0x nominal bias)                 [from ams_enob_comparison.json]
  3. MoA @ 1.5x Bias (L=1.00x, pre-crowbar, 22.4 mW)                  [from biasgen_programmability_report.json]
  4. + Exp #5 + Crowbar Fix + Exp #3 (L=0.55x @ 1.5x, 12.36 mW)       [9-pt REAL C+CC PEX sweep on current S1 & S2 + real 3.3V Tier-D g_be]
  5. + Exp #2 (1.8V Thin-Oxide 80fF Tier-D Back-End, ~10.0 mW)        [same S1/S2 PEX + real 1.8V 80fF Tier-D g_be & 0.5x S6 handoff!]
"""

from __future__ import annotations

from concurrent.futures import ProcessPoolExecutor
import json
from pathlib import Path

import numpy as np
from numpy.polynomial.legendre import legfit, legval

from scripts.compare_opt2_vs_moa_pex import SIZING_JSON
from scripts.sim_ams_enob_comparison import _sim_one_vin, compute_fft_metrics
from scripts.sim_crowbar_and_exp3_pex import solve_biasgen_lscaled

ROOT = Path(__file__).resolve().parents[1]
SCRATCH = ROOT / "scratch"


def sweep_9pt_pex(sp: Path, cl_f: float, bias: dict) -> dict:
    vins = np.linspace(-0.32, 0.32, 9)
    tasks = [(str(sp), float(v), cl_f, bias) for v in vins]
    with ProcessPoolExecutor(max_workers=6) as ex:
        pts = list(ex.map(_sim_one_vin, tasks))
    vin_arr = np.array([p[0] for p in pts])
    vout_arr = np.array([p[1] for p in pts])
    u = vin_arr / 0.50
    poly = np.polyfit(u, vout_arr, deg=5)
    g_cl = float((vout_arr[-1] - vout_arr[0]) / (vin_arr[-1] - vin_arr[0]))
    return {"gain_cl_vv": round(g_cl, 4), "poly_coeffs_u": [float(c) for c in poly]}


def eval_18stage_enob(
    s1_tf: dict,
    s2_tf: dict,
    g_be_s7to17: float,
    ktc_be_uv: float = 280.0,
    s1_xtalk_uv: float = 65.0,
    s2_xtalk_uv: float = 85.0,
    handoff_s6_half: bool = False,
    seed: int = 42,
) -> dict:
    """Coherent 2048-pt 18-stage AMS pipeline ENOB using REAL extracted PEX S1, S2, AND Tier-D gains!"""
    rng = np.random.default_rng(seed)
    n_pts = 2048
    bin_sig = 101
    vref = 0.50
    vin = 0.47 * np.sin(2.0 * np.pi * bin_sig * np.arange(n_pts) / n_pts)

    p1 = np.poly1d(s1_tf["poly_coeffs_u"])
    p2 = np.poly1d(s2_tf["poly_coeffs_u"])
    ktc_uv = [95.0, 135.0, 190.0] + [260.0] * 3 + [ktc_be_uv] * 11

    v_cur = vin.copy()
    bits = np.zeros((17, n_pts), dtype=np.int32)
    for st in range(17):
        if st == 0:
            d = np.where(v_cur > 0.125, 1, np.where(v_cur < -0.125, -1, 0))
            u = np.clip((v_cur - d * 0.25) / 0.50, -0.95, 0.95)
            v_cur = p1(u) + rng.normal(0.0, np.hypot(ktc_uv[0], s1_xtalk_uv) * 1e-6, size=n_pts)
        elif st <= 2:
            d = np.where(v_cur > 0.125, 1, np.where(v_cur < -0.125, -1, 0))
            u = np.clip((v_cur - d * 0.25) / 0.50, -0.95, 0.95)
            v_cur = p2(u) + rng.normal(0.0, np.hypot(ktc_uv[st], s2_xtalk_uv) * 1e-6, size=n_pts)
        elif st <= 5:
            # Stages 4-6 (Tier-C, 3.3V); if handoff_s6_half on Stage 6 (st==5), gain=0.975 (half-scale into 1.8V!)
            d = np.where(v_cur > 0.125, 1, np.where(v_cur < -0.125, -1, 0))
            v_eff = v_cur - d * 0.25
            g_c = 0.975 if (handoff_s6_half and st == 5) else 1.85
            v_cur = g_c * v_eff + rng.normal(0.0, ktc_uv[st] * 1e-6, size=n_pts)
        else:
            # Stages 7-17 (Tier-D): if handoff_s6_half, operating on 0.5x reference (1.8V domain!)
            scale_ref = 0.5 if handoff_s6_half else 1.0
            th = 0.125 * scale_ref
            d = np.where(v_cur > th, 1, np.where(v_cur < -th, -1, 0))
            v_eff = v_cur - d * (0.25 * scale_ref)
            v_cur = g_be_s7to17 * v_eff + rng.normal(0.0, ktc_uv[st] * 1e-6, size=n_pts)
        bits[st] = d

    scale_18 = 0.5 if handoff_s6_half else 1.0
    b18 = np.where(v_cur > 0.25 * scale_18, 1.5, np.where(v_cur > 0.0, 0.5, np.where(v_cur > -0.25 * scale_18, -0.5, -1.5)))

    # Phase-A: Linear radix calibration
    X_lin = np.vstack([bits, b18[None, :], np.ones((1, n_pts))]).T
    w_cal, *_ = np.linalg.lstsq(X_lin, vin, rcond=None)
    cal_a = X_lin @ w_cal
    m_a = compute_fft_metrics(cal_a, bin_sig)

    # Phase-B: Legendre polynomial calibration (deg=7)
    u_a = cal_a / vref
    leg_c = legfit(u_a, vin - cal_a, deg=7)
    cal_b = cal_a + legval(u_a, leg_c)
    m_b = compute_fft_metrics(cal_b, bin_sig)

    return {"phase_a": m_a, "phase_b": m_b}


def main() -> None:
    s = json.loads(SIZING_JSON.read_text(encoding="utf-8"))
    b15 = solve_biasgen_lscaled(1.5, s, l_scale=0.55)
    sp_s1 = SCRATCH / "gigasphere_moa_stage1_tierA_sky130_pex_ccc.spice"
    sp_s2 = SCRATCH / "gigasphere_moa_stage2_tierB_sky130_pex_ccc.spice"

    print("Sweeping 9-point real Magic C+CC PEX curves for Exp #3 (L=0.55x) + Exp #5 + Crowbar-Fixed S1 & S2 @ 1.5x...")
    s1_tf = sweep_9pt_pex(sp_s1, 200e-15, b15)
    s2_tf = sweep_9pt_pex(sp_s2, 200e-15, b15)
    print(f"  S1 G_cl = {s1_tf['gain_cl_vv']:.4f} V/V | S2 G_cl = {s2_tf['gain_cl_vv']:.4f} V/V")

    # Load historical baseline transfer curves from ams_enob_comparison.json and exp2_1v8_backend_report.json
    ams_orig = json.loads((SCRATCH / "ams_enob_comparison.json").read_text(encoding="utf-8"))
    exp2 = json.loads((SCRATCH / "exp2_1v8_backend_report.json").read_text(encoding="utf-8"))
    # Pick best 1.8V 80fF Tier-D operating point (160 uA nominal -> 95.3 uA actual, G@65M = 1.715, 1.89 mW for 11 stages)
    best_1v8 = [r for r in exp2["sweep_1v8"] if r["i_nom_ua"] == 160.0][0]
    g_1v8_80ff = best_1v8["g_65m"]
    p_11_1v8 = best_1v8["p_11be_mw"]

    # Evaluate all 5 milestones with apples-to-apples REAL Tier-D g_be!
    tr = ams_orig["transfers"]
    # 1. Original opt2 (1.0x, pre-crowbar, g_be=0.727 on 3.3V Tier-D @ 1.0x)
    e_opt2 = eval_18stage_enob(tr["opt_s1"], tr["opt_s2"], g_be_s7to17=0.727)
    # 2. MoA Baseline (1.0x, pre-crowbar, g_be=0.727)
    e_moa10 = eval_18stage_enob(tr["moa_s1"], tr["moa_s2"], g_be_s7to17=0.727)
    # 3. Exp #5 + Crowbar Fix + Exp #3 (L=0.55x @ 1.5x, 12.36 mW, 3.3V Tier-D g_be=1.195)
    e_exp3 = eval_18stage_enob(s1_tf, s2_tf, g_be_s7to17=1.195, ktc_be_uv=280.0, handoff_s6_half=False)
    # 4. + Exp #2 (1.8V 80fF Tier-D Back-End with 0.5x S6 handoff, kTC drops sqrt(2) for 80fF -> 198 uV!)
    e_exp2 = eval_18stage_enob(s1_tf, s2_tf, g_be_s7to17=g_1v8_80ff, ktc_be_uv=198.0, handoff_s6_half=True)
    # 5. Reference: same S1/S2 with ideal back-end g_be=1.95 (to see ceiling of current front-end!)
    e_ideal_be = eval_18stage_enob(s1_tf, s2_tf, g_be_s7to17=1.95, ktc_be_uv=198.0, handoff_s6_half=False)

    # Walden FoM = P / (fs * 2^ENOB) in fJ/conv-step at fs = 65 MHz
    def _fom(p_mw: float, enob: float) -> float:
        return round((p_mw * 1e-3) / (65e6 * (2.0 ** enob)) * 1e15, 1)

    p_exp2_tot = round(12.36 - 3.32 + p_11_1v8, 2)
    rows = [
        ("1. Original opt2 (Non-MoA, L=1.0x, 1.0x)", 10.7, 0.727, e_opt2),
        ("2. MoA Baseline (L=1.0x, 1.0x)",           10.7, 0.727, e_moa10),
        ("3. + Exp #5 + Crowbar + Exp #3 (L=0.55x, 1.5x, 3.3V BE)", 12.36, 1.195, e_exp3),
        ("4. + Exp #2 (1.8V 80fF BE + 0.5x S6 Handoff)", p_exp2_tot, g_1v8_80ff, e_exp2),
        ("5. Ceiling check (Exp #3 FE + ideal 1.95x BE)", p_exp2_tot, 1.950, e_ideal_be),
    ]
    print("\n=== 18-STAGE CALIBRATED AMS ENOB PROGRESSION @ 65 MS/s (REAL C+CC PEX) ===")
    summary = []
    for name, pmw, gbe, res in rows:
        ea = res["phase_a"]["enob"]
        eb = res["phase_b"]["enob"]
        sfdr = res["phase_b"]["sfdr_db"]
        fom = _fom(pmw, eb)
        print(f"  {name:56s} | P={pmw:5.2f} mW | g_BE={gbe:.3f} | PhA={ea:5.2f}b | PhB={eb:5.2f}b (SFDR={sfdr:5.1f}dB) | FoM={fom:6.1f} fJ/cs")
        summary.append({"name": name, "p_mw": pmw, "g_be": gbe, "enob_a": ea, "enob_b": eb, "sfdr_b": sfdr, "fom_fj": fom})

    out_p = SCRATCH / "enob_progression_report.json"
    out_p.write_text(json.dumps({"s1_tf": s1_tf, "s2_tf": s2_tf, "summary": summary}, indent=2), encoding="utf-8")
    print(f"\n[OK] Saved ENOB progression report to {out_p}")


if __name__ == "__main__":
    main()
