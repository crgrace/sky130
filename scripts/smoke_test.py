"""Smoke test for the local SKY130 open-source EDA environment.

Verifies:
1. gdsfactory + sky130 programmatic layout generation -> GDSII output
2. klayout Python API GDSII read & layer inspection
3. ngspice simulation with compiled sky130A transistor models (tt corner)
"""

from pathlib import Path
import subprocess
import sys

import gdsfactory as gf
import klayout.db as kdb

gf.gpdk.PDK.activate()
import sky130

WORKSPACE = Path("/Users/tito/Projects/sky130")
PDK_ROOT = WORKSPACE / "pdk"
SPICE_LIB = PDK_ROOT / "sky130A" / "libs.tech" / "ngspice" / "sky130.lib.spice"
OUT_DIR = WORKSPACE / "scratch"
OUT_DIR.mkdir(exist_ok=True)


def test_gdsfactory_and_klayout() -> Path:
    sky130.PDK.activate()
    c = sky130.pcells.nmos(gate_length=0.15, gate_width=1.0, nf=2)
    gds_path = OUT_DIR / "smoke_nmos.gds"
    c.write_gds(gds_path)

    layout = kdb.Layout()
    layout.read(str(gds_path))
    top = layout.top_cell()
    bbox = top.dbbox()
    print(
        f"[OK] gdsfactory + sky130 + klayout: wrote {gds_path.name} "
        f"(top={top.name}, bbox={bbox.width():.3f}x{bbox.height():.3f} um, "
        f"layers={len(layout.layer_indices())})"
    )
    return gds_path


def test_ngspice_sky130() -> None:
    if not SPICE_LIB.exists():
        raise FileNotFoundError(f"SKY130 SPICE library not found at {SPICE_LIB}")

    netlist = OUT_DIR / "smoke_nmos.spice"
    netlist.write_text(
        f"""* SKY130 NMOS ID-VGS Smoke Test (tt corner)
.lib "{SPICE_LIB}" tt

Vdd vdd 0 1.8
Vgs g 0 0.9
XM1 vdd g 0 0 sky130_fd_pr__nfet_01v8 L=0.15 W=1.0 nf=1

.control
set filetype=ascii
op
let id_ua = -i(Vdd) * 1e6
echo "SMOKE_ID_UA=" $&id_ua
quit
.endc
.end
"""
    )

    # ngspice needs .spiceinit with ngbehavior=hsa for sky130 models
    spiceinit = OUT_DIR / ".spiceinit"
    spiceinit.write_text("set ngbehavior=hsa\nset ng_nomodcheck\n")

    proc = subprocess.run(
        ["ngspice", "-b", str(netlist)],
        cwd=str(OUT_DIR),
        capture_output=True,
        text=True,
        check=True,
    )
    for line in proc.stdout.splitlines():
        if "SMOKE_ID_UA=" in line:
            print(f"[OK] ngspice + sky130A models: {line.strip()} uA (Vgs=0.9V, Vds=1.8V, W/L=1.0/0.15)")
            return
    raise RuntimeError(f"Did not find SMOKE_ID_UA in ngspice output:\n{proc.stdout}\n{proc.stderr}")


if __name__ == "__main__":
    test_gdsfactory_and_klayout()
    test_ngspice_sky130()
    print("[ALL CHECKS PASSED]")
