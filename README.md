# SKY130 Open-Source Analog/Mixed-Signal Design & AI Layout Workspace

Programmatic SKY130 circuit & layout generators for parallel **SKY130 ↔ TSMC 180nm** analog IC development (starting with the GigaSphere 18-stage pipelined ADC).

## Quickstart (macOS or Linux)

```bash
# 1. Install mirrored Python venv, pinned sky130A PDK, and reference EDA repos
./bootstrap_env.sh
source env.sh

# 2. Verify end-to-end gdsfactory + klayout + ngspice SKY130 flow
python scripts/smoke_test.py

# 3. Generate the DRC-clean, M1-M3 routed GigaSphere Tier-A 3.3 V Telescopic OTA
python generators/telescopic_ota_sky130.py

# 4. Run automated KLayout sky130A_mr.drc (FEOL + BEOL + OFFGRID)
python scripts/run_klayout_drc.py scratch/gigasphere_tierA_telescopic_ota_sky130.gds
```

## Directory Layout

- `generators/` — PDK-adapter-driven `gdsfactory` layout generators (`telescopic_ota_sky130.py`)
- `scripts/` — End-to-end smoke tests (`smoke_test.py`) and automated KLayout DRC runner (`run_klayout_drc.py`)
- `env.sh` / `bootstrap_env.sh` / `requirements.txt` — Reproducible Mac ↔ Linux environment setup
- *(Mirrored locally, gitignored)* `pdk/sky130A/`, `skywater-pdk/`, `repos/`, `.venv/`, `scratch/`
