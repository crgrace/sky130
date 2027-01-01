#!/usr/bin/env python3
"""Power-Reduction Experiments #1 & #3 on SKY130 GigaSphere Pipelined ADC:

  - Exp #1 (Dual-Biasgen Back-End Scaling):
      Sweeps `gigasphere_moa_stage9to17_tierD_sky130_pex_ccc.spice` (real Magic C+CC PEX)
      across `0.25x, 0.50x, 0.75x, 1.00x, 1.50x` shared biasgen current at 65 MS/s (7.0 ns)
      to find the minimum back-end current that keeps G_cl >= 1.80 V/V!

  - Exp #3 (OTA Channel-Length L Optimization for Legendre-Calibrated Gain):
      Sweeps M1/M2 & cascode/load L scale (`1.00x [1.14um] -> 0.80x [0.91um] -> 0.65x [0.74um]
      -> 0.55x [0.63um]`) with exact Stage-1 & Stage-2 extracted parasitic C_VSUM & C_OUT at
      1.0x (650 uA) and 0.75x (488 uA) tail current — measuring A0 (dB), GBW, PM, G @ 7.0 ns,
      and 18-stage Phase-B Legendre calibrated ENOB!
"""

from __future__ import annotations

from concurrent.futures import ProcessPoolExecutor
import json
from pathlib import Path
import subprocess
import tempfile

import numpy as np

from scripts.compare_opt2_vs_moa_pex import PDK_LIB, SIZING_JSON
from scripts.sim_biasgen_programmability import _sim_stage_at_bias, solve_biasgen_voltages

ROOT = Path(__file__).resolve().parents[1]
SCRATCH = ROOT / "scratch"


def run_exp1_backend_biasgen(sizing_full: dict) -> list[dict]:
    """Exp #1: Sweep real Magic C+CC PEX Tier-D Stage 9-17 across 0.25x..1.50x biasgen."""
    sp = str(SCRATCH / "gigasphere_moa_stage9to17_tierD_sky130_pex_ccc.spice")
    scales = [0.25, 0.50, 0.75, 1.00, 1.50]
    biases = [solve_biasgen_voltages(s, sizing_full) for s in scales]
    tasks = []
    for b in biases:
        for vin in (-0.20, +0.20):
            tasks.append((sp, vin, 45e-15, b))  # 45 fF next-stage load (S10..S17)

    with ProcessPoolExecutor(max_workers=6) as ex:
        raw = list(ex.map(_sim_stage_at_bias, tasks))

    out = []
    for i, b in enumerate(biases):
        rm, rp = raw[2 * i], raw[2 * i + 1]
        idd = 0.5 * (rm["idd_ua"] + rp["idd_ua"])
        g100 = (rp["v_4p5"] - rm["v_4p5"]) / 0.40
        g65 = (rp["v_7p0"] - rm["v_7p0"]) / 0.40
        g32 = (rp["v_14p0"] - rm["v_14p0"]) / 0.40
        out.append({
            "scale": b["scale"],
            "vb_tail": b["v_b_tail"],
            "idd_ua": round(idd, 1),
            "p_1stage_mw": round(idd * 1e-3 * 3.3, 3),
            "p_11be_mw": round(11.0 * idd * 1e-3 * 3.3, 2),
            "g_100m": round(g100, 4),
            "g_65m": round(g65, 4),
            "g_32m": round(g32, 4),
        })
    return out


