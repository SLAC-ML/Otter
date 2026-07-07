#!/bin/bash
# ============================================================
# Otter -- ACR Launch Script  (LCLS + FACET-II)
# ============================================================
# One-command startup for operators on an ACR.
#
#   ./launch_acr.sh [lcls|facet]      (default: lcls)
#
# Network model: Otter talks to the SLAC AI gateway
# (https://ai-api.slac.stanford.edu/v1) through the host's corporate
# HTTP proxy. No LiteLLM proxy, no SSH tunnel.
#   lcls  -> lcls-srv01 via lcls-prod03:3128
#   facet -> facet-srv20 via 134.79.151.23:3128
#
# Prerequisite: the AgenticOpt/ tree must be deployed to this ACR
# (run `./acr_manage.sh sync <target>` from s3df, then transfer).
# ============================================================

set -e

TARGET="${1:-lcls}"
case "${TARGET}" in
  lcls)
    ACR_ROOT="/home/physics/zhezhang/AgenticOpt"
    LLM_PROXY="http://lcls-prod03.slac.stanford.edu:3128"
    NO_PROXY_EXTRA="lcls-archapp.slac.stanford.edu"
    BADGER_ARCHIVE_ROOT="/home/physics/badger/archive"
    BADGER_RESOURCES_ROOT="/home/physics/badger/resources"
    BADGER_PLUGIN_ROOT="/home/physics/badger/resources/dev/plugins"
    ;;
  facet)
    ACR_ROOT="/home/fphysics/zhezhang/AgenticOpt"
    LLM_PROXY="http://134.79.151.23:3128"   # facet-srv20 corporate proxy
    NO_PROXY_EXTRA=""                         # FACET archiver host: add if/when known
    BADGER_ARCHIVE_ROOT=""                    # badger-archive MCP disabled for FACET
    BADGER_RESOURCES_ROOT="/home/fphysics/badger/resources"
    BADGER_PLUGIN_ROOT="/home/fphysics/badger/resources/dev/plugins"
    ;;
  *)
    echo "Unknown target '${TARGET}'. Use: lcls | facet" >&2; exit 1 ;;
esac
OTTER_ROOT="${ACR_ROOT}/Otter"

echo "Launching Otter — target=${TARGET}  (root=${ACR_ROOT})"

# ---- Sanitize PYTHONPATH ----
# ACR default shell env may set a PYTHONPATH (e.g. /usr/local/lcls/tools)
# that shadows venv packages. Unset so each venv relies on its own
# site-packages; MCP servers get a targeted PYTHONPATH via .mcp.json.
unset PYTHONPATH

# ---- SLAC API gateway via the host corporate proxy ----
# The osprey-spawned translation proxy (localhost:<port>) forwards to
# https://ai-api.slac.stanford.edu/v1 and must use the corporate proxy
# to reach that host. Claude Code talks to localhost:<port> only.
export HTTPS_PROXY="${LLM_PROXY}"
export HTTP_PROXY="${LLM_PROXY}"
# Bypass the proxy for loopback (translation proxy) and on-network
# services. The SLAC gateway INTENTIONALLY stays proxied.
export NO_PROXY="localhost,127.0.0.1${NO_PROXY_EXTRA:+,${NO_PROXY_EXTRA}}"

# ---- Badger env vars for the MCP servers ----
export BADGER_RESOURCES_ROOT
export BADGER_PLUGIN_ROOT
[ -n "${BADGER_ARCHIVE_ROOT}" ] && export BADGER_ARCHIVE_ROOT
export OTTER_EPICS_GATEWAY=""   # empty → direct CA on the ACR control network
export OTTER_ROOT

# ---- FACET autonomous-tuning env vars ----
# The facet-mcp env_worker spawns the stage scripts under the unified .venv
# (agent framework + FACET stack are now one venv; .facet-venv is retired).
# BADGER_RESOURCES (no _ROOT suffix) points at the data artifact:
#   <BADGER_RESOURCES>/facet/plugins/environments/inj_emit/...
#   <BADGER_RESOURCES>/facet/aboed/*.pt ; <BADGER_RESOURCES>/base/...
export BADGER_RESOURCES="${ACR_ROOT}/facet-resources"
export FACET_VENV_PY="${ACR_ROOT}/.venv/bin/python"

# ---- Activate environment ----
if [ -f "${ACR_ROOT}/.venv/bin/activate" ]; then
    source "${ACR_ROOT}/.venv/bin/activate"
else
    echo "ERROR: venv not found at ${ACR_ROOT}/.venv — deploy the tree first." >&2
    exit 1
fi

# ---- Load environment (SLAC_API_KEY etc.) ----
for ENV_FILE in "${OTTER_ROOT}/.env.acr" "${OTTER_ROOT}/.env"; do
    if [ -f "$ENV_FILE" ]; then
        set -a; source "$ENV_FILE"; set +a
        echo "Loaded env from $ENV_FILE"; break
    fi
done
if [ -z "${SLAC_API_KEY:-}" ]; then
    echo "WARNING: SLAC_API_KEY not set — LLM calls will fail"
fi

# ---- MCP server startup / tool timeouts ----
# The FIRST launch after an rsync has a COLD page cache, so the heavy imports
# are slow: badger-archive pulls in badger -> xopt -> botorch -> torch
# (~8s warm, much more cold) and osprey's control_system import was measured at
# ~19s cold. Claude Code's default 30s MCP startup timeout (MCP_TIMEOUT) fires
# before they finish and drops `badger-archive` and `controls` (facet-mcp uses
# a lighter stack and beats the default). Give cold starts headroom; warm
# launches still connect in ~5s. Tool timeout is also raised — the first
# archive query builds the run index, which can be slow cold.
export MCP_TIMEOUT="${MCP_TIMEOUT:-120000}"                 # MCP server startup (ms)
export MCP_CONNECT_TIMEOUT="${MCP_CONNECT_TIMEOUT:-120000}" # MCP connection establish (ms) — the gate the failure log hit
export MCP_TOOL_TIMEOUT="${MCP_TOOL_TIMEOUT:-120000}"       # MCP tool call (ms)

# ---- Offline web/vendor assets (air-gapped ACR) ----
# osprey v2026.5.0 stopped bundling web vendor JS/CSS (Plotly, xterm,
# highlight.js, KaTeX) and defaults to loading them from a CDN. The ACR has no
# internet, so switch the interfaces (dashboards, data-viz, web terminal) to the
# locally-bundled assets under osprey/.../interfaces/**/static/vendor/. Those
# were populated on s3df with `osprey vendor fetch` and ship in the synced tree;
# if they ever go missing, re-run the fetch on s3df and re-sync.
export OSPREY_OFFLINE="${OSPREY_OFFLINE:-1}"

# ---- Regenerate Claude Code artifacts (regen reads config.yml) ----
cd "${OTTER_ROOT}"
osprey claude regen 2>&1 | tail -5

# ---- Launch agent ----
echo ""
echo "Launching Otter (${TARGET} ACR mode)..."
echo "  Resources: ${BADGER_RESOURCES_ROOT}"
echo "  Archive:   ${BADGER_ARCHIVE_ROOT:-<disabled>}"
echo "  LLM:       SLAC gateway via ${HTTPS_PROXY}"
osprey claude chat
