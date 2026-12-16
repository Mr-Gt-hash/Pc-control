"""Unit and HTTP API integration tests for the PC Control Dashboard."""

from __future__ import annotations

import json
import os
import struct
import tempfile
import threading
import unittest
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import quote
from urllib.request import ProxyHandler, Request, build_opener

from pc_control import (
    command_runner,
    file_manager,
    macros,
    mcp_server,
    qr_code,
    sys_monitor,
    win32_audio_display,
    win32_input,
    win32_power_clip,
    win32_screen,
    win32_services,
)
from pc_control.server import create_server


class TestScreenAndInput(unittest.TestCase):
    def test_bgra_to_png_produces_valid_png(self) -> None:
        bgra = bytes([255, 0, 0, 255] * 4)
        png = win32_screen.bgra_to_png(bgra, 2, 2)
        self.assertTrue(png.startswith(b"\x89PNG\r\n\x1a\n"))
        self.assertIn(b"IHDR", png)
        self.assertIn(b"IDAT", png)
        self.assertTrue(png.endswith(b"IEND\xaeB`\x82"))
        width, height = struct.unpack("!II", png[16:24])
        self.assertEqual((width, height), (2, 2))

    def test_screen_info_and_monitors(self) -> None:
        info = win32_screen.get_screen_info()
        self.assertGreater(info.width, 0)
        self.assertGreater(info.height, 0)
        mons = win32_screen.list_monitors()
        self.assertGreaterEqual(len(mons), 1)

    def test_resolve_vk_and_validation(self) -> None:
        self.assertEqual(win32_input.resolve_vk("ctrl"), 0x11)
        self.assertEqual(win32_input.resolve_vk("enter"), 0x0D)
        self.assertEqual(win32_input.resolve_vk("a"), ord("A"))
        with self.assertRaises(ValueError):
            win32_input.resolve_vk("not_a_real_key_name")
        with self.assertRaises(ValueError):
            win32_input.click_mouse(button="invalid")
        with self.assertRaises(ValueError):
            win32_input.drag_mouse(0, 0, 10, 10, button="middle")


class TestSystemAndHardware(unittest.TestCase):
    def test_overview_metrics(self) -> None:
        overview = sys_monitor.get_system_overview()
        self.assertIn("hostname", overview)
        self.assertGreaterEqual(overview["cpu_percent"], 0.0)
        self.assertLessEqual(overview["cpu_percent"], 100.0)
        self.assertGreater(overview["memory"]["total_bytes"], 0)
        self.assertGreater(len(overview["disks"]), 0)
        self.assertGreater(len(overview["top_processes"]), 0)
        self.assertIn("battery", overview)
        self.assertIn("network", overview)
        self.assertIn("gpus", overview)

    def test_audio_brightness_and_power_validation(self) -> None:
        audio = win32_audio_display.get_audio_state()
        self.assertIn("supported", audio)
        bright = win32_audio_display.get_brightness()
        self.assertIn("supported", bright)
        with self.assertRaises(ValueError):
            win32_power_clip.power_action("self_destruct")

    def test_clipboard_roundtrip(self) -> None:
        prev = win32_power_clip.get_clipboard_text()
        self.assertIsInstance(prev, str)
        try:
            n = win32_power_clip.set_clipboard_text("pc-control-clip-test-123")
            self.assertEqual(n, len("pc-control-clip-test-123"))
            self.assertEqual(win32_power_clip.get_clipboard_text(), "pc-control-clip-test-123")
            win32_power_clip.set_clipboard_text(prev)
        except PermissionError:
            # Restricted headless/sandbox job objects block UIPI clipboard writes.
            pass

    def test_kill_process_blocks_protected_pids(self) -> None:
        with self.assertRaises(ValueError):
            sys_monitor.kill_process(4)
        with self.assertRaises(ValueError):
            sys_monitor.kill_process(os.getpid())