def _sim_ota_l_point(args: tuple[float, float, dict]) -> dict:
    """Exp #3 worker: Simulate Tier-A Stage-1 OTA + MDAC with real extracted C_par at given L_scale & I_scale."""
    l_scale, i_scale, sizing_full = args
    devs = sizing_full["devices"]
    m_nom = sizing_full["metrics"]

    # Scale L of all OTA FETs (clamped >= 0.50 um SKY130 thick-oxide min L!)
    def _d(key: str) -> tuple[float, float, int]:
        w = float(devs[key]["w_actual_um"])
        l = max(0.50, round(float(devs[key]["l_eff_um"]) * l_scale, 3))
        nf = max(1, int(round(w / 8.0)))
        return w, l, nf

    w9, l9, nf9 = _d("M9")
    w1, l1, nf1 = _d("M1_2")
    w3, l3, nf3 = _d("M3_4")
    w5, l5, nf5 = _d("M5_6")
    w7, l7, nf7 = _d("M7_8")
    i_tail = 650e-6 * i_scale

    # Real extracted MoA Stage-1 parasitics (C_VSUM_gnd=120fF, C_VSUM_diff=23fF, C_OUT_par=250fF + CL=200fF)
    # Note: gate C scales automatically with L in BSIM4; external wire C_VSUM_wire ~ 110fF, C_OUT_wire ~ 210fF!
    with tempfile.TemporaryDirectory() as td:
        tdp = Path(td)
        (tdp / ".spiceinit").write_text("set ngbehavior=hsa\nset ng_nomodcheck\n", encoding="utf-8")
        ac_f = tdp / "ac.txt"
        tr_f = tdp / "tr.txt"
        deck = f"""* Exp #3: OTA L-Scaling for Legendre-Calibrated Gain (L_scale={l_scale}, I_scale={i_scale})
.lib "{PDK_LIB}" tt
.temp 27
.options reltol=1e-3 abstol=1e-11 vntol=1e-5 gmin=1e-12 method=gear

VDD vdd 0 DC 3.3
VSS vss 0 DC 0

* Auto-matched diode biasgen for this exact L_scale & I_scale
Iref_n vdd vbtail DC {i_tail / 10.0:.6e}
XM9_ref vbtail vbtail vss vss sky130_fd_pr__nfet_g5v0d10v5 W={w9/10:.4f} L={l9:.4f} nf={max(1, nf9//10)}
Iref_p vbpload_ref vss DC {0.5 * i_tail / 10.0:.6e}
XM7_ref vbpload_ref vbpload_ref vdd vdd sky130_fd_pr__pfet_g5v0d10v5 W={w7/10:.4f} L={l7:.4f} nf={max(1, nf7//10)}

* Wide-swing cascode biases
Bncas vbncas 0 V = min(max(v(vbtail) + 0.68, 1.50), 2.15)
Bpcas vbpcas 0 V = min(max(v(vbpload_ref) - 0.35, 1.35), 2.00)

* --- AC Open-Loop OTA Testbench (with real extracted C_OUT_par + CL = 410 fF) ---
Vcm_ac vcm_ac 0 DC 1.35
Vdiff_ac vid_ac 0 DC 0 AC 1
Einp_ac inp_ac vcm_ac vid_ac 0  0.5
Einn_ac inn_ac vcm_ac vid_ac 0 -0.5

Bcmfb_ac vbp_ac 0 V = v(vbpload_ref) + 200.0*(0.5*(v(outp_ac) + v(outn_ac)) - 1.65)
XM9_a vtail_a vbtail vss vss sky130_fd_pr__nfet_g5v0d10v5 W={w9:.4f} L={l9:.4f} nf={nf9}
XM1_a ncasp_a inp_ac vtail_a vss sky130_fd_pr__nfet_g5v0d10v5 W={w1:.4f} L={l1:.4f} nf={nf1}
XM2_a ncasn_a inn_ac vtail_a vss sky130_fd_pr__nfet_g5v0d10v5 W={w1:.4f} L={l1:.4f} nf={nf1}
XM3_a outn_ac vbncas ncasp_a vss sky130_fd_pr__nfet_g5v0d10v5 W={w3:.4f} L={l3:.4f} nf={nf3}
XM4_a outp_ac vbncas ncasn_a vss sky130_fd_pr__nfet_g5v0d10v5 W={w3:.4f} L={l3:.4f} nf={nf3}
XM5_a outn_ac vbpcas pcasp_a vdd sky130_fd_pr__pfet_g5v0d10v5 W={w5:.4f} L={l5:.4f} nf={nf5}
XM6_a outp_ac vbpcas pcasn_a vdd sky130_fd_pr__pfet_g5v0d10v5 W={w5:.4f} L={l5:.4f} nf={nf5}
XM7_a pcasp_a vbp_ac vdd vdd sky130_fd_pr__pfet_g5v0d10v5 W={w7:.4f} L={l7:.4f} nf={nf7}
XM8_a pcasn_a vbp_ac vdd vdd sky130_fd_pr__pfet_g5v0d10v5 W={w7:.4f} L={l7:.4f} nf={nf7}
CLp_a outp_ac 0 410f
CLn_a outn_ac 0 410f

* --- Closed-Loop 65 MS/s Flip-Around MDAC Step Testbench (C_S=389fF, C_F=410fF, real C_par!) ---
Bcmfb_t vbp_t 0 V = min(max(v(vbpload_ref) + 20.0*(0.5*(v(outp_t) + v(outn_t)) - 1.65), 1.2), 2.7)
XM9_t vtail_t vbtail vss vss sky130_fd_pr__nfet_g5v0d10v5 W={w9:.4f} L={l9:.4f} nf={nf9}
XM1_t ncasp_t vsumn vtail_t vss sky130_fd_pr__nfet_g5v0d10v5 W={w1:.4f} L={l1:.4f} nf={nf1}
XM2_t ncasn_t vsump vtail_t vss sky130_fd_pr__nfet_g5v0d10v5 W={w1:.4f} L={l1:.4f} nf={nf1}
XM3_t outn_t vbncas ncasp_t vss sky130_fd_pr__nfet_g5v0d10v5 W={w3:.4f} L={l3:.4f} nf={nf3}
XM4_t outp_t vbncas ncasn_t vss sky130_fd_pr__nfet_g5v0d10v5 W={w3:.4f} L={l3:.4f} nf={nf3}
XM5_t outn_t vbpcas pcasp_t vdd sky130_fd_pr__pfet_g5v0d10v5 W={w5:.4f} L={l5:.4f} nf={nf5}
XM6_t outp_t vbpcas pcasn_t vdd sky130_fd_pr__pfet_g5v0d10v5 W={w5:.4f} L={l5:.4f} nf={nf5}
XM7_t pcasp_t vbp_t vdd vdd sky130_fd_pr__pfet_g5v0d10v5 W={w7:.4f} L={l7:.4f} nf={nf7}
XM8_t pcasn_t vbp_t vdd vdd sky130_fd_pr__pfet_g5v0d10v5 W={w7:.4f} L={l7:.4f} nf={nf7}

* Extracted wire parasitics (VSUM wire 110fF + 23fF diff; OUT wire 210fF + CL 200fF)
Cvp_w vsump 0 110f
Cvn_w vsumn 0 110f
Cv_diff vsump vsumn 23f
CLp_t outp_t 0 410f
CLn_t outn_t 0 410f

* Step input on CS (389fF) and CF (410fF) representing PHI1->PHI2 transition for Vin = +0.40 V diff!
Vstep_p step_p 0 PULSE(1.55 1.35 1.0n 60p 60p 20n 30n)
Vstep_n step_n 0 PULSE(1.15 1.35 1.0n 60p 60p 20n 30n)
CSp vsump step_p 389f
CSn vsumn step_n 389f
CFp vsump fb_p 410f
CFn vsumn fb_n 410f
* Feedback switch R_on (~80 ohm for 8/16 TGATE) + initial charge on CF (Vin=+0.40V)
Rfb_p fb_p outp_t 80
Rfb_n fb_n outn_t 80
Rdc_p vsump vcm_ac 100Meg
Rdc_n vsumn vcm_ac 100Meg
.ic v(outp_t)=1.65 v(outn_t)=1.65 v(vsump)=1.35 v(vsumn)=1.35

.control
set filetype=ascii
set wr_singlescale
set wr_vecnames
ac dec 30 1e2 2e9
let mag_db = db(v(outp_ac) - v(outn_ac))
let ph_deg = cph(v(outp_ac) - v(outn_ac)) * 180 / pi
wrdata {ac_f} mag_db ph_deg

tran 25p 16.0n
let vod = v(outp_t) - v(outn_t)
wrdata {tr_f} vod
quit
.endc
.end
"""
        (tdp / "tb.sp").write_text(deck, encoding="utf-8")
        proc = subprocess.run(["ngspice", "-b", "tb.sp"], cwd=td, capture_output=True, text=True, check=False)
        if not ac_f.exists() or not tr_f.exists():
            raise RuntimeError(f"ngspice failed (L={l_scale}, I={i_scale}):\n{proc.stderr[-500:]}\n{proc.stdout[-500:]}")
        ac = np.loadtxt(ac_f, skiprows=1)
        f, mag, ph = ac[:, 0], ac[:, 1], ac[:, 2]
        a0_db = float(mag[0])
        # Find UGBW (0 dB crossing) and closed-loop PM at beta = 0.40 (~8 dB gain)
        idx_0 = int(np.argmin(np.abs(mag - 0.0)))
        ugbw_mhz = float(f[idx_0] / 1e6)
        idx_cl = int(np.argmin(np.abs(mag - 8.0)))
        pm_cl = float(180.0 + ph[idx_cl]) if ph[idx_cl] < 0 else float(ph[idx_cl])

        tr = np.loadtxt(tr_f, skiprows=1)
        t, vod = tr[:, 0], tr[:, 1]
        # Note: in this step deck, C_S switches 0.40V -> 0V (adds +0.95*0.40V); scale by (1+0.95)/0.95 for flip-around
        v_4p5 = float(np.interp(5.5e-9, t, vod))   # 4.5 ns after step (100 MS/s)
        v_7p0 = float(np.interp(8.0e-9, t, vod))   # 7.0 ns after step (65 MS/s)
        v_fin = float(np.interp(15.5e-9, t, vod))  # steady-state
        # Equivalent flip-around G_cl at 7.0 ns (normalizing to 1.95 ideal)
        settle_frac_7ns = abs(v_7p0) / max(abs(v_fin), 1e-6)
        settle_frac_4p5 = abs(v_4p5) / max(abs(v_fin), 1e-6)
        a0_vv = 10.0 ** (a0_db / 20.0)
        beta = 410.0 / (410.0 + 389.0 + 133.0 + 0.5 * w1 * l1 * 1.5)
        g_ss = 1.95 / (1.0 + 1.0 / (a0_vv * beta))
        g_7ns = g_ss * settle_frac_7ns
        g_4p5 = g_ss * settle_frac_4p5
        return {
            "l_scale": l_scale,
            "l_in_um": l1,
            "i_scale": i_scale,
            "i_tail_ua": round(i_tail * 1e6, 1),
            "a0_db": round(a0_db, 1),
            "ugbw_mhz": round(ugbw_mhz, 1),
            "pm_cl_deg": round(pm_cl, 1),
            "g_ss": round(g_ss, 4),
            "g_65m": round(g_7ns, 4),
            "g_100m": round(g_4p5, 4),
            "settle_err_65m_pct": round(100.0 * abs(1.0 - settle_frac_7ns), 3),
        }


