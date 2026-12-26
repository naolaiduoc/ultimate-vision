"""Ultimate Vision Host Engine: Internet Tunnel + Relay + Direct LAN + 2-Way File Manager + GPU-Adaptive Stream."""

from __future__ import annotations

import asyncio
import base64
import json
import os
import secrets
import string
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

import aiohttp
from aiohttp import WSMsgType, web

from velodesk.capture import ScreenCapturer
from velodesk.config import AppConfig, STREAM_PRESETS, generate_password, get_local_ips
from velodesk.cursor_win32 import Win32CursorTracker
from velodesk.encoder import AdaptiveH264Encoder, AdaptiveTileEncoder, compute_target_size
from velodesk.gpu_probe import get_system_report
from velodesk.input_win32 import Win32InputController, get_clipboard_text, set_clipboard_text
from velodesk.paths import get_ui_dir
from velodesk.webrtc_transport import create_webrtc_host_answer
from velodesk.protocol import (
    BinType,
    enable_tcp_nodelay,
    get_ws_write_buffer_size,
    hash_auth_response,
    hash_auth_response_ci,
    pack_file_chunk,
    pack_h264_frame,
    pack_jpeg_full,
    pack_jpeg_tile,
    pack_ping,
    unpack_file_chunk,
    unpack_mouse_move,
    unpack_ping,
)

DOWNLOADS_DIR = Path.home() / "Downloads" / "UltimateVision_Received"
MAX_WRITE_BACKPRESSURE_BYTES = 512 * 1024


def _list_windows_roots() -> List[Dict[str, Any]]:
    items: List[Dict[str, Any]] = []
    home = Path.home()
    for label, sub in [
        ("Desktop", home / "Desktop"),
        ("Downloads", home / "Downloads"),
        ("Documents", home / "Documents"),
        ("UltimateVision_Received", DOWNLOADS_DIR),
    ]:
        if sub.exists():
            items.append({
                "name": label,
                "path": str(sub),
                "is_dir": True,
                "size": 0,
                "mtime": int(sub.stat().st_mtime),
                "kind": "shortcut",
            })
    for letter in string.ascii_uppercase:
        drive = Path(f"{letter}:\\")
        if drive.exists():
            items.append({
                "name": f"Ổ đĩa ({letter}:)",
                "path": str(drive),
                "is_dir": True,
                "size": 0,
                "mtime": 0,
                "kind": "drive",
            })
    return items


def _list_directory(dir_path: str) -> Dict[str, Any]:
    if not dir_path.strip():
        return {"path": "", "parent": "", "items": _list_windows_roots(), "error": ""}

    p = Path(dir_path)
    if not p.exists() or not p.is_dir():
        return {"path": dir_path, "parent": "", "items": [], "error": "Thư mục không tồn tại."}

    parent = "" if p.parent == p else str(p.parent)
    dirs: List[Dict[str, Any]] = []
    files: List[Dict[str, Any]] = []
    try:
        with os.scandir(p) as it:
            for entry in it:
                try:
                    st = entry.stat(follow_symlinks=False)
                    is_dir = entry.is_dir(follow_symlinks=False)
                    rec = {
                        "name": entry.name,
                        "path": entry.path,
                        "is_dir": is_dir,
                        "size": 0 if is_dir else int(st.st_size),
                        "mtime": int(st.st_mtime),
                        "kind": "folder" if is_dir else "file",
                    }
                    if is_dir:
                        dirs.append(rec)
                    else:
                        files.append(rec)
                except OSError:
                    continue
    except PermissionError:
        return {"path": str(p), "parent": parent, "items": [], "error": "Không có quyền truy cập thư mục này."}
    except Exception as exc:
        return {"path": str(p), "parent": parent, "items": [], "error": str(exc)[:120]}

    dirs.sort(key=lambda x: x["name"].lower())
    files.sort(key=lambda x: x["name"].lower())
    return {"path": str(p), "parent": parent, "items": (dirs + files)[:400], "error": ""}


class _WSAdapter:
    def __init__(self, ws: Any) -> None:
        self.ws = ws
        enable_tcp_nodelay(ws)

    @property
    def closed(self) -> bool:
        return bool(self.ws.closed)

    def write_buffer_size(self) -> int:
        return get_ws_write_buffer_size(self.ws)

    async def send_json(self, obj: Dict[str, Any]) -> None:
        if not self.ws.closed:
            await self.ws.send_str(json.dumps(obj))

    async def send_bytes(self, data: bytes) -> None:
        if not self.ws.closed:
            await self.ws.send_bytes(data)

    async def close(self) -> None:
        if not self.ws.closed:
            await self.ws.close()

    def __aiter__(self):
        return self.ws.__aiter__()


