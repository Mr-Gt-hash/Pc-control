"""Pure-Python Win32 GDI screen capture, multi-monitor enumeration, and fast PNG encoding."""

from __future__ import annotations

import ctypes
import struct
import zlib
from ctypes import wintypes
from dataclasses import asdict, dataclass

user32 = ctypes.WinDLL("user32", use_last_error=True)
gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)

SM_XVIRTUALSCREEN = 76
SM_YVIRTUALSCREEN = 77
SM_CXVIRTUALSCREEN = 78
SM_CYVIRTUALSCREEN = 79
SM_CXSCREEN = 0
SM_CYSCREEN = 1

SRCCOPY = 0x00CC0020
CAPTUREBLT = 0x40000000
DIB_RGB_COLORS = 0
HALFTONE = 4
MONITORINFOF_PRIMARY = 1


class RECT(ctypes.Structure):
    _fields_ = [
        ("left", wintypes.LONG),
        ("top", wintypes.LONG),
        ("right", wintypes.LONG),
        ("bottom", wintypes.LONG),
    ]


class MONITORINFOEXW(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("rcMonitor", RECT),
        ("rcWork", RECT),
        ("dwFlags", wintypes.DWORD),
        ("szDevice", wintypes.WCHAR * 32),
    ]


class BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [
        ("biSize", wintypes.DWORD),
        ("biWidth", wintypes.LONG),
        ("biHeight", wintypes.LONG),
        ("biPlanes", wintypes.WORD),
        ("biBitCount", wintypes.WORD),
        ("biCompression", wintypes.DWORD),
        ("biSizeImage", wintypes.DWORD),
        ("biXPelsPerMeter", wintypes.LONG),
        ("biYPelsPerMeter", wintypes.LONG),
        ("biClrUsed", wintypes.DWORD),
        ("biClrImportant", wintypes.DWORD),
    ]


class BITMAPINFO(ctypes.Structure):
    _fields_ = [
        ("bmiHeader", BITMAPINFOHEADER),
        ("bmiColors", wintypes.DWORD * 3),
    ]


class POINT(ctypes.Structure):
    _fields_ = [("x", wintypes.LONG), ("y", wintypes.LONG)]


MONITORENUMPROC = ctypes.WINFUNCTYPE(
    wintypes.BOOL, wintypes.HMONITOR, wintypes.HDC, ctypes.POINTER(RECT), wintypes.LPARAM
)


def enable_dpi_awareness() -> None:
    """Ensure screen coordinates and capture match physical monitor pixels."""
    try:
        user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
    except Exception:
        try:
            user32.SetProcessDPIAware()
        except Exception:
            pass


@dataclass(frozen=True)
class MonitorInfo:
    index: int
    device: str
    left: int
    top: int
    width: int
    height: int
    is_primary: bool


@dataclass(frozen=True)
class ScreenInfo:
    width: int
    height: int
    virtual_left: int
    virtual_top: int
    virtual_width: int
    virtual_height: int
    cursor_x: int
    cursor_y: int
    cap_left: int = 0
    cap_top: int = 0
    cap_width: int = 0
    cap_height: int = 0


def list_monitors() -> list[dict]:
    """Enumerate attached physical display monitors."""
    enable_dpi_awareness()
    monitors: list[MonitorInfo] = []

    @MONITORENUMPROC
    def _cb(hmon, _hdc, _lprc, _lparam) -> bool:
        mi = MONITORINFOEXW()
        mi.cbSize = ctypes.sizeof(MONITORINFOEXW)
        if user32.GetMonitorInfoW(hmon, ctypes.byref(mi)):
            r = mi.rcMonitor
            monitors.append(
                MonitorInfo(
                    index=len(monitors),
                    device=mi.szDevice,
                    left=int(r.left),
                    top=int(r.top),
                    width=max(1, int(r.right - r.left)),
                    height=max(1, int(r.bottom - r.top)),
                    is_primary=bool(mi.dwFlags & MONITORINFOF_PRIMARY),
                )
            )
        return True

    user32.EnumDisplayMonitors(None, None, _cb, 0)
    return [asdict(m) for m in monitors]


def get_screen_info() -> ScreenInfo:
    """Return primary & virtual screen geometry and current cursor position."""
    enable_dpi_awareness()
    pt = POINT()
    user32.GetCursorPos(ctypes.byref(pt))
    w = max(1, int(user32.GetSystemMetrics(SM_CXSCREEN)))
    h = max(1, int(user32.GetSystemMetrics(SM_CYSCREEN)))
    return ScreenInfo(
        width=w,
        height=h,
        virtual_left=int(user32.GetSystemMetrics(SM_XVIRTUALSCREEN)),
        virtual_top=int(user32.GetSystemMetrics(SM_YVIRTUALSCREEN)),
        virtual_width=max(1, int(user32.GetSystemMetrics(SM_CXVIRTUALSCREEN))),
        virtual_height=max(1, int(user32.GetSystemMetrics(SM_CYVIRTUALSCREEN))),
        cursor_x=int(pt.x),
        cursor_y=int(pt.y),
        cap_left=0,
        cap_top=0,
        cap_width=w,
        cap_height=h,
    )


