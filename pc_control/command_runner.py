"""Shell command execution with timeout and in-memory execution history."""

from __future__ import annotations

import os
import subprocess
import threading
import time
from collections import deque
from datetime import datetime, timezone
from pathlib import Path

_HISTORY_LOCK = threading.Lock()
_HISTORY: deque[dict] = deque(maxlen=50)


def execute_command(
    command: str,
    shell: str = "powershell",
    cwd: str | None = None,
    timeout: int = 30,
) -> dict:
    """Run a PowerShell or CMD command and return structured output."""
    cmd_text = command.strip()
    if not cmd_text:
        raise ValueError("Command cannot be empty")

    work_dir = str(Path(cwd).resolve()) if cwd else str(Path.home())
    if not os.path.isdir(work_dir):
        raise NotADirectoryError(f"Working directory does not exist: {work_dir}")

    shell_name = shell.lower().strip()
    if shell_name == "powershell":
        argv = ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", cmd_text]
    elif shell_name == "cmd":
        argv = ["cmd.exe", "/c", cmd_text]
    else:
        raise ValueError(f"Unsupported shell: {shell}")

    timeout_sec = max(1, min(120, int(timeout)))
    start = time.perf_counter()
    timed_out = False
    try:
        proc = subprocess.run(
            argv,
            cwd=work_dir,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout_sec,
        )
        rc = proc.returncode
        stdout = proc.stdout
        stderr = proc.stderr
    except subprocess.TimeoutExpired as exc:
        timed_out = True
        rc = -1
        stdout = exc.stdout.decode("utf-8", errors="replace") if isinstance(exc.stdout, bytes) else (exc.stdout or "")
        stderr = (
            (exc.stderr.decode("utf-8", errors="replace") if isinstance(exc.stderr, bytes) else (exc.stderr or ""))
            + f"\n[Timed out after {timeout_sec}s]"
        ).strip()

    duration_ms = round((time.perf_counter() - start) * 1000, 1)
    result = {
        "command": cmd_text,
        "shell": shell_name,
        "cwd": work_dir,
        "returncode": rc,
        "timed_out": timed_out,
        "stdout": stdout[:100_000],
        "stderr": stderr[:100_000],
        "duration_ms": duration_ms,
        "timestamp": datetime.now(tz=timezone.utc).isoformat(),
    }
    with _HISTORY_LOCK:
        _HISTORY.appendleft(result)
    return result


def get_command_history() -> list[dict]:
    """Return recent executed commands (newest first)."""
    with _HISTORY_LOCK:
        return list(_HISTORY)
