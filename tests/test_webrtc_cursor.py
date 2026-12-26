"""End-to-end test for 9-Digit ID Directory, UDP WebRTC P2P DataChannel, 16KB H.264 Fragmentation, and Real Win32 Cursor Sync."""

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

from velodesk.local_bridge import UltimateVisionCore
from velodesk.protocol import (
    BinType,
    BinaryReassembler,
    hash_auth_response_ci,
    pack_ping,
    unpack_h264_header,
    unpack_ping,
)


async def test_webrtc_p2p_and_cursor() -> None:
    core = UltimateVisionCore(ui_port=19897, start_local_relay=True, enable_internet_tunnel=False)
    port = await core.start()
    base = f"http://127.0.0.1:{port}"
    try:
        for _ in range(50):
            if core.host_service.directory_connected:
                break
            await asyncio.sleep(0.1)
        assert core.host_service.directory_connected, "Host failed to register on 9-Digit Directory"
        dev_id = core.config.device_id
        print(f"[PASS] Host registered 9-digit ID {dev_id} on Directory")

        async with aiohttp.ClientSession() as s:
            async with s.get(f"{base}/api/dir/lookup/{dev_id}") as r:
                lk = await r.json()
                assert r.status == 200 and lk["online"] is True
            print(f"[PASS] 9-digit ID Lookup OK -> {lk['name']} (lan={lk['lan_ips']})")

            pc = RTCPeerConnection(
                RTCConfiguration(iceServers=[RTCIceServer(urls=["stun:stun.l.google.com:19302"])])
            )
            dc = pc.createDataChannel("uv", ordered=True)
            reasm = BinaryReassembler()
            dc_open = asyncio.Event()
            done_ev = asyncio.Event()
            st = {"authed": False, "cursor": None, "frames": 0, "res": None, "rtt": None}

            @dc.on("open")
            def _on_open() -> None:
                dc_open.set()

            @dc.on("message")
            def _on_msg(msg) -> None:
                if isinstance(msg, str):
                    d = json.loads(msg)
                    t = d.get("type")
                    if t == "auth_challenge":
                        dc.send(
                            json.dumps({
                                "type": "auth_response",
                                "digest": hash_auth_response_ci(core.host_service.session_password, d["nonce"]),
                                "capabilities": {"webcodecs_h264": True, "gpu_tier": "high", "preset": "cad_crisp"},
                            })
                        )
                    elif t == "auth_ok":
                        st["authed"] = True
                        dc.send(pack_ping(time.perf_counter() * 1000.0))
                    elif t == "cursor_shape":
                        st["cursor"] = {
                            "visible": d["visible"],
                            "size": f"{d['w']}x{d['h']}",
                            "hotspot": (d["hx"], d["hy"]),
                            "png_bytes": len(d.get("png", "")),
                        }
                elif isinstance(msg, bytes):
                    full = reasm.feed(msg)
                    if full is None:
                        return
                    if full[0] == BinType.H264_FRAME:
                        _key, _seq, w, h, _ts, _p = unpack_h264_header(full)
                        st["frames"] += 1
                        st["res"] = f"{w}x{h}"
                    elif full[0] == BinType.PONG:
                        _, ts = unpack_ping(full)
                        st["rtt"] = time.perf_counter() * 1000.0 - ts
                if st["authed"] and st["cursor"] and st["frames"] >= 1 and st["rtt"] is not None:
                    done_ev.set()

            offer = await pc.createOffer()
            await pc.setLocalDescription(offer)
            g = asyncio.Event()
            if pc.iceGatheringState == "complete":
                g.set()
            else:
                @pc.on("icegatheringstatechange")
                def _ig() -> None:
                    if pc.iceGatheringState == "complete":
                        g.set()

                try:
                    await asyncio.wait_for(g.wait(), timeout=2.0)
                except asyncio.TimeoutError:
                    pass

            call_id = "p2ptest01"
            async with s.post(
                f"{base}/api/dir/offer/{dev_id}",
                json={"call_id": call_id, "sdp": pc.localDescription.sdp, "type": pc.localDescription.type},
            ) as r:
                assert r.status == 200

            ans = None
            for _ in range(50):
                async with s.get(f"{base}/api/dir/answer/{call_id}") as r:
                    d = await r.json()
                    if d.get("ready"):
                        ans = d
                        break
                await asyncio.sleep(0.12)
            assert ans is not None, "No WebRTC SDP answer received"

            await pc.setRemoteDescription(RTCSessionDescription(sdp=ans["sdp"], type=ans["type"]))
            await asyncio.wait_for(dc_open.wait(), timeout=8.0)
            await asyncio.wait_for(done_ev.wait(), timeout=8.0)
            print(
                f"[PASS] WEBRTC P2P 9-DIGIT ID LIVE: res={st['res']}, H264_frames={st['frames']}, "
                f"UDP_RTT={st['rtt']:.2f}ms, RealCursor={st['cursor']}"
            )
            await pc.close()
    finally:
        await core.stop()


if __name__ == "__main__":
    asyncio.run(asyncio.wait_for(test_webrtc_p2p_and_cursor(), timeout=25.0))
    print("\n=== WEBRTC P2P + 9-DIGIT DIRECTORY + REAL CURSOR PASSED 100% ===")
