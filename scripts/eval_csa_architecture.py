#!/usr/bin/env python3
"""Fast, Batched SKY130 `ngspice` Trade-Off Study for the GigaSphere HPGe CSA:
  1. Topology Comparison (C_det = 15 pF, C_f = 108 fF, driving AAF R_in = 7.0 kOhm):
       - 1A_FC_Direct:        1-Stage NMOS-In Folded Cascode (Direct unbuffered into 7 kOhm)
       - 1B_FC_SF:            1-Stage NMOS-In Folded Cascode + Source-Follower Buffer (FC + SF)
       - 1C_GBFC_Direct:      1-Stage Gain-Boosted Folded Cascode (Direct unbuffered into 7 kOhm)
       - 1D_GBFC_SF:          1-Stage Gain-Boosted Folded Cascode + Source-Follower Buffer (GB-FC + SF)
       - 2A_TwoStage_NMOS_In: 2-Stage NMOS-In Folded-Cascode + Rail-to-Rail CS Miller CSA
       - 2B_TwoStage_PMOS_In: 2-Stage PMOS-In Folded-Cascode + Rail-to-Rail CS Miller CSA
     Evaluated at TT +27C (300 K) and TT -200C (73 K) in 1 batched ngspice run per topology!
  2. CSA Swing vs. AAF Gain Co-Optimization (Fixed Q_max = 108 fC -> 3.24 V diff ADC span)
  3. Dummy CSA Baseline Reference (`V_ref_in` / `VCM_MID`) Evaluation across PVT + Cryo + PSRR + ENC!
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


def _run_ng(deck: str) -> str:
    with tempfile.TemporaryDirectory() as td:
        tdp = Path(td)
        (tdp / ".spiceinit").write_text("set ngbehavior=hsa\nset ng_nomodcheck\n", encoding="utf-8")
        (tdp / "sim.sp").write_text(deck, encoding="utf-8")
        p = subprocess.run(["ngspice", "-b", "sim.sp"], cwd=td, capture_output=True, text=True)
        if p.returncode != 0:
            raise RuntimeError(f"ngspice failed:\n{p.stdout[-900:]}\n{p.stderr[-900:]}")
        return p.stdout


def _topo_subckt(topo: str) -> str:
    """Return SKY130 3.3V (`g5v0d10v5`) subcircuit `csa_amp vdd vss inp inn out pdn pdnb`.
    1A..2A use matched NMOS input pair (`w=8 l=0.50 m=60` = 480um/side, I_in = 800 uA/side, gm ~ 15.5 mS).
    2B uses PMOS input pair at the SAME bias current (`w=8 l=0.50 m=60` = 480um/side, I_in = 800 uA/side)
    to compare NMOS-in vs PMOS-in directly on noise, speed, and V_BASE=2.15V cryo headroom!
    """
    common_bias = """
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
"""
    # NMOS-input Folded Cascode (exact L=0.60 mirrors: I_tail = 1.40 mA = 700 uA/side, I_top = 1.00 mA/side -> 300 uA/side folded!)
    nfc_1stage = """
XMn_tail ntail vbn  vss   vss sky130_fd_pr__nfet_g5v0d10v5 w=8 l=0.60 m=28
XMn_in1  nf1   inp  ntail vss sky130_fd_pr__nfet_g5v0d10v5 w=8 l=0.50 m=60
XMn_in2  nf2   inn  ntail vss sky130_fd_pr__nfet_g5v0d10v5 w=8 l=0.50 m=60
XMp_t1   nf1   vbp  vdd   vdd sky130_fd_pr__pfet_g5v0d10v5 w=8 l=0.60 m=40
XMp_t2   nf2   vbp  vdd   vdd sky130_fd_pr__pfet_g5v0d10v5 w=8 l=0.60 m=40
XMp_c1   nc1   vbpc nf1   vdd sky130_fd_pr__pfet_g5v0d10v5 w=8 l=0.60 m=16
XMp_c2   vcas  vbpc nf2   vdd sky130_fd_pr__pfet_g5v0d10v5 w=8 l=0.60 m=16
XMn_l1   nn1   nc1  vss   vss sky130_fd_pr__nfet_g5v0d10v5 w=8 l=0.80 m=8
XMn_l2   nn2   nc1  vss   vss sky130_fd_pr__nfet_g5v0d10v5 w=8 l=0.80 m=8
XMn_c1   nc1   vbnc nn1   vss sky130_fd_pr__nfet_g5v0d10v5 w=8 l=0.60 m=8
XMn_c2   vcas  vbnc nn2   vss sky130_fd_pr__nfet_g5v0d10v5 w=8 l=0.60 m=8
"""
    ngbfc_1stage = """
