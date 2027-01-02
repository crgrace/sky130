# SKY130 Open-Source Analog/Mixed-Signal Design & AI Layout Workspace

Programmatic SKY130 circuit & layout generators for parallel **SKY130 ↔ TSMC 180nm** analog IC development, featuring the **GigaSphere 18-stage `K = 3` Dual-Domain (`3.3 V` + `1.8 V LVT`) Pipelined ADC**.

## Current Milestone Summary (`K = 3` 18-Stage MoA Channel)

- **Full 18-Stage Channel (`generators/pipeline_18stage_moa_sky130.py`):** **`4147.89 × 639.42 µm` (`2.652 mm²`)**, **0 KLayout `sky130A_mr.drc`** violations, **strict hierarchical Magic + Netgen LVS PASS**.
- **Cryo-Proof (`−200°C` / `73 K`):** `1.8 V` back-end (`S4–S17` Tier-C + `vref18_buf` + `ch_pdn_bias_mux` 1.8 V bank) uses `LVTN (125, 44)` + full CMOS TGATEs (`7.52 mW` core / `8.06 mW` w/ ref buf, `12.00 b` Phase-B ENOB, `83.0 dB` SFDR at `−200°C` on real Magic C+CC PEX).
- **SPI Dynamic Biasing & Per-Channel Powerdown:**
  - `gigasphere_dyn_bias_ctrl_sky130` (`417.19 × 72.64 µm`, `0` DRC, LVS PASS): 4-tap starved-inverter one-shot (`1.84 / 2.92 / 4.28 / 5.22 ns`) + SPI mode decoder (`SLEEP_EN`, `BOOST_EN`, `BOOST_PW[1:0]`, `REF18_BUF_EN`, `PDN_CH`).
  - `gigasphere_tierA_telescopic_ota_dyn_sky130` (`198.32 × 107.04 µm`, `0` DRC, LVS PASS): symmetrically-gated 3-leg (`20/45/35%`) `M9 + M7/M8` dynamic OTA (`−66.3%` OTA power in Mode `11`, `2.74 nA` in `PDN_CH = 1`).
  - `gigasphere_ch_pdn_bias_mux_sky130` (`146.28 × 38.44 µm`, `0` DRC, LVS PASS): per-channel `3.3 V` + `1.8 V LVT` bias-tap TGATE disconnect & rail-clamp mux; full 18-stage channel `PDN_CH = 1` leakage = **`0.230 µW`** (`42,586×` cut vs `9.8 mW` active).
  - `gigasphere_vref18_buf_sky130` (`163.07 × 67.49 µm`, `0` DRC, LVS PASS): internal defeat-able `1.8 V` reference buffer (`< 1 mV` DC error from `+27°C` to `−200°C`, `0.003 nA` Hi-Z defeat).

## Documentation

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
