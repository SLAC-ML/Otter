#!/bin/bash
# ============================================================
# Otter ACR Deployment Manager
# ============================================================
# Unified script to manage the ACR deployment of Otter from s3df
# (iana). Uses port 4001 to avoid collision with my-control-assistant.
#
# Usage:
#   ./acr_manage.sh start   -- Start proxy + tunnel
#   ./acr_manage.sh stop    -- Tear everything down
#   ./acr_manage.sh status  -- Check what's running
#   ./acr_manage.sh sync    -- Push code updates to ACR
# ============================================================

set -euo pipefail

# ---- Configuration ----
S3DF_ROOT="/sdf/group/mli/zhezhang/AgenticOpt"
ACR_ROOT="/home/physics/zhezhang/AgenticOpt"
ACR_HOST="lcls-srv01"
ACR_USER="physics"
MCC_HOST="mcclogin"
S3DF_USER="zhezhang"
# Detect current iana node hostname (iana is round-robin DNS to 4 nodes;
# tunnel must connect back to the specific node running the proxy)
IANA_HOST="$(hostname)"
PROXY_PORT=4001
PROXY_TMUX_SESSION="otter-litellm-proxy"

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROXY_SCRIPT="${SCRIPT_DIR}/services/litellm-proxy/start_proxy.sh"

# SSH command to reach ACR (iana -> mcclogin -> ACR)
# -A forwards the SSH agent so ACR can create the reverse tunnel back to iana
SSH_ACR="ssh -A -J ${S3DF_USER}@${MCC_HOST} ${ACR_USER}@${ACR_HOST}"

# ---- Helpers ----
info()  { echo "[INFO]  $*"; }
ok()    { echo "[OK]    $*"; }
warn()  { echo "[WARN]  $*"; }
err()   { echo "[ERROR] $*" >&2; }

# ---- start ----
do_start() {
    info "Starting ACR deployment stack..."
    echo ""

    # Ensure SSH agent is running and has keys loaded (needed for -A forwarding to ACR)
    if [ -z "${SSH_AUTH_SOCK:-}" ] || ! ssh-add -l >/dev/null 2>&1; then
        if [ -z "${SSH_AUTH_SOCK:-}" ]; then
            info "Starting SSH agent..."
            eval "$(ssh-agent -s)"
        fi
        info "Adding SSH key to agent..."
        ssh-add
    fi
    echo ""

    # Step 1: Start LiteLLM proxy on s3df
    info "Step 1/3: LiteLLM proxy on s3df"
    if tmux has-session -t "${PROXY_TMUX_SESSION}" 2>/dev/null; then
        ok "Proxy tmux session '${PROXY_TMUX_SESSION}' already running."
    else
        if [ ! -x "${PROXY_SCRIPT}" ]; then
            err "Proxy script not found or not executable: ${PROXY_SCRIPT}"
            exit 1
        fi
        "${PROXY_SCRIPT}" --bg
        sleep 2
    fi

    # Wait for proxy to become healthy (up to 30 seconds)
    info "Waiting for proxy to start..."
    for i in $(seq 1 15); do
        if curl -sf "http://localhost:${PROXY_PORT}/health" >/dev/null 2>&1; then
            ok "Proxy healthy on localhost:${PROXY_PORT}"
            break
        fi
        if [ "$i" -eq 15 ]; then
            warn "Proxy not responding after 30s."
            info "Check with: tmux attach -t ${PROXY_TMUX_SESSION}"
            echo ""
            return 1
        fi
        sleep 2
    done
    echo ""

    # Step 2: Establish SSH tunnel from ACR back to iana
    info "Step 2/3: SSH tunnel on ACR (${ACR_HOST})"

    # Quick check: is tunnel already active?
    EXISTING=$(${SSH_ACR} "curl -sf http://localhost:${PROXY_PORT}/health 2>/dev/null && echo 'ok' || echo 'no'" 2>/dev/null || echo "no")
    if echo "${EXISTING}" | grep -q "ok"; then
        ok "Tunnel already active (health check passed)."
    else
        info "Establishing tunnel ACR -> mcclogin -> iana..."
        ${SSH_ACR} "
            ssh -f -N -o StrictHostKeyChecking=accept-new \
                -o 'ProxyCommand=ssh -o StrictHostKeyChecking=accept-new -W %h:%p ${S3DF_USER}@${MCC_HOST}' \
                -L ${PROXY_PORT}:localhost:${PROXY_PORT} \
                ${S3DF_USER}@${IANA_HOST}
            sleep 2
            if curl -sf http://localhost:${PROXY_PORT}/health >/dev/null 2>&1; then
                echo '[OK]    Tunnel established and healthy. Press Ctrl-C to continue.'
            else
                echo '[WARN]  Tunnel may not be active. Press Ctrl-C to continue.'
            fi
        " || true
    fi
    echo ""

    # Step 3: End-to-end verification
    info "Step 3/3: End-to-end verification"
    HEALTH=$(${SSH_ACR} "curl -sf http://localhost:${PROXY_PORT}/health 2>/dev/null && echo 'ok' || echo 'tunnel_down'" 2>/dev/null || echo "unreachable")
    if echo "${HEALTH}" | grep -q "ok"; then
        ok "End-to-end: ACR -> tunnel -> proxy -> healthy"
    elif [ "${HEALTH}" = "unreachable" ]; then
        warn "Could not SSH to ACR for verification."
    else
        warn "Tunnel not responding from ACR. Try: ./acr_manage.sh status"
    fi

    echo ""
    echo "========================================="
    echo "  ACR deployment stack is UP"
    echo "========================================="
    echo ""
    echo "To launch Otter on ACR, SSH in and run:"
    echo "  ssh -J ${MCC_HOST} ${ACR_USER}@${ACR_HOST}"
    echo "  cd ${ACR_ROOT}/Otter"
    echo "  ./launch_acr.sh"
    echo ""
}