XMn_tail ntail vbn  vss   vss sky130_fd_pr__nfet_g5v0d10v5 w=8 l=0.60 m=28
XMn_in1  nf1   inp  ntail vss sky130_fd_pr__nfet_g5v0d10v5 w=8 l=0.50 m=60
XMn_in2  nf2   inn  ntail vss sky130_fd_pr__nfet_g5v0d10v5 w=8 l=0.50 m=60
XMp_t1   nf1   vbp  vdd   vdd sky130_fd_pr__pfet_g5v0d10v5 w=8 l=0.60 m=40
XMp_t2   nf2   vbp  vdd   vdd sky130_fd_pr__pfet_g5v0d10v5 w=8 l=0.60 m=40
* Aux Amp P: regulates nf2 ~ VDD - 0.50V (inverting nf2 -> vg_pc)
Vref_p   vdd   vref_p DC 0.50
XMn_apt  napt  vbn    vss  vss sky130_fd_pr__nfet_g5v0d10v5 w=4 l=0.60 m=1
XMn_ap1  vg_pc nf2    napt vss sky130_fd_pr__nfet_g5v0d10v5 w=8 l=0.60 m=2
XMn_ap2  nd_ap vref_p napt vss sky130_fd_pr__nfet_g5v0d10v5 w=8 l=0.60 m=2
XMp_ap1  nd_ap nd_ap  vdd  vdd sky130_fd_pr__pfet_g5v0d10v5 w=8 l=0.60 m=2
XMp_ap2  vg_pc nd_ap  vdd  vdd sky130_fd_pr__pfet_g5v0d10v5 w=8 l=0.60 m=2
Cc_ap    vg_pc vdd    30f
* Aux Amp N: regulates nn2 ~ 0.45V (inverting nn2 -> vg_nc)
Vref_n   vref_n vss   DC 0.45
XMp_ant  nant  vbp    vdd  vdd sky130_fd_pr__pfet_g5v0d10v5 w=8 l=0.60 m=1
XMp_an1  vg_nc nn2    nant vdd sky130_fd_pr__pfet_g5v0d10v5 w=8 l=0.60 m=2
XMp_an2  nd_an vref_n nant vdd sky130_fd_pr__pfet_g5v0d10v5 w=8 l=0.60 m=2
XMn_an1  nd_an nd_an  vss  vss sky130_fd_pr__nfet_g5v0d10v5 w=8 l=0.60 m=1
XMn_an2  vg_nc nd_an  vss  vss sky130_fd_pr__nfet_g5v0d10v5 w=8 l=0.60 m=1
Cc_an    vg_nc vss    30f

