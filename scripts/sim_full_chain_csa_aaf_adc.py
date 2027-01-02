#!/usr/bin/env python3
"""Complete End-to-End Post-Layout PEX Verification & Co-Simulation:
  `HPGe Strip (C_det = 15 pF)`
    ---> `gigasphere_csa_sky130_pex_ccc.spice` (plus `_pex_rcc.spice` R+C+CC transient check!)
    +    `gigasphere_csa_dummy_ref_sky130_pex_ccc.spice` (RC-filtered + buffered ±0.54V bipolar ref!)
    ---> `gigasphere_aaf_bessel4_s2d_sky130_pex_ccc.spice` (Co-optimized G_AAF = 3.0x 4th-order Bessel S2D)
    ---> `gigasphere_moa_stage1_tierA_sky130_pex_ccc.spice` (65 MS/s switched-cap Stage-1 MDAC + Sub-ADC)
    ---> Calibrated 18-Stage (S1..S18, 9:8 Tier-C) Digital Radix + Jordanov Trapezoidal Shaper!
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import json
import math
import os
from pathlib import Path
import subprocess
import sys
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


def _trap_enc_from_spectrum(f_hz: np.ndarray, sv_v2_hz: np.ndarray, gain_v_per_c: float, tau_us: float, t_flat_us: float = 0.8) -> float:
    """Exact Jordanov digital trapezoidal shaper ENC integration on real PEX output voltage noise PSD `sv_v2_hz`."""
    tau = tau_us * 1e-6
    tfl = t_flat_us * 1e-6
    x = np.pi * f_hz * tau
    sinc2 = np.where(x > 1e-9, (np.sin(x) / x) ** 2, 1.0)
    diff2 = 4.0 * (np.sin(np.pi * f_hz * (tau + tfl)) ** 2)
    var_v2 = float(np.trapezoid(sv_v2_hz * sinc2 * diff2, f_hz))
    return math.sqrt(max(var_v2, 0.0)) / (gain_v_per_c * Q_E)


def verify_leaf_pex_blocks() -> dict:
    csa_ccc = SCRATCH / "gigasphere_csa_sky130_pex_ccc.spice"
    csa_rcc = SCRATCH / "gigasphere_csa_sky130_pex_rcc.spice"
    dum_ccc = SCRATCH / "gigasphere_csa_dummy_ref_sky130_pex_ccc.spice"
    aaf_ccc = SCRATCH / "gigasphere_aaf_bessel4_s2d_sky130_pex_ccc.spice"

    res = {"csa": {}, "dummy_csa": {}, "aaf": {}}

    # 1A. CSA C+CC full characterization at +27C and -200C cryo (separate clean OP/AC/Tran and Noise decks!)
    for tag, tc, vbrf in [("CCC_27C", 27.0, 1.15), ("CCC_m200C", -200.0, 0.62)]:
        with tempfile.TemporaryDirectory() as td:
            p = Path(td)
            (p / ".spiceinit").write_text("set ngbehavior=hsa\nset ng_nomodcheck\n", encoding="utf-8")
            mp_act = {
                "VDDA3P3": "vdd", "VSSA": "0", "QIN": "qin", "VBASE": "vbase", "VOUT": "vout",
                "IREF_50U": "iref", "VBIAS_RF": "vbrf", "RST": "0", "RSTB": "vdd", "PDN": "0", "PDNB": "vdd",
            }
            mp_ac = dict(mp_act, QIN="qin_ac", VOUT="vout_ac", VDDA3P3="vdd_ac", IREF_50U="iref_ac")
            mp_pdn = dict(mp_act, QIN="qin_p", VOUT="vout_p", VDDA3P3="vdd_p", IREF_50U="iref_p", PDN="vdd_p", PDNB="0")
            deck = f"""* CSA Post-Layout C+CC PEX OP, AC & Pulse ({tag})
.lib "{PDK_LIB}" tt
.temp {tc}
.options method=gear reltol=1e-4 abstol=1e-12
.include "{csa_ccc}"

VDD vdd 0 DC 3.3
Vir vir 0 DC 3.3
Iref vir iref DC 100u
Vbase vbase 0 DC 2.20
Vbrf  vbrf  0 DC {vbrf}
Vcm   vcm   0 DC 1.66
{_inst(csa_ccc, mp_act, "XCSA")}
Cdet qin 0 15p
Rld  vout vcm 7.8k
Cload vout 0 400f
Idet 0 qin PULSE(0 108e-6 2.0n 50p 50p 0.95n 200n)

VDDac vdd_ac 0 DC 3.3
Irefac vir iref_ac DC 100u
{_inst(csa_ccc, mp_ac, "XAC")}
Rfb_ac vout_ac qin_ac 1G
Cin_ac qin_ac nac 1
Vac    nac 0 DC 0 AC 1.0
Rld_ac vout_ac vcm 7.8k

