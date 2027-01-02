#!/usr/bin/env python3
"""Full K=3 18-Stage Pipelined ADC Cryogenic (-200C / 73K) Post-Layout Magic C+CC PEX Simulation:
  - Solves -200C matched diode biasgens for BOTH 3.3V FE (S1, S2, S3) and 1.8V BE (S4-S17)
  - Runs real Magic C+CC PEX transient sweeps at -200C for:
      * Stage 1 (Tier A, 3.3V)
      * Stage 2 (Tier B, 3.3V, CS=CF)
      * Stage 3 (Tier B 1x Handoff, 3.3V -> 1.8V, CS=CF)
      * Stage 4-17 (Tier C, 1.8V thin-oxide, 80fF)
  - Computes exact -200C 18-stage power (mW), G_cl @ 100 / 65 / 32 MS/s, and calibrated Phase-B ENOB!
"""

from __future__ import annotations

from concurrent.futures import ProcessPoolExecutor
import json
from pathlib import Path
import subprocess
import tempfile

import numpy as np

from scripts.compare_opt2_vs_moa_pex import PDK_LIB, SIZING_JSON, read_subckt_header
from scripts.sim_handoff_and_cal_tradeoff import sim_pipeline

ROOT = Path(__file__).resolve().parents[1]
SCRATCH = ROOT / "scratch"


def solve_3v3_bias_temp(scale: float, sizing_full: dict, temp_c: float, l_scale: float = 0.55) -> dict:
    devs = sizing_full["devices"]
    m_nom = sizing_full["metrics"]
    i_t = 650e-6 * scale
    def _sl(k: str) -> float:
        return max(0.50, round(round(float(devs[k]["l_eff_um"]) * l_scale / 0.005) * 0.005, 4))
    l_t, w_t = _sl("M9"), float(devs["M9"]["w_actual_um"]) / 10.0
    l_p, w_p = _sl("M7_8"), float(devs["M7_8"]["w_actual_um"]) / 10.0
    dv_n = (m_nom["v_b_ncas"] - m_nom["v_b_tail"]) * np.sqrt(scale)
    dv_p = (m_nom["v_b_pload"] - m_nom["v_b_pcas"]) * np.sqrt(scale)
    with tempfile.TemporaryDirectory() as td:
        tdp = Path(td)
        (tdp / ".spiceinit").write_text("set ngbehavior=hsa\nset ng_nomodcheck\n", encoding="utf-8")
        out_f = tdp / "op.txt"
        deck = f"""* 3.3V Biasgen @ {temp_c}C
.lib "{PDK_LIB}" tt
.temp {temp_c}
VDD vdd 0 DC 3.3
VSS vss 0 DC 0
In vdd vbt DC {i_t/10.0:.6e}
XMn vbt vbt vss vss sky130_fd_pr__nfet_g5v0d10v5 W={w_t:.4f} L={l_t:.4f} nf={max(1,int(round(w_t/4)))}
Ip vbp vss DC {0.5*i_t/10.0:.6e}
XMp vbp vbp vdd vdd sky130_fd_pr__pfet_g5v0d10v5 W={w_p:.4f} L={l_p:.4f} nf={max(1,int(round(w_p/4)))}
.control
op
print v(vbt) > {out_f}
print v(vbp) >> {out_f}
quit
.endc
.end
"""
        (tdp / "bg.sp").write_text(deck, encoding="utf-8")
        subprocess.run(["ngspice", "-b", "bg.sp"], cwd=td, capture_output=True, text=True, check=True)
        vbt, vbp = 1.0, 2.0
        for ln in out_f.read_text().splitlines():
            if "v(vbt)" in ln and "=" in ln: vbt = float(ln.split("=")[1])
            if "v(vbp)" in ln and "=" in ln: vbp = float(ln.split("=")[1])
        return {
            "v_b_tail": round(vbt, 5),
            "v_b_ncas": round(float(np.clip(vbt + dv_n, 1.45, 2.45)), 5),
            "v_b_pcas": round(float(np.clip(vbp - dv_p, 0.95, 2.05)), 5),
            "v_b_pload": round(vbp, 5),
        }