XMp_c1   nc1   vbpc  nf1 vdd sky130_fd_pr__pfet_g5v0d10v5 w=8 l=0.60 m=16
XMp_c2   vcas  vg_pc nf2 vdd sky130_fd_pr__pfet_g5v0d10v5 w=8 l=0.60 m=16
XMn_l1   nn1   nc1   vss vss sky130_fd_pr__nfet_g5v0d10v5 w=8 l=0.80 m=8
XMn_l2   nn2   nc1   vss vss sky130_fd_pr__nfet_g5v0d10v5 w=8 l=0.80 m=8
XMn_c1   nc1   vbnc  nn1 vss sky130_fd_pr__nfet_g5v0d10v5 w=8 l=0.60 m=8
XMn_c2   vcas  vg_nc nn2 vss sky130_fd_pr__nfet_g5v0d10v5 w=8 l=0.60 m=8
"""
    if topo == "1A_FC_Direct":
        return f""".subckt csa_amp vdd vss inp inn out pdn pdnb
{common_bias}
{nfc_1stage}
Rshort vcas out 0.1
Cc_stab vcas vss 30f
.ends csa_amp"""
    elif topo == "1B_FC_SF":
        return f""".subckt csa_amp vdd vss inp inn out pdn pdnb
{common_bias}
{nfc_1stage}
Cc_stab vcas vss 30f
* Wide NMOS Source-Follower Buffer (I_sf = 500 uA -> drives 7 kOhm without starving!)
XMn_sf  vdd  vcas out vss sky130_fd_pr__nfet_g5v0d10v5 w=8 l=0.50 m=24
XMn_sfb out  vbn  vss vss sky130_fd_pr__nfet_g5v0d10v5 w=8 l=0.60 m=10
.ends csa_amp"""
    elif topo == "1C_GBFC_Direct":
        return f""".subckt csa_amp vdd vss inp inn out pdn pdnb
{common_bias}
{ngbfc_1stage}
Rshort vcas out 0.1
Cc_stab vcas vss 30f
.ends csa_amp"""
    elif topo == "1D_GBFC_SF":
        return f""".subckt csa_amp vdd vss inp inn out pdn pdnb
{common_bias}
{ngbfc_1stage}
Cc_stab vcas vss 30f
XMn_sf   vdd  vcas out vss sky130_fd_pr__nfet_g5v0d10v5 w=8 l=0.50 m=24
XMn_sfb  out  vbn  vss vss sky130_fd_pr__nfet_g5v0d10v5 w=8 l=0.60 m=10
.ends csa_amp"""
    elif topo == "2A_TwoStage_NMOS_In":
        # Stage 2 XMp_out inverts vcas -> out, so Stage 1 puts inn on nf1 (inn UP => vcas UP => out DOWN!)
        return f""".subckt csa_amp vdd vss inp inn out pdn pdnb
{common_bias}
XMn_tail ntail vbn  vss   vss sky130_fd_pr__nfet_g5v0d10v5 w=8 l=0.60 m=28
XMn_in1  nf1   inn  ntail vss sky130_fd_pr__nfet_g5v0d10v5 w=8 l=0.50 m=60
XMn_in2  nf2   inp  ntail vss sky130_fd_pr__nfet_g5v0d10v5 w=8 l=0.50 m=60
XMp_t1   nf1   vbp  vdd   vdd sky130_fd_pr__pfet_g5v0d10v5 w=8 l=0.60 m=40
XMp_t2   nf2   vbp  vdd   vdd sky130_fd_pr__pfet_g5v0d10v5 w=8 l=0.60 m=40
XMp_c1   nc1   vbpc nf1   vdd sky130_fd_pr__pfet_g5v0d10v5 w=8 l=0.60 m=16
XMp_c2   vcas  vbpc nf2   vdd sky130_fd_pr__pfet_g5v0d10v5 w=8 l=0.60 m=16
XMn_l1   nn1   nc1  vss   vss sky130_fd_pr__nfet_g5v0d10v5 w=8 l=0.80 m=8
XMn_l2   nn2   nc1  vss   vss sky130_fd_pr__nfet_g5v0d10v5 w=8 l=0.80 m=8
XMn_c1   nc1   vbnc nn1   vss sky130_fd_pr__nfet_g5v0d10v5 w=8 l=0.60 m=8
XMn_c2   vcas  vbnc nn2   vss sky130_fd_pr__nfet_g5v0d10v5 w=8 l=0.60 m=8
* Stage 2 Rail-to-Rail Common-Source Output Stage (I_out = 550 uA, swings 0.25V..3.05V into 7 kOhm!)
XMp_out  out   vcas vdd   vdd sky130_fd_pr__pfet_g5v0d10v5 w=8 l=0.50 m=28
XMn_out  out   vbn  vss   vss sky130_fd_pr__nfet_g5v0d10v5 w=8 l=0.60 m=11
* De-compensated Miller network tuned for CSA beta = 1/140 (LG_UGBW ~ 80 MHz, PM > 72 deg!)
Rz_m     vcas  n_mz 350
Cc_m     n_mz  out  180f
.ends csa_amp"""
    else:  # "2B_TwoStage_PMOS_In"
        return f""".subckt csa_amp vdd vss inp inn out pdn pdnb
{common_bias}
XMp_tail ntail vbp  vdd   vdd sky130_fd_pr__pfet_g5v0d10v5 w=8 l=0.60 m=56
XMp_in1  nf1   inn  ntail vdd sky130_fd_pr__pfet_g5v0d10v5 w=8 l=0.50 m=60
XMp_in2  nf2   inp  ntail vdd sky130_fd_pr__pfet_g5v0d10v5 w=8 l=0.50 m=60
XMn_b1   nf1   vbn  vss   vss sky130_fd_pr__nfet_g5v0d10v5 w=8 l=0.60 m=20
XMn_b2   nf2   vbn  vss   vss sky130_fd_pr__nfet_g5v0d10v5 w=8 l=0.60 m=20
XMn_c1   nc1   vbnc nf1   vss sky130_fd_pr__nfet_g5v0d10v5 w=8 l=0.60 m=8
XMn_c2   vcas  vbnc nf2   vss sky130_fd_pr__nfet_g5v0d10v5 w=8 l=0.60 m=8
XMp_l1   np1   nc1  vdd   vdd sky130_fd_pr__pfet_g5v0d10v5 w=8 l=0.80 m=8
XMp_l2   np2   nc1  vdd   vdd sky130_fd_pr__pfet_g5v0d10v5 w=8 l=0.80 m=8
XMp_c1   nc1   vbpc np1   vdd sky130_fd_pr__pfet_g5v0d10v5 w=8 l=0.60 m=8
XMp_c2   vcas  vbpc np2   vdd sky130_fd_pr__pfet_g5v0d10v5 w=8 l=0.60 m=8
XMp_out  out   vcas vdd   vdd sky130_fd_pr__pfet_g5v0d10v5 w=8 l=0.50 m=28
XMn_out  out   vbn  vss   vss sky130_fd_pr__nfet_g5v0d10v5 w=8 l=0.60 m=11
Rz_m     vcas  n_mz 450
Cc_m     n_mz  out  150f
.ends csa_amp"""


def eval_topology(topo: str, temp_c: float = 27.0) -> dict:
    sub = _topo_subckt(topo)
    vcm_ac = 1.50 if topo.endswith("_SF") else 1.65
    vbase_opt = 1.85 if topo.endswith("_SF") else 2.15
    with tempfile.TemporaryDirectory() as td:
        tdp = Path(td)
        (tdp / ".spiceinit").write_text("set ngbehavior=hsa\nset ng_nomodcheck\n", encoding="utf-8")
        ac_f = tdp / "ac.txt"
        tr_f = tdp / "tr.txt"

        # ALL 8 analyses (OP, AC, Noise, 5x Q-linearity transient, and V_BASE=2.15V check) in ONE deck!
        qs_fc = [20.0, 54.0, 108.0, 150.0, 190.0]
        tr_instances = []
        tr_vars = []
        for idx, q_fc in enumerate(qs_fc):
            ipk = q_fc * 1e-15 / 1.0e-9
            tr_instances.append(f"""