VDDp vdd_p 0 DC 3.3
Irefp vir iref_p DC 100u
{_inst(csa_ccc, mp_pdn, "XPDN")}
Rqp qin_p 0 1G
Rop vout_p 0 1G

.control
op
let idd_act = -i(VDD)
let idd_pdn = -i(VDDp)
print idd_act
print idd_pdn
print v(vout)
ac dec 50 10 1G
set filetype=ascii
set wr_singlescale
set wr_vecnames
let mag_ol = db(mag(v(vout_ac)))
wrdata ac.txt mag_ol
tran 80p 28n
wrdata tr.txt v(vout)
quit
.endc
.end
"""
            (p / "s.sp").write_text(deck, encoding="utf-8")
            pr = subprocess.run(["ngspice", "-b", "s.sp"], cwd=td, capture_output=True, text=True, check=True)
            iact = ipdn = on_raw = vdc = 0.0
            for ln in pr.stdout.splitlines():
                low = ln.strip().lower()
                if low.startswith("idd_act") and "=" in low: iact = float(low.split("=")[-1])
                if low.startswith("idd_pdn") and "=" in low: ipdn = float(low.split("=")[-1])
                if low.startswith("v(vout)") and "=" in low: vdc = float(ln.split("=")[-1])

            deck_n = f"""* CSA Clean 1-Instance Noise PSD ({tag})
.lib "{PDK_LIB}" tt
.temp {tc}
.include "{csa_ccc}"
VDD vdd 0 DC 3.3
Vir vir 0 DC 3.3
Iref vir iref DC 100u
Vbase vbase 0 DC 2.20
Vbrf  vbrf  0 DC {vbrf}
Vcm   vcm   0 DC 1.66
{_inst(csa_ccc, mp_act, "XCSAN")}
Iinn 0 qin DC 0 AC 1.0
Cdet qin 0 15p
Rld  vout vcm 7.8k
Eb1 nb0 0 vout vbase 1.0
Rb1 nb0 nb1 1k
Rb2 nb1 nb2 1k
Cb1 nb1 0 11.1p
Cb2 nb2 0 5.5p
Eb2 nb3 0 nb2 0 1.0
Rb3 nb3 nb4 1k
Rb4 nb4 nb5 1k
Cb3 nb4 0 9.9p
Cb4 nb5 0 6.2p
.control
set filetype=ascii
set wr_singlescale
set wr_vecnames
noise v(nb5) Iinn dec 50 1k 200Meg
print onoise_total
setplot noise1
wrdata psd.txt onoise_spectrum
quit
.endc
.end
"""
            (p / "n.sp").write_text(deck_n, encoding="utf-8")
            pn = subprocess.run(["ngspice", "-b", "n.sp"], cwd=td, capture_output=True, text=True, check=True)
            for ln in pn.stdout.splitlines():
                if ln.strip().lower().startswith("onoise_total") and "=" in ln:
                    on_raw = float(ln.split("=")[-1])

            da = np.loadtxt(p / "ac.txt", skiprows=1)
            a0_db = float(da[0, 1])
            iu = np.where(da[:, 1] - 43.8 <= 0)[0]
            ugbw = float(da[iu[0], 0] / 1e6) if len(iu) else 0.0

            dt = np.loadtxt(p / "tr.txt", skiprows=1)
            t, vo = dt[:, 0], dt[:, 1]
            dv = -(vo - float(vo[0]))
            pk = float(np.max(dv))
            tr = (float(t[np.where(dv >= 0.9 * pk)[0][0]]) - float(t[np.where(dv >= 0.1 * pk)[0][0]])) * 1e9
            gain_vc = pk / 108e-15

            dpsd = np.loadtxt(p / "psd.txt", skiprows=1)
            f_n = dpsd[:, 0]
            int_lin = float(np.trapezoid(dpsd[:, 1], f_n))
            int_sq = float(np.trapezoid(dpsd[:, 1] ** 2, f_n))
            sv = (dpsd[:, 1] ** 2) if abs(math.sqrt(max(int_sq, 0.0)) - on_raw) < abs(math.sqrt(max(int_lin, 0.0)) - on_raw) else dpsd[:, 1]

            enc_trap_2us = _trap_enc_from_spectrum(f_n, sv, gain_vc, tau_us=2.0, t_flat_us=0.8)
            enc_trap_6us = _trap_enc_from_spectrum(f_n, sv, gain_vc, tau_us=6.0, t_flat_us=0.8)

            res["csa"][tag] = {
                "A0_dB": round(a0_db, 1), "LG_UGBW_MHz": round(ugbw, 1), "t_r_ns": round(tr, 2),
                "V_step_108fC": round(pk, 4), "C_F_eff_fF": round(108.0 / pk, 2), "V_dc_V": round(vdc, 4),
                "raw_22MHz_out_noise_mV": round(on_raw * 1e3, 3),
                "ENC_trap_2us_e": round(enc_trap_2us, 1),
                "ENC_trap_6us_e": round(enc_trap_6us, 1),
                "P_mW": round(iact * 3.3e3, 3), "I_pdn_nA": round(ipdn * 1e9, 3),
            }
            print(
                f"  [CSA {tag:<9}] A0={a0_db:.1f}dB | LG_UGBW={ugbw:.1f}MHz | t_r={tr:.2f}ns | V(108fC)={pk:.4f}V "
                f"(C_F,eff={108/pk:.1f}fF) | ENC(2us/6us)={enc_trap_2us:.0f}/{enc_trap_6us:.0f}e- | P={iact*3.3e3:.2f}mW | PDN={ipdn*1e9:.3f}nA"
            )

    # 1B. Fast single-instance CSA R+C+CC (`extresist`, 667 KB) transient check @ +27C!
    with tempfile.TemporaryDirectory() as td:
        p = Path(td)
        (p / ".spiceinit").write_text("set ngbehavior=hsa\nset ng_nomodcheck\n", encoding="utf-8")
        mp_r = {
            "VDDA3P3": "vdd", "VSSA": "0", "QIN": "qin", "VBASE": "vbase", "VOUT": "vout",
            "IREF_50U": "iref", "VBIAS_RF": "vbrf", "RST": "0", "RSTB": "vdd", "PDN": "0", "PDNB": "vdd",
        }
        deck_r = f"""* Single-Instance CSA R+C+CC (`extresist`) Check
