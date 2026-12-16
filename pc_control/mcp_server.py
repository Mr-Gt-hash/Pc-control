"""Zero-dependency MCP (Model Context Protocol) stdio server for Antigravity."""

from __future__ import annotations

import base64
import json
import sys
from typing import Any

from . import (
    command_runner,
    sys_monitor,
    win32_audio_display,
    win32_input,
    win32_power_clip,
    win32_screen,
    win32_windows,
)

SERVER_INFO = {"name": "pc-control-dashboard", "version": "1.0.0"}
PROTOCOL_VERSION = "2024-11-05"

TOOLS = [
    {
        "name": "pc_system_overview",
        "description": "Get Windows PC CPU, RAM, disk, battery, network, GPU, and top processes.",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "pc_screenshot",
        "description": "Capture the Windows desktop screen as a PNG image.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "scale": {"type": "number", "default": 0.75},
                "monitor": {"type": "string", "default": "primary"},
            },
        },
    },
    {
        "name": "pc_mouse_click",
        "description": "Click mouse at optional (x, y) screen pixel coordinates.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "x": {"type": "integer"},
                "y": {"type": "integer"},
                "button": {"type": "string", "enum": ["left", "right", "middle"], "default": "left"},
                "clicks": {"type": "integer", "default": 1},
            },
        },
    },
    {
        "name": "pc_mouse_drag",
        "description": "Drag mouse from (x1, y1) to (x2, y2).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "x1": {"type": "integer"},
                "y1": {"type": "integer"},
                "x2": {"type": "integer"},
                "y2": {"type": "integer"},
                "button": {"type": "string", "enum": ["left", "right"], "default": "left"},
            },
            "required": ["x1", "y1", "x2", "y2"],
        },
    },
    {
        "name": "pc_type_text",
        "description": "Type Unicode text into the active Windows application.",
        "inputSchema": {
            "type": "object",
            "properties": {"text": {"type": "string"}},
            "required": ["text"],
        },
    },
    {
        "name": "pc_hotkey",
        "description": "Send a keyboard shortcut chord, e.g. ['ctrl', 'c'] or ['win', 'd'].",
        "inputSchema": {
            "type": "object",
            "properties": {"keys": {"type": "array", "items": {"type": "string"}}},
            "required": ["keys"],
        },
    },
    {
        "name": "pc_list_windows",
        "description": "List open visible application windows.",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "pc_control_window",
        "description": "Focus, minimize, maximize, restore, or close a window by HWND.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "hwnd": {"type": "integer"},
                "action": {"type": "string", "enum": ["focus", "minimize", "maximize", "restore", "close"]},
            },
            "required": ["hwnd", "action"],
        },
    },
    {
        "name": "pc_launch_app",
        "description": "Launch a preset app ('notepad', 'calc', 'explorer', etc.), executable, or URL.",
        "inputSchema": {
            "type": "object",
            "properties": {"target": {"type": "string"}},
            "required": ["target"],
        },
    },
    {
        "name": "pc_audio_set",
        "description": "Read or set system master volume (0-100) and mute state.",
        "inputSchema": {
            "type": "object",
            "properties": {"volume": {"type": "integer"}, "muted": {"type": "boolean"}},
        },
    },
    {
        "name": "pc_clipboard",
        "description": "Get or set Windows clipboard text.",
        "inputSchema": {
            "type": "object",
            "properties": {"text": {"type": "string", "description": "If omitted, reads clipboard."}},
        },
    },
    {
        "name": "pc_run_command",
        "description": "Run a PowerShell or CMD command on the PC.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "command": {"type": "string"},
                "shell": {"type": "string", "enum": ["powershell", "cmd"], "default": "powershell"},
            },
            "required": ["command"],
        },
    },
]


