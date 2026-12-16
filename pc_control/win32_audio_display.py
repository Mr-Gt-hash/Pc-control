"""Windows Core Audio (master volume/mute) and display brightness control."""

from __future__ import annotations

import ctypes
import json
import subprocess
from ctypes import wintypes

ole32 = ctypes.WinDLL("ole32", use_last_error=True)
user32 = ctypes.WinDLL("user32", use_last_error=True)
dxva2 = ctypes.WinDLL("dxva2", use_last_error=True)

COINIT_MULTITHREADED = 0x0
CLSCTX_ALL = 0x17
E_RENDER = 0
E_CONSOLE = 1
MONITOR_DEFAULTTOPRIMARY = 1


class GUID(ctypes.Structure):
    _fields_ = [
        ("Data1", wintypes.DWORD),
        ("Data2", wintypes.WORD),
        ("Data3", wintypes.WORD),
        ("Data4", ctypes.c_ubyte * 8),
    ]

    @classmethod
    def from_str(cls, s: str) -> "GUID":
        s = s.strip("{}").replace("-", "")
        d1 = int(s[0:8], 16)
        d2 = int(s[8:12], 16)
        d3 = int(s[12:16], 16)
        d4 = (ctypes.c_ubyte * 8)(*[int(s[16 + i * 2 : 18 + i * 2], 16) for i in range(8)])
        return cls(d1, d2, d3, d4)


CLSID_MMDeviceEnumerator = GUID.from_str("{BCDE0395-E52F-467C-8E3D-C4579291692E}")
IID_IMMDeviceEnumerator = GUID.from_str("{A95664D2-9614-4F35-A746-DE8DB63617E6}")
IID_IAudioEndpointVolume = GUID.from_str("{5CDF2C82-841E-4546-9722-0CF74078229A}")