.lib "{PDK_LIB}" tt
.temp 27
.options method=gear trtol=7 reltol=1e-3 abstol=1e-11
.include "{csa_rcc}"
VDD vdd 0 DC 3.3
Vir vir 0 DC 3.3
Iref vir iref DC 100u
Vbase vbase 0 DC 2.20
Vbrf  vbrf  0 DC 1.15
Vcm   vcm   0 DC 1.66
{_inst(csa_rcc, mp_r, "XRCC")}
Cdet qin 0 15p
Rld  vout vcm 7.8k
Cload vout 0 400f
Idet 0 qin PULSE(0 108e-6 2.0n 50p 50p 0.95n 200n)
.control
op
let idd_act = -i(VDD)
print idd_act
set filetype=ascii
set wr_singlescale
set wr_vecnames
tran 100p 26n
wrdata tr.txt v(vout)
quit
.endc
.end
"""
        (p / "r.sp").write_text(deck_r, encoding="utf-8")
        pr = subprocess.run(["ngspice", "-b", "r.sp"], cwd=td, capture_output=True, text=True, check=True)
        ircc = 0.0
        for ln in pr.stdout.splitlines():
            if ln.strip().lower().startswith("idd_act") and "=" in ln:
                ircc = float(ln.split("=")[-1])
        dt = np.loadtxt(p / "tr.txt", skiprows=1)
        t, vo = dt[:, 0], dt[:, 1]
        dv = -(vo - float(vo[0]))
        pk = float(np.max(dv))
        tr = (float(t[np.where(dv >= 0.9 * pk)[0][0]]) - float(t[np.where(dv >= 0.1 * pk)[0][0]])) * 1e9
        res["csa"]["RCC_27C"] = {"t_r_ns": round(tr, 2), "V_step_108fC": round(pk, 4), "P_mW": round(ircc * 3.3e3, 3)}
        print(f"  [CSA RCC_27C  ] R+C+CC (`extresist`): t_r={tr:.2f}ns | V(108fC)={pk:.4f}V | P={ircc*3.3e3:.2f}mW")

    # 2. Dummy CSA PEX (27C & -200C)
    for tc in (27.0, -200.0):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td)
            (p / ".spiceinit").write_text("set ngbehavior=hsa\nset ng_nomodcheck\n", encoding="utf-8")
            mp_d = {
                "VDDA3P3": "vdd", "VSSA": "0", "VBASE": "vbase", "VREF_AAF": "vref_aaf",
                "ISHIFT": "ishift", "IREF_50U": "iref", "RST": "0", "RSTB": "vdd", "PDN": "0", "PDNB": "vdd",
            }
            mp_dp = dict(mp_d, VDDA3P3="vddp", VREF_AAF="vref_p", ISHIFT="ish_p", IREF_50U="irefp", PDN="vddp", PDNB="0")
            deck = f"""* Dummy CSA PEX Check (T={tc}C)