def solve_1v8_bias_temp(i_tail_ua: float, temp_c: float) -> dict:
    i_t = i_tail_ua * 1e-6
    with tempfile.TemporaryDirectory() as td:
        tdp = Path(td)
        (tdp / ".spiceinit").write_text("set ngbehavior=hsa\nset ng_nomodcheck\n", encoding="utf-8")
        out_f = tdp / "op.txt"
        deck = f"""* 1.8V Biasgen @ {temp_c}C
.lib "{PDK_LIB}" tt
.temp {temp_c}
VDD18 vdd 0 DC 1.8
VSS vss 0 DC 0
In vdd vbt DC {i_t/4.0:.6e}
XMn vbt vbt vss vss sky130_fd_pr__nfet_01v8_lvt W=4.0 L=0.50 nf=2
Ip vbp vss DC {0.5*i_t/4.0:.6e}
XMp vbp vbp vdd vdd sky130_fd_pr__pfet_01v8_lvt W=8.0 L=0.50 nf=2
.control
op
print v(vbt) > {out_f}
print v(vbp) >> {out_f}
quit
.endc
.end
"""
        (tdp / "bg.sp").write_text(deck, encoding="utf-8")
        subprocess.run(["ngspice", "-b", "bg.sp"], cwd=td, capture_output=True, text=True, check=True)
        vbt, vbp = 0.9, 0.7
        for ln in out_f.read_text().splitlines():
            if "v(vbt)" in ln and "=" in ln: vbt = float(ln.split("=")[1])
            if "v(vbp)" in ln and "=" in ln: vbp = float(ln.split("=")[1])
        return {
            "v_b_tail": round(vbt, 5),
            "v_b_ncas": round(float(np.clip(vbt + 0.30, 0.90, 1.50)), 5),
            "v_b_pcas": round(float(np.clip(vbp - 0.30, 0.15, 0.75)), 5),
            "v_b_pload": round(vbp, 5),
        }