@dataclass
class SessionConfig:
    preset: str = "cad_crisp"
    mode: str = "hybrid_h264"
    fps: int = 60
    bitrate_mbps: float = 12.0
    target_bitrate_mbps: float = 12.0
    max_width: int = 2560
    max_height: int = 1440
    jpeg_quality: int = 90
    still_refine: bool = True
    monitor_index: int = 0
    preferred_encoder: str = "auto"
    client_gpu_tier: str = "high"


class HostService:
    """Manages Host availability, Direct/Tunnel WebSocket server, and Relay Server registration."""

    def __init__(
        self,
        config: AppConfig,
        on_status_change: Optional[Callable[[], None]] = None,
    ) -> None:
        self.config = config
        self.on_status_change = on_status_change
        self.session_password: str = generate_password(6)
        self.allow_control: bool = True
        self.relay_connected: bool = False
        self.relay_error: str = ""
        self.directory_connected: bool = False
        self.directory_error: str = ""
        self._tunnel_wss: str = ""
        self._dir_ws: Optional[aiohttp.ClientWebSocketResponse] = None
        self.active_sessions: Dict[str, Dict[str, Any]] = {}

        self._app = web.Application(client_max_size=64 * 1024 * 1024)
        self._app.router.add_get("/", self._handle_mobile_root)
        self._app.router.add_get("/mobile", self._handle_mobile_root)
        self._app.router.add_get("/mobile/", self._handle_mobile_root)
        self._app.router.add_get("/ws", self._handle_direct_ws)
        self._app.router.add_get("/info", self._handle_info)
        mobile_dir = get_ui_dir() / "mobile"
        if mobile_dir.exists():
            self._app.router.add_static("/mobile", mobile_dir, show_index=False)
        self._runner: Optional[web.AppRunner] = None
        self._relay_task: Optional[asyncio.Task] = None
        self._dir_task: Optional[asyncio.Task] = None
        self._client_http: Optional[aiohttp.ClientSession] = None
        self._running = False

    def set_tunnel_wss(self, wss_url: str) -> None:
        """Called by UltimateVisionCore whenever the hidden TLS fallback tunnel updates."""
        wss_url = (wss_url or "").strip()
        if wss_url == self._tunnel_wss:
            return
        self._tunnel_wss = wss_url
        if self._dir_ws is not None and not self._dir_ws.closed:
            asyncio.create_task(self._push_dir_registration())

    async def _push_dir_registration(self) -> None:
        if self._dir_ws is None or self._dir_ws.closed:
            return
        try:
            await self._dir_ws.send_json({
                "type": "register",
                "device_id": self.config.device_id,
                "name": self.config.device_name,
                "lan_ips": get_local_ips(),
                "host_port": self.config.host_port,
                "tunnel_wss": self._tunnel_wss,
            })
        except Exception:
            pass

    def rotate_password(self) -> str:
        self.session_password = generate_password(6)
        self._notify()
        return self.session_password

    def set_personal_password(self, pwd: str) -> str:
        pwd = pwd.strip()
        self.config.personal_password = pwd
        self.config.save()
        self._notify()
        return pwd

    def verify_auth_digest(self, nonce: str, digest_ci: str, digest_exact: str = "") -> bool:
        """Accept EITHER dynamic session password OR custom personal password."""
        # 1. Dynamic session password (case-insensitive)
        expected_sess = hash_auth_response_ci(self.session_password, nonce)
        if digest_ci and secrets.compare_digest(digest_ci, expected_sess):
            return True
        # 2. Custom personal password (exact match or case-insensitive)
        if self.config.personal_password:
            exp_exact = hash_auth_response(self.config.personal_password, nonce)
            exp_ci = hash_auth_response_ci(self.config.personal_password, nonce)
            if digest_exact and secrets.compare_digest(digest_exact, exp_exact):
                return True
            if digest_ci and secrets.compare_digest(digest_ci, exp_ci):
                return True
        return False

    def get_status(self) -> Dict[str, Any]:
        return {
            "running": self._running,
            "device_id": self.config.device_id,
            "device_name": self.config.device_name,
            "password": self.session_password,
            "personal_password": self.config.personal_password,
            "has_personal_password": bool(self.config.personal_password),
            "host_port": self.config.host_port,
            "lan_ips": get_local_ips(),
            "relay_enabled": self.config.relay_enabled,
            "relay_url": self.config.relay_url,
            "relay_connected": self.relay_connected,
            "relay_error": self.relay_error,
            "directory_url": self.config.directory_url,
            "directory_connected": self.directory_connected,
            "directory_error": self.directory_error,
            "allow_control": self.allow_control,
            "active_sessions": list(self.active_sessions.values()),
        }

    def _notify(self) -> None:
        if self.on_status_change:
            try:
                self.on_status_change()
            except Exception:
                pass

    async def start(self) -> None:
        if self._running:
            return
        self._running = True
        self._client_http = aiohttp.ClientSession()
        self._runner = web.AppRunner(self._app, access_log=None)
        await self._runner.setup()
        site = web.TCPSite(self._runner, "0.0.0.0", self.config.host_port)
        await site.start()

        if self.config.relay_enabled and self.config.relay_url:
            self._relay_task = asyncio.create_task(self._relay_registration_loop())
        if self.config.directory_url:
            self._dir_task = asyncio.create_task(self._directory_signaling_loop())
        # Pre-warm GPU & encoder report in background so first remote auth_ok is instant (<50ms)
        asyncio.get_running_loop().run_in_executor(None, get_system_report, False)
        self._notify()

    async def restart_relay_client(self) -> None:
        if self._relay_task:
            self._relay_task.cancel()
            try:
                await self._relay_task
            except BaseException:
                pass
            self._relay_task = None
        if self._dir_task:
            self._dir_task.cancel()
            try:
                await self._dir_task
            except BaseException:
                pass
            self._dir_task = None
        self.relay_connected = False
        self.relay_error = ""
        self.directory_connected = False
        self.directory_error = ""
        if self._running and self.config.relay_enabled and self.config.relay_url:
            self._relay_task = asyncio.create_task(self._relay_registration_loop())
        if self._running and self.config.directory_url:
            self._dir_task = asyncio.create_task(self._directory_signaling_loop())
        self._notify()

    async def stop(self) -> None:
        self._running = False
        for task_attr in ("_relay_task", "_dir_task"):
            t = getattr(self, task_attr, None)
            if t:
                t.cancel()
                setattr(self, task_attr, None)
        if self._runner:
            await self._runner.cleanup()
            self._runner = None
        if self._client_http:
            await self._client_http.close()
            self._client_http = None
        self.relay_connected = False
        self.directory_connected = False
        self._notify()

    async def _handle_mobile_root(self, request: web.Request) -> web.StreamResponse:
        if request.path in ("/", "/mobile"):
            raise web.HTTPFound("/mobile/")
        idx = get_ui_dir() / "mobile" / "index.html"
        if idx.exists():
            return web.FileResponse(idx)
        return web.json_response({"service": "Ultimate Vision Host"})

    async def _handle_info(self, _request: web.Request) -> web.Response:
        return web.json_response({
            "service": "Ultimate Vision Host",
            "device_id": self.config.device_id,
            "device_name": self.config.device_name,
        })

    async def _handle_direct_ws(self, request: web.Request) -> web.WebSocketResponse:
        ws = web.WebSocketResponse(max_msg_size=64 * 1024 * 1024, heartbeat=25.0)
        await ws.prepare(request)
        cf_ip = request.headers.get("CF-Connecting-IP")
        label = f"Internet:{cf_ip}" if cf_ip else f"LAN:{request.remote}"
        await self._run_session(_WSAdapter(ws), peer_label=label, via_relay=bool(cf_ip))
        return ws

    async def _relay_registration_loop(self) -> None:
        while self._running and self.config.relay_enabled:
            base = self.config.relay_url.rstrip("/")
            ws_url = base if base.endswith("/ws") else f"{base}/ws"
            try:
                assert self._client_http is not None
                async with self._client_http.ws_connect(ws_url, heartbeat=20.0, timeout=10.0) as ws:
                    enable_tcp_nodelay(ws)
                    await ws.send_json({
                        "type": "register_host",
                        "device_id": self.config.device_id,
                        "name": self.config.device_name,
                        "lan_ips": get_local_ips(),
                        "host_port": self.config.host_port,
                    })
                    self.relay_connected = True
                    self.relay_error = ""
                    self._notify()

                    async for msg in ws:
                        if msg.type == WSMsgType.TEXT:
                            data = json.loads(msg.data)
                            if data.get("type") == "incoming_session":
                                sid = data["session_id"]
                                client_ip = data.get("client_ip", "Relay")
                                asyncio.create_task(self._accept_relay_session(base, sid, client_ip))
                        elif msg.type in (WSMsgType.CLOSE, WSMsgType.ERROR):
                            break
            except asyncio.CancelledError:
                break
            except Exception as exc:
                self.relay_connected = False
                self.relay_error = str(exc)[:100]
                self._notify()
                await asyncio.sleep(3.0)
        self.relay_connected = False
        self._notify()

    async def _directory_signaling_loop(self) -> None:
        """Maintain 1 lightweight WebSocket to Cloudflare Directory / Local Signaling for 9-digit ID + WebRTC P2P."""
        while self._running and self.config.directory_url:
            base = self.config.directory_url.strip().rstrip("/")
            if base.startswith("https://"):
                ws_base = "wss://" + base[len("https://"):]
            elif base.startswith("http://"):
                ws_base = "ws://" + base[len("http://"):]
            else:
                ws_base = base
            ws_url = f"{ws_base}/ws-host/{self.config.device_id}"
            try:
                assert self._client_http is not None
                async with self._client_http.ws_connect(ws_url, heartbeat=25.0, timeout=10.0) as ws:
                    enable_tcp_nodelay(ws)
                    self._dir_ws = ws
                    await self._push_dir_registration()
                    self.directory_connected = True
                    self.directory_error = ""
                    self._notify()

                    async for msg in ws:
                        if msg.type == WSMsgType.TEXT:
                            data = json.loads(msg.data)
                            if data.get("type") == "webrtc_offer":
                                asyncio.create_task(self._handle_webrtc_offer(ws, data))
                        elif msg.type in (WSMsgType.CLOSE, WSMsgType.ERROR):
                            break
            except asyncio.CancelledError:
                break
            except Exception as exc:
                self.directory_connected = False
                self.directory_error = str(exc)[:100]
                self._notify()
                await asyncio.sleep(3.5)
            finally:
                self._dir_ws = None
        self.directory_connected = False
        self._notify()

    async def _handle_webrtc_offer(self, dir_ws: aiohttp.ClientWebSocketResponse, offer_msg: Dict[str, Any]) -> None:
        call_id = str(offer_msg.get("call_id", ""))
        sdp = str(offer_msg.get("sdp", ""))
        sdp_type = str(offer_msg.get("sdp_type", "offer"))
        if not call_id or not sdp:
            return
        try:
            async def on_ready(adapter: Any) -> None:
                await self._run_session(adapter, peer_label="WebRTC-P2P", via_relay=False)

            ans = await create_webrtc_host_answer(sdp, sdp_type, on_ready)
            if not dir_ws.closed:
                await dir_ws.send_json({
                    "type": "webrtc_answer",
                    "call_id": call_id,
                    "sdp": ans["sdp"],
                    "type_sdp": ans["type"],
                })
        except Exception as exc:
            print("[WebRTC Offer Error]", exc)

    async def _accept_relay_session(self, base_url: str, session_id: str, client_ip: str) -> None:
        clean_base = base_url[:-3] if base_url.endswith("/ws") else base_url
        session_url = f"{clean_base}/session/{session_id}"
        try:
            assert self._client_http is not None
            async with self._client_http.ws_connect(session_url, max_msg_size=64 * 1024 * 1024, heartbeat=25.0) as ws:
                await self._run_session(_WSAdapter(ws), peer_label=f"Relay:{client_ip}", via_relay=True)
        except Exception:
            pass

    async def _stream_file_to_client(self, ws: _WSAdapter, file_path: str, req_id: str) -> None:
        p = Path(file_path)
        if not p.exists() or not p.is_file():
            await ws.send_json({"type": "file_down_error", "file_id": req_id, "message": "File không tồn tại."})
            return
        size = p.stat().st_size
        fid = req_id[:8].ljust(8, "0")
        await ws.send_json({
            "type": "file_down_start",
            "file_id": fid,
            "name": p.name,
            "size": size,
            "path": str(p),
        })
        try:
            chunk_size = 256 * 1024
            with open(p, "rb") as fh:
                while not ws.closed:
                    chunk = fh.read(chunk_size)
                    if not chunk:
                        break
                    while ws.write_buffer_size() > 1024 * 1024 and not ws.closed:
                        await asyncio.sleep(0.015)
                    await ws.send_bytes(pack_file_chunk(fid, chunk, download=True))
                    await asyncio.sleep(0.002)
            await ws.send_json({"type": "file_down_end", "file_id": fid, "name": p.name, "size": size})
        except Exception as exc:
            await ws.send_json({"type": "file_down_error", "file_id": fid, "message": str(exc)[:120]})

    async def _run_session(self, ws: _WSAdapter, peer_label: str, via_relay: bool) -> None:
        session_id = secrets.token_hex(6)
        nonce = secrets.token_hex(16)
        await ws.send_json({
            "type": "auth_challenge",
            "nonce": nonce,
            "device_name": self.config.device_name,
            "device_id": self.config.device_id,
            "via_relay": via_relay,
        })

        authed = False
        client_caps: Dict[str, Any] = {}
        try:
            async for msg in ws:
                if msg.type != WSMsgType.TEXT:
                    continue
                data = json.loads(msg.data)
                if data.get("type") == "auth_response":
                    d_ci = str(data.get("digest", ""))
                    d_ex = str(data.get("digest_exact", ""))
                    if self.verify_auth_digest(nonce, d_ci, d_ex):
                        authed = True
                        client_caps = data.get("capabilities", {}) or {}
                        break
                    else:
                        await ws.send_json({"type": "auth_error", "message": "Mật khẩu không chính xác!"})
                        await ws.close()
                        return
        except Exception:
            return

        if not authed:
            return

        req_preset = str(client_caps.get("preset", self.config.default_preset))
        if req_preset not in STREAM_PRESETS:
            req_preset = "cad_crisp"
        preset_cfg = STREAM_PRESETS[req_preset]

        cfg = SessionConfig(
            preset=req_preset,
            mode=str(preset_cfg["mode"]),
            fps=int(preset_cfg["fps"]),
            bitrate_mbps=float(preset_cfg["bitrate_mbps"]),
            target_bitrate_mbps=float(preset_cfg["bitrate_mbps"]),
            max_width=int(preset_cfg["max_width"]),
            max_height=int(preset_cfg["max_height"]),
            jpeg_quality=int(preset_cfg["jpeg_quality"]),
            still_refine=bool(preset_cfg["still_refine"]),
            preferred_encoder=self.config.preferred_encoder,
            client_gpu_tier=str(client_caps.get("gpu_tier", "high")),
        )

        if not client_caps.get("webcodecs_h264", True):
            cfg.mode = "tile"
        elif cfg.client_gpu_tier == "low" and req_preset == "cad_crisp":
            cfg.max_width = min(cfg.max_width, 1600)
            cfg.max_height = min(cfg.max_height, 900)
            cfg.fps = min(cfg.fps, 45)
            cfg.bitrate_mbps = min(cfg.bitrate_mbps, 5.5)
            cfg.target_bitrate_mbps = cfg.bitrate_mbps

        capturer = ScreenCapturer(
            monitor_index=0,
            preferred_backend=self.config.preferred_capture,
            target_fps=cfg.fps,
        )
        input_ctrl = Win32InputController()
        cursor_tracker = Win32CursorTracker()
        tile_encoder = AdaptiveTileEncoder()
        h264_encoder: Optional[AdaptiveH264Encoder] = None

        sys_report = get_system_report()
        self.active_sessions[session_id] = {
            "session_id": session_id,
            "peer": peer_label,
            "via_relay": via_relay,
            "connected_at": time.time(),
            "preset": cfg.preset,
        }
        self._notify()

        await ws.send_json({
            "type": "auth_ok",
            "session_id": session_id,
            "device_name": self.config.device_name,
            "monitors": capturer.get_monitors_dict(),
            "active_monitor": capturer.monitor_index,
            "capture_backend": capturer.active_backend,
            "system": {
                "gpus": sys_report["gpus"],
                "recommended_encoder": sys_report["recommended_encoder"],
                "encoders": [e for e in sys_report["encoders"] if e["tested_ok"]],
            },
            "stream_config": {
                "preset": cfg.preset,
                "mode": cfg.mode,
                "fps": cfg.fps,
                "bitrate_mbps": cfg.bitrate_mbps,
                "max_width": cfg.max_width,
                "max_height": cfg.max_height,
                "still_refine": cfg.still_refine,
            },
            "presets": STREAM_PRESETS,
        })

        # Push initial real Windows / 3ds Max / AutoCAD cursor shape immediately
        init_cursor = cursor_tracker.poll(force=True)
        if init_cursor is not None:
            await ws.send_json({
                "type": "cursor_shape",
                "visible": init_cursor.visible,
                "hash": init_cursor.cursor_hash,
                "w": init_cursor.width,
                "h": init_cursor.height,
                "hx": init_cursor.hx,
                "hy": init_cursor.hy,
                "png": init_cursor.png_data_url,
            })

        stop_event = asyncio.Event()
        force_full_event = asyncio.Event()
        force_full_event.set()
        incoming_files: Dict[str, Dict[str, Any]] = {}
        stream_stats = {"fps": 0.0, "kbps": 0.0, "encoder": "init", "capture": capturer.active_backend, "res": ""}

        async def stream_loop() -> None:
            nonlocal h264_encoder
            seq = 0
            frames_sent = 0
            bytes_sent = 0
            bp_drops = 0
            stat_window_start = time.monotonic()
            last_change_ts = time.monotonic()
            still_refined_sent = False
            last_clipboard = get_clipboard_text()
            last_clip_check = time.monotonic()
            loop = asyncio.get_running_loop()

            while not stop_event.is_set() and not ws.closed:
                t0 = time.monotonic()
                frame_interval = 1.0 / max(5, cfg.fps)

                frame, changed = await loop.run_in_executor(None, capturer.grab)
                if frame is None:
                    await asyncio.sleep(0.02)
                    continue

                # Sync real Windows / 3ds Max / AutoCAD cursor shape (~0.0009ms cached check!)
                cur_shape = cursor_tracker.poll()
                if cur_shape is not None:
                    await ws.send_json({
                        "type": "cursor_shape",
                        "visible": cur_shape.visible,
                        "hash": cur_shape.cursor_hash,
                        "w": cur_shape.width,
                        "h": cur_shape.height,
                        "hx": cur_shape.hx,
                        "hy": cur_shape.hy,
                        "png": cur_shape.png_data_url,
                    })

                force_now = force_full_event.is_set()
                if force_now:
                    force_full_event.clear()
                    changed = True

                now_ms = time.time() * 1000.0
                src_h, src_w = frame.shape[:2]

                if not force_now and ws.write_buffer_size() > MAX_WRITE_BACKPRESSURE_BYTES:
                    bp_drops += 1
                    await asyncio.sleep(0.015)
                    continue

                if changed:
                    last_change_ts = t0
                    still_refined_sent = False

                    if cfg.mode in ("h264", "hybrid_h264"):
                        tw, th = compute_target_size(src_w, src_h, cfg.max_width, cfg.max_height)
                        src_matches = (tw == src_w and th == src_h)
                        if h264_encoder is None:
                            h264_encoder = AdaptiveH264Encoder(
                                tw, th, fps=cfg.fps, bitrate_mbps=cfg.bitrate_mbps,
                                preferred_encoder=cfg.preferred_encoder,
                                src_matches_target=src_matches,
                            )
                        else:
                            h264_encoder.reconfigure(
                                tw, th, fps=cfg.fps, bitrate_mbps=cfg.bitrate_mbps,
                                preferred_encoder=cfg.preferred_encoder,
                                src_matches_target=src_matches,
                            )
                        if force_now:
                            h264_encoder.request_keyframe()

                        pkts = await loop.run_in_executor(None, h264_encoder.encode, frame)
                        stream_stats["encoder"] = h264_encoder.active_encoder
                        stream_stats["res"] = f"{tw}x{th}"
                        for pkt in pkts:
                            seq += 1
                            wire = pack_h264_frame(
                                pkt.data, seq, pkt.width, pkt.height, now_ms, pkt.is_keyframe
                            )
                            await ws.send_bytes(wire)
                            frames_sent += 1
                            bytes_sent += len(wire)
                    else:
                        fw, fh, tiles = await loop.run_in_executor(
                            None,
                            tile_encoder.encode_dirty_tiles,
                            frame,
                            cfg.max_width,
                            cfg.max_height,
                            cfg.jpeg_quality,
                            force_now,
                        )
                        stream_stats["encoder"] = "Dirty-Tile"
                        stream_stats["res"] = f"{fw}x{fh}"
                        for x, y, bw, bh, jpg in tiles:
                            seq += 1
                            if x == 0 and y == 0 and bw == fw and bh == fh:
                                wire = pack_jpeg_full(jpg, seq, fw, fh, now_ms, is_still_refine=False)
                            else:
                                wire = pack_jpeg_tile(jpg, seq, fw, fh, x, y, bw, bh, now_ms)
                            await ws.send_bytes(wire)
                            bytes_sent += len(wire)
                        if tiles:
                            frames_sent += 1
                else:
                    if (
                        cfg.still_refine
                        and not still_refined_sent
                        and (t0 - last_change_ts) >= 0.28
                        and ws.write_buffer_size() < MAX_WRITE_BACKPRESSURE_BYTES
                    ):
                        still_refined_sent = True
                        refine_w = min(src_w, max(cfg.max_width, 1920))
                        refine_h = min(src_h, max(cfg.max_height, 1080))
                        jpg, rw, rh = await loop.run_in_executor(
                            None,
                            AdaptiveTileEncoder.encode_full_jpeg,
                            frame,
                            refine_w,
                            refine_h,
                            min(94, cfg.jpeg_quality + 4),
                            True,
                        )
                        seq += 1
                        wire = pack_jpeg_full(jpg, seq, rw, rh, now_ms, is_still_refine=True)
                        await ws.send_bytes(wire)
                        bytes_sent += len(wire)

                if t0 - last_clip_check >= 1.2:
                    last_clip_check = t0
                    cur_clip = get_clipboard_text()
                    if cur_clip and cur_clip != last_clipboard and len(cur_clip) <= 65536:
                        last_clipboard = cur_clip
                        await ws.send_json({"type": "clipboard", "text": cur_clip})

                elapsed_win = t0 - stat_window_start
                if elapsed_win >= 1.0:
                    if bp_drops >= 6 and cfg.bitrate_mbps > 1.8:
                        cfg.bitrate_mbps = max(1.5, round(cfg.bitrate_mbps * 0.75, 1))
                    elif bp_drops == 0 and cfg.bitrate_mbps < cfg.target_bitrate_mbps:
                        cfg.bitrate_mbps = min(cfg.target_bitrate_mbps, round(cfg.bitrate_mbps * 1.15, 1))

                    stream_stats["fps"] = round(frames_sent / elapsed_win, 1)
                    stream_stats["kbps"] = round((bytes_sent * 8) / (elapsed_win * 1000.0), 0)
                    stream_stats["capture"] = capturer.active_backend
                    await ws.send_json({
                        "type": "telemetry",
                        "fps": stream_stats["fps"],
                        "kbps": stream_stats["kbps"],
                        "encoder": stream_stats["encoder"],
                        "capture": stream_stats["capture"],
                        "resolution": stream_stats["res"],
                        "mode": cfg.mode,
                        "preset": cfg.preset,
                        "bitrate_mbps": cfg.bitrate_mbps,
                    })
                    frames_sent = 0
                    bytes_sent = 0
                    bp_drops = 0
                    stat_window_start = t0

                spent = time.monotonic() - t0
                sleep_for = frame_interval - spent
                if sleep_for > 0.001:
                    await asyncio.sleep(sleep_for)
                else:
                    await asyncio.sleep(0)

        stream_task = asyncio.create_task(stream_loop())

        try:
            async for msg in ws:
                if msg.type == WSMsgType.BINARY:
                    data = msg.data
                    if not data:
                        continue
                    btype = data[0]
                    if btype == BinType.PING and len(data) >= 9:
                        _, ts_ms = unpack_ping(data)
                        await ws.send_bytes(pack_ping(ts_ms, is_pong=True))
                    elif btype == BinType.MOUSE_MOVE_BIN and len(data) >= 14 and self.allow_control:
                        mode, nx, ny, dx, dy = unpack_mouse_move(data)
                        if mode == 1:
                            input_ctrl.move_relative(dx, dy)
                        else:
                            input_ctrl.move_absolute(capturer.current_monitor, nx, ny)
                    elif btype == BinType.FILE_CHUNK and len(data) > 9:
                        fid, payload = unpack_file_chunk(data)
                        entry = incoming_files.get(fid)
                        if entry:
                            entry["fh"].write(payload)
                            entry["received"] += len(payload)

                elif msg.type == WSMsgType.TEXT:
                    ev = json.loads(msg.data)
                    etype = ev.get("type")

                    if etype == "mouse_button" and self.allow_control:
                        input_ctrl.mouse_button(
                            int(ev.get("button", 0)),
                            bool(ev.get("down", False)),
                            capturer.current_monitor if "nx" in ev else None,
                            ev.get("nx"),
                            ev.get("ny"),
                        )
                    elif etype == "mouse_wheel" and self.allow_control:
                        input_ctrl.mouse_wheel(int(ev.get("dx", 0)), int(ev.get("dy", 0)))
                    elif etype == "key" and self.allow_control:
                        input_ctrl.key_event(
                            str(ev.get("code", "")),
                            bool(ev.get("down", False)),
                            int(ev.get("keyCode", 0)),
                        )
                    elif etype == "hotkey" and self.allow_control:
                        codes = ev.get("codes", [])
                        if isinstance(codes, list):
                            input_ctrl.send_hotkey([str(c) for c in codes])
                    elif etype == "release_all":
                        input_ctrl.release_all()
                    elif etype == "switch_monitor":
                        idx = int(ev.get("index", 0))
                        mon = capturer.switch_monitor(idx)
                        tile_encoder.reset()
                        force_full_event.set()
                        await ws.send_json({
                            "type": "monitor_changed",
                            "active_monitor": capturer.monitor_index,
                            "monitor": {
                                "index": mon.index,
                                "name": mon.name,
                                "width": mon.width,
                                "height": mon.height,
                            },
                            "capture_backend": capturer.active_backend,
                        })
                    elif etype == "set_stream_config":
                        if "preset" in ev and ev["preset"] in STREAM_PRESETS:
                            p = STREAM_PRESETS[ev["preset"]]
                            cfg.preset = ev["preset"]
                            cfg.mode = str(p["mode"])
                            cfg.fps = int(p["fps"])
                            cfg.bitrate_mbps = float(p["bitrate_mbps"])
                            cfg.target_bitrate_mbps = cfg.bitrate_mbps
                            cfg.max_width = int(p["max_width"])
                            cfg.max_height = int(p["max_height"])
                            cfg.jpeg_quality = int(p["jpeg_quality"])
                            cfg.still_refine = bool(p["still_refine"])
                        if "mode" in ev:
                            cfg.mode = str(ev["mode"])
                        if "fps" in ev:
                            cfg.fps = max(10, min(120, int(ev["fps"])))
                        if "bitrate_mbps" in ev:
                            cfg.bitrate_mbps = max(1.0, min(40.0, float(ev["bitrate_mbps"])))
                            cfg.target_bitrate_mbps = cfg.bitrate_mbps
                        if "max_width" in ev:
                            cfg.max_width = max(640, min(3840, int(ev["max_width"])))
                        if "max_height" in ev:
                            cfg.max_height = max(360, min(2160, int(ev["max_height"])))
                        if "still_refine" in ev:
                            cfg.still_refine = bool(ev["still_refine"])
                        if "encoder" in ev:
                            cfg.preferred_encoder = str(ev["encoder"])
                        if "capture_backend" in ev:
                            capturer.set_backend(str(ev["capture_backend"]))
                        capturer.set_target_fps(cfg.fps)
                        tile_encoder.reset()
                        force_full_event.set()
                        if session_id in self.active_sessions:
                            self.active_sessions[session_id]["preset"] = cfg.preset
                        await ws.send_json({
                            "type": "stream_config_ack",
                            "preset": cfg.preset,
                            "mode": cfg.mode,
                            "fps": cfg.fps,
                            "bitrate_mbps": cfg.bitrate_mbps,
                            "max_width": cfg.max_width,
                            "max_height": cfg.max_height,
                            "still_refine": cfg.still_refine,
                        })
                    elif etype == "request_keyframe":
                        force_full_event.set()
                    elif etype == "clipboard":
                        text = str(ev.get("text", ""))
                        if text:
                            set_clipboard_text(text)

                    # ===== 2-WAY REMOTE FILE MANAGER =====
                    elif etype == "fs_list":
                        req_path = str(ev.get("path", ""))
                        listing = await asyncio.get_running_loop().run_in_executor(None, _list_directory, req_path)
                        await ws.send_json({"type": "fs_list_result", **listing})
                    elif etype == "fs_mkdir":
                        base_dir = Path(str(ev.get("path", "")))
                        folder_name = os.path.basename(str(ev.get("name", "")).strip())
                        if base_dir.exists() and base_dir.is_dir() and folder_name:
                            try:
                                (base_dir / folder_name).mkdir(parents=True, exist_ok=True)
                                listing = _list_directory(str(base_dir))
                                await ws.send_json({"type": "fs_list_result", **listing})
                            except Exception as exc:
                                await ws.send_json({"type": "fs_error", "message": str(exc)[:120]})
                    elif etype == "fs_download":
                        fpath = str(ev.get("path", ""))
                        fid = str(ev.get("file_id", secrets.token_hex(4)))
                        asyncio.create_task(self._stream_file_to_client(ws, fpath, fid))
                    elif etype == "file_start":
                        fid = str(ev.get("file_id", secrets.token_hex(4)))[:8].ljust(8, "0")
                        safe_name = os.path.basename(str(ev.get("name", "file.bin")))
                        dest_dir_raw = str(ev.get("dest_dir", "")).strip()
                        if dest_dir_raw and Path(dest_dir_raw).exists() and Path(dest_dir_raw).is_dir():
                            target_dir = Path(dest_dir_raw)
                        else:
                            DOWNLOADS_DIR.mkdir(parents=True, exist_ok=True)
                            target_dir = DOWNLOADS_DIR
                        dest = target_dir / safe_name
                        if dest.exists():
                            dest = target_dir / f"{int(time.time())}_{safe_name}"
                        incoming_files[fid] = {
                            "path": dest,
                            "fh": open(dest, "wb"),
                            "size": int(ev.get("size", 0)),
                            "received": 0,
                        }
                    elif etype == "file_chunk":
                        fid = str(ev.get("file_id", ""))[:8].ljust(8, "0")
                        entry = incoming_files.get(fid)
                        if entry:
                            chunk = base64.b64decode(ev.get("data", ""))
                            entry["fh"].write(chunk)
                            entry["received"] += len(chunk)
                    elif etype == "file_end":
                        fid = str(ev.get("file_id", ""))[:8].ljust(8, "0")
                        entry = incoming_files.pop(fid, None)
                        if entry:
                            entry["fh"].close()
                            await ws.send_json({
                                "type": "file_saved",
                                "file_id": fid,
                                "path": str(entry["path"]),
                                "bytes": entry["received"],
                            })

                elif msg.type in (WSMsgType.CLOSE, WSMsgType.ERROR):
                    break
        finally:
            stop_event.set()
            stream_task.cancel()
            try:
                await stream_task
            except BaseException:
                pass
            input_ctrl.release_all()
            if h264_encoder is not None:
                h264_encoder.close()
            capturer.close()
            for entry in incoming_files.values():
                try:
                    entry["fh"].close()
                except Exception:
                    pass
            self.active_sessions.pop(session_id, None)
            self._notify()
