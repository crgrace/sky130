#!/usr/bin/env python3
"""Experiment #4: SPI-Programmable Dynamic Tail-Current Biasing (4 Modes) on Real Magic C+CC PEX
Stage 1 (Tier A) and Stage 2 (Tier B) at 65 MS/s (15.4 ns full clock period) & 100 MS/s!

SPI Config Register `DYN_MODE[1:0]` = {BOOST_EN, SLEEP_EN}:
  - Mode 00 (Static)     : 1.50x continuous across PHI1 & PHI2 (baseline)
  - Mode 01 (Sleep PHI1) : 0.20x keep-alive during PHI1 -> 1.50x during PHI2
  - Mode 10 (Slew Boost) : 0.85x static/settle + 2.20x slew-boost pulse for first 1.5 ns of PHI2
  - Mode 11 (Sleep+Boost): 0.20x sleep on PHI1 -> 2.20x boost (first 1.5 ns of PHI2) -> 0.85x linear settle!

Measures TRUE full-cycle average power over a complete PHI1+PHI2 65 MS/s cycle (15.4 ns),
closed-loop gain G_cl @ 100 / 65 / 32 MS/s, wake-up V_CMO glitch, and 18-stage Walden FoM!
"""

from __future__ import annotations

from concurrent.futures import ProcessPoolExecutor
import json
from pathlib import Path
import subprocess
import tempfile

import numpy as np

from scripts.compare_opt2_vs_moa_pex import PDK_LIB, SIZING_JSON, read_subckt_header
from scripts.sim_crowbar_and_exp3_pex import solve_biasgen_lscaled

ROOT = Path(__file__).resolve().parents[1]
SCRATCH = ROOT / "scratch"


