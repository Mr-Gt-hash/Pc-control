"""Pure-Python Win32 SendInput mouse and keyboard automation."""

from __future__ import annotations

import ctypes
import time
from ctypes import wintypes

from .win32_screen import enable_dpi_awareness

user32 = ctypes.WinDLL("user32", use_last_error=True)

INPUT_MOUSE = 0
INPUT_KEYBOARD = 1

MOUSEEVENTF_MOVE = 0x0001
MOUSEEVENTF_LEFTDOWN = 0x0002
MOUSEEVENTF_LEFTUP = 0x0004
MOUSEEVENTF_RIGHTDOWN = 0x0008
MOUSEEVENTF_RIGHTUP = 0x0010
MOUSEEVENTF_MIDDLEDOWN = 0x0020
MOUSEEVENTF_MIDDLEUP = 0x0040
MOUSEEVENTF_WHEEL = 0x0800
MOUSEEVENTF_ABSOLUTE = 0x8000

KEYEVENTF_EXTENDEDKEY = 0x0001
KEYEVENTF_KEYUP = 0x0002
KEYEVENTF_UNICODE = 0x0004

ULONG_PTR = ctypes.c_size_t


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [
        ("dx", wintypes.LONG),
        ("dy", wintypes.LONG),
        ("mouseData", wintypes.DWORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ULONG_PTR),
    ]


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [
        ("wVk", wintypes.WORD),
        ("wScan", wintypes.WORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ULONG_PTR),
    ]


class HARDWAREINPUT(ctypes.Structure):
    _fields_ = [
        ("uMsg", wintypes.DWORD),
        ("wParamL", wintypes.WORD),
        ("wParamH", wintypes.WORD),
    ]


class _INPUT_UNION(ctypes.Union):
    _fields_ = [("mi", MOUSEINPUT), ("ki", KEYBDINPUT), ("hi", HARDWAREINPUT)]


class INPUT(ctypes.Structure):
    _anonymous_ = ("_u",)
    _fields_ = [("type", wintypes.DWORD), ("_u", _INPUT_UNION)]


VK_MAP: dict[str, int] = {
    "backspace": 0x08,
    "tab": 0x09,
    "enter": 0x0D,
    "return": 0x0D,
    "shift": 0x10,
    "ctrl": 0x11,
    "control": 0x11,
    "alt": 0x12,
    "pause": 0x13,
    "capslock": 0x14,
    "esc": 0x1B,
    "escape": 0x1B,
    "space": 0x20,
    "pageup": 0x21,
    "pagedown": 0x22,
    "end": 0x23,
    "home": 0x24,
    "left": 0x25,
    "up": 0x26,
    "right": 0x27,
    "down": 0x28,
    "printscreen": 0x2C,
    "insert": 0x2D,
    "delete": 0x2E,
    "del": 0x2E,
    " ": 0x20,
    "win": 0x5B,
    "meta": 0x5B,
    "lwin": 0x5B,
    "rwin": 0x5C,
    "apps": 0x5D,
    "arrowup": 0x26,
    "arrowdown": 0x28,
    "arrowleft": 0x25,
    "arrowright": 0x27,
    "volume_mute": 0xAD,
    "volume_down": 0xAE,
    "volume_up": 0xAF,
    "media_next": 0xB0,
    "media_prev": 0xB1,
    "media_stop": 0xB2,
    "media_play_pause": 0xB3,
    **{f"f{i}": 0x6F + i for i in range(1, 13)},
    **{str(i): ord(str(i)) for i in range(10)},
    **{chr(c): c - 32 for c in range(ord("a"), ord("z") + 1)},
}

EXTENDED_VKS = {0x21, 0x22, 0x23, 0x24, 0x25, 0x26, 0x27, 0x28, 0x2D, 0x2E, 0x5B, 0x5C, 0x5D}


def _send_inputs(inputs: list[INPUT]) -> None:
    if not inputs:
        return
    arr = (INPUT * len(inputs))(*inputs)
    sent = user32.SendInput(len(inputs), arr, ctypes.sizeof(INPUT))
    if sent != len(inputs):
        err = ctypes.get_last_error()
        raise RuntimeError(f"SendInput sent {sent}/{len(inputs)} events (error={err})")


def move_mouse(x: int, y: int) -> None:
    """Move cursor to screen pixel coordinates (x, y)."""
    enable_dpi_awareness()
    if not user32.SetCursorPos(int(x), int(y)):
        raise RuntimeError(f"SetCursorPos({x}, {y}) failed")


