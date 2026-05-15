#!/bin/bash
# ============================================================
# Otter ACR Deployment Manager
# ============================================================
# Push code + venv updates from s3df (iana) to ACR (lcls-srv01).
# ACR has no external network, so we prepare everything on s3df,
# stage on mcclogin (which both sides can reach), fix hard-coded
# paths, and the user pulls to ACR from there.
#
# LLM traffic on ACR goes directly to ai-api.slac.stanford.edu
# through ACR's corporate HTTP proxy (lcls-prod03:3128), so there
# is no LiteLLM proxy or SSH tunnel to manage.
#
# Usage:
#   ./acr_manage.sh sync    -- Push code + venv to mcclogin staging
#   ./acr_manage.sh status  -- Check ACR deployment + LLM reachability
# ============================================================

set -euo pipefail

# ---- Configuration ----
S3DF_ROOT="/sdf/group/mli/zhezhang/AgenticOpt"
ACR_ROOT="/home/physics/zhezhang/AgenticOpt"
ACR_HOST="lcls-srv01"
ACR_USER="physics"
MCC_HOST="mcclogin"
S3DF_USER="zhezhang"
ACR_PORTABLE_PY="/home/physics/zhezhang/Agentic/.python-3.11/bin/python3.11"
STAGING="/sdf/group/mli/zhezhang/agenticopt-staging"

SSH_ACR="ssh -A -J ${S3DF_USER}@${MCC_HOST} ${ACR_USER}@${ACR_HOST}"

info()  { echo "[INFO]  $*"; }
ok()    { echo "[OK]    $*"; }
warn()  { echo "[WARN]  $*"; }
err()   { echo "[ERROR] $*" >&2; }

# ---- sync ----
do_sync() {
    info "Syncing AgenticOpt from s3df to mcclogin staging..."
    echo ""

    # Step 1: LOCAL rsync to a staging dir on the same NFS share.
    # /sdf/group/mli/zhezhang/ is mounted on both iana AND mcclogin,
    # so this is a local-disk copy (fast) — no network hop to mcclogin.
    # Keep the ML stack (torch/xopt/badger) because Otter will later
    # drive Badger programmatically to load and run proposed routines
    # on ACR. Only strip obviously-unused packages: GUI (PyQt5),
    # web-panel helper (playwright), and Google Sheets client.
    info "Step 1/3: local rsync ${S3DF_ROOT} → ${STAGING} (via NFS, no network)"
    info "  (modest slim: drops playwright, PyQt5, googleapi — keeps torch/xopt/badger)"
    mkdir -p "${STAGING}"
    rsync -a --info=progress2 \
        --delete \
        --exclude='/badger-archive/' \
        --exclude='/badger-resources/' \
        --exclude='/Otter-legacy/' \
        --exclude='/Otter/_agent_data/' \
        --exclude='__pycache__/' \
        --exclude='.git/' \
        --exclude='*.pyc' \
        `# Playwright only — PyQt5 is kept because badger.errors imports it` \
        --exclude='.venv/lib/python3.11/site-packages/playwright/' \
        `# Google Sheets channel DB — not used` \
        --exclude='.venv/lib/python3.11/site-packages/googleapiclient/' \
        --exclude='.venv/lib/python3.11/site-packages/google_auth*/' \
        --exclude='.venv/lib/python3.11/site-packages/google_api_core/' \
        --exclude='.venv/lib/python3.11/site-packages/grpc/' \
        "${S3DF_ROOT}/" "${STAGING}/"
    ok "Code + venv staged at ${STAGING}/"
    echo ""

    # Step 2: Run path-fixup locally on the staged tree + swap
    # config.yml ← config.acr.yml so `osprey claude regen` on ACR
    # reads ACR paths (regen always reads config.yml).
    info "Step 2/3: fixing paths and swapping config.yml ← config.acr.yml"
    bash "${STAGING}/Otter/scripts/fix_venv_paths.sh" "${ACR_ROOT}" "${ACR_PORTABLE_PY}" "${STAGING}"
    if [ -f "${STAGING}/Otter/config.acr.yml" ]; then
        cp "${STAGING}/Otter/config.acr.yml" "${STAGING}/Otter/config.yml"
        ok "staged config.yml ← config.acr.yml"
    fi
    ok "Paths fixed for ACR_ROOT=${ACR_ROOT}, PYTHON=${ACR_PORTABLE_PY}"
    echo ""

    # Step 3: Report pull command for the user
    info "Step 3/3: staging complete"
    echo ""
    echo "========================================="
    echo "  Staging area ready on mcclogin"
    echo "========================================="
    echo ""
    echo "Now on ACR (${ACR_USER}@${ACR_HOST}), PULL:"
    echo "  ssh -J ${MCC_HOST} ${ACR_USER}@${ACR_HOST}"
    echo "  mkdir -p ${ACR_ROOT}"
    echo "  # mcclogin sees the same NFS staging path via ~/group/agenticopt-staging/"
    echo "  # Excludes keep ACR-local campaign state and operational logs intact,"
    echo "  # silencing the cosmetic 'cannot delete non-empty directory' warnings."
    echo "  rsync -az --delete --info=progress2 --partial \\\\"
    echo "      --exclude='Otter/_agent_data/' \\\\"
    echo "      --exclude='Otter/logs/' \\\\"
    echo "      ${MCC_HOST}:${STAGING}/ ${ACR_ROOT}/"
    echo ""
    echo "Then launch Otter (first time — verify env):"
    echo "  cd ${ACR_ROOT}/Otter"
    echo "  ./services/badger-archive-mcp/../../.venv/bin/python -c 'import osprey, badger.routine; print(\"ok\")'"
    echo "  ./launch_acr.sh"
    echo ""
}

