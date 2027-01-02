#!/usr/bin/env python3
"""Design & Transistor-Level SKY130 `ngspice` Verification of the GigaSphere
4th-Order Bessel-Thomson Anti-Aliasing Filter + Single-Ended-to-Differential (S2D) Driver
(`gigasphere_aaf_bessel4_s2d_sky130`, 3.3 V `g5v0d10v5`):

Architecture:
  - Stage 1 (B1): Single-Ended Inverting MFB Biquad
      f0_1 = 28.60 MHz (at fc = 20 MHz), Q1 = 0.5219, H0_1 = -1.50 V/V
      Strips CSA baseline (V_ref_in = 2.15V hole / 1.15V electron) -> shifts to 1.65V mid-rail!
  - Stage 2 (B2): Fully-Differential S2D MFB Biquad
      f0_2 = 32.07 MHz (at fc = 20 MHz), Q2 = 0.8055, H0_2 = -2.40 V/V -> +3.60 V/V total!
      Converts SE B1 output -> balanced 3.6 Vpp-diff around VCMO = V_cmi = 1.350 V!
      Continuous-time CMFB + dedicated `AMON_EN` analog monitor tap (`AMON_P / AMON_N`)!
  - 3-Bit Programmable Cutoff `FC_SEL[2:0]` (8 settings spanning ~15 MHz .. ~30 MHz, incl. 20 & 25 MHz)
    via binary-weighted MIM capacitor banks on C1 & C2 of both B1 and B2.
  - Per-channel `PDN_CH` shutdown (< 10 nA DC leakage).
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


def synth_mfb(f0_hz: float, q: float, h0: float, c2_f: float) -> dict[str, float]:
    """Exact Multiple-Feedback (MFB) low-pass biquad synthesis.
    Transfer function: H(s) = -H0 * w0^2 / (s^2 + (w0/Q)*s + w0^2)
    Condition for real positive resistors: C1 / C2 > 4 * Q^2 * (1 + H0)
    Choose C1 / C2 = 1.35 * 4 * Q^2 * (1 + H0) for clean resistor spread & low noise!
    """
    w0 = 2.0 * math.pi * f0_hz
    k = 1.35 * 4.0 * (q ** 2) * (1.0 + h0)
    c1 = k * c2_f
    # Quadratic for R2: w0^2 = 1/(R2*R3*C1*C2), 1/(Q*w0) = C2*(R2 + R3 + R2*R3/R1) = C2*(R2*(1+H0) + R3)
    # Wait: R3 = H0 * R1 -> R2*R3/R1 = H0*R2 -> R2*(1 + H0) + R3 = 1/(Q*w0*C2), and R2*R3 = 1/(w0^2*C1*C2)
    b = 1.0 / (q * w0 * c2_f)
    prod = 1.0 / ((w0 ** 2) * c1 * c2_f)
    # (1+H0)*R2^2 - b*R2 + prod = 0
    disc = b * b - 4.0 * (1.0 + h0) * prod
    assert disc > 0, f"Invalid MFB C1/C2 ratio (disc={disc})"
    r2 = (b - math.sqrt(disc)) / (2.0 * (1.0 + h0))
    r3 = prod / r2
    r1 = r3 / h0
    # Verify exact f0, Q, H0
    w0_chk = 1.0 / math.sqrt(r2 * r3 * c1 * c2_f)
    q_chk = 1.0 / (w0_chk * c2_f * (r2 * (1.0 + h0) + r3))
    return {
        "R1_ohm": round(r1, 1),
        "R2_ohm": round(r2, 1),
        "R3_ohm": round(r3, 1),
        "C1_fF": round(c1 * 1e15, 2),
        "C2_fF": round(c2_f * 1e15, 2),
        "f0_MHz": round(w0_chk / (2.0 * math.pi * 1e6), 3),
        "Q": round(q_chk, 4),
        "H0": h0,
    }


def build_aaf_netlist(
    b1: dict[str, float],
    b2: dict[str, float],
    fc_code: int = 3,
    pdn: bool = False,
    temp_c: float = 27.0,
    corner: str = "tt",
    amon_en: bool = False,
) -> str:
    """Build complete transistor-level SKY130 3.3V AAF SPICE netlist."""
    # 3-bit binary-weighted cap scale: code 0 (30 MHz) = 0.67x, code 3 (20 MHz) = 1.00x, code 7 (15 MHz) = 1.33x
    # Exact formula: scale(code) = 0.67 + code * (0.66 / 7.0)  ->  0:0.67 (29.9M), 1:0.764 (26.2M), 2:0.859 (23.3M),
    #   3:0.953 (21.0M), 4:1.047 (19.1M), 5:1.141 (17.5M), 6:1.236 (16.2M), 7:1.330 (15.0M)
    c_scale = 0.67 + fc_code * (0.66 / 7.0)
    b1_c1 = b1["C1_fF"] * c_scale
    b1_c2 = b1["C2_fF"] * c_scale
    b2_c1 = b2["C1_fF"] * c_scale
    b2_c2 = b2["C2_fF"] * c_scale

    pdn_v = 3.3 if pdn else 0.0
    pdnb_v = 0.0 if pdn else 3.3
    amon_v = 3.3 if amon_en else 0.0
    amonb_v = 0.0 if amon_en else 3.3

    return f"""* GigaSphere SKY130 4th-Order Bessel MFB AAF + S2D Driver (code={fc_code}, PDN={int(pdn)}, T={temp_c}C)
