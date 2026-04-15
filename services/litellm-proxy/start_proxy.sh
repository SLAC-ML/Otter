#!/bin/bash
# ============================================================
# LiteLLM Proxy for Otter ACR Deployment
# ============================================================
# Run this on s3df (iana) to relay LLM API calls from ACR for Otter.
# Uses port 4001 to avoid collision with my-control-assistant (port
# 4000) running on the same iana node.
#
# ACR operators connect via SSH tunnel:
#   ssh -f -N -L 4001:localhost:4001 -J mcclogin iana
#
# Usage:
#   ./start_proxy.sh          # Run in foreground
#   ./start_proxy.sh --bg     # Run in background (tmux session otter-litellm-proxy)
# ============================================================

set -e

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIR="$(cd "$SCRIPT_DIR/../.." && pwd)"
PROXY_PORT=4001

# Load API keys from project .env
if [ -f "$PROJECT_DIR/.env" ]; then
    set -a
    source "$PROJECT_DIR/.env"
    set +a
    echo "Loaded API keys from $PROJECT_DIR/.env"
else
    echo "WARNING: No .env file found at $PROJECT_DIR/.env"
    echo "Make sure STANFORD_API_KEY is set in your environment."
fi

# Verify API key is set
if [ -z "$STANFORD_API_KEY" ]; then
    echo "ERROR: STANFORD_API_KEY is not set. Cannot start proxy."
    exit 1
fi

# Fix SSL certificate verification for uv-managed portable Python
export SSL_CERT_FILE="/etc/pki/tls/certs/ca-bundle.crt"

# Activate the Otter venv
VENV_PATH="/sdf/group/mli/zhezhang/AgenticOpt/.venv"
if [ -f "$VENV_PATH/bin/activate" ]; then
    source "$VENV_PATH/bin/activate"
    echo "Activated venv: $VENV_PATH"
else
    echo "WARNING: venv not found at $VENV_PATH, using system Python"
fi

echo "Starting Otter LiteLLM proxy on port $PROXY_PORT..."
echo "Config: $SCRIPT_DIR/litellm_config.yaml"
echo ""
echo "ACR operators can connect via SSH tunnel:"
echo "  ssh -f -N -L $PROXY_PORT:localhost:$PROXY_PORT -J mcclogin iana"
echo ""

if [ "$1" = "--bg" ]; then
    SESSION_NAME="otter-litellm-proxy"
    if tmux has-session -t "$SESSION_NAME" 2>/dev/null; then
        echo "tmux session '$SESSION_NAME' already exists. Attach with: tmux attach -t $SESSION_NAME"
        exit 1
    fi
    tmux new-session -d -s "$SESSION_NAME" \
        "export SSL_CERT_FILE=/etc/pki/tls/certs/ca-bundle.crt && source $VENV_PATH/bin/activate && set -a && source $PROJECT_DIR/.env && set +a && cd $SCRIPT_DIR && litellm --config litellm_config.yaml --port $PROXY_PORT --host 127.0.0.1"
    echo "Proxy started in tmux session '$SESSION_NAME'"
    echo "  Attach: tmux attach -t $SESSION_NAME"
    echo "  Stop:   tmux kill-session -t $SESSION_NAME"
else
    cd "$SCRIPT_DIR"
    litellm --config litellm_config.yaml --port "$PROXY_PORT" --host 127.0.0.1
fi
