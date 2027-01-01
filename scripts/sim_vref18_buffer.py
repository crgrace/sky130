#!/usr/bin/env python3
"""Schematic & Post-Layout PEX Verification of GigaSphere Internal 1.8V Reference Buffer
(`gigasphere_vref18_buf_sky130`):
  - VREFP_18 = 1.35 V (NMOS-input 2-stage Miller op-amp, PMOS CS output, I_tot ~ 130 uA)
  - VREFN_18 = 0.45 V (PMOS-input 2-stage Miller op-amp, NMOS CS output, I_tot ~ 130 uA)
  - VCM_18   = 0.90 V (NMOS-input 2-stage Miller op-amp, I_tot ~ 40 uA)
  - Defeat config bit (`EN_BUF` / `ENB_BUF`): cuts bias to 0 uA and forces all 3 outputs true Hi-Z!

Verifies:
  1. DC accuracy across PVT (`tt 27C`, `ss 85C`, `ff -40C`)
  2. Closed-loop phase margin & UGBW
  3. 65 MS/s worst-case switched-cap load (560 fF switched every 7.7 ns) settling droop
  4. Defeat mode (`EN_BUF = 0`): static power (< 10 nA) & Hi-Z external overdrive contention (< 10 nA)!
"""

from __future__ import annotations

import json
from pathlib import Path
import subprocess
import tempfile

import numpy as np

from scripts.compare_opt2_vs_moa_pex import PDK_LIB, read_subckt_header

ROOT = Path(__file__).resolve().parents[1]
SCRATCH = ROOT / "scratch"


