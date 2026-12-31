"""Simulator-agnostic analog/mixed-signal measurement & post-processing package.

Designed to be extracted into its own standalone repository (`analog_metrics`)
and work identically on CSV / ASCII waveform exports from ngspice (SKY130) or
Cadence Spectre / Maestro (TSMC 180nm).
"""

from .io import load_wrdata, load_csv_waveforms
from .ota import analyze_ota_ac, analyze_ota_dc_compression
from .mdac import analyze_mdac_legendre_sweep
from .switch import analyze_bootstrap_switch
from .comparator import analyze_comparator_delays

__all__ = [
    "load_wrdata",
    "load_csv_waveforms",
    "analyze_ota_ac",
    "analyze_ota_dc_compression",
    "analyze_mdac_legendre_sweep",
    "analyze_bootstrap_switch",
    "analyze_comparator_delays",
]
