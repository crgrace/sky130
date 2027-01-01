#!/usr/bin/env python3
"""Run Magic PEX (R+C+CC) via local magic or iic-osic-tools Docker container,
then simulate the extracted SKY130 Tier-A Telescopic OTA netlist in ngspice
and evaluate A0, GBW, PM_cl, offset, and cubic alpha2 via `analog_metrics`.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

import klayout.db as kdb
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from analog_metrics import analyze_ota_ac, analyze_ota_dc_compression, load_wrdata

GDS = ROOT / "scratch" / "gigasphere_tierA_telescopic_ota_strip_sky130.gds"
FLAT_GDS = ROOT / "scratch" / "ota_strip_flat.gds"
PEX_SPICE = ROOT / "scratch" / "ota_strip_pex_flat.spice"
TCL = ROOT / "scripts" / "extract_ota_pex.tcl"
SIZING_JSON = Path("/Users/tito/Projects/gm_over_i/reports/sky130/ota_telescopic_best.json")
PDK_LIB = ROOT / "pdk" / "sky130A" / "libs.tech" / "ngspice" / "sky130.lib.spice"
OUT_JSON = ROOT / "scratch" / "ota_strip_pex_metrics.json"


def run_magic_pex() -> Path:
    if not GDS.exists():
        raise FileNotFoundError(f"Missing GDS: {GDS}")

    # Flatten GDS via klayout.db so Magic's `gds read` sees every hvi/nwell/psdm overlap
    ly = kdb.Layout()
    ly.read(str(GDS))
    ly.top_cell().flatten(-1, True)
    ly.write(str(FLAT_GDS))

    magic_bin = shutil.which("magic")
    if magic_bin:
        env = dict(os.environ)
        env["GDS_PATH"] = str(FLAT_GDS)
        env["OUT_SPICE"] = str(PEX_SPICE)
        rcfile = ROOT / "pdk" / "sky130A" / "libs.tech" / "magic" / "sky130A.magicrc"
        cmd = [magic_bin, "-dnull", "-noconsole", "-rcfile", str(rcfile), str(TCL)]
        subprocess.run(cmd, env=env, check=True)
        return PEX_SPICE

    docker_bin = shutil.which("docker") or "/Applications/Docker.app/Contents/Resources/bin/docker"
    if not Path(docker_bin).exists() and not shutil.which("docker"):
        raise RuntimeError("Neither `magic` nor `docker` found. Start Docker Desktop to use iic-osic-tools.")

    check = subprocess.run([docker_bin, "info"], capture_output=True, text=True)
    if check.returncode != 0:
        raise RuntimeError(
            "Docker daemon is not running.\n"
            "Launch /Applications/Docker.app once, wait until it is ready, then re-run:\n"
            f"  python {Path(__file__).relative_to(ROOT)}"
        )

    cmd = [
        docker_bin, "run", "--rm",
        "-v", f"{ROOT}:/workspace",
        "-e", "GDS_PATH=/workspace/scratch/ota_strip_flat.gds",
        "-e", "OUT_SPICE=/workspace/scratch/ota_strip_pex_flat.spice",
        "hpretl/iic-osic-tools:latest",
        "--skip",
        "bash", "-c",
        "magic -dnull -noconsole -rcfile $PDK_ROOT/sky130A/libs.tech/magic/sky130A.magicrc /workspace/scripts/extract_ota_pex.tcl",
    ]
    subprocess.run(cmd, check=True)
    return PEX_SPICE


def sim_pex_ngspice(pex_spice: Path) -> dict:
    data = json.loads(SIZING_JSON.read_text(encoding="utf-8"))
    m = data["metrics"]
    vdd, vcm_in, vcm_out, cl_f, beta = 3.3, 1.35, 1.65, 1.0e-12, 0.476

    with tempfile.TemporaryDirectory() as td:
        td_path = Path(td)
        (td_path / ".spiceinit").write_text("set ngbehavior=hsa\nset ng_nomodcheck\n", encoding="utf-8")
        ac_file = td_path / "ac_pex.txt"
        dc_file = td_path / "dc_pex.txt"

        deck = f"""* Post-Layout PEX Verification — SKY130 Tier-A Telescopic Cascode OTA
.lib "{PDK_LIB}" tt
.temp 27
.options gshunt=1e-12
.include "{pex_spice}"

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

* Magic port order: VSSA VB_TAIL INP INN VB_NCAS OUTN OUTP VB_PCAS VB_PLOAD VDDA3P3
XDUT vss vbtail inp inn vbncas outn outp vbpcas vbpload vdd gigasphere_tierA_telescopic_ota_strip_sky130

CLp outp 0 {cl_f:.4e}
CLn outn 0 {cl_f:.4e}

.control
set filetype=ascii
set wr_singlescale
set wr_vecnames

op
let v_os_mv = (v(outp) - v(outn)) * 1e3
echo "PEX_VOS_OUT_MV=" $&v_os_mv

ac dec 50 1 5e9
let vdiff_ac = v(outp) - v(outn)
let mag_db = db(vdiff_ac)
let ph_deg = cph(vdiff_ac) * 180 / pi
wrdata {ac_file} mag_db ph_deg

dc Vdiff -0.004 0.004 0.00005
let vod = v(outp) - v(outn)
wrdata {dc_file} vod
quit
.endc
.end
"""
        deck_path = td_path / "ota_pex_tb.sp"
        deck_path.write_text(deck, encoding="utf-8")
        proc = subprocess.run(["ngspice", "-b", str(deck_path)], cwd=str(td_path), capture_output=True, text=True, check=True)

        v_os_out_mv = 0.0
        for line in proc.stdout.splitlines():
            if "PEX_VOS_OUT_MV=" in line:
                toks = line.split("PEX_VOS_OUT_MV=", 1)[1].strip().split()
                if toks:
                    v_os_out_mv = float(toks[0])

        ac = load_wrdata(ac_file)
        dc = load_wrdata(dc_file)
        ac_res = analyze_ota_ac(ac[:, 0], ac[:, 1], ac[:, 2], beta=beta)
        dc_res = analyze_ota_dc_compression(dc[:, 0], dc[:, 1])
        # Compute exact output offset at vid = 0 from the DC transfer sweep
        idx0 = int(np.argmin(np.abs(dc[:, 0])))
        v_os_out_mv = float(dc[idx0, 1] * 1e3)
        res = {
            **ac_res,
            **dc_res,
            "v_os_out_mv": round(v_os_out_mv, 3),
            "v_os_in_uV": round(v_os_out_mv * 1e3 / max(dc_res["large_signal_a0_0_vv"], 1.0), 2),
        }
        OUT_JSON.write_text(json.dumps(res, indent=2), encoding="utf-8")
        return res


def main() -> int:
    pex_spice = run_magic_pex()
    res = sim_pex_ngspice(pex_spice)
    print(json.dumps(res, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
