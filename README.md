# SKY130 Open-Source Analog/Mixed-Signal Design & AI Layout Workspace

Programmatic SKY130 circuit & layout generators for parallel **SKY130 ↔ TSMC 180nm** analog IC development, featuring the **GigaSphere 18-stage `K = 3` Dual-Domain (`3.3 V` + `1.8 V LVT`) Pipelined ADC**.

## Current Milestone Summary (Complete HPGe Front-End + `K = 3` 18-Stage MoA ADC Channel)

- **HPGe 2-Stage CSA + Replica Dummy CSA (`generators/csa_sky130.py`):**
  - `gigasphere_csa_sky130` (`268.54 × 137.49 µm`, `0` DRC, **LVS PASS**, C+CC & R+C+CC PEX): 2-stage NMOS-input ABBA common-centroid folded-cascode + rail-to-rail PMOS CS CSA (`C_F = 100 fF`, `99.0 dB` DC gain, `1.88 ns` rise time, **`529 / 469 e⁻ rms` ENC = `3.53 keV` FWHM @ `1.332 MeV` $^{60}\text{Co}$** at `−200 °C` / `73 K`, `0.70 nA` in `PDN_CH = 1`).
  - `gigasphere_csa_dummy_ref_sky130` (`208.32 × 175.09 µm`, `0` DRC, **LVS PASS**, C+CC PEX): shared 1-per-8ch replica CSA + programmable `±I_SHIFT` bipolar baseline offset (`+6 dB` unipolar ADC range recovery) + `RC` filter + unity-gain buffer (`0.86 mW/ch`, `+0.4 e⁻` quadrature noise impact).
- **Co-Optimized 4th-Order Bessel-Thomson S2D AAF (`generators/aaf_bessel4_s2d_sky130.py`):**
  - `gigasphere_aaf_bessel4_s2d_sky130` (`402.30 × 214.09 µm`, `0` DRC, **LVS PASS**, C+CC PEX): `G_0 = 3.007 V/V`, `> 260 V/µs` output stage + `1.0 pF` diff / `2× 0.6 pF` CM kickback absorber, 3-bit `FC_SEL[2:0]`, `AMON_EN` tap, `0.58 nA` in `PDN_CH = 1`.
- **Full 18-Stage Channel (`generators/pipeline_18stage_moa_sky130.py`):** **`4147.89 × 639.42 µm` (`2.652 mm²`)**, **0 KLayout `sky130A_mr.drc`** violations, **strict hierarchical Magic + Netgen LVS PASS**.

## Documentation

- [HPGe CSA Trade-Offs, Layout & Full-Chain Co-Simulation Report](docs/CSA_AND_FULL_CHAIN_REPORT.md)
- [Power Architecture, SPI Dynamic-Bias Control & Per-Channel Powerdown Spec](docs/GIGASPHERE_POWER_AND_SPI_SPEC.md)
- [Analog Layout Playbook](docs/ANALOG_LAYOUT_PLAYBOOK.md)
- [QFN-88 Padring & Multi-Channel Package Plan](docs/QFN88_PADRING_SPEC.md)

## Quickstart (macOS or Linux)

```bash
# 1. Install mirrored Python venv, pinned sky130A PDK, and reference EDA repos
./bootstrap_env.sh
source env.sh

# 2. Generate the K=3 18-stage MoA channel + SPI/powerdown/refbuf support blocks
PYTHONPATH=. .venv/bin/python -m generators.pipeline_18stage_moa_sky130
PYTHONPATH=. .venv/bin/python -m generators.dyn_bias_ctrl_sky130
PYTHONPATH=. .venv/bin/python -m generators.ch_pdn_bias_mux_sky130
PYTHONPATH=. .venv/bin/python -m generators.telescopic_ota_dyn_sky130
PYTHONPATH=. .venv/bin/python -m generators.vref18_buffer_sky130

# 3. Run automated KLayout sky130A_mr.drc (FEOL + BEOL + OFFGRID)
.venv/bin/python scripts/run_klayout_drc.py $(pwd)/scratch/gigasphere_dyn_bias_ctrl_sky130.gds

# 4. Run strict Magic + Netgen LVS (Docker hpretl/iic-osic-tools)
.venv/bin/python scripts/run_magic_netgen_lvs.py scratch/gigasphere_dyn_bias_ctrl_sky130.gds circuits/gigasphere_dyn_bias_ctrl_sky130.spice gigasphere_dyn_bias_ctrl_sky130

# 5. Run Post-Layout Magic C+CC PEX Audits (Dynamic Bias, One-Shots, Cryo, & Full PDN_CH)
PYTHONPATH=. .venv/bin/python scripts/sim_pdn_and_dyn_audit.py
PYTHONPATH=. .venv/bin/python scripts/sim_adc_cryo_m200c.py
```

## Directory Layout

- `generators/` — Programmatic `gdsfactory` layout + golden LVS SPICE generators for all GigaSphere stages, OTAs, sub-ADCs, MIM arrays, reference buffers, and SPI/powerdown controllers
- `circuits/` — Golden LVS SPICE schematics emitted by generators
- `scripts/` — Automated KLayout DRC (`run_klayout_drc.py`), Magic+Netgen LVS (`run_magic_netgen_lvs.py`), and post-layout Magic C+CC PEX simulation suites
- `docs/` — Architecture, SPI/powerdown spec, QFN-88 padring, and analog layout playbooks
- *(Mirrored locally, gitignored)* `pdk/sky130A/`, `skywater-pdk/`, `repos/`, `.venv/`, `scratch/`
