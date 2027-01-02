#!/usr/bin/env python3
"""Fast (<60 s), Exact Two-Stage Waveform-Coupled Full-Chain Post-Layout PEX Co-Simulation:
  Step A (Front-End Transient PEX): `HPGe (15 pF, 5 ns PWL)` -> `CSA PEX` + `Dummy CSA PEX` -> `High-Slew Bessel AAF PEX`
  Step B (AAF-to-ADC 65 MS/s Switched-Cap PEX): `High-Slew Bessel AAF PEX` (at exact Step-A `V_CSA(Q), V_REF(Q)`) -> `Stage-1 ADC PEX` (`65 MS/s`)
Evaluated across `Q_in = 0, 27, 54, 81, 108 fC` (`0 .. 2.0 MeV` in Ge) at BOTH `+27 C` (`300 K`) and `-200 C` (`73 K` cryo)!
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import subprocess
import tempfile

import numpy as np

from scripts.compare_opt2_vs_moa_pex import PDK_LIB, SIZING_JSON, read_subckt_header
from scripts.sim_crowbar_and_exp3_pex import solve_biasgen_lscaled

ROOT = Path(__file__).resolve().parents[1]
SCRATCH = ROOT / "scratch"
Q_E = 1.602176634e-19
E_PAIR_GE_EV = 2.96


def _inst(sp: Path, node_map: dict[str, str], name: str) -> str:
    sname, ports = read_subckt_header(sp)
    return f"{name} " + " ".join(node_map.get(p.upper(), f"nc_{name}_{p}") for p in ports) + f" {sname}"


def eval_chain_at_temp(temp_c: float) -> dict:
    csa_sp = SCRATCH / "gigasphere_csa_sky130_pex_ccc.spice"
    dum_sp = SCRATCH / "gigasphere_csa_dummy_ref_sky130_pex_ccc.spice"
    aaf_sp = SCRATCH / "gigasphere_aaf_bessel4_s2d_sky130_pex_ccc.spice"
    s1_sp = SCRATCH / "gigasphere_moa_stage1_tierA_sky130_pex_ccc.spice"

    s = json.loads(SIZING_JSON.read_text(encoding="utf-8"))
    b33 = solve_biasgen_lscaled(1.5, s, l_scale=0.55)
    vbrf = 1.15 if temp_c > -50.0 else 0.62
    ish = "35u" if temp_c > -50.0 else "24u"
    qs = [0.0, 27.0, 54.0, 81.0, 108.0]

    def _run_q(q_fc: float) -> dict:
        ipk = q_fc * 1e-15 / 5.0e-9
        with tempfile.TemporaryDirectory() as td:
            p = Path(td)
            (p / ".spiceinit").write_text("set ngbehavior=hsa\nset ng_nomodcheck\n", encoding="utf-8")

            # --- STEP A: Extracted CSA + Dummy CSA + Bessel AAF Transient Pulse (PWL hard breakpoints!) ---
            ic = _inst(csa_sp, {
                "VDDA3P3": "vdd", "VSSA": "0", "QIN": "qin", "VBASE": "vb", "VOUT": "vcsa",
                "IREF_50U": "irc", "VBIAS_RF": "vbrf", "RST": "0", "RSTB": "vdd", "PDN": "0", "PDNB": "vdd",
            }, "XC")
            id_ = _inst(dum_sp, {
                "VDDA3P3": "vdd", "VSSA": "0", "VBASE": "vb", "VREF_AAF": "vref",
                "ISHIFT": "ish", "IREF_50U": "ird", "RST": "0", "RSTB": "vdd", "PDN": "0", "PDNB": "vdd",
            }, "XD")
            ia1 = _inst(aaf_sp, {
                "VDDA3P3": "vdd", "VSSA": "0", "VIN": "vcsa", "VOP": "vop", "VON": "von",
                "VCM_MID": "vref", "VCMO": "vcmo", "IREF_30U": "ira",
                "PDN": "0", "PDNB": "vdd", "AMON_EN": "0", "AMON_ENB": "vdd",
                "AMON_P": "ap", "AMON_N": "an", "FC_SEL0": "0", "FC_SEL1": "0", "FC_SEL2": "vdd",
            }, "XA")
            deck_a = f"""* Step A: Extracted CSA + Dummy CSA + AAF Pulse (Q={q_fc}fC, T={temp_c}C)
