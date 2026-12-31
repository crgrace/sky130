"""MDAC dynamic transfer and GigaSphere Phase-A / Phase-B Legendre calibration metrics."""

from __future__ import annotations

import numpy as np
from numpy.polynomial.legendre import legfit, legval


def analyze_mdac_legendre_sweep(
    v_step_diff: np.ndarray,
    vod_at_thold: np.ndarray,
    vod_settled: np.ndarray,
    lsb14_v: float = 219.73e-6,
    legendre_deg: int = 7,
) -> dict:
    """Evaluate Phase-A linear radix INL and Phase-B Legendre calibration residual."""
    span = float(np.max(np.abs(v_step_diff)))
    u = v_step_diff / span
    c_lin = legfit(u, vod_at_thold, deg=1)
    err_lin = vod_at_thold - legval(u, c_lin)

    c_leg = legfit(u, vod_at_thold, deg=legendre_deg)
    err_leg = vod_at_thold - legval(u, c_leg)

    return {
        "max_dynamic_lag_mV": round(float(np.max(np.abs(vod_settled - vod_at_thold)) * 1e3), 3),
        "phase_a_linear_only": {
            "effective_gain": round(float(c_lin[1] / span), 5),
            "peak_inl_mV": round(float(np.max(np.abs(err_lin)) * 1e3), 3),
            "peak_inl_LSB14": round(float(np.max(np.abs(err_lin)) / lsb14_v), 3),
        },
        "phase_b_legendre": {
            "degree": legendre_deg,
            "peak_residual_uV": round(float(np.max(np.abs(err_leg)) * 1e6), 2),
            "peak_residual_LSB14": round(float(np.max(np.abs(err_leg)) / lsb14_v), 4),
            "pass_sub_half_lsb14": bool(np.max(np.abs(err_leg)) < 0.5 * lsb14_v),
        },
    }
