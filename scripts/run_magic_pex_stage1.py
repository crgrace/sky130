#!/usr/bin/env python3
"""Run Magic C+CC (and optionally R+C+CC via `extresist`) PEX on the full
GigaSphere Stage-1 1.5-Bit MDAC slice using `hpretl/iic-osic-tools:latest`.

Flattens the GDS via `klayout.db` first so Magic's `gds read` sees every
hvi/nwell/psdm overlap across sub-blocks cleanly, then reports extracted
device counts, parasitic C/R counts, top-level subcircuit ports, and warnings.
"""

from __future__ import annotations

import argparse
from collections import Counter
import json
import os
from pathlib import Path
import re
import shutil
import subprocess

import klayout.db as kdb

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_GDS = ROOT / "scratch" / "gigasphere_stage1_mdac_top_sky130.gds"
FLAT_GDS = ROOT / "scratch" / "stage1_mdac_top_flat.gds"
TCL = ROOT / "scripts" / "extract_stage1_pex.tcl"


def flatten_gds(src: Path, dst: Path) -> str:
    ly = kdb.Layout()
    ly.read(str(src))
    top = ly.top_cell()
    top_name = top.name
    top.flatten(-1, True)
    ly.write(str(dst))
    return top_name


def parse_spice_summary(spice_path: Path) -> dict:
    text = spice_path.read_text(encoding="utf-8", errors="replace")
    devices = Counter()
    c_count = 0
    c_total_f = 0.0
    r_count = 0
    r_total_ohm = 0.0
    subckt_line = ""
    for line in text.splitlines():
        s = line.strip()
        if not s or s.startswith("*"):
            continue
        if s.lower().startswith(".subckt ") and not subckt_line:
            subckt_line = s
        elif s[0] in ("X", "x"):
            toks = s.split()
            for tok in reversed(toks):
                if "=" not in tok:
                    devices[tok] += 1
                    break
        elif s[0] in ("C", "c"):
            c_count += 1
            m = re.search(r"([0-9.eE+-]+)\s*(f|p|n|u)?\s*$", s)
            if m:
                val = float(m.group(1))
                scale = {"f": 1e-15, "p": 1e-12, "n": 1e-9, "u": 1e-6}.get(m.group(2) or "", 1.0)
                c_total_f += val * scale
        elif s[0] in ("R", "r"):
            r_count += 1
            m = re.search(r"([0-9.eE+-]+)\s*(k|M|m)?\s*$", s)
            if m:
                val = float(m.group(1))
                scale = {"k": 1e3, "M": 1e6, "m": 1e-3}.get(m.group(2) or "", 1.0)
                r_total_ohm += val * scale

    return {
        "netlist": str(spice_path.relative_to(ROOT)),
        "size_kb": round(spice_path.stat().st_size / 1024.0, 1),
        "subckt_ports": subckt_line.split()[2:] if subckt_line else [],
        "device_counts": dict(sorted(devices.items())),
        "parasitic_c_count": c_count,
        "parasitic_c_total_pf": round(c_total_f * 1e12, 3),
        "parasitic_r_count": r_count,
        "parasitic_r_total_kohm": round(r_total_ohm * 1e-3, 3),
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--gds", type=Path, default=DEFAULT_GDS)
    ap.add_argument("--extresist", action="store_true", help="Enable Magic R+C+CC extraction via `extresist`")
    args = ap.parse_args()

    if not args.gds.exists():
        raise FileNotFoundError(f"Missing GDS: {args.gds}")

    top_name = flatten_gds(args.gds, FLAT_GDS)
    mode = "rcc" if args.extresist else "ccc"
    out_spice = ROOT / "scratch" / f"stage1_mdac_top_pex_{mode}.spice"

    docker_bin = shutil.which("docker") or "/Applications/Docker.app/Contents/Resources/bin/docker"
    cmd = [
        docker_bin, "run", "--rm",
        "-v", f"{ROOT}:/workspace",
        "-e", f"GDS_PATH=/workspace/scratch/{FLAT_GDS.name}",
        "-e", f"TOP_CELL={top_name}",
        "-e", f"OUT_SPICE=/workspace/scratch/{out_spice.name}",
        "-e", f"USE_EXTRESIST={'1' if args.extresist else '0'}",
        "hpretl/iic-osic-tools:latest",
        "--skip",
        "bash", "-c",
        "cd /workspace/scratch && magic -dnull -noconsole -rcfile $PDK_ROOT/sky130A/libs.tech/magic/sky130A.magicrc /workspace/scripts/extract_stage1_pex.tcl",
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True)
    log_path = ROOT / "scratch" / f"magic_pex_stage1_{mode}.log"
    log_path.write_text(proc.stdout + "\n--- STDERR ---\n" + proc.stderr, encoding="utf-8")
    if proc.returncode != 0:
        print(f"[FAIL] Magic exited with code {proc.returncode}; see {log_path}")
        print(proc.stdout[-2000:])
        print(proc.stderr[-2000:])
        return proc.returncode

    if not out_spice.exists():
        print(f"[FAIL] Expected netlist not found: {out_spice}")
        return 1

    summary = parse_spice_summary(out_spice)
    warns = [ln for ln in (proc.stdout + "\n" + proc.stderr).splitlines() if "warning" in ln.lower() or "error" in ln.lower() or "short" in ln.lower()]
    summary["magic_warning_or_error_lines"] = len(warns)
    summary["sample_warnings"] = warns[:10]
    out_json = ROOT / "scratch" / f"stage1_mdac_top_pex_{mode}_summary.json"
    out_json.write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print(json.dumps(summary, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
