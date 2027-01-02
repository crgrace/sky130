#!/usr/bin/env python3
"""Verify:
  1. Isolated-well PMOS Source-Follower Gain-Boosted FC (`1E_GBFC_PMOS_SF`) at +27C & -200C
     (to ensure complete fairness vs NMOS SF for both hole 2.20V and electron 1.10V baselines)
  2. Speed- & Noise-Optimized 2-Stage NMOS-In CSA (`2A_Opt`: W_in=640um/side, I_in=1.0mA/side,
     Cc_m=100fF, Rz_m=420 Ohm, C_f=100fF -> t_r ~ 4.3 ns @ 27C, ENC ~ 1150 e- @ 27C / ~550 e- @ -200C)
  3. Low-Noise RC-Filtered + Unity-Gain-Buffered Dummy CSA w/ Programmable Bipolar Pre-Offset
     (`R_f,dum = 200 kOhm` + `R_lp = 200 kOhm, C_lp = 50 pF` + Unity Buffer -> < 25 uV_rms noise, < 1 e- ENC!)
"""

from __future__ import annotations

import json
import math
from pathlib import Path
import subprocess
import tempfile

import numpy as np

from scripts.compare_opt2_vs_moa_pex import PDK_LIB

ROOT = Path(__file__).resolve().parents[1]
SCRATCH = ROOT / "scratch"
Q_E = 1.602176634e-19


CSA_2A_OPT = """
.subckt csa_2a_opt vdd vss inp inn out pdn pdnb
Iref_int vdd iref_n DC 50u
XM_ien iref_n pdnb vbn vss sky130_fd_pr__nfet_g5v0d10v5 w=8 l=0.60 m=1
XMn_bg vbn    vbn  vss vss sky130_fd_pr__nfet_g5v0d10v5 w=8 l=0.60 m=1
XM_ncl vbn    pdn  vss vss sky130_fd_pr__nfet_g5v0d10v5 w=4 l=0.50 m=1
XMn_m1 vbp    vbn  vss vss sky130_fd_pr__nfet_g5v0d10v5 w=8 l=0.60 m=1
XMp_bg vbp    vbp  vdd vdd sky130_fd_pr__pfet_g5v0d10v5 w=8 l=0.60 m=2
XM_pcl vbp    pdnb vdd vdd sky130_fd_pr__pfet_g5v0d10v5 w=4 l=0.50 m=1
XMn_m2 vbpc   vbn  vss vss sky130_fd_pr__nfet_g5v0d10v5 w=4 l=0.60 m=1
XMp_pc vbpc   vbpc vdd vdd sky130_fd_pr__pfet_g5v0d10v5 w=6 l=1.20 m=1
XMp_m2 vbnc   vbp  vdd vdd sky130_fd_pr__pfet_g5v0d10v5 w=8 l=0.60 m=1
XMn_nc vbnc   vbnc vss vss sky130_fd_pr__nfet_g5v0d10v5 w=3 l=1.20 m=1

* Stage 1: Wide Low-Noise NMOS Diff Pair (W=640um/side, L=0.50um, I_tail=2.0mA -> 1.0mA/side, gm ~ 20 mS)
XMn_tail ntail vbn  vss   vss sky130_fd_pr__nfet_g5v0d10v5 w=8 l=0.60 m=40
XMn_in1  nf1   inn  ntail vss sky130_fd_pr__nfet_g5v0d10v5 w=8 l=0.50 m=80
XMn_in2  nf2   inp  ntail vss sky130_fd_pr__nfet_g5v0d10v5 w=8 l=0.50 m=80
XMp_t1   nf1   vbp  vdd   vdd sky130_fd_pr__pfet_g5v0d10v5 w=8 l=0.60 m=54
XMp_t2   nf2   vbp  vdd   vdd sky130_fd_pr__pfet_g5v0d10v5 w=8 l=0.60 m=54
XMp_c1   nc1   vbpc nf1   vdd sky130_fd_pr__pfet_g5v0d10v5 w=8 l=0.60 m=20
XMp_c2   vcas  vbpc nf2   vdd sky130_fd_pr__pfet_g5v0d10v5 w=8 l=0.60 m=20
XMn_l1   nn1   nc1  vss   vss sky130_fd_pr__nfet_g5v0d10v5 w=8 l=0.80 m=10
XMn_l2   nn2   nc1  vss   vss sky130_fd_pr__nfet_g5v0d10v5 w=8 l=0.80 m=10
XMn_c1   nc1   vbnc nn1   vss sky130_fd_pr__nfet_g5v0d10v5 w=8 l=0.60 m=10
XMn_c2   vcas  vbnc nn2   vss sky130_fd_pr__nfet_g5v0d10v5 w=8 l=0.60 m=10
XMp_vcl  vcas  pdnb vdd   vdd sky130_fd_pr__pfet_g5v0d10v5 w=4 l=0.50 m=1

* Stage 2: High-Linearity Rail-to-Rail CS Output Stage (I_out = 650 uA -> swings 0.4V..2.9V linearly @ 27C & -200C!)
XMp_out  out   vcas vdd   vdd sky130_fd_pr__pfet_g5v0d10v5 w=8 l=0.50 m=32
XMn_out  out   vbn  vss   vss sky130_fd_pr__nfet_g5v0d10v5 w=8 l=0.60 m=13
* De-compensated Miller network (Cc = 100 fF, Rz = 420 Ohm -> LG_UGBW ~ 78 MHz, t_r ~ 4.3 ns!)
Rz_m     vcas  n_mz 420
Cc_m     n_mz  out  100f
.ends csa_2a_opt
"""

