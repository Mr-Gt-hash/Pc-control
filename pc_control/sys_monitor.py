"""Pure-Python Win32 system monitoring (CPU, RAM, disks, uptime, processes)."""

from __future__ import annotations

import ctypes
import os
import platform
import re
import shutil
import socket
import subprocess
import time
import winreg
from ctypes import wintypes

kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
psapi = ctypes.WinDLL("psapi", use_last_error=True)

TH32CS_SNAPPROCESS = 0x00000002
INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
PROCESS_VM_READ = 0x0010
PROCESS_TERMINATE = 0x0001
DRIVE_FIXED = 3
DRIVE_REMOVABLE = 2


class FILETIME(ctypes.Structure):
    _fields_ = [("dwLowDateTime", wintypes.DWORD), ("dwHighDateTime", wintypes.DWORD)]


class MEMORYSTATUSEX(ctypes.Structure):
    _fields_ = [
        ("dwLength", wintypes.DWORD),
        ("dwMemoryLoad", wintypes.DWORD),
        ("ullTotalPhys", ctypes.c_uint64),
        ("ullAvailPhys", ctypes.c_uint64),
        ("ullTotalPageFile", ctypes.c_uint64),
        ("ullAvailPageFile", ctypes.c_uint64),
        ("ullTotalVirtual", ctypes.c_uint64),
        ("ullAvailVirtual", ctypes.c_uint64),
        ("ullAvailExtendedVirtual", ctypes.c_uint64),
    ]


class PROCESSENTRY32W(ctypes.Structure):
    _fields_ = [
        ("dwSize", wintypes.DWORD),
        ("cntUsage", wintypes.DWORD),
        ("th32ProcessID", wintypes.DWORD),
        ("th32DefaultHeapID", ctypes.POINTER(ctypes.c_ulong)),
        ("th32ModuleID", wintypes.DWORD),
        ("cntThreads", wintypes.DWORD),
        ("th32ParentProcessID", wintypes.DWORD),
        ("pcPriClassBase", wintypes.LONG),
        ("dwFlags", wintypes.DWORD),
        ("szExeFile", wintypes.WCHAR * 260),
    ]


class PROCESS_MEMORY_COUNTERS(ctypes.Structure):
    _fields_ = [
        ("cb", wintypes.DWORD),
        ("PageFaultCount", wintypes.DWORD),
        ("PeakWorkingSetSize", ctypes.c_size_t),
        ("WorkingSetSize", ctypes.c_size_t),
        ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
        ("QuotaPagedPoolUsage", ctypes.c_size_t),
        ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
        ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
        ("PagefileUsage", ctypes.c_size_t),
        ("PeakPagefileUsage", ctypes.c_size_t),
    ]


_last_cpu_times: tuple[int, int, int] | None = None


def _ft_to_int(ft: FILETIME) -> int:
    return (ft.dwHighDateTime << 32) | ft.dwLowDateTime


def _read_system_times() -> tuple[int, int, int]:
    idle = FILETIME()
    kernel = FILETIME()
    user = FILETIME()
    if not kernel32.GetSystemTimes(ctypes.byref(idle), ctypes.byref(kernel), ctypes.byref(user)):
        return (0, 0, 0)
    return (_ft_to_int(idle), _ft_to_int(kernel), _ft_to_int(user))


def get_cpu_percent() -> float:
    """Compute system-wide CPU utilization percentage using GetSystemTimes deltas."""
    global _last_cpu_times
    if _last_cpu_times is None:
        _last_cpu_times = _read_system_times()
        time.sleep(0.12)
    cur = _read_system_times()
    prev = _last_cpu_times
    _last_cpu_times = cur

    idle_delta = cur[0] - prev[0]
    kernel_delta = cur[1] - prev[1]
    user_delta = cur[2] - prev[2]
    total = kernel_delta + user_delta
    if total <= 0:
        return 0.0
    # Kernel time includes idle time on Windows.
    busy = max(0, total - idle_delta)
    return round(min(100.0, (busy / total) * 100.0), 1)


def get_memory_info() -> dict:
    """Return physical RAM statistics in bytes and percentage."""
    mem = MEMORYSTATUSEX()
    mem.dwLength = ctypes.sizeof(MEMORYSTATUSEX)
    if not kernel32.GlobalMemoryStatusEx(ctypes.byref(mem)):
        raise RuntimeError("GlobalMemoryStatusEx failed")
    used = mem.ullTotalPhys - mem.ullAvailPhys
    return {
        "total_bytes": int(mem.ullTotalPhys),
        "available_bytes": int(mem.ullAvailPhys),
        "used_bytes": int(used),
        "percent": float(mem.dwMemoryLoad),
    }