class TestServicesMacrosQRAndMCP(unittest.TestCase):
    def test_services_startup_and_tasks(self) -> None:
        svcs = win32_services.list_services(limit=10)
        self.assertGreater(len(svcs), 0)
        startup = win32_services.list_startup_items()
        self.assertIsInstance(startup, list)
        try:
            tasks = win32_services.list_scheduled_tasks(limit=10)
            self.assertIsInstance(tasks, list)
        except RuntimeError:
            # Task Scheduler RPC may be unreachable inside isolated sandbox sessions.
            pass
        with self.assertRaises(ValueError):
            win32_services.control_service("bad;name", "start")

    def test_macros_lifecycle(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = Path(tmp) / "macros.json"
            seeded = macros.load_macros(store)
            self.assertGreaterEqual(len(seeded), 3)

            saved = macros.save_macro(
                {
                    "name": "Echo Test",
                    "description": "Runs echo",
                    "steps": [{"action": "command", "shell": "cmd", "command": "echo macro_ok"}],
                },
                store_path=store,
            )
            res = macros.run_macro(saved["id"], store_path=store)
            self.assertEqual(res["steps_executed"], 1)
            self.assertIn("macro_ok", res["results"][0]["result"]["stdout"])
            macros.delete_macro(saved["id"], store_path=store)

    def test_qr_svg_generation(self) -> None:
        svg = qr_code.generate_qr_svg("http://192.168.1.50:8765/?token=abc123")
        self.assertTrue(svg.startswith("<svg"))
        self.assertIn("<rect", svg)
        with self.assertRaises(ValueError):
            qr_code.generate_qr_svg("x" * 200)

    def test_mcp_rpc_handlers(self) -> None:
        init = mcp_server.handle_rpc_message({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}})
        self.assertEqual(init["result"]["serverInfo"]["name"], "pc-control-dashboard")

        listed = mcp_server.handle_rpc_message({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}})
        tool_names = {t["name"] for t in listed["result"]["tools"]}
        self.assertIn("pc_screenshot", tool_names)
        self.assertIn("pc_system_overview", tool_names)

        call = mcp_server.handle_rpc_message(
            {
                "jsonrpc": "2.0",
                "id": 3,
                "method": "tools/call",
                "params": {"name": "pc_run_command", "arguments": {"command": "echo mcp_ok", "shell": "cmd"}},
            }
        )
        self.assertFalse(call["result"]["isError"])
        self.assertIn("mcp_ok", call["result"]["content"][0]["text"])