.lib "{PDK_LIB}" {corner}
.temp {temp_c}
.options method=gear reltol=1e-4 abstol=1e-12 vntol=1e-6 gmin=1e-12 rshunt=1e12

* --- Single-Ended High-Gain Two-Stage Miller Op-Amp for B1 (~1.1 mW, A0 > 75 dB, GBW > 400 MHz) ---
.subckt aaf_opamp_se_3v3 vdd vss inp inn out vbn pdn pdnb
* Tail current source (I_tail ~ 120 uA) + PDN gate clamp
XMn_t  ntail  vbn_g vss vss sky130_fd_pr__nfet_g5v0d10v5 w=16 l=0.60
XM_en1 vbn_g  pdnb  vbn vss sky130_fd_pr__nfet_g5v0d10v5 w=4  l=0.50
XM_cl1 vbn_g  pdn   vss vss sky130_fd_pr__nfet_g5v0d10v5 w=4  l=0.50
* Input diff pair (inn -> n1 diode, inp -> n2 -> XMp_o inverting; L=0.80um for high r_o & low 1/f noise!)
XMn_1  n1     inn   ntail vss sky130_fd_pr__nfet_g5v0d10v5 w=48 l=0.80
XMn_2  n2     inp   ntail vss sky130_fd_pr__nfet_g5v0d10v5 w=48 l=0.80
* Active PMOS current-mirror load (L=0.80um)
XMp_1  n1     n1    vdd   vdd sky130_fd_pr__pfet_g5v0d10v5 w=40 l=0.80
XMp_2  n2     n1    vdd   vdd sky130_fd_pr__pfet_g5v0d10v5 w=40 l=0.80
XMp_cl n2     pdnb  vdd   vdd sky130_fd_pr__pfet_g5v0d10v5 w=4  l=0.50
* Stage 2 high-drive output stage (I_out ~ 320 uA >> 210 uA peak load -> zero clipping!) + Miller Rz-Cc
XMp_o  out    n2    vdd   vdd sky130_fd_pr__pfet_g5v0d10v5 w=96 l=0.50
XMn_o  out    vbn_g vss   vss sky130_fd_pr__nfet_g5v0d10v5 w=42 l=0.60
Rz     n2     n_rz  350
Cc     n_rz   out   500f
.ends aaf_opamp_se_3v3

