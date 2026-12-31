#!/usr/bin/env python3
"""Design & ngspice verification of GigaSphere 1.5-Bit Sub-ADC Double-Tail
Dynamic Latched Comparator (M1-M12) on SKY130 (1.8 V core nfet_01v8/pfet_01v8).

Verifies regeneration time at 1 mV and 10 mV differential overdrive at 65 MS/s
(zero static power consumption).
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
OUT_JSON = Path("/Users/tito/Projects/sky130/scratch/dynamic_comp_sky130.json")


def measure_comp_delay(v_od_mv: float, pdk_lib: Path = DEFAULT_PDK_LIB) -> float:
    """Measure clk-to-Q regeneration time (ps) at a given differential overdrive (mV)."""
    v_od = v_od_mv * 1e-3
    with tempfile.TemporaryDirectory() as td:
        td_path = Path(td)
        (td_path / ".spiceinit").write_text(
            "set ngbehavior=hsa\nset ng_nomodcheck\n", encoding="utf-8"
        )
        deck = f"""* SKY130 1.8 V Double-Tail Dynamic Comparator (65 MS/s, tt 27C)
.lib "{pdk_lib}" tt
.temp 27

VDD vdd 0 DC 1.8
VSS vss 0 DC 0

* 1.8 V clock: reset (clk=0) -> evaluate (clk=1.8V at t=2.0 ns, 50 ps rise)
Vclk clk 0 PULSE(0 1.8 2n 50p 50p 7n 15.38n)

* Differential input around V_cm = 0.90 V
Vinp inp 0 DC {0.90 + 0.5*v_od:.6f}
Vinn inn 0 DC {0.90 - 0.5*v_od:.6f}

* Stage 1: Dynamic Pre-Amplifier (reset fn/fp -> VDD when clk=0; discharge when clk=1.8V)
XM_tail1 tail1 clk vss vss sky130_fd_pr__nfet_01v8 L=0.15 W=8.0 nf=4
XM_in1   fn    inp tail1 vss sky130_fd_pr__nfet_01v8 L=0.30 W=8.0 nf=4
XM_in2   fp    inn tail1 vss sky130_fd_pr__nfet_01v8 L=0.30 W=8.0 nf=4
XM_rst1  fn    clk vdd vdd sky130_fd_pr__pfet_01v8 L=0.15 W=4.0 nf=2
XM_rst2  fp    clk vdd vdd sky130_fd_pr__pfet_01v8 L=0.15 W=4.0 nf=2

* Stage 2: Cross-Coupled Regenerative Latch (driven by fn/fp PMOS input pair)
XM_p1    outp  fn  vdd vdd sky130_fd_pr__pfet_01v8 L=0.15 W=6.0 nf=4
XM_p2    outn  fp  vdd vdd sky130_fd_pr__pfet_01v8 L=0.15 W=6.0 nf=4
XM_lp1   outp  outn vdd vdd sky130_fd_pr__pfet_01v8 L=0.15 W=4.0 nf=2
XM_lp2   outn  outp vdd vdd sky130_fd_pr__pfet_01v8 L=0.15 W=4.0 nf=2
XM_ln1   outp  outn vss vss sky130_fd_pr__nfet_01v8 L=0.15 W=4.0 nf=2
XM_ln2   outn  outp vss vss sky130_fd_pr__nfet_01v8 L=0.15 W=4.0 nf=2
* Latch reset NMOS (pulls outp/outn -> 0 when fn=fp=VDD during reset)
XM_mr1   outp  fn  vss vss sky130_fd_pr__nfet_01v8 L=0.15 W=2.0 nf=1
XM_mr2   outn  fp  vss vss sky130_fd_pr__nfet_01v8 L=0.15 W=2.0 nf=1

CLp outp 0 20f
CLn outn 0 20f

.control
set filetype=ascii
tran 10p 6n
let vdiff = abs(v(outp) - v(outn))
meas tran t_clk WHEN v(clk)=0.9 RISE=1
meas tran t_dec WHEN vdiff=0.9 RISE=1
let t_regen_ps = (t_dec - t_clk) * 1e12
echo "COMP_TREGEN_PS=" $&t_regen_ps
quit
.endc
.end
"""
        deck_path = td_path / "comp.sp"
        deck_path.write_text(deck, encoding="utf-8")
        proc = subprocess.run(
            ["ngspice", "-b", str(deck_path)],
            cwd=str(td_path),
            capture_output=True,
            text=True,
            check=True,
        )
        for line in proc.stdout.splitlines():
            if "COMP_TREGEN_PS=" in line:
                return float(line.split("COMP_TREGEN_PS=", 1)[1].strip().split()[0])
        raise RuntimeError(f"Did not find COMP_TREGEN_PS:\n{proc.stdout[-800:]}")


def main() -> None:
    ods = [1.0, 5.0, 10.0, 50.0]
    delays_ps = [round(measure_comp_delay(od), 1) for od in ods]
    res = {
        "topology": "Double-Tail Dynamic Latched Comparator (SKY130 1.8 V)",
        "overdrive_mV": ods,
        "regen_delay_ps": delays_ps,
        "pass_65msps_budget_lt_1500ps": bool(max(delays_ps) < 1500.0),
    }
    OUT_JSON.parent.mkdir(parents=True, exist_ok=True)
    OUT_JSON.write_text(json.dumps(res, indent=2), encoding="utf-8")
    print(json.dumps(res, indent=2))


if __name__ == "__main__":
    main()
