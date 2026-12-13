#!/usr/bin/env bash
set -euo pipefail

MODEL="${1:-opencode/deepseek-v4.1-flash-free}"

cd "$(dirname "$0")/.."

export SCA_LLM_PROVIDER=opencode
export SCA_LLM_MODEL="$MODEL"

echo "Loop Studio -> OpenCode CLI (no HTTP endpoint, no API key)"
echo "OpenCode model: ${MODEL}"
echo "Free models are whitelisted in opencode.jsonc. Sign in once with /connect -> OpenCode."
echo "If saved UI settings exist, choose 'Use OpenCode CLI — no endpoint' in Models & settings once."
exec npm run desktop
