#!/usr/bin/env python3
"""Trade-Off Experiment:
  1. Optimal `3.3 V Tier-C -> 1.8 V 80fF Tier-D` (`0.5x` Gain-of-1) Handoff Stage (`K_handoff = 3..8`)
     -> Power (mW), Area (mm^2), Calibrated ENOB (@ 1.0 Vpp and full 3.6 Vpp), Walden FoM (fJ/cs)
  2. Number of Calibrated Stages (`N_cal = 1..17`) with realistic 0.3% 1-sigma MIM mismatch +
     real extracted PEX stage gains (10-seed Monte Carlo) -> exact knee for Phase-A & Phase-B ENOB!
"""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
from numpy.polynomial.legendre import legfit, legval

from scripts.sim_ams_enob_comparison import compute_fft_metrics

ROOT = Path(__file__).resolve().parents[1]
SCRATCH = ROOT / "scratch"


def sim_pipeline(
    s1_poly: np.poly1d,
    s2_poly: np.poly1d,
    k_handoff: int,
    n_cal_lin: int,
    vpp_diff: float = 3.6,
    g_be_1v8: float = 1.715,
    g_tc_3v3: float = 1.850,
    cap_mismatch_sigma: float = 0.003,
    seed: int = 42,
) -> dict:
    """Simulate 18-stage pipeline with real PEX S1/S2 nonlinearity + real Tier-C/Tier-D gains,
    0.5x Gain-of-1 handoff at stage `k_handoff` (1-indexed: e.g. 6 = Stage 6 is 1x handoff, S7..S17 are 1.8V!),
    and linear radix calibration on ONLY the first `n_cal_lin` stages (remaining stages use fixed nominal weights).
    """
    rng = np.random.default_rng(seed)
    n_pts = 2048
    bin_sig = 101
    # Scale reference & input swing cleanly: vref = vpp_diff / 2 (peak differential)
    vref = 0.5 * vpp_diff
    vin = 0.94 * vref * np.sin(2.0 * np.pi * bin_sig * np.arange(n_pts) / n_pts)
    # Normalize PEX transfer curves (measured at vref_pex = 0.50 V) to vref
    scale_v = vref / 0.50

    # Physical kT/C + OTA thermal noise per stage (uV rms):
    #   S1: 389/410fF -> 95 uV, S2: 194/204fF -> 135 uV, S3: 194/204fF -> 135 uV
    #   3.3V Tier-C (100fF): 190 uV | 1.8V Tier-D (80fF): 198 uV
    #   Handoff stage (1x gain): still 3.3V Tier-C (or Tier-B if K=3)
    g_actual = []
    g_nom_fixed = []
    ktc_uv = []
    for st in range(1, 18):  # 1..17
        mm = 1.0 + rng.normal(0.0, cap_mismatch_sigma)
        if st == 1:
            g_actual.append(1.8404 * mm)
            g_nom_fixed.append(1.8404)
            ktc_uv.append(95.0)
        elif st <= 3:
            g_base = 0.975 if st == k_handoff else 1.7678
            g_actual.append(g_base * mm)
            g_nom_fixed.append(g_base)
            ktc_uv.append(135.0)
        elif st < k_handoff:
            g_actual.append(g_tc_3v3 * mm)
            g_nom_fixed.append(g_tc_3v3)
            ktc_uv.append(190.0)
        elif st == k_handoff:
            # 0.5x Gain-of-1 handoff stage (3.3V -> 1.8V)
            g_actual.append(0.975 * mm)
            g_nom_fixed.append(0.975)
            ktc_uv.append(190.0)
        else:
            # 1.8V 80fF Tier-D stage
            g_actual.append(g_be_1v8 * mm)
            g_nom_fixed.append(g_be_1v8)
            ktc_uv.append(198.0)

    v_cur = vin.copy()
    bits = np.zeros((17, n_pts), dtype=np.int32)
    for idx in range(17):
        st = idx + 1
        in_1v8 = st > k_handoff
        ref_cur = 0.5 * vref if in_1v8 else vref
        th = 0.25 * ref_cur
        d = np.where(v_cur > th, 1, np.where(v_cur < -th, -1, 0))
        v_eff = v_cur - d * (0.5 * ref_cur)
        if st == 1:
            u = np.clip(v_eff / ref_cur, -0.95, 0.95)
            v_next = s1_poly(u) * scale_v * (g_actual[idx] / 1.8404)
            noise_uv = np.hypot(ktc_uv[idx], 65.0)
        elif st <= 3 and st != k_handoff:
            u = np.clip(v_eff / ref_cur, -0.95, 0.95)
            v_next = s2_poly(u) * scale_v * (g_actual[idx] / 1.7678)
            noise_uv = np.hypot(ktc_uv[idx], 85.0)
        else:
            v_next = g_actual[idx] * v_eff
            noise_uv = ktc_uv[idx]
        v_cur = v_next + rng.normal(0.0, noise_uv * 1e-6, size=n_pts)
        bits[idx] = d

    ref_18 = 0.5 * vref
    b18 = np.where(v_cur > 0.5 * ref_18, 1.5, np.where(v_cur > 0.0, 0.5, np.where(v_cur > -0.5 * ref_18, -0.5, -1.5)))

    # Nominal backend weight vector for uncalibrated tail stages (idx >= n_cal_lin)
    w_nom = np.ones(18)
    for idx in range(16, -1, -1):
        # Note: if stage (idx+1) is the 0.5x handoff, downstream bits have 0.5x reference
        w_nom[idx] = w_nom[idx + 1] * g_nom_fixed[idx] * (2.0 if (idx + 1) == k_handoff else 1.0)
    w_nom /= w_nom[0]

    # Collapse uncalibrated tail (n_cal_lin .. 17) into ONE fixed-radix residual code!
    tail_code = np.zeros(n_pts)
    for idx in range(n_cal_lin, 17):
        tail_code += bits[idx] * w_nom[idx]
    tail_code += b18 * w_nom[17]

    # Calibrate weights ONLY for stages 0 .. n_cal_lin-1 (plus 1 global scale on tail_code + DC offset)
    cols = [bits[i] for i in range(n_cal_lin)] + [tail_code, np.ones(n_pts)]
    X = np.vstack(cols).T
    w_fit, *_ = np.linalg.lstsq(X, vin, rcond=None)
    cal_a = X @ w_fit
    m_a = compute_fft_metrics(cal_a, bin_sig)

    # Phase-B Legendre polynomial calibration (deg=7)
    u_a = cal_a / vref
    leg_c = legfit(u_a, vin - cal_a, deg=7)
    cal_b = cal_a + legval(u_a, leg_c)
    m_b = compute_fft_metrics(cal_b, bin_sig)
    return {"enob_a": m_a["enob"], "enob_b": m_b["enob"], "sfdr_b": m_b["sfdr_db"]}