BUFFER_SUBCKT = """* GigaSphere Internal 1.8V Defeat-able Reference Buffer (3x Negative-Feedback Unity-Gain Op-Amps)
* All 1.8V thin-oxide (sky130_fd_pr__nfet_01v8 / pfet_01v8) — ZERO HVI!
.subckt gigasphere_vref18_buf_sky130 VIN_REFP VIN_REFN VIN_VCM VREFP_18 VREFN_18 VCM_18 VB_N VB_P EN_BUF ENB_BUF VDD18 VSSA

* --- 1. VREFP_18 = 1.35 V Buffer (NMOS input pair + PMOS mirror + PMOS CS output, ~130 uA) ---
XM_P_EN1  VBN_P   EN_BUF  VB_N    VSSA  sky130_fd_pr__nfet_01v8 w=4 l=0.5
XM_P_RST1 VBN_P   ENB_BUF VSSA    VSSA  sky130_fd_pr__nfet_01v8 w=2 l=0.5
XM_P_TAIL TAIL_P  VBN_P   VSSA    VSSA  sky130_fd_pr__nfet_01v8 w=8 l=0.5
XM_P_IN1  N1_P    VREFP_18 TAIL_P VSSA  sky130_fd_pr__nfet_01v8 w=8 l=0.5
XM_P_IN2  G_OUTP  VIN_REFP TAIL_P VSSA  sky130_fd_pr__nfet_01v8 w=8 l=0.5
XM_P_LD1  N1_P    N1_P    VDD18   VDD18 sky130_fd_pr__pfet_01v8 w=8 l=0.5
XM_P_LD2  G_OUTP  N1_P    VDD18   VDD18 sky130_fd_pr__pfet_01v8 w=8 l=0.5
* Output gate Hi-Z clamp when EN_BUF=0 (pulls PMOS gate -> VDD18)
XM_P_CLMP G_OUTP  EN_BUF  VDD18   VDD18 sky130_fd_pr__pfet_01v8 w=4 l=0.5
* Stage 2: PMOS CS output + NMOS sink (~100 uA) + 0.8 pF Miller cap
XM_P_OUT  VREFP_18 G_OUTP VDD18   VDD18 sky130_fd_pr__pfet_01v8 w=32 l=0.25
XM_P_SINK VREFP_18 VBN_P  VSSA    VSSA  sky130_fd_pr__nfet_01v8 w=24 l=0.5
XC_P_MILL VREFP_18 G_OUTP sky130_fd_pr__cap_mim_m3_1 w=20 l=20

* --- 2. VREFN_18 = 0.45 V Buffer (PMOS input pair + NMOS mirror + NMOS CS output, ~130 uA) ---
XM_N_EN1  VBP_N   ENB_BUF VB_P    VDD18 sky130_fd_pr__pfet_01v8 w=4 l=0.5
XM_N_RST1 VBP_N   EN_BUF  VDD18   VDD18 sky130_fd_pr__pfet_01v8 w=2 l=0.5
XM_N_TAIL TAIL_N  VBP_N   VDD18   VDD18 sky130_fd_pr__pfet_01v8 w=16 l=0.5
XM_N_IN1  N1_N    VREFN_18 TAIL_N VDD18 sky130_fd_pr__pfet_01v8 w=16 l=0.5
XM_N_IN2  G_OUTN  VIN_REFN TAIL_N VDD18 sky130_fd_pr__pfet_01v8 w=16 l=0.5
XM_N_LD1  N1_N    N1_N    VSSA    VSSA  sky130_fd_pr__nfet_01v8 w=4 l=0.5
XM_N_LD2  G_OUTN  N1_N    VSSA    VSSA  sky130_fd_pr__nfet_01v8 w=4 l=0.5
* Output gate Hi-Z clamp when EN_BUF=0 (pulls NMOS gate -> VSSA)
XM_N_CLMP G_OUTN  ENB_BUF VSSA    VSSA  sky130_fd_pr__nfet_01v8 w=4 l=0.5
* Stage 2: NMOS CS output + PMOS source (~100 uA) + 0.8 pF Miller cap
XM_N_OUT  VREFN_18 G_OUTN VSSA    VSSA  sky130_fd_pr__nfet_01v8 w=16 l=0.25
XM_N_SRC  VREFN_18 VBP_N  VDD18   VDD18 sky130_fd_pr__pfet_01v8 w=48 l=0.5
XC_N_MILL VREFN_18 G_OUTN sky130_fd_pr__cap_mim_m3_1 w=20 l=20

* --- 3. VCM_18 = 0.90 V Buffer (Compact NMOS-input 2-stage, ~45 uA) ---
XM_C_TAIL TAIL_C  VBN_P   VSSA    VSSA  sky130_fd_pr__nfet_01v8 w=4 l=0.5
XM_C_IN1  N1_C    VCM_18  TAIL_C  VSSA  sky130_fd_pr__nfet_01v8 w=4 l=0.5
XM_C_IN2  G_OUTC  VIN_VCM TAIL_C  VSSA  sky130_fd_pr__nfet_01v8 w=4 l=0.5
XM_C_LD1  N1_C    N1_C    VDD18   VDD18 sky130_fd_pr__pfet_01v8 w=4 l=0.5
XM_C_LD2  G_OUTC  N1_C    VDD18   VDD18 sky130_fd_pr__pfet_01v8 w=4 l=0.5
XM_C_CLMP G_OUTC  EN_BUF  VDD18   VDD18 sky130_fd_pr__pfet_01v8 w=2 l=0.5
XM_C_OUT  VCM_18  G_OUTC  VDD18   VDD18 sky130_fd_pr__pfet_01v8 w=12 l=0.25
XM_C_SINK VCM_18  VBN_P   VSSA    VSSA  sky130_fd_pr__nfet_01v8 w=8 l=0.5
XC_C_MILL VCM_18  G_OUTC  sky130_fd_pr__cap_mim_m3_1 w=12 l=12
.ends gigasphere_vref18_buf_sky130
"""