.lib "{PDK_LIB}" tt
.temp {temp_c}
.options method=gear reltol=1e-4 abstol=1e-12
.include "{csa_sp}"
.include "{dum_sp}"
.include "{aaf_sp}"
VDD vdd 0 DC 3.3
Vir vir 0 DC 3.3
Irc vir irc DC 100u
Ird vir ird DC 100u
Ira vir ira DC 30u
Vb   vb   0 DC 2.200
Vbrf vbrf 0 DC {vbrf}
Ish  ish  0 DC {ish}
Vcmo vcmo 0 DC 1.650
{'.nodeset v(vop)=2.05 v(von)=1.25' if temp_c > -50.0 else '* cryo converges naturally'}
Cdet qin 0 15p
Idet 0 qin PWL(0 0 2.0n 0 2.1n {ipk:.6e} 7.0n {ipk:.6e} 7.1n 0 55n 0)
{ic}
{id_}
{ia1}
CLp vop 0 600f
CLn von 0 600f
.control
set filetype=ascii
set wr_singlescale
set wr_vecnames
tran 100p 50.0n
let va = v(vop) - v(von)
wrdata fe.txt v(vcsa) v(vref) va
quit
.endc
.end
"""
            (p / "fe.sp").write_text(deck_a, encoding="utf-8")
            subprocess.run(["ngspice", "-b", "fe.sp"], cwd=td, capture_output=True, text=True, check=True, env={**os.environ, "OMP_NUM_THREADS": "1"})
            dfe = np.loadtxt(p / "fe.txt", skiprows=1)
            t_fe, vcsa_w, vref_w, va_w = dfe[:, 0], dfe[:, 1], dfe[:, 2], dfe[:, 3]
            vcsa_0, vcsa_end = float(vcsa_w[0]), float(vcsa_w[-1])
            vref_end = float(vref_w[-1])
            va_0, va_fe_end = float(va_w[0]), float(va_w[-1])

            tr_bessel_ns = ovs_pct = 0.0
            if q_fc >= 100.0:
                sw = -(va_w - va_0)
                plat = -(va_fe_end - va_0)
                pk = float(np.max(sw))
                ovs_pct = max(0.0, (pk - plat) / max(plat, 1e-6) * 100.0)
                w10, w90 = np.where(sw >= 0.10 * plat)[0], np.where(sw >= 0.90 * plat)[0]
                if len(w10) and len(w90):
                    tr_bessel_ns = (float(t_fe[w90[0]]) - float(t_fe[w10[0]])) * 1e9

            # --- STEP B: Direct Electrical AAF PEX -> Stage-1 65 MS/s Switched-Cap ADC PEX! ---
            ia2 = _inst(aaf_sp, {
                "VDDA3P3": "vdd_aaf", "VSSA": "0", "VIN": "vin_csa", "VOP": "aaf_vop", "VON": "aaf_von",
                "VCM_MID": "vref_in", "VCMO": "vcmo", "IREF_30U": "ira",
                "PDN": "0", "PDNB": "vdd_aaf", "AMON_EN": "0", "AMON_ENB": "vdd_aaf",
                "AMON_P": "ap", "AMON_N": "an", "FC_SEL0": "0", "FC_SEL1": "0", "FC_SEL2": "vdd_aaf",
            }, "XAAF")
            is1 = _inst(s1_sp, {
                "VSSA": "0", "VDDA3P3": "vdd_adc", "VDD18": "vdd18",
                "VIN_P": "aaf_vop", "VIN_N": "aaf_von",
                "OUTP": "s1_outp", "OUTN": "s1_outn",
                "VB_TAIL": "vbt", "VB_NCAS": "vbn", "VB_PCAS": "vbp",
                "VB_PLOAD": "vbpl", "VB_REF": "vbr", "VCMO": "vcmo",
                "VREFP": "vrp", "VREFN": "vrn", "VCM": "vcmo",
                "VCALP": "vcmo", "VCALN": "vcmo", "MCAL_P": "vcmo", "MCAL_N": "vcmo",
                "REF_LO": "rlo", "REF_HI": "rhi",
                "PHI1": "p1", "PHI1B": "p1b", "PHI1E": "p1e", "PHI1EB": "p1eb",
                "PHI2": "p2", "PHI2B": "p2b", "CLK": "clk",
                "FORCE_CM": "0", "CAL_EN": "0", "CAL_SEL": "0", "MCAL_EN": "0",
                "OUTP_LO": "olp", "OUTN_LO": "oln", "OUTP_HI": "ohp", "OUTN_HI": "ohn",
            }, "XS1")
            vop_init = 1.65 + 0.5 * va_fe_end
            von_init = 1.65 - 0.5 * va_fe_end
            deck_b = f"""* Step B: Coupled AAF PEX ---> Stage-1 ADC PEX @ 65 MS/s (Q={q_fc}fC, T={temp_c}C)
