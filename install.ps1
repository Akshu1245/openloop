$ErrorActionPreference = "Stop"
# OpenLoop installer — mirrors Agent Zero's ps.agent-zero.ai pattern.
# Tries loop.exe (PyInstaller, no Python needed) first, falls back to pip.
# Usage:  irm https://ps.openloop.ai | iex   or   powershell -ExecutionPolicy Bypass -File install.ps1

Set-Location $PSScriptRoot

# 1) If loop.exe already on PATH or in dist/, just doctor
$loopBin = Get-Command loop -ErrorAction SilentlyContinue
if ($loopBin) { Write-Host "loop found at $($loopBin.Source)"; loop doctor; exit 0 }

# 2) Prefer prebuilt binary from dist/ (built by `pyinstaller loop.spec`)
if (Test-Path "dist/loop.exe") {
    $dest = "$HOME\.openloop\bin"
    New-Item -ItemType Directory -Force -Path $dest | Out-Null
    Copy-Item "dist/loop.exe" "$dest\loop.exe" -Force
    $env:Path = "$dest;$env:Path"
    [Environment]::SetEnvironmentVariable("Path", "$dest;" + [Environment]::GetEnvironmentVariable("Path","User"), "User")
    Write-Host "Installed loop.exe to $dest\loop.exe — no Python needed"
    loop --help
    loop doctor
    exit 0
}

# 3) Fallback: venv + pip (needs Python 3.11+ and git)
if (-not (Get-Command python -ErrorAction SilentlyContinue)) { Write-Error "Python 3.11+ required (no loop.exe in dist/). Install Python first."; exit 1 }
if (-not (Get-Command git -ErrorAction SilentlyContinue)) { Write-Warning "git not found — worktrees will fail. Install Git first." }

python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -U pip
pip install -e ".[dev]"
Write-Host "Installed via pip. Try: loop --help"
loop doctor
