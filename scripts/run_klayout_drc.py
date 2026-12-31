#!/usr/bin/env python3
"""Run KLayout sky130A_mr.drc on any GDS file and summarize violations."""

from __future__ import annotations

import argparse
import os
from pathlib import Path
import subprocess
import sys
import xml.etree.ElementTree as ET

KLAYOUT_BIN = Path("/Applications/klayout.app/Contents/MacOS/klayout")
DEFAULT_DRC = (
    Path(os.environ.get("PDK_ROOT", "/Users/tito/Projects/sky130/pdk"))
    / "sky130A"
    / "libs.tech"
    / "klayout"
    / "drc"
    / "sky130A_mr.drc"
)


def run_drc(gds_path: Path, report_path: Path, drc_script: Path = DEFAULT_DRC) -> dict[str, int]:
    klayout = str(KLAYOUT_BIN) if KLAYOUT_BIN.exists() else "klayout"
    cmd = [
        klayout,
        "-b",
        "-r",
        str(drc_script),
        "-rd",
        f"input={gds_path}",
        "-rd",
        f"report={report_path}",
        "-rd",
        "feol=true",
        "-rd",
        "beol=true",
        "-rd",
        "offgrid=true",
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if proc.returncode != 0 or not report_path.exists():
        raise RuntimeError(f"KLayout DRC failed (rc={proc.returncode}):\n{proc.stderr[-1500:]}")

    tree = ET.parse(report_path)
    cats: dict[str, int] = {}
    for item in tree.findall(".//item"):
        c = item.findtext("category") or "unknown"
        cats[c] = cats.get(c, 0) + 1
    return cats


def main() -> int:
    parser = argparse.ArgumentParser(description="Run SKY130 KLayout DRC and report counts.")
    parser.add_argument("gds", type=Path)
    parser.add_argument("--report", type=Path, default=None)
    args = parser.parse_args()

    rep = args.report or args.gds.with_suffix(".lyrdb")
    cats = run_drc(args.gds, rep)
    total = sum(cats.values())
    print(f"KLayout sky130A_mr.drc ({args.gds.name}): {total} total violations")
    for k, v in sorted(cats.items(), key=lambda kv: -kv[1]):
        print(f"  {k}: {v}")
    return 0 if total == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
