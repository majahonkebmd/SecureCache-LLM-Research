#!/usr/bin/env bash

set -euo pipefail

# Locate the project directory
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

# Activate the project environment
source "$ROOT/.venv/bin/activate"

# Configuration file
CONFIG="$ROOT/server/server_config.yaml"

# Select caching mode
MODE="${1:-on}"

case "$MODE" in
    on)
        CACHE_FLAG="--enable-prefix-caching"
        ;;
    off)
        CACHE_FLAG="--disable-prefix-caching"
        ;;
    *)
        echo "Usage: bash server/launch.sh [on|off]"
        exit 1
        ;;
esac

echo "======================================"
echo "SecureCache-LLM Inference Server"
echo "======================================"
echo "vLLM version: $(vllm --version)"
echo "Prefix caching: $MODE"
echo "Configuration: $CONFIG"
echo "Backend: private Unix socket"
echo "======================================"

# Require an operator-only API key. vLLM reads VLLM_API_KEY from environment.
: "${VLLM_API_KEY:?Set VLLM_API_KEY from your private M3 environment}"

# vLLM --uds disables the TCP listener. Fail closed on unsafe socket configuration.
SOCKET="$(python -c 'from gateway.private_backend import socket_path; print(socket_path())')"
if [[ -e "$SOCKET" || -L "$SOCKET" ]]; then
    echo "Refusing to overwrite an existing socket path" >&2
    exit 1
fi
umask 077
# Launch the inference server
exec vllm serve \
    --config "$CONFIG" \
    --uds "$SOCKET" \
    "$CACHE_FLAG"