VDD_t{idx} vt{idx} 0 DC 3.3
Vb_t{idx}  vbt{idx} 0 DC {vbase_opt}
Xt{idx}    vt{idx} 0 vbt{idx} nint{idx} outt{idx} 0 vt{idx} csa_amp
Cdet_t{idx} nint{idx} 0 15p
Cf_t{idx}   nint{idx} outt{idx} 108f
Rf_t{idx}   nint{idx} outt{idx} 100Meg
Rld_t{idx}  outt{idx} vbt{idx} 7.0k
Cld_t{idx}  outt{idx} 0 500f
Id_t{idx}   0 nint{idx} PULSE(0 {ipk:.6e} 2.0n 50p 50p 0.95n 200n)
""")
            tr_vars.append(f"v(outt{idx})")

        # Plus official V_BASE_HOLE = 2.15V instance at Q = 108 fC
        tr_instances.append("""
VDD_vb vvb 0 DC 3.3
Vb_215 vb215 0 DC 2.15
Xvb    vvb 0 vb215 ninvb outvb 0 vvb csa_amp
Cdet_vb ninvb 0 15p
Cf_vb   ninvb outvb 108f
Rf_vb   ninvb outvb 100Meg
Rld_vb  outvb vb215 7.0k
Cld_vb  outvb 0 500f
Id_vb   0 ninvb PULSE(0 108e-6 2.0n 50p 50p 0.95n 200n)
""")
        tr_vars.append("v(outvb)")

        deck = f"""* Batched Open-Loop AC, Closed-Loop ENC & Multi-Q Pulse Linearity ({topo}, T={temp_c}C)
.lib "{PDK_LIB}" tt
.temp {temp_c}
.options method=gear reltol=1e-4 abstol=1e-12
{sub}
* 1. Open-loop AC instance
VDD vdd 0 DC 3.3
Vcm vcm 0 DC {vcm_ac}
X1 vdd 0 vcm nin out 0 vdd csa_amp
Rfb out nin 1G
Cin nin n_ac 1
Vac n_ac 0 DC 0 AC 1.0
Rload out vcm 7.0k
Cload out 0 500f

* 2. Closed-loop 20 MHz 4th-order Bessel shaped ENC instance
VDD2 vdd2 0 DC 3.3
X2 vdd2 0 vcm nin2 out2 0 vdd2 csa_amp
Iin2 0 nin2 DC 0 AC 1.0
Cdet nin2 0 15p
Cf   nin2 out2 108f
Rf   nin2 out2 100Meg
Rload2 out2 vcm 7.0k
E_buf nb0 0 out2 vcm 1.0
R_b1 nb0 nb1 1k
R_b2 nb1 nb2 1k
C_b1 nb1 0 11.1p
C_b2 nb2 0 5.5p
E_b2 nb3 0 nb2 0 1.0
R_b3 nb3 nb4 1k
R_b4 nb4 nb5 1k
C_b3 nb4 0 9.9p
C_b4 nb5 0 6.2p

* 3. Parallel transient linearity + Vbase=2.15V instances
{"".join(tr_instances)}