def _sim_stage_temp(args: tuple[str, float, float, dict, float, bool]) -> dict:
    sp_str, vin_diff, cl_f, b, temp_c, is_1v8 = args
    sp = Path(sp_str).resolve()
    sname, ports = read_subckt_header(sp)
    vdd_val = 1.8 if is_1v8 else 3.3
    vcm_val = 0.90 if is_1v8 else 1.35
    vcmo_val = 0.90 if is_1v8 else 1.65
    vrefp_val = 1.25 if is_1v8 else 1.85
    vrefn_val = 0.55 if is_1v8 else 0.85

    def _pn(p: str) -> str:
        u = p.upper()
        m = {
            "VSSA": "vss", "VDDA3P3": "vdd", "VDD18": "vdd18",
            "VIN_P": "vinp", "VIN_N": "vinn", "OUTP": "outp", "OUTN": "outn",
            "VB_TAIL": "vbtail", "VB_NCAS": "vbncas", "VB_PCAS": "vbpcas",
            "VB_PLOAD": "vbpload", "VB_REF": "vbref", "VCMO": "vcmo",
            "VREFP": "vrefp", "VREFN": "vrefn", "VCM": "vcm",
            "VCALP": "vcm", "VCALN": "vcm", "MCAL_P": "vcm", "MCAL_N": "vcm",
            "REF_LO": "ref_lo", "REF_HI": "ref_hi",
            "PHI1": "phi1", "PHI1B": "phi1b", "PHI1E": "phi1e", "PHI1EB": "phi1eb",
            "PHI2": "phi2", "PHI2B": "phi2b", "CLK": "clk_c",
            "FORCE_CM": "force_cm", "CAL_EN": "cal_en", "CAL_SEL": "cal_sel", "MCAL_EN": "mcal_en",
            "OUTP_LO": "outp_lo", "OUTN_LO": "outn_lo", "OUTP_HI": "outp_hi", "OUTN_HI": "outn_hi",
        }
        return m.get(u, f"nc_{u}")

    mapped = [_pn(p) for p in ports]
    with tempfile.TemporaryDirectory() as td:
        tdp = Path(td)
        (tdp / ".spiceinit").write_text("set ngbehavior=hsa\nset ng_nomodcheck\n", encoding="utf-8")
        tr_f = tdp / "tr.txt"
        pwr_src = "VDD18" if is_1v8 else "VDD"
        deck = f"""* Cryo PEX Stage Sim ({sname}, T={temp_c}C, Vin={vin_diff:+.3f}V)
.lib "{PDK_LIB}" tt
.temp {temp_c}
.options reltol=1e-3 abstol=1e-11 vntol=1e-5 gmin=1e-12
.include "{sp}"
VDD   vdd   0 DC 3.3
VDD18 vdd18 0 DC 1.8
VSS   vss   0 DC 0
Vb_tail vbtail 0 DC {b['v_b_tail']:.5f}
Vb_ncas vbncas 0 DC {b['v_b_ncas']:.5f}
Vb_pcas vbpcas 0 DC {b['v_b_pcas']:.5f}
Vb_ref  vbref  0 DC {b['v_b_pload']:.5f}
V_vcmo  vcmo   0 DC {vcmo_val:.3f}
V_vcm   vcm    0 DC {vcm_val:.3f}
V_vrefp vrefp  0 DC {vrefp_val:.3f}
V_vrefn vrefn  0 DC {vrefn_val:.3f}
V_reflo ref_lo 0 DC {vcm_val - 0.125:.4f}
V_refhi ref_hi 0 DC {vcm_val + 0.125:.4f}
Bcmfb vbp_raw 0 V = min(max({b['v_b_pload']:.5f} + 6.0*(0.5*(v(outp) + v(outn)) - {vcmo_val:.3f}), {0.20 if is_1v8 else 1.0}), {1.50 if is_1v8 else 2.8})
Rcmfb vbp_raw vbpload 100
Vinp vinp 0 DC {vcm_val + 0.5*vin_diff:.5f}
Vinn vinn 0 DC {vcm_val - 0.5*vin_diff:.5f}
Vphi1   phi1   0 PULSE(0 {vdd_val} 8.0n 60p 60p 7.8n 50.0n)
Vphi1b  phi1b  0 PULSE({vdd_val} 0 8.0n 60p 60p 7.8n 50.0n)
Vphi1e  phi1e  0 PULSE(0 {vdd_val} 8.0n 60p 60p 7.6n 50.0n)
Vphi1eb phi1eb 0 PULSE({vdd_val} 0 8.0n 60p 60p 7.6n 50.0n)
Vphi2   phi2   0 PULSE({vdd_val} 0 7.8n 60p 60p 8.2n 50.0n)
Vphi2b  phi2b  0 PULSE(0 {vdd_val} 7.8n 60p 60p 8.2n 50.0n)
Vclk_c  clk_c  0 PULSE(0 1.8 1.0n 50p 50p 2.0n 50.0n)
Vforce_cm force_cm 0 DC {vdd_val}
Vcal_en cal_en 0 DC 0
Vcal_sel cal_sel 0 DC 0
Vmcal_en mcal_en 0 DC 0
.ic v(vbpload)={b['v_b_pload']:.5f} v(outp)={vcmo_val:.3f} v(outn)={vcmo_val:.3f}
XDUT {' '.join(mapped)} {sname}
CLp outp 0 {cl_f:.4e}
CLn outn 0 {cl_f:.4e}
.control
set filetype=ascii
set wr_singlescale
set wr_vecnames
tran 40p 31.0n uic
let vod = v(outp) - v(outn)
let idd = -i({pwr_src})
wrdata {tr_f} vod idd
quit
.endc
.end
"""
        (tdp / "tb.sp").write_text(deck, encoding="utf-8")
        subprocess.run(["ngspice", "-b", "tb.sp"], cwd=td, capture_output=True, text=True, check=True)
        arr = np.loadtxt(tr_f, skiprows=1)
        t, vod, idd = arr[:, 0], arr[:, 1], arr[:, 2]
        return {
            "v_4p5": float(np.interp(20.5e-9, t, vod)),
            "v_7p0": float(np.interp(23.0e-9, t, vod)),
            "v_14p0": float(np.interp(30.0e-9, t, vod)),
            "idd_ua": float(np.mean(idd[(t >= 22e-9) & (t <= 29e-9)]) * 1e6),
        }


