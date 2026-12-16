# PC Control Dashboard

A zero-dependency Python 3.12 + Win32 local web dashboard (and optional MCP stdio server) to monitor and control a Windows PC from your browser or phone.

## Key Features

- **Monitor & Hardware**: Live CPU, RAM, disks, battery, network throughput, LAN IP/SSID, GPU stats, volume/mute, screen brightness, and process manager.
- **Screen, Input & Clipboard**: Multi-monitor screen capture, click/drag-and-drop on canvas, direct keyboard capture, hotkeys, and two-way clipboard sync.
- **Apps & Windows**: Quick-launch presets, custom app/URL launcher, and window controls (focus, minimize, maximize, restore, close).
- **Macros & Services**: Multi-step automation macros (`macros.json`), Windows Services (start/stop/restart), Startup Apps, and Scheduled Tasks.
- **File Explorer & Terminal**: Browse drives, preview/upload/download/rename/recycle files, and run PowerShell or CMD commands.
- **Power & Mobile QR**: Lock, sleep, hibernate, sign out, restart/shutdown timer, plus a QR code for phone control over Wi-Fi.
- **Security**: Binds to `127.0.0.1` by default, enforces a per-session auth token, and includes an Input Lock toggle.

## Quick Start

```powershell
python main.py
```

Or double-click `start_dashboard.bat` / run `.\start_dashboard.ps1`.

### CLI Options

- `--lan` — Bind to `0.0.0.0` for phone/LAN access via the Mobile QR modal
- `--port 8765` — Custom port (default: `8765`)
- `--no-open` — Start without auto-opening a browser tab
- `--no-auth` — Disable session token check
- `--mcp` — Run as an Antigravity MCP stdio server

## Project Structure

- `main.py` — CLI entry point (`HTTP` dashboard or `--mcp` stdio server)
- `pc_control/` — Win32 backend modules, HTTP server, MCP server, and `static/` UI
- `tests/` — Unit and HTTP API integration tests

## Tests

```powershell
python -m unittest discover -s tests -v
```