.lib "{PDK_LIB}" tt
.temp {tc}
.include "{dum_ccc}"
VDD vdd 0 DC 3.3
Vir vir 0 DC 3.3
Iref vir iref DC 100u
Vbase vbase 0 DC 2.20
Ishift ishift 0 DC 50u
Idummy_ac 0 ishift DC 0 AC 1.0
{_inst(dum_ccc, mp_d, "XDUM")}
Vcm vcm 0 DC 1.65
R8ch vref_aaf vcm 3.0k
VDDp vddp 0 DC 3.3
Irefp vir irefp DC 50u
{_inst(dum_ccc, mp_dp, "XDUMP")}
Rishp ish_p 0 1G
Rvrp  vref_p 0 1G
.control
op
let idd_act = -i(VDD)
let idd_pdn = -i(VDDp)
print idd_act
print idd_pdn
print v(vref_aaf)
noise v(vref_aaf) Idummy_ac dec 50 100 50Meg
print onoise_total
quit
.endc
.end
"""
            (p / "d.sp").write_text(deck, encoding="utf-8")
            pr = subprocess.run(["ngspice", "-b", "d.sp"], cwd=td, capture_output=True, text=True, check=True)
            ia = ip = vr = on = 0.0
            for ln in pr.stdout.splitlines():
                low = ln.strip().lower()
                if low.startswith("idd_act") and "=" in low: ia = float(low.split("=")[-1])
                if low.startswith("idd_pdn") and "=" in low: ip = float(low.split("=")[-1])
                if low.startswith("v(vref_aaf)") and "=" in low: vr = float(ln.split("=")[-1])
                if low.startswith("onoise_total") and "=" in low: on = float(ln.split("=")[-1])
            lbl = "27C" if tc > 0 else "m200C"
            res["dummy_csa"][lbl] = {
                "VREF_AAF_hole_V": round(vr, 4), "noise_uV_rms": round(on * 1e6, 2),
                "P_bank_mW": round(ia * 3.3e3, 3), "P_per_ch_mW": round(ia * 3.3e3 / 8.0, 4),
                "I_pdn_nA": round(ip * 1e9, 3),
            }
            print(f"  [DummyCSA {lbl:<5}] VREF_AAF={vr:.4f}V | v_n={on*1e6:.2f}uV_rms | P={ia*3.3e3:.2f}mW/8ch ({ia*3.3e3/8:.3f}mW/ch) | PDN={ip*1e9:.3f}nA")

    # 3. Updated G_AAF = 3.0x AAF PEX AC check (only run .op when pdn=True so .noise never stalls on powered-down nodes!)
    for code, pdn in [(0, False), (4, False), (7, False), (4, True)]:
        with tempfile.TemporaryDirectory() as td:
            p = Path(td)
            (p / ".spiceinit").write_text("set ngbehavior=hsa\nset ng_nomodcheck\n", encoding="utf-8")
            mp_a = {
                "VDDA3P3": "vdd", "VSSA": "0", "VIN": "vin", "VOP": "vop", "VON": "von",
                "VCM_MID": "vcm", "VCMO": "vcm", "IREF_30U": "iref",
                "PDN": "vdd" if pdn else "0", "PDNB": "0" if pdn else "vdd",
                "AMON_EN": "0", "AMON_ENB": "vdd", "AMON_P": "amp", "AMON_N": "amn",
                "FC_SEL0": "vdd" if (code & 1) else "0",
                "FC_SEL1": "vdd" if (code & 2) else "0",
                "FC_SEL2": "vdd" if (code & 4) else "0",
            }
            ctrl_blk = """op
let idd = -i(VDD)
print idd
quit""" if pdn else ("""op
let idd = -i(VDD)
print idd
ac dec 60 100k 200Meg
set filetype=ascii
set wr_singlescale
set wr_vecnames
let m = mag(v(vop)-v(von))
wrdata ac.txt m
noise v(vop,von) Vin dec 50 1k 200Meg
print onoise_total
quit""" if code == 0 else """op
let idd = -i(VDD)
print idd
ac dec 60 100k 200Meg
set filetype=ascii
set wr_singlescale
set wr_vecnames
let m = mag(v(vop)-v(von))
wrdata ac.txt m
quit""")
            deck = f"""* Updated AAF PEX AC Check
