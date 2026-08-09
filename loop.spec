# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec for OpenLoop — single-file loop.exe like Agent Zero's a0.

Build:
  pip install pyinstaller
  pyinstaller loop.spec --onefile --clean

Output:
  dist/loop.exe (Windows) / dist/loop (Linux/macOS) — Python 3.11+ bundled,
  no pip/venv needed. External still required: git (for worktrees), optional
  gitleaks/semgrep/trivy (checked by `loop doctor`).

Datas mirror .loop-defaults layout expected by readiness/score.py and graph.
Hidden imports cover sqlalchemy/pydantic/sqlite_utils which PyInstaller misses
via dynamic imports.
"""
from pathlib import Path

block_cipher = None

# Datas: keep .loop-defaults (skills-source, design-catalog, patterns) and
# agent definitions alongside the package so readiness computes correctly from
# a wheel or an exe (see readiness/score.py _package_dir/_defaults_dir).
datas = [
    (".loop-defaults", ".loop-defaults"),
    ("src/uloop/agent_defs", "uloop/agent_defs"),
    ("src/uloop/skills", "uloop/skills"),
]

# Hidden imports missed by static analysis (dynamic imports in control/graph)
hiddenimports = [
    "sqlalchemy",
    "sqlalchemy.orm",
    "sqlalchemy.ext.declarative",
    "sqlalchemy.sql",
    "pydantic",
    "pydantic_settings",
    "yaml",
    "git",
    "typer",
    "rich",
    "rich.console",
    "rich.table",
    "httpx",
    "jinja2",
    "packaging",
    "packaging.version",
    "dotenv",
    "structlog",
    "uloop.control.merge",
    "uloop.sqlite_utils",
    "uloop.context.variables",
    "uloop.orchestration.brain",
    "uloop.orchestration.scheduler",
    "uloop.orchestration.dispatcher",
    "uloop.orchestration.job_prompt",
    "uloop.hosts.agent_zero",
    "uloop.hosts.jcode",
]

a = Analysis(
    ["src/uloop/__main__.py"],
    pathex=["src"],
    binaries=[],
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    win_no_prefer_redirects=False,
    win_private_assemblies=False,
    cipher=block_cipher,
    noarchive=False,
)
pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)
exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.zipfiles,
    a.datas,
    [],
    name="loop",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=True,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)