def _call_tool(name: str, args: dict[str, Any]) -> list[dict[str, Any]]:
    if name == "pc_system_overview":
        return [{"type": "text", "text": json.dumps(sys_monitor.get_system_overview(), indent=2)}]
    if name == "pc_screenshot":
        png, info = win32_screen.capture_screen_png(
            scale=float(args.get("scale", 0.75)),
            monitor=str(args.get("monitor", "primary")),
        )
        return [
            {"type": "image", "data": base64.b64encode(png).decode("ascii"), "mimeType": "image/png"},
            {"type": "text", "text": f"Screen {info.cap_width}x{info.cap_height} origin=({info.cap_left},{info.cap_top})"},
        ]
    if name == "pc_mouse_click":
        win32_input.click_mouse(
            x=args.get("x"),
            y=args.get("y"),
            button=str(args.get("button", "left")),
            clicks=int(args.get("clicks", 1)),
        )
        return [{"type": "text", "text": "ok"}]
    if name == "pc_mouse_drag":
        win32_input.drag_mouse(
            int(args["x1"]),
            int(args["y1"]),
            int(args["x2"]),
            int(args["y2"]),
            button=str(args.get("button", "left")),
        )
        return [{"type": "text", "text": "ok"}]
    if name == "pc_type_text":
        win32_input.type_text(str(args["text"]))
        return [{"type": "text", "text": "ok"}]
    if name == "pc_hotkey":
        win32_input.send_hotkey([str(k) for k in args["keys"]])
        return [{"type": "text", "text": "ok"}]
    if name == "pc_list_windows":
        wins = [w.to_dict() for w in win32_windows.list_windows()]
        return [{"type": "text", "text": json.dumps(wins, indent=2)}]
    if name == "pc_control_window":
        res = win32_windows.control_window(int(args["hwnd"]), str(args["action"]))
        return [{"type": "text", "text": json.dumps(res)}]
    if name == "pc_launch_app":
        res = win32_windows.launch_app(str(args["target"]))
        return [{"type": "text", "text": json.dumps(res)}]
    if name == "pc_audio_set":
        if args.get("volume") is None and args.get("muted") is None:
            res = win32_audio_display.get_audio_state()
        else:
            res = win32_audio_display.set_audio_state(args.get("volume"), args.get("muted"))
        return [{"type": "text", "text": json.dumps(res)}]
    if name == "pc_clipboard":
        if "text" in args and args["text"] is not None:
            n = win32_power_clip.set_clipboard_text(str(args["text"]))
            return [{"type": "text", "text": json.dumps({"copied_chars": n})}]
        return [{"type": "text", "text": win32_power_clip.get_clipboard_text()}]
    if name == "pc_run_command":
        res = command_runner.execute_command(str(args["command"]), shell=str(args.get("shell", "powershell")))
        return [{"type": "text", "text": json.dumps(res, indent=2)}]
    raise ValueError(f"Unknown MCP tool: {name}")


def handle_rpc_message(msg: dict[str, Any]) -> dict[str, Any] | None:
    """Process one JSON-RPC 2.0 MCP message and return response dict (or None for notifications)."""
    method = msg.get("method")
    req_id = msg.get("id")
    params = msg.get("params") or {}

    if method == "notifications/initialized" or req_id is None:
        return None

    try:
        if method == "initialize":
            result = {
                "protocolVersion": PROTOCOL_VERSION,
                "capabilities": {"tools": {}},
                "serverInfo": SERVER_INFO,
            }
        elif method == "ping":
            result = {}
        elif method == "tools/list":
            result = {"tools": TOOLS}
        elif method == "tools/call":
            tool_name = str(params.get("name", ""))
            tool_args = params.get("arguments") or {}
            content = _call_tool(tool_name, tool_args)
            result = {"content": content, "isError": False}
        else:
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "error": {"code": -32601, "message": f"Method not found: {method}"},
            }
        return {"jsonrpc": "2.0", "id": req_id, "result": result}
    except Exception as exc:
        if method == "tools/call":
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {"content": [{"type": "text", "text": str(exc)}], "isError": True},
            }
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "error": {"code": -32000, "message": str(exc)},
        }


def run_mcp_stdio() -> int:
    """Run blocking JSON-RPC stdio loop for MCP clients."""
    for raw_line in sys.stdin:
        line = raw_line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except json.JSONDecodeError as exc:
            resp = {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": str(exc)}}
            sys.stdout.write(json.dumps(resp) + "\n")
            sys.stdout.flush()
            continue
        resp = handle_rpc_message(msg)
        if resp is not None:
            sys.stdout.write(json.dumps(resp) + "\n")
            sys.stdout.flush()
    return 0
