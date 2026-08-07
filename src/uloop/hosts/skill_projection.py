"""
Isolated per-run "host home" for skill projection.

Problem this solves: host CLIs (Codex, Gemini, Claude Code, etc.) read their
own config/skills from a home directory (CODEX_HOME, GEMINI_HOME, or the
default `~/.codex`, `~/.gemini`, `~/.claude`). If Universal Loop just
inherits the real environment for the child process, the host sees the
user's *entire* global skill set — which can be 1000+ skills, blowing the
host's own context budget and silently dropping most of them. Writing a
filtered skill projection into the worktree (see `skills/loader.py`,
`project_skill_for_host`) does not fix this: the worktree isn't where the
host looks unless the host's home env var points there.

The fix: build a small, isolated, per-run directory that
  1. copies only the specific config/auth files needed to keep the host's
     existing authentication working (never the skills/plugins directories,
     which is where the volume problem lives),
  2. writes ONLY the task-selected skills (capped well under 20) into that
     isolated home's own skills location,
  3. is pointed at via an env var override (CODEX_HOME / GEMINI_HOME / etc.)
     passed into the subprocess, so the host's own skill discovery sees a
     small, relevant set instead of the global one,
  4. is cleaned up after the run (crash-safe: build/use/cleanup is wrapped
     by the caller in try/finally, and any dir that survives a hard crash
     lives under `.loop/worktrees/<run_id>/host-home/` where it is picked
     up by the same stale-worktree cleanup as everything else under
     `.loop/worktrees/`, so a crash never leaks it forever).

All paths are handled via pathlib so this works on Windows without
relying on POSIX-only path syntax. Copying is used instead of symlinking
so it works without elevated privileges on Windows (symlinks there
normally require Developer Mode or admin).
"""

from __future__ import annotations

import shutil
from dataclasses import dataclass
from pathlib import Path

MAX_PROJECTED_SKILLS = 15

# Per-host: (home_env_var, default_home_dir_name, skills_subdir_name,
#            allowlisted config/auth filenames to preserve).
# This allowlist is deliberately narrow: anything not listed here (in
# particular any "skills"/"plugins" directory) is never copied into the
# isolated home, which is the whole point.
_HOST_HOME_SPEC: dict[str, tuple[str, str, str, tuple[str, ...]]] = {
    "codex": ("CODEX_HOME", ".codex", "skills", ("auth.json", "config.toml", "models_cache.json")),
    "gemini": (
        "GEMINI_HOME",
        ".gemini",
        "skills",
        ("oauth_creds.json", "google_accounts.json", "settings.json"),
    ),
    "claude_code": ("CLAUDE_HOME", ".claude", "skills", ("config.json", "credentials.json", "settings.json")),
}


@dataclass
class HostHomeProjection:
    host_id: str
    path: Path
    env: dict[str, str]
    skills_written: list[str]


def _real_home(host_id: str) -> Path:
    _, default_dir, _, _ = _HOST_HOME_SPEC[host_id]
    return Path.home() / default_dir


def build_isolated_host_home(
    *,
    host_id: str,
    run_id: str,
    loop_root: Path,
    selected_skills: list,  # list[Skill] from uloop.skills.loader
    real_home: Path | None = None,
) -> HostHomeProjection | None:
    """
    Build an isolated home directory for `host_id` under
    `<loop_root>/.loop/worktrees/<run_id>/host-home/<host_id>/`, containing:
      - copies of allowlisted auth/config files from the real host home
        (so authentication keeps working), and
      - only the given `selected_skills` (capped at MAX_PROJECTED_SKILLS),
        written to the isolated home's own skills subdirectory.

    Returns None if host_id has no known home-projection spec (i.e. the
    host doesn't have a documented global-skill-volume problem), in which
    case callers should fall back to the existing worktree-local projection
    unchanged.
    """
    spec = _HOST_HOME_SPEC.get(host_id)
    if spec is None:
        return None
    env_var, _, skills_subdir_name, allowed_files = spec
    source_home = real_home if real_home is not None else _real_home(host_id)

    dest = Path(loop_root) / ".loop" / "worktrees" / run_id / "host-home" / host_id
    dest.mkdir(parents=True, exist_ok=True)

    # 1) Copy only allowlisted auth/config files (never skills/plugins dirs).
    if source_home.exists():
        for filename in allowed_files:
            src_file = source_home / filename
            if src_file.is_file():
                try:
                    shutil.copy2(src_file, dest / filename)
                except OSError:
                    # Best-effort: a missing/unreadable auth file means the
                    # host will just report auth as invalid downstream,
                    # which is an honest failure, not a silent one.
                    pass

    # 2) Write only the selected skills, capped, into the isolated home.
    skills_dir = dest / skills_subdir_name
    skills_dir.mkdir(parents=True, exist_ok=True)
    # Clear any stale skill files from a previous run reusing this run_id.
    for existing in skills_dir.iterdir():
        if existing.is_dir():
            shutil.rmtree(existing, ignore_errors=True)
        else:
            existing.unlink(missing_ok=True)

    written: list[str] = []
    for skill in selected_skills[:MAX_PROJECTED_SKILLS]:
        skill_dir = skills_dir / skill.name
        skill_dir.mkdir(parents=True, exist_ok=True)
        (skill_dir / "SKILL.md").write_text(skill.body, encoding="utf-8")
        written.append(skill.name)

    return HostHomeProjection(
        host_id=host_id,
        path=dest,
        env={env_var: str(dest)},
        skills_written=written,
    )


def cleanup_host_home(projection: HostHomeProjection | None) -> None:
    """Remove an isolated host-home directory. Safe to call multiple times
    and safe if the directory is already gone (e.g. removed by a stale
    worktree sweep after a crash)."""
    if projection is None:
        return
    shutil.rmtree(projection.path, ignore_errors=True)