# ---- stop ----
do_stop() {
    info "Stopping ACR deployment stack..."
    echo ""

    # Step 1: Kill SSH tunnel on ACR
    info "Step 1/2: Killing SSH tunnel on ACR (${ACR_HOST})"
    ${SSH_ACR} "
        PIDS=\$(pgrep -f 'ssh.*-L.*${PROXY_PORT}.*iana' 2>/dev/null || true)
        if [ -n \"\${PIDS}\" ]; then
            echo \"\${PIDS}\" | xargs kill 2>/dev/null || true
            echo '[OK]    Tunnel process(es) killed.'
        else
            echo '[OK]    No tunnel process found (already stopped).'
        fi
    " 2>/dev/null || warn "Could not reach ACR to kill tunnel (may already be down)."
    echo ""

    # Step 2: Kill LiteLLM proxy on s3df
    info "Step 2/2: Killing LiteLLM proxy on s3df"
    if tmux has-session -t "${PROXY_TMUX_SESSION}" 2>/dev/null; then
        tmux kill-session -t "${PROXY_TMUX_SESSION}"
        ok "Proxy tmux session '${PROXY_TMUX_SESSION}' killed."
    else
        ok "Proxy tmux session not found (already stopped)."
    fi

    echo ""
    echo "========================================="
    echo "  ACR deployment stack is DOWN"
    echo "========================================="
    echo ""
}

# ---- status ----
do_status() {
    echo "========================================="
    echo "  ACR Deployment Status"
    echo "  Proxy node: ${IANA_HOST}"
    echo "========================================="
    echo ""

    # Local: tmux session
    if tmux has-session -t "${PROXY_TMUX_SESSION}" 2>/dev/null; then
        ok "Proxy tmux session: running"
    else
        warn "Proxy tmux session: not found"
    fi

    # Local: health check (authoritative -- tests both port and process)
    if curl -sf "http://localhost:${PROXY_PORT}/health" >/dev/null 2>&1; then
        ok "Proxy health (localhost:${PROXY_PORT}): healthy"
    else
        warn "Proxy health (localhost:${PROXY_PORT}): not responding"
    fi

    echo ""

    # Remote: end-to-end health from ACR
    # Use || echo 'tunnel_down' inside remote command so SSH always exits 0
    # This lets us distinguish "SSH failed" from "tunnel is down"
    ACR_HEALTH=$(${SSH_ACR} "curl -sf http://localhost:${PROXY_PORT}/health 2>/dev/null && echo 'ok' || echo 'tunnel_down'" 2>/dev/null || echo "unreachable")
    if [ "${ACR_HEALTH}" = "unreachable" ]; then
        warn "ACR (${ACR_HOST}): cannot reach via SSH"
    elif echo "${ACR_HEALTH}" | grep -q "ok"; then
        ok "ACR tunnel + proxy (localhost:${PROXY_PORT}): healthy"
    else
        warn "ACR tunnel (localhost:${PROXY_PORT}): not responding (SSH ok, tunnel down)"
    fi

    echo ""
}

# ---- sync ----
do_sync() {
    info "Syncing code from s3df to mcclogin staging..."
    echo ""

    STAGING="/tmp/agenticopt-staging"

    # Step 1: rsync to mcclogin
    # Skip the mirror (ACR has the live archive) and the legacy Otter tree
    info "Step 1/2: rsync s3df -> mcclogin:${STAGING}/"
    rsync -az \
        --exclude='/badger-archive/' \
        --exclude='/Otter-legacy/' \
        --exclude='__pycache__/' \
        --exclude='.git/' \
        --exclude='*.pyc' \
        "${S3DF_ROOT}/" "${MCC_HOST}:${STAGING}/"

    ok "Code synced to mcclogin:${STAGING}/"
    echo ""

    # Step 2: Fix paths in staging area on mcclogin
    info "Step 2/2: Fixing hardcoded paths in mcclogin staging..."
    ssh "${MCC_HOST}" bash -c "'
        cd ${STAGING}

        # Fix shebangs in venv scripts
        sed -i \"s|/sdf/group/mli/zhezhang/AgenticOpt|${ACR_ROOT}|g\" .venv/bin/* 2>/dev/null || true

        # Fix editable install paths
        sed -i \"s|/sdf/group/mli/zhezhang/AgenticOpt|${ACR_ROOT}|g\" \
            .venv/lib/python3.11/site-packages/__editable__*.pth \
            .venv/lib/python3.11/site-packages/__editable__*_finder.py \
            2>/dev/null || true

        # Relink python to portable Python on ACR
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
    echo "Now on ACR (${ACR_USER}@${ACR_HOST}), run:"
    echo "  rsync -az ${MCC_HOST}:${STAGING}/ ${ACR_ROOT}/"
    echo ""
}

# ---- Main ----
case "${1:-}" in
    start)
        do_start
        ;;
    stop)
        do_stop
        ;;
    status)
        do_status
        ;;
    sync)
        do_sync
        ;;
    *)
        echo "Usage: $0 {start|stop|status|sync}"
        echo ""
        echo "  start   Start LiteLLM proxy on s3df + SSH tunnel on ACR"
        echo "  stop    Tear down proxy and tunnel"
        echo "  status  Check what's running"
        echo "  sync    Push code updates to mcclogin staging (then pull from ACR)"
        exit 1
        ;;
esac
