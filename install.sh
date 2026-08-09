#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
# OpenLoop installer — mirrors Agent Zero's bash.agent-zero.ai pattern.
# Tries ./dist/loop binary first (PyInstaller, no Python needed), falls back to pip.
# Usage: curl -fsSL https://bash.openloop.ai | bash  or  bash install.sh

# 1) Already installed?
if command -v loop >/dev/null 2>&1; then echo "loop found at $(command -v loop)"; loop doctor; exit 0; fi

# 2) Prefer prebuilt binary from dist/ (built by `pyinstaller loop.spec`)
if [[ -x "dist/loop" ]]; then
  dest="$HOME/.openloop/bin"
  mkdir -p "$dest"
  cp "dist/loop" "$dest/loop"
  chmod +x "$dest/loop"
  export PATH="$dest:$PATH"
  # shellcheck disable=SC2016
  echo 'export PATH="$HOME/.openloop/bin:$PATH"' >> "$HOME/.bashrc" 2>/dev/null || true
  echo 'export PATH="$HOME/.openloop/bin:$PATH"' >> "$HOME/.zshrc" 2>/dev/null || true
  echo "Installed loop to $dest/loop — no Python needed"
  loop --help
  loop doctor
  exit 0
fi

# 3) Fallback: venv + pip (needs Python 3.11+ and git)
if ! command -v python3 >/dev/null 2>&1; then echo "Python 3.11+ required (no dist/loop). Install Python first." >&2; exit 1; fi
if ! command -v git >/dev/null 2>&1; then echo "WARNING: git not found — worktrees will fail. Install Git first." >&2; fi

python3 -m venv .venv
# shellcheck disable=SC1091
source .venv/bin/activate
python -m pip install -U pip
pip install -e ".[dev]"
echo "Installed via pip. Try: loop --help"
loop doctor