def _png_chunk(tag: bytes, data: bytes) -> bytes:
    crc = zlib.crc32(tag + data) & 0xFFFFFFFF
    return struct.pack("!I", len(data)) + tag + data + struct.pack("!I", crc)


def bgra_to_png(bgra: bytes, width: int, height: int) -> bytes:
    """Convert top-down 32-bit BGRA pixel buffer to PNG bytes without pixel loops."""
    buf = bytearray(bgra)
    buf[0::4], buf[2::4] = buf[2::4], buf[0::4]
    buf[3::4] = b"\xff" * (width * height)

    stride = width * 4
    raw = bytearray((stride + 1) * height)
    mv_src = memoryview(buf)
    mv_dst = memoryview(raw)
    row_dst_stride = stride + 1
    for y in range(height):
        dst_off = y * row_dst_stride
        mv_dst[dst_off] = 0
        mv_dst[dst_off + 1 : dst_off + row_dst_stride] = mv_src[
            y * stride : (y + 1) * stride
        ]

    ihdr = struct.pack("!IIBBBBB", width, height, 8, 6, 0, 0, 0)
    idat = zlib.compress(bytes(raw), level=1)
    return (
        b"\x89PNG\r\n\x1a\n"
        + _png_chunk(b"IHDR", ihdr)
        + _png_chunk(b"IDAT", idat)
        + _png_chunk(b"IEND", b"")
    )


def capture_screen_png(
    scale: float = 0.75,
    virtual: bool = False,
    monitor: str = "primary",
) -> tuple[bytes, ScreenInfo]:
    """Capture primary display, virtual desktop, or specific monitor index as PNG bytes."""
    info = get_screen_info()
    scale = max(0.2, min(1.0, float(scale)))

    mon_sel = "virtual" if virtual else str(monitor or "primary").lower().strip()
    if mon_sel == "virtual":
        src_x, src_y, src_w, src_h = (
            info.virtual_left,
            info.virtual_top,
            info.virtual_width,
            info.virtual_height,
        )
    elif mon_sel.isdigit():
        mons = list_monitors()
        idx = int(mon_sel)
        if idx < 0 or idx >= len(mons):
            raise ValueError(f"Monitor index {idx} out of range (found {len(mons)})")
        m = mons[idx]
        src_x, src_y, src_w, src_h = m["left"], m["top"], m["width"], m["height"]
    else:
        src_x, src_y, src_w, src_h = 0, 0, info.width, info.height

    info = ScreenInfo(
        width=info.width,
        height=info.height,
        virtual_left=info.virtual_left,
        virtual_top=info.virtual_top,
        virtual_width=info.virtual_width,
        virtual_height=info.virtual_height,
        cursor_x=info.cursor_x,
        cursor_y=info.cursor_y,
        cap_left=src_x,
        cap_top=src_y,
        cap_width=src_w,
        cap_height=src_h,
    )

    dst_w = max(1, int(round(src_w * scale)))
    dst_h = max(1, int(round(src_h * scale)))

    screen_dc = user32.GetDC(None)
    if not screen_dc:
        raise RuntimeError("GetDC failed")

    mem_dc = None
    bmp = None
    old_obj = None
    try:
        mem_dc = gdi32.CreateCompatibleDC(screen_dc)
        if not mem_dc:
            raise RuntimeError("CreateCompatibleDC failed")

        bmp = gdi32.CreateCompatibleBitmap(screen_dc, dst_w, dst_h)
        if not bmp:
            raise RuntimeError("CreateCompatibleBitmap failed")

        old_obj = gdi32.SelectObject(mem_dc, bmp)
        if dst_w == src_w and dst_h == src_h:
            ok = gdi32.BitBlt(
                mem_dc, 0, 0, dst_w, dst_h, screen_dc, src_x, src_y, SRCCOPY | CAPTUREBLT
            )
        else:
            gdi32.SetStretchBltMode(mem_dc, HALFTONE)
            ok = gdi32.StretchBlt(
                mem_dc,
                0,
                0,
                dst_w,
                dst_h,
                screen_dc,
                src_x,
                src_y,
                src_w,
                src_h,
                SRCCOPY | CAPTUREBLT,
            )
        if not ok:
            raise RuntimeError("Screen BitBlt/StretchBlt failed")

        bmi = BITMAPINFO()
        bmi.bmiHeader.biSize = ctypes.sizeof(BITMAPINFOHEADER)
        bmi.bmiHeader.biWidth = dst_w
        bmi.bmiHeader.biHeight = -dst_h
        bmi.bmiHeader.biPlanes = 1
        bmi.bmiHeader.biBitCount = 32
        bmi.bmiHeader.biCompression = 0

        buf = ctypes.create_string_buffer(dst_w * dst_h * 4)
        lines = gdi32.GetDIBits(
            mem_dc, bmp, 0, dst_h, buf, ctypes.byref(bmi), DIB_RGB_COLORS
        )
        if lines == 0:
            raise RuntimeError("GetDIBits returned 0 scanlines")

        return bgra_to_png(buf.raw, dst_w, dst_h), info
    finally:
        if old_obj and mem_dc:
            gdi32.SelectObject(mem_dc, old_obj)
        if bmp:
            gdi32.DeleteObject(bmp)
        if mem_dc:
            gdi32.DeleteDC(mem_dc)
        user32.ReleaseDC(None, screen_dc)