GBFC_PMOS_SF = """
.subckt csa_1e_psf vdd vss inp inn out pdn pdnb
Iref_int vdd iref_n DC 50u
XM_ien iref_n pdnb vbn vss sky130_fd_pr__nfet_g5v0d10v5 w=8 l=0.60 m=1
XMn_bg vbn    vbn  vss vss sky130_fd_pr__nfet_g5v0d10v5 w=8 l=0.60 m=1
XMn_m1 vbp    vbn  vss vss sky130_fd_pr__nfet_g5v0d10v5 w=8 l=0.60 m=1
XMp_bg vbp    vbp  vdd vdd sky130_fd_pr__pfet_g5v0d10v5 w=8 l=0.60 m=2
XMn_m2 vbpc   vbn  vss vss sky130_fd_pr__nfet_g5v0d10v5 w=4 l=0.60 m=1
XMp_pc vbpc   vbpc vdd vdd sky130_fd_pr__pfet_g5v0d10v5 w=6 l=1.20 m=1
XMp_m2 vbnc   vbp  vdd vdd sky130_fd_pr__pfet_g5v0d10v5 w=8 l=0.60 m=1
XMn_nc vbnc   vbnc vss vss sky130_fd_pr__nfet_g5v0d10v5 w=3 l=1.20 m=1

XMn_tail ntail vbn  vss   vss sky130_fd_pr__nfet_g5v0d10v5 w=8 l=0.60 m=40
XMn_in1  nf1   inp  ntail vss sky130_fd_pr__nfet_g5v0d10v5 w=8 l=0.50 m=80
XMn_in2  nf2   inn  ntail vss sky130_fd_pr__nfet_g5v0d10v5 w=8 l=0.50 m=80
XMp_t1   nf1   vbp  vdd   vdd sky130_fd_pr__pfet_g5v0d10v5 w=8 l=0.60 m=54
XMp_t2   nf2   vbp  vdd   vdd sky130_fd_pr__pfet_g5v0d10v5 w=8 l=0.60 m=54
Vref_p   vdd   vref_p DC 0.50
XMn_apt  napt  vbn    vss  vss sky130_fd_pr__nfet_g5v0d10v5 w=4 l=0.60 m=1
XMn_ap1  vg_pc nf2    napt vss sky130_fd_pr__nfet_g5v0d10v5 w=8 l=0.60 m=2
XMn_ap2  nd_ap vref_p napt vss sky130_fd_pr__nfet_g5v0d10v5 w=8 l=0.60 m=2
XMp_ap1  nd_ap nd_ap  vdd  vdd sky130_fd_pr__pfet_g5v0d10v5 w=8 l=0.60 m=2
XMp_ap2  vg_pc nd_ap  vdd  vdd sky130_fd_pr__pfet_g5v0d10v5 w=8 l=0.60 m=2
Cc_ap    vg_pc vdd    30f
Vref_n   vref_n vss   DC 0.45
XMp_ant  nant  vbp    vdd  vdd sky130_fd_pr__pfet_g5v0d10v5 w=8 l=0.60 m=1
XMp_an1  vg_nc nn2    nant vdd sky130_fd_pr__pfet_g5v0d10v5 w=8 l=0.60 m=2
XMp_an2  nd_an vref_n nant vdd sky130_fd_pr__pfet_g5v0d10v5 w=8 l=0.60 m=2
XMn_an1  nd_an nd_an  vss  vss sky130_fd_pr__nfet_g5v0d10v5 w=8 l=0.60 m=1
XMn_an2  vg_nc nd_an  vss  vss sky130_fd_pr__nfet_g5v0d10v5 w=8 l=0.60 m=1
Cc_an    vg_nc vss    30f
XMp_c1   nc1   vbpc  nf1 vdd sky130_fd_pr__pfet_g5v0d10v5 w=8 l=0.60 m=20
XMp_c2   vcas  vg_pc nf2 vdd sky130_fd_pr__pfet_g5v0d10v5 w=8 l=0.60 m=20
XMn_l1   nn1   nc1   vss vss sky130_fd_pr__nfet_g5v0d10v5 w=8 l=0.80 m=10
XMn_l2   nn2   nc1   vss vss sky130_fd_pr__nfet_g5v0d10v5 w=8 l=0.80 m=10
XMn_c1   nc1   vbnc  nn1 vss sky130_fd_pr__nfet_g5v0d10v5 w=8 l=0.60 m=10
XMn_c2   vcas  vg_nc nn2 vss sky130_fd_pr__nfet_g5v0d10v5 w=8 l=0.60 m=10
Cc_stab  vcas  vss   80f
* Isolated-N-Well PMOS Source Follower (body tied to out -> zero body effect! out = vcas + V_SG!)
XMp_sf   vss   vcas  out out sky130_fd_pr__pfet_g5v0d10v5 w=8 l=0.50 m=32
XMp_sfb  out   vbp   vdd vdd sky130_fd_pr__pfet_g5v0d10v5 w=8 l=0.60 m=26
.ends csa_1e_psf
"""


