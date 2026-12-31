#!/usr/bin/env python3
"""Run KLayout sky130A_mr.drc on any GDS file and parse exact (x, y) violation coords."""

from __future__ import annotations

import argparse
import os
from pathlib import Path
import re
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
_NUM_RE = re.compile(r"[-+]?\d+(?:\.\d+)?")


def _extract_xy(val_text: str | None) -> tuple[float, float] | None:
    if not val_text:
        return None
    nums = _NUM_RE.findall(val_text)
    if len(nums) >= 2:
        return (round(float(nums[0]), 3), round(float(nums[1]), 3))
    return None


def run_drc(
    gds_path: Path,
    report_path: Path,
    drc_script: Path = DEFAULT_DRC,
    max_samples: int = 5,
) -> tuple[dict[str, int], dict[str, list[tuple[float, float]]]]:
    klayout = str(KLAYOUT_BIN) if KLAYOUT_BIN.exists() else "klayout"
    cmd = [
        klayout,
        "-b",
        "-r",
        str(drc_script),
        "-rd", f"input={gds_path}",
        "-rd", f"report={report_path}",
        "-rd", "feol=true",
        "-rd", "beol=true",
        "-rd", "offgrid=true",
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if proc.returncode != 0 or not report_path.exists():
        raise RuntimeError(f"KLayout DRC failed (rc={proc.returncode}):\n{proc.stderr[-1500:]}")

    tree = ET.parse(report_path)
    cats: dict[str, int] = {}
    samples: dict[str, list[tuple[float, float]]] = {}
    for item in tree.findall(".//item"):
        c = item.findtext("category") or "unknown"
        cats[c] = cats.get(c, 0) + 1
        xy = _extract_xy(item.findtext(".//value"))
        if xy is not None:
            lst = samples.setdefault(c, [])
            if len(lst) < max_samples:
                lst.append(xy)
    return cats, samples


def main() -> int:
    parser = argparse.ArgumentParser(description="Run SKY130 KLayout DRC and report counts + (x, y) coords.")
    parser.add_argument("gds", type=Path)
    parser.add_argument("--report", type=Path, default=None)
    args = parser.parse_args()

    rep = args.report or args.gds.with_suffix(".lyrdb")
    cats, samples = run_drc(args.gds, rep)
    total = sum(cats.values())
    print(f"KLayout sky130A_mr.drc ({args.gds.name}): {total} total violations")
    for k, v in sorted(cats.items(), key=lambda kv: -kv[1]):
        coords = ", ".join(f"({x},{y})" for x, y in samples.get(k, []))
        suffix = f"  e.g. {coords}" if coords else ""
        print(f"  {k}: {v}{suffix}")
    return 0 if total == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