def get_disks_info() -> list[dict]:
    """Return fixed/removable drive usage statistics."""
    mask = kernel32.GetLogicalDrives()
    disks: list[dict] = []
    for i in range(26):
        if not (mask & (1 << i)):
            continue
        drive = f"{chr(65 + i)}:\\"
        dtype = kernel32.GetDriveTypeW(drive)
        if dtype not in (DRIVE_FIXED, DRIVE_REMOVABLE):
            continue
        free_avail = ctypes.c_uint64(0)
        total = ctypes.c_uint64(0)
        total_free = ctypes.c_uint64(0)
        if not kernel32.GetDiskFreeSpaceExW(
            drive, ctypes.byref(free_avail), ctypes.byref(total), ctypes.byref(total_free)
        ):
            continue
        vol_buf = ctypes.create_unicode_buffer(260)
        fs_buf = ctypes.create_unicode_buffer(64)
        kernel32.GetVolumeInformationW(drive, vol_buf, 260, None, None, None, fs_buf, 64)
        tot = int(total.value)
        free = int(free_avail.value)
        used = max(0, tot - free)
        pct = round((used / tot) * 100.0, 1) if tot > 0 else 0.0
        disks.append(
            {
                "drive": drive,
                "label": vol_buf.value or "Local Disk",
                "filesystem": fs_buf.value or "",
                "total_bytes": tot,
                "used_bytes": used,
                "free_bytes": free,
                "percent": pct,
            }
        )
    return disks


def get_uptime_seconds() -> int:
    """Return system uptime in seconds."""
    kernel32.GetTickCount64.restype = ctypes.c_uint64
    ms = kernel32.GetTickCount64()
    return int(ms // 1000)


def list_processes(limit: int = 80, search: str = "") -> list[dict]:
    """List running processes sorted by memory working set descending."""
    snap = kernel32.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
    if snap == INVALID_HANDLE_VALUE:
        raise RuntimeError("CreateToolhelp32Snapshot failed")

    procs: list[dict] = []
    q = search.strip().lower()
    try:
        entry = PROCESSENTRY32W()
        entry.dwSize = ctypes.sizeof(PROCESSENTRY32W)
        if not kernel32.Process32FirstW(snap, ctypes.byref(entry)):
            return []
        while True:
            pid = int(entry.th32ProcessID)
            name = entry.szExeFile
            if not q or q in name.lower() or q == str(pid):
                mem_bytes = _get_process_working_set(pid)
                procs.append(
                    {
                        "pid": pid,
                        "name": name,
                        "threads": int(entry.cntThreads),
                        "memory_bytes": mem_bytes,
                        "memory_mb": round(mem_bytes / (1024 * 1024), 1),
                    }
                )
            if not kernel32.Process32NextW(snap, ctypes.byref(entry)):
                break
    finally:
        kernel32.CloseHandle(snap)

    procs.sort(key=lambda p: p["memory_bytes"], reverse=True)
    return procs[: max(1, min(500, limit))]


def _get_process_working_set(pid: int) -> int:
    if pid <= 4:
        return 0
    handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION | PROCESS_VM_READ, False, pid)
    if not handle:
        return 0
    try:
        pmc = PROCESS_MEMORY_COUNTERS()
        pmc.cb = ctypes.sizeof(PROCESS_MEMORY_COUNTERS)
        if psapi.GetProcessMemoryInfo(handle, ctypes.byref(pmc), pmc.cb):
            return int(pmc.WorkingSetSize)
        return 0
    finally:
        kernel32.CloseHandle(handle)


def kill_process(pid: int) -> dict:
    """Terminate a process by PID (blocks self-termination and critical pid <= 4)."""
    pid = int(pid)
    if pid <= 4 or pid == os.getpid():
        raise ValueError(f"Refusing to terminate protected PID {pid}")
    handle = kernel32.OpenProcess(PROCESS_TERMINATE, False, pid)
    if not handle:
        err = ctypes.get_last_error()
        raise PermissionError(f"Unable to open PID {pid} for termination (error={err})")
    try:
        if not kernel32.TerminateProcess(handle, 1):
            err = ctypes.get_last_error()
            raise RuntimeError(f"TerminateProcess({pid}) failed (error={err})")
        return {"pid": pid, "terminated": True}
    finally:
        kernel32.CloseHandle(handle)


class SYSTEM_POWER_STATUS(ctypes.Structure):
    _fields_ = [
        ("ACLineStatus", ctypes.c_byte),
        ("BatteryFlag", ctypes.c_byte),
        ("BatteryLifePercent", ctypes.c_byte),
        ("SystemStatusFlag", ctypes.c_byte),
        ("BatteryLifeTime", wintypes.DWORD),
        ("BatteryFullLifeTime", wintypes.DWORD),
    ]


_last_net_sample: tuple[float, int, int] | None = None