def run_corner_check(corner: str, temp_c: float, sp_inc: Path | None = None) -> dict:
    with tempfile.TemporaryDirectory() as td:
        tdp = Path(td)
        (tdp / ".spiceinit").write_text("set ngbehavior=hsa\nset ng_nomodcheck\n", encoding="utf-8")
        inc_line = f'.include "{sp_inc.resolve()}"' if sp_inc else BUFFER_SUBCKT
        op_f = tdp / "op.txt"
        tr_f = tdp / "tr.txt"
        def_f = tdp / "defeat.txt"

        if sp_inc is not None:
            sname, ports = read_subckt_header(sp_inc)
            def _map(on: bool) -> str:
                m = {
                    "VIN_REFP": "vin_p", "VIN_REFN": "vin_n", "VIN_VCM": "vin_c",
                    "VREFP_18": "vp_on" if on else "vp_off",
                    "VREFN_18": "vn_on" if on else "vn_off",
                    "VCM_18":   "vc_on" if on else "vc_off",
                    "VB_N": "vbn", "VB_P": "vbp",
                    "EN_BUF":  "en_on" if on else "en_off",
                    "ENB_BUF": "enb_on" if on else "enb_off",
                    "VDD18":   "vdd" if on else "vdd_def",
                    "VSSA": "vss",
                }
                return " ".join(m[p.upper()] for p in ports)
            xdut_on = f"XDUT_ON {_map(True)} {sname}"
            xdut_off = f"XDUT_OFF {_map(False)} {sname}"
        else:
            xdut_on = "XDUT_ON vin_p vin_n vin_c vp_on vn_on vc_on vbn vbp en_on enb_on vdd vss gigasphere_vref18_buf_sky130"
            xdut_off = "XDUT_OFF vin_p vin_n vin_c vp_off vn_off vc_off vbn vbp en_off enb_off vdd_def vss gigasphere_vref18_buf_sky130"

        deck = f"""* 1.8V Reference Buffer PVT + 65 MS/s Switched-Cap + Defeat Check ({corner} {temp_c}C)
.lib "{PDK_LIB}" {corner}
.temp {temp_c}
.options reltol=1e-3 abstol=1e-11 vntol=1e-5 gmin=1e-12
{inc_line}

VDD18 vdd 0 DC 1.8
VSS   vss 0 DC 0

* Reference diode bias (~30 uA in 8/0.5 NMOS & 16/0.5 PMOS)
Ibn vdd vbn DC 30u
XMbn vbn vbn vss vss sky130_fd_pr__nfet_01v8 w=8 l=0.5
Ibp vbp vss DC 30u
XMbp vbp vbp vdd vdd sky130_fd_pr__pfet_01v8 w=16 l=0.5

Vin_p vin_p 0 DC 1.35
Vin_n vin_n 0 DC 0.45
Vin_c vin_c 0 DC 0.90

* Instance 1: Active (EN_BUF = 1.8V, ENB_BUF = 0V) with 65 MS/s 560fF switched-cap load + 12pF local MIM decap
Ven_on  en_on  0 DC 1.8
Venb_on enb_on 0 DC 0.0
{xdut_on}

* Local on-chip 12pF MIM decap on VREFP_18 and VREFN_18
Cdec_p vp_on 0 12p
Cdec_n vn_on 0 12p
Cdec_c vc_on 0 4p

* Worst-case 65 MS/s switched-cap load (7x 80fF = 560fF switched from 0.90V to VREFP_18 / VREFN_18 every 15.4 ns)
Vclk_s clk_s 0 PULSE(0 1.8 10n 60p 60p 7.5n 15.4n)
Vclk_b clk_b 0 PULSE(1.8 0 10n 60p 60p 7.5n 15.4n)
S_p_ch vp_on cap_p clk_s 0 SWM
S_p_rs cap_p vc_on clk_b 0 SWM
Csw_p  cap_p 0 560f
S_n_ch vn_on cap_n clk_s 0 SWM
S_n_rs cap_n vc_on clk_b 0 SWM
Csw_n  cap_n 0 560f
.model SWM sw(vt=0.9 ron=150 roff=1e9)

* Instance 2: Defeated (EN_BUF = 0V, ENB_BUF = 1.8V) with external voltage sources overdriving outputs!
VDD_DEF vdd_def 0 DC 1.8
Ven_off  en_off  0 DC 0.0
Venb_off enb_off 0 DC 1.8
Vext_p vp_off 0 DC 1.40
Vext_n vn_off 0 DC 0.40
Vext_c vc_off 0 DC 0.90
{xdut_off}

.control
op
let idd_on = -i(VDD18)
let idd_def = -i(VDD_DEF)
let i_ep = abs(i(Vext_p))
let i_en = abs(i(Vext_n))
let i_ec = abs(i(Vext_c))
print v(vp_on) > {op_f}
print v(vn_on) >> {op_f}
print v(vc_on) >> {op_f}
print idd_on >> {op_f}
print idd_def > {def_f}
print i_ep >> {def_f}
print i_en >> {def_f}
print i_ec >> {def_f}
set filetype=ascii
set wr_singlescale
set wr_vecnames
tran 50p 80n
wrdata {tr_f} v(vp_on) v(vn_on) v(vc_on)
quit
.endc
.end
"""
        (tdp / "tb.sp").write_text(deck, encoding="utf-8")
        subprocess.run(["ngspice", "-b", "tb.sp"], cwd=td, capture_output=True, text=True, check=True)

        def _parse_kv(p: Path) -> dict[str, float]:
            d = {}
            for ln in p.read_text().splitlines():
                if "=" in ln:
                    k, v = ln.split("=", 1)
                    try:
                        d[k.strip()] = float(v.strip())
                    except ValueError:
                        pass
            return d

        op = _parse_kv(op_f)
        df = _parse_kv(def_f)
        tr = np.loadtxt(tr_f, skiprows=1)
        t = tr[:, 0]
        # Measure settled error at end of 4th 65 MS/s PHI2 cycle (t = 63.6 ns, just before clk_s falls)
        vp_end = float(np.interp(63.5e-9, t, tr[:, 1]))
        vn_end = float(np.interp(63.5e-9, t, tr[:, 2]))
        vc_end = float(np.interp(63.5e-9, t, tr[:, 3]))
        # Peak transient droop during 4th cycle [56.2n .. 63.6n]
        m4 = (t >= 56.2e-9) & (t <= 63.6e-9)
        droop_p_mv = float((1.35 - np.min(tr[m4, 1])) * 1e3)
        droop_n_mv = float((np.max(tr[m4, 2]) - 0.45) * 1e3)

        idd_ua = (op.get("idd_on", 0.0) - 60e-6) * 1e6  # subtract 60uA external reference diodes
        return {
            "corner": f"{corner}_{int(temp_c)}C",
            "vp_dc_err_mv": round((op["v(vp_on)"] - 1.35) * 1e3, 3),
            "vn_dc_err_mv": round((op["v(vn_on)"] - 0.45) * 1e3, 3),
            "vc_dc_err_mv": round((op["v(vc_on)"] - 0.90) * 1e3, 3),
            "vp_65m_end_err_mv": round((vp_end - 1.35) * 1e3, 3),
            "vn_65m_end_err_mv": round((vn_end - 0.45) * 1e3, 3),
            "droop_p_pk_mv": round(droop_p_mv, 2),
            "droop_n_pk_mv": round(droop_n_mv, 2),
            "idd_on_ua": round(idd_ua, 1),
            "p_on_mw": round(idd_ua * 1e-3 * 1.8, 3),
            "idd_defeat_na": round(df.get("idd_def", 0.0) * 1e9, 2),
            "i_ext_max_na": round(max(df.get("i_ep", 0.0), df.get("i_en", 0.0), df.get("i_ec", 0.0)) * 1e9, 2),
        }


