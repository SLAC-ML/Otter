#!/bin/bash
# ============================================================
# Otter -- ACR Launch Script
# ============================================================
# One-command startup for operators on ACR (lcls-srv01).
#
# Network model: Otter talks directly to the SLAC AI gateway
# (https://ai-api.slac.stanford.edu/v1) via ACR's corporate HTTP
# proxy (lcls-prod03:3128). No LiteLLM proxy, no SSH tunnel.
#
# Prerequisite:
#   1. The AgenticOpt/ tree must be deployed to this ACR server
#      (see ACR_MANAGE.md). Run `./acr_manage.sh sync` from s3df
#      to refresh code.
#
# Usage:
#   ./launch_acr.sh
# ============================================================

set -e

# ---- Configuration ----
ACR_ROOT="/home/physics/zhezhang/AgenticOpt"
OTTER_ROOT="${ACR_ROOT}/Otter"

# ---- SLAC API gateway via ACR corporate proxy ----
export HTTPS_PROXY="http://lcls-prod03.slac.stanford.edu:3128"
export HTTP_PROXY="http://lcls-prod03.slac.stanford.edu:3128"
# Don't proxy localhost / LCLS control network
export NO_PROXY="localhost,127.0.0.1,.slac.stanford.edu"

# ---- Badger env vars for the MCP server ----
export BADGER_ARCHIVE_ROOT="/home/physics/badger/archive"
export BADGER_RESOURCES_ROOT="/home/physics/badger/resources"
export BADGER_PLUGIN_ROOT="/home/physics/badger/resources/dev/plugins"
export OTTER_EPICS_GATEWAY=""   # empty → direct CA on ACR
export OTTER_ROOT

# ---- Activate environment ----
if [ -f "${ACR_ROOT}/.venv/bin/activate" ]; then
    source "${ACR_ROOT}/.venv/bin/activate"
else
    echo "ERROR: venv not found at ${ACR_ROOT}/.venv"
    echo "Please ensure the AgenticOpt tree is properly deployed to ACR."
    exit 1
fi

# ---- Load ACR .env (for SLAC_API_KEY etc.) ----
ENV_FILE="${OTTER_ROOT}/.env.acr"
if [ -f "$ENV_FILE" ]; then
    set -a
    source "$ENV_FILE"
    set +a
else
    echo "WARNING: .env.acr not found at $ENV_FILE"
fi

# ---- Launch agent ----
cd "${OTTER_ROOT}"
echo "Launching Otter (ACR mode)..."
echo "  Archive:   ${BADGER_ARCHIVE_ROOT}"
echo "  Resources: ${BADGER_RESOURCES_ROOT}"
echo "  LLM:       SLAC gateway via ${HTTPS_PROXY}"
osprey chat --tui --config config.acr.yml
