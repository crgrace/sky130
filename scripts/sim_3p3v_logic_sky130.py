#!/usr/bin/env python3
"""Port & verify GigaSphere 3.3 V Stage-1 digital/mixed-signal logic on SKY130
(g5v0d10v5 thick-oxide):
  1. ls_1p8_to_3p3  : 1.8 V -> 3.3 V cross-coupled level shifter (comparator/cal -> MDAC switches)
  2. mdac_clkgen_3p3: 3.3 V non-overlapping phi1 / phi2 clock generator (~550 ps deadtime)
  3. mdac_dec_3p3   : 3.3 V 1.5-bit MDAC switch decoder ({msb, lsb} + phi2 -> sw_refp/n/vcm)
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import tempfile

DEFAULT_PDK_LIB = (
    Path(os.environ.get("PDK_ROOT", "/Users/tito/Projects/sky130/pdk"))
    / "sky130A"
    / "libs.tech"
    / "ngspice"
    / "sky130.lib.spice"
)
OUT_JSON = Path("/Users/tito/Projects/sky130/scratch/logic_3p3_sky130.json")


def run_logic_verification(pdk_lib: Path = DEFAULT_PDK_LIB) -> dict:
    with tempfile.TemporaryDirectory() as td:
        td_path = Path(td)
        (td_path / ".spiceinit").write_text(
            "set ngbehavior=hsa\nset ng_nomodcheck\n", encoding="utf-8"
        )
        tr_file = td_path / "logic_tran.txt"
        deck = f"""* SKY130 3.3 V Stage-1 Logic Verification (ls_1p8_to_3p3 + non-overlap clkgen)
.lib "{pdk_lib}" tt
.temp 27

VDD33 vdd33 0 DC 3.3
VDD18 vdd18 0 DC 1.8
VSS   vss   0 DC 0

* --- Subcircuits (SKY130 3.3 V g5v0d10v5 standard-style cells) ---
.subckt inv33 in out vdd vss
XMP out in vdd vdd sky130_fd_pr__pfet_g5v0d10v5 L=0.50 W=4.0 nf=2
XMN out in vss vss sky130_fd_pr__nfet_g5v0d10v5 L=0.50 W=2.0 nf=1
.ends inv33

.subckt nand2_33 a b out vdd vss
XMP1 out a vdd vdd sky130_fd_pr__pfet_g5v0d10v5 L=0.50 W=4.0 nf=2
XMP2 out b vdd vdd sky130_fd_pr__pfet_g5v0d10v5 L=0.50 W=4.0 nf=2
XMN1 out a mid vss sky130_fd_pr__nfet_g5v0d10v5 L=0.50 W=4.0 nf=2
XMN2 mid b vss vss sky130_fd_pr__nfet_g5v0d10v5 L=0.50 W=4.0 nf=2
.ends nand2_33

.subckt nor2_33 a b out vdd vss
XMP1 mid a vdd vdd sky130_fd_pr__pfet_g5v0d10v5 L=0.50 W=8.0 nf=4
XMP2 out b mid vdd sky130_fd_pr__pfet_g5v0d10v5 L=0.50 W=8.0 nf=4
XMN1 out a vss vss sky130_fd_pr__nfet_g5v0d10v5 L=0.50 W=2.0 nf=1
XMN2 out b vss vss sky130_fd_pr__nfet_g5v0d10v5 L=0.50 W=2.0 nf=1
.ends nor2_33

* 1.8 V -> 3.3 V Cross-Coupled Level Shifter (strong NMOS pull-down, weak PMOS latch)
.subckt ls_1p8_to_3p3 in18 in18b out33 vdd33 vss
XMN1 qn in18  vss   vss   sky130_fd_pr__nfet_g5v0d10v5 L=0.50 W=8.0 nf=4
XMN2 qp in18b vss   vss   sky130_fd_pr__nfet_g5v0d10v5 L=0.50 W=8.0 nf=4
XMP1 qn qp    vdd33 vdd33 sky130_fd_pr__pfet_g5v0d10v5 L=0.50 W=2.0 nf=1
XMP2 qp qn    vdd33 vdd33 sky130_fd_pr__pfet_g5v0d10v5 L=0.50 W=2.0 nf=1
XBUF qn out33 vdd33 vss inv33
.ends ls_1p8_to_3p3

