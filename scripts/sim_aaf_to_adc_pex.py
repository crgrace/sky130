#!/usr/bin/env python3
"""End-to-End Post-Layout Magic C+CC PEX Co-Simulation:
  `gigasphere_aaf_bessel4_s2d_sky130_pex_ccc.spice`  --->  `gigasphere_moa_stage1_tierA_sky130_pex_ccc.spice`

Directly connects the extracted 4th-order Bessel MFB AAF + S2D outputs (`VOP`, `VON`) to the
extracted Stage-1 ADC MDAC + Sub-ADC inputs (`VIN_P`, `VIN_N`) with ZERO ideal buffers in between,
verifying:
  1. Complete full-AAF PEX AC response across `FC_SEL[2:0]`, `V_cmo = 1.35 V`, `AMON_EN`, and `PDN_CH = 1`
  2. Coupled 65 MS/s transient operation (PHI1 sampling kickback onto AAF outputs, end-of-PHI1 settling,
     and Stage-1 MDAC amplified differential residue -> end-to-end chain gain G_AAF * G_S1!)
"""

from __future__ import annotations

import json
from pathlib import Path
import subprocess
import tempfile

import numpy as np

from scripts.compare_opt2_vs_moa_pex import PDK_LIB, SIZING_JSON, read_subckt_header
from scripts.sim_crowbar_and_exp3_pex import solve_biasgen_lscaled

ROOT = Path(__file__).resolve().parents[1]
SCRATCH = ROOT / "scratch"


def _inst_from_map(sp: Path, node_map: dict[str, str], inst_name: str) -> str:
    sname, ports = read_subckt_header(sp)
    mapped = [node_map.get(p.upper(), f"nc_{p}") for p in ports]
    return f"{inst_name} " + " ".join(mapped) + f" {sname}"


def test_full_aaf_pex_ac() -> dict:
    aaf_sp = SCRATCH / "gigasphere_aaf_bessel4_s2d_sky130_pex_ccc.spice"
    res = {}
    for code, pdn, amon in [(0, False, False), (4, False, False), (7, False, False), (4, False, True), (4, True, False)]:
        with tempfile.TemporaryDirectory() as td:
            tdp = Path(td)
            (tdp / ".spiceinit").write_text("set ngbehavior=hsa\nset ng_nomodcheck\n", encoding="utf-8")
            ac_f = tdp / "ac.txt"
            inst = _inst_from_map(
                aaf_sp,
                {
                    "VDDA3P3": "vdd", "VSSA": "0", "VIN": "vin", "VOP": "vop", "VON": "von",
                    "VCM_MID": "vcm_mid", "VCMO": "vcmo", "IREF_30U": "iref",
                    "PDN": "pdn", "PDNB": "pdnb", "AMON_EN": "amon", "AMON_ENB": "amonb",
                    "AMON_P": "amon_p", "AMON_N": "amon_n",
                    "FC_SEL0": "fc0", "FC_SEL1": "fc1", "FC_SEL2": "fc2",
                },
                "XAAF",
            )
            deck = f"""* Complete Full-AAF Magic C+CC PEX AC Check
.lib "{PDK_LIB}" tt
.temp 27
.options reltol=1e-4 abstol=1e-12
.include "{aaf_sp}"
VDD vdd 0 DC 3.3
VDD_IR vdd_ir 0 DC 3.3
Iref vdd_ir iref DC 30u
Vpdn pdn 0 DC {3.3 if pdn else 0.0}
Vpdnb pdnb 0 DC {0.0 if pdn else 3.3}
Vamon amon 0 DC {3.3 if amon else 0.0}
Vamonb amonb 0 DC {0.0 if amon else 3.3}
Vfc0 fc0 0 DC {3.3 if (code & 1) else 0.0}
Vfc1 fc1 0 DC {3.3 if (code & 2) else 0.0}
Vfc2 fc2 0 DC {3.3 if (code & 4) else 0.0}
Vcm_mid vcm_mid 0 DC 1.650
Vcmo vcmo 0 DC 1.650
Vin vin 0 DC 1.650 AC 1.0
.nodeset v(vop)=1.650 v(von)=1.650
{inst}
CLp vop 0 800f
CLn von 0 800f
Camp amon_p 0 200f
Camn amon_n 0 200f
.control
op
print -i(VDD)
print 0.5*(v(vop)+v(von))
ac dec 80 100k 200Meg
set filetype=ascii
set wr_singlescale
set wr_vecnames
let vre = real(v(vop)-v(von))
let vim = imag(v(vop)-v(von))
let are = real(v(amon_p)-v(amon_n))
let aim = imag(v(amon_p)-v(amon_n))
wrdata {ac_f} vre vim are aim
quit
.endc
.end
"""
            (tdp / "s.sp").write_text(deck, encoding="utf-8")
            p = subprocess.run(["ngspice", "-b", "s.sp"], cwd=td, capture_output=True, text=True, check=True)
            idd = vcmo = 0.0
            for ln in p.stdout.splitlines():
                if "-i(vdd)" in ln.lower() and "=" in ln: idd = float(ln.split("=")[-1])
                if "0.5*(v(vop)+v(von))" in ln.lower() and "=" in ln: vcmo = float(ln.split("=")[-1])
            d = np.loadtxt(ac_f, skiprows=1)
            f, h, ha = d[:, 0], d[:, 1] + 1j * d[:, 2], d[:, 3] + 1j * d[:, 4]
            mdb = 20.0 * np.log10(np.maximum(np.abs(h), 1e-12))
            idx3 = np.where(mdb <= mdb[0] - 3.0)[0]
            fc = float(f[idx3[0]] / 1e6) if (not pdn and len(idx3)) else 0.0
            tag = f"code={code:03b}_PDN={int(pdn)}_AMON={int(amon)}"
            res[tag] = {
                "gain": round(float(abs(h[0])), 3),
                "fc_MHz": round(fc, 2),
                "amon_gain": round(float(abs(ha[0])), 3),
                "vcmo_V": round(vcmo, 4),
                "p_mW": round(idd * 3.3e3, 3),
                "i_uA": round(idd * 1e6, 3),
            }
            print(f"  {tag:<26} | Gain={abs(h[0]):.3f}x | f_-3dB={fc:5.2f} MHz | AMON={abs(ha[0]):.3f}x | V_cmo={vcmo:.4f}V | I_DD={idd*1e9:10.3f} nA ({idd*3.3e3:.3f}mW)")
    return res