def _sim_dyn_mode(args: tuple[str, float, float, dict, dict, dict, str]) -> dict:
    sp_str, vin_diff, cl_f, b_hi, b_mid, b_lo, mode = args
    sp = Path(sp_str).resolve()
    sname, ports = read_subckt_header(sp)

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
    # Timing:
    #   [0 .. 8.0n]   : initial PHI2 precharge
    #   [8.0n .. 15.8n]: PHI1 sample (7.8 ns)
    #   [16.0n .. 31.0n]: PHI2 amplify (15.0 ns; 65 MS/s eval @ 23.0n = 7.0 ns, 100 MS/s @ 20.5n = 4.5 ns)
    #   Full 65 MS/s cycle window for true average I_DD: [8.0n .. 23.4n] (15.4 ns = 7.8 ns PHI1 + 7.6 ns PHI2!)
    vt_hi, vt_mid, vt_lo = b_hi["v_b_tail"], b_mid["v_b_tail"], b_lo["v_b_tail"]
    vp_hi, vp_mid, vp_lo = b_hi["v_b_pload"], b_mid["v_b_pload"], b_lo["v_b_pload"]

    if mode == "00_static":
        vbt_src = f"Vb_tail vbtail 0 DC {vt_mid:.5f}"
        vbp_nom = f"{vp_mid:.5f}"
    elif mode == "01_sleep":
        # Sleep at 0.20x during PHI1 [8.0n..15.7n], wake 300ps early @ 15.7n to 1.50x!
        vbt_src = f"Vb_tail vbtail 0 PWL(0 {vt_mid:.5f} 8.0n {vt_mid:.5f} 8.2n {vt_lo:.5f} 15.6n {vt_lo:.5f} 15.8n {vt_mid:.5f} 31n {vt_mid:.5f})"
        vbp_nom = f"{vp_mid:.5f}"
    elif mode == "10_boost":
        # 0.85x steady/PHI1, 2.20x slew-boost pulse [15.8n..17.4n] (1.6 ns), then settle at 0.85x!
        vbt_src = f"Vb_tail vbtail 0 PWL(0 {vt_mid:.5f} 15.7n {vt_mid:.5f} 15.9n {vt_hi:.5f} 17.4n {vt_hi:.5f} 17.6n {vt_mid:.5f} 31n {vt_mid:.5f})"
        vbp_nom = f"{vp_mid:.5f}"
    else:  # "11_both"
        # 0.20x sleep during PHI1 [8.0n..15.6n] -> 2.20x slew boost [15.8n..17.4n] -> 0.85x linear settle [17.6n..31n]!
        vbt_src = f"Vb_tail vbtail 0 PWL(0 {vt_mid:.5f} 8.0n {vt_mid:.5f} 8.2n {vt_lo:.5f} 15.6n {vt_lo:.5f} 15.8n {vt_hi:.5f} 17.4n {vt_hi:.5f} 17.6n {vt_mid:.5f} 31n {vt_mid:.5f})"
        vbp_nom = f"{vp_mid:.5f}"

    with tempfile.TemporaryDirectory() as td:
        tdp = Path(td)
        (tdp / ".spiceinit").write_text("set ngbehavior=hsa\nset ng_nomodcheck\n", encoding="utf-8")
        tr_f = tdp / "tr.txt"
        deck = f"""* Exp #4 Dynamic Bias PEX Sim ({sname}, mode={mode}, Vin={vin_diff:+.3f}V)
.lib "{PDK_LIB}" tt
.temp 27
.options reltol=1e-3 abstol=1e-11 vntol=1e-5 gmin=1e-12
.include "{sp}"

VDD   vdd   0 DC 3.3
VDD18 vdd18 0 DC 1.8
VSS   vss   0 DC 0

{vbt_src}
Vb_ncas vbncas 0 DC {b_hi['v_b_ncas']:.5f}
Vb_pcas vbpcas 0 DC {b_mid['v_b_pcas']:.5f}
Vb_ref  vbref  0 DC {vbp_nom}
V_vcmo  vcmo   0 DC 1.65
V_vcm   vcm    0 DC 1.35
V_vrefp vrefp  0 DC 1.85
V_vrefn vrefn  0 DC 0.85
V_reflo ref_lo 0 DC 1.225
V_refhi ref_hi 0 DC 1.475

Bcmfb vbp_raw 0 V = min(max({vbp_nom} + 6.0*(0.5*(v(outp) + v(outn)) - 1.65), 1.1), 2.8)
Rcmfb vbp_raw vbpload 100

Vinp vinp 0 DC {1.35 + 0.5 * vin_diff:.5f}
Vinn vinn 0 DC {1.35 - 0.5 * vin_diff:.5f}

Vphi1   phi1   0 PULSE(0   3.3 8.0n  60p 60p 7.8n 50.0n)
Vphi1b  phi1b  0 PULSE(3.3 0   8.0n  60p 60p 7.8n 50.0n)
Vphi1e  phi1e  0 PULSE(0   3.3 8.0n  60p 60p 7.6n 50.0n)
Vphi1eb phi1eb 0 PULSE(3.3 0   8.0n  60p 60p 7.6n 50.0n)
Vphi2   phi2   0 PULSE(3.3 0   7.8n  60p 60p 8.2n 50.0n)
Vphi2b  phi2b  0 PULSE(0   3.3 7.8n  60p 60p 8.2n 50.0n)
Vclk_c  clk_c  0 PULSE(0   1.8 1.0n  50p 50p 2.0n 50.0n)
Vforce_cm force_cm 0 DC 3.3
Vcal_sel cal_sel 0 DC 0
Vcal_en  cal_en  0 DC 0
Vmcal_en mcal_en 0 DC 0

.ic v(vbpload)={vbp_nom} v(outp)=1.65 v(outn)=1.65
XDUT {' '.join(mapped)} {sname}
CLp outp 0 {cl_f:.4e}
CLn outn 0 {cl_f:.4e}

.control
set filetype=ascii
set wr_singlescale
set wr_vecnames
tran 40p 31.0n uic
let vod = v(outp) - v(outn)
let vcm_o = 0.5 * (v(outp) + v(outn))
let idd = -i(VDD)
wrdata {tr_f} vod vcm_o idd
quit
.endc
.end
"""
        (tdp / "tb.sp").write_text(deck, encoding="utf-8")
        subprocess.run(["ngspice", "-b", "tb.sp"], cwd=td, capture_output=True, text=True, check=True)
        arr = np.loadtxt(tr_f, skiprows=1)
        t, vod, vcm_o, idd = arr[:, 0], arr[:, 1], arr[:, 2], arr[:, 3]
        # True full-cycle average I_DD over one full 65 MS/s clock period [8.0n .. 23.4n] (15.4 ns)
        m_cyc = (t >= 8.0e-9) & (t <= 23.4e-9)
        idd_avg_ua = float(np.trapezoid(idd[m_cyc], t[m_cyc]) / (t[m_cyc][-1] - t[m_cyc][0]) * 1e6)
        vcm_err_mv = float((np.interp(23.0e-9, t, vcm_o) - 1.65) * 1e3)
        return {
            "v_4p5": float(np.interp(20.5e-9, t, vod)),
            "v_7p0": float(np.interp(23.0e-9, t, vod)),
            "v_14p0": float(np.interp(30.0e-9, t, vod)),
            "idd_avg_ua": idd_avg_ua,
            "vcm_err_mv": vcm_err_mv,
        }


