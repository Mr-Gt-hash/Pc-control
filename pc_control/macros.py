"""Multi-step custom automation macros persisted to JSON."""

from __future__ import annotations

import json
import re
import time
from pathlib import Path

from . import command_runner, win32_audio_display, win32_input, win32_power_clip, win32_windows

DEFAULT_MACROS_FILE = Path(__file__).resolve().parent.parent / "macros.json"

DEFAULT_MACROS = [
    {
        "id": "sys-health",
        "name": "Quick System Check",
        "description": "Runs a PowerShell snapshot of OS uptime and top CPU processes.",
        "steps": [
            {
                "action": "command",
                "shell": "powershell",
                "command": "Get-Process | Sort-Object CPU -Descending | Select-Object -First 8 Name, Id, CPU",
            }
        ],
    },
    {
        "id": "show-desktop-mute",
        "name": "Focus Break (Desktop + Mute)",
        "description": "Minimizes windows (Win+D) and mutes system audio.",
        "steps": [
            {"action": "hotkey", "keys": ["win", "d"]},
            {"action": "volume", "muted": True},
        ],
    },
    {
        "id": "notepad-note",
        "name": "Quick Notepad Note",
        "description": "Opens Notepad and types a timestamped note header.",
        "steps": [
            {"action": "launch", "target": "notepad"},
            {"action": "sleep", "seconds": 0.6},
            {"action": "type", "text": "=== PC Control Note ===\n"},
        ],
    },
]


def _slugify(text: str) -> str:
    slug = re.sub(r"[^a-z0-9\-]+", "-", text.lower().strip()).strip("-")
    return slug or f"macro-{int(time.time())}"


def load_macros(store_path: Path = DEFAULT_MACROS_FILE) -> list[dict]:
    """Load saved macros, seeding defaults on first run."""
    if not store_path.exists():
        store_path.write_text(json.dumps(DEFAULT_MACROS, indent=2), encoding="utf-8")
        return list(DEFAULT_MACROS)
    data = json.loads(store_path.read_text(encoding="utf-8"))
    return data if isinstance(data, list) else []


def save_macro(macro: dict, store_path: Path = DEFAULT_MACROS_FILE) -> dict:
    """Create or update a macro definition."""
    name = str(macro.get("name", "")).strip()
    if not name:
        raise ValueError("Macro name cannot be empty")
    steps = macro.get("steps")
    if not isinstance(steps, list) or not steps:
        raise ValueError("Macro must contain at least one step")

    macro_id = str(macro.get("id") or _slugify(name)).strip()
    entry = {
        "id": macro_id,
        "name": name,
        "description": str(macro.get("description", "")).strip(),
        "steps": steps,
    }
    macros = load_macros(store_path)
    replaced = False
    for i, existing in enumerate(macros):
        if existing.get("id") == macro_id:
            macros[i] = entry
            replaced = True
            break
    if not replaced:
        macros.append(entry)
    store_path.write_text(json.dumps(macros, indent=2), encoding="utf-8")
    return entry


def delete_macro(macro_id: str, store_path: Path = DEFAULT_MACROS_FILE) -> dict:
    """Delete a macro by ID."""
    macros = load_macros(store_path)
    filtered = [m for m in macros if m.get("id") != macro_id]
    if len(filtered) == len(macros):
        raise FileNotFoundError(f"Macro not found: {macro_id}")
    store_path.write_text(json.dumps(filtered, indent=2), encoding="utf-8")
    return {"deleted": macro_id}


def run_macro(macro_id: str, store_path: Path = DEFAULT_MACROS_FILE) -> dict:
    """Execute each step of a saved macro sequentially."""
    macros = load_macros(store_path)
    target = next((m for m in macros if m.get("id") == macro_id), None)
    if not target:
        raise FileNotFoundError(f"Macro not found: {macro_id}")

    results: list[dict] = []
    for idx, step in enumerate(target.get("steps", [])):
        act = str(step.get("action", "")).lower().strip()
        if act == "launch":
            out = win32_windows.launch_app(str(step.get("target", "")), step.get("args"))
        elif act == "hotkey":
            keys = [str(k) for k in step.get("keys", [])]
            win32_input.send_hotkey(keys)
            out = {"keys": keys}
        elif act == "type":
            txt = str(step.get("text", ""))
            win32_input.type_text(txt)
            out = {"typed": len(txt)}
        elif act == "sleep":
            sec = max(0.05, min(10.0, float(step.get("seconds", 0.5))))
            time.sleep(sec)
            out = {"slept": sec}
        elif act == "command":
            out = command_runner.execute_command(
                str(step.get("command", "")),
                shell=str(step.get("shell", "powershell")),
                cwd=step.get("cwd"),
                timeout=int(step.get("timeout", 20)),
            )
        elif act == "volume":
            out = win32_audio_display.set_audio_state(
                volume=step.get("volume"),
                muted=step.get("muted"),
            )
        elif act == "brightness":
            out = win32_audio_display.set_brightness(int(step.get("brightness", 100)))
        elif act == "clipboard":
            count = win32_power_clip.set_clipboard_text(str(step.get("text", "")))
            out = {"copied_chars": count}
        else:
            raise ValueError(f"Unsupported macro step action at index {idx}: {act}")
        results.append({"step": idx, "action": act, "result": out})

    return {"id": macro_id, "name": target["name"], "steps_executed": len(results), "results": results}
