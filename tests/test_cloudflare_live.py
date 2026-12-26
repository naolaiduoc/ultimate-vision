"""End-to-end live test against deployed Cloudflare Workers 9-Digit Directory & WebRTC P2P Signaling."""

from __future__ import annotations

import asyncio
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import aiohttp
from aiortc import RTCConfiguration, RTCIceServer, RTCPeerConnection, RTCSessionDescription

import velodesk.webrtc_transport  # applies OpenSSL 3.5 DTLS MTU fix
from velodesk.config import AppConfig, generate_device_id
from velodesk.host_service import HostService
from velodesk.protocol import (
    BinType,
    BinaryReassembler,
    hash_auth_response_ci,
    pack_ping,
    unpack_h264_header,
    unpack_ping,
)

CF_URL = "https://ultimate-vision-directory.ultimate-vision-remote.workers.dev"


async def test_live_cloudflare_p2p() -> None:
    async with aiohttp.ClientSession() as s:
        async with s.get(CF_URL + "/health", timeout=10) as r:
            h = await r.json()
            assert r.status == 200 and h["status"] == "ok", h
            print("[PASS] LIVE Cloudflare Worker /health:", h)

    cfg = AppConfig(
        device_id=generate_device_id(),
        device_name="Cloudflare-P2P-TestPC",
        host_port=19879,
        directory_url=CF_URL,
        relay_enabled=False,
    )
    host = HostService(cfg)
    await host.start()
    try:
        for _ in range(80):
            if host.directory_connected:
                break
            await asyncio.sleep(0.1)
        assert host.directory_connected, f"Host failed to connect to Cloudflare Worker: {host.directory_error}"
        dev_id = cfg.device_id
        print(f"[PASS] Host registered 9-digit ID {dev_id} on LIVE Cloudflare Worker!")

        async with aiohttp.ClientSession() as s:
            async with s.get(f"{CF_URL}/api/lookup/{dev_id}", timeout=10) as r:
                lk = await r.json()
                assert r.status == 200 and lk["online"] is True, lk
            print("[PASS] LIVE Cloudflare 9-digit Lookup OK:", lk["name"], "lan=", lk["lan_ips"])

            pc = RTCPeerConnection(
                RTCConfiguration(iceServers=[RTCIceServer(urls=["stun:stun.l.google.com:19302"])])
            )
            dc = pc.createDataChannel("uv", ordered=True)
            reasm = BinaryReassembler()
            dc_open = asyncio.Event()
            done_ev = asyncio.Event()
            st = {"authed": False, "cursor": None, "frames": 0, "res": "", "rtt": None}

            @dc.on("open")
            def _open() -> None:
                dc_open.set()

            @dc.on("message")
            def _msg(msg) -> None:
                if isinstance(msg, str):
                    d = json.loads(msg)
                    t = d.get("type")
                    if t == "auth_challenge":
                        dc.send(json.dumps({
                            "type": "auth_response",
                            "digest": hash_auth_response_ci(host.session_password, d["nonce"]),
                            "capabilities": {"webcodecs_h264": True, "gpu_tier": "high", "preset": "cad_crisp"},
                        }))
                    elif t == "auth_ok":
                        st["authed"] = True
                        dc.send(pack_ping(time.perf_counter() * 1000.0))
                    elif t == "cursor_shape":
                        st["cursor"] = (d["visible"], f"{d['w']}x{d['h']}", (d["hx"], d["hy"]), len(d.get("png", "")))
                elif isinstance(msg, bytes):
                    full = reasm.feed(msg)
                    if full is None:
                        return
                    if full[0] == BinType.H264_FRAME:
                        _k, _sq, w, h, _ts, _p = unpack_h264_header(full)
                        st["frames"] += 1
                        st["res"] = f"{w}x{h}"
                    elif full[0] == BinType.PONG:
                        _, ts = unpack_ping(full)
                        st["rtt"] = time.perf_counter() * 1000.0 - ts
                if st["authed"] and st["cursor"] and st["frames"] >= 1 and st["rtt"] is not None:
                    done_ev.set()

            await pc.setLocalDescription(await pc.createOffer())
            call_id = f"{dev_id}_livecf01"
            async with s.post(
                f"{CF_URL}/api/signal/{dev_id}/offer",
                json={"call_id": call_id, "sdp": pc.localDescription.sdp, "type": pc.localDescription.type},
                timeout=10,
            ) as r:
                assert r.status == 200, await r.text()

            ans = None
            for _ in range(50):
                async with s.get(f"{CF_URL}/api/signal/{call_id}/answer", timeout=10) as r:
                    d = await r.json()
                    if d.get("ready"):
                        ans = d
                        break
                await asyncio.sleep(0.15)
            assert ans is not None, "No WebRTC answer from Cloudflare Worker"

            await pc.setRemoteDescription(RTCSessionDescription(sdp=ans["sdp"], type=ans["type"]))
            await asyncio.wait_for(dc_open.wait(), timeout=8.0)
            await asyncio.wait_for(done_ev.wait(), timeout=8.0)
            print(
                f"[PASS] LIVE CLOUDFLARE 9-DIGIT WEBRTC P2P + REAL CURSOR: "
                f"res={st['res']}, H264={st['frames']}, RTT={st['rtt']:.2f}ms, Cursor={st['cursor']}"
            )
            await pc.close()
    finally:
        await host.stop()


if __name__ == "__main__":
    asyncio.run(asyncio.wait_for(test_live_cloudflare_p2p(), timeout=30.0))
    print("\n=== LIVE CLOUDFLARE WORKER 9-DIGIT WEBRTC P2P PASSED 100% ===")
