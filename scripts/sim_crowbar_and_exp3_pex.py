#!/usr/bin/env python3
"""Post-Layout Magic C+CC PEX Verification of:
  1. SUBADC (1.8V) + CTRL_M1M2 (3.3V) Static Crowbar Fix (I_VDD18 & I_VDDA3P3)
  2. Exp #3 OTA Channel-Length Scaling (L = 0.55x: L_in = 0.625 um, L_M9 = 0.50 um)
     on Stage 1 (Tier A), Stage 2 (Tier B), and Stage 9-17 (Tier D) across
     0.75x, 1.00x, 1.50x, 2.00x matched biasgen current at 32 / 65 / 100 MS/s!
"""

from __future__ import annotations

from concurrent.futures import ProcessPoolExecutor
import json
from pathlib import Path
import subprocess
import tempfile

import numpy as np

from scripts.compare_opt2_vs_moa_pex import PDK_LIB, SIZING_JSON, analyze_pex_netlist, read_subckt_header
from scripts.sim_biasgen_programmability import _sim_stage_at_bias

ROOT = Path(__file__).resolve().parents[1]
SCRATCH = ROOT / "scratch"


def solve_biasgen_lscaled(scale: float, sizing_full: dict, l_scale: float = 0.55) -> dict:
    """Solve diode-connected SKY130 biasgen voltages matching L-scaled OTA (l_scale=0.55)."""
    devs = sizing_full["devices"]
    m_nom = sizing_full["metrics"]
    i_tail_target = 650e-6 * scale
    i_branch = 0.5 * i_tail_target

    def _sl(key: str) -> float:
        return max(0.50, round(round(float(devs[key]["l_eff_um"]) * l_scale / 0.005) * 0.005, 4))

    l_tail = _sl("M9")
    w_tail = float(devs["M9"]["w_actual_um"]) / 10.0
    l_pload = _sl("M7_8")
    w_pload = float(devs["M7_8"]["w_actual_um"]) / 10.0

    dv_ncas = (m_nom["v_b_ncas"] - m_nom["v_b_tail"]) * np.sqrt(scale)
    dv_pcas = (m_nom["v_b_pload"] - m_nom["v_b_pcas"]) * np.sqrt(scale)

    with tempfile.TemporaryDirectory() as td:
        tdp = Path(td)
        (tdp / ".spiceinit").write_text("set ngbehavior=hsa\nset ng_nomodcheck\n", encoding="utf-8")
        out_f = tdp / "op.txt"
        deck = f"""* L-scaled SKY130 Shared Biasgen Mirror OP (scale={scale:.2f}x, l_scale={l_scale})
.lib "{PDK_LIB}" tt
.temp 27
VDD vdd 0 DC 3.3
VSS vss 0 DC 0
Iref_n vdd vb_tail DC {i_tail_target / 10.0:.6e}
XM9_ref vb_tail vb_tail vss vss sky130_fd_pr__nfet_g5v0d10v5 W={w_tail:.4f} L={l_tail:.4f} nf={max(1, int(round(w_tail/4.0)))}
Iref_p vb_pload vss DC {i_branch / 10.0:.6e}
XM7_ref vb_pload vb_pload vdd vdd sky130_fd_pr__pfet_g5v0d10v5 W={w_pload:.4f} L={l_pload:.4f} nf={max(1, int(round(w_pload/4.0)))}
.control
op
print v(vb_tail) v(vb_pload) > {out_f}
quit
.endc
.end
"""
        (tdp / "bg.sp").write_text(deck, encoding="utf-8")
        subprocess.run(["ngspice", "-b", "bg.sp"], cwd=td, capture_output=True, text=True, check=True)
        vb_tail, vb_pload = m_nom["v_b_tail"], m_nom["v_b_pload"]
        for ln in out_f.read_text().splitlines():
            if "v(vb_tail)" in ln and "=" in ln:
                vb_tail = float(ln.split("=")[1].strip())
            elif "v(vb_pload)" in ln and "=" in ln:
                vb_pload = float(ln.split("=")[1].strip())
        vb_ncas = float(np.clip(vb_tail + dv_ncas, 1.45, 2.30))
        vb_pcas = float(np.clip(vb_pload - dv_pcas, 1.15, 2.05))
        return {
            "scale": scale,
            "v_b_tail": round(vb_tail, 5),
            "v_b_ncas": round(vb_ncas, 5),
            "v_b_pcas": round(vb_pcas, 5),
            "v_b_pload": round(vb_pload, 5),
        }


