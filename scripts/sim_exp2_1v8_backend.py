#!/usr/bin/env python3
"""Exp #2 Post-Layout Magic C+CC PEX Benchmark:
  1.8 V Thin-Oxide Tier-D (`gigasphere_moa_stage9to17_tierD_1v8_sky130_pex_ccc.spice`)
  vs
  3.3 V Thick-Oxide Tier-D (`gigasphere_moa_stage9to17_tierD_sky130_pex_ccc.spice`, L=0.55x)
across 40 uA, 60 uA, 80 uA, 120 uA tail current at 100 / 65 / 32 MS/s!
"""

from __future__ import annotations

from concurrent.futures import ProcessPoolExecutor
import json
from pathlib import Path
import subprocess
import tempfile

import numpy as np

from scripts.compare_opt2_vs_moa_pex import PDK_LIB, analyze_pex_netlist, read_subckt_header

ROOT = Path(__file__).resolve().parents[1]
SCRATCH = ROOT / "scratch"


def solve_1v8_bias(i_tail_ua: float) -> dict:
    """Solve matched 1.8V thin-oxide diode biasgen voltages (M9: 16/0.30, M7: 32/0.30)."""
    i_t = i_tail_ua * 1e-6
    with tempfile.TemporaryDirectory() as td:
        tdp = Path(td)
        (tdp / ".spiceinit").write_text("set ngbehavior=hsa\nset ng_nomodcheck\n", encoding="utf-8")
        op_f = tdp / "op.txt"
        deck = f"""* 1.8V Thin-Oxide Biasgen Mirror OP (I_tail={i_tail_ua}uA)
.lib "{PDK_LIB}" tt
.temp 27
VDD18 vdd 0 DC 1.8
VSS vss 0 DC 0
Iref_n vdd vbtail DC {i_t / 4.0:.6e}
XM9_ref vbtail vbtail vss vss sky130_fd_pr__nfet_01v8 W=4.0 L=0.30 nf=2
Iref_p vbpload vss DC {0.5 * i_t / 4.0:.6e}
XM7_ref vbpload vbpload vdd vdd sky130_fd_pr__pfet_01v8 W=8.0 L=0.30 nf=2
.control
op
print v(vbtail) v(vbpload) > {op_f}
quit
.endc
.end
"""
        (tdp / "bg.sp").write_text(deck, encoding="utf-8")
        subprocess.run(["ngspice", "-b", "bg.sp"], cwd=td, capture_output=True, text=True, check=True)
        vb_t, vb_p = 0.75, 0.81
        for ln in op_f.read_text().splitlines():
            if "v(vbtail)" in ln and "=" in ln:
                vb_t = float(ln.split("=")[1].strip())
            elif "v(vbpload)" in ln and "=" in ln:
                vb_p = float(ln.split("=")[1].strip())
        return {
            "i_tail_ua": i_tail_ua,
            "vb_tail": round(vb_t, 5),
            "vb_ncas": round(float(np.clip(vb_t + 0.35, 0.90, 1.35)), 5),
            "vb_pcas": round(float(np.clip(vb_p - 0.35, 0.30, 0.75)), 5),
            "vb_pload": round(vb_p, 5),
        }


