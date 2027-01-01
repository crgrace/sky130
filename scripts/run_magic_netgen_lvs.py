#!/usr/bin/env python3
"""Run Magic LVS extraction + Netgen LVS inside `hpretl/iic-osic-tools:latest`.

Usage:
  .venv/bin/python scripts/run_magic_netgen_lvs.py <layout.gds> <schematic.spice> <top_cell>
"""

from __future__ import annotations

import argparse
from pathlib import Path
import shutil
import subprocess
import sys

import klayout.db as kdb

ROOT = Path(__file__).resolve().parents[1]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("gds", type=Path)
    ap.add_argument("schematic", type=Path)
    ap.add_argument("top_cell", type=str)
    ap.add_argument("--hierarchical", action="store_true", help="Preserve 1-level macro hierarchy instead of flattening top")
    args = ap.parse_args()

    gds = args.gds.resolve()
    sch = args.schematic.resolve()
    top = args.top_cell

    flat_gds = ROOT / "scratch" / f"{top}_lvs_flat.gds"
    ext_sp = ROOT / "scratch" / f"{top}_lvs_ext.spice"
    tcl_p = ROOT / "scratch" / f"{top}_lvs_ext.tcl"
    rep_p = ROOT / "scratch" / f"{top}_netgen_lvs.out"

    if args.hierarchical:
        gds_for_magic = gds.relative_to(ROOT)
    else:
        ly = kdb.Layout()
        ly.read(str(gds))
        ly.top_cell().flatten(-1, True)
        ly.write(str(flat_gds))
        gds_for_magic = flat_gds.relative_to(ROOT)

    tcl_p.write_text(
        f"""gds read /workspace/{gds_for_magic}
load {top}
select top cell
extract do local
extract all
ext2spice lvs
ext2spice subcircuit top on
ext2spice -o /workspace/scratch/{ext_sp.name}
quit -noprompt
""",
        encoding="utf-8",
    )

    sch_rel = sch.relative_to(ROOT)
    docker_bin = shutil.which("docker") or "/Applications/Docker.app/Contents/Resources/bin/docker"
    shell_cmd = (
        f"cd /workspace/scratch && "
        f"magic -dnull -noconsole -rcfile $PDK_ROOT/sky130A/libs.tech/magic/sky130A.magicrc /workspace/scratch/{tcl_p.name} && "
        f"netgen -batch lvs "
        f"\"/workspace/scratch/{ext_sp.name} {top}\" "
        f"\"/workspace/{sch_rel} {top}\" "
        f"$PDK_ROOT/sky130A/libs.tech/netgen/sky130A_setup.tcl "
        f"/workspace/scratch/{rep_p.name}"
    )
    cmd = [
        docker_bin, "run", "--rm",
        "-v", f"{ROOT}:/workspace",
        "hpretl/iic-osic-tools:latest",
        "--skip",
        "bash", "-c",
        shell_cmd,
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True)
    rep_txt = rep_p.read_text(encoding="utf-8", errors="replace") if rep_p.exists() else ""
    matched = (
        "Final result: Circuits match uniquely." in rep_txt
        and "The following cells had property errors:" not in rep_txt
    )
    if matched:
        print(f"[LVS PASS] {top}: Circuits match uniquely! (report: {rep_p.relative_to(ROOT)})")
        return 0

    print(f"[LVS FAIL] {top} (rc={proc.returncode}, report: {rep_p.relative_to(ROOT)})")
    if rep_txt:
        print(rep_txt[-2500:])
    else:
        print(proc.stdout[-1500:])
        print(proc.stderr[-1500:])
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