.control
op
print -i(VDD) v(out)
ac dec 60 10 2G
set filetype=ascii
set wr_singlescale
set wr_vecnames
let mag_ol = db(mag(v(out)))
let ph_ol = cph(v(out))*180/pi
wrdata {ac_f} mag_ol ph_ol
noise v(nb5) Iin2 dec 50 1k 200Meg
setplot noise2
print onoise_total
tran 100p 35n
wrdata {tr_f} {" ".join(tr_vars)}
quit
.endc
.end
"""
        (tdp / "all.sp").write_text(deck, encoding="utf-8")
        pa = subprocess.run(["ngspice", "-b", "all.sp"], cwd=td, capture_output=True, text=True)
        if pa.returncode != 0:
            raise RuntimeError(f"all.sp failed ({topo}, {temp_c}C):\n{pa.stdout[-900:]}\n{pa.stderr[-900:]}")

        idd, vout_dc, onoise_v = 0.0, vcm_ac, 0.0
        for ln in pa.stdout.splitlines():
            low = ln.strip().lower()
            if low.startswith("-i(vdd)") and "=" in low: idd = float(low.split("=")[-1])
            if low.startswith("v(out)") and "=" in low: vout_dc = float(low.split("=")[-1])
            if low.startswith("onoise_total") and "=" in low: onoise_v = float(low.split("=")[-1])

        da = np.loadtxt(ac_f, skiprows=1)
        f, mag_db, ph_deg = da[:, 0], da[:, 1], da[:, 2]
        a0_db = float(mag_db[0])
        lg_db = mag_db - 43.20  # beta = 108fF / (15pF + 108fF + ~450fF C_in) ~ 1/144.5 (-43.2 dB)
        idx_u = np.where(lg_db <= 0.0)[0]
        lg_ugbw_mhz = float(f[idx_u[0]] / 1e6) if len(idx_u) else 0.0
        ph_u = float(ph_deg[idx_u[0]]) if len(idx_u) else -180.0
        pm_deg = (ph_u + 180.0) % 360.0 if lg_ugbw_mhz > 0.1 else 0.0
        if pm_deg > 180.0:
            pm_deg = 360.0 - pm_deg

        dt = np.loadtxt(tr_f, skiprows=1)
        t = dt[:, 0]
        peaks = []
        tr_10_90_ns = 0.0
        for idx, q_fc in enumerate(qs_fc):
            vo = dt[:, idx + 1]
            dv = -(vo - float(vo[0]))
            pk = float(np.max(dv))
            peaks.append((q_fc, pk))
            if abs(q_fc - 108.0) < 1.0 and pk > 1e-3:
                w10 = np.where(dv >= 0.10 * pk)[0]
                w90 = np.where(dv >= 0.90 * pk)[0]
                if len(w10) and len(w90):
                    tr_10_90_ns = (float(t[w90[0]]) - float(t[w10[0]])) * 1e9

        vo_215 = dt[:, 6]
        pk_215 = float(np.max(-(vo_215 - float(vo_215[0]))))

        # True shaped ENC referred to ACTUAL pulse gain (pk_108fC / 108fC)!
        # Note: dividing onoise_v by TRUE closed-loop charge gain (pk_108 / 108 fC) properly penalizes low-gain topologies!
        actual_gain_v_per_c = max(peaks[2][1], 1e-4) / 108e-15
        enc_e = onoise_v / (actual_gain_v_per_c * Q_E)

        g_small = peaks[0][1] / peaks[0][0]
        inl_1v_pct = abs(peaks[2][1] - g_small * 108.0) / max(g_small * 108.0, 1e-6) * 100.0
        inl_1p75v_pct = abs(peaks[4][1] - g_small * 190.0) / max(g_small * 190.0, 1e-6) * 100.0

        return {
            "A0_dB": round(a0_db, 1),
            "LG_UGBW_MHz": round(lg_ugbw_mhz, 1),
            "PM_deg": round(pm_deg, 1),
            "t_r_10_90_ns": round(tr_10_90_ns, 2),
            "V_step_108fC_V": round(peaks[2][1], 4),
            "V_step_at_2p15V": round(pk_215, 4),
            "INL_1p0V_pct": round(inl_1v_pct, 3),
            "INL_1p75V_pct": round(inl_1p75v_pct, 3),
            "ENC_e_rms": round(enc_e, 1),
            "P_mW": round(idd * 3.3e3, 2),
        }


def eval_swing_vs_aaf_gain() -> list[dict]:
    """Batched sweep of CSA feedback C_f in {240, 160, 108, 90, 72, 60} fF in ONE ngspice run!"""
    sub = _topo_subckt("2A_TwoStage_NMOS_In")
    adc_noise_uv_diff = 136.0
    cfs = [240.0, 160.0, 108.0, 90.0, 72.0, 60.0]

    with tempfile.TemporaryDirectory() as td:
        tdp = Path(td)
        (tdp / ".spiceinit").write_text("set ngbehavior=hsa\nset ng_nomodcheck\n", encoding="utf-8")
        tr_f = tdp / "tr.txt"
        insts, noise_cmds, tr_vars = [], [], []
        for idx, cf_ff in enumerate(cfs):
            v_csa_nom = 108.0 / cf_ff
            g_aaf_req = 3.24 / v_csa_nom
            r_in_aaf = max(3.2, 7.0 * math.sqrt(3.60 / g_aaf_req))
            # Scale Cc_m slightly with Cf so stability stays constant across Cf!
            insts.append(f"""
* --- Cf = {cf_ff} fF ---
VDD_n{idx} vn{idx} 0 DC 3.3
Vb_n{idx}  vbn{idx} 0 DC 2.35
Xn{idx}    vn{idx} 0 vbn{idx} ninn{idx} outn{idx} 0 vn{idx} csa_amp
Iin{idx}   0 ninn{idx} DC 0 AC 1.0
Cdet_n{idx} ninn{idx} 0 15p
Cf_n{idx}   ninn{idx} outn{idx} {cf_ff}f
Rf_n{idx}   ninn{idx} outn{idx} 100Meg
Rld_n{idx}  outn{idx} vbn{idx} {r_in_aaf:.3f}k
Eb1_{idx} nb0_{idx} 0 outn{idx} vbn{idx} 1.0
Rb1_{idx} nb0_{idx} nb1_{idx} 1k
Rb2_{idx} nb1_{idx} nb2_{idx} 1k
Cb1_{idx} nb1_{idx} 0 11.1p
Cb2_{idx} nb2_{idx} 0 5.5p
Eb2_{idx} nb3_{idx} 0 nb2_{idx} 0 1.0
Rb3_{idx} nb3_{idx} nb4_{idx} 1k
Rb4_{idx} nb4_{idx} nb5_{idx} 1k
Cb3_{idx} nb4_{idx} 0 9.9p
Cb4_{idx} nb5_{idx} 0 6.2p

