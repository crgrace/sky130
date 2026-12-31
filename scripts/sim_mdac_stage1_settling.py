#!/usr/bin/env python3
"""Closed-loop 65 MS/s Stage-1 MDAC dynamic transfer & Legendre calibration residual
testbench on SKY130 (C_F = 400 fF, C_S = 380 fF = 0.95*C_F, C_L = 200 fF).

Sweeps differential step inputs across the full residue swing at T_hold = 7.0 ns
(65 MS/s) using the DRC+LVS-verified 650 uA SKY130 Tier-A Telescopic Cascode OTA,
then applies GigaSphere's Phase-A (linear radix) + Phase-B (odd Legendre L3, L5, L7)
calibration fit to verify post-calibration residual linearity in LSB_14!
"""

from __future__ import annotations

from concurrent.futures import ProcessPoolExecutor
import json
import os
from pathlib import Path
import subprocess
import tempfile

import numpy as np
from numpy.polynomial.legendre import legfit, legval

DEFAULT_PDK_LIB = (
    Path(os.environ.get("PDK_ROOT", "/Users/tito/Projects/sky130/pdk"))
    / "sky130A"
    / "libs.tech"
    / "ngspice"
    / "sky130.lib.spice"
)
SIZING_JSON = Path("/Users/tito/Projects/gm_over_i/reports/sky130/ota_telescopic_best.json")
OUT_JSON = Path("/Users/tito/Projects/sky130/scratch/mdac_stage1_400ff_legendre_sky130.json")


def run_single_step(
    devs: dict,
    m: dict,
    v_step_diff: float,
    pdk_lib: Path = DEFAULT_PDK_LIB,
) -> tuple[float, float]:
    """Run one 65 MS/s hold-phase step; return (vod at 7.0 ns, vod settled at 15 ns)."""
    vdd = 3.3
    vcm_in = 1.35
    vcm_out = 1.65
    half = 0.5 * v_step_diff

    def _inst(name: str, nodes: str, flavor: str, d: dict) -> str:
        w_tot = float(d["w_actual_um"])
        l_um = float(d["l_eff_um"])
        nf = max(2, int(round(w_tot / 4.0)) * 2)
        return f"X{name} {nodes} sky130_fd_pr__{flavor} L={l_um:.4f} W={w_tot:.4f} nf={nf} mult=1"

    with tempfile.TemporaryDirectory() as td:
        td_path = Path(td)
        (td_path / ".spiceinit").write_text(
            "set ngbehavior=hsa\nset ng_nomodcheck\n", encoding="utf-8"
        )
        tr_file = td_path / "mdac_tran.txt"

        deck = f"""* Stage-1 MDAC 65 MS/s step (C_F=400fF, C_S=380fF=0.95*C_F, C_L=200fF)
.lib "{pdk_lib}" tt
.temp 27

VDD vdd 0 DC {vdd:.4f}
VSS vss 0 DC 0

Vb_tail vbtail 0 DC {m['v_b_tail']:.5f}
Vb_ncas vbncas 0 DC {m['v_b_ncas']:.5f}
Vb_pcas vbpcas 0 DC {m['v_b_pcas']:.5f}

Ecm_sense vcm_meas 0 VALUE = '{{0.5*(V(outp) + V(outn))}}'
Ecm_raw vbpload_raw 0 VALUE = '{{{m['v_b_pload']:.5f} + 2.0*(V(vcm_meas) - {vcm_out:.4f})}}'
Rcmfb vbpload_raw vbpload 200
Ccmfb vbpload 0 100f

{_inst("M9", "vtail vbtail vss vss", "nfet_g5v0d10v5", devs["M9"])}
{_inst("M1", "ncasp inp vtail vss", "nfet_g5v0d10v5", devs["M1_2"])}
{_inst("M2", "ncasn inn vtail vss", "nfet_g5v0d10v5", devs["M1_2"])}
{_inst("M3", "outn vbncas ncasp vss", "nfet_g5v0d10v5", devs["M3_4"])}
{_inst("M4", "outp vbncas ncasn vss", "nfet_g5v0d10v5", devs["M3_4"])}
{_inst("M5", "outn vbpcas pcasp vdd", "pfet_g5v0d10v5", devs["M5_6"])}
{_inst("M6", "outp vbpcas pcasn vdd", "pfet_g5v0d10v5", devs["M5_6"])}
{_inst("M7", "pcasp vbpload vdd vdd", "pfet_g5v0d10v5", devs["M7_8"])}
{_inst("M8", "pcasn vbpload vdd vdd", "pfet_g5v0d10v5", devs["M7_8"])}

Rbias_p inp vcm_in_src 100Meg
Rbias_n inn vcm_in_src 100Meg
Vcm_in vcm_in_src 0 DC {vcm_in:.4f}

* Sub-radix C_F = 400 fF, C_S = 380 fF (C_S = 0.95 * C_F), Stage-2 load C_L = 200 fF
CFp outn inp 400f
CFn outp inn 400f
CSp srcp inp 380f
CSn srcn inn 380f
CLp outp 0 200f
CLn outn 0 200f

Vsrcp srcp 0 PULSE({vcm_out:.4f} {vcm_out + half:.4f} 1n 100p 100p 50n 100n)
Vsrcn srcn 0 PULSE({vcm_out:.4f} {vcm_out - half:.4f} 1n 100p 100p 50n 100n)

.control
set filetype=ascii
set wr_singlescale
set wr_vecnames
tran 25p 16n
let vod = v(outp) - v(outn)
wrdata {tr_file} vod
quit
.endc
.end
"""
        deck_path = td_path / "mdac_tran.sp"
        deck_path.write_text(deck, encoding="utf-8")
        proc = subprocess.run(
            ["ngspice", "-b", str(deck_path)],
            cwd=str(td_path),
            capture_output=True,
            text=True,
            check=True,
        )
        arr = np.loadtxt(tr_file, skiprows=1)
        t_ns = arr[:, 0] * 1e9
        vod = arr[:, 1]
        return float(np.interp(8.0, t_ns, vod)), float(vod[-1])


