"""Ultimate Vision Local/VPS Directory, WebRTC P2P Signaling, and Legacy Relay Server.

Implements the exact same 9-digit Directory & WebRTC P2P Signaling API as `cloudflare_directory/worker.js`
so local/LAN/VPS testing and Cloudflare Workers work 100% identically.
"""

from __future__ import annotations

import asyncio
import json
import secrets
import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from aiohttp import WSMsgType, web

from velodesk.config import DEFAULT_RELAY_PORT, normalize_device_id
from velodesk.protocol import enable_tcp_nodelay

CORS_HEADERS = {
    "Access-Control-Allow-Origin": "*",
    "Access-Control-Allow-Methods": "GET, POST, OPTIONS",
    "Access-Control-Allow-Headers": "Content-Type",
}


@dataclass
class RegisteredHost:
    device_id: str
    name: str
    ws: Optional[web.WebSocketResponse] = None
    connected_at: float = field(default_factory=time.time)
    updated_at: float = field(default_factory=time.time)
    lan_ips: list[str] = field(default_factory=list)
    host_port: int = 19777
    tunnel_wss: str = ""


@dataclass
class PendingSession:
    session_id: str
    target_id: str
    client_ws: web.WebSocketResponse
    host_ws: Optional[web.WebSocketResponse] = None
    ready: asyncio.Event = field(default_factory=asyncio.Event)
    created_at: float = field(default_factory=time.time)