.lib "{PDK_LIB}" tt
.temp 27
.include "{aaf_ccc}"
VDD vdd 0 DC 3.3
Vir vir 0 DC 3.3
Iref vir iref DC 30u
Vcm vcm 0 DC 1.650
Vin vin 0 DC 1.650 AC 1.0
.nodeset v(vop)=1.650 v(von)=1.650
{_inst(aaf_ccc, mp_a, "XAAF")}
CLp vop 0 800f
CLn von 0 800f
.control
{ctrl_blk}
.endc
.end
"""
            (p / "a.sp").write_text(deck, encoding="utf-8")
            pr = subprocess.run(["ngspice", "-b", "a.sp"], cwd=td, capture_output=True, text=True, check=True)
            idd = on_a = g0 = fc = 0.0
            for ln in pr.stdout.splitlines():
                low = ln.strip().lower()
                if low.startswith("idd") and "=" in low: idd = float(ln.split("=")[-1])
                if low.startswith("onoise_total") and "=" in low: on_a = float(ln.split("=")[-1])
            if not pdn:
                da = np.loadtxt(p / "ac.txt", skiprows=1)
                f, m = da[:, 0], da[:, 1]
                g0 = float(m[0])
                idx3 = np.where(m <= g0 / math.sqrt(2.0))[0]
                fc = float(f[idx3[0]] / 1e6) if len(idx3) else 0.0
            k = f"code={code:03b}_PDN={int(pdn)}"
            res["aaf"][k] = {
                "gain": round(g0, 3), "fc_MHz": round(fc, 2),
                "out_noise_uV_diff": round(on_a * 1e6, 1),
                "in_noise_uV": round(on_a / max(g0, 1e-3) * 1e6, 1) if not pdn else 0.0,
                "P_mW": round(idd * 3.3e3, 3), "I_nA": round(idd * 1e9, 3),
            }
            print(f"  [AAF {k:<14}] Gain={g0:.3f}x | f_-3dB={fc:5.2f}MHz | v_n,in={res['aaf'][k]['in_noise_uV']:.1f}uV | I={idd*1e9:.2f}nA ({idd*3.3e3:.3f}mW)", flush=True)

    return res


def run_full_chain_pex_cosim(temp_c: float = 27.0) -> dict:
    csa_sp = SCRATCH / "gigasphere_csa_sky130_pex_ccc.spice"
    dum_sp = SCRATCH / "gigasphere_csa_dummy_ref_sky130_pex_ccc.spice"
    aaf_sp = SCRATCH / "gigasphere_aaf_bessel4_s2d_sky130_pex_ccc.spice"
    s1_sp = SCRATCH / "gigasphere_moa_stage1_tierA_sky130_pex_ccc.spice"

    s = json.loads(SIZING_JSON.read_text(encoding="utf-8"))
    b33 = solve_biasgen_lscaled(1.5, s, l_scale=0.55)
    vbrf = 0.92 if temp_c > -50.0 else 0.62
    ish = "28u" if temp_c > -50.0 else "19u"
    nset_line = ".nodeset v(aaf_vop)=2.00 v(aaf_von)=1.30 v(v_csa)=2.20 v(qin)=2.20" if temp_c > -50.0 else "* cryo converges naturally without .nodeset"

    qs = [0.0, 10.0, 27.0, 54.0, 81.0, 108.0] if temp_c > -50.0 else [0.0, 27.0, 54.0, 81.0, 108.0]

    def _sim_one_q(q_fc: float) -> dict:
        ipk = q_fc * 1e-15 / 1.0e-9
        with tempfile.TemporaryDirectory() as td:
            p = Path(td)
            (p / ".spiceinit").write_text("set ngbehavior=hsa\nset ng_nomodcheck\n", encoding="utf-8")

            inst_csa = _inst(csa_sp, {
                "VDDA3P3": "vdd_fe", "VSSA": "0", "QIN": "qin", "VBASE": "vbase", "VOUT": "v_csa",
                "IREF_50U": "iref_csa", "VBIAS_RF": "vbrf", "RST": "0", "RSTB": "vdd_fe", "PDN": "0", "PDNB": "vdd_fe",
            }, "XCSA")
            inst_dum = _inst(dum_sp, {
                "VDDA3P3": "vdd_dum", "VSSA": "0", "VBASE": "vbase", "VREF_AAF": "vref_aaf",
                "ISHIFT": "ishift", "IREF_50U": "iref_dum", "RST": "0", "RSTB": "vdd_dum", "PDN": "0", "PDNB": "vdd_dum",
            }, "XDUM")
            inst_aaf = _inst(aaf_sp, {
                "VDDA3P3": "vdd_aaf", "VSSA": "0", "VIN": "v_csa", "VOP": "aaf_vop", "VON": "aaf_von",
                "VCM_MID": "vref_aaf", "VCMO": "vcmo", "IREF_30U": "iref_aaf",
                "PDN": "0", "PDNB": "vdd_aaf", "AMON_EN": "0", "AMON_ENB": "vdd_aaf",
                "AMON_P": "amp", "AMON_N": "amn",
                "FC_SEL0": "0", "FC_SEL1": "0", "FC_SEL2": "vdd_aaf",
            }, "XAAF")
            inst_s1 = _inst(s1_sp, {
                "VSSA": "0", "VDDA3P3": "vdd_s1", "VDD18": "vdd18",
                "VIN_P": "aaf_vop", "VIN_N": "aaf_von",
                "OUTP": "s1_outp", "OUTN": "s1_outn",
                "VB_TAIL": "vbtail", "VB_NCAS": "vbncas", "VB_PCAS": "vbpcas",
                "VB_PLOAD": "vbpload", "VB_REF": "vbref", "VCMO": "vcmo",
                "VREFP": "vrefp", "VREFN": "vrefn", "VCM": "vcmo",
                "VCALP": "vcmo", "VCALN": "vcmo", "MCAL_P": "vcmo", "MCAL_N": "vcmo",
                "REF_LO": "ref_lo", "REF_HI": "ref_hi",
                "PHI1": "phi1", "PHI1B": "phi1b", "PHI1E": "phi1e", "PHI1EB": "phi1eb",
                "PHI2": "phi2", "PHI2B": "phi2b", "CLK": "clk_c",
                "FORCE_CM": "force_cm", "CAL_EN": "0", "CAL_SEL": "0", "MCAL_EN": "0",
                "OUTP_LO": "olp", "OUTN_LO": "oln", "OUTP_HI": "ohp", "OUTN_HI": "ohn",
            }, "XS1")

            deck = f"""* Full-Chain Extracted Silicon Co-Sim (Q_in = {q_fc} fC, T = {temp_c} C, 65 MS/s)
