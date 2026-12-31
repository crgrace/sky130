#!/usr/bin/env bash
# Activate the local SKY130 open-source EDA environment
export SKY130_WORKSPACE="/Users/tito/Projects/sky130"
export PDK_ROOT="${SKY130_WORKSPACE}/pdk"
export PDK="sky130A"
export PDKPATH="${PDK_ROOT}/${PDK}"

if [ -f "${SKY130_WORKSPACE}/.venv/bin/activate" ]; then
    source "${SKY130_WORKSPACE}/.venv/bin/activate"
fi

# Open any GDS file in KLayout with SKY130 layer properties loaded automatically
klayout-sky130() {
    local klayout_bin="/Applications/klayout.app/Contents/MacOS/klayout"
    local lyp="${PDKPATH}/libs.tech/klayout/tech/sky130A.lyp"
    if [ ! -x "${klayout_bin}" ]; then
        klayout_bin="klayout"
    fi
    "${klayout_bin}" -l "${lyp}" "$@" &
}
alias kls='klayout-sky130'

echo "SKY130 environment activated:"
echo "  PDK_ROOT = ${PDK_ROOT}"
echo "  PDK      = ${PDK}"
echo "  Python   = $(which python)"
echo "  ngspice  = $(which ngspice)"
echo "  yosys    = $(which yosys)"
echo "  viewer   = kls <file.gds>  (or klayout-sky130 <file.gds>)"
