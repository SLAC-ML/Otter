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
# The facet-mcp env_worker spawns the stage scripts under .facet-venv.
# BADGER_RESOURCES (no _ROOT suffix) points at the data artifact:
#   <BADGER_RESOURCES>/facet/plugins/environments/inj_emit/...
#   <BADGER_RESOURCES>/facet/aboed/*.pt ; <BADGER_RESOURCES>/base/...
export BADGER_RESOURCES="${ACR_ROOT}/facet-resources"
export FACET_VENV_PY="${ACR_ROOT}/.facet-venv/bin/python"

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
