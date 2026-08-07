"""Host detection helpers (cross-platform)."""

from __future__ import annotations

import asyncio
import contextlib
import os
import shutil
import signal
import sys
from pathlib import Path

# --- Live process registry ------------------------------------------------
#
# asyncio.wait_for() on a timeout cancels the *await*, not the underlying
# OS process -- the classic orphan-process pitfall. Every run_cmd() call
# that has a run_id registers its live Process here so that (a) a timeout
# can kill it before returning, and (b) an external cancel (Ctrl+C, a
# cancelled job) can find and terminate it even though it isn't the one
# currently awaiting it. Entries are removed as soon as the process ends.
_LIVE_PROCESSES: dict[str, asyncio.subprocess.Process] = {}


def which(name: str) -> str | None:
    """Locate executable on PATH; also try common Windows extensions.

    Also checks the directory containing the current Python interpreter
    (venv Scripts/bin). Calling ``python -m pytest`` puts the venv Python
    on argv[0] without necessarily putting its Scripts dir on PATH, so
    a bare ``shutil.which('pytest')`` returns None even when pytest is
    installed next to that interpreter.
    """
    found = shutil.which(name)
    if found:
        return found
    if os.name == "nt":
        for ext in (".exe", ".cmd", ".bat", ".ps1"):
            found = shutil.which(name + ext)
            if found:
                return found
    # Sibling of sys.executable (venv Scripts/ on Windows, bin/ on POSIX).
    bindir = Path(sys.executable).resolve().parent
    candidates = [bindir / name]
    if os.name == "nt":
        candidates.extend(bindir / f"{name}{ext}" for ext in (".exe", ".cmd", ".bat"))
    for candidate in candidates:
        if candidate.is_file():
            return str(candidate)
    return None


def process_alive(pid: int) -> bool:
    """Return True if *pid* is still a live process. Cross-platform.

    On POSIX, ``os.kill(pid, 0)`` raises ProcessLookupError when dead.
    On Windows the same call raises OSError with WinError 87 ("The
    parameter is incorrect") for a dead/invalid pid rather than
    ProcessLookupError -- tests and callers must not assume POSIX
    exception types.
    """
    if pid <= 0:
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        # Process exists but we cannot signal it.
        return True
    except OSError as exc:
        # Windows: WinError 87 for dead/invalid pid; WinError 5 access denied
        # for a live process we cannot touch. Treat unknown OSError as dead
        # only when the Windows error code is clearly "invalid parameter".
        winerr = getattr(exc, "winerror", None)
        if winerr in (87, 6):  # ERROR_INVALID_PARAMETER / ERROR_INVALID_HANDLE
            return False
        # ERROR_ACCESS_DENIED (5): process still exists but we cannot signal it.
        return winerr == 5
    return True


async def _terminate(proc: asyncio.subprocess.Process, *, grace_seconds: float = 5.0) -> None:
    """Graceful termination first, force-kill only if it doesn't exit
    promptly. Cross-platform: POSIX gets SIGTERM then SIGKILL; Windows
    uses taskkill /T (kill process tree) when available, otherwise
    Process.terminate() / Process.kill().
    """
    if proc.returncode is not None:
        return
    with contextlib.suppress(ProcessLookupError, OSError):
        if sys.platform == "win32":
            # Prefer taskkill /T so grandchildren (e.g. python -> sleep)
            # die with the tracked process. Fall back to terminate().
            if proc.pid:
                with contextlib.suppress(Exception):
                    killer = await asyncio.create_subprocess_exec(
                        "taskkill",
                        "/PID",
                        str(proc.pid),
                        "/T",
                        "/F",
                        stdout=asyncio.subprocess.DEVNULL,
                        stderr=asyncio.subprocess.DEVNULL,
                    )
                    await asyncio.wait_for(killer.wait(), timeout=grace_seconds)
            if proc.returncode is None:
                with contextlib.suppress(ProcessLookupError, OSError):
                    proc.terminate()
        else:
            proc.send_signal(signal.SIGTERM)
    try:
        await asyncio.wait_for(proc.wait(), timeout=grace_seconds)
        transport = getattr(proc, "_transport", None)
        if transport is not None:
            with contextlib.suppress(Exception):
                transport.close()
        return
    except TimeoutError:
        pass
    with contextlib.suppress(ProcessLookupError, OSError):
        proc.kill()
    with contextlib.suppress(TimeoutError):
        await asyncio.wait_for(proc.wait(), timeout=grace_seconds)
    # After a kill, the transport's pipe file descriptors are not always
    # drained/closed before this coroutine returns, which surfaces later
    # as a "RuntimeError: Event loop is closed" from the transport's
    # __del__ during GC in short-lived event loops (e.g. asyncio.run()).
    # Close it explicitly now, while the loop is still open, rather than
    # leaving it to a finalizer that may run after loop shutdown.
    transport = getattr(proc, "_transport", None)
    if transport is not None:
        with contextlib.suppress(Exception):
            transport.close()


async def terminate_tracked_process(run_id: str) -> bool:
    """Terminate the live process registered for run_id, if any. Returns
    True if a process was found and a termination was attempted."""
    proc = _LIVE_PROCESSES.get(run_id)
    if proc is None:
        return False
    await _terminate(proc)
    _LIVE_PROCESSES.pop(run_id, None)
    return True


async def terminate_all_tracked_processes() -> list[str]:
    """Terminate every live tracked process. Used on interpreter shutdown
    / top-level Ctrl+C so a killed Open Loop process never leaves child
    host processes running indefinitely."""
    run_ids = list(_LIVE_PROCESSES.keys())
    for run_id in run_ids:
        await terminate_tracked_process(run_id)
    return run_ids


async def run_cmd(
    cmd: list[str],
    *,
    cwd: str | Path | None = None,
    env: dict[str, str] | None = None,
    timeout: int = 60,
    input_text: str | None = None,
    run_id: str | None = None,
) -> tuple[int, str, str]:
    full_env = os.environ.copy()
    if env:
        full_env.update(env)
    proc: asyncio.subprocess.Process | None = None
    try:
        proc = await asyncio.create_subprocess_exec(
            *cmd,
            cwd=str(cwd) if cwd else None,
            env=full_env,
            stdin=asyncio.subprocess.PIPE if input_text is not None else None,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        if run_id:
            _LIVE_PROCESSES[run_id] = proc
        stdout_b, stderr_b = await asyncio.wait_for(
            proc.communicate(input=input_text.encode("utf-8") if input_text else None),
            timeout=timeout,
        )
        return proc.returncode or 0, stdout_b.decode("utf-8", errors="replace"), stderr_b.decode(
            "utf-8", errors="replace"
        )
    except FileNotFoundError:
        return 127, "", f"command not found: {cmd[0]}"
    except TimeoutError:
        # Without this, the OS process keeps running after we give up
        # waiting on it -- an orphaned Codex/Gemini/agent process with no
        # further connection to Open Loop. Kill it before returning.
        if proc is not None:
            await _terminate(proc)
        return 124, "", f"timeout after {timeout}s"
    except asyncio.CancelledError:
        if proc is not None:
            await _terminate(proc)
        raise
    finally:
        if run_id:
            _LIVE_PROCESSES.pop(run_id, None)


def version_from_output(text: str) -> str | None:
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        # grab first token that looks like a version
        for token in line.replace(",", " ").split():
            if any(c.isdigit() for c in token) and ("." in token or token[0].isdigit()):
                return token.strip("vV")
    return None
