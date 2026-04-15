#!/bin/bash
# ============================================================
# Otter -- ACR Launch Script
# ============================================================
# One-command startup for operators on ACR servers (lcls-srv01).
#
# Prerequisites:
#   1. The Otter LiteLLM proxy must be running on s3df (iana):
#      cd /sdf/group/mli/zhezhang/AgenticOpt/Otter
#      ./services/litellm-proxy/start_proxy.sh --bg
#
#   2. The AgenticOpt/ tree must be copied to this ACR server
#      (see ACR_MANAGE.md for deployment instructions)
#
# Usage:
#   ./launch_acr.sh
# ============================================================

set -e

# ---- Configuration ----
ACR_ROOT="/home/physics/zhezhang/AgenticOpt"
OTTER_ROOT="${ACR_ROOT}/Otter"
TUNNEL_PORT=4001          # Otter-specific port (my-control-assistant uses 4000)
IANA_HOST="iana"          # s3df host running the LiteLLM proxy

# Badger archive lives natively on ACR — no mirror needed here
export BADGER_ARCHIVE_ROOT="/home/physics/badger/archive"
export OTTER_ROOT

# ---- Step 1: Check/establish SSH tunnel to LiteLLM proxy ----
if ss -tln 2>/dev/null | grep -q ":${TUNNEL_PORT} "; then
    echo "SSH tunnel already active on port ${TUNNEL_PORT}."
else
    echo "Setting up LLM tunnel to s3df (${IANA_HOST}) on port ${TUNNEL_PORT}..."

    if command -v autossh &>/dev/null; then
        autossh -f -N -L ${TUNNEL_PORT}:localhost:${TUNNEL_PORT} -J mcclogin ${IANA_HOST}
    else
        ssh -f -N -L ${TUNNEL_PORT}:localhost:${TUNNEL_PORT} -J mcclogin ${IANA_HOST}
    fi

    sleep 1

    if ss -tln 2>/dev/null | grep -q ":${TUNNEL_PORT} "; then
        echo "Tunnel established on port ${TUNNEL_PORT}."
    else
        echo "WARNING: Tunnel may not be active. LLM calls might fail."
        echo "Set up manually with:"
        echo "  ssh -f -N -L ${TUNNEL_PORT}:localhost:${TUNNEL_PORT} -J mcclogin ${IANA_HOST}"
    fi
fi

# ---- Step 2: Activate environment ----
if [ -f "${ACR_ROOT}/.venv/bin/activate" ]; then
    source "${ACR_ROOT}/.venv/bin/activate"
else
    echo "ERROR: venv not found at ${ACR_ROOT}/.venv"
    echo "Please ensure the AgenticOpt tree is properly deployed to ACR."
    exit 1
fi

# Load ACR environment variables
ENV_FILE="${OTTER_ROOT}/.env.acr"
if [ -f "$ENV_FILE" ]; then
    set -a
    source "$ENV_FILE"
    set +a
else
    echo "WARNING: .env.acr not found at $ENV_FILE"
fi

# ---- Step 3: Launch agent ----
cd "${OTTER_ROOT}"
echo "Launching Otter (ACR mode)..."
echo "  Archive: ${BADGER_ARCHIVE_ROOT}"
echo "  Proxy:   localhost:${TUNNEL_PORT}"
osprey chat --tui --config config.acr.yml