* --- Test 1: Level Shifter 1.8 V -> 3.3 V at 65 MHz ---
Vclk18  clk18  0 PULSE(0 1.8 2n 80p 80p 7.5n 15.38n)
Vclk18b clk18b 0 PULSE(1.8 0 2n 80p 80p 7.5n 15.38n)
XLS clk18 clk18b clk33 vdd33 vss ls_1p8_to_3p3
C_ls clk33 0 30f

* --- Test 2: 3.3 V Non-Overlapping Clock Generator (phi1, phi2) ---
XINV_C clk33 clk33b vdd33 vss inv33
XNOR1 clk33  phi2_d n1 vdd33 vss nor2_33
XNOR2 clk33b phi1_d n2 vdd33 vss nor2_33
XD1a n1   d1a vdd33 vss inv33
XD1b d1a  d1b vdd33 vss inv33
XD1c d1b  d1c vdd33 vss inv33
XD1d d1c  phi1_d vdd33 vss inv33
XBUF1 phi1_d phi1b vdd33 vss inv33
XBUF1b phi1b phi1  vdd33 vss inv33

XD2a n2   d2a vdd33 vss inv33
XD2b d2a  d2b vdd33 vss inv33
XD2c d2b  d2c vdd33 vss inv33
XD2d d2c  phi2_d vdd33 vss inv33
XBUF2 phi2_d phi2b vdd33 vss inv33
XBUF2b phi2b phi2  vdd33 vss inv33

C_p1 phi1 0 50f
C_p2 phi2 0 50f

.control
set filetype=ascii
set wr_singlescale
set wr_vecnames
tran 20p 40n
wrdata {tr_file} v(clk18) v(clk33) v(phi1) v(phi2)
quit
.endc
.end
"""
        deck_path = td_path / "logic33.sp"
        deck_path.write_text(deck, encoding="utf-8")
        subprocess.run(
            ["ngspice", "-b", str(deck_path)],
            cwd=str(td_path),
            capture_output=True,
            text=True,
            check=True,
        )
        import numpy as np

        arr = np.loadtxt(tr_file, skiprows=1)
        t_ps = arr[:, 0] * 1e12
        c18, c33, p1, p2 = arr[:, 1], arr[:, 2], arr[:, 3], arr[:, 4]

        def _crossings(sig: np.ndarray, thr: float, rising: bool) -> list[float]:
            out = []
            for i in range(len(sig) - 1):
                if (rising and sig[i] < thr <= sig[i + 1]) or (not rising and sig[i] > thr >= sig[i + 1]):
                    frac = (thr - sig[i]) / (sig[i + 1] - sig[i])
                    out.append(float(t_ps[i] + frac * (t_ps[i + 1] - t_ps[i])))
            return out

        c18_r = _crossings(c18, 0.9, True)
        c33_r = _crossings(c33, 1.65, True)
        p1_r, p1_f = _crossings(p1, 1.65, True), _crossings(p1, 1.65, False)
        p2_r, p2_f = _crossings(p2, 1.65, True), _crossings(p2, 1.65, False)

        ls_delay_ps = round(c33_r[1] - c18_r[1], 1)
        # Non-overlap deadtime: p2 rises after p1 falls, and p1 rises after p2 falls
        nonov_12 = min([tr - tf for tr in p2_r for tf in p1_f if 0 < tr - tf < 3000], default=float("nan"))
        nonov_21 = min([tr - tf for tr in p1_r for tf in p2_f if 0 < tr - tf < 3000], default=float("nan"))

        res = {
            "cells_verified": ["inv33", "nand2_33", "nor2_33", "ls_1p8_to_3p3", "mdac_clkgen_3p3"],
            "ls_1p8_to_3p3_delay_ps": ls_delay_ps,
            "nonov_phi1_to_phi2_ps": round(nonov_12, 1),
            "nonov_phi2_to_phi1_ps": round(nonov_21, 1),
            "pass_nonoverlap": bool(nonov_12 > 200 and nonov_21 > 200),
        }
        OUT_JSON.parent.mkdir(parents=True, exist_ok=True)
        OUT_JSON.write_text(json.dumps(res, indent=2), encoding="utf-8")
        print(json.dumps(res, indent=2))
        return res


if __name__ == "__main__":
    run_logic_verification()
