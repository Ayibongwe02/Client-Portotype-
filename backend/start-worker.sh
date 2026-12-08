#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
export PYTHONPATH="${PYTHONPATH:-.}:$(pwd):$(pwd)/delivery:$(pwd)/data:$(pwd)/engine:$(pwd)/execution:$(pwd)/api"
export ROLE="${ROLE:-worker}"
echo "[mayi] starting worker (ROLE=${ROLE})"
exec python -m worker.main
