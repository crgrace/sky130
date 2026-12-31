#!/usr/bin/env bash
# Bootstrap the mirrored SKY130 PDK, Python .venv, and third-party EDA repos
# identically on macOS or Linux.
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SKY130_CIEL_REV="354ca965b3ea7bc881dc849e27f00d1e1d7a2376"
PYTHON_BIN="${PYTHON_BIN:-python3.12}"

echo "=== 1. Creating Python venv (${PYTHON_BIN}) ==="
"${PYTHON_BIN}" -m venv "${ROOT_DIR}/.venv"
"${ROOT_DIR}/.venv/bin/pip" install --upgrade pip
"${ROOT_DIR}/.venv/bin/pip" install -r "${ROOT_DIR}/requirements.txt"

echo "=== 2. Downloading pinned sky130A PDK (${SKY130_CIEL_REV}) ==="
"${ROOT_DIR}/.venv/bin/ciel" enable \
  --pdk-root "${ROOT_DIR}/pdk" \
  --pdk-family sky130 \
  "${SKY130_CIEL_REV}"

echo "=== 3. Cloning foundational & reference EDA repos ==="
[ -d "${ROOT_DIR}/skywater-pdk" ] || git clone https://github.com/google/skywater-pdk.git "${ROOT_DIR}/skywater-pdk"
mkdir -p "${ROOT_DIR}/repos"
for repo in \
  iic-jku/iic-osic-tools \
  idea-fasoc/OpenFASOC \
  gdsfactory/skywater130 \
  fossi-foundation/cace \
  ALIGN-analoglayout/ALIGN-public \
  RTimothyEdwards/open_pdks
do
  name="$(basename "${repo}")"
  [ -d "${ROOT_DIR}/repos/${name}" ] || git clone --depth 1 "https://github.com/${repo}.git" "${ROOT_DIR}/repos/${name}"
done

echo "=== Done! Run 'source env.sh' to activate. ==="
