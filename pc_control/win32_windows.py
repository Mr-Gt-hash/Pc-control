"""Pure-Python Win32 window enumeration, control, and app launching."""

from __future__ import annotations

import ctypes
import os
import subprocess
from ctypes import wintypes
from dataclasses import asdict, dataclass

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
psapi = ctypes.WinDLL("psapi", use_last_error=True)

SW_HIDE = 0
SW_SHOWNORMAL = 1
SW_SHOWMINIMIZED = 2
SW_SHOWMAXIMIZED = 3
SW_SHOWNOACTIVATE = 4
SW_SHOW = 5
SW_MINIMIZE = 6
SW_RESTORE = 9

WM_CLOSE = 0x0010
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
GWL_EXSTYLE = -20
WS_EX_TOOLWINDOW = 0x00000080

WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)


class RECT(ctypes.Structure):
    _fields_ = [
        ("left", wintypes.LONG),
        ("top", wintypes.LONG),
        ("right", wintypes.LONG),
        ("bottom", wintypes.LONG),
    ]


@dataclass(frozen=True)
class WindowInfo:
    hwnd: int
    title: str
    pid: int
    process_name: str
    left: int
    top: int
    width: int
    height: int
    is_minimized: bool
    is_maximized: bool
    is_foreground: bool

    def to_dict(self) -> dict:
        return asdict(self)


def _get_process_name(pid: int) -> str:
    if pid <= 0:
        return ""
    handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not handle:
        return ""
    try:
        buf = ctypes.create_unicode_buffer(512)
        size = wintypes.DWORD(512)
        if kernel32.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(size)):
            return os.path.basename(buf.value)
        return ""
    finally:
        kernel32.CloseHandle(handle)


def list_windows() -> list[WindowInfo]:
    """List visible top-level application windows with non-empty titles."""
    fg = user32.GetForegroundWindow()
    results: list[WindowInfo] = []

    @WNDENUMPROC
    def enum_cb(hwnd: int, _lparam: int) -> bool:
        if not user32.IsWindowVisible(hwnd):
            return True
        ex_style = user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
        if ex_style & WS_EX_TOOLWINDOW:
            return True
        length = user32.GetWindowTextLengthW(hwnd)
        if length <= 0:
            return True
        buf = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(hwnd, buf, length + 1)
        title = buf.value.strip()
        if not title:
            return True

        pid = wintypes.DWORD(0)
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        rect = RECT()
        user32.GetWindowRect(hwnd, ctypes.byref(rect))
        results.append(
            WindowInfo(
                hwnd=int(hwnd),
                title=title,
                pid=int(pid.value),
                process_name=_get_process_name(int(pid.value)),
                left=int(rect.left),
                top=int(rect.top),
                width=max(0, int(rect.right - rect.left)),
                height=max(0, int(rect.bottom - rect.top)),
                is_minimized=bool(user32.IsIconic(hwnd)),
                is_maximized=bool(user32.IsZoomed(hwnd)),
                is_foreground=(int(hwnd) == int(fg)),
            )
        )
        return True

    user32.EnumWindows(enum_cb, 0)
    return results


def control_window(hwnd: int, action: str) -> dict:
    """Perform focus, minimize, maximize, restore, or close on a window handle."""
    hwnd = int(hwnd)
    if not user32.IsWindow(hwnd):
        raise ValueError(f"Invalid window handle: {hwnd}")

    act = action.lower().strip()
    if act == "focus":
        if user32.IsIconic(hwnd):
            user32.ShowWindow(hwnd, SW_RESTORE)
        # Allow foreground switch cleanly even when server runs in background.
        fg = user32.GetForegroundWindow()
        fg_tid = user32.GetWindowThreadProcessId(fg, None) if fg else 0
        cur_tid = kernel32.GetCurrentThreadId()
        attached = False
        if fg_tid and fg_tid != cur_tid:
            attached = bool(user32.AttachThreadInput(cur_tid, fg_tid, True))
        try:
            user32.ShowWindow(hwnd, SW_SHOW)
            user32.BringWindowToTop(hwnd)
            ok = bool(user32.SetForegroundWindow(hwnd))
        finally:
            if attached:
                user32.AttachThreadInput(cur_tid, fg_tid, False)
        return {"hwnd": hwnd, "action": act, "ok": ok}
    if act == "minimize":
        user32.ShowWindow(hwnd, SW_MINIMIZE)
        return {"hwnd": hwnd, "action": act, "ok": True}
    if act == "maximize":
        user32.ShowWindow(hwnd, SW_SHOWMAXIMIZED)
        return {"hwnd": hwnd, "action": act, "ok": True}
    if act == "restore":
        user32.ShowWindow(hwnd, SW_RESTORE)
        return {"hwnd": hwnd, "action": act, "ok": True}
    if act == "close":
        ok = bool(user32.PostMessageW(hwnd, WM_CLOSE, 0, 0))
        return {"hwnd": hwnd, "action": act, "ok": ok}
    raise ValueError(f"Unsupported window action: {action}")


APP_PRESETS: dict[str, dict] = {
    "notepad": {"label": "Notepad", "cmd": ["notepad.exe"]},
    "calc": {"label": "Calculator", "cmd": ["calc.exe"]},
    "explorer": {"label": "File Explorer", "cmd": ["explorer.exe"]},
    "taskmgr": {"label": "Task Manager", "cmd": ["taskmgr.exe"]},
    "powershell": {"label": "PowerShell", "cmd": ["powershell.exe", "-NoExit"]},
    "cmd": {"label": "Command Prompt", "cmd": ["cmd.exe"]},
    "mspaint": {"label": "Paint", "cmd": ["mspaint.exe"]},
    "settings": {"label": "Windows Settings", "startfile": "ms-settings:"},
    "snip": {"label": "Snipping Tool", "startfile": "ms-screenclip:"},
}


def launch_app(target: str, args: list[str] | None = None) -> dict:
    """Launch a preset app, executable, file path, or URL."""
    key = target.strip()
    if not key:
        raise ValueError("Target cannot be empty")

    preset = APP_PRESETS.get(key.lower())
    if preset:
        if "startfile" in preset:
            os.startfile(preset["startfile"])  # type: ignore[attr-defined]
            return {"launched": preset["label"], "pid": None}
        proc = subprocess.Popen(preset["cmd"], creationflags=subprocess.DETACHED_PROCESS)
        return {"launched": preset["label"], "pid": proc.pid}

    if key.startswith(("http://", "https://", "ms-")):
        os.startfile(key)  # type: ignore[attr-defined]
        return {"launched": key, "pid": None}

    if os.path.exists(key) and not args and not key.lower().endswith((".exe", ".bat", ".cmd", ".ps1")):
        os.startfile(key)  # type: ignore[attr-defined]
        return {"launched": key, "pid": None}

    cmd = [key, *(args or [])]
    proc = subprocess.Popen(cmd, creationflags=subprocess.DETACHED_PROCESS)
    return {"launched": key, "pid": proc.pid}
