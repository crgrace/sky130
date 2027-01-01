#!/usr/bin/env python3
"""Simulate the full GigaSphere Stage-1 1.5-Bit MDAC Magic PEX netlists
(C+CC and optionally R+C+CC) in ngspice and evaluate OTA AC/DC metrics
(`A0`, `GBW`, `f_-3dB,cl`, `PM_cl`, `alpha2`, `V_os,in`) via `analog_metrics`.

Reads the exact `.subckt` port list (including `+` continuation lines)
dynamically so it works cleanly for both C+CC and `extresist` R+C+CC netlists.
"""

from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys
import tempfile

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from analog_metrics import analyze_ota_ac, analyze_ota_dc_compression, load_wrdata

SIZING_JSON = Path("/Users/tito/Projects/gm_over_i/reports/sky130/ota_telescopic_best.json")
PDK_LIB = ROOT / "pdk" / "sky130A" / "libs.tech" / "ngspice" / "sky130.lib.spice"
CCC_SPICE = ROOT / "scratch" / "stage1_mdac_top_pex_ccc.spice"
RCC_SPICE = ROOT / "scratch" / "stage1_mdac_top_pex_rcc.spice"
OUT_JSON = ROOT / "scratch" / "stage1_pex_comparison.json"


def read_subckt_header(spice_path: Path) -> tuple[str, list[str]]:
    name = ""
    ports: list[str] = []
    in_hdr = False
    for raw in spice_path.read_text(encoding="utf-8", errors="replace").splitlines():
        s = raw.strip()
        if not s or s.startswith("*"):
            continue
        if s.lower().startswith(".subckt "):
            toks = s.split()
            name = toks[1]
            ports.extend(toks[2:])
            in_hdr = True
        elif in_hdr and s.startswith("+"):
            ports.extend(s[1:].split())
        elif in_hdr:
            break
    if not name:
        raise ValueError(f"No .subckt found in {spice_path}")
    return name, ports


def map_port(port: str) -> str:
    p = port.upper()
    if p in ("VSSA", "VSSA_CH"):
        return "vss"
    if p in ("VDDA3P3", "VDDA3P3_CH"):
        return "vdd"
    if p == "VB_TAIL":
        return "vbtail"
    if p == "VB_NCAS":
        return "vbncas"
    if p == "VB_PCAS":
        return "vbpcas"
    if p == "VB_PLOAD":
        return "vbpload"
    if p == "INP":
        return "inp"
    if p == "INN":
        return "inn"
    if p == "OUTP":
        return "outp"
    if p == "OUTN":
        return "outn"
    # Clocks / digital controls held quiet at VSSA during small-signal OTA benchmark
    return "vss"


def run_ngspice_pex(label: str, spice_path: Path, run_dc: bool = True) -> dict:
    subckt_name, ports = read_subckt_header(spice_path)
    mapped = [map_port(p) for p in ports]
    data = json.loads(SIZING_JSON.read_text(encoding="utf-8"))
    m = data["metrics"]
    vdd, vcm_in, vcm_out, cl_f, beta = 3.3, 1.35, 1.65, 1.0e-12, 0.476

    with tempfile.TemporaryDirectory() as td:
        td_path = Path(td)
        (td_path / ".spiceinit").write_text("set ngbehavior=hsa\nset ng_nomodcheck\n", encoding="utf-8")
        ac_file = td_path / "ac.txt"
        dc_file = td_path / "dc.txt"

        dc_block = ""
        if run_dc:
            dc_block = f"""
dc Vdiff -0.004 0.004 0.0002
let vod = v(outp) - v(outn)
wrdata {dc_file} vod
"""
        deck = f"""* Stage-1 Full-Slice Post-Layout PEX Verification ({label})
.lib "{PDK_LIB}" tt
.temp 27
.options gshunt=1e-12 rshunt=1e12 reltol=1e-3 abstol=1e-11 vntol=1e-5
.include "{spice_path}"

VDD vdd 0 DC {vdd:.4f}
VSS vss 0 DC 0

Vcm_in vcm_in 0 DC {vcm_in:.4f}
Vdiff  vid 0 DC 0 AC 1
Einp   inp vcm_in vid 0  0.5
Einn   inn vcm_in vid 0 -0.5

Vb_tail vbtail 0 DC {m['v_b_tail']:.5f}
Vb_ncas vbncas 0 DC {m['v_b_ncas']:.5f}
Vb_pcas vbpcas 0 DC {m['v_b_pcas']:.5f}

Ecm_sense vcm_meas 0 VALUE = '{{0.5*(V(outp) + V(outn))}}'
Ecmfb vbpload 0 VALUE = '{{{m['v_b_pload']:.5f} + 200.0*(V(vcm_meas) - {vcm_out:.4f})}}'

XDUT {' '.join(mapped)} {subckt_name}

CLp outp 0 {cl_f:.4e}
CLn outn 0 {cl_f:.4e}

.control
set filetype=ascii
set wr_singlescale
set wr_vecnames

op
let v_os_mv = (v(outp) - v(outn)) * 1e3
echo "PEX_VOS_OUT_MV=" $&v_os_mv

ac dec 40 1 5e9
let vdiff_ac = v(outp) - v(outn)
let mag_db = db(vdiff_ac)
let ph_deg = cph(vdiff_ac) * 180 / pi
wrdata {ac_file} mag_db ph_deg
{dc_block}
quit
.endc
.end
"""
        deck_path = td_path / "stage1_pex_tb.sp"
        deck_path.write_text(deck, encoding="utf-8")
        proc = subprocess.run(["ngspice", "-b", str(deck_path)], cwd=str(td_path), capture_output=True, text=True, check=False)
        if proc.returncode != 0 or not ac_file.exists():
            return {
                "label": label,
                "status": "FAILED",
                "returncode": proc.returncode,
                "stderr_tail": proc.stderr[-1000:],
                "stdout_tail": proc.stdout[-1000:],
            }

        ac = load_wrdata(ac_file)
        res = {
            "label": label,
            "status": "PASS",
            "n_ports": len(ports),
            **analyze_ota_ac(ac[:, 0], ac[:, 1], ac[:, 2], beta=beta),
        }
        if run_dc and dc_file.exists():
            dc = load_wrdata(dc_file)
            dc_res = analyze_ota_dc_compression(dc[:, 0], dc[:, 1])
            idx0 = int(np.argmin(np.abs(dc[:, 0])))
            v_os_out_mv = float(dc[idx0, 1] * 1e3)
            res.update({
                **dc_res,
                "v_os_out_mv": round(v_os_out_mv, 3),
                "v_os_in_uV": round(v_os_out_mv * 1e3 / max(dc_res["large_signal_a0_0_vv"], 1.0), 2),
            })
        return res


def main() -> int:
    results = {}
    results["stage1_ccc"] = run_ngspice_pex("Stage-1 C+CC", CCC_SPICE, run_dc=True)
    # R+C+CC has 22,207 resistors — run AC first with DC skipped if needed for speed
    results["stage1_rcc"] = run_ngspice_pex("Stage-1 R+C+CC", RCC_SPICE, run_dc=False)
    OUT_JSON.write_text(json.dumps(results, indent=2), encoding="utf-8")
    print(json.dumps(results, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