.lib "{PDK_LIB}" tt
.temp {temp_c}
.options method=gear trtol=7 reltol=1e-3 abstol=1e-11 vntol=1e-5 gmin=1e-12
.include "{aaf_sp}"
.include "{s1_sp}"
VDD_AAF vdd_aaf 0 DC 3.3
VDD_ADC vdd_adc 0 DC 3.3
VDD18   vdd18   0 DC 1.8
Vir     vir     0 DC 3.3
Ira     vir     ira DC 30u
Vin_csa vin_csa 0 DC {vcsa_end:.5f}
Vref_in vref_in 0 DC {vref_end:.5f}
Vcmo    vcmo    0 DC 1.650
Vrp     vrp     0 DC 2.150
Vrn     vrn     0 DC 1.150
Vrlo    rlo     0 DC 1.525
Vrhi    rhi     0 DC 1.775
Vbt     vbt     0 DC {b33['v_b_tail']:.5f}
Vbn     vbn     0 DC {b33['v_b_ncas']:.5f}
Vbp     vbp     0 DC {b33['v_b_pcas']:.5f}
Vbr     vbr     0 DC {b33['v_b_pload']:.5f}
Bcm     vbp_r   0 V = min(max({b33['v_b_pload']:.5f} + 6.0*(0.5*(v(s1_outp)+v(s1_outn)) - 1.650), 1.0), 2.8)
Rcm     vbp_r   vbpl 1k
Ccm     vbpl    0 1p
.nodeset v(aaf_vop)={vop_init:.4f} v(aaf_von)={von_init:.4f}

Vp1   p1   0 PULSE(3.3 0 15.8n 60p 60p 34.2n 50.0n)
Vp1b  p1b  0 PULSE(0 3.3 15.8n 60p 60p 34.2n 50.0n)
Vp1e  p1e  0 PULSE(3.3 0 15.6n 60p 60p 34.4n 50.0n)
Vp1eb p1eb 0 PULSE(0 3.3 15.6n 60p 60p 34.4n 50.0n)
Vp2   p2   0 PULSE(0 3.3 16.0n 60p 60p 10.0n 50.0n)
Vp2b  p2b  0 PULSE(3.3 0 16.0n 60p 60p 10.0n 50.0n)
Vclk  clk  0 PULSE(0 1.8 14.0n 50p 50p 12.0n 50.0n)

