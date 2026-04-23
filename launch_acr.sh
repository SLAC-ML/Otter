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

# ---- Sanitize PYTHONPATH ----
# ACR default shell env sets PYTHONPATH=/usr/local/lcls/tools/python/toolbox
# which contains a Python-2-syntax `watchdog.py` that shadows the real
# watchdog package (needed by osprey's artifact gallery). Unsetting lets
# each venv/subprocess rely on its own site-packages. The badger-archive
# MCP server still gets a targeted PYTHONPATH via .mcp.json, so its own
# module layout is unaffected.
unset PYTHONPATH

# ---- SLAC API gateway via ACR corporate proxy ----
# The translation proxy (osprey-spawned, localhost:<port>) forwards
# requests to https://ai-api.slac.stanford.edu/v1 and must go through
# the ACR corporate proxy to reach that host. Claude Code itself
# talks to localhost:<port> only — that's what NO_PROXY covers.
#
# DO NOT add .slac.stanford.edu to NO_PROXY: that would prevent the
# translation proxy from using HTTPS_PROXY to reach the SLAC endpoint.
export HTTPS_PROXY="http://lcls-prod03.slac.stanford.edu:3128"
export HTTP_PROXY="http://lcls-prod03.slac.stanford.edu:3128"
# Bypass the corporate proxy for on-network services (EPICS archiver).
# ai-api.slac.stanford.edu INTENTIONALLY stays proxied (reached via
# lcls-prod03 from ACR). lcls-archapp is reachable directly on the
# control network and should skip the proxy.
export NO_PROXY="localhost,127.0.0.1,lcls-archapp.slac.stanford.edu"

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

# ---- Load environment (SLAC_API_KEY etc.) ----
# Prefer .env.acr for ACR-specific overrides, fall back to .env.
for ENV_FILE in "${OTTER_ROOT}/.env.acr" "${OTTER_ROOT}/.env"; do
    if [ -f "$ENV_FILE" ]; then
        set -a
        source "$ENV_FILE"
        set +a
        echo "Loaded env from $ENV_FILE"
        break
    fi
done
if [ -z "${SLAC_API_KEY:-}" ]; then
    echo "WARNING: SLAC_API_KEY not set — LLM calls will fail"
fi

# ---- Regenerate Claude Code artifacts ----
# osprey claude regen always reads config.yml; acr_manage.sh sync
# staged config.yml with the ACR config's contents, so this picks
# up the right paths for .mcp.json / .claude/settings.json.
cd "${OTTER_ROOT}"
osprey claude regen 2>&1 | tail -5

# ---- Launch agent ----
echo ""
echo "Launching Otter (ACR mode)..."
echo "  Archive:   ${BADGER_ARCHIVE_ROOT}"
echo "  Resources: ${BADGER_RESOURCES_ROOT}"
echo "  LLM:       SLAC gateway via ${HTTPS_PROXY}"
osprey claude chat
