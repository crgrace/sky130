#!/usr/bin/env bash
# Activate the local SKY130 open-source EDA environment
export SKY130_WORKSPACE="/Users/tito/Projects/sky130"
export PDK_ROOT="${SKY130_WORKSPACE}/pdk"
export PDK="sky130A"
export PDKPATH="${PDK_ROOT}/${PDK}"

if [ -f "${SKY130_WORKSPACE}/.venv/bin/activate" ]; then
    source "${SKY130_WORKSPACE}/.venv/bin/activate"
fi

echo "SKY130 environment activated:"
echo "  PDK_ROOT = ${PDK_ROOT}"
echo "  PDK      = ${PDK}"
echo "  Python   = $(which python)"
echo "  ngspice  = $(which ngspice)"
echo "  yosys    = $(which yosys)"
