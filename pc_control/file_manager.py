"""Safe Windows file browser and file operations manager."""

from __future__ import annotations

import ctypes
import os
import shutil
from ctypes import wintypes
from datetime import datetime, timezone
from pathlib import Path

from .sys_monitor import get_disks_info

shell32 = ctypes.WinDLL("shell32", use_last_error=True)

FO_DELETE = 3
FOF_SILENT = 0x0004
FOF_NOCONFIRMATION = 0x0010
FOF_ALLOWUNDO = 0x0040
FOF_NOERRORUI = 0x0400


class SHFILEOPSTRUCTW(ctypes.Structure):
    _fields_ = [
        ("hwnd", wintypes.HWND),
        ("wFunc", wintypes.UINT),
        ("pFrom", wintypes.LPCWSTR),
        ("pTo", wintypes.LPCWSTR),
        ("fFlags", wintypes.WORD),
        ("fAnyOperationsAborted", wintypes.BOOL),
        ("hNameMappings", wintypes.LPVOID),
        ("lpszProgressTitle", wintypes.LPCWSTR),
    ]


def get_quick_locations() -> list[dict]:
    """Return user folders and mounted drive roots."""
    home = Path.home()
    places = [
        {"label": "Home", "path": str(home)},
        {"label": "Desktop", "path": str(home / "Desktop")},
        {"label": "Documents", "path": str(home / "Documents")},
        {"label": "Downloads", "path": str(home / "Downloads")},
    ]
    out = [p for p in places if os.path.isdir(p["path"])]
    for d in get_disks_info():
        out.append({"label": f"{d['drive']} ({d['label']})", "path": d["drive"]})
    return out


def list_directory(path: str | None = None) -> dict:
    """List directory contents sorted with folders first."""
    target = Path(path or Path.home()).resolve()
    if not target.exists():
        raise FileNotFoundError(f"Path not found: {target}")
    if not target.is_dir():
        raise NotADirectoryError(f"Not a directory: {target}")

    entries: list[dict] = []
    with os.scandir(target) as it:
        for entry in it:
            try:
                st = entry.stat(follow_symlinks=False)
                is_dir = entry.is_dir(follow_symlinks=False)
                entries.append(
                    {
                        "name": entry.name,
                        "path": entry.path,
                        "is_dir": is_dir,
                        "size": 0 if is_dir else int(st.st_size),
                        "modified": datetime.fromtimestamp(st.st_mtime, tz=timezone.utc).isoformat(),
                    }
                )
            except OSError:
                continue

    entries.sort(key=lambda e: (not e["is_dir"], e["name"].lower()))
    parent = str(target.parent) if target.parent != target else None
    return {
        "current": str(target),
        "parent": parent,
        "entries": entries,
    }


def read_text_preview(path: str, max_bytes: int = 262_144) -> dict:
    """Read up to max_bytes of a file for text preview."""
    p = Path(path).resolve()
    if not p.is_file():
        raise FileNotFoundError(f"File not found: {p}")
    size = p.stat().st_size
    with p.open("rb") as f:
        raw = f.read(max_bytes)
    truncated = size > max_bytes
    if b"\x00" in raw[:4096]:
        return {"path": str(p), "is_binary": True, "size": size, "truncated": truncated, "content": ""}
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        text = raw.decode("latin-1", errors="replace")
    return {"path": str(p), "is_binary": False, "size": size, "truncated": truncated, "content": text}


def create_folder(parent_path: str, name: str) -> dict:
    """Create a new subdirectory inside parent_path."""
    clean = os.path.basename(name.strip())
    if not clean or clean in (".", ".."):
        raise ValueError("Invalid folder name")
    dest = Path(parent_path).resolve() / clean
    dest.mkdir(parents=False, exist_ok=False)
    return {"created": str(dest)}


def rename_item(path: str, new_name: str) -> dict:
    """Rename a file or folder within the same parent directory."""
    clean = os.path.basename(new_name.strip())
    if not clean or clean in (".", ".."):
        raise ValueError("Invalid new name")
    src = Path(path).resolve()
    if not src.exists():
        raise FileNotFoundError(f"Path not found: {src}")
    dst = src.parent / clean
    if dst.exists():
        raise FileExistsError(f"Target already exists: {dst}")
    src.rename(dst)
    return {"old_path": str(src), "new_path": str(dst)}


def delete_item(path: str, recycle: bool = True) -> dict:
    """Delete a file or directory (sending to Recycle Bin by default)."""
    target = Path(path).resolve()
    if not target.exists():
        raise FileNotFoundError(f"Path not found: {target}")
    if target.parent == target:
        raise ValueError("Refusing to delete a drive root")

    if recycle:
        op = SHFILEOPSTRUCTW()
        op.hwnd = None
        op.wFunc = FO_DELETE
        op.pFrom = str(target) + "\0\0"
        op.pTo = None
        op.fFlags = FOF_ALLOWUNDO | FOF_NOCONFIRMATION | FOF_SILENT | FOF_NOERRORUI
        rc = shell32.SHFileOperationW(ctypes.byref(op))
        if rc != 0 or op.fAnyOperationsAborted:
            raise RuntimeError(f"Recycle Bin delete failed (code={rc})")
        return {"deleted": str(target), "recycled": True}

    if target.is_dir():
        shutil.rmtree(target)
    else:
        target.unlink()
    return {"deleted": str(target), "recycled": False}


def save_upload(dest_dir: str, filename: str, data: bytes) -> dict:
    """Save uploaded bytes into dest_dir using a safe basename."""
    clean = os.path.basename(filename.strip())
    if not clean or clean in (".", ".."):
        raise ValueError("Invalid filename")
    directory = Path(dest_dir).resolve()
    if not directory.is_dir():
        raise NotADirectoryError(f"Destination is not a directory: {directory}")
    out_path = directory / clean
    out_path.write_bytes(data)
    return {"saved": str(out_path), "bytes": len(data)}


def open_in_explorer(path: str) -> dict:
    """Open a folder or highlight a file in Windows Explorer."""
    import subprocess

    target = Path(path).resolve()
    if not target.exists():
        raise FileNotFoundError(f"Path not found: {target}")
    if target.is_dir():
        subprocess.Popen(["explorer.exe", str(target)])
    else:
        subprocess.Popen(["explorer.exe", f"/select,{target}"])
    return {"opened": str(target)}
