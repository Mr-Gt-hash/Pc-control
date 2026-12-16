"""Windows Services, Startup Apps, and Scheduled Tasks manager."""

from __future__ import annotations

import csv
import io
import json
import os
import re
import subprocess
import winreg
from pathlib import Path

_SAFE_NAME_RE = re.compile(r"^[A-Za-z0-9_.\-\\ /]+$")


def _validate_name(name: str) -> str:
    clean = name.strip()
    if not clean or not _SAFE_NAME_RE.match(clean):
        raise ValueError(f"Invalid service/task name: {name!r}")
    return clean


def list_services(search: str = "", status: str = "", limit: int = 120) -> list[dict]:
    """List Windows services via Get-Service, falling back to Registry if SCM is restricted."""
    ps = (
        "Get-Service | Select-Object Name, DisplayName, "
        "@{N='Status';E={$_.Status.ToString()}}, "
        "@{N='StartType';E={$_.StartType.ToString()}} | ConvertTo-Json -Compress"
    )
    proc = subprocess.run(
        ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", ps],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=8,
    )
    if proc.returncode == 0 and proc.stdout.strip():
        raw = json.loads(proc.stdout)
        if isinstance(raw, dict):
            raw = [raw]
    else:
        raw = _list_services_registry()

    q = search.strip().lower()
    st_filter = status.strip().lower()
    out: list[dict] = []
    for svc in raw:
        name = str(svc.get("Name", ""))
        disp = str(svc.get("DisplayName", ""))
        st = str(svc.get("Status", ""))
        if q and q not in name.lower() and q not in disp.lower():
            continue
        if st_filter and st.lower() != st_filter:
            continue
        out.append(
            {
                "name": name,
                "display_name": disp,
                "status": st,
                "start_type": str(svc.get("StartType", "")),
            }
        )
    out.sort(key=lambda s: (s["status"] != "Running", s["display_name"].lower()))
    return out[: max(1, min(500, limit))]


def _list_services_registry() -> list[dict]:
    """Read service entries from HKLM\\SYSTEM\\CurrentControlSet\\Services."""
    start_map = {0: "Boot", 1: "System", 2: "Automatic", 3: "Manual", 4: "Disabled"}
    services: list[dict] = []
    base = r"SYSTEM\CurrentControlSet\Services"
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, base) as root:
            idx = 0
            while True:
                try:
                    name = winreg.EnumKey(root, idx)
                    idx += 1
                except OSError:
                    break
                try:
                    with winreg.OpenKey(root, name) as sub:
                        stype, _ = winreg.QueryValueEx(sub, "Type")
                        # Win32 service types are 0x10 (own process) and 0x20 (share process)
                        if not (int(stype) & 0x30):
                            continue
                        try:
                            disp, _ = winreg.QueryValueEx(sub, "DisplayName")
                        except OSError:
                            disp = name
                        try:
                            start_val, _ = winreg.QueryValueEx(sub, "Start")
                            start_str = start_map.get(int(start_val), str(start_val))
                        except OSError:
                            start_str = "Unknown"
                        services.append(
                            {
                                "Name": name,
                                "DisplayName": str(disp),
                                "Status": "Unknown",
                                "StartType": start_str,
                            }
                        )
                except OSError:
                    continue
    except OSError:
        pass
    return services


def control_service(name: str, action: str) -> dict:
    """Start, stop, or restart a Windows service (may require admin privileges)."""
    svc_name = _validate_name(name)
    act = action.lower().strip()
    cmd_map = {
        "start": f"Start-Service -Name '{svc_name}' -ErrorAction Stop",
        "stop": f"Stop-Service -Name '{svc_name}' -ErrorAction Stop",
        "restart": f"Restart-Service -Name '{svc_name}' -ErrorAction Stop",
    }
    if act not in cmd_map:
        raise ValueError(f"Unsupported service action: {action}")
    proc = subprocess.run(
        ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", cmd_map[act]],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=15,
    )
    if proc.returncode != 0:
        raise PermissionError(proc.stderr.strip() or f"Failed to {act} service {svc_name}")
    return {"name": svc_name, "action": act, "ok": True}


def list_startup_items() -> list[dict]:
    """List Windows startup programs from Registry Run keys and Startup folders."""
    items: list[dict] = []
    reg_paths = [
        (winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Run", "HKCU Run"),
        (winreg.HKEY_LOCAL_MACHINE, r"Software\Microsoft\Windows\CurrentVersion\Run", "HKLM Run"),
        (
            winreg.HKEY_LOCAL_MACHINE,
            r"Software\WOW6432Node\Microsoft\Windows\CurrentVersion\Run",
            "HKLM WOW64 Run",
        ),
    ]
    for hive, subkey, scope in reg_paths:
        try:
            with winreg.OpenKey(hive, subkey) as key:
                idx = 0
                while True:
                    try:
                        val_name, val_data, _ = winreg.EnumValue(key, idx)
                        items.append(
                            {
                                "name": str(val_name),
                                "command": str(val_data),
                                "source": scope,
                            }
                        )
                        idx += 1
                    except OSError:
                        break
        except OSError:
            continue

    startup_dirs = [
        ("User Startup Folder", Path.home() / "AppData/Roaming/Microsoft/Windows/Start Menu/Programs/Startup"),
        ("All Users Startup", Path(os.environ.get("ProgramData", "C:/ProgramData")) / "Microsoft/Windows/Start Menu/Programs/Startup"),
    ]
    for scope, folder in startup_dirs:
        try:
            if folder.is_dir():
                for p in folder.iterdir():
                    if p.name.lower() != "desktop.ini":
                        items.append({"name": p.name, "command": str(p), "source": scope})
        except OSError:
            continue
    return items


def list_scheduled_tasks(search: str = "", limit: int = 80) -> list[dict]:
    """List scheduled tasks via schtasks CSV output."""
    proc = subprocess.run(
        ["schtasks.exe", "/query", "/fo", "CSV", "/nh"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=8,
    )
    if proc.returncode != 0:
        raise RuntimeError(proc.stderr.strip() or "schtasks failed")

    q = search.strip().lower()
    tasks: list[dict] = []
    seen: set[str] = set()
    reader = csv.reader(io.StringIO(proc.stdout))
    for row in reader:
        if len(row) < 3:
            continue
        name, next_run, status = row[0].strip(), row[1].strip(), row[2].strip()
        if not name or name in seen:
            continue
        seen.add(name)
        if q and q not in name.lower():
            continue
        tasks.append({"name": name, "next_run": next_run, "status": status})

    # Surface custom non-Microsoft tasks first for convenience.
    tasks.sort(key=lambda t: (t["name"].startswith("\\Microsoft\\"), t["name"].lower()))
    return tasks[: max(1, min(300, limit))]


def run_scheduled_task(name: str) -> dict:
    """Trigger an immediate run of a Windows scheduled task."""
    task_name = _validate_name(name)
    proc = subprocess.run(
        ["schtasks.exe", "/run", "/tn", task_name],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=10,
    )
    if proc.returncode != 0:
        raise PermissionError(proc.stderr.strip() or proc.stdout.strip() or f"Failed to run {task_name}")
    return {"name": task_name, "started": True, "output": proc.stdout.strip()}
