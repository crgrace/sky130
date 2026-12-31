#!/usr/bin/env python3
"""Closed-loop 65 MS/s transient settling testbench for GigaSphere Stage-1 MDAC
using the DRC+LVS-verified SKY130 3.3 V Tier-A Telescopic Cascode OTA.

Tests a worst-case hold-phase step (V_in,diff = +0.85 V with d = 0 -> target
residue V_out,diff = +1.70 V, 94% of full scale) over T_hold = 7.0 ns (65 MS/s)
with C_S = C_F = 800 fF and Stage-2 load C_L = 400 fF per side.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import tempfile

import numpy as np

DEFAULT_PDK_LIB = (
    Path(os.environ.get("PDK_ROOT", "/Users/tito/Projects/sky130/pdk"))
    / "sky130A"
    / "libs.tech"
    / "ngspice"
    / "sky130.lib.spice"
)
SIZING_JSON = Path("/Users/tito/Projects/gm_over_i/reports/sky130/ota_telescopic_best.json")
OUT_JSON = Path("/Users/tito/Projects/sky130/scratch/mdac_stage1_settling_sky130.json")


def run_mdac_settling() -> dict:
    data = json.loads(SIZING_JSON.read_text(encoding="utf-8"))
    devs = data["devices"]
    m = data["metrics"]
    vdd = 3.3
    vcm_in = 1.35
    vcm_out = 1.65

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

        # Closed-loop flip-around MDAC in amplification phase (G_ideal = 1 + C_S/C_F = 2.0):
        # Step V_dac_diff from 0 V to -0.85 V (t_r = 100 ps) -> V_out,diff steps 0 -> +1.70 V
        # (94% of +/-1.80 V full scale) with C_S = 800 fF, C_F = 800 fF, C_L = 400 fF/side.
        deck = f"""* GigaSphere Stage-1 MDAC 65 MS/s Transient Settling (SKY130 g5v0d10v5, tt 27C)
.lib "{DEFAULT_PDK_LIB}" tt
.temp 27

VDD vdd 0 DC {vdd:.4f}
VSS vss 0 DC 0

Vb_tail vbtail 0 DC {m['v_b_tail']:.5f}
Vb_ncas vbncas 0 DC {m['v_b_ncas']:.5f}
Vb_pcas vbpcas 0 DC {m['v_b_pcas']:.5f}

* Realistic dominant-pole CMFB (160 MHz pole, DC gain 10 V/V) regulating V_cm,out = 1.65 V
Ecm_sense vcm_meas 0 VALUE = '{{0.5*(V(outp) + V(outn))}}'
Ecm_raw vbpload_raw 0 VALUE = '{{{m['v_b_pload']:.5f} + 10.0*(V(vcm_meas) - {vcm_out:.4f})}}'
Rcmfb vbpload_raw vbpload 1k
Ccmfb vbpload 0 1p

* Tier-A Telescopic Cascode OTA
{_inst("M9", "vtail vbtail vss vss", "nfet_g5v0d10v5", devs["M9"])}
{_inst("M1", "ncasp inp vtail vss", "nfet_g5v0d10v5", devs["M1_2"])}
{_inst("M2", "ncasn inn vtail vss", "nfet_g5v0d10v5", devs["M1_2"])}
{_inst("M3", "outn vbncas ncasp vss", "nfet_g5v0d10v5", devs["M3_4"])}
{_inst("M4", "outp vbncas ncasn vss", "nfet_g5v0d10v5", devs["M3_4"])}
{_inst("M5", "outn vbpcas pcasp vdd", "pfet_g5v0d10v5", devs["M5_6"])}
{_inst("M6", "outp vbpcas pcasn vdd", "pfet_g5v0d10v5", devs["M5_6"])}
{_inst("M7", "pcasp vbpload vdd vdd", "pfet_g5v0d10v5", devs["M7_8"])}
{_inst("M8", "pcasn vbpload vdd vdd", "pfet_g5v0d10v5", devs["M7_8"])}