def _sim_1v8_stage(args: tuple[str, float, float, dict]) -> dict:
    sp_str, vin_diff, cl_f, b = args
    sp = Path(sp_str).resolve()
    subckt_name, ports = read_subckt_header(sp)

    def _pn(p: str) -> str:
        u = p.upper()
        m = {
            "VSSA": "vss", "VDD18": "vdd18",
            "VIN_P": "vinp", "VIN_N": "vinn", "OUTP": "outp", "OUTN": "outn",
            "VB_TAIL": "vbtail", "VB_NCAS": "vbncas", "VB_PCAS": "vbpcas",
            "VB_PLOAD": "vbpload", "VB_REF": "vbref", "VCMO": "vcmo",
            "VREFP": "vrefp", "VREFN": "vrefn", "VCM": "vcm",
            "REF_LO": "ref_lo", "REF_HI": "ref_hi",
            "PHI1": "phi1", "PHI1B": "phi1b", "PHI1E": "phi1e", "PHI1EB": "phi1eb",
            "PHI2": "phi2", "PHI2B": "phi2b", "CLK": "clk_c", "FORCE_CM": "force_cm",
            "OUTP_LO": "outp_lo", "OUTN_LO": "outn_lo", "OUTP_HI": "outp_hi", "OUTN_HI": "outn_hi",
        }
        return m.get(u, f"nc_{u}")

    mapped = [_pn(p) for p in ports]
    with tempfile.TemporaryDirectory() as td:
        tdp = Path(td)
        (tdp / ".spiceinit").write_text("set ngbehavior=hsa\nset ng_nomodcheck\n", encoding="utf-8")
        tr_f = tdp / "tr.txt"
        deck = f"""* Exp #2: 1.8V Thin-Oxide Tier-D PEX Sim (I_tail={b['i_tail_ua']}uA, Vin={vin_diff:+.3f}V)
.lib "{PDK_LIB}" tt
.temp 27
.options reltol=1e-3 abstol=1e-11 vntol=1e-5 gmin=1e-12
.include "{sp}"

VDD18 vdd18 0 DC 1.8
VSS   vss   0 DC 0

Vb_tail vbtail 0 DC {b['vb_tail']:.5f}
Vb_ncas vbncas 0 DC {b['vb_ncas']:.5f}
Vb_pcas vbpcas 0 DC {b['vb_pcas']:.5f}
Vb_ref  vbref  0 DC {b['vb_pload']:.5f}
V_vcmo  vcmo   0 DC 0.90
V_vcm   vcm    0 DC 0.90
V_vrefp vrefp  0 DC 1.25
V_vrefn vrefn  0 DC 0.55
V_reflo ref_lo 0 DC 0.8125
V_refhi ref_hi 0 DC 0.9875

Bcmfb vbp_raw 0 V = min(max({b['vb_pload']:.5f} + 8.0*(0.5*(v(outp) + v(outn)) - 0.90), 0.35), 1.45)
Rcmfb vbp_raw vbpload 100

Vinp vinp 0 DC {0.90 + 0.5 * vin_diff:.5f}
Vinn vinn 0 DC {0.90 - 0.5 * vin_diff:.5f}

Vphi1   phi1   0 PULSE(0   1.8 8.0n 50p 50p 7.8n 50.0n)
Vphi1b  phi1b  0 PULSE(1.8 0   8.0n 50p 50p 7.8n 50.0n)
Vphi1e  phi1e  0 PULSE(0   1.8 8.0n 50p 50p 7.6n 50.0n)
Vphi1eb phi1eb 0 PULSE(1.8 0   8.0n 50p 50p 7.6n 50.0n)
Vphi2   phi2   0 PULSE(1.8 0   7.8n 50p 50p 8.2n 50.0n)
Vphi2b  phi2b  0 PULSE(0   1.8 7.8n 50p 50p 8.2n 50.0n)
Vclk_c  clk_c  0 PULSE(0   1.8 1.0n 50p 50p 2.0n 50.0n)
Vforce_cm force_cm 0 DC 1.8

.ic v(vbpload)={b['vb_pload']:.5f} v(outp)=0.90 v(outn)=0.90
XDUT {' '.join(mapped)} {subckt_name}
CLp outp 0 {cl_f:.4e}
CLn outn 0 {cl_f:.4e}

.control
set filetype=ascii
set wr_singlescale
set wr_vecnames
tran 40p 31.0n uic
let vod = v(outp) - v(outn)
let idd = -i(VDD18)
wrdata {tr_f} vod idd
quit
.endc
.end
"""
        (tdp / "tb.sp").write_text(deck, encoding="utf-8")
        proc = subprocess.run(["ngspice", "-b", "tb.sp"], cwd=td, capture_output=True, text=True, check=False)
        if proc.returncode != 0 or not tr_f.exists():
            raise RuntimeError(f"ngspice failed: {proc.stderr[-400:]}")
        arr = np.loadtxt(tr_f, skiprows=1)
        t, vod, idd = arr[:, 0], arr[:, 1], arr[:, 2]
        return {
            "v_4p5": float(np.interp(20.5e-9, t, vod)),
            "v_7p0": float(np.interp(23.0e-9, t, vod)),
            "v_14p0": float(np.interp(30.0e-9, t, vod)),
            "idd_ua": float(np.mean(idd[(t >= 22e-9) & (t <= 29e-9)]) * 1e6),
        }


