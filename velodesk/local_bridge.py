"""Local HTTP API + Static UI server backing Ultimate Vision Desktop App."""

from __future__ import annotations

import asyncio
import os
import secrets
import socket
import subprocess
import time
from pathlib import Path
from typing import Any, Dict, Optional
from urllib.parse import urlparse

import aiohttp
from aiohttp import WSMsgType, web

from velodesk import __app_name__, __version__
from velodesk.capture import list_monitors
from velodesk.config import (
    AppConfig,
    DEFAULT_RELAY_PORT,
    DEFAULT_UI_PORT,
    STREAM_PRESETS,
    format_device_id,
)
from velodesk.gpu_probe import get_system_report
from velodesk.host_service import DOWNLOADS_DIR, HostService
from velodesk.internet_tunnel import InternetTunnelManager
from velodesk.paths import get_ui_dir
from velodesk.protocol import enable_tcp_nodelay
from velodesk.relay_server import VeloDeskRelayServer


def _is_port_free(port: int, host: str = "127.0.0.1") -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(0.2)
        return s.connect_ex((host, port)) != 0


class UltimateVisionCore:
    """Coordinates Host Service, Zero-Config Internet Tunnel, embedded Relay, and Local Desktop UI Server."""

    def __init__(
        self,
        ui_port: int = DEFAULT_UI_PORT,
        start_local_relay: bool = True,
        enable_internet_tunnel: bool | None = None,
    ) -> None:
        self.config = AppConfig.load()
        self.ui_port = ui_port
        self.start_local_relay = start_local_relay
        self._tunnel_override = enable_internet_tunnel

        self.relay: Optional[VeloDeskRelayServer] = None
        self.host_service = HostService(self.config)
        self.tunnel = InternetTunnelManager(
            local_port=self.config.host_port,
            on_change=self._on_tunnel_change,
        )
        self._local_downloads: Dict[str, Dict[str, Any]] = {}
        self._proxy_http: Optional[aiohttp.ClientSession] = None
        self._ui_app = web.Application(client_max_size=128 * 1024 * 1024)
        self._ui_runner: Optional[web.AppRunner] = None
        self._setup_routes()

    def _on_tunnel_change(self) -> None:
        self.host_service.set_tunnel_wss(self.tunnel.public_url)

    def _setup_routes(self) -> None:
        r = self._ui_app.router
        ui_dir = get_ui_dir()
        r.add_get("/", self._serve_index)
        r.add_get("/favicon.png", self._serve_favicon)
        r.add_get("/api/state", self._api_state)
        r.add_get("/api/system", self._api_system)
        r.add_post("/api/password/rotate", self._api_rotate_password)
        r.add_post("/api/password/personal", self._api_set_personal_password)
        r.add_post("/api/settings", self._api_update_settings)
        r.add_post("/api/connections", self._api_save_connection)
        r.add_post("/api/connections/pin", self._api_pin_connection)
        r.add_post("/api/connections/delete", self._api_delete_connection)
        r.add_post("/api/control-toggle", self._api_control_toggle)
        r.add_post("/api/internet-toggle", self._api_internet_toggle)
        r.add_post("/api/local-save/start", self._api_local_save_start)
        r.add_post("/api/local-save/chunk/{fid}", self._api_local_save_chunk)
        r.add_post("/api/local-save/end", self._api_local_save_end)
        r.add_post("/api/open-downloads", self._api_open_downloads)
        r.add_get("/api/dir/lookup/{device_id}", self._api_dir_lookup)
        r.add_post("/api/dir/offer/{device_id}", self._api_dir_offer)
        r.add_get("/api/dir/answer/{call_id}", self._api_dir_answer)
        r.add_get("/ws-proxy", self._handle_ws_proxy)
        r.add_static("/assets", ui_dir, show_index=False)

    async def start(self) -> int:
        self._proxy_http = aiohttp.ClientSession()
        # Start embedded local Directory/Relay ONLY if directory_url (or enabled relay_url) explicitly points to localhost
        if self.start_local_relay:
            local_ports: set[int] = set()
            check_urls = [self.config.directory_url]
            if self.config.relay_enabled:
                check_urls.append(self.config.relay_url)
            for u in check_urls:
                if not u:
                    continue
                parsed = urlparse(u)
                if parsed.hostname in ("127.0.0.1", "localhost", "0.0.0.0"):
                    local_ports.add(parsed.port or DEFAULT_RELAY_PORT)
            for rport in local_ports:
                if _is_port_free(rport):
                    self.relay = VeloDeskRelayServer(host="0.0.0.0", port=rport)
                    await self.relay.start()
                    break

        await self.host_service.start()

        want_tunnel = self.config.internet_tunnel_enabled if self._tunnel_override is None else self._tunnel_override
        if want_tunnel:
            await self.tunnel.start()

        port = self.ui_port
        while not _is_port_free(port):
            port += 1
        self.ui_port = port

        self._ui_runner = web.AppRunner(self._ui_app, access_log=None)
        await self._ui_runner.setup()
        site = web.TCPSite(self._ui_runner, "127.0.0.1", self.ui_port)
        await site.start()
        return self.ui_port

    async def stop(self) -> None:
        await self.tunnel.stop()
        await self.host_service.stop()
        if self.relay is not None:
            await self.relay.stop()
            self.relay = None
        if self._ui_runner is not None:
            await self._ui_runner.cleanup()
            self._ui_runner = None
        if self._proxy_http is not None:
            await self._proxy_http.close()
            self._proxy_http = None
        for entry in self._local_downloads.values():
            try:
                entry["fh"].close()
            except Exception:
                pass
        self._local_downloads.clear()

    async def _serve_index(self, _request: web.Request) -> web.FileResponse:
        return web.FileResponse(get_ui_dir() / "index.html")

    async def _serve_favicon(self, _request: web.Request) -> web.FileResponse:
        return web.FileResponse(get_ui_dir() / "favicon.png")

    async def _api_state(self, _request: web.Request) -> web.Response:
        st = self.host_service.get_status()
        st["app_name"] = __app_name__
        st["formatted_id"] = format_device_id(st["device_id"])
        st["version"] = __version__
        st["embedded_relay_running"] = bool(self.relay and self.relay.running)
        st["internet_tunnel_enabled"] = self.config.internet_tunnel_enabled
        st["internet_tunnel"] = self.tunnel.get_info()
        st["presets"] = STREAM_PRESETS
        st["default_preset"] = self.config.default_preset
        st["preferred_encoder"] = self.config.preferred_encoder
        st["preferred_capture"] = self.config.preferred_capture
        st["saved_connections"] = self.config.saved_connections
        st["downloads_dir"] = str(DOWNLOADS_DIR)
        st["monitors"] = [
            {"index": m.index, "name": m.name, "width": m.width, "height": m.height}
            for m in list_monitors()
        ]
        return web.json_response(st)

    async def _api_system(self, request: web.Request) -> web.Response:
        refresh = request.query.get("refresh") == "1"
        loop = asyncio.get_running_loop()
        report = await loop.run_in_executor(None, get_system_report, refresh)
        return web.json_response(report)

    async def _api_rotate_password(self, _request: web.Request) -> web.Response:
        pwd = self.host_service.rotate_password()
        return web.json_response({"password": pwd})

    async def _api_set_personal_password(self, request: web.Request) -> web.Response:
        body = await request.json()
        pwd = self.host_service.set_personal_password(str(body.get("password", "")))
        return web.json_response({"personal_password": pwd, "has_personal_password": bool(pwd)})

    async def _api_control_toggle(self, request: web.Request) -> web.Response:
        body = await request.json()
        self.host_service.allow_control = bool(body.get("allow_control", True))
        return web.json_response({"allow_control": self.host_service.allow_control})

    async def _api_internet_toggle(self, request: web.Request) -> web.Response:
        body = await request.json()
        enabled = bool(body.get("enabled", True))
        self.config.internet_tunnel_enabled = enabled
        self.config.save()
        if enabled:
            await self.tunnel.start()
        else:
            await self.tunnel.stop()
        return web.json_response({"enabled": enabled, "internet_tunnel": self.tunnel.get_info()})

    async def _api_save_connection(self, request: web.Request) -> web.Response:
        body = await request.json()
        items = self.config.upsert_connection(
            str(body.get("target", "")),
            str(body.get("mode", "internet")),
            str(body.get("label", "")),
            body.get("pinned"),
        )
        return web.json_response({"saved_connections": items})

    async def _api_pin_connection(self, request: web.Request) -> web.Response:
        body = await request.json()
        items = self.config.toggle_pin_connection(str(body.get("id", "")))
        return web.json_response({"saved_connections": items})

    async def _api_delete_connection(self, request: web.Request) -> web.Response:
        body = await request.json()
        items = self.config.delete_connection(str(body.get("id", "")))
        return web.json_response({"saved_connections": items})

    async def _api_update_settings(self, request: web.Request) -> web.Response:
        body: Dict[str, Any] = await request.json()
        relay_changed = False
        if "directory_url" in body:
            new_dir = str(body["directory_url"]).strip().rstrip("/")
            if new_dir != self.config.directory_url:
                self.config.directory_url = new_dir
                relay_changed = True
        if "relay_url" in body:
            new_url = str(body["relay_url"]).strip()
            if new_url != self.config.relay_url:
                self.config.relay_url = new_url
                relay_changed = True
        if "relay_enabled" in body:
            new_en = bool(body["relay_enabled"])
            if new_en != self.config.relay_enabled:
                self.config.relay_enabled = new_en
                relay_changed = True
        if "preferred_encoder" in body:
            self.config.preferred_encoder = str(body["preferred_encoder"])
        if "preferred_capture" in body:
            self.config.preferred_capture = str(body["preferred_capture"])
        if "default_preset" in body and body["default_preset"] in STREAM_PRESETS:
            self.config.default_preset = str(body["default_preset"])
        if "device_name" in body and str(body["device_name"]).strip():
            self.config.device_name = str(body["device_name"]).strip()

        self.config.save()
        if relay_changed:
            await self.host_service.restart_relay_client()
        return web.json_response({"ok": True, "relay_url": self.config.relay_url})

    # Local disk save endpoints for files downloaded FROM remote Host -> local Client
    async def _api_local_save_start(self, request: web.Request) -> web.Response:
        body = await request.json()
        fid = str(body.get("file_id", secrets.token_hex(4)))[:8].ljust(8, "0")
        safe_name = os.path.basename(str(body.get("name", "downloaded.bin")))
        DOWNLOADS_DIR.mkdir(parents=True, exist_ok=True)
        dest = DOWNLOADS_DIR / safe_name
        if dest.exists():
            dest = DOWNLOADS_DIR / f"{int(time.time())}_{safe_name}"
        self._local_downloads[fid] = {"path": dest, "fh": open(dest, "wb"), "bytes": 0}
        return web.json_response({"file_id": fid, "path": str(dest)})

    async def _api_local_save_chunk(self, request: web.Request) -> web.Response:
        fid = request.match_info["fid"][:8].ljust(8, "0")
        entry = self._local_downloads.get(fid)
        if not entry:
            return web.json_response({"error": "unknown file_id"}, status=404)
        data = await request.read()
        entry["fh"].write(data)
        entry["bytes"] += len(data)
        return web.json_response({"ok": True, "bytes": entry["bytes"]})

    async def _api_local_save_end(self, request: web.Request) -> web.Response:
        body = await request.json()
        fid = str(body.get("file_id", ""))[:8].ljust(8, "0")
        entry = self._local_downloads.pop(fid, None)
        if not entry:
            return web.json_response({"error": "unknown file_id"}, status=404)
        entry["fh"].close()
        return web.json_response({"path": str(entry["path"]), "bytes": entry["bytes"]})

    async def _api_open_downloads(self, _request: web.Request) -> web.Response:
        DOWNLOADS_DIR.mkdir(parents=True, exist_ok=True)
        try:
            subprocess.Popen(["explorer", str(DOWNLOADS_DIR)])
        except Exception:
            pass
        return web.json_response({"path": str(DOWNLOADS_DIR)})

    def _dir_base(self) -> str:
        return (self.config.directory_url or f"http://127.0.0.1:{DEFAULT_RELAY_PORT}").rstrip("/")

    async def _api_dir_lookup(self, request: web.Request) -> web.Response:
        dev_id = request.match_info["device_id"]
        assert self._proxy_http is not None
        try:
            async with self._proxy_http.get(f"{self._dir_base()}/api/lookup/{dev_id}", timeout=8.0) as r:
                data = await r.json()
                return web.json_response(data, status=r.status)
        except Exception as exc:
            return web.json_response({"online": False, "message": f"Không liên hệ được Trạm danh bạ: {exc}"}, status=502)

    async def _api_dir_offer(self, request: web.Request) -> web.Response:
        dev_id = request.match_info["device_id"]
        body = await request.json()
        assert self._proxy_http is not None
        try:
            async with self._proxy_http.post(f"{self._dir_base()}/api/signal/{dev_id}/offer", json=body, timeout=8.0) as r:
                data = await r.json()
                return web.json_response(data, status=r.status)
        except Exception as exc:
            return web.json_response({"error": str(exc)}, status=502)

    async def _api_dir_answer(self, request: web.Request) -> web.Response:
        call_id = request.match_info["call_id"]
        assert self._proxy_http is not None
        try:
            async with self._proxy_http.get(f"{self._dir_base()}/api/signal/{call_id}/answer", timeout=8.0) as r:
                data = await r.json()
                return web.json_response(data, status=r.status)
        except Exception as exc:
            return web.json_response({"ready": False, "error": str(exc)}, status=502)

    async def _handle_ws_proxy(self, request: web.Request) -> web.WebSocketResponse:
        """Transparent local WebSocket proxy for Public Internet TLS tunnels (bypasses browser interstitials)."""
        target_url = request.query.get("target", "").strip()
        client_ws = web.WebSocketResponse(max_msg_size=64 * 1024 * 1024, heartbeat=25.0)
        await client_ws.prepare(request)
        enable_tcp_nodelay(client_ws)

        if not target_url.startswith(("ws://", "wss://")):
            await client_ws.send_json({"type": "relay_error", "message": "Địa chỉ kết nối Internet không hợp lệ."})
            await client_ws.close()
            return client_ws

        try:
            assert self._proxy_http is not None
            headers = {
                "User-Agent": f"UltimateVision/{__version__}",
                "X-Pinggy-No-Screen": "1",
            }
            async with self._proxy_http.ws_connect(
                target_url,
                headers=headers,
                max_msg_size=64 * 1024 * 1024,
                heartbeat=25.0,
                timeout=12.0,
            ) as remote_ws:
                enable_tcp_nodelay(remote_ws)

                async def c2r() -> None:
                    async for msg in client_ws:
                        if remote_ws.closed:
                            break
                        if msg.type == WSMsgType.BINARY:
                            await remote_ws.send_bytes(msg.data)
                        elif msg.type == WSMsgType.TEXT:
                            await remote_ws.send_str(msg.data)
                        elif msg.type in (WSMsgType.CLOSE, WSMsgType.ERROR):
                            break

                async def r2c() -> None:
                    async for msg in remote_ws:
                        if client_ws.closed:
                            break
                        if msg.type == WSMsgType.BINARY:
                            await client_ws.send_bytes(msg.data)
                        elif msg.type == WSMsgType.TEXT:
                            await client_ws.send_str(msg.data)
                        elif msg.type in (WSMsgType.CLOSE, WSMsgType.ERROR):
                            break

                t1 = asyncio.create_task(c2r())
                t2 = asyncio.create_task(r2c())
                _done, pending = await asyncio.wait({t1, t2}, return_when=asyncio.FIRST_COMPLETED)
                for p in pending:
                    p.cancel()
        except Exception as exc:
            if not client_ws.closed:
                try:
                    await client_ws.send_json({
                        "type": "relay_error",
                        "message": f"Không thể kết nối qua Internet ({str(exc)[:90]}).",
                    })
                except Exception:
                    pass
        finally:
            if not client_ws.closed:
                await client_ws.close()
        return client_ws


# Backward-compat alias
VeloDeskCore = UltimateVisionCore
