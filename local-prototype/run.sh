#!/bin/bash
set -euo pipefail

# Install dependencies with uv (creates .venv on first run).
echo "Installing dependencies with uv..."
uv sync

# No Azure auth needed — Foundry Local runs the model on this machine.
# The first invocation downloads `phi-4-mini` (~2.5 GB), which can take a while.
echo "Running fraud detection demo (Foundry Local, $FOUNDRY_LOCAL_MODEL)..."
uv run python -u demo_simulation.py