* High-impedance DC bias bleed to set OTA input node DC at V_cm,in = 1.35 V before step
Rbias_p inp vcm_in_src 100Meg
Rbias_n inn vcm_in_src 100Meg
Vcm_in vcm_in_src 0 DC {vcm_in:.4f}

* Stage-1 Flip-Around MDAC Capacitors (C_S = C_F = 800 fF, Stage-2 load C_L = 400 fF)
CFp outn inp 800f
CFn outp inn 800f
CSp srcp inp 800f
CSn srcn inn 800f
CLp outp 0 400f
CLn outn 0 400f

* Worst-case near-full-scale step at t = 1.0 ns (100 ps rise):
* In inverting flip-around MDAC (C_S = C_F = 800 fF -> G_inv = -1, V_out,diff = -(V_srcp - V_srcn)):
* Step V_srcp +0.425 V and V_srcn -0.425 V (delta V_src,diff = +0.85 V) -> V_out,diff steps 0 -> -0.85 V
* Step V_srcp -0.85 V and V_srcn +0.85 V (delta V_src,diff = -1.70 V) -> V_out,diff steps 0 -> +1.70 V
Vsrcp srcp 0 PULSE({vcm_out:.4f} {vcm_out + 0.85:.4f} 1n 100p 100p 50n 100n)
Vsrcn srcn 0 PULSE({vcm_out:.4f} {vcm_out - 0.85:.4f} 1n 100p 100p 50n 100n)

.control
set filetype=ascii
set wr_singlescale
set wr_vecnames
tran 20p 16n
let vod = v(outp) - v(outn)
wrdata {tr_file} vod v(outp) v(outn) v(inp) v(inn)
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
            check=False,
        )
        if proc.returncode != 0:
            raise RuntimeError(f"ngspice MDAC tran failed:\n{proc.stderr[-1500:]}")

        arr = np.loadtxt(tr_file, skiprows=1)
        t_ns = arr[:, 0] * 1e9
        vod = arr[:, 1]
        print(f"t=0ns: vod={vod[0]:.4f}, outp={arr[0,2]:.4f}, outn={arr[0,3]:.4f}, inp={arr[0,4]:.4f}, inn={arr[0,5]:.4f}")
        print(f"t=16ns: vod={vod[-1]:.4f}, outp={arr[-1,2]:.4f}, outn={arr[-1,3]:.4f}, inp={arr[-1,4]:.4f}, inn={arr[-1,5]:.4f}")

        # Final settled value at t = 15 ns (14 ns after step -> >15 tau)
        v_final = float(vod[-1])
        # Evaluate at T_hold = 7.0 ns after step (t = 8.0 ns, 65 MS/s) and 4.5 ns (t = 5.5 ns, 100 MS/s)
        v_65 = float(np.interp(8.0, t_ns, vod))
        v_100 = float(np.interp(5.5, t_ns, vod))
        lsb14_uv = 219.73

        err_65_uv = abs(v_final - v_65) * 1e6
        err_100_uv = abs(v_final - v_100) * 1e6

        res = {
            "step_target_V": 1.70,
            "v_settled_final_V": round(v_final, 6),
            "at_65msps_7p0ns": {
                "vod_V": round(v_65, 6),
                "dynamic_settling_err_uV": round(err_65_uv, 2),
                "dynamic_settling_err_LSB14": round(err_65_uv / lsb14_uv, 4),
                "pass_14b_half_lsb": bool(err_65_uv < 0.5 * lsb14_uv),
            },
            "at_100msps_4p5ns": {
                "vod_V": round(v_100, 6),
                "dynamic_settling_err_uV": round(err_100_uv, 2),
                "dynamic_settling_err_LSB14": round(err_100_uv / lsb14_uv, 4),
                "pass_14b_half_lsb": bool(err_100_uv < 0.5 * lsb14_uv),
            },
        }
        OUT_JSON.parent.mkdir(parents=True, exist_ok=True)
        OUT_JSON.write_text(json.dumps(res, indent=2), encoding="utf-8")
        print(json.dumps(res, indent=2))
        return res


if __name__ == "__main__":
    run_mdac_settling()