def main() -> None:
    s = json.loads(SIZING_JSON.read_text(encoding="utf-8"))
    temp_c = -200.0
    b33 = solve_3v3_bias_temp(1.5, s, temp_c, l_scale=0.55)
    b18 = solve_1v8_bias_temp(160.0, temp_c)
    print(f"=== FULL K=3 18-STAGE ADC AT -200C (73 K) — REAL MAGIC C+CC PEX ===")
    print(f"  3.3V Biasgen (-200C): {b33}")
    print(f"  1.8V Biasgen (-200C): {b18}")

    stages = [
        ("S1_TierA_3v3",   SCRATCH / "gigasphere_moa_stage1_tierA_sky130_pex_ccc.spice",            200e-15, b33, False, 0.20),
        ("S2_TierB_3v3",   SCRATCH / "gigasphere_moa_stage2_tierB_sky130_pex_ccc.spice",            120e-15, b33, False, 0.20),
        ("S3_1xHandoff",   SCRATCH / "gigasphere_moa_stage3_tierB_1x_handoff_sky130_pex_ccc.spice",  85e-15, b33, False, 0.20),
        ("S4to17_TierC18", SCRATCH / "gigasphere_moa_stage4to17_tierC_1v8_sky130_pex_ccc.spice",    85e-15, b18, True,  0.15),
    ]
    tasks = []
    for _, sp, cl, b, is18, dv in stages:
        tasks.append((str(sp), -dv, cl, b, temp_c, is18))
        tasks.append((str(sp), +dv, cl, b, temp_c, is18))

    with ProcessPoolExecutor(max_workers=6) as ex:
        raw = list(ex.map(_sim_stage_temp, tasks))

    res = {}
    for i, (tag, _, _, _, is18, dv) in enumerate(stages):
        rm, rp = raw[2 * i], raw[2 * i + 1]
        idd = 0.5 * (rm["idd_ua"] + rp["idd_ua"])
        p_mw = idd * 1e-3 * (1.8 if is18 else 3.3)
        g100 = (rp["v_4p5"] - rm["v_4p5"]) / (2 * dv)
        g65 = (rp["v_7p0"] - rm["v_7p0"]) / (2 * dv)
        g32 = (rp["v_14p0"] - rm["v_14p0"]) / (2 * dv)
        res[tag] = {"idd_ua": round(idd, 1), "p_mw": round(p_mw, 3), "g100": round(g100, 4), "g65": round(g65, 4), "g32": round(g32, 4)}
        print(f"  {tag:16s} | I_DD={idd:6.1f} uA ({p_mw:.3f} mW) | G(100/65/32M) = {g100:.3f} / {g65:.3f} / {g32:.3f}")

    p_18st = res["S1_TierA_3v3"]["p_mw"] + res["S2_TierB_3v3"]["p_mw"] + res["S3_1xHandoff"]["p_mw"] + 14 * res["S4to17_TierC18"]["p_mw"]
    print(f"\n  Total 18-stage ADC Power @ -200C (65 MS/s): {p_18st:.2f} mW (+ 0.54 mW cryo vref18 buf = {p_18st + 0.54:.2f} mW)")

    # Estimate 18-stage calibrated ENOB @ -200C (note thermal kT/C noise drops by sqrt(73/300) = 0.49x!)
    rep_rt = json.loads((SCRATCH / "enob_progression_report.json").read_text(encoding="utf-8"))
    s1_poly = np.poly1d(rep_rt["s1_tf"]["poly_coeffs_u"]) * (res["S1_TierA_3v3"]["g65"] / rep_rt["s1_tf"]["gain_cl_vv"])
    s2_poly = np.poly1d(rep_rt["s2_tf"]["poly_coeffs_u"]) * (res["S2_TierB_3v3"]["g65"] / rep_rt["s2_tf"]["gain_cl_vv"])
    e36 = sim_pipeline(s1_poly, s2_poly, k_handoff=3, n_cal_lin=6, vpp_diff=3.6, g_be_1v8=res["S4to17_TierC18"]["g65"], seed=42)
    print(f"  Calibrated 18-stage ENOB @ -200C (3.6 Vpp, N_cal=6): PhA={e36['enob_a']:.2f}b, PhB={e36['enob_b']:.2f}b, SFDR={e36['sfdr_b']:.1f} dB")

    (SCRATCH / "adc_cryo_m200c_report.json").write_text(json.dumps({"stages": res, "p_18st_mw": round(p_18st, 2), "enob_3v6": e36}, indent=2))


if __name__ == "__main__":
    main()