def click_mouse(x: int | None = None, y: int | None = None, button: str = "left", clicks: int = 1) -> None:
    """Click left, right, or middle mouse button at optional (x, y) coordinates."""
    if x is not None and y is not None:
        move_mouse(x, y)
        time.sleep(0.01)

    btn = button.lower()
    if btn == "left":
        down, up = MOUSEEVENTF_LEFTDOWN, MOUSEEVENTF_LEFTUP
    elif btn == "right":
        down, up = MOUSEEVENTF_RIGHTDOWN, MOUSEEVENTF_RIGHTUP
    elif btn == "middle":
        down, up = MOUSEEVENTF_MIDDLEDOWN, MOUSEEVENTF_MIDDLEUP
    else:
        raise ValueError(f"Unsupported mouse button: {button}")

    count = max(1, min(3, int(clicks)))
    events: list[INPUT] = []
    for _ in range(count):
        events.append(INPUT(type=INPUT_MOUSE, mi=MOUSEINPUT(dwFlags=down)))
        events.append(INPUT(type=INPUT_MOUSE, mi=MOUSEINPUT(dwFlags=up)))
    _send_inputs(events)


def scroll_mouse(delta: int, x: int | None = None, y: int | None = None) -> None:
    """Scroll mouse wheel vertically (positive=up, negative=down, in wheel notches*120)."""
    if x is not None and y is not None:
        move_mouse(x, y)
    ev = INPUT(type=INPUT_MOUSE, mi=MOUSEINPUT(mouseData=wintypes.DWORD(int(delta) & 0xFFFFFFFF), dwFlags=MOUSEEVENTF_WHEEL))
    _send_inputs([ev])


def drag_mouse(x1: int, y1: int, x2: int, y2: int, button: str = "left", steps: int = 12) -> None:
    """Press at (x1, y1), drag smoothly to (x2, y2), and release."""
    btn = button.lower()
    if btn == "left":
        down, up = MOUSEEVENTF_LEFTDOWN, MOUSEEVENTF_LEFTUP
    elif btn == "right":
        down, up = MOUSEEVENTF_RIGHTDOWN, MOUSEEVENTF_RIGHTUP
    else:
        raise ValueError(f"Unsupported drag button: {button}")

    move_mouse(x1, y1)
    time.sleep(0.02)
    _send_inputs([INPUT(type=INPUT_MOUSE, mi=MOUSEINPUT(dwFlags=down))])
    n = max(2, min(40, int(steps)))
    for i in range(1, n + 1):
        ix = int(round(x1 + (x2 - x1) * (i / n)))
        iy = int(round(y1 + (y2 - y1) * (i / n)))
        move_mouse(ix, iy)
        time.sleep(0.01)
    _send_inputs([INPUT(type=INPUT_MOUSE, mi=MOUSEINPUT(dwFlags=up))])


def resolve_vk(key_name: str) -> int:
    """Resolve a human-readable key name to a Win32 Virtual-Key code."""
    normalized = key_name.strip().lower()
    if normalized in VK_MAP:
        return VK_MAP[normalized]
    if len(normalized) == 1:
        vk = user32.VkKeyScanW(ord(normalized))
        if vk != -1:
            return vk & 0xFF
    raise ValueError(f"Unknown key name: {key_name!r}")


def send_hotkey(keys: list[str]) -> None:
    """Press and release a key chord such as ['ctrl', 'shift', 'esc']."""
    if not keys:
        raise ValueError("keys must be non-empty")
    vks = [resolve_vk(k) for k in keys]
    events: list[INPUT] = []
    for vk in vks:
        flags = KEYEVENTF_EXTENDEDKEY if vk in EXTENDED_VKS else 0
        events.append(INPUT(type=INPUT_KEYBOARD, ki=KEYBDINPUT(wVk=vk, dwFlags=flags)))
    for vk in reversed(vks):
        flags = KEYEVENTF_KEYUP | (KEYEVENTF_EXTENDEDKEY if vk in EXTENDED_VKS else 0)
        events.append(INPUT(type=INPUT_KEYBOARD, ki=KEYBDINPUT(wVk=vk, dwFlags=flags)))
    _send_inputs(events)


def type_text(text: str, interval: float = 0.0) -> None:
    """Type Unicode text using Win32 KEYEVENTF_UNICODE events."""
    if not text:
        return
    if interval <= 0:
        events: list[INPUT] = []
        for ch in text:
            if ch == "\n":
                events.append(INPUT(type=INPUT_KEYBOARD, ki=KEYBDINPUT(wVk=0x0D)))
                events.append(INPUT(type=INPUT_KEYBOARD, ki=KEYBDINPUT(wVk=0x0D, dwFlags=KEYEVENTF_KEYUP)))
                continue
            code = ord(ch)
            events.append(INPUT(type=INPUT_KEYBOARD, ki=KEYBDINPUT(wScan=code, dwFlags=KEYEVENTF_UNICODE)))
            events.append(INPUT(type=INPUT_KEYBOARD, ki=KEYBDINPUT(wScan=code, dwFlags=KEYEVENTF_UNICODE | KEYEVENTF_KEYUP)))
        _send_inputs(events)
        return

    for ch in text:
        type_text(ch, interval=0.0)
        time.sleep(min(0.2, interval))


def lock_workstation() -> bool:
    """Lock the Windows desktop session."""
    return bool(user32.LockWorkStation())