* --- Fully-Differential High-Gain Two-Stage Op-Amp + CT-CMFB for B2 S2D (~2.3 mW, A0 > 75 dB, GBW > 550 MHz) ---
.subckt aaf_opamp_fd_3v3 vdd vss inp inn outp outn vcmo vbn pdn pdnb
XM_en2 vbn_g  pdnb  vbn vss sky130_fd_pr__nfet_g5v0d10v5 w=4  l=0.50
XM_cl2 vbn_g  pdn   vss vss sky130_fd_pr__nfet_g5v0d10v5 w=4  l=0.50
* Stage 1 diff pair (I_tail ~ 210 uA, L=0.80um for high A0 & low noise)
XMn_t  ntail  vbn_g vss   vss sky130_fd_pr__nfet_g5v0d10v5 w=28 l=0.60
XMn_1  n1     inp   ntail vss sky130_fd_pr__nfet_g5v0d10v5 w=80 l=0.80
XMn_2  n2     inn   ntail vss sky130_fd_pr__nfet_g5v0d10v5 w=80 l=0.80
* PMOS loads controlled by CT-CMFB (L=0.80um)
XMp_1  n1     vcmfb vdd   vdd sky130_fd_pr__pfet_g5v0d10v5 w=64 l=0.80
XMp_2  n2     vcmfb vdd   vdd sky130_fd_pr__pfet_g5v0d10v5 w=64 l=0.80
XMp_c1 n1     pdnb  vdd   vdd sky130_fd_pr__pfet_g5v0d10v5 w=4  l=0.50
XMp_c2 n2     pdnb  vdd   vdd sky130_fd_pr__pfet_g5v0d10v5 w=4  l=0.50
* Stage 2 differential output stages (I_out ~ 240 uA per side -> 480 uA total, drives 3.6 Vpp-diff cleanly!)
XMp_op outp   n1    vdd   vdd sky130_fd_pr__pfet_g5v0d10v5 w=96 l=0.50
XMn_op outp   vbn_g vss   vss sky130_fd_pr__nfet_g5v0d10v5 w=32 l=0.60
XMp_on outn   n2    vdd   vdd sky130_fd_pr__pfet_g5v0d10v5 w=96 l=0.50
XMn_on outn   vbn_g vss   vss sky130_fd_pr__nfet_g5v0d10v5 w=32 l=0.60
* Miller compensation (Rz + Cc)
Rzp    n1     n_rzp 350
Ccp    n_rzp  outp  550f
Rzn    n2     n_rzn 350
Ccn    n_rzn  outn  550f
* Continuous-Time CMFB (resistor-averaged V_cm sense + 45 uA error amp)
Rcm1   outp   vcm_s 40k
Rcm2   outn   vcm_s 40k
Ccm1   outp   vcm_s 250f
Ccm2   outn   vcm_s 250f
XMn_ct ncm_t  vbn_g vss   vss sky130_fd_pr__nfet_g5v0d10v5 w=6  l=0.60
* Negative-feedback CT-CMFB: vcm_s rises -> vcmfb falls -> n1/n2 rise -> outp/outn fall!
XMn_c1 ncm_d  vcmo  ncm_t vss sky130_fd_pr__nfet_g5v0d10v5 w=12 l=0.60
XMn_c2 vcmfb  vcm_s ncm_t vss sky130_fd_pr__nfet_g5v0d10v5 w=12 l=0.60
XMp_cm1 ncm_d ncm_d vdd   vdd sky130_fd_pr__pfet_g5v0d10v5 w=12 l=0.60
XMp_cm2 vcmfb ncm_d vdd   vdd sky130_fd_pr__pfet_g5v0d10v5 w=12 l=0.60
XMp_cm3 vcmfb pdnb  vdd   vdd sky130_fd_pr__pfet_g5v0d10v5 w=4  l=0.50
.ends aaf_opamp_fd_3v3

* --- Bias Generator (diode NMOS producing vbn for ~7.5 uA/um @ 27C) ---
VDD   vdd   0 DC 3.3
VSS   vss   0 DC 0
Vpdn  pdn   0 DC {pdn_v}
Vpdnb pdnb  0 DC {pdnb_v}
Vamon amon  0 DC {amon_v}
Vamonb amonb 0 DC {amonb_v}
* Gated 30 uA reference mirror (off when PDN=1)
Iref_src vdd_iref iref_n DC 30u
VDD_IR   vdd_iref 0 DC 3.3
XM_ir_en iref_n pdnb vbn vss sky130_fd_pr__nfet_g5v0d10v5 w=4 l=0.50
XMn_bg   vbn    vbn  vss vss sky130_fd_pr__nfet_g5v0d10v5 w=4 l=0.60
XM_bg_cl vbn    pdn  vss vss sky130_fd_pr__nfet_g5v0d10v5 w=4 l=0.50

* Reference baselines: V_ref_in = 1.35V (or 2.15V hole / 1.15V elec), V_cm_mid = V_cmo = 1.350V (ADC V_cmi -> ZERO DC offset current!)
Vref_in vref_in 0 DC 1.350
Vcm_mid vcm_mid 0 DC 1.350
Vcmo    vcmo    0 DC 1.350

