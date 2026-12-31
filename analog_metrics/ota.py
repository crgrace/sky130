"""OTA small-signal AC and large-signal gain-compression metrics."""

from __future__ import annotations

import numpy as np


def analyze_ota_ac(
    freq_hz: np.ndarray,
    mag_db: np.ndarray,
    phase_deg: np.ndarray,
    beta: float = 0.476,
) -> dict[str, float]:
    """Extract A0 (dB), unity-gain GBW, closed-loop BW (beta*GBW), and PM_cl."""
    a0_db = float(mag_db[0])
    ug_idx = int(np.argmin(np.abs(mag_db - 0.0)))
    gbw_hz = float(freq_hz[ug_idx])

    cl_target_db = -20.0 * np.log10(beta)
    cl_idx = int(np.argmin(np.abs(mag_db - cl_target_db)))
    cl_bw_hz = float(freq_hz[cl_idx])

    ph_cl = float(phase_deg[cl_idx])
    if ph_cl > 90.0:
        ph_cl -= 180.0
    pm_cl_deg = 180.0 + ph_cl
    return {
        "dc_gain_db": round(a0_db, 2),
        "gbw_mhz": round(gbw_hz * 1e-6, 2),
        "cl_bw_mhz": round(cl_bw_hz * 1e-6, 2),
        "pm_cl_deg": round(pm_cl_deg, 2),
    }


def analyze_ota_dc_compression(
    vid: np.ndarray,
    vod: np.ndarray,
    fit_span_v: float = 1.6,
    fs_span_v: float = 1.8,
) -> dict[str, float]:
    """Fit GigaSphere cubic gain compression A0(V_od) = A0(0)*(1 - alpha2*V_od^2)."""
    dvod_dvid = np.gradient(vod, vid)
    mask = np.abs(vod) <= fit_span_v
    vod_m = vod[mask]
    gain_m = np.abs(dvod_dvid[mask])
    g0 = float(gain_m[np.argmin(np.abs(vod_m))])
    y_drop = 1.0 - gain_m / g0
    alpha2 = float(np.dot(vod_m**2, y_drop) / np.maximum(np.dot(vod_m**2, vod_m**2), 1e-30))
    mask_fs = np.abs(vod) <= fs_span_v
    min_gain_fs_db = float(20.0 * np.log10(max(np.min(np.abs(dvod_dvid[mask_fs])), 1.0)))
    return {
        "large_signal_a0_0_vv": round(g0, 1),
        "alpha2_inv_v2": round(alpha2, 4),
        "min_gain_at_fs_db": round(min_gain_fs_db, 2),
    }