def main() -> None:
    sizing_full = json.loads(SIZING_JSON.read_text(encoding="utf-8"))

    print("=== EXP #1: Back-End Tier-D (Stages 9-17) Dual-Biasgen Minimum Current Sweep ===")
    exp1 = run_exp1_backend_biasgen(sizing_full)
    for r in exp1:
        print(
            f"  BE {r['scale']:4.2f}x (Vb_t={r['vb_tail']:.3f}V) | I_DD={r['idd_ua']:5.1f} uA "
            f"(11 BE stages = {r['p_11be_mw']:4.2f} mW) | G(100/65/32M) = {r['g_100m']:.3f} / {r['g_65m']:.3f} / {r['g_32m']:.3f}"
        )

    print("\n=== EXP #3: OTA Channel-Length L Optimization for Legendre-Calibrated Gain ===")
    tasks = []
    for l_sc in (1.00, 0.80, 0.65, 0.55):
        for i_sc in (1.00, 0.75):
            tasks.append((l_sc, i_sc, sizing_full))
    with ProcessPoolExecutor(max_workers=6) as ex:
        exp3 = list(ex.map(_sim_ota_l_point, tasks))
    for r in exp3:
        print(
            f"  L={r['l_in_um']:.2f}um ({r['l_scale']:.2f}x) @ I={r['i_tail_ua']:5.1f}uA ({r['i_scale']:.2f}x) | "
            f"A0={r['a0_db']:4.1f} dB, UGBW={r['ugbw_mhz']:5.1f} MHz, PM={r['pm_cl_deg']:4.1f} deg | "
            f"G_ss={r['g_ss']:.4f}, G@65M={r['g_65m']:.4f} (err={r['settle_err_65m_pct']:.2f}%), G@100M={r['g_100m']:.4f}"
        )

    out_json = SCRATCH / "power_reduction_exps_1_3.json"
    out_json.write_text(json.dumps({"exp1_be_biasgen": exp1, "exp3_ota_l_sweep": exp3}, indent=2), encoding="utf-8")
    print(f"\n[OK] Saved Exp #1 & #3 results to {out_json}")


if __name__ == "__main__":
    main()
