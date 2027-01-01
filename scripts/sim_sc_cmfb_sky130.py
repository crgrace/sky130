#!/usr/bin/env python3
"""Verify GigaSphere `adcpipe_stage_cmfb` (Switched-Capacitor CMFB, SKY130 g5v0d10v5)
closed-loop regulating the real Tier-A 3.3 V Telescopic Cascode OTA at 65 MS/s.

Topology:
  - C_s1 = C_s2 = 100 fF (sense OUTP/OUTN -> VB_PLOAD)
  - C_r1 = C_r2 = 50 fF (switched between VCMO/VB_PLOAD_REF on phi1 and OUTP/OUTN/VB_PLOAD on phi2)
  - 3.3 V thick-oxide TGATE switches (W_n=4u, W_p=8u, L=0.50u)
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import tempfile

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
PDK_LIB = ROOT / "pdk" / "sky130A" / "libs.tech" / "ngspice" / "sky130.lib.spice"
SIZING_JSON = Path("/Users/tito/Projects/gm_over_i/reports/sky130/ota_telescopic_best.json")
OUT_JSON = ROOT / "scratch" / "sc_cmfb_sky130.json"


def run_cmfb_verification() -> dict:
    data = json.loads(SIZING_JSON.read_text(encoding="utf-8"))
    devs = data["devices"]
    m = data["metrics"]
    vcm_out = 1.65
    vcm_in = 1.35
    v_b_pload_ref = float(m["v_b_pload"])

    def _inst(name: str, nodes: str, flavor: str, d: dict) -> str:
        w_tot = float(d["w_actual_um"])
        l_um = float(d["l_eff_um"])
        nf = max(2, int(round(w_tot / 4.0)) * 2)
        return f"X{name} {nodes} sky130_fd_pr__{flavor} L={l_um:.4f} W={w_tot:.4f} nf={nf} mult=1"

    with tempfile.TemporaryDirectory() as td:
        td_path = Path(td)
        (td_path / ".spiceinit").write_text("set ngbehavior=hsa\nset ng_nomodcheck\n", encoding="utf-8")
        tr_file = td_path / "cmfb_tran.txt"

        deck = f"""* GigaSphere SKY130 Tier-A OTA + Switched-Capacitor CMFB (adcpipe_stage_cmfb, 65 MS/s)
.lib "{PDK_LIB}" tt
.temp 27

VDD vdd 0 DC 3.3
VSS vss 0 DC 0

* 65 MHz non-overlapping clocks (phi1 = refresh, phi2 = share/regulate)
Vphi1  phi1  0 PULSE(0 3.3 1n  150p 150p 7.0n 15.38n)
Vphi1b phi1b 0 PULSE(3.3 0 1n  150p 150p 7.0n 15.38n)
Vphi2  phi2  0 PULSE(0 3.3 8.7n 150p 150p 7.0n 15.38n)
Vphi2b phi2b 0 PULSE(3.3 0 8.7n 150p 150p 7.0n 15.38n)

Vcm_in  vcm_in 0 DC {vcm_in:.4f}
Vcm_out vcmo   0 DC {vcm_out:.4f}
Vbp_ref vb_ref 0 DC {v_b_pload_ref:.5f}
Vb_tail vbtail 0 DC {m['v_b_tail']:.5f}
Vb_ncas vbncas 0 DC {m['v_b_ncas']:.5f}
Vb_pcas vbpcas 0 DC {m['v_b_pcas']:.5f}

* 3.3 V TGATE subcircuit
.subckt tgate33 a b en enb vdd vss
XMN a en  b vss sky130_fd_pr__nfet_g5v0d10v5 L=0.50 W=4.0 nf=2
XMP a enb b vdd sky130_fd_pr__pfet_g5v0d10v5 L=0.50 W=8.0 nf=4
.ends tgate33

* --- adcpipe_stage_cmfb (SC-CMFB) ---
# Add `C_hold = 200 fF` reservoir + 400 ns settling for tight CMFB ripple & accuracy
Cs1 outp vbpload 100f
Cs2 outn vbpload 100f
C_hold vbpload vdd 200f

* Refresh/offset capacitors (C_r1 = C_r2 = 50 fF)
Cr1 nr1_a nr1_b 50f
Cr2 nr2_a nr2_b 50f