def check_crowbar_dc(sp: Path, bias_0p25: dict) -> dict:
    """Measure static I(VDDA3P3) and I(VDD18) during CLK=0 reset on real C+CC PEX."""
    subckt_name, ports = read_subckt_header(sp)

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
        out_f = tdp / "tr.txt"
        # Pulse CLK briefly at t=1ns (0->1.8V->0) so LSLO/LSHI latch cleanly, then measure static I at t=8ns (CLK=0)!
        deck = f"""* Crowbar Static Current Verification ({subckt_name}, CLK=0 reset after latch)
.lib "{PDK_LIB}" tt
.temp 27
.options reltol=1e-3 abstol=1e-11 vntol=1e-5 gmin=1e-12
.include "{sp.resolve()}"
VDD vdd 0 DC 3.3
VDD18 vdd18 0 DC 1.8
VSS vss 0 DC 0
Vb_tail vbtail 0 DC {bias_0p25['v_b_tail']:.5f}
Vb_ncas vbncas 0 DC {bias_0p25['v_b_ncas']:.5f}
Vb_pcas vbpcas 0 DC {bias_0p25['v_b_pcas']:.5f}
Vb_ref vbref 0 DC {bias_0p25['v_b_pload']:.5f}
Vbp vbpload 0 DC {bias_0p25['v_b_pload']:.5f}
V_vcmo vcmo 0 DC 1.65
V_vcm vcm 0 DC 1.35
V_vrefp vrefp 0 DC 1.85
V_vrefn vrefn 0 DC 0.85
V_reflo ref_lo 0 DC 1.225
V_refhi ref_hi 0 DC 1.475
Vinp vinp 0 DC 1.45
Vinn vinn 0 DC 1.25
Vphi1 phi1 0 DC 0
Vphi1b phi1b 0 DC 3.3
Vphi1e phi1e 0 DC 0
Vphi1eb phi1eb 0 DC 3.3
Vphi2 phi2 0 DC 3.3
Vphi2b phi2b 0 DC 0
Vclk_c clk_c 0 PULSE(0 1.8 1.0n 50p 50p 2.0n 20n)
Vforce_cm force_cm 0 DC 3.3
Vcal_en cal_en 0 DC 0
Vcal_sel cal_sel 0 DC 0
Vmcal_en mcal_en 0 DC 0
XDUT {' '.join(mapped)} {subckt_name}
.control
set filetype=ascii
set wr_singlescale
set wr_vecnames
tran 50p 10.0n uic
let i33 = -i(VDD)
let i18 = -i(VDD18)
wrdata {out_f} i33 i18 v(outp_lo) v(outn_lo)
quit
.endc
.end
"""
        (tdp / "tb.sp").write_text(deck, encoding="utf-8")
        subprocess.run(["ngspice", "-b", "tb.sp"], cwd=td, capture_output=True, text=True, check=True)
        arr = np.loadtxt(out_f, skiprows=1)
        t = arr[:, 0]
        mask = (t >= 6.0e-9) & (t <= 9.5e-9)
        return {
            "i_vdda3p3_ua": round(float(np.mean(arr[mask, 1]) * 1e6), 2),
            "i_vdd18_ua": round(float(np.mean(arr[mask, 2]) * 1e6), 3),
            "v_outp_lo_reset": round(float(np.mean(arr[mask, 3])), 4),
            "v_outn_lo_reset": round(float(np.mean(arr[mask, 4])), 4),
        }