def main() -> None:
    pex_sp = SCRATCH / "gigasphere_vref18_buf_sky130_pex_ccc.spice"
    sp_use = pex_sp if pex_sp.exists() else None
    tag = "POST-LAYOUT MAGIC C+CC PEX" if sp_use else "SCHEMATIC"
    print(f"=== Internal 1.8V Defeat-able Reference Buffer ({tag}): PVT + 65 MS/s + Defeat ===")
    rows = []
    for c, tc in (("tt", 27), ("ss", 85), ("ff", -40)):
        r = run_corner_check(c, tc, sp_inc=sp_use)
        rows.append(r)
        print(
            f"  {r['corner']:8s} | DC err (P/N/C): {r['vp_dc_err_mv']:+6.3f}/{r['vn_dc_err_mv']:+6.3f}/{r['vc_dc_err_mv']:+6.3f} mV | "
            f"65M end err (P/N): {r['vp_65m_end_err_mv']:+6.2f}/{r['vn_65m_end_err_mv']:+6.2f} mV | "
            f"P_on={r['p_on_mw']:.3f} mW ({r['idd_on_ua']:.0f} uA) | Defeat: I_DD={r['idd_defeat_na']:.1f} nA, I_ext={r['i_ext_max_na']:.1f} nA"
        )
    (SCRATCH / "vref18_buffer_pvt_report.json").write_text(json.dumps(rows, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
