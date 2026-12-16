"""Threaded HTTP server exposing the PC Control Dashboard UI and REST API."""

from __future__ import annotations

import hmac
import json
import mimetypes
import os
import secrets
import threading
from dataclasses import asdict
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, unquote, urlparse

from . import (
    command_runner,
    file_manager,
    macros,
    qr_code,
    sys_monitor,
    win32_audio_display,
    win32_input,
    win32_power_clip,
    win32_screen,
    win32_services,
    win32_windows,
)

STATIC_DIR = Path(__file__).resolve().parent / "static"
MAX_JSON_BODY = 2 * 1024 * 1024
MAX_UPLOAD_BODY = 50 * 1024 * 1024


class DashboardState:
    """Shared thread-safe server configuration and state."""

    def __init__(self, auth_token: str | None = None) -> None:
        self.auth_token = auth_token
        self._lock = threading.Lock()
        self.input_locked = False

    def is_input_locked(self) -> bool:
        with self._lock:
            return self.input_locked

    def set_input_locked(self, locked: bool) -> bool:
        with self._lock:
            self.input_locked = bool(locked)
            return self.input_locked


class DashboardHTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, server_address: tuple[str, int], state: DashboardState) -> None:
        self.state = state
        super().__init__(server_address, DashboardHandler)


class DashboardHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        # Suppress noisy per-request stderr logs unless debugging.
        if os.environ.get("PC_CONTROL_VERBOSE") == "1":
            super().log_message(format, *args)

    @property
    def state(self) -> DashboardState:
        return self.server.state  # type: ignore[attr-defined]

    def _send_bytes(
        self,
        status: int,
        data: bytes,
        content_type: str,
        extra_headers: dict[str, str] | None = None,
    ) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        if extra_headers:
            for k, v in extra_headers.items():
                self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(data)

    def _send_json(self, status: int, payload: Any) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self._send_bytes(status, body, "application/json; charset=utf-8")

    def _send_error_json(self, status: int, message: str) -> None:
        self._send_json(status, {"ok": False, "error": message})

    def _check_auth(self, query: dict[str, list[str]]) -> bool:
        expected = self.state.auth_token
        if not expected:
            return True
        provided = self.headers.get("X-Auth-Token") or (query.get("token", [""])[0])
        if not provided:
            return False
        return hmac.compare_digest(provided, expected)

    def _read_body(self, limit: int = MAX_JSON_BODY) -> bytes:
        raw_len = self.headers.get("Content-Length")
        if not raw_len:
            return b""
        length = int(raw_len)
        if length < 0 or length > limit:
            raise ValueError(f"Request body exceeds limit ({limit} bytes)")
        return self.rfile.read(length)

    def _read_json(self) -> dict[str, Any]:
        raw = self._read_body(MAX_JSON_BODY)
        if not raw:
            return {}
        data = json.loads(raw.decode("utf-8"))
        if not isinstance(data, dict):
            raise ValueError("JSON body must be an object")
        return data

    def _serve_static(self, rel_path: str) -> None:
        clean = rel_path.lstrip("/") or "index.html"
        target = (STATIC_DIR / clean).resolve()
        if not str(target).startswith(str(STATIC_DIR.resolve())) or not target.is_file():
            self._send_error_json(HTTPStatus.NOT_FOUND, "Static asset not found")
            return
        mime, _ = mimetypes.guess_type(str(target))
        content_type = mime or "application/octet-stream"
        if content_type.startswith("text/") or content_type == "application/javascript":
            content_type += "; charset=utf-8"
        self._send_bytes(HTTPStatus.OK, target.read_bytes(), content_type)

    def do_HEAD(self) -> None:
        self.do_GET()

    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        path = parsed.path
        query = parse_qs(parsed.query)

        if path == "/" or path == "/index.html":
            self._serve_static("index.html")
            return
        if path.startswith("/static/"):
            self._serve_static(path[len("/static/") :])
            return

        if path == "/api/health":
            self._send_json(
                HTTPStatus.OK,
                {
                    "ok": True,
                    "auth_required": bool(self.state.auth_token),
                    "input_locked": self.state.is_input_locked(),
                },
            )
            return

        if not path.startswith("/api/"):
            self._send_error_json(HTTPStatus.NOT_FOUND, "Not found")
            return

        if not self._check_auth(query):
            self._send_error_json(HTTPStatus.UNAUTHORIZED, "Invalid or missing auth token")
            return

        try:
            self._handle_api_get(path, query)
        except PermissionError as exc:
            self._send_error_json(HTTPStatus.FORBIDDEN, str(exc))
        except FileNotFoundError as exc:
            self._send_error_json(HTTPStatus.NOT_FOUND, str(exc))
        except (ValueError, NotADirectoryError) as exc:
            self._send_error_json(HTTPStatus.BAD_REQUEST, str(exc))
        except Exception as exc:
            self._send_error_json(HTTPStatus.INTERNAL_SERVER_ERROR, str(exc))

    def _handle_api_get(self, path: str, query: dict[str, list[str]]) -> None:
        if path == "/api/system/overview":
            data = sys_monitor.get_system_overview()
            data["audio"] = win32_audio_display.get_audio_state()
            data["input_locked"] = self.state.is_input_locked()
            self._send_json(HTTPStatus.OK, {"ok": True, "data": data})
            return

        if path == "/api/audio":
            self._send_json(HTTPStatus.OK, {"ok": True, "audio": win32_audio_display.get_audio_state()})
            return

        if path == "/api/display/brightness":
            self._send_json(HTTPStatus.OK, {"ok": True, "display": win32_audio_display.get_brightness()})
            return

        if path == "/api/clipboard":
            self._send_json(HTTPStatus.OK, {"ok": True, "text": win32_power_clip.get_clipboard_text()})
            return

        if path == "/api/screen/monitors":
            self._send_json(HTTPStatus.OK, {"ok": True, "monitors": win32_screen.list_monitors()})
            return

        if path == "/api/system/processes":
            search = query.get("search", [""])[0]
            limit = int(query.get("limit", ["80"])[0])
            procs = sys_monitor.list_processes(limit=limit, search=search)
            self._send_json(HTTPStatus.OK, {"ok": True, "processes": procs})
            return

        if path == "/api/screen/info":
            info = win32_screen.get_screen_info()
            self._send_json(HTTPStatus.OK, {"ok": True, "screen": asdict(info)})
            return

        if path == "/api/screen/capture":
            scale = float(query.get("scale", ["0.75"])[0])
            virtual = query.get("virtual", ["0"])[0] in ("1", "true", "yes")
            monitor = query.get("monitor", ["primary"])[0]
            png_bytes, info = win32_screen.capture_screen_png(scale=scale, virtual=virtual, monitor=monitor)
            headers = {
                "X-Screen-Width": str(info.width),
                "X-Screen-Height": str(info.height),
                "X-Capture-Left": str(info.cap_left),
                "X-Capture-Top": str(info.cap_top),
                "X-Capture-Width": str(info.cap_width),
                "X-Capture-Height": str(info.cap_height),
                "X-Virtual-Left": str(info.virtual_left),
                "X-Virtual-Top": str(info.virtual_top),
                "X-Virtual-Width": str(info.virtual_width),
                "X-Virtual-Height": str(info.virtual_height),
                "X-Cursor-X": str(info.cursor_x),
                "X-Cursor-Y": str(info.cursor_y),
            }
            self._send_bytes(HTTPStatus.OK, png_bytes, "image/png", extra_headers=headers)
            return

        if path == "/api/windows":
            windows = [w.to_dict() for w in win32_windows.list_windows()]
            presets = [{"id": k, "label": v["label"]} for k, v in win32_windows.APP_PRESETS.items()]
            self._send_json(HTTPStatus.OK, {"ok": True, "windows": windows, "presets": presets})
            return

        if path == "/api/files/locations":
            self._send_json(HTTPStatus.OK, {"ok": True, "locations": file_manager.get_quick_locations()})
            return

        if path == "/api/files/list":
            dir_path = query.get("path", [None])[0]
            listing = file_manager.list_directory(dir_path)
            self._send_json(HTTPStatus.OK, {"ok": True, **listing})
            return

        if path == "/api/files/preview":
            file_path = query.get("path", [""])[0]
            if not file_path:
                raise ValueError("Missing path parameter")
            preview = file_manager.read_text_preview(file_path)
            self._send_json(HTTPStatus.OK, {"ok": True, **preview})
            return

        if path == "/api/files/download":
            file_path = query.get("path", [""])[0]
            if not file_path:
                raise ValueError("Missing path parameter")
            target = Path(file_path).resolve()
            if not target.is_file():
                raise FileNotFoundError(f"File not found: {target}")
            mime, _ = mimetypes.guess_type(str(target))
            safe_name = target.name.replace('"', "_")
            self._send_bytes(
                HTTPStatus.OK,
                target.read_bytes(),
                mime or "application/octet-stream",
                extra_headers={"Content-Disposition": f'attachment; filename="{safe_name}"'},
            )
            return

        if path == "/api/terminal/history":
            self._send_json(HTTPStatus.OK, {"ok": True, "history": command_runner.get_command_history()})
            return

        if path == "/api/services":
            search = query.get("search", [""])[0]
            status = query.get("status", [""])[0]
            limit = int(query.get("limit", ["120"])[0])
            svcs = win32_services.list_services(search=search, status=status, limit=limit)
            self._send_json(HTTPStatus.OK, {"ok": True, "services": svcs})
            return

        if path == "/api/startup":
            self._send_json(HTTPStatus.OK, {"ok": True, "items": win32_services.list_startup_items()})
            return

        if path == "/api/tasks":
            search = query.get("search", [""])[0]
            limit = int(query.get("limit", ["80"])[0])
            self._send_json(HTTPStatus.OK, {"ok": True, "tasks": win32_services.list_scheduled_tasks(search=search, limit=limit)})
            return

        if path == "/api/macros":
            self._send_json(HTTPStatus.OK, {"ok": True, "macros": macros.load_macros()})
            return

        if path == "/api/mobile/qr":
            bound_host, bound_port = self.server.server_address[:2]  # type: ignore[attr-defined]
            ips = sys_monitor.get_lan_ips()
            token_q = f"?token={self.state.auth_token}" if self.state.auth_token else ""
            lan_urls = [f"http://{ip}:{bound_port}/{token_q}" for ip in ips]
            primary_url = lan_urls[0] if lan_urls else f"http://127.0.0.1:{bound_port}/{token_q}"
            svg = qr_code.generate_qr_svg(primary_url)
            self._send_json(
                HTTPStatus.OK,
                {
                    "ok": True,
                    "url": primary_url,
                    "lan_urls": lan_urls,
                    "bound_host": bound_host,
                    "port": bound_port,
                    "lan_enabled": bound_host == "0.0.0.0",
                    "svg": svg,
                },
            )
            return

        self._send_error_json(HTTPStatus.NOT_FOUND, f"Unknown API endpoint: {path}")

    def do_POST(self) -> None:
        parsed = urlparse(self.path)
        path = parsed.path
        query = parse_qs(parsed.query)

        if not path.startswith("/api/"):
            self._send_error_json(HTTPStatus.NOT_FOUND, "Not found")
            return

        if not self._check_auth(query):
            self._send_error_json(HTTPStatus.UNAUTHORIZED, "Invalid or missing auth token")
            return

        try:
            self._handle_api_post(path, query)
        except PermissionError as exc:
            self._send_error_json(HTTPStatus.FORBIDDEN, str(exc))
        except (FileNotFoundError,) as exc:
            self._send_error_json(HTTPStatus.NOT_FOUND, str(exc))
        except (ValueError, FileExistsError, NotADirectoryError, json.JSONDecodeError) as exc:
            self._send_error_json(HTTPStatus.BAD_REQUEST, str(exc))
        except Exception as exc:
            self._send_error_json(HTTPStatus.INTERNAL_SERVER_ERROR, str(exc))

    def _require_unlocked_input(self) -> None:
        if self.state.is_input_locked():
            raise PermissionError("Remote input is currently locked by Emergency Lock")

    def _handle_api_post(self, path: str, query: dict[str, list[str]]) -> None:
        if path == "/api/files/upload":
            dest_dir = query.get("dir", [""])[0]
            filename = unquote(query.get("filename", [""])[0])
            if not dest_dir or not filename:
                raise ValueError("Missing dir or filename query parameter")
            raw = self._read_body(MAX_UPLOAD_BODY)
            res = file_manager.save_upload(dest_dir, filename, raw)
            self._send_json(HTTPStatus.OK, {"ok": True, **res})
            return

        body = self._read_json()

        if path == "/api/input/lock":
            locked = self.state.set_input_locked(bool(body.get("locked", False)))
            self._send_json(HTTPStatus.OK, {"ok": True, "input_locked": locked})
            return

        if path == "/api/input/mouse/move":
            self._require_unlocked_input()
            win32_input.move_mouse(int(body["x"]), int(body["y"]))
            self._send_json(HTTPStatus.OK, {"ok": True})
            return

        if path == "/api/input/mouse/click":
            self._require_unlocked_input()
            x = int(body["x"]) if body.get("x") is not None else None
            y = int(body["y"]) if body.get("y") is not None else None
            button = str(body.get("button", "left"))
            clicks = int(body.get("clicks", 1))
            win32_input.click_mouse(x=x, y=y, button=button, clicks=clicks)
            self._send_json(HTTPStatus.OK, {"ok": True})
            return

        if path == "/api/input/mouse/scroll":
            self._require_unlocked_input()
            delta = int(body.get("delta", -120))
            x = int(body["x"]) if body.get("x") is not None else None
            y = int(body["y"]) if body.get("y") is not None else None
            win32_input.scroll_mouse(delta=delta, x=x, y=y)
            self._send_json(HTTPStatus.OK, {"ok": True})
            return

        if path == "/api/input/mouse/drag":
            self._require_unlocked_input()
            win32_input.drag_mouse(
                int(body["x1"]),
                int(body["y1"]),
                int(body["x2"]),
                int(body["y2"]),
                button=str(body.get("button", "left")),
            )
            self._send_json(HTTPStatus.OK, {"ok": True})
            return

        if path == "/api/input/keyboard/type":
            self._require_unlocked_input()
            text = str(body.get("text", ""))
            interval = float(body.get("interval", 0.0))
            win32_input.type_text(text, interval=interval)
            self._send_json(HTTPStatus.OK, {"ok": True, "typed": len(text)})
            return

        if path == "/api/input/keyboard/hotkey":
            self._require_unlocked_input()
            keys = body.get("keys")
            if not isinstance(keys, list) or not keys:
                raise ValueError("keys must be a non-empty list of key names")
            win32_input.send_hotkey([str(k) for k in keys])
            self._send_json(HTTPStatus.OK, {"ok": True, "keys": keys})
            return

        if path == "/api/input/system/lock":
            ok = win32_input.lock_workstation()
            self._send_json(HTTPStatus.OK, {"ok": ok})
            return

        if path == "/api/system/processes/kill":
            pid = int(body["pid"])
            res = sys_monitor.kill_process(pid)
            self._send_json(HTTPStatus.OK, {"ok": True, **res})
            return

        if path == "/api/windows/control":
            hwnd = int(body["hwnd"])
            action = str(body["action"])
            res = win32_windows.control_window(hwnd, action)
            self._send_json(HTTPStatus.OK, {"ok": True, **res})
            return

        if path == "/api/apps/launch":
            target = str(body.get("target", ""))
            args = body.get("args")
            arg_list = [str(a) for a in args] if isinstance(args, list) else None
            res = win32_windows.launch_app(target, args=arg_list)
            self._send_json(HTTPStatus.OK, {"ok": True, **res})
            return

        if path == "/api/files/mkdir":
            res = file_manager.create_folder(str(body["parent"]), str(body["name"]))
            self._send_json(HTTPStatus.OK, {"ok": True, **res})
            return

        if path == "/api/files/rename":
            res = file_manager.rename_item(str(body["path"]), str(body["new_name"]))
            self._send_json(HTTPStatus.OK, {"ok": True, **res})
            return

        if path == "/api/files/delete":
            recycle = bool(body.get("recycle", True))
            res = file_manager.delete_item(str(body["path"]), recycle=recycle)
            self._send_json(HTTPStatus.OK, {"ok": True, **res})
            return

        if path == "/api/files/open_explorer":
            res = file_manager.open_in_explorer(str(body["path"]))
            self._send_json(HTTPStatus.OK, {"ok": True, **res})
            return

        if path == "/api/terminal/run":
            res = command_runner.execute_command(
                command=str(body.get("command", "")),
                shell=str(body.get("shell", "powershell")),
                cwd=body.get("cwd"),
                timeout=int(body.get("timeout", 30)),
            )
            self._send_json(HTTPStatus.OK, {"ok": True, "result": res})
            return

        if path == "/api/audio":
            audio = win32_audio_display.set_audio_state(
                volume=body.get("volume"),
                muted=body.get("muted"),
            )
            self._send_json(HTTPStatus.OK, {"ok": True, "audio": audio})
            return

        if path == "/api/display/brightness":
            disp = win32_audio_display.set_brightness(int(body["brightness"]))
            self._send_json(HTTPStatus.OK, {"ok": True, "display": disp})
            return

        if path == "/api/clipboard":
            count = win32_power_clip.set_clipboard_text(str(body.get("text", "")))
            self._send_json(HTTPStatus.OK, {"ok": True, "copied_chars": count})
            return

        if path == "/api/power":
            res = win32_power_clip.power_action(
                action=str(body["action"]),
                delay_seconds=int(body.get("delay_seconds", 5)),
            )
            self._send_json(HTTPStatus.OK, {"ok": True, **res})
            return

        if path == "/api/services/control":
            res = win32_services.control_service(str(body["name"]), str(body["action"]))
            self._send_json(HTTPStatus.OK, {"ok": True, **res})
            return

        if path == "/api/tasks/run":
            res = win32_services.run_scheduled_task(str(body["name"]))
            self._send_json(HTTPStatus.OK, {"ok": True, **res})
            return

        if path == "/api/macros/save":
            entry = macros.save_macro(body)
            self._send_json(HTTPStatus.OK, {"ok": True, "macro": entry})
            return

        if path == "/api/macros/delete":
            res = macros.delete_macro(str(body["id"]))
            self._send_json(HTTPStatus.OK, {"ok": True, **res})
            return

        if path == "/api/macros/run":
            res = macros.run_macro(str(body["id"]))
            self._send_json(HTTPStatus.OK, {"ok": True, **res})
            return

        self._send_error_json(HTTPStatus.NOT_FOUND, f"Unknown API endpoint: {path}")


def create_server(
    host: str = "127.0.0.1",
    port: int = 8765,
    auth_token: str | None = None,
    generate_token: bool = True,
) -> tuple[DashboardHTTPServer, str | None]:
    """Create and configure a DashboardHTTPServer instance."""
    token = auth_token if auth_token is not None else (secrets.token_urlsafe(24) if generate_token else None)
    state = DashboardState(auth_token=token)
    server = DashboardHTTPServer((host, port), state)
    return server, token