def _vtable_fn(ptr: ctypes.c_void_p, index: int, restype, *argtypes):
    vtable = ctypes.cast(ptr, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
    fn_type = ctypes.WINFUNCTYPE(restype, ctypes.c_void_p, *argtypes)
    return fn_type(vtable[index])


class _AudioEndpointContext:
    """Context manager acquiring IAudioEndpointVolume for default output device."""

    def __init__(self) -> None:
        self._init = False
        self.enum_ptr = ctypes.c_void_p()
        self.dev_ptr = ctypes.c_void_p()
        self.vol_ptr = ctypes.c_void_p()

    def __enter__(self) -> ctypes.c_void_p:
        hr = ole32.CoInitializeEx(None, COINIT_MULTITHREADED)
        if hr in (0, 1):
            self._init = True

        ole32.CoCreateInstance.argtypes = [
            ctypes.POINTER(GUID),
            ctypes.c_void_p,
            wintypes.DWORD,
            ctypes.POINTER(GUID),
            ctypes.POINTER(ctypes.c_void_p),
        ]
        ole32.CoCreateInstance.restype = ctypes.HRESULT
        hr = ole32.CoCreateInstance(
            ctypes.byref(CLSID_MMDeviceEnumerator),
            None,
            CLSCTX_ALL,
            ctypes.byref(IID_IMMDeviceEnumerator),
            ctypes.byref(self.enum_ptr),
        )
        if hr != 0 or not self.enum_ptr.value:
            raise RuntimeError(f"IMMDeviceEnumerator CoCreateInstance failed (hr={hr:#x})")

        # IMMDeviceEnumerator::GetDefaultAudioEndpoint is vtable index 4
        get_default = _vtable_fn(
            self.enum_ptr,
            4,
            ctypes.HRESULT,
            wintypes.UINT,
            wintypes.UINT,
            ctypes.POINTER(ctypes.c_void_p),
        )
        hr = get_default(self.enum_ptr, E_RENDER, E_CONSOLE, ctypes.byref(self.dev_ptr))
        if hr != 0 or not self.dev_ptr.value:
            raise RuntimeError(f"GetDefaultAudioEndpoint failed (hr={hr:#x})")

        # IMMDevice::Activate is vtable index 3
        activate = _vtable_fn(
            self.dev_ptr,
            3,
            ctypes.HRESULT,
            ctypes.POINTER(GUID),
            wintypes.DWORD,
            ctypes.c_void_p,
            ctypes.POINTER(ctypes.c_void_p),
        )
        hr = activate(
            self.dev_ptr,
            ctypes.byref(IID_IAudioEndpointVolume),
            CLSCTX_ALL,
            None,
            ctypes.byref(self.vol_ptr),
        )
        if hr != 0 or not self.vol_ptr.value:
            raise RuntimeError(f"IMMDevice::Activate(IAudioEndpointVolume) failed (hr={hr:#x})")
        return self.vol_ptr

    def __exit__(self, *_exc) -> None:
        for ptr in (self.vol_ptr, self.dev_ptr, self.enum_ptr):
            if ptr.value:
                release = _vtable_fn(ptr, 2, wintypes.ULONG)
                release(ptr)
        if self._init:
            ole32.CoUninitialize()


def get_audio_state() -> dict:
    """Return master volume (0-100) and mute status."""
    try:
        with _AudioEndpointContext() as vol:
            # IAudioEndpointVolume::GetMasterVolumeLevelScalar = index 9
            get_scalar = _vtable_fn(vol, 9, ctypes.HRESULT, ctypes.POINTER(ctypes.c_float))
            level = ctypes.c_float(0.0)
            hr = get_scalar(vol, ctypes.byref(level))
            if hr != 0:
                raise RuntimeError(f"GetMasterVolumeLevelScalar failed (hr={hr:#x})")

            # IAudioEndpointVolume::GetMute = index 15
            get_mute = _vtable_fn(vol, 15, ctypes.HRESULT, ctypes.POINTER(wintypes.BOOL))
            muted = wintypes.BOOL(0)
            hr = get_mute(vol, ctypes.byref(muted))
            if hr != 0:
                raise RuntimeError(f"GetMute failed (hr={hr:#x})")

            return {
                "supported": True,
                "volume": int(round(max(0.0, min(1.0, level.value)) * 100)),
                "muted": bool(muted.value),
            }
    except Exception as exc:
        return {"supported": False, "volume": 0, "muted": False, "error": str(exc)}


def set_audio_state(volume: int | None = None, muted: bool | None = None) -> dict:
    """Set master volume (0-100) and/or mute state."""
    with _AudioEndpointContext() as vol:
        if volume is not None:
            pct = max(0, min(100, int(volume)))
            # SetMasterVolumeLevelScalar = index 7
            set_scalar = _vtable_fn(vol, 7, ctypes.HRESULT, ctypes.c_float, ctypes.c_void_p)
            hr = set_scalar(vol, ctypes.c_float(pct / 100.0), None)
            if hr != 0:
                raise RuntimeError(f"SetMasterVolumeLevelScalar failed (hr={hr:#x})")
        if muted is not None:
            # SetMute = index 14
            set_mute = _vtable_fn(vol, 14, ctypes.HRESULT, wintypes.BOOL, ctypes.c_void_p)
            hr = set_mute(vol, wintypes.BOOL(1 if muted else 0), None)
            if hr != 0:
                raise RuntimeError(f"SetMute failed (hr={hr:#x})")
    return get_audio_state()


class PHYSICAL_MONITOR(ctypes.Structure):
    _fields_ = [("hPhysicalMonitor", wintypes.HANDLE), ("szPhysicalMonitorDescription", wintypes.WCHAR * 128)]


def _get_brightness_dxva2() -> dict | None:
    hmon = user32.MonitorFromPoint(wintypes.POINT(0, 0), MONITOR_DEFAULTTOPRIMARY)
    if not hmon:
        return None
    count = wintypes.DWORD(0)
    if not dxva2.GetNumberOfPhysicalMonitorsFromHMONITOR(hmon, ctypes.byref(count)) or count.value == 0:
        return None
    monitors = (PHYSICAL_MONITOR * count.value)()
    if not dxva2.GetPhysicalMonitorsFromHMONITOR(hmon, count.value, monitors):
        return None
    try:
        mn, cur, mx = wintypes.DWORD(0), wintypes.DWORD(0), wintypes.DWORD(0)
        if dxva2.GetMonitorBrightness(monitors[0].hPhysicalMonitor, ctypes.byref(mn), ctypes.byref(cur), ctypes.byref(mx)):
            span = max(1, int(mx.value) - int(mn.value))
            pct = int(round(((int(cur.value) - int(mn.value)) / span) * 100))
            return {"supported": True, "brightness": pct, "backend": "dxva2"}
    finally:
        dxva2.DestroyPhysicalMonitors(count.value, monitors)
    return None


def _set_brightness_dxva2(percent: int) -> bool:
    hmon = user32.MonitorFromPoint(wintypes.POINT(0, 0), MONITOR_DEFAULTTOPRIMARY)
    if not hmon:
        return False
    count = wintypes.DWORD(0)
    if not dxva2.GetNumberOfPhysicalMonitorsFromHMONITOR(hmon, ctypes.byref(count)) or count.value == 0:
        return False
    monitors = (PHYSICAL_MONITOR * count.value)()
    if not dxva2.GetPhysicalMonitorsFromHMONITOR(hmon, count.value, monitors):
        return False
    try:
        mn, cur, mx = wintypes.DWORD(0), wintypes.DWORD(0), wintypes.DWORD(0)
        if not dxva2.GetMonitorBrightness(monitors[0].hPhysicalMonitor, ctypes.byref(mn), ctypes.byref(cur), ctypes.byref(mx)):
            return False
        target = int(mn.value + round((percent / 100.0) * (mx.value - mn.value)))
        return bool(dxva2.SetMonitorBrightness(monitors[0].hPhysicalMonitor, target))
    finally:
        dxva2.DestroyPhysicalMonitors(count.value, monitors)


def get_brightness() -> dict:
    """Read display brightness via DDC/CI or WMI fallback."""
    dx = _get_brightness_dxva2()
    if dx is not None:
        return dx
    try:
        proc = subprocess.run(
            [
                "powershell.exe",
                "-NoProfile",
                "-NonInteractive",
                "-Command",
                "(Get-CimInstance -Namespace root/wmi -ClassName WmiMonitorBrightness -ErrorAction Stop | Select-Object -First 1).CurrentBrightness | ConvertTo-Json",
            ],
            capture_output=True,
            text=True,
            timeout=2,
        )
        if proc.returncode == 0 and proc.stdout.strip():
            val = int(json.loads(proc.stdout.strip()))
            return {"supported": True, "brightness": max(0, min(100, val)), "backend": "wmi"}
    except Exception:
        pass
    return {"supported": False, "brightness": 100, "backend": None}


def set_brightness(percent: int) -> dict:
    """Set display brightness (0-100)."""
    pct = max(0, min(100, int(percent)))
    if _set_brightness_dxva2(pct):
        return {"supported": True, "brightness": pct, "backend": "dxva2"}
    proc = subprocess.run(
        [
            "powershell.exe",
            "-NoProfile",
            "-NonInteractive",
            "-Command",
            f"$m = Get-CimInstance -Namespace root/wmi -ClassName WmiMonitorBrightnessMethods -ErrorAction Stop | Select-Object -First 1; $m.WmiSetBrightness(1, {pct})",
        ],
        capture_output=True,
        text=True,
        timeout=3,
    )
    if proc.returncode != 0:
        raise RuntimeError(proc.stderr.strip() or "Display brightness control is not supported on this monitor")
    return {"supported": True, "brightness": pct, "backend": "wmi"}