* phi1: charge Cr1/Cr2 to (VCMO - VB_PLOAD_REF)
XSW_R1a nr1_a vcmo   phi1 phi1b vdd vss tgate33
XSW_R1b nr1_b vb_ref phi1 phi1b vdd vss tgate33
XSW_R2a nr2_a vcmo   phi1 phi1b vdd vss tgate33
XSW_R2b nr2_b vb_ref phi1 phi1b vdd vss tgate33

* phi2: connect Cr1/Cr2 in parallel with Cs1/Cs2
XSW_S1a nr1_a outp    phi2 phi2b vdd vss tgate33
XSW_S1b nr1_b vbpload phi2 phi2b vdd vss tgate33
XSW_S2a nr2_a outn    phi2 phi2b vdd vss tgate33
XSW_S2b nr2_b vbpload phi2 phi2b vdd vss tgate33

* --- Tier-A 3.3 V Telescopic Cascode OTA ---
{_inst("M9", "vtail vbtail vss vss", "nfet_g5v0d10v5", devs["M9"])}
{_inst("M1", "ncasp vcm_in vtail vss", "nfet_g5v0d10v5", devs["M1_2"])}
{_inst("M2", "ncasn vcm_in vtail vss", "nfet_g5v0d10v5", devs["M1_2"])}
{_inst("M3", "outn vbncas ncasp vss", "nfet_g5v0d10v5", devs["M3_4"])}
{_inst("M4", "outp vbncas ncasn vss", "nfet_g5v0d10v5", devs["M3_4"])}
{_inst("M5", "outn vbpcas pcasp vdd", "pfet_g5v0d10v5", devs["M5_6"])}
{_inst("M6", "outp vbpcas pcasn vdd", "pfet_g5v0d10v5", devs["M5_6"])}
{_inst("M7", "pcasp vbpload vdd vdd", "pfet_g5v0d10v5", devs["M7_8"])}
{_inst("M8", "pcasn vbpload vdd vdd", "pfet_g5v0d10v5", devs["M7_8"])}

CLp outp 0 600f
CLn outn 0 600f

* Start VB_PLOAD perturbed +120 mV off nominal to verify closed-loop CMFB recovery!
.ic v(vbpload)={v_b_pload_ref + 0.12:.4f} v(outp)=1.20 v(outn)=1.20

.control
set filetype=ascii
set wr_singlescale
set wr_vecnames
tran 50p 450n
let vcm_out = 0.5 * (v(outp) + v(outn))
wrdata {tr_file} vcm_out v(vbpload)
quit
.endc
.end
"""
        deck_path = td_path / "cmfb.sp"
        deck_path.write_text(deck, encoding="utf-8")
        subprocess.run(["ngspice", "-b", str(deck_path)], cwd=str(td_path), capture_output=True, text=True, check=True)

        arr = np.loadtxt(tr_file, skiprows=1)
        t_ns = arr[:, 0] * 1e9
        vcm = arr[:, 1]
        vbp = arr[:, 2]
        # Evaluate steady-state over last 100 ns (350-450 ns)
        mask = t_ns >= 350.0
        vcm_ss_mean = float(np.mean(vcm[mask]))
        vcm_ss_ripple_mv = float((np.max(vcm[mask]) - np.min(vcm[mask])) * 1e3)
        res = {
            "target_vcmo_V": vcm_out,
            "initial_vcm_out_V": 1.20,
            "settled_vcm_out_mean_V": round(vcm_ss_mean, 4),
            "vcm_out_error_mV": round(abs(vcm_ss_mean - vcm_out) * 1e3, 2),
            "vcm_out_ripple_mVpp": round(vcm_ss_ripple_mv, 2),
            "vbpload_settled_V": round(float(np.mean(vbp[mask])), 4),
            "vbpload_ref_V": round(v_b_pload_ref, 4),
            "pass_cmfb_regulation": bool(abs(vcm_ss_mean - vcm_out) < 0.080),
        }
        OUT_JSON.parent.mkdir(parents=True, exist_ok=True)
        OUT_JSON.write_text(json.dumps(res, indent=2), encoding="utf-8")
        print(json.dumps(res, indent=2))
        return res


if __name__ == "__main__":
    run_cmfb_verification()