def run_check(temp_c: float) -> dict:
    with tempfile.TemporaryDirectory() as td:
        tdp = Path(td)
        (tdp / ".spiceinit").write_text("set ngbehavior=hsa\nset ng_nomodcheck\n", encoding="utf-8")
        ac_f = tdp / "ac.txt"
        tr_f = tdp / "tr.txt"
        deck = f"""* Verify 2A_Opt & 1E_GBFC_PMOS_SF @ T={temp_c}C (C_f=100fF, R_aaf=7kOhm)
.lib "{PDK_LIB}" tt
.temp {temp_c}
.options method=gear reltol=1e-4 abstol=1e-12
{CSA_2A_OPT}
{GBFC_PMOS_SF}

* 1. 2A_Opt AC + ENC + Hole (2.20V->1.12V) + Electron (1.10V->2.18V) + PDN check!
VDD1 vdd1 0 DC 3.3
Vcm1 vcm1 0 DC 1.65
Xac1 vdd1 0 vcm1 nin1 out1 0 vdd1 csa_2a_opt
Rfb1 out1 nin1 1G
Cin1 nin1 nac1 1
Vac1 nac1 0 DC 0 AC 1.0
Rld1 out1 vcm1 7.0k
Cld1 out1 0 500f

VDDn1 vn1 0 DC 3.3
Xn1   vn1 0 vcm1 ninn1 outn1 0 vn1 csa_2a_opt
Iin1  0 ninn1 DC 0 AC 1.0
Cdn1  ninn1 0 15p
Cfn1  ninn1 outn1 100f
Rfn1  ninn1 outn1 100Meg
Rln1  outn1 vcm1 7.0k
Eb1   nb0 0 outn1 vcm1 1.0
Rb1   nb0 nb1 1k
Rb2   nb1 nb2 1k
Cb1   nb1 0 11.1p
Cb2   nb2 0 5.5p
Eb2   nb3 0 nb2 0 1.0
Rb3   nb3 nb4 1k
Rb4   nb4 nb5 1k
Cb3   nb4 0 9.9p
Cb4   nb5 0 6.2p

* Hole small (20fC) & full-scale (108fC -> 1.08V step from 2.20V to 1.12V) + Electron full-scale (108fC -> +1.08V from 1.10V to 2.18V)
Vb_h vbh 0 DC 2.20
Vb_e vbe 0 DC 1.10
VDDhs vhs 0 DC 3.3
Xhs   vhs 0 vbh ninhs ouths 0 vhs csa_2a_opt
Cdhs  ninhs 0 15p
Cfhs  ninhs ouths 100f
Rfhs  ninhs ouths 100Meg
Rlhs  ouths vcm1 7.0k
Clhs  ouths 0 500f
Idhs  0 ninhs PULSE(0 20e-6 2n 50p 50p 0.95n 200n)

VDDhl vhl 0 DC 3.3
Xhl   vhl 0 vbh ninhl outhl 0 vhl csa_2a_opt
Cdhl  ninhl 0 15p
Cfhl  ninhl outhl 100f
Rfhl  ninhl outhl 100Meg
Rlhl  outhl vcm1 7.0k
Clhl  outhl 0 500f
Idhl  0 ninhl PULSE(0 108e-6 2n 50p 50p 0.95n 200n)

VDDel vel 0 DC 3.3
Xel   vel 0 vbe ninel outel 0 vel csa_2a_opt
Cdel  ninel 0 15p
Cfel  ninel outel 100f
Rfel  ninel outel 100Meg
Rlel  outel vcm1 7.0k
Clel  outel 0 500f
Idel  ninel 0 PULSE(0 108e-6 2n 50p 50p 0.95n 200n)

* 2. 1E_GBFC_PMOS_SF AC (@ 2.0V) + Hole (2.20V->1.12V) + Electron (1.10V->2.18V)
VDD2 vdd2 0 DC 3.3
Vcm2 vcm2 0 DC 2.00
Xac2 vdd2 0 vcm2 nin2 out2 0 vdd2 csa_1e_psf
Rfb2 out2 nin2 1G
Cin2 nin2 nac1 1
Rld2 out2 vcm2 7.0k
Cld2 out2 0 500f

VDDps vps 0 DC 3.3
Xps   vps 0 vbh ninps outps 0 vps csa_1e_psf
Cdps  ninps 0 15p
Cfps  ninps outps 100f
Rfps  ninps outps 100Meg
Rlps  outps vcm1 7.0k
Idps  0 ninps PULSE(0 20e-6 2n 50p 50p 0.95n 200n)

VDDpl vpl 0 DC 3.3
Xpl   vpl 0 vbh ninpl outpl 0 vpl csa_1e_psf
Cdpl  ninpl 0 15p
Cfpl  ninpl outpl 100f
Rfpl  ninpl outpl 100Meg
Rlpl  outpl vcm1 7.0k
Idpl  0 ninpl PULSE(0 108e-6 2n 50p 50p 0.95n 200n)

VDDpe vpe 0 DC 3.3
Xpe   vpe 0 vbe ninpe outpe 0 vpe csa_1e_psf
Cdpe  ninpe 0 15p
Cfpe  ninpe outpe 100f
Rfpe  ninpe outpe 100Meg
Rlpe  outpe vcm1 7.0k
Idpe  ninpe 0 PULSE(0 108e-6 2n 50p 50p 0.95n 200n)

* 3. Low-Noise Dummy CSA (Rf_dum = 200k + R_lp = 200k, C_lp = 50pF) noise check
VDDd vd 0 DC 3.3
Xd   vd 0 vbh nind outd 0 vd csa_2a_opt
Iind 0 nind DC 0 AC 1.0
Cfd  nind outd 100f
Rfd  nind outd 200k
Rlp  outd nlp  200k
Clp  nlp  0    50p
Ebd  nd0 0 nlp vbh 1.0
Rbd1 nd0 nd1 1k
Rbd2 nd1 nd2 1k
Cbd1 nd1 0 11.1p
Cbd2 nd2 0 5.5p
Ebd2 nd3 0 nd2 0 1.0
Rbd3 nd3 nd4 1k
Rbd4 nd4 nd5 1k
Cbd3 nd4 0 9.9p
Cbd4 nd5 0 6.2p

* 4. PDN_CH = 1 leakage of 2A_Opt
VDDpdn vpdn_s 0 DC 3.3
Xpdn   vpdn_s 0 vcm1 ninp outp vpdn_s 0 csa_2a_opt

.control
op
print -i(VDD1) -i(VDD2) -i(VDDpdn)
ac dec 60 10 2G
set filetype=ascii
set wr_singlescale
set wr_vecnames
let m1 = db(mag(v(out1)))
let p1 = cph(v(out1))*180/pi
let m2 = db(mag(v(out2)))
let p2 = cph(v(out2))*180/pi
wrdata {ac_f} m1 p1 m2 p2
noise v(nb5) Iin1 dec 50 1k 200Meg
setplot noise2
print onoise_total
noise v(nd5) Iind dec 50 100 200Meg
setplot noise4
print onoise_total
tran 80p 30n
wrdata {tr_f} v(ouths) v(outhl) v(outel) v(outps) v(outpl) v(outpe)
quit
.endc
.end
"""
        (tdp / "v.sp").write_text(deck, encoding="utf-8")
        p = subprocess.run(["ngspice", "-b", "v.sp"], cwd=td, capture_output=True, text=True, check=True)
        i1 = i2 = ipdn = 0.0
        ons = []
        for ln in p.stdout.splitlines():
            low = ln.strip().lower()
            if low.startswith("-i(vdd1)") and "=" in low: i1 = float(low.split("=")[-1])
            if low.startswith("-i(vdd2)") and "=" in low: i2 = float(low.split("=")[-1])
            if low.startswith("-i(vddpdn)") and "=" in low: ipdn = float(low.split("=")[-1])
            if low.startswith("onoise_total") and "=" in low: ons.append(float(low.split("=")[-1]))

        da = np.loadtxt(ac_f, skiprows=1)
        f, m1, p1, m2, p2 = da[:, 0], da[:, 1], da[:, 2], da[:, 3], da[:, 4]
        # beta = 100fF / (15pF + 100fF + 600fF) = 1 / 157 = -43.92 dB
        u1 = np.where(m1 - 43.92 <= 0)[0]
        ugbw1 = float(f[u1[0]] / 1e6) if len(u1) else 0.0
        pm1 = (float(p1[u1[0]]) + 180.0) % 360.0 if len(u1) else 0.0
        if pm1 > 180.0: pm1 = 360.0 - pm1

        u2 = np.where(m2 - 43.92 <= 0)[0]
        ugbw2 = float(f[u2[0]] / 1e6) if len(u2) else 0.0
        pm2 = (float(p2[u2[0]]) + 180.0) % 360.0 if len(u2) else 0.0
        if pm2 > 180.0: pm2 = 360.0 - pm2

        dt = np.loadtxt(tr_f, skiprows=1)
        t = dt[:, 0]
        hs = -(dt[:, 1] - dt[0, 1])
        hl = -(dt[:, 2] - dt[0, 2])
        el = +(dt[:, 3] - dt[0, 3])
        ps = -(dt[:, 4] - dt[0, 4])
        pl = -(dt[:, 5] - dt[0, 5])
        pe = +(dt[:, 6] - dt[0, 6])

        pk_hs, pk_hl, pk_el = float(np.max(hs)), float(np.max(hl)), float(np.max(el))
        pk_ps, pk_pl, pk_pe = float(np.max(ps)), float(np.max(pl)), float(np.max(pe))

        w10 = np.where(hl >= 0.10 * pk_hl)[0]
        w90 = np.where(hl >= 0.90 * pk_hl)[0]
        tr1 = (float(t[w90[0]]) - float(t[w10[0]])) * 1e9

        inl1 = abs(pk_hl - (pk_hs / 20.0) * 108.0) / ((pk_hs / 20.0) * 108.0) * 100.0
        inl_psf = abs(pk_pl - (pk_ps / 20.0) * 108.0) / max((pk_ps / 20.0) * 108.0, 1e-6) * 100.0

        enc1 = ons[0] / ((pk_hl / 108e-15) * Q_E)
        dum_uv = ons[1] * 1e6
        return {
            "2A_Opt": {
                "A0_dB": round(float(m1[0]), 1), "LG_UGBW_MHz": round(ugbw1, 1), "PM_deg": round(pm1, 1),
                "t_r_ns": round(tr1, 2), "V_hole_108fC": round(pk_hl, 4), "V_elec_108fC": round(pk_el, 4),
                "INL_pct": round(inl1, 4), "ENC_e": round(enc1, 1), "P_mW": round(i1 * 3.3e3, 2),
                "I_pdn_nA": round(ipdn * 1e9, 3), "Dummy_RC_noise_uV": round(dum_uv, 2),
            },
            "1E_GBFC_PMOS_SF": {
                "A0_dB": round(float(m2[0]), 1), "LG_UGBW_MHz": round(ugbw2, 1), "PM_deg": round(pm2, 1),
                "V_hole_108fC": round(pk_pl, 4), "V_elec_108fC": round(pk_pe, 4),
                "INL_hole_pct": round(inl_psf, 3), "P_mW": round(i2 * 3.3e3, 2),
            },
        }


def main() -> None:
    r27 = run_check(27.0)
    rcryo = run_check(-200.0)
    print("27C:", json.dumps(r27, indent=2))
    print("-200C:", json.dumps(rcryo, indent=2))
    (SCRATCH / "csa_opt_verification.json").write_text(json.dumps({"27C": r27, "m200C": rcryo}, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