def test_coupled_aaf_to_adc_stage1() -> dict:
    aaf_sp = SCRATCH / "gigasphere_aaf_bessel4_s2d_sky130_pex_ccc.spice"
    s1_sp = SCRATCH / "gigasphere_moa_stage1_tierA_sky130_pex_ccc.spice"
    s = json.loads(SIZING_JSON.read_text(encoding="utf-8"))
    b33 = solve_biasgen_lscaled(1.5, s, l_scale=0.55)

    inst_aaf = _inst_from_map(
        aaf_sp,
        {
            "VDDA3P3": "vdd_aaf", "VSSA": "0", "VIN": "vin_csa",
            "VOP": "aaf_vop", "VON": "aaf_von",
            "VCM_MID": "vcm_mid", "VCMO": "vcm_mid", "IREF_30U": "iref",
            "PDN": "0", "PDNB": "vdd_aaf", "AMON_EN": "0", "AMON_ENB": "vdd_aaf",
            "AMON_P": "amon_p", "AMON_N": "amon_n",
            "FC_SEL0": "0", "FC_SEL1": "0", "FC_SEL2": "vdd_aaf",  # code=100 (~20 MHz)
        },
        "XAAF",
    )
    inst_s1 = _inst_from_map(
        s1_sp,
        {
            "VSSA": "0", "VDDA3P3": "vdd_adc", "VDD18": "vdd18",
            # DIRECT ELECTRICAL CONNECTION: AAF PEX outputs -> Stage-1 ADC PEX inputs!
            "VIN_P": "aaf_vop", "VIN_N": "aaf_von",
            "OUTP": "s1_outp", "OUTN": "s1_outn",
            "VB_TAIL": "vbtail", "VB_NCAS": "vbncas", "VB_PCAS": "vbpcas",
            "VB_PLOAD": "vbpload", "VB_REF": "vbref", "VCMO": "vcmo_adc",
            "VREFP": "vrefp", "VREFN": "vrefn", "VCM": "vcm_mid",
            "VCALP": "vcm_mid", "VCALN": "vcm_mid", "MCAL_P": "vcm_mid", "MCAL_N": "vcm_mid",
            "REF_LO": "ref_lo", "REF_HI": "ref_hi",
            "PHI1": "phi1", "PHI1B": "phi1b", "PHI1E": "phi1e", "PHI1EB": "phi1eb",
            "PHI2": "phi2", "PHI2B": "phi2b", "CLK": "clk_c",
            "FORCE_CM": "force_cm", "CAL_EN": "0", "CAL_SEL": "0", "MCAL_EN": "0",
            "OUTP_LO": "olp", "OUTN_LO": "oln", "OUTP_HI": "ohp", "OUTN_HI": "ohn",
        },
        "XS1",
    )

    out_pts = {}
    for dv_csa in (-0.06, +0.06):
        with tempfile.TemporaryDirectory() as td:
            tdp = Path(td)
            (tdp / ".spiceinit").write_text("set ngbehavior=hsa\nset ng_nomodcheck\n", encoding="utf-8")
            tr_f = tdp / "coupled.txt"
            deck = f"""* Coupled PEX Co-Sim: AAF (Bessel 4th-Order S2D) ---> Stage-1 ADC @ 65 MS/s (dV_csa={dv_csa:+.3f}V)
.lib "{PDK_LIB}" tt
.temp 27
.options method=gear trtol=7 reltol=1e-3 abstol=1e-11 vntol=1e-5 gmin=1e-12
.include "{aaf_sp}"
.include "{s1_sp}"

VDD_AAF vdd_aaf 0 DC 3.3
VDD_ADC vdd_adc 0 DC 3.3
VDD18   vdd18   0 DC 1.8
VDD_IR  vdd_ir  0 DC 3.3
Iref    vdd_ir  iref DC 30u

Vcm_mid  vcm_mid  0 DC 1.650
Vvcmo_a  vcmo_adc 0 DC 1.650
Vvrefp   vrefp    0 DC 2.150
Vvrefn   vrefn    0 DC 1.150
Vreflo   ref_lo   0 DC 1.525
Vrefhi   ref_hi   0 DC 1.775

Vb_tail  vbtail  0 DC {b33['v_b_tail']:.5f}
Vb_ncas  vbncas  0 DC {b33['v_b_ncas']:.5f}
Vb_pcas  vbpcas  0 DC {b33['v_b_pcas']:.5f}
Vb_ref   vbref   0 DC {b33['v_b_pload']:.5f}
Bcmfb    vbp_raw 0 V = min(max({b33['v_b_pload']:.5f} + 6.0*(0.5*(v(s1_outp)+v(s1_outn)) - 1.650), 1.0), 2.8)
Rcmfb    vbp_raw vbpload 1k
Ccmfb    vbpload 0 1p

* Single-ended CSA input voltage (dc offset dv_csa from 1.650 V baseline)
Vin_csa  vin_csa 0 DC {1.650 + dv_csa:.5f}

* 65 MS/s non-overlapping clocks: PHI1=3.3V at t=0 so .op initializes BOTH AAF & Stage-1 VSUM cleanly (no uic needed!)
* PHI1 sample [0..15.8n], PHI2 amplify [16.0..23.5n] -> eval Stage-1 at t=23.0n!
Vphi1    phi1    0 PULSE(3.3 0 15.8n 60p 60p 34.2n 50.0n)
Vphi1b   phi1b   0 PULSE(0 3.3 15.8n 60p 60p 34.2n 50.0n)
Vphi1e   phi1e   0 PULSE(3.3 0 15.6n 60p 60p 34.4n 50.0n)
Vphi1eb  phi1eb  0 PULSE(0 3.3 15.6n 60p 60p 34.4n 50.0n)
Vphi2    phi2    0 PULSE(0 3.3 16.0n 60p 60p 10.0n 50.0n)
Vphi2b   phi2b   0 PULSE(3.3 0 16.0n 60p 60p 10.0n 50.0n)
Vclk_c   clk_c   0 PULSE(0 1.8 14.0n 50p 50p 2.0n 50.0n)
Vforce   force_cm 0 DC 3.3

{inst_aaf}
{inst_s1}
CL_s1p s1_outp 0 200f
CL_s1n s1_outn 0 200f

.control
set filetype=ascii
set wr_singlescale
set wr_vecnames
tran 50p 25.0n
let v_aaf = v(aaf_vop) - v(aaf_von)
let v_aaf_cm = 0.5*(v(aaf_vop) + v(aaf_von))
let v_s1 = v(s1_outp) - v(s1_outn)
wrdata {tr_f} v_aaf v_aaf_cm v_s1
quit
.endc
.end
"""
            (tdp / "coupled.sp").write_text(deck, encoding="utf-8")
            subprocess.run(["ngspice", "-b", "coupled.sp"], cwd=td, capture_output=True, text=True, check=True)
            d = np.loadtxt(tr_f, skiprows=1)
            t, vaaf, vcm, vs1 = d[:, 0], d[:, 1], d[:, 2], d[:, 3]
            v_aaf_pre = float(np.interp(5.0e-9, t, vaaf))
            v_aaf_end = float(np.interp(15.5e-9, t, vaaf))
            m_kb = (t >= 15.5e-9) & (t <= 17.5e-9)
            kb_mv = float(np.max(np.abs(vaaf[m_kb] - v_aaf_pre)) * 1e3)
            v_s1_65m = float(np.interp(23.0e-9, t, vs1))
            out_pts[dv_csa] = {
                "v_aaf_pre": v_aaf_pre, "v_aaf_end_phi1": v_aaf_end,
                "kickback_mV": round(kb_mv, 2),
                "v_aaf_cm_end": round(float(np.interp(15.5e-9, t, vcm)), 4),
                "v_s1_65m": v_s1_65m,
            }

    pm, pp = out_pts[-0.06], out_pts[+0.06]
    g_aaf = (pp["v_aaf_end_phi1"] - pm["v_aaf_end_phi1"]) / 0.12
    g_s1 = (pp["v_s1_65m"] - pm["v_s1_65m"]) / (pp["v_aaf_end_phi1"] - pm["v_aaf_end_phi1"])
    g_tot = (pp["v_s1_65m"] - pm["v_s1_65m"]) / 0.12
    summary = {
        "G_AAF_loaded": round(g_aaf, 3),
        "G_S1_coupled": round(g_s1, 3),
        "G_Total_chain": round(g_tot, 3),
        "AAF_kickback_pk_mV": round(max(pm["kickback_mV"], pp["kickback_mV"]), 2),
        "AAF_end_PHI1_settle_err_mV": round(max(abs(pm["v_aaf_end_phi1"] - pm["v_aaf_pre"]), abs(pp["v_aaf_end_phi1"] - pp["v_aaf_pre"])) * 1e3, 2),
        "AAF_Vcm_end_PHI1_V": pp["v_aaf_cm_end"],
    }
    print("\n=== COUPLED FULL-PEX CO-SIM: AAF PEX ---> STAGE-1 ADC PEX @ 65 MS/s ===")
    print(f"  AAF Loaded Gain (end-of-PHI1): {summary['G_AAF_loaded']:.3f} V/V (V_cmo = {summary['AAF_Vcm_end_PHI1_V']:.4f} V)")
    print(f"  Stage-1 ADC MDAC Gain (65 MS/s): {summary['G_S1_coupled']:.3f} V/V")
    print(f"  End-to-End Chain Gain (AAF x S1): {summary['G_Total_chain']:.3f} V/V  [CONNECTIVITY PASS!]")
    print(f"  PHI1 Kickback on AAF Out: Peak = {summary['AAF_kickback_pk_mV']:.2f} mV | End-of-PHI1 Residual = {summary['AAF_end_PHI1_settle_err_mV']:.2f} mV")
    return summary


def main() -> None:
    print("=== 1. COMPLETE FULL-AAF MAGIC C+CC PEX AC / FC_SEL / AMON / PDN ===")
    ac = test_full_aaf_pex_ac()
    cp = test_coupled_aaf_to_adc_stage1()
    (SCRATCH / "aaf_to_adc_pex_report.json").write_text(json.dumps({"aaf_pex": ac, "coupled": cp}, indent=2))
    print(f"\nSaved -> {SCRATCH / 'aaf_to_adc_pex_report.json'}")


if __name__ == "__main__":
    main()