class TestFileManagerAndRunner(unittest.TestCase):
    def test_file_lifecycle(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            mk = file_manager.create_folder(tmp, "demo")
            demo_dir = Path(mk["created"])
            self.assertTrue(demo_dir.is_dir())

            up = file_manager.save_upload(str(demo_dir), "../../hello.txt", b"hello world")
            saved = Path(up["saved"])
            self.assertEqual(saved.parent, demo_dir)
            self.assertEqual(saved.read_bytes(), b"hello world")

            prev = file_manager.read_text_preview(str(saved))
            self.assertFalse(prev["is_binary"])
            self.assertEqual(prev["content"], "hello world")

            ren = file_manager.rename_item(str(saved), "renamed.txt")
            renamed = Path(ren["new_path"])
            self.assertTrue(renamed.is_file())

            listing = file_manager.list_directory(str(demo_dir))
            self.assertEqual([e["name"] for e in listing["entries"]], ["renamed.txt"])

            file_manager.delete_item(str(renamed), recycle=False)
            self.assertFalse(renamed.exists())

    def test_command_runner(self) -> None:
        res = command_runner.execute_command("Write-Output 'ok-123'", shell="powershell", timeout=15)
        self.assertEqual(res["returncode"], 0)
        self.assertIn("ok-123", res["stdout"])
        self.assertGreaterEqual(len(command_runner.get_command_history()), 1)


class TestDashboardHTTPServer(unittest.TestCase):
    def setUp(self) -> None:
        self.server, self.token = create_server(host="127.0.0.1", port=0, auth_token="test-secret-token")
        self.port = self.server.server_address[1]
        self.base_url = f"http://127.0.0.1:{self.port}"
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.opener = build_opener(ProxyHandler({}))

    def tearDown(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=3)

    def _req(self, path: str, method: str = "GET", payload: dict | None = None, token: str | None = None):
        headers = {"Connection": "close"}
        if token is not None:
            headers["X-Auth-Token"] = token
        data = None
        if payload is not None:
            headers["Content-Type"] = "application/json"
            data = json.dumps(payload).encode("utf-8")
        req = Request(f"{self.base_url}{path}", data=data, headers=headers, method=method)
        with self.opener.open(req, timeout=10) as resp:
            return resp.status, resp.read(), dict(resp.headers)

    def test_static_and_auth_enforcement(self) -> None:
        status, body, _ = self._req("/")
        self.assertEqual(status, 200)
        self.assertIn(b"PC Control Center", body)

        status, css_body, _ = self._req("/static/style.css")
        self.assertEqual(status, 200)
        self.assertIn(b"--accent", css_body)

        status, js_body, _ = self._req("/static/app.js")
        self.assertEqual(status, 200)
        self.assertIn(b"refreshOverview", js_body)

        status, body, _ = self._req("/api/health")
        self.assertEqual(status, 200)
        self.assertTrue(json.loads(body)["auth_required"])

        with self.assertRaises(HTTPError) as ctx:
            self._req("/api/system/overview")
        self.assertEqual(ctx.exception.code, 401)

    def test_authenticated_endpoints(self) -> None:
        status, body, _ = self._req("/api/system/overview", token=self.token)
        self.assertEqual(status, 200)
        data = json.loads(body)
        self.assertTrue(data["ok"])
        self.assertIn("memory", data["data"])
        self.assertIn("audio", data["data"])

        for ep in ("/api/audio", "/api/display/brightness", "/api/clipboard", "/api/screen/monitors", "/api/windows", "/api/macros", "/api/services", "/api/startup", "/api/mobile/qr"):
            st, b, _ = self._req(ep, token=self.token)
            self.assertEqual(st, 200, f"{ep} failed")
            self.assertTrue(json.loads(b)["ok"])

        status, png_body, png_headers = self._req("/api/screen/capture?scale=0.5&monitor=primary", token=self.token)
        self.assertEqual(status, 200)
        self.assertTrue(png_body.startswith(b"\x89PNG\r\n\x1a\n"))
        self.assertIn("X-Capture-Width", png_headers)

        # Emergency input lock blocks input calls with 403
        status, body, _ = self._req("/api/input/lock", method="POST", payload={"locked": True}, token=self.token)
        self.assertEqual(status, 200)
        self.assertTrue(json.loads(body)["input_locked"])

        with self.assertRaises(HTTPError) as ctx:
            self._req("/api/input/mouse/move", method="POST", payload={"x": 10, "y": 10}, token=self.token)
        self.assertEqual(ctx.exception.code, 403)

        self._req("/api/input/lock", method="POST", payload={"locked": False}, token=self.token)

        # Terminal run via API
        status, body, _ = self._req(
            "/api/terminal/run",
            method="POST",
            payload={"command": "echo api_works", "shell": "cmd"},
            token=self.token,
        )
        self.assertEqual(status, 200)
        term_data = json.loads(body)
        self.assertIn("api_works", term_data["result"]["stdout"])

        # File upload & download via API
        with tempfile.TemporaryDirectory() as tmp:
            upload_url = f"/api/files/upload?dir={quote(tmp)}&filename=probe.txt"
            req = Request(
                f"{self.base_url}{upload_url}",
                data=b"probe-bytes",
                headers={"X-Auth-Token": self.token, "Connection": "close"},
                method="POST",
            )
            with self.opener.open(req, timeout=10) as resp:
                self.assertEqual(resp.status, 200)

            dl_path = quote(str(Path(tmp) / "probe.txt"))
            status, dl_body, _ = self._req(f"/api/files/download?path={dl_path}", token=self.token)
            self.assertEqual(status, 200)
            self.assertEqual(dl_body, b"probe-bytes")


if __name__ == "__main__":
    unittest.main()