class VeloDeskRelayServer:
    def __init__(self, host: str = "0.0.0.0", port: int = DEFAULT_RELAY_PORT) -> None:
        self.host = host
        self.port = port
        self.hosts: Dict[str, RegisteredHost] = {}
        self.dir_sockets: Dict[str, web.WebSocketResponse] = {}
        self.pending_offers: Dict[str, List[Dict[str, Any]]] = {}
        self.answers: Dict[str, Dict[str, Any]] = {}
        self.sessions: Dict[str, PendingSession] = {}

        self._app = web.Application(client_max_size=64 * 1024 * 1024)
        r = self._app.router
        r.add_get("/health", self._handle_health)
        r.add_get("/ws", self._handle_control_ws)
        r.add_get("/session/{session_id}", self._handle_host_session_ws)
        # Cloudflare-compatible 9-Digit Directory & WebRTC P2P Signaling endpoints
        r.add_get("/ws-host/{device_id}", self._handle_dir_host_ws)
        r.add_post("/api/register", self._handle_api_register)
        r.add_get("/api/lookup/{device_id}", self._handle_api_lookup)
        r.add_post("/api/signal/{device_id}/offer", self._handle_signal_offer)
        r.add_get("/api/signal/{device_id}/poll", self._handle_signal_poll)
        r.add_post("/api/signal/{call_id}/answer", self._handle_signal_answer_post)
        r.add_get("/api/signal/{call_id}/answer", self._handle_signal_answer_get)

        self._runner: Optional[web.AppRunner] = None
        self._site: Optional[web.TCPSite] = None
        self._cleanup_task: Optional[asyncio.Task] = None
        self.running = False

    async def start(self) -> None:
        if self.running:
            return
        self._runner = web.AppRunner(self._app, access_log=None)
        await self._runner.setup()
        self._site = web.TCPSite(self._runner, self.host, self.port)
        await self._site.start()
        self.running = True
        self._cleanup_task = asyncio.create_task(self._cleanup_stale_loop())

    async def stop(self) -> None:
        if not self.running:
            return
        self.running = False
        if self._cleanup_task:
            self._cleanup_task.cancel()
            self._cleanup_task = None
        for ws in list(self.dir_sockets.values()):
            try:
                await ws.close()
            except Exception:
                pass
        for h in list(self.hosts.values()):
            if h.ws:
                try:
                    await h.ws.close()
                except Exception:
                    pass
        self.hosts.clear()
        self.dir_sockets.clear()
        self.sessions.clear()
        if self._runner is not None:
            await self._runner.cleanup()
            self._runner = None

    async def _cleanup_stale_loop(self) -> None:
        while self.running:
            await asyncio.sleep(15.0)
            now = time.time()
            for sid, sess in list(self.sessions.items()):
                if sess.host_ws is None and (now - sess.created_at) > 25.0:
                    self.sessions.pop(sid, None)
            for cid, ans in list(self.answers.items()):
                if now - ans.get("created_at", 0) > 45.0:
                    self.answers.pop(cid, None)

    async def _handle_health(self, _request: web.Request) -> web.Response:
        return web.json_response(
            {
                "status": "ok",
                "service": "Ultimate Vision Directory & Relay",
                "online_hosts": len(self.hosts),
                "active_sessions": len(self.sessions),
            },
            headers=CORS_HEADERS,
        )

    # ===== 9-DIGIT DIRECTORY & WEBRTC SIGNALING (CLOUDFLARE COMPATIBLE) =====
    async def _handle_dir_host_ws(self, request: web.Request) -> web.WebSocketResponse:
        dev_id = normalize_device_id(request.match_info["device_id"])
        ws = web.WebSocketResponse(heartbeat=25.0)
        await ws.prepare(request)
        enable_tcp_nodelay(ws)

        if len(dev_id) != 9:
            await ws.close()
            return ws

        old = self.dir_sockets.get(dev_id)
        if old and old is not ws and not old.closed:
            try:
                await old.close()
            except Exception:
                pass
        self.dir_sockets[dev_id] = ws

        try:
            async for msg in ws:
                if msg.type != WSMsgType.TEXT:
                    continue
                data = json.loads(msg.data)
                mtype = data.get("type")
                if mtype == "register":
                    existing = self.hosts.get(dev_id)
                    self.hosts[dev_id] = RegisteredHost(
                        device_id=dev_id,
                        name=str(data.get("name", "Ultimate Vision Host")),
                        ws=existing.ws if existing else None,
                        lan_ips=list(data.get("lan_ips", [])),
                        host_port=int(data.get("host_port", 19777)),
                        tunnel_wss=str(data.get("tunnel_wss", "")),
                        updated_at=time.time(),
                    )
                    await ws.send_json({"type": "registered", "device_id": dev_id})
                elif mtype == "webrtc_answer" and data.get("call_id"):
                    self.answers[str(data["call_id"])] = {
                        "sdp": str(data.get("sdp", "")),
                        "type": str(data.get("type_sdp", "answer")),
                        "created_at": time.time(),
                    }
                elif mtype == "ping":
                    h = self.hosts.get(dev_id)
                    if h:
                        h.updated_at = time.time()
                    await ws.send_json({"type": "pong"})
        except Exception:
            pass
        finally:
            if self.dir_sockets.get(dev_id) is ws:
                self.dir_sockets.pop(dev_id, None)
                h = self.hosts.get(dev_id)
                if h and (h.ws is None or h.ws.closed):
                    self.hosts.pop(dev_id, None)
        return ws

    async def _handle_api_register(self, request: web.Request) -> web.Response:
        body = await request.json()
        dev_id = normalize_device_id(str(body.get("device_id", "")))
        if len(dev_id) != 9:
            return web.json_response({"error": "Invalid 9-digit ID"}, status=400, headers=CORS_HEADERS)
        existing = self.hosts.get(dev_id)
        self.hosts[dev_id] = RegisteredHost(
            device_id=dev_id,
            name=str(body.get("name", "Ultimate Vision Host")),
            ws=existing.ws if existing else None,
            lan_ips=list(body.get("lan_ips", [])),
            host_port=int(body.get("host_port", 19777)),
            tunnel_wss=str(body.get("tunnel_wss", "")),
            updated_at=time.time(),
        )
        return web.json_response({"ok": True, "device_id": dev_id}, headers=CORS_HEADERS)

    async def _handle_api_lookup(self, request: web.Request) -> web.Response:
        dev_id = normalize_device_id(request.match_info["device_id"])
        h = self.hosts.get(dev_id)
        if not h:
            return web.json_response(
                {"online": False, "message": f"ID {dev_id} hiện không trực tuyến."},
                status=404,
                headers=CORS_HEADERS,
            )
        return web.json_response(
            {
                "online": True,
                "device_id": h.device_id,
                "name": h.name,
                "lan_ips": h.lan_ips,
                "host_port": h.host_port,
                "tunnel_wss": h.tunnel_wss,
            },
            headers=CORS_HEADERS,
        )

    async def _handle_signal_offer(self, request: web.Request) -> web.Response:
        dev_id = normalize_device_id(request.match_info["device_id"])
        if dev_id not in self.hosts:
            return web.json_response(
                {"error": f"ID {dev_id} hiện không trực tuyến."}, status=404, headers=CORS_HEADERS
            )
        body = await request.json()
        offer = {
            "call_id": str(body.get("call_id", secrets.token_hex(6))),
            "sdp": str(body.get("sdp", "")),
            "sdp_type": str(body.get("type", "offer")),
            "created_at": time.time(),
        }
        dws = self.dir_sockets.get(dev_id)
        if dws and not dws.closed:
            await dws.send_json({"type": "webrtc_offer", **offer})
        else:
            self.pending_offers.setdefault(dev_id, []).append(offer)
        return web.json_response({"ok": True, "call_id": offer["call_id"]}, headers=CORS_HEADERS)

    async def _handle_signal_poll(self, request: web.Request) -> web.Response:
        dev_id = normalize_device_id(request.match_info["device_id"])
        offers = self.pending_offers.pop(dev_id, [])
        return web.json_response({"offers": offers}, headers=CORS_HEADERS)

    async def _handle_signal_answer_post(self, request: web.Request) -> web.Response:
        call_id = request.match_info["call_id"]
        body = await request.json()
        self.answers[call_id] = {
            "sdp": str(body.get("sdp", "")),
            "type": str(body.get("type", "answer")),
            "created_at": time.time(),
        }
        return web.json_response({"ok": True}, headers=CORS_HEADERS)

    async def _handle_signal_answer_get(self, request: web.Request) -> web.Response:
        call_id = request.match_info["call_id"]
        ans = self.answers.pop(call_id, None)
        if not ans:
            return web.json_response({"ready": False}, headers=CORS_HEADERS)
        return web.json_response({"ready": True, "sdp": ans["sdp"], "type": ans["type"]}, headers=CORS_HEADERS)

    # ===== LEGACY WEBSOCKET RELAY =====
    async def _handle_control_ws(self, request: web.Request) -> web.WebSocketResponse:
        ws = web.WebSocketResponse(max_msg_size=64 * 1024 * 1024, heartbeat=25.0)
        await ws.prepare(request)
        enable_tcp_nodelay(ws)

        registered_id: Optional[str] = None
        try:
            first_msg = await asyncio.wait_for(ws.receive(), timeout=15.0)
            if first_msg.type != WSMsgType.TEXT:
                await ws.close()
                return ws

            payload = json.loads(first_msg.data)
            msg_type = payload.get("type")

            if msg_type == "register_host":
                dev_id = normalize_device_id(str(payload.get("device_id", "")))
                if len(dev_id) != 9:
                    await ws.send_json({"type": "error", "message": "Invalid 9-digit device ID"})
                    await ws.close()
                    return ws

                old = self.hosts.get(dev_id)
                if old and old.ws and old.ws is not ws:
                    try:
                        await old.ws.close()
                    except Exception:
                        pass

                registered_id = dev_id
                self.hosts[dev_id] = RegisteredHost(
                    device_id=dev_id,
                    name=str(payload.get("name", "Windows Host")),
                    ws=ws,
                    lan_ips=list(payload.get("lan_ips", [])),
                    host_port=int(payload.get("host_port", 19777)),
                    tunnel_wss=old.tunnel_wss if old else "",
                )
                await ws.send_json({"type": "registered", "device_id": dev_id})

                async for msg in ws:
                    if msg.type == WSMsgType.TEXT:
                        try:
                            data = json.loads(msg.data)
                            if data.get("type") == "keepalive":
                                await ws.send_json({"type": "keepalive_ack"})
                        except Exception:
                            pass
                    elif msg.type in (WSMsgType.CLOSE, WSMsgType.ERROR):
                        break

            elif msg_type == "connect_id":
                target_id = normalize_device_id(str(payload.get("target_id", "")))
                host_entry = self.hosts.get(target_id)
                if host_entry is None or host_entry.ws is None or host_entry.ws.closed:
                    await ws.send_json({
                        "type": "relay_error",
                        "message": f"ID {target_id} hiện không trực tuyến trên Relay Server.",
                    })
                    await ws.close()
                    return ws

                session_id = secrets.token_hex(12)
                pending = PendingSession(session_id=session_id, target_id=target_id, client_ws=ws)
                self.sessions[session_id] = pending

                try:
                    await host_entry.ws.send_json({
                        "type": "incoming_session",
                        "session_id": session_id,
                        "client_ip": request.remote,
                    })
                    await asyncio.wait_for(pending.ready.wait(), timeout=12.0)
                except asyncio.TimeoutError:
                    self.sessions.pop(session_id, None)
                    await ws.send_json({"type": "relay_error", "message": "Máy đích không phản hồi."})
                    await ws.close()
                    return ws

                host_ws = pending.host_ws
                if host_ws is None or host_ws.closed:
                    self.sessions.pop(session_id, None)
                    await ws.close()
                    return ws

                await ws.send_json({"type": "relay_paired", "session_id": session_id, "host_name": host_entry.name})
                await self._bridge_websockets(ws, host_ws)
                self.sessions.pop(session_id, None)
        except Exception:
            pass
        finally:
            if registered_id and self.hosts.get(registered_id) and self.hosts[registered_id].ws is ws:
                if registered_id not in self.dir_sockets:
                    self.hosts.pop(registered_id, None)
                else:
                    self.hosts[registered_id].ws = None
        return ws

    async def _handle_host_session_ws(self, request: web.Request) -> web.WebSocketResponse:
        session_id = request.match_info["session_id"]
        pending = self.sessions.get(session_id)
        ws = web.WebSocketResponse(max_msg_size=64 * 1024 * 1024, heartbeat=25.0)
        await ws.prepare(request)
        enable_tcp_nodelay(ws)

        if pending is None or pending.host_ws is not None:
            await ws.close()
            return ws

        pending.host_ws = ws
        pending.ready.set()
        try:
            while not ws.closed and session_id in self.sessions:
                await asyncio.sleep(0.25)
        except Exception:
            pass
        return ws

    @staticmethod
    async def _bridge_websockets(ws_a: web.WebSocketResponse, ws_b: web.WebSocketResponse) -> None:
        async def pipe(src: web.WebSocketResponse, dst: web.WebSocketResponse) -> None:
            async for msg in src:
                if dst.closed:
                    break
                if msg.type == WSMsgType.BINARY:
                    await dst.send_bytes(msg.data)
                elif msg.type == WSMsgType.TEXT:
                    await dst.send_str(msg.data)
                elif msg.type in (WSMsgType.CLOSE, WSMsgType.ERROR):
                    break

        t1 = asyncio.create_task(pipe(ws_a, ws_b))
        t2 = asyncio.create_task(pipe(ws_b, ws_a))
        _done, pending = await asyncio.wait({t1, t2}, return_when=asyncio.FIRST_COMPLETED)
        for p in pending:
            p.cancel()
        for ws in (ws_a, ws_b):
            if not ws.closed:
                try:
                    await ws.close()
                except Exception:
                    pass


async def run_standalone_relay(host: str = "0.0.0.0", port: int = DEFAULT_RELAY_PORT) -> None:
    srv = VeloDeskRelayServer(host=host, port=port)
    await srv.start()
    print(f"[Ultimate Vision Directory & Relay] Listening on http://{host}:{port} (ws://{host}:{port}/ws)")
    try:
        while True:
            await asyncio.sleep(3600)
    except (KeyboardInterrupt, asyncio.CancelledError):
        await srv.stop()


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="Ultimate Vision 9-Digit Directory & Relay Server")
    parser.add_argument("--host", default="0.0.0.0")
    parser.add_argument("--port", type=int, default=DEFAULT_RELAY_PORT)
    args = parser.parse_args()
    asyncio.run(run_standalone_relay(args.host, args.port))
