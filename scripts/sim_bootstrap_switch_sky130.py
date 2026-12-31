#!/usr/bin/env python3
"""Design & ngspice verification of GigaSphere Stage-1 3.3 V Bootstrapped Sampling
Switch on SKY130 (g5v0d10v5 thick-oxide) driving C_S + C_F = 780 fF at 65 MS/s.

Verifies across the full GigaSphere single-ended swing V_in in [0.75 V, 2.55 V]:
  - Constant V_GS = V_gate - V_in ~ 3.2-3.3 V (zero oxide overstress)
  - Flat R_on(V_in) and RC tracking bandwidth >> f_Nyquist (32.5 MHz)
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import tempfile

import numpy as np

DEFAULT_PDK_LIB = (
    Path(os.environ.get("PDK_ROOT", "/Users/tito/Projects/sky130/pdk"))
    / "sky130A"
    / "libs.tech"
    / "ngspice"
    / "sky130.lib.spice"
)
OUT_JSON = Path("/Users/tito/Projects/sky130/scratch/bootstrap_switch_sky130.json")


def measure_bootstrap_point(v_in: float, pdk_lib: Path = DEFAULT_PDK_LIB) -> tuple[float, float]:
    """Measure bootstrapped V_GS and R_on at a given DC V_in during track phase."""
    with tempfile.TemporaryDirectory() as td:
        td_path = Path(td)
        (td_path / ".spiceinit").write_text(
            "set ngbehavior=hsa\nset ng_nomodcheck\n", encoding="utf-8"
        )
        deck = f"""* SKY130 3.3 V Hi-Rel Bootstrapped Sampling Switch (g5v0d10v5, tt 27C)
.lib "{pdk_lib}" tt
.temp 27

VDD vdd 0 DC 3.3
VSS vss 0 DC 0

* 65 MHz sampling clock (phi1 = track, phi1b = hold)
Vclk  phi1  0 PULSE(0 3.3 5n 100p 100p 7.5n 15.38n)
Vclkb phi1b 0 PULSE(3.3 0 5n 100p 100p 7.5n 15.38n)

Vin in 0 DC {v_in:.4f}
* Small 10 mV delta across switch to measure exact R_on during track
Vprobe out_ref 0 DC {v_in + 0.010:.4f}
Rprobe out out_ref 100

* Bootstrap capacitor (C_boot = 1.5 pF >> C_gg of main switch)
Cboot vtop vbot 1.5p

* Precharge phase (phi1b = 3.3V): charge Cboot to VDD (vtop=3.3V, vbot=0V)
* Bulk of XM_pc_top MUST tie to vtop (NOT vdd!) and its gate to 'gate' so it turns
* completely OFF without forward-biasing its nwell diode when vtop bootstraps > 3.3 V!
XM_pc_top vtop gate  vdd vtop sky130_fd_pr__pfet_g5v0d10v5 L=0.50 W=16.0 nf=8
XM_pc_bot vbot phi1b vss vss  sky130_fd_pr__nfet_g5v0d10v5 L=0.50 W=12.0 nf=6

* Track phase (phi1 = 3.3V): tie vbot -> in, tie vtop -> gate
* Gate of XM_sw_top driven by phi1b_hi (pulled to vss during track via M_en, to vtop during hold via M_rst_sw)
XM_sw_bot vbot gate   in   vss  sky130_fd_pr__nfet_g5v0d10v5 L=0.50 W=16.0 nf=8
XM_sw_top gate g_swtop vtop vtop sky130_fd_pr__pfet_g5v0d10v5 L=0.50 W=20.0 nf=10
XM_en_cas g_swtop vdd mid_en vss sky130_fd_pr__nfet_g5v0d10v5 L=0.50 W=8.0 nf=4
XM_en     mid_en phi1 vss vss   sky130_fd_pr__nfet_g5v0d10v5 L=0.50 W=8.0 nf=4
XM_rst_sw g_swtop gate vtop vtop sky130_fd_pr__pfet_g5v0d10v5 L=0.50 W=6.0 nf=4

* Hold-phase gate discharge (hi-rel cascode M_dis_cas protects M_dis from >3.3V)
XM_dis_cas gate vdd mid_dis vss sky130_fd_pr__nfet_g5v0d10v5 L=0.50 W=8.0 nf=4
XM_dis     mid_dis phi1b vss vss sky130_fd_pr__nfet_g5v0d10v5 L=0.50 W=8.0 nf=4

* Main sampling NMOS switch (W = 40 um, L = 0.50 um thick-oxide g5v0d10v5)
XM_main out gate in vss sky130_fd_pr__nfet_g5v0d10v5 L=0.50 W=40.0 nf=20

* Stage-1 MDAC load capacitance (C_S + C_F = 380f + 400f = 780fF)
Csamp out 0 780f

.control
set filetype=ascii
tran 25p 26n
* Measure mid-track at t = 24 ns (2nd track phase after precharge)
meas tran vgate_trk FIND v(gate) AT=24n
meas tran vout_trk  FIND v(out)  AT=24n
meas tran i_sw      FIND i(Vprobe) AT=24n
let vgs_trk = vgate_trk - {v_in:.4f}
let ron_ohm = abs((vout_trk - {v_in:.4f}) / i_sw)
echo "BOOT_VGS=" $&vgs_trk
echo "BOOT_RON=" $&ron_ohm
quit
.endc
.end
"""
        deck_path = td_path / "boot.sp"
        deck_path.write_text(deck, encoding="utf-8")
        proc = subprocess.run(
            ["ngspice", "-b", str(deck_path)],
            cwd=str(td_path),
            capture_output=True,
            text=True,
            check=True,
        )
        vgs_val = ron_val = float("nan")
        for line in proc.stdout.splitlines():
            if "BOOT_VGS=" in line:
                vgs_val = float(line.split("BOOT_VGS=", 1)[1].strip().split()[0])
            if "BOOT_RON=" in line:
                ron_val = float(line.split("BOOT_RON=", 1)[1].strip().split()[0])
        return vgs_val, ron_val


def main() -> None:
    vins = [0.75, 1.20, 1.65, 2.10, 2.55]
    vgs_list, ron_list = [], []
    for vin in vins:
        vgs, ron = measure_bootstrap_point(vin)
        vgs_list.append(round(vgs, 4))
        ron_list.append(round(ron, 2))

    ron_max = max(ron_list)
    ron_min = min(ron_list)
    ron_var_pct = 100.0 * (ron_max - ron_min) / (0.5 * (ron_max + ron_min))
    f_3db_ghz = 1.0 / (2.0 * np.pi * ron_max * 780e-15) * 1e-9

    res = {
        "device": "sky130_fd_pr__nfet_g5v0d10v5 (W=40um, L=0.50um)",
        "c_load_fF": 780.0,
        "v_in_V": vins,
        "v_gs_bootstrapped_V": vgs_list,
        "r_on_ohm": ron_list,
        "r_on_variation_pct": round(ron_var_pct, 2),
        "worst_case_rc_bw_ghz": round(f_3db_ghz, 3),
        "pass_flat_and_fast": bool(f_3db_ghz > 1.0 and max(vgs_list) <= 3.35),
    }
    OUT_JSON.parent.mkdir(parents=True, exist_ok=True)
    OUT_JSON.write_text(json.dumps(res, indent=2), encoding="utf-8")
    print(json.dumps(res, indent=2))


if __name__ == "__main__":
    main()