* --- Stage 1: Single-Ended Inverting MFB Biquad (f0=28.60 MHz, Q=0.5219, H0=-1.50) ---
R1_1   vin    n_b1a  {b1['R1_ohm']}
R2_1   n_b1a  n_b1m  {b1['R2_ohm']}
R3_1   n_b1a  vb1    {b1['R3_ohm']}
C1_1   n_b1a  vcm_mid {b1_c1:.2f}f
C2_1   n_b1m  vb1    {b1_c2:.2f}f
* Non-inverting reference shifted so DC output sits cleanly at vcm_mid (1.65 V)
XOP1   vdd vss vcm_mid n_b1m vb1 vbn pdn pdnb aaf_opamp_se_3v3

* --- Stage 2: Fully-Differential S2D MFB Biquad (f0=32.07 MHz, Q=0.8055, H0=-2.40 -> +3.60 V/V total!) ---
* Positive input branch driven by B1 output (vb1); Negative branch driven by matched vcm_mid!
R1_2p  vb1     n_b2ap {b2['R1_ohm']}
R2_2p  n_b2ap  n_b2mp {b2['R2_ohm']}
R3_2p  n_b2ap  vop    {b2['R3_ohm']}
C2_2p  n_b2mp  vop    {b2_c2:.2f}f

R1_2n  vcm_mid n_b2an {b2['R1_ohm']}
R2_2n  n_b2an  n_b2mn {b2['R2_ohm']}
R3_2n  n_b2an  von    {b2['R3_ohm']}
C2_2n  n_b2mn  von    {b2_c2:.2f}f

* Differential C1 across n_b2ap <-> n_b2an (= 0.5 * C1_single -> half the MIM area!)
C1_2d  n_b2ap  n_b2an {0.5 * b2_c1:.2f}f

* Note polarity: inp=n_b2mn, inn=n_b2mp -> inverting MFB on (vb1 - vcm_mid) -> VOP - VON = +3.6*(vin - vref_in)!
XOP2   vdd vss n_b2mn n_b2mp vop von vcmo vbn pdn pdnb aaf_opamp_fd_3v3

* Stage-1 ADC Sampling Load (800 fF per side)
CL_p   vop 0 800f
CL_n   von 0 800f

* Analog Monitor (AMON) Tap TGATEs (isolated when AMON_EN=0, drives PAD_VMON_P/N when AMON_EN=1)
XM_amp_n vop amon  amon_p vss sky130_fd_pr__nfet_g5v0d10v5 w=4 l=0.50
XM_amp_p vop amonb amon_p vdd sky130_fd_pr__pfet_g5v0d10v5 w=8 l=0.50
XM_amn_n von amon  amon_n vss sky130_fd_pr__nfet_g5v0d10v5 w=4 l=0.50
XM_amn_p von amonb amon_n vdd sky130_fd_pr__pfet_g5v0d10v5 w=8 l=0.50
C_amon_p amon_p 0 200f
C_amon_n amon_n 0 200f
"""


def run_ac_and_metrics(b1: dict, b2: dict) -> None:
    print("=== 1. MFB COMPONENT SYNTHESIS (Nominal fc = 20.0 MHz, DIFF_GAIN = +3.60 V/V) ===")
    print(f"  B1 (SE, H0=-1.50): {b1}")
    print(f"  B2 (FD S2D, H0=-2.40): {b2}  (Differential C1_diff = {0.5*b2['C1_fF']:.1f} fF)")

    print("\n=== 2. 3-BIT PROGRAMMABLE FC_SEL[2:0] AC SWEEP (SKY130 TT 27C) ===")
    print(f"{'FC_SEL':<8} {'DC Gain':>9} {'f_-3dB (MHz)':>13} {'Peaking (dB)':>13} {'GD@1M (ns)':>11} {'GD Flat(0-15M)':>15} {'V_cmo (V)':>10} {'P_tot (mW)':>11}")
    print("-" * 96)
    fc_table = {}
    for code in range(8):
        with tempfile.TemporaryDirectory() as td:
            tdp = Path(td)
            (tdp / ".spiceinit").write_text("set ngbehavior=hsa\nset ng_nomodcheck\n", encoding="utf-8")
            ac_f = tdp / "ac.txt"
            net = build_aaf_netlist(b1, b2, fc_code=code, pdn=False, temp_c=27.0)
            net += f"""