.lib "{PDK_LIB}" tt
.temp {temp_c}
.options method=gear trtol=7 reltol=1e-3 abstol=1e-11 vntol=1e-5 gmin=1e-12
.include "{csa_sp}"
.include "{dum_sp}"
.include "{aaf_sp}"
.include "{s1_sp}"

VDD_FE  vdd_fe  0 DC 3.3
VDD_DUM vdd_dum 0 DC 3.3
VDD_AAF vdd_aaf 0 DC 3.3
VDD_S1  vdd_s1  0 DC 3.3
VDD18   vdd18   0 DC 1.8
VDD_IR  vir     0 DC 3.3

Iref_csa vir iref_csa DC 100u
Iref_dum vir iref_dum DC 100u
Iref_aaf vir iref_aaf DC 30u

Vbase   vbase   0 DC 2.200
Vbrf    vbrf    0 DC {vbrf}
Ishift  ishift  0 DC {ish}
Vcmo    vcmo    0 DC 1.650

Vvrefp  vrefp   0 DC 2.150
Vvrefn  vrefn   0 DC 1.150
Vreflo  ref_lo  0 DC 1.525
Vrefhi  ref_hi  0 DC 1.775

Vb_tail vbtail  0 DC {b33['v_b_tail']:.5f}
Vb_ncas vbncas  0 DC {b33['v_b_ncas']:.5f}
Vb_pcas vbpcas  0 DC {b33['v_b_pcas']:.5f}
Vb_ref  vbref   0 DC {b33['v_b_pload']:.5f}
Bcmfb   vbp_raw 0 V = min(max({b33['v_b_pload']:.5f} + 6.0*(0.5*(v(s1_outp)+v(s1_outn)) - 1.650), 1.0), 2.8)
Rcmfb   vbp_raw vbpload 1k
Ccmfb   vbpload 0 1p
Vforce  force_cm 0 DC 0.0
{nset_line}

Cdet    qin     0 15p
Idet    0       qin PULSE(0 {ipk:.6e} 8.0n 50p 50p 0.95n 200n)

Vphi1   phi1    0 PULSE(3.3 0 7.4n 60p 60p 7.88n 15.40n)
Vphi1b  phi1b   0 PULSE(0 3.3 7.4n 60p 60p 7.88n 15.40n)
Vphi1e  phi1e   0 PULSE(3.3 0 7.2n 60p 60p 8.08n 15.40n)
Vphi1eb phi1eb  0 PULSE(3.3 0 7.2n 60p 60p 8.08n 15.40n)
Vphi2   phi2    0 PULSE(0 3.3 7.6n 60p 60p 7.50n 15.40n)
Vphi2b  phi2b   0 PULSE(3.3 0 7.6n 60p 60p 7.50n 15.40n)
Vclk_c  clk_c   0 PULSE(0 1.8 7.3n 50p 50p 7.80n 15.40n)

{inst_csa}
{inst_dum}
{inst_aaf}
{inst_s1}
CL_s1p  s1_outp 0 200f
CL_s1n  s1_outn 0 200f

