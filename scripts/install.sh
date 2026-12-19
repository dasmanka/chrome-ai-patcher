#!/usr/bin/env bash
# One-line macOS / Linux installer for Chrome AI Patcher
# Usage: curl -LsSf https://raw.githubusercontent.com/dasmanka/chrome-ai-patcher/main/scripts/install.sh | bash
set -euo pipefail

REPO="dasmanka/chrome-ai-patcher"
echo "Installing Chrome AI Patcher..."

if ! command -v uv >/dev/null 2>&1; then
  echo "Installing uv (fast Python tool runner)..."
  curl -LsSf https://astral.sh/uv/install.sh | sh
  export PATH="$HOME/.local/bin:$PATH"
fi

uv tool install --force "git+https://github.com/$REPO"

echo ""
echo "Chrome AI Patcher installed!"
echo "  Open desktop app:        chrome-ai-patcher gui"
echo "  One-click terminal fix:  chrome-ai-patcher patch"
echo "  Enable auto-patch login: chrome-ai-patcher autostart install"