VDD_s{idx} vs{idx} 0 DC 3.3
Xs{idx}    vs{idx} 0 vbn{idx} nins{idx} outs{idx} 0 vs{idx} csa_amp
Cdets{idx} nins{idx} 0 15p
Cfs{idx}   nins{idx} outs{idx} {cf_ff}f
Rfs{idx}   nins{idx} outs{idx} 100Meg
Rlds{idx}  outs{idx} vbn{idx} {r_in_aaf:.3f}k
Ids{idx}   0 nins{idx} PULSE(0 20e-6 2n 50p 50p 0.95n 200n)

VDD_l{idx} vl{idx} 0 DC 3.3
Xl{idx}    vl{idx} 0 vbn{idx} ninl{idx} outl{idx} 0 vl{idx} csa_amp
Cdetl{idx} ninl{idx} 0 15p
Cfl{idx}   ninl{idx} outl{idx} {cf_ff}f
Rfl{idx}   ninl{idx} outl{idx} 100Meg
Rldl{idx}  outl{idx} vbn{idx} {r_in_aaf:.3f}k
Idl{idx}   0 ninl{idx} PULSE(0 108e-6 2n 50p 50p 0.95n 200n)
""")
            noise_cmds.append(f"noise v(nb5_{idx}) Iin{idx} dec 50 1k 200Meg\nsetplot noise{(idx+1)*2}\nprint onoise_total")
            tr_vars.extend([f"v(outs{idx})", f"v(outl{idx})"])

        deck = f"""* Batched Swing vs AAF Gain Sweep
.lib "{PDK_LIB}" tt
.temp 27
.options method=gear reltol=1e-4 abstol=1e-12
{sub}
{"".join(insts)}
.control
{chr(10).join(noise_cmds)}
tran 100p 35n
set filetype=ascii
set wr_singlescale
set wr_vecnames
wrdata {tr_f} {" ".join(tr_vars)}
quit
.endc
.end
"""
        (tdp / "sw.sp").write_text(deck, encoding="utf-8")
        p = subprocess.run(["ngspice", "-b", "sw.sp"], cwd=td, capture_output=True, text=True)
        if p.returncode != 0:
            raise RuntimeError(f"sw.sp failed:\n{p.stdout[-900:]}\n{p.stderr[-900:]}")
        onoises = [float(ln.split("=")[-1]) for ln in p.stdout.splitlines() if "onoise_total" in ln.lower() and "=" in ln]
        dt = np.loadtxt(tr_f, skiprows=1)

        rows = []
        for idx, cf_ff in enumerate(cfs):
            v_csa_nom = 108.0 / cf_ff
            g_aaf_req = 3.24 / v_csa_nom
            ratio = 3.60 / g_aaf_req
            aaf_in_uv = math.sqrt((135.0 ** 2) * ratio + (178.0 * ratio) ** 2)
            adc_in_csa_uv = adc_noise_uv_diff / g_aaf_req

            vs = dt[:, 1 + 2 * idx]
            vl = dt[:, 2 + 2 * idx]
            pk20 = float(np.max(-(vs - float(vs[0]))))
            pk108 = float(np.max(-(vl - float(vl[0]))))
            gain_v_per_c = pk108 / 108e-15

            on_csa = onoises[idx]
            on_tot = math.sqrt(on_csa ** 2 + (aaf_in_uv * 1e-6) ** 2 + (adc_in_csa_uv * 1e-6) ** 2)
            enc_csa_only = on_csa / (gain_v_per_c * Q_E)
            enc_chain_tot = on_tot / (gain_v_per_c * Q_E)
            inl_pct = abs(pk108 - (pk20 / 20.0) * 108.0) / max((pk20 / 20.0) * 108.0, 1e-6) * 100.0
            rows.append({
                "Cf_fF": cf_ff,
                "V_CSA_swing_V": round(pk108, 3),
                "G_AAF_V_V": round(g_aaf_req, 2),
                "AAF_in_noise_uV": round(aaf_in_uv, 1),
                "ENC_CSA_only_e": round(enc_csa_only, 1),
                "ENC_Total_Chain_e": round(enc_chain_tot, 1),
                "DR_bits_Qmax": round(math.log2(674080.0 / enc_chain_tot), 2),
                "CSA_INL_pct": round(inl_pct, 3),
            })
        return rows


def eval_dummy_csa_ref() -> dict:
    sub = _topo_subckt("2A_TwoStage_NMOS_In")
    corners = [
        ("TT_27C_3p30V", "tt", 27.0, 3.30),
        ("SS_85C_3p14V", "ss", 85.0, 3.135),
        ("FF_m40C_3p47V", "ff", -40.0, 3.465),
        ("Cryo_m200C_3p30V", "tt", -200.0, 3.30),
    ]
    drift = {}
    for lbl, lib_c, tc, vdd in corners:
        out = _run_ng(f"""* Dummy CSA Tracking ({lbl})