def get_battery_info() -> dict:
    """Return laptop battery percentage and AC charging state."""
    sps = SYSTEM_POWER_STATUS()
    if not kernel32.GetSystemPowerStatus(ctypes.byref(sps)):
        return {"present": False}
    flag = int(sps.BatteryFlag) & 0xFF
    pct = int(sps.BatteryLifePercent) & 0xFF
    if flag == 128 or pct == 255:
        return {"present": False}
    ac = int(sps.ACLineStatus) & 0xFF
    return {
        "present": True,
        "percent": min(100, pct),
        "plugged_in": ac == 1,
        "charging": bool(flag & 8),
        "seconds_remaining": None if sps.BatteryLifeTime == 0xFFFFFFFF else int(sps.BatteryLifeTime),
    }


def get_lan_ips() -> list[str]:
    """Return non-loopback IPv4 addresses for this PC."""
    ips: list[str] = []
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ip = info[4][0]
            if not ip.startswith("127.") and ip not in ips:
                ips.append(ip)
    except OSError:
        pass
    if not ips:
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
                s.connect(("192.168.0.1", 80))
                ip = s.getsockname()[0]
                if not ip.startswith("127."):
                    ips.append(ip)
        except OSError:
            pass
    return ips


def get_network_info() -> dict:
    """Return LAN IP, Wi-Fi SSID, and live RX/TX byte throughput."""
    global _last_net_sample
    rx_total, tx_total = 0, 0
    rx_bps, tx_bps = 0.0, 0.0
    try:
        out = subprocess.check_output(["netstat", "-e"], text=True, errors="replace", timeout=2)
        for line in out.splitlines():
            nums = re.findall(r"\b\d+\b", line)
            if len(nums) >= 2:
                rx_total, tx_total = int(nums[0]), int(nums[1])
                break
        now = time.monotonic()
        if _last_net_sample is not None:
            dt = max(0.05, now - _last_net_sample[0])
            rx_bps = max(0.0, (rx_total - _last_net_sample[1]) / dt)
            tx_bps = max(0.0, (tx_total - _last_net_sample[2]) / dt)
        _last_net_sample = (now, rx_total, tx_total)
    except Exception:
        pass

    ssid = ""
    try:
        wlan = subprocess.check_output(["netsh", "wlan", "show", "interfaces"], text=True, errors="replace", timeout=2)
        m = re.search(r"^\s*SSID\s*:\s*(.+)$", wlan, re.MULTILINE)
        if m:
            ssid = m.group(1).strip()
    except Exception:
        pass

    return {
        "lan_ips": get_lan_ips(),
        "ssid": ssid,
        "rx_total_bytes": rx_total,
        "tx_total_bytes": tx_total,
        "rx_kbps": round(rx_bps / 1024.0, 1),
        "tx_kbps": round(tx_bps / 1024.0, 1),
    }


def get_gpu_info() -> list[dict]:
    """Return GPU adapter names and NVIDIA utilization/temp when available."""
    gpus: list[dict] = []
    if shutil.which("nvidia-smi"):
        try:
            out = subprocess.check_output(
                [
                    "nvidia-smi",
                    "--query-gpu=name,utilization.gpu,memory.used,memory.total,temperature.gpu",
                    "--format=csv,noheader,nounits",
                ],
                text=True,
                timeout=2,
            )
            for line in out.strip().splitlines():
                parts = [p.strip() for p in line.split(",")]
                if len(parts) >= 5:
                    gpus.append(
                        {
                            "name": parts[0],
                            "util_percent": float(parts[1]),
                            "vram_used_mb": float(parts[2]),
                            "vram_total_mb": float(parts[3]),
                            "temp_c": float(parts[4]),
                        }
                    )
        except Exception:
            pass
    if gpus:
        return gpus

    reg_base = r"SYSTEM\CurrentControlSet\Control\Class\{4d36e968-e325-11ce-bfc1-08002be10318}"
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, reg_base) as root:
            for idx in range(16):
                try:
                    sub_name = winreg.EnumKey(root, idx)
                except OSError:
                    break
                if not sub_name.isdigit():
                    continue
                try:
                    with winreg.OpenKey(root, sub_name) as sub:
                        desc, _ = winreg.QueryValueEx(sub, "DriverDesc")
                        if desc and desc not in [g["name"] for g in gpus]:
                            gpus.append({"name": str(desc)})
                except OSError:
                    continue
    except OSError:
        pass
    return gpus


def get_system_overview() -> dict:
    """Return combined host, CPU, RAM, disks, battery, network, GPU, uptime, and top processes snapshot."""
    return {
        "hostname": platform.node(),
        "os": f"{platform.system()} {platform.release()}",
        "cpu_count": os.cpu_count() or 1,
        "cpu_percent": get_cpu_percent(),
        "uptime_seconds": get_uptime_seconds(),
        "memory": get_memory_info(),
        "disks": get_disks_info(),
        "battery": get_battery_info(),
        "network": get_network_info(),
        "gpus": get_gpu_info(),
        "top_processes": list_processes(limit=15),
    }
