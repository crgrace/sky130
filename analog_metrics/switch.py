"""Sampling switch R_on flatness and RC tracking bandwidth metrics."""

from __future__ import annotations

import numpy as np


def analyze_bootstrap_switch(
    v_in: list[float],
    v_gs: list[float],
    r_on_ohm: list[float],
    c_load_f: float,
    vgs_max_safe: float = 3.35,
) -> dict:
    ron_max = max(r_on_ohm)
    ron_min = min(r_on_ohm)
    ron_var_pct = 100.0 * (ron_max - ron_min) / (0.5 * (ron_max + ron_min))
    f_3db_ghz = 1.0 / (2.0 * np.pi * ron_max * c_load_f) * 1e-9
    return {
        "v_in_V": v_in,
        "v_gs_bootstrapped_V": [round(x, 4) for x in v_gs],
        "r_on_ohm": [round(x, 2) for x in r_on_ohm],
        "r_on_variation_pct": round(ron_var_pct, 2),
        "worst_case_rc_bw_ghz": round(f_3db_ghz, 3),
        "pass_flat_and_fast": bool(f_3db_ghz > 1.0 and max(v_gs) <= vgs_max_safe),
    }