def channel_power_and_area(k_handoff: int) -> tuple[float, float]:
    """Exact 18-stage analog power (mW @ 65 MS/s) and area (mm^2) vs handoff stage K."""
    # Real extracted PEX powers @ 65 MS/s (1.5x FE, 160uA 80fF 1.8V Tier-D):
    p_s1 = 0.841 * 3.3        # 2.775 mW
    p_s2 = 0.463 * 3.3        # 1.528 mW (S2, S3)
    p_tc = 0.324 * 3.3        # 1.069 mW (each 3.3V Tier-C stage)
    p_td18 = 0.0953 * 1.8     # 0.172 mW (each 1.8V 80fF Tier-D stage)
    n_tc = max(0, k_handoff - 3)      # Stages 4..K on 3.3V Tier-C
    n_td = 17 - k_handoff             # Stages (K+1)..17 on 1.8V Tier-D
    p_tot = p_s1 + 2 * p_s2 + n_tc * p_tc + n_td * p_td18
    # Area: base S1..3 + S18 + decaps/routing ~ 0.94 mm^2 + n_tc*(0.097 mm^2) + n_td*(0.0734 mm^2)
    area = 0.94 + n_tc * 0.097 + n_td * 0.0734
    return round(p_tot, 2), round(area, 3)


def main() -> None:
    rep = json.loads((SCRATCH / "enob_progression_report.json").read_text(encoding="utf-8"))
    s1_poly = np.poly1d(rep["s1_tf"]["poly_coeffs_u"])
    s2_poly = np.poly1d(rep["s2_tf"]["poly_coeffs_u"])

    print("=== 1. HANDOFF STAGE SWEEP (K_handoff = 3..8, 3.3V Tier-C -> 1.8V 80fF Tier-D, N_cal=17) ===")
    handoff_rows = []
    for k in (3, 4, 5, 6, 7, 8):
        p_mw, area = channel_power_and_area(k)
        # 5-seed average at both 1.0 Vpp and full 3.6 Vpp swing
        e10 = np.mean([sim_pipeline(s1_poly, s2_poly, k, 17, vpp_diff=1.0, seed=100 + s)["enob_b"] for s in range(5)])
        e36 = np.mean([sim_pipeline(s1_poly, s2_poly, k, 17, vpp_diff=3.6, seed=100 + s)["enob_b"] for s in range(5)])
        fom36 = (p_mw * 1e-3) / (65e6 * (2.0 ** e36)) * 1e15
        rec = {
            "k_handoff": k,
            "n_3v3": k,
            "n_1v8": 17 - k,
            "p_mw": p_mw,
            "area_mm2": area,
            "enob_1v0": round(float(e10), 3),
            "enob_3v6": round(float(e36), 3),
            "fom_3v6_fj": round(float(fom36), 2),
        }
        handoff_rows.append(rec)
        print(f"  K={k} (S1..S{k} 3.3V, S{k+1}..S17 1.8V) | P={p_mw:5.2f} mW | Area={area:.3f} mm^2 | "
              f"ENOB(1.0Vpp)={e10:6.3f}b | ENOB(3.6Vpp)={e36:6.3f}b | FoM(3.6Vpp)={fom36:5.2f} fJ/cs")

    print("\n=== 2. CALIBRATED STAGES SWEEP (N_cal = 1..17, K_handoff=5 vs K_handoff=6, 0.3% 1-sigma MIM mismatch, 3.6 Vpp) ===")
    cal_rows = []
    for k in (4, 5, 6):
        print(f"  --- K_handoff = {k} ---")
        for ncal in (1, 2, 3, 4, 5, 6, 7, 8, 10, 17):
            res_list = [sim_pipeline(s1_poly, s2_poly, k, ncal, vpp_diff=3.6, cap_mismatch_sigma=0.003, seed=200 + s) for s in range(10)]
            ea = float(np.mean([r["enob_a"] for r in res_list]))
            eb = float(np.mean([r["enob_b"] for r in res_list]))
            eb_min = float(np.min([r["enob_b"] for r in res_list]))
            sfdr = float(np.mean([r["sfdr_b"] for r in res_list]))
            cal_rows.append({"k_handoff": k, "n_cal": ncal, "enob_a": round(ea, 3), "enob_b": round(eb, 3), "enob_b_min": round(eb_min, 3), "sfdr_b": round(sfdr, 1)})
            print(f"    N_cal={ncal:2d} | PhA={ea:6.3f}b | PhB mean={eb:6.3f}b (worst-of-10={eb_min:6.3f}b) | SFDR={sfdr:5.1f} dB")

    out_p = SCRATCH / "handoff_and_cal_tradeoff.json"
    out_p.write_text(json.dumps({"handoff_sweep": handoff_rows, "cal_sweep": cal_rows}, indent=2), encoding="utf-8")
    print(f"\n[OK] Saved trade-off report to {out_p}")


if __name__ == "__main__":
    main()
