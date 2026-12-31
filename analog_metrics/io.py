"""Generic waveform loaders for ngspice wrdata and Cadence Spectre/Maestro CSV."""

from __future__ import annotations

import csv
from pathlib import Path

import numpy as np


def load_wrdata(path: Path) -> np.ndarray:
    """Load an ngspice `wrdata` (with `wr_singlescale` + `wr_vecnames`) ASCII file."""
    return np.loadtxt(path, skiprows=1)


def load_csv_waveforms(path: Path) -> dict[str, np.ndarray]:
    """Load a headered CSV (e.g., Cadence Maestro/ViVA export) into column arrays."""
    with path.open("r", encoding="utf-8", newline="") as fh:
        reader = csv.DictReader(fh)
        cols: dict[str, list[float]] = {k.strip(): [] for k in (reader.fieldnames or [])}
        for row in reader:
            for k, v in row.items():
                if v is not None and v.strip() != "":
                    cols[k.strip()].append(float(v))
    return {k: np.asarray(v, dtype=np.float64) for k, v in cols.items()}
