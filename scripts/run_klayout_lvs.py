#!/usr/bin/env python3
"""Run KLayout sky130.lvs comparing a GDS layout against a SPICE schematic."""

from __future__ import annotations

import argparse
import os
from pathlib import Path
import subprocess
import sys

KLAYOUT_BIN = Path("/Applications/klayout.app/Contents/MacOS/klayout")
DEFAULT_LVS = (
    Path(os.environ.get("PDK_ROOT", "/Users/tito/Projects/sky130/pdk"))
    / "sky130A"
    / "libs.tech"
    / "klayout"
    / "lvs"
    / "sky130.lvs"
)


def run_lvs(gds_path: Path, spice_path: Path, report_path: Path, out_cir: Path) -> tuple[bool, str]:
    klayout = str(KLAYOUT_BIN) if KLAYOUT_BIN.exists() else "klayout"
    cmd = [
        klayout,
        "-b",
        "-r",
        str(DEFAULT_LVS),
        "-rd", f"input={gds_path}",
        "-rd", f"schematic={spice_path}",
        "-rd", f"report={report_path}",
        "-rd", f"target_netlist={out_cir}",
        "-rd", "combine=true",
        "-rd", "purge=true",
        "-rd", "purge_nets=true",
        "-rd", "top_lvl_pins=true",
        "-rd", "spice_net_names=true",
        "-rd", "spice_comments=true",
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
    combined = proc.stdout + "\n" + proc.stderr
    matched = "Congratulations! Netlists match." in combined
    return matched, combined


def main() -> int:
    parser = argparse.ArgumentParser(description="Run SKY130 KLayout LVS.")
    parser.add_argument("gds", type=Path)
    parser.add_argument("spice", type=Path)
    args = parser.parse_args()

    rep = args.gds.with_suffix(".lvsdb")
    cir = args.gds.with_suffix(".extracted.cir")
    matched, log = run_lvs(args.gds, args.spice, rep, cir)
    tail = "\n".join(log.splitlines()[-35:])
    print(tail)
    if matched:
        print(f"\n[LVS PASS] {args.gds.name} matches {args.spice.name}!")
        return 0
    print(f"\n[LVS MISMATCH] See {rep} and {cir}")
    return 1


if __name__ == "__main__":
    sys.exit(main())
