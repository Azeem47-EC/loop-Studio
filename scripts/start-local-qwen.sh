#!/usr/bin/env bash
set -euo pipefail

HOST="${1:-${OLLAMA_HOST_IP:-192.168.1.50}}"
MODEL="${2:-${OLLAMA_MODEL:-qwen2.5-coder:14b}}"

cd "$(dirname "$0")/.."

export SCA_LLM_PROVIDER=ollama
export SCA_LLM_BASE_URL="http://${HOST}:11434/v1"
export SCA_LLM_MODEL="$MODEL"
export SCA_OLLAMA_MODEL="$MODEL"

export NO_PROXY="localhost,127.0.0.1,${HOST}${NO_PROXY:+,$NO_PROXY}"
export no_proxy="$NO_PROXY"

echo "Loop Studio -> Ollama at ${SCA_LLM_BASE_URL}"
echo "Model: ${MODEL}"
echo "If you previously saved model settings in the app, open Models & settings and click"
echo "'Use remote Ollama + Qwen for all roles' once, or clear the saved config."
exec npm run desktop