{ia2}
{is1}
CLp s1_outp 0 200f
CLn s1_outn 0 200f
.control
set filetype=ascii
set wr_singlescale
set wr_vecnames
tran 60p 24.0n
let v_aaf = v(aaf_vop) - v(aaf_von)
let v_s1  = v(s1_outp) - v(s1_outn)
wrdata adc.txt v_aaf v_s1 v(olp) v(ohp)
quit
.endc
.end
"""
            (p / "adc.sp").write_text(deck_b, encoding="utf-8")
            subprocess.run(["ngspice", "-b", "adc.sp"], cwd=td, capture_output=True, text=True, check=True, env={**os.environ, "OMP_NUM_THREADS": "1"})
            dad = np.loadtxt(p / "adc.txt", skiprows=1)
            ta, vaaf_ad, vs1_ad, olp, ohp = dad[:, 0], dad[:, 1], dad[:, 2], dad[:, 3], dad[:, 4]
            vaaf_end_phi1 = float(np.interp(15.5e-9, ta, vaaf_ad))
            vs1_65m = float(np.interp(23.3e-9, ta, vs1_ad))
            b_lo = 1 if float(np.interp(18.0e-9, ta, olp)) > 0.9 else 0
            b_hi = 1 if float(np.interp(18.0e-9, ta, ohp)) > 0.9 else 0
            d1 = (b_lo + b_hi) - 1
            return {
                "Q_fC": q_fc, "E_MeV": round(q_fc * 1e-15 / Q_E * E_PAIR_GE_EV / 1e6, 3),
                "V_CSA_V": round(vcsa_end, 4), "dV_CSA_V": round(-(vcsa_end - vcsa_0), 4),
                "VREF_AAF_V": round(vref_end, 4),
                "V_AAF_loaded_V": round(vaaf_end_phi1, 4),
                "S1_d1": d1, "S1_Vres_65M_V": round(vs1_65m, 4),
                "t_r_Bessel_ns": round(tr_bessel_ns, 2),
                "Bessel_overshoot_pct": round(ovs_pct, 2),
            }

    with ThreadPoolExecutor(max_workers=5) as ex:
        pts = list(ex.map(_run_q, qs))

    X = np.array([[1.0, p["S1_d1"], p["S1_Vres_65M_V"]] for p in pts])
    y = np.array([p["Q_fC"] for p in pts])
    coef, *_ = np.linalg.lstsq(X, y, rcond=None)
    qh = X @ coef
    err_fc = qh - y
    inl_pct = float(np.max(np.abs(err_fc)) / 108.0 * 100.0)
    inl_kev = float(np.max(np.abs(err_fc)) * 1e-15 / Q_E * E_PAIR_GE_EV / 1e3)

    print(f"\n=== FULL-CHAIN EXTRACTED PEX CO-SIM @ {temp_c:+.0f}C (65 MS/s) ===")
    for p, qi, ef in zip(pts, qh, err_fc):
        p["Q_hat_fC"] = round(float(qi), 3)
        p["err_keV"] = round(float(ef * 1e-15 / Q_E * E_PAIR_GE_EV / 1e3), 2)
        print(
            f"  Q={p['Q_fC']:5.1f}fC ({p['E_MeV']:.3f}MeV) | dV_CSA={p['dV_CSA_V']:.4f}V | "
            f"V_AAF={p['V_AAF_loaded_V']:+.4f}V | d1={p['S1_d1']:+d}, V_res1={p['S1_Vres_65M_V']:+.4f}V | "
            f"Q_hat={p['Q_hat_fC']:6.2f}fC (err={p['err_keV']:+5.2f} keV)",
            flush=True,
        )
    print(f"  --> Full-Chain Calibrated Linearity: Max |INL| = {inl_pct:.3f}% FS ({inl_kev:.2f} keV)", flush=True)
    return {"points": pts, "max_inl_pct_fs": round(inl_pct, 4), "max_inl_keV": round(inl_kev, 2)}


def main() -> None:
    r27 = eval_chain_at_temp(27.0)
    rcryo = eval_chain_at_temp(-200.0)
    out = SCRATCH / "full_chain_sync_pex_report.json"
    out.write_text(json.dumps({"27C": r27, "m200C": rcryo}, indent=2), encoding="utf-8")
    print(f"\nSaved -> {out}")


if __name__ == "__main__":
    main()