# ---- status ----
do_status() {
    echo "========================================="
    echo "  Otter ACR Deployment Status"
    echo "========================================="
    echo ""

    # Does the Otter tree exist on ACR?
    ACR_CHECK=$(${SSH_ACR} "[ -d ${ACR_ROOT}/Otter ] && echo 'deployed' || echo 'missing'" 2>/dev/null || echo "unreachable")
    case "${ACR_CHECK}" in
        deployed)   ok "Otter tree present at ${ACR_ROOT}/Otter" ;;
        missing)    warn "Otter tree NOT deployed on ACR. Run: ./acr_manage.sh sync (then pull on ACR)" ;;
        *)          warn "Cannot reach ACR via SSH" ;;
    esac

    # Venv sanity
    VENV_CHECK=$(${SSH_ACR} "[ -x ${ACR_ROOT}/.venv/bin/python ] && ${ACR_ROOT}/.venv/bin/python --version 2>&1 || echo 'missing'" 2>/dev/null || echo "ssh_fail")
    case "${VENV_CHECK}" in
        Python*)    ok "Venv python: ${VENV_CHECK}" ;;
        missing)    warn "Venv python missing at ${ACR_ROOT}/.venv/bin/python" ;;
        *)          warn "Venv probe failed: ${VENV_CHECK}" ;;
    esac

    # Can ACR import osprey + badger.routine from the venv?
    IMPORT_CHECK=$(${SSH_ACR} "${ACR_ROOT}/.venv/bin/python -c 'import osprey, badger.routine; print(\"ok\")' 2>&1 | tail -1" 2>/dev/null || echo "ssh_fail")
    case "${IMPORT_CHECK}" in
        ok)         ok "Venv imports osprey + badger.routine cleanly" ;;
        *)          warn "Venv imports broken: ${IMPORT_CHECK}" ;;
    esac

    # claude binary on PATH inside venv
    CLAUDE_CHECK=$(${SSH_ACR} "${ACR_ROOT}/.venv/bin/claude --version 2>&1 | head -1 || echo 'missing'" 2>/dev/null || echo "ssh_fail")
    case "${CLAUDE_CHECK}" in
        *Claude\ Code*) ok "Claude Code CLI: ${CLAUDE_CHECK}" ;;
        missing)        warn "Claude CLI symlink missing at ${ACR_ROOT}/.venv/bin/claude" ;;
        *)              warn "Claude CLI probe failed: ${CLAUDE_CHECK}" ;;
    esac

    # SLAC gateway reachability through the corporate proxy
    LLM_CHECK=$(${SSH_ACR} "HTTPS_PROXY=http://lcls-prod03.slac.stanford.edu:3128 curl -sSf --max-time 10 -o /dev/null -w 'ok:%{http_code}' https://ai-api.slac.stanford.edu/v1 2>/dev/null || echo 'unreachable'" 2>/dev/null || echo "ssh_fail")
    case "${LLM_CHECK}" in
        ok:*)           ok "ACR → SLAC gateway via proxy: ${LLM_CHECK}" ;;
        unreachable)    warn "ACR → SLAC gateway via proxy: unreachable" ;;
        *)              warn "LLM probe failed: ${LLM_CHECK}" ;;
    esac

    echo ""
}

# ---- Main ----
case "${1:-}" in
    sync)   do_sync ;;
    status) do_status ;;
    *)
        echo "Usage: $0 {sync|status}"
        echo ""
        echo "  sync    Push code + slim venv to mcclogin staging (then pull from ACR)"
        echo "  status  Check deployment + LLM reachability on ACR"
        exit 1
        ;;
esac