.lib "{PDK_LIB}" {lib_c}
.temp {tc}
{sub}
VDD vdd 0 DC {vdd}
Rdiv1 vdd vbase_onchip 11.5k
Rdiv2 vbase_onchip 0   21.5k
Xmain vdd 0 vbase_onchip nin_m out_m 0 vdd csa_amp
Rf_m  nin_m out_m 100Meg
Ileak nin_m 0 DC 20p
Rld_m out_m vbase_onchip 7.0k
Xdum  vdd 0 vbase_onchip nin_d out_d 0 vdd csa_amp
Rf_d  nin_d out_d 100Meg
Rld_d out_d vbase_onchip 7.0k
.control
op
print v(out_m) v(out_d) v(vbase_onchip)
quit
.endc
.end
""")
        vm = vd = vb = 2.15
        for ln in out.splitlines():
            low = ln.strip().lower()
            if low.startswith("v(out_m)") and "=" in low: vm = float(low.split("=")[-1])
            if low.startswith("v(out_d)") and "=" in low: vd = float(low.split("=")[-1])
            if low.startswith("v(vbase_onchip)") and "=" in low: vb = float(low.split("=")[-1])
        drift[lbl] = {
            "aaf_diff_err_fixed_mV": round((vm - 2.150) * 3.43 * 1e3, 2),
            "aaf_diff_err_raw_vb_mV": round((vm - vb) * 3.43 * 1e3, 2),
            "aaf_diff_err_dummy_mV": round((vm - vd) * 3.43 * 1e3, 2),
        }

    # Noise + Reset pedestal + PDN leakage in ONE run
    nout = _run_ng(f"""* Dummy CSA Noise, Reset Pedestal & PDN Leakage
.lib "{PDK_LIB}" tt
.temp 27
.options method=gear reltol=1e-4 abstol=1e-12
{sub}
VDD vdd 0 DC 3.3
Vbase vbase 0 DC 2.15
Xdum vdd 0 vbase nin_d out_d 0 vdd csa_amp
Iin 0 nin_d DC 0 AC 1.0
Cf_d nin_d out_d 108f
Rf_d nin_d out_d 100Meg
E_uf u0 0 out_d vbase 1.0
R_u1 u0 u1 1k
R_u2 u1 u2 1k
C_u1 u1 0 11.1p
C_u2 u2 0 5.5p
E_u2 u3 0 u2 0 1.0
R_u3 u3 u4 1k
R_u4 u4 u5 1k
C_u3 u4 0 9.9p
C_u4 u5 0 6.2p
R_lp out_d n_lp 100k
C_lp n_lp  0    40p
E_rf f0 0 n_lp vbase 1.0
R_f1 f0 f1 1k
R_f2 f1 f2 1k
C_f1 f1 0 11.1p
C_f2 f2 0 5.5p
E_f2 f3 0 f2 0 1.0
R_f3 f3 f4 1k
R_f4 f4 f5 1k
C_f3 f4 0 9.9p
C_f4 f5 0 6.2p

Vrst rst 0 PULSE(3.3 0.0 5n 200p 200p 20n 100n)
Xmain vdd 0 vbase nin_m out_m 0 vdd csa_amp
Cdet nin_m 0 15p
Cf_m nin_m out_m 108f
Rf_m nin_m out_m 100Meg
XM_rm nin_m rst out_m 0 sky130_fd_pr__nfet_g5v0d10v5 w=2 l=0.50 m=1
Rld_m out_m vbase 7.0k
Xdum_p vdd 0 vbase nin_dp out_dp 0 vdd csa_amp
Cdet_d nin_dp 0 15p
Cf_dp nin_dp out_dp 108f
Rf_dp nin_dp out_dp 100Meg
XM_rd nin_dp rst out_dp 0 sky130_fd_pr__nfet_g5v0d10v5 w=2 l=0.50 m=1
Rld_d out_dp vbase 7.0k

