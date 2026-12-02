#!/usr/bin/env bash
# Install all three projects in editable mode (run from anywhere).
set -euo pipefail
cd "$(dirname "$0")/.."
pip3 install -q -e "./fastna-client[dev]" -e "./fastna-gateway[dev]" -e "./seqscreen[dev]"
