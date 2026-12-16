"""Windows clipboard sync and power/session management."""

from __future__ import annotations

import ctypes
import subprocess
from ctypes import wintypes

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
powrprof = ctypes.WinDLL("powrprof", use_last_error=True)

CF_UNICODETEXT = 13
GMEM_MOVEABLE = 0x0002
EWX_LOGOFF = 0x00000000

kernel32.GlobalAlloc.argtypes = [wintypes.UINT, ctypes.c_size_t]
kernel32.GlobalAlloc.restype = wintypes.HGLOBAL
kernel32.GlobalLock.argtypes = [wintypes.HGLOBAL]
kernel32.GlobalLock.restype = ctypes.c_void_p
kernel32.GlobalUnlock.argtypes = [wintypes.HGLOBAL]
kernel32.GlobalUnlock.restype = wintypes.BOOL
user32.GetClipboardData.argtypes = [wintypes.UINT]
user32.GetClipboardData.restype = wintypes.HANDLE
user32.SetClipboardData.argtypes = [wintypes.UINT, wintypes.HANDLE]
user32.SetClipboardData.restype = wintypes.HANDLE


def get_clipboard_text() -> str:
    """Read Unicode text from the Windows clipboard."""
    if not user32.OpenClipboard(None):
        raise RuntimeError("Unable to open Windows clipboard")
    try:
        if not user32.IsClipboardFormatAvailable(CF_UNICODETEXT):
            return ""
        handle = user32.GetClipboardData(CF_UNICODETEXT)
        if not handle:
            return ""
        ptr = kernel32.GlobalLock(handle)
        if not ptr:
            return ""
        try:
            return ctypes.wstring_at(ptr)
        finally:
            kernel32.GlobalUnlock(handle)
    finally:
        user32.CloseClipboard()


def set_clipboard_text(text: str) -> int:
    """Write Unicode text into the Windows clipboard and return character count."""
    encoded = (text + "\0").encode("utf-16-le")
    hmem = kernel32.GlobalAlloc(GMEM_MOVEABLE, len(encoded))
    if not hmem:
        raise MemoryError("GlobalAlloc failed for clipboard")
    ptr = kernel32.GlobalLock(hmem)
    if not ptr:
        raise RuntimeError("GlobalLock failed for clipboard")
    ctypes.memmove(ptr, encoded, len(encoded))
    kernel32.GlobalUnlock(hmem)

    if not user32.OpenClipboard(None):
        err = ctypes.get_last_error()
        if err == 5:
            raise PermissionError("Clipboard write blocked by current session permissions")
        raise RuntimeError(f"Unable to open Windows clipboard (error={err})")
    try:
        user32.EmptyClipboard()
        if not user32.SetClipboardData(CF_UNICODETEXT, hmem):
            err = ctypes.get_last_error()
            if err == 5:
                raise PermissionError("Clipboard write blocked by current session permissions")
            raise RuntimeError(f"SetClipboardData failed (error={err})")
        return len(text)
    finally:
        user32.CloseClipboard()


def power_action(action: str, delay_seconds: int = 5) -> dict:
    """Execute a Windows power or session action safely."""
    act = action.lower().strip()
    delay = max(0, min(86400, int(delay_seconds)))

    if act == "lock":
        ok = bool(user32.LockWorkStation())
        return {"action": act, "ok": ok}
    if act == "sleep":
        ok = bool(powrprof.SetSuspendState(0, 0, 0))
        return {"action": act, "ok": ok}
    if act == "hibernate":
        ok = bool(powrprof.SetSuspendState(1, 0, 0))
        return {"action": act, "ok": ok}
    if act == "signout":
        ok = bool(user32.ExitWindowsEx(EWX_LOGOFF, 0))
        return {"action": act, "ok": ok}
    if act == "shutdown":
        subprocess.run(["shutdown.exe", "/s", "/t", str(delay)], check=True)
        return {"action": act, "delay_seconds": delay, "ok": True}
    if act == "restart":
        subprocess.run(["shutdown.exe", "/r", "/t", str(delay)], check=True)
        return {"action": act, "delay_seconds": delay, "ok": True}
    if act == "cancel_shutdown":
        proc = subprocess.run(["shutdown.exe", "/a"], capture_output=True, text=True)
        return {"action": act, "ok": proc.returncode == 0, "detail": (proc.stderr or proc.stdout).strip()}

    raise ValueError(f"Unsupported power action: {action}")