def main() -> None:
    s = json.loads(SIZING_JSON.read_text(encoding="utf-8"))
    sp_s1 = SCRATCH / "gigasphere_moa_stage1_tierA_sky130_pex_ccc.spice"
    sp_s2 = SCRATCH / "gigasphere_moa_stage2_tierB_sky130_pex_ccc.spice"
    sp_td = SCRATCH / "gigasphere_moa_stage9to17_tierD_sky130_pex_ccc.spice"

    print("=== 1. CROWBAR FIX VERIFICATION (Tier-D @ 0.25x OTA bias, CLK=0 reset) ===")
    b025 = solve_biasgen_lscaled(0.25, s, l_scale=0.55)
    cb = check_crowbar_dc(sp_td, b025)
    print(f"  Tier-D (0.25x): I(VDDA3P3) = {cb['i_vdda3p3_ua']:.2f} uA (was 532.1 uA!), "
          f"I(VDD18) = {cb['i_vdd18_ua']:.3f} uA (was ~1240 uA!), "
          f"OUTP/N_LO_rst = {cb['v_outp_lo_reset']:.4f}/{cb['v_outn_lo_reset']:.4f} V")

    print("\n=== 2. EXP #3 (L=0.55x) + CROWBAR FIX: STAGE 1, STAGE 2, TIER-D C+CC PEX SWEEP ===")
    scales = [0.75, 1.00, 1.50, 2.00]
    biases = [solve_biasgen_lscaled(sc, s, l_scale=0.55) for sc in scales]

    tasks = []
    meta = []
    for st_name, sp, cl in [("S1_TierA", sp_s1, 200e-15), ("S2_TierB", sp_s2, 200e-15), ("S9_TierD", sp_td, 45e-15)]:
        for b in biases:
            for vin in (-0.20, +0.20):
                tasks.append((str(sp), vin, cl, b))
            meta.append((st_name, b))

    with ProcessPoolExecutor(max_workers=6) as ex:
        raw = list(ex.map(_sim_stage_at_bias, tasks))

    results: dict[str, list[dict]] = {"S1_TierA": [], "S2_TierB": [], "S9_TierD": []}
    for i, (st_name, b) in enumerate(meta):
        rm, rp = raw[2 * i], raw[2 * i + 1]
        idd = 0.5 * (rm["idd_ua"] + rp["idd_ua"])
        g100 = (rp["v_4p5"] - rm["v_4p5"]) / 0.40
        g65 = (rp["v_7p0"] - rm["v_7p0"]) / 0.40
        g32 = (rp["v_14p0"] - rm["v_14p0"]) / 0.40
        rec = {
            "scale": b["scale"],
            "vb_tail": b["v_b_tail"],
            "idd_ua": round(idd, 1),
            "g_100m": round(g100, 4),
            "g_65m": round(g65, 4),
            "g_32m": round(g32, 4),
        }
        results[st_name].append(rec)
        print(f"  {st_name:8s} @ {b['scale']:4.2f}x (Vb={b['v_b_tail']:.3f}V) | I_DD={idd:6.1f} uA | "
              f"G(100/65/32M) = {g100:.3f} / {g65:.3f} / {g32:.3f}")

    # Compute 18-stage analog power (1x S1 + 2x S2 + 3x S4to6[0.35x] + 11x S9[0.15x])
    print("\n=== 3. 18-STAGE ANALOG POWER SUMMARY (mW @ 3.3V) ===")
    p_summary = []
    for idx, sc in enumerate(scales):
        i_s1 = results["S1_TierA"][idx]["idd_ua"]
        i_s2 = results["S2_TierB"][idx]["idd_ua"]
        i_td = results["S9_TierD"][idx]["idd_ua"]
        i_s4 = 0.70 * i_s2  # Tier-C (0.35x / 0.50x = 0.70x of Tier-B)
        i_tot_ua = i_s1 + 2 * i_s2 + 3 * i_s4 + 11 * i_td
        p_mw = i_tot_ua * 1e-3 * 3.3
        p_summary.append({"scale": sc, "i_tot_ma": round(i_tot_ua / 1000.0, 2), "p_18st_mw": round(p_mw, 2)})
        print(f"  Bias {sc:4.2f}x: I_tot = {i_tot_ua/1000:.2f} mA -> P_18stage = {p_mw:.2f} mW "
              f"| S1 G@65M={results['S1_TierA'][idx]['g_65m']:.3f}, S2 G@65M={results['S2_TierB'][idx]['g_65m']:.3f}, TD G@65M={results['S9_TierD'][idx]['g_65m']:.3f}")

    # Also log PEX capacitances on S1 & S2
    caps = {}
    for tag, sp in (("S1_TierA", sp_s1), ("S2_TierB", sp_s2)):
        n = analyze_pex_netlist(sp)["nodes"]
        caps[tag] = {k: round(n[k]["c_tot_ff"], 1) for k in ("OUTP", "OUTN", "VSUM_P", "VSUM_N")}
    print("\n=== 4. NEW PEX CAPACITANCES (Exp #3 L=0.55x + Exp #5) ===")
    print(" ", caps)

    out_p = SCRATCH / "crowbar_and_exp3_pex_report.json"
    out_p.write_text(json.dumps({"crowbar_check": cb, "sweep": results, "power_18st": p_summary, "caps": caps}, indent=2))
    print(f"\n[OK] Saved full report to {out_p}")


if __name__ == "__main__":
    main()