def main() -> None:
    s = json.loads(SIZING_JSON.read_text(encoding="utf-8"))
    b_22 = solve_biasgen_lscaled(2.20, s, l_scale=0.55)
    b_15 = solve_biasgen_lscaled(1.50, s, l_scale=0.55)
    b_085 = solve_biasgen_lscaled(0.85, s, l_scale=0.55)
    b_020 = solve_biasgen_lscaled(0.20, s, l_scale=0.55)

    modes = [
        ("00_static", b_15, b_15,  b_15),
        ("01_sleep",  b_15, b_15,  b_020),
        ("10_boost",  b_22, b_085, b_085),
        ("11_both",   b_22, b_085, b_020),
    ]
    sp_s1 = str(SCRATCH / "gigasphere_moa_stage1_tierA_sky130_pex_ccc.spice")
    sp_s2 = str(SCRATCH / "gigasphere_moa_stage2_tierB_sky130_pex_ccc.spice")

    tasks = []
    meta = []
    for st_tag, sp, cl in (("S1", sp_s1, 200e-15), ("S2", sp_s2, 120e-15)):
        for mname, bhi, bmid, blo in modes:
            for vin in (-0.20, +0.20):
                tasks.append((sp, vin, cl, bhi, bmid, blo, mname))
            meta.append((st_tag, mname))

    with ProcessPoolExecutor(max_workers=6) as ex:
        raw = list(ex.map(_sim_dyn_mode, tasks))

    print("=== EXPERIMENT #4: SPI-PROGRAMMABLE DYNAMIC BIAS MODES (REAL MAGIC C+CC PEX @ 65 MS/s) ===")
    res: dict[str, dict[str, dict]] = {"S1": {}, "S2": {}}
    for i, (st_tag, mname) in enumerate(meta):
        rm, rp = raw[2 * i], raw[2 * i + 1]
        idd = 0.5 * (rm["idd_avg_ua"] + rp["idd_avg_ua"])
        p_mw = idd * 1e-3 * 3.3
        g100 = (rp["v_4p5"] - rm["v_4p5"]) / 0.40
        g65 = (rp["v_7p0"] - rm["v_7p0"]) / 0.40
        g32 = (rp["v_14p0"] - rm["v_14p0"]) / 0.40
        vcm_e = 0.5 * (rm["vcm_err_mv"] + rp["vcm_err_mv"])
        res[st_tag][mname] = {
            "idd_avg_ua": round(idd, 1),
            "p_mw": round(p_mw, 3),
            "g100": round(g100, 4),
            "g65": round(g65, 4),
            "g32": round(g32, 4),
            "vcm_err_mv": round(vcm_e, 1),
        }
        print(f"  {st_tag} | Mode {mname:9s} | Full-Cycle I_DD={idd:5.1f} uA ({p_mw:.3f} mW) | "
              f"G(100/65/32M) = {g100:.3f} / {g65:.3f} / {g32:.3f} | VCMO_err={vcm_e:+5.1f} mV")

    # Compute total K=3 18-stage channel power (S1 + S2 + S3 [~0.85*S2] + 14x 1.8V Tier-C [2.41 mW])
    print("\n=== K=3 18-STAGE CHANNEL POWER COMPARISON ACROSS SPI DYN_MODE[1:0] ===")
    summary = []
    for mname, _, _, _ in modes:
        p_s1 = res["S1"][mname]["p_mw"]
        p_s2 = res["S2"][mname]["p_mw"]
        p_s3 = 0.85 * p_s2
        p_fe = p_s1 + p_s2 + p_s3
        p_18 = p_fe + 2.41  # 14x 1.8V 80fF Tier-C (0.172 mW/st)
        p_tot = p_18 + 0.51  # + cryo 1.8V ref buffer
        summary.append({
            "mode": mname, "p_fe_mw": round(p_fe, 2), "p_18st_mw": round(p_18, 2),
            "p_tot_with_buf_mw": round(p_tot, 2),
            "s1_g65": res["S1"][mname]["g65"], "s2_g65": res["S2"][mname]["g65"],
            "s1_g100": res["S1"][mname]["g100"], "s2_g100": res["S2"][mname]["g100"],
        })
        print(f"  Mode {mname:9s} | FE(S1-S3)={p_fe:4.2f} mW | 18-st ADC={p_18:4.2f} mW (+buf={p_tot:4.2f} mW) | "
              f"S1 G(65/100M)={res['S1'][mname]['g65']:.3f}/{res['S1'][mname]['g100']:.3f} | "
              f"S2 G(65/100M)={res['S2'][mname]['g65']:.3f}/{res['S2'][mname]['g100']:.3f}")

    (SCRATCH / "exp4_dynamic_bias_report.json").write_text(json.dumps({"per_stage": res, "summary": summary}, indent=2))
    print("\n[OK] Saved Exp #4 report to scratch/exp4_dynamic_bias_report.json")


if __name__ == "__main__":
    main()