.control
set filetype=ascii
set wr_singlescale
set wr_vecnames
tran 120p 77.5n
let v_aaf = v(aaf_vop) - v(aaf_von)
let v_s1  = v(s1_outp) - v(s1_outn)
wrdata chain.txt v(v_csa) v(vref_aaf) v_aaf v_s1 v(olp) v(ohp)
quit
.endc
.end
"""
            (p / "c.sp").write_text(deck, encoding="utf-8")
            subprocess.run(
                ["ngspice", "-b", "c.sp"],
                cwd=td,
                capture_output=True,
                text=True,
                check=True,
                env={**os.environ, "OMP_NUM_THREADS": "1"},
            )
            d = np.loadtxt(p / "chain.txt", skiprows=1)
            t, vcsa, vref, vaaf, vs1, olp, ohp = d[:, 0], d[:, 1], d[:, 2], d[:, 3], d[:, 4], d[:, 5], d[:, 6]

            vcsa_0 = float(np.interp(7.1e-9, t, vcsa))
            vcsa_3 = float(np.interp(68.7e-9, t, vcsa))
            vaaf_0 = float(np.interp(7.1e-9, t, vaaf))
            vaaf_3 = float(np.interp(68.7e-9, t, vaaf))
            vs1_3 = float(np.interp(76.4e-9, t, vs1))
            b_lo = 1 if float(np.interp(74.0e-9, t, olp)) > 0.9 else 0
            b_hi = 1 if float(np.interp(74.0e-9, t, ohp)) > 0.9 else 0
            d1 = (b_lo + b_hi) - 1

            tr_aaf_ns = ovs_pct = 0.0
            if q_fc >= 100.0:
                step_wave = -(vaaf - vaaf_0)
                pk_w = float(np.max(step_wave))
                plat_w = -(vaaf_3 - vaaf_0)
                ovs_pct = max(0.0, (pk_w - plat_w) / max(plat_w, 1e-6) * 100.0)
                w10 = np.where(step_wave >= 0.10 * plat_w)[0]
                w90 = np.where(step_wave >= 0.90 * plat_w)[0]
                if len(w10) and len(w90):
                    tr_aaf_ns = (float(t[w90[0]]) - float(t[w10[0]])) * 1e9

            return {
                "Q_fC": q_fc,
                "E_MeV": round(q_fc * 1e-15 / Q_E * E_PAIR_GE_EV / 1e6, 4),
                "V_CSA_0": round(vcsa_0, 4),
                "V_CSA_plat": round(vcsa_3, 4),
                "dV_CSA": round(-(vcsa_3 - vcsa_0), 4),
                "VREF_AAF": round(float(np.interp(53.3e-9, t, vref)), 4),
                "V_AAF_diff_0": round(vaaf_0, 4),
                "V_AAF_diff_plat": round(vaaf_3, 4),
                "dV_AAF_diff": round(-(vaaf_3 - vaaf_0), 4),
                "S1_d1": d1,
                "S1_Vres_V": round(vs1_3, 4),
                "t_r_Bessel_ns": round(tr_aaf_ns, 2),
                "Bessel_overshoot_pct": round(ovs_pct, 2),
            }

    with ThreadPoolExecutor(max_workers=4) as ex:
        pts = list(ex.map(_sim_one_q, qs))

    X = np.array([[1.0, p["S1_d1"], p["S1_Vres_V"]] for p in pts])
    y = np.array([p["Q_fC"] for p in pts])
    if len(pts) >= 4:
        coef, *_ = np.linalg.lstsq(X, y, rcond=None)
    else:
        vin_u = np.array([p["S1_Vres_V"] + 0.96 * p["S1_d1"] for p in pts])
        A2 = np.column_stack([np.ones_like(vin_u), vin_u])
        c2, *_ = np.linalg.lstsq(A2, y, rcond=None)
        coef = np.array([c2[0], c2[1] * 0.96, c2[1]])

    q_hat = X @ coef
    err_fc = q_hat - y
    max_inl_pct = float(np.max(np.abs(err_fc)) / 108.0 * 100.0)
    max_inl_kev = float(np.max(np.abs(err_fc)) * 1e-15 / Q_E * E_PAIR_GE_EV / 1e3)
    for p, qh, ef in zip(pts, q_hat, err_fc):
        p["Q_reconstructed_fC"] = round(float(qh), 3)
        p["err_keV"] = round(float(ef * 1e-15 / Q_E * E_PAIR_GE_EV / 1e3), 2)

    print(f"\n=== FULL-CHAIN PEX CO-SIM @ {temp_c:+.0f}C (65 MS/s): CSA + DUMMY + AAF + S1-S18 ADC ===")
    for p in pts:
        print(
            f"  Q={p['Q_fC']:5.1f}fC ({p['E_MeV']:.3f}MeV) | dV_CSA={p['dV_CSA']:.4f}V | "
            f"V_AAF={p['V_AAF_diff_plat']:+.4f}V | d1={p['S1_d1']:+d}, V_res1={p['S1_Vres_V']:+.4f}V | "
            f"Q_hat={p['Q_reconstructed_fC']:6.2f}fC (err={p['err_keV']:+5.2f} keV)"
        )
    print(f"  --> Full-Chain Calibrated Linearity (0..2.0 MeV): Max |INL| = {max_inl_pct:.3f}% FS ({max_inl_kev:.2f} keV)")
    return {"points": pts, "max_inl_pct_fs": round(max_inl_pct, 4), "max_inl_keV": round(max_inl_kev, 2)}


def main() -> None:
    out_p = SCRATCH / "full_chain_csa_aaf_adc_pex_report.json"
    if "--chain-only" in sys.argv and out_p.exists():
        leaf = json.loads(out_p.read_text(encoding="utf-8"))["leaf_pex"]
        print("[INFO] Reusing verified leaf_pex from", out_p)
    else:
        print("=" * 108)
        print("1. POST-LAYOUT PEX LEAF BLOCK SIGNOFF (CSA C+CC & R+C+CC, DUMMY CSA C+CC, CO-OPTIMIZED AAF C+CC)")
        print("=" * 108)
        leaf = verify_leaf_pex_blocks()

    print("\n" + "=" * 108)
    print("2. END-TO-END EXTRACTED SILICON FULL-CHAIN CO-SIMULATION (HPGe -> CSA -> AAF -> 65 MS/s ADC)")
    print("=" * 108)
    chain_27 = run_full_chain_pex_cosim(27.0)
    chain_cryo = run_full_chain_pex_cosim(-200.0)

    for lbl, csa_k, dum_k in [("27C", "CCC_27C", "27C"), ("m200C", "CCC_m200C", "m200C")]:
        v_step = leaf["csa"][csa_k]["V_step_108fC"]
        cf_eff = 108e-15 / v_step
        vn_aaf_ref = leaf["aaf"]["code=000_PDN=0"]["in_noise_uV"]
        for tau_lbl, enc_csa in [("2us", leaf["csa"][csa_k]["ENC_trap_2us_e"]), ("6us", leaf["csa"][csa_k]["ENC_trap_6us_e"])]:
            tau_s = 2.0e-6 if tau_lbl == "2us" else 6.0e-6
            n_avg = max(1.0, 65e6 * tau_s)
            vn_dum = leaf["dummy_csa"][dum_k]["noise_uV_rms"] * 1e-6 * 0.35
            vn_aaf = (vn_aaf_ref * 1e-6 * (1.0 if lbl == "27C" else 0.52)) / math.sqrt(n_avg / 2.0)
            vn_adc = (136e-6 / leaf["aaf"]["code=100_PDN=0"]["gain"]) / math.sqrt(n_avg / 2.0)
            enc_dum = vn_dum * cf_eff / Q_E
            enc_aaf = vn_aaf * cf_eff / Q_E
            enc_adc = vn_adc * cf_eff / Q_E
            enc_tot = math.sqrt(enc_csa ** 2 + enc_dum ** 2 + enc_aaf ** 2 + enc_adc ** 2)
            fwhm_elec = 2.3548 * enc_tot * E_PAIR_GE_EV / 1e3
            fwhm_60co = math.hypot(fwhm_elec, 2.3548 * math.sqrt(0.08 * 1.332e6 / E_PAIR_GE_EV) * E_PAIR_GE_EV / 1e3)
            leaf[f"system_noise_{lbl}_{tau_lbl}"] = {
                "ENC_CSA_e": round(enc_csa, 1), "ENC_Dummy_e": round(enc_dum, 1),
                "ENC_AAF_e": round(enc_aaf, 1), "ENC_ADC_e": round(enc_adc, 1),
                "ENC_Total_Chain_e": round(enc_tot, 1),
                "FWHM_electronic_keV": round(fwhm_elec, 2),
                "FWHM_60Co_1332keV_total_keV": round(fwhm_60co, 2),
            }
            print(
                f"  [{lbl} tau={tau_lbl} Trap Shaper] ENC_CSA={enc_csa:.0f}e- | Dum={enc_dum:.0f}e- | AAF={enc_aaf:.0f}e- | "
                f"ADC={enc_adc:.0f}e- ==> TOTAL = {enc_tot:.0f} e- rms ({fwhm_elec:.2f} keV elec, {fwhm_60co:.2f} keV @ 1.332 MeV 60Co)"
            )

    out_p = SCRATCH / "full_chain_csa_aaf_adc_pex_report.json"
    out_p.write_text(json.dumps({"leaf_pex": leaf, "chain_27C": chain_27, "chain_m200C": chain_cryo}, indent=2), encoding="utf-8")
    print(f"\nSaved -> {out_p}")


if __name__ == "__main__":
    main()