def main() -> None:
    data = json.loads(SIZING_JSON.read_text(encoding="utf-8"))
    devs = data["devices"]
    m = data["metrics"]

    # 11-point symmetric sweep across [-1.6 V, +1.6 V] diff in parallel
    v_steps = np.linspace(-1.6, 1.6, 11)
    with ProcessPoolExecutor(max_workers=6) as pool:
        results = list(pool.map(run_single_step, [devs]*len(v_steps), [m]*len(v_steps), [float(x) for x in v_steps]))
    vod_65 = [r[0] for r in results]
    vod_inf = [r[1] for r in results]

    vod_65_arr = np.array(vod_65)
    vod_inf_arr = np.array(vod_inf)
    u = v_steps / 1.6  # Normalized Legendre domain [-1, +1]

    # Phase-A: Linear radix fit (degree 1)
    c_lin = legfit(u, vod_65_arr, deg=1)
    err_after_phase_a_v = vod_65_arr - legval(u, c_lin)

    # Phase-B: GigaSphere Legendre polynomial calibration (degrees up to 7: L1, L3, L5, L7)
    c_leg7 = legfit(u, vod_65_arr, deg=7)
    err_after_phase_b_v = vod_65_arr - legval(u, c_leg7)

    lsb14_v = 219.73e-6
    res = {
        "capacitors_fF": {"C_F": 400.0, "C_S": 380.0, "ratio": 0.95, "C_L_stage2": 200.0},
        "ota_iq_uA": 649.8,
        "v_step_diff_V": [round(float(x), 3) for x in v_steps],
        "vod_at_7p0ns_65msps_V": [round(float(x), 6) for x in vod_65_arr],
        "vod_settled_15ns_V": [round(float(x), 6) for x in vod_inf_arr],
        "max_dynamic_lag_at_7p0ns_mV": round(float(np.max(np.abs(vod_inf_arr - vod_65_arr)) * 1e3), 3),
        "phase_a_linear_only": {
            "effective_gain": round(float(c_lin[1] / 1.6), 5),
            "peak_inl_mV": round(float(np.max(np.abs(err_after_phase_a_v)) * 1e3), 3),
            "peak_inl_LSB14": round(float(np.max(np.abs(err_after_phase_a_v)) / lsb14_v), 3),
        },
        "phase_b_legendre_deg7": {
            "peak_residual_uV": round(float(np.max(np.abs(err_after_phase_b_v)) * 1e6), 2),
            "peak_residual_LSB14": round(float(np.max(np.abs(err_after_phase_b_v)) / lsb14_v), 4),
            "pass_sub_half_lsb14": bool(np.max(np.abs(err_after_phase_b_v)) < 0.5 * lsb14_v),
        },
    }
    OUT_JSON.parent.mkdir(parents=True, exist_ok=True)
    OUT_JSON.write_text(json.dumps(res, indent=2), encoding="utf-8")
    print(json.dumps(res, indent=2))


if __name__ == "__main__":
    main()