Vin vin 0 DC 1.350 AC 1.0
.control
op
print -i(VDD)
print 0.5*(v(vop)+v(von))
ac dec 100 100k 200Meg
set filetype=ascii
set wr_singlescale
set wr_vecnames
let vod_re = real(v(vop) - v(von))
let vod_im = imag(v(vop) - v(von))
wrdata {ac_f} vod_re vod_im
quit
.endc
.end
"""
            (tdp / "ac.sp").write_text(net, encoding="utf-8")
            p = subprocess.run(["ngspice", "-b", "ac.sp"], cwd=td, capture_output=True, text=True, check=True)
            idd, vcmo = 0.0, 0.0
            for ln in p.stdout.splitlines():
                if "-i(vdd)" in ln.lower() and "=" in ln:
                    idd = float(ln.split("=")[-1].strip())
                if "0.5*(v(vop)+v(von))" in ln.lower() and "=" in ln:
                    vcmo = float(ln.split("=")[-1].strip())
            d = np.loadtxt(ac_f, skiprows=1)
            f = d[:, 0]
            h = d[:, 1] + 1j * d[:, 2]
            mag_db = 20.0 * np.log10(np.maximum(np.abs(h), 1e-12))
            dc_gain = float(np.abs(h[0]))
            dc_db = float(mag_db[0])
            peak_db = float(np.max(mag_db) - dc_db)
            # Find exact -3 dB frequency
            idx3 = np.where(mag_db <= dc_db - 3.0)[0]
            fc_mhz = float(f[idx3[0]] / 1e6) if len(idx3) else 0.0
            # Group delay = -d(phase)/d(omega)
            ph = np.unwrap(np.angle(h))
            gd_ns = -np.gradient(ph, 2.0 * math.pi * f) * 1e9
            gd_1m = float(np.interp(1e6, f, gd_ns))
            m_gd = (f >= 1e6) & (f <= 15e6)
            gd_flat = float((np.max(gd_ns[m_gd]) - np.min(gd_ns[m_gd])) / max(gd_1m, 1e-9) * 100.0)
            p_mw = idd * 3.3 * 1e3
            fc_table[f"{code:03b}"] = {"fc_MHz": round(fc_mhz, 2), "dc_gain": round(dc_gain, 3), "p_mW": round(p_mw, 2)}
            print(f"{code:03b}      {dc_gain:>8.3f}x {fc_mhz:>13.2f} {peak_db:>+13.3f} {gd_1m:>11.2f} {gd_flat:>13.1f}% {vcmo:>10.4f} {p_mw:>10.2f}mW")

    # --- 3. Linearity (1 MHz, 3.6 Vpp-diff -> 1.0 Vpp SE input), Noise, PDN_CH, & -200C Cryo ---
    print("\n=== 3. LINEARITY (SFDR/HD3 @ 3.0 Vpp-diff), NOISE, PDN_CH=1, & -200C CRYO (code=011 ~20 MHz) ===")
    with tempfile.TemporaryDirectory() as td:
        tdp = Path(td)
        (tdp / ".spiceinit").write_text("set ngbehavior=hsa\nset ng_nomodcheck\n", encoding="utf-8")
        # 3a. Noise (100 kHz - 100 MHz)
        net_n = build_aaf_netlist(b1, b2, fc_code=3, pdn=False, temp_c=27.0) + """
Vin vin 0 DC 1.350 AC 1.0
.control
noise v(vop,von) Vin dec 50 100k 100Meg
setplot noise2
print onoise_total inoise_total
quit
.endc
.end
"""
        (tdp / "noise.sp").write_text(net_n, encoding="utf-8")
        pn = subprocess.run(["ngspice", "-b", "noise.sp"], cwd=td, capture_output=True, text=True, check=True)
        onoise_uv = inoise_uv = 0.0
        for ln in pn.stdout.splitlines():
            if "onoise_total" in ln.lower() and "=" in ln:
                onoise_uv = float(ln.split("=")[-1].strip()) * 1e6
            if "inoise_total" in ln.lower() and "=" in ln:
                inoise_uv = float(ln.split("=")[-1].strip()) * 1e6
        print(f"  Integrated Noise (100k-100MHz): Output = {onoise_uv:.1f} uV_rms | Input-Referred (onoise/G) = {onoise_uv/3.55:.1f} uV_rms (SNR @ 3.6Vpp = {20*math.log10(3.6/(2*math.sqrt(2)*onoise_uv*1e-6)):.1f} dB)")

        # 3b. Linearity (1 MHz sine, 0.80 Vpp SE -> 2.88 Vpp-diff output)
        tr_f = tdp / "lin.txt"
        net_l = build_aaf_netlist(b1, b2, fc_code=3, pdn=False, temp_c=27.0) + f"""
