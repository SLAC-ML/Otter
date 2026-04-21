#!/bin/bash
# ============================================================
# Otter ACR Deployment Manager
# ============================================================
# Push code updates from s3df (iana) to ACR (lcls-srv01).
#
# Otter talks to the SLAC AI gateway directly via ACR's corporate
# HTTP proxy, so there's no LiteLLM proxy and no SSH tunnel to manage.
# This script is essentially just a rsync wrapper with path-fixups.
#
# Usage:
#   ./acr_manage.sh sync    -- Push code updates to mcclogin staging
#   ./acr_manage.sh status  -- Check what's deployed on ACR (read-only)
# ============================================================

set -euo pipefail

# ---- Configuration ----
S3DF_ROOT="/sdf/group/mli/zhezhang/AgenticOpt"
ACR_ROOT="/home/physics/zhezhang/AgenticOpt"
ACR_HOST="lcls-srv01"
ACR_USER="physics"
MCC_HOST="mcclogin"
S3DF_USER="zhezhang"

SSH_ACR="ssh -A -J ${S3DF_USER}@${MCC_HOST} ${ACR_USER}@${ACR_HOST}"

info()  { echo "[INFO]  $*"; }
ok()    { echo "[OK]    $*"; }
warn()  { echo "[WARN]  $*"; }
err()   { echo "[ERROR] $*" >&2; }

# ---- sync ----
do_sync() {
    info "Syncing code from s3df to mcclogin staging..."
    echo ""

    STAGING="/tmp/agenticopt-staging"

    # Step 1: rsync to mcclogin. Skip the mirror (ACR has the live
    # archive and resources) and the legacy Otter tree.
    info "Step 1/2: rsync s3df -> mcclogin:${STAGING}/"
    rsync -az \
        --exclude='/badger-archive/' \
        --exclude='/badger-resources/' \
        --exclude='/Otter-legacy/' \
        --exclude='__pycache__/' \
        --exclude='.git/' \
        --exclude='*.pyc' \
        "${S3DF_ROOT}/" "${MCC_HOST}:${STAGING}/"

    ok "Code synced to mcclogin:${STAGING}/"
    echo ""

    # Step 2: Fix hardcoded paths in the staged venv
    info "Step 2/2: Fixing hardcoded paths in mcclogin staging..."
    ssh "${MCC_HOST}" bash -c "'
        cd ${STAGING}

        sed -i \"s|/sdf/group/mli/zhezhang/AgenticOpt|${ACR_ROOT}|g\" .venv/bin/* 2>/dev/null || true

        sed -i \"s|/sdf/group/mli/zhezhang/AgenticOpt|${ACR_ROOT}|g\" \
            .venv/lib/python3.11/site-packages/__editable__*.pth \
            .venv/lib/python3.11/site-packages/__editable__*_finder.py \
            2>/dev/null || true

        rm -f .venv/bin/python .venv/bin/python3 .venv/bin/python3.11
        ln -s ${ACR_ROOT}/.python-3.11/bin/python3.11 .venv/bin/python
        ln -s ${ACR_ROOT}/.python-3.11/bin/python3.11 .venv/bin/python3
        ln -s ${ACR_ROOT}/.python-3.11/bin/python3.11 .venv/bin/python3.11

        echo \"[OK]    Paths fixed in staging.\"
    '"
    echo ""

    echo "========================================="
    echo "  Staging area ready on mcclogin"
    echo "========================================="
    echo ""
    echo "Now on ACR (${ACR_USER}@${ACR_HOST}), pull:"
    echo "  rsync -az ${MCC_HOST}:${STAGING}/ ${ACR_ROOT}/"
    echo ""
    echo "Then launch Otter:"
    echo "  cd ${ACR_ROOT}/Otter && ./launch_acr.sh"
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
    if [ "${ACR_CHECK}" = "deployed" ]; then
        ok "Otter tree present on ACR at ${ACR_ROOT}/Otter"
    elif [ "${ACR_CHECK}" = "missing" ]; then
        warn "Otter tree NOT deployed on ACR. Run: ./acr_manage.sh sync"
    else
        warn "Cannot reach ACR via SSH"
    fi

    # Can ACR reach the SLAC AI gateway through the corporate proxy?
    ACR_LLM=$(${SSH_ACR} "HTTPS_PROXY=http://lcls-prod03.slac.stanford.edu:3128 curl -sSf --max-time 10 -o /dev/null -w 'ok:%{http_code}' https://ai-api.slac.stanford.edu/v1 2>/dev/null || echo 'unreachable'" 2>/dev/null || echo "ssh_fail")
    case "${ACR_LLM}" in
        ok:*) ok "ACR -> SLAC gateway via proxy: healthy (${ACR_LLM})" ;;
        unreachable) warn "ACR -> SLAC gateway via proxy: unreachable" ;;
        *) warn "ACR probe failed: ${ACR_LLM}" ;;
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
        echo "  sync    Push code updates to mcclogin staging (then pull from ACR)"
        echo "  status  Check deployment and LLM reachability on ACR"
        exit 1
        ;;
esac