def main() -> None:
    sp_18 = SCRATCH / "gigasphere_moa_stage9to17_tierD_1v8_sky130_pex_ccc.spice"
    sp_33 = SCRATCH / "gigasphere_moa_stage9to17_tierD_sky130_pex_ccc.spice"

    c18 = analyze_pex_netlist(sp_18)["nodes"]
    c33 = analyze_pex_netlist(sp_33)["nodes"]
    print("=== 1. PEX CAPACITANCE COMPARISON: 3.3V Tier-D vs 1.8V Thin-Oxide Tier-D ===")
    cap_cmp = {}
    for k in ("OUTP", "OUTN", "VSUM_P", "VSUM_N"):
        v33, v18 = round(c33[k]["c_tot_ff"], 1), round(c18[k]["c_tot_ff"], 1)
        cap_cmp[k] = {"c_3v3_ff": v33, "c_1v8_ff": v18, "delta_pct": round(100.0 * (v18 - v33) / v33, 1)}
        print(f"  {k:8s}: 3.3V = {v33:5.1f} fF  ->  1.8V = {v18:5.1f} fF  ({cap_cmp[k]['delta_pct']:+5.1f}%)")

    print("\n=== 2. 1.8V THIN-OXIDE TIER-D (80fF MIM) C+CC PEX TRANSIENT SWEEP (60..160 uA @ 1.8V) ===")
    currents = [60.0, 80.0, 120.0, 160.0]
    biases = [solve_1v8_bias(ic) for ic in currents]
    tasks = [(str(sp_18), vin, 85e-15, b) for b in biases for vin in (-0.15, +0.15)]
    with ProcessPoolExecutor(max_workers=6) as ex:
        raw = list(ex.map(_sim_1v8_stage, tasks))

    rows = []
    for i, b in enumerate(biases):
        rm, rp = raw[2 * i], raw[2 * i + 1]
        idd = 0.5 * (rm["idd_ua"] + rp["idd_ua"])
        p1 = idd * 1e-3 * 1.8
        p11 = 11.0 * p1
        g100 = (rp["v_4p5"] - rm["v_4p5"]) / 0.30
        g65 = (rp["v_7p0"] - rm["v_7p0"]) / 0.30
        g32 = (rp["v_14p0"] - rm["v_14p0"]) / 0.30
        rec = {
            "i_nom_ua": b["i_tail_ua"],
            "idd_ua": round(idd, 1),
            "p_1st_mw": round(p1, 3),
            "p_11be_mw": round(p11, 2),
            "g_100m": round(g100, 4),
            "g_65m": round(g65, 4),
            "g_32m": round(g32, 4),
        }
        rows.append(rec)
        print(f"  1.8V @ {b['i_tail_ua']:5.1f}uA (I_DD={idd:5.1f}uA, P_1st={p1:.3f}mW, 11x={p11:.2f}mW) | "
              f"G(100/65/32M) = {g100:.3f} / {g65:.3f} / {g32:.3f}")

    out_p = SCRATCH / "exp2_1v8_backend_report.json"
    out_p.write_text(json.dumps({"caps": cap_cmp, "sweep_1v8": rows}, indent=2), encoding="utf-8")
    print(f"\n[OK] Saved Exp #2 report to {out_p}")


if __name__ == "__main__":
    main()
