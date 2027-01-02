#!/usr/bin/env python3
"""Generic Magic C+CC (or R+C+CC via `--extresist`) PEX extractor using `hpretl/iic-osic-tools:latest`.

Usage:
  .venv/bin/python scripts/run_magic_pex_generic.py <layout.gds> <top_cell> [--extresist]
"""

from __future__ import annotations

import argparse
from pathlib import Path
import shutil
import subprocess
import sys

import klayout.db as kdb

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.run_magic_pex_stage1 import parse_spice_summary


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("gds", type=Path)
    ap.add_argument("top_cell", type=str)
    ap.add_argument("--extresist", action="store_true")
    args = ap.parse_args()

    gds = args.gds.resolve()
    top = args.top_cell
    flat_gds = ROOT / "scratch" / f"{top}_pex_flat.gds"

    ly = kdb.Layout()
    ly.read(str(gds))
    ly.top_cell().flatten(-1, True)
    ly.write(str(flat_gds))

    sfx = "rcc" if args.extresist else "ccc"
    out_sp = ROOT / "scratch" / f"{top}_pex_{sfx}.spice"
    docker_bin = shutil.which("docker") or "/Applications/Docker.app/Contents/Resources/bin/docker"

    cmd = [
        docker_bin, "run", "--rm",
        "-v", f"{ROOT}:/workspace",
        "-e", f"GDS_PATH=/workspace/scratch/{flat_gds.name}",
        "-e", f"TOP_CELL={top}",
        "-e", f"OUT_SPICE=/workspace/scratch/{out_sp.name}",
        "-e", f"USE_EXTRESIST={'1' if args.extresist else '0'}",
        "hpretl/iic-osic-tools:latest",
        "--skip",
        "bash", "-c",
        "cd /workspace/scratch && magic -dnull -noconsole -rcfile $PDK_ROOT/sky130A/libs.tech/magic/sky130A.magicrc /workspace/scripts/extract_stage1_pex.tcl",
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True)
    if proc.returncode != 0 or not out_sp.exists():
        print(f"[PEX FAIL] {top} (rc={proc.returncode}):\n{proc.stdout[-1200:]}\n{proc.stderr[-1200:]}")
        return 1

    s = parse_spice_summary(out_sp)
    print(f"[PEX OK] {out_sp.name}: {s['size_kb']} KB | C_par={s['parasitic_c_count']} ({s['parasitic_c_total_pf']} pF) | devs={s['device_counts']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