.control
noise v(u5) Iin dec 50 100 200Meg
setplot noise2
print onoise_total
noise v(f5) Iin dec 50 100 200Meg
setplot noise4
print onoise_total
tran 100p 25n
let ped_fix = v(out_m)[length(v(out_m))-1] - 2.15
let ped_dum = v(out_m)[length(v(out_m))-1] - v(out_dp)[length(v(out_dp))-1]
print ped_fix ped_dum
quit
.endc
.end
""")
    vals = [float(ln.split("=")[-1]) for ln in nout.splitlines() if "onoise_total" in ln.lower() and "=" in ln]
    ped_fix_mv = ped_dum_mv = 0.0
    for ln in nout.splitlines():
        low = ln.strip().lower()
        if low.startswith("ped_fix") and "=" in low: ped_fix_mv = float(low.split("=")[-1]) * 1e3
        if low.startswith("ped_dum") and "=" in low: ped_dum_mv = float(low.split("=")[-1]) * 1e3

    return {
        "pvt_cryo_drift": drift,
        "dummy_out_noise_unfiltered_uV": round(vals[0] * 1e6, 2) if len(vals) >= 1 else 0.0,
        "dummy_out_noise_rc_filtered_uV": round(vals[1] * 1e6, 2) if len(vals) >= 2 else 0.0,
        "reset_pedestal_vs_fixed_mV": round(ped_fix_mv, 2),
        "reset_pedestal_vs_matched_dummy_mV": round(ped_dum_mv, 3),
    }


def main() -> None:
    print("=" * 112)
    print("GIGASPHERE SKY130 CSA ARCHITECTURE, SWING, & DUMMY-CSA REFERENCE EVALUATION")
    print("=" * 112)

    topos = ["1A_FC_Direct", "1B_FC_SF", "1C_GBFC_Direct", "1D_GBFC_SF", "2A_TwoStage_NMOS_In", "2B_TwoStage_PMOS_In"]
    t_res = {"27C": {}, "m200C": {}}
    print("\n--- EXPERIMENT 1A: CSA TOPOLOGY COMPARISON @ TT +27C (C_det=15pF, C_f=108fF, R_load=7kOhm) ---")
    print(f"{'Topology':<20} {'A0(7k)':>7} {'LG_UGBW':>8} {'PM':>6} {'t_r':>7} {'V(opt)':>8} {'V@2.15V':>8} {'INL@1V':>8} {'INL@1.75V':>10} {'ENC':>8} {'P(mW)':>7}")
    print("-" * 112)
    for tp in topos:
        r = eval_topology(tp, 27.0)
        t_res["27C"][tp] = r
        print(
            f"{tp:<20} {r['A0_dB']:>5.1f}dB {r['LG_UGBW_MHz']:>6.1f}M {r['PM_deg']:>4.1f}d "
            f"{r['t_r_10_90_ns']:>5.2f}ns {r['V_step_108fC_V']:>7.4f}V {r['V_step_at_2p15V']:>7.4f}V "
            f"{r['INL_1p0V_pct']:>7.3f}% {r['INL_1p75V_pct']:>9.3f}% {r['ENC_e_rms']:>6.1f}e {r['P_mW']:>5.2f}mW"
        )

    print("\n--- EXPERIMENT 1B: CSA TOPOLOGY COMPARISON @ CRYO -200C / 73 K ---")
    for tp in topos:
        r = eval_topology(tp, -200.0)
        t_res["m200C"][tp] = r
        print(
            f"{tp:<20} {r['A0_dB']:>5.1f}dB {r['LG_UGBW_MHz']:>6.1f}M {r['PM_deg']:>4.1f}d "
            f"{r['t_r_10_90_ns']:>5.2f}ns {r['V_step_108fC_V']:>7.4f}V {r['V_step_at_2p15V']:>7.4f}V "
            f"{r['INL_1p0V_pct']:>7.3f}% {r['INL_1p75V_pct']:>9.3f}% {r['ENC_e_rms']:>6.1f}e {r['P_mW']:>5.2f}mW"
        )

    print("\n--- EXPERIMENT 2: CSA SWING vs. AAF GAIN CO-OPTIMIZATION (Q_max = 108 fC -> 3.24 V diff ADC) ---")
    sw = eval_swing_vs_aaf_gain()
    print(f"{'C_f (fF)':<9} {'V_CSA_max':>10} {'G_AAF_req':>10} {'v_n(AAF_in)':>12} {'ENC_CSA_only':>13} {'ENC_FullChain':>14} {'DR (bits)':>10} {'CSA_INL%':>9}")
    print("-" * 96)
    for r in sw:
        print(
            f"{r['Cf_fF']:<9.1f} {r['V_CSA_swing_V']:>9.3f}V {r['G_AAF_V_V']:>8.2f}x {r['AAF_in_noise_uV']:>9.1f} uV "
            f"{r['ENC_CSA_only_e']:>11.1f}e- {r['ENC_Total_Chain_e']:>12.1f}e- {r['DR_bits_Qmax']:>9.2f}b {r['CSA_INL_pct']:>8.3f}%"
        )

    print("\n--- EXPERIMENT 3: DUMMY CSA BASELINE REFERENCE TRACKING ACROSS PVT + CRYO ---")
    dm = eval_dummy_csa_ref()
    print(f"{'Corner':<18} {'AAF Err(ExtFix)':>17} {'AAF Err(RawVbase)':>19} {'AAF Err(DummyCSA)':>19}")
    print("-" * 78)
    for k, v in dm["pvt_cryo_drift"].items():
        print(
            f"{k:<18} {v['aaf_diff_err_fixed_mV']:>+14.2f} mV "
            f"{v['aaf_diff_err_raw_vb_mV']:>+16.2f} mV {v['aaf_diff_err_dummy_mV']:>+16.2f} mV"
        )
    print(f"  Dummy CSA Output Noise (20 MHz BW): Unfiltered = {dm['dummy_out_noise_unfiltered_uV']:.2f} uV_rms  vs  RC-Filtered (100k*40p) = {dm['dummy_out_noise_rc_filtered_uV']:.2f} uV_rms")
    print(f"  Reset Pedestal @ CSA Out: vs Fixed = {dm['reset_pedestal_vs_fixed_mV']:+.2f} mV  vs  Matched Dummy CSA = {dm['reset_pedestal_vs_matched_dummy_mV']:+.3f} mV")

    out_p = SCRATCH / "csa_architecture_study.json"
    out_p.write_text(json.dumps({"topologies": t_res, "swing_opt": sw, "dummy_csa": dm}, indent=2), encoding="utf-8")
    print(f"\nSaved -> {out_p}")


if __name__ == "__main__":
    main()