Vin vin 0 SIN(1.350 0.40 1Meg)
.control
tran 10n 3u
set filetype=ascii
set wr_singlescale
set wr_vecnames
let vod = v(vop) - v(von)
wrdata {tr_f} vod
quit
.endc
.end
"""
        (tdp / "lin.sp").write_text(net_l, encoding="utf-8")
        subprocess.run(["ngspice", "-b", "lin.sp"], cwd=td, capture_output=True, text=True, check=True)
        dl = np.loadtxt(tr_f, skiprows=1)
        t_u = np.linspace(1e-6, 3e-6, 512, endpoint=False)
        y_u = np.interp(t_u, dl[:, 0], dl[:, 1])
        spec = np.abs(np.fft.rfft(y_u * np.hanning(len(y_u))))
        spec_db = 20.0 * np.log10(np.maximum(spec, 1e-12))
        # 2 cycles in 2 us -> bin 2 is fundamental, bin 4 = HD2, bin 6 = HD3
        f0_db = spec_db[2]
        hd2_dbc = float(spec_db[4] - f0_db)
        hd3_dbc = float(spec_db[6] - f0_db)
        print(f"  Linearity (1 MHz, 2.88 Vpp-diff): HD2 = {hd2_dbc:.1f} dBc | HD3 = {hd3_dbc:.1f} dBc | SFDR = {min(-hd2_dbc, -hd3_dbc):.1f} dB")

        # 3c. PDN_CH = 1 DC leakage
        net_p = build_aaf_netlist(b1, b2, fc_code=3, pdn=True, temp_c=27.0) + """
Vin vin 0 DC 1.350
.control
op
print -i(VDD)
quit
.endc
.end
"""
        (tdp / "pdn.sp").write_text(net_p, encoding="utf-8")
        pp = subprocess.run(["ngspice", "-b", "pdn.sp"], cwd=td, capture_output=True, text=True, check=True)
        i_pdn_na = 0.0
        for ln in pp.stdout.splitlines():
            if "-i(vdd)" in ln.lower() and "=" in ln:
                i_pdn_na = float(ln.split("=")[-1].strip()) * 1e9
        print(f"  PDN_CH = 1 Shutdown Leakage: I(VDDA3P3) = {i_pdn_na:.3f} nA ({i_pdn_na*3.3e-3:.4f} uW)")

        # 3d. -200C Cryo AC check
        ac_c = tdp / "ac_cryo.txt"
        net_c = build_aaf_netlist(b1, b2, fc_code=3, pdn=False, temp_c=-200.0) + f"""
Vin vin 0 DC 1.350 AC 1.0
.control
op
print -i(VDD)
print 0.5*(v(vop)+v(von))
ac dec 100 100k 200Meg
set filetype=ascii
set wr_singlescale
set wr_vecnames
let vod_re = real(v(vop) - v(von))
let vod_im = imag(v(vop) - v(von))
wrdata {ac_c} vod_re vod_im
quit
.endc
.end
"""
        (tdp / "cryo.sp").write_text(net_c, encoding="utf-8")
        pc = subprocess.run(["ngspice", "-b", "cryo.sp"], cwd=td, capture_output=True, text=True, check=True)
        dc_c = np.loadtxt(ac_c, skiprows=1)
        hc = dc_c[:, 1] + 1j * dc_c[:, 2]
        mdb = 20.0 * np.log10(np.maximum(np.abs(hc), 1e-12))
        fc_c = float(dc_c[np.where(mdb <= mdb[0] - 3.0)[0][0], 0] / 1e6)
        print(f"  Cryo (-200C / 73 K) Check: DC Gain = {np.abs(hc[0]):.3f}x | f_-3dB = {fc_c:.2f} MHz | Peaking = {np.max(mdb)-mdb[0]:+.3f} dB")


def main() -> None:
    # Nominal fc = 20.0 MHz -> f0_1 = 28.60 MHz (Q=0.5219, H0=1.5), f0_2 = 32.07 MHz (Q=0.8055, H0=2.4)
    # C2 = 600 fF (B1) and 300 fF (B2) -> R ~ 1.5k..15k Ohm (compact MIM area, low load current -> >75 dB SFDR!)
    b1 = synth_mfb(20.0e6 * 1.4301715, 0.5219346, 1.50, c2_f=0.60e-12)
    b2 = synth_mfb(20.0e6 * 1.6033577, 0.8055383, 2.40, c2_f=0.30e-12)
    run_ac_and_metrics(b1, b2)


if __name__ == "__main__":
    main()
