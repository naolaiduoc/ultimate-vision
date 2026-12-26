"""Comprehensive end-to-end test suite for Ultimate Vision (Internet, LAN, Relay, 2-Way File, Personal Password)."""

from __future__ import annotations

import asyncio
import ctypes
import hashlib
import json
import os
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import aiohttp
import numpy as np

from velodesk.capture import ScreenCapturer, list_monitors
from velodesk.config import AppConfig, generate_device_id
from velodesk.encoder import AdaptiveH264Encoder, AdaptiveTileEncoder
from velodesk.gpu_probe import get_system_report
from velodesk.host_service import HostService
from velodesk.input_win32 import CODE_TO_VK, INPUT
from velodesk.internet_tunnel import InternetTunnelManager
from velodesk.local_bridge import UltimateVisionCore
from velodesk.protocol import (
    BinType,
    extract_avc_codec_string,
    hash_auth_response,
    hash_auth_response_ci,
    pack_file_chunk,
    pack_ping,
    unpack_file_chunk,
    unpack_h264_header,
    unpack_ping,
)
from velodesk.relay_server import VeloDeskRelayServer


def test_win32_and_capture_encoders() -> None:
    expected = 40 if ctypes.sizeof(ctypes.c_void_p) == 8 else 28
    assert ctypes.sizeof(INPUT) == expected
    assert "AltLeft" in CODE_TO_VK and "F3" in CODE_TO_VK and "F4" in CODE_TO_VK

    rep = get_system_report(force_refresh=True)
    assert rep["gpus"] and rep["recommended_encoder"] in ("h264_nvenc", "h264_qsv", "h264_amf", "h264_mf", "libx264")
    cap = ScreenCapturer(0, "auto", 60)
    time.sleep(0.05)
    frame, _ = cap.grab()
    assert frame is not None and frame.shape[2] == 4
    cap.close()

    h, w = frame.shape[:2]
    enc = AdaptiveH264Encoder(w, h, 60, 12.0, "auto", src_matches_target=True)
    pkts = enc.encode(frame)
    assert pkts and pkts[0].is_keyframe and extract_avc_codec_string(pkts[0].data)
    enc.close()
    print(f"[PASS] Win32 + DXGI ({w}x{h}) + {rep['recommended_encoder']} verified")


async def test_personal_pwd_and_2way_file_transfer() -> None:
    host_port = 19878
    cfg = AppConfig(device_id=generate_device_id(), device_name="UV-Workstation", host_port=host_port, relay_enabled=False)
    cfg.personal_password = "MyCustomPass#2026"
    host = HostService(cfg)
    await host.start()

    # Create a temporary test file on Host to verify Host -> Client DOWNLOAD
    with tempfile.NamedTemporaryFile(delete=False, suffix="_from_host.bin") as tf:
        host_file_data = os.urandom(200 * 1024)
        tf.write(host_file_data)
        host_file_path = Path(tf.name)
    expected_down_sha = hashlib.sha256(host_file_data).hexdigest()

    try:
        async with aiohttp.ClientSession() as sess:
            async with sess.ws_connect(f"ws://127.0.0.1:{host_port}/ws", max_msg_size=64 * 1024 * 1024) as ws:
                ch = json.loads((await ws.receive()).data)
                # Authenticate using CUSTOM PERSONAL PASSWORD (not session password!)
                await ws.send_json({
                    "type": "auth_response",
                    "digest": hash_auth_response_ci("MyCustomPass#2026", ch["nonce"]),
                    "digest_exact": hash_auth_response("MyCustomPass#2026", ch["nonce"]),
                    "capabilities": {"webcodecs_h264": True, "gpu_tier": "high", "preset": "cad_crisp"},
                })

                authed = False
                roots_ok = False
                upload_saved = None
                down_buf = bytearray()
                down_done = False

                upload_bytes = os.urandom(180 * 1024)
                expected_up_sha = hashlib.sha256(upload_bytes).hexdigest()

                t0 = time.monotonic()
                while time.monotonic() - t0 < 8.0:
                    msg = await asyncio.wait_for(ws.receive(), timeout=3.0)
                    if msg.type == aiohttp.WSMsgType.TEXT:
                        d = json.loads(msg.data)
                        t = d.get("type")
                        if t == "auth_ok":
                            authed = True
                            # 1. Browse remote drives
                            await ws.send_json({"type": "fs_list", "path": ""})
                            # 2. Request Host -> Client download
                            await ws.send_json({"type": "fs_download", "path": str(host_file_path), "file_id": "down0001"})
                            # 3. Perform Client -> Host upload
                            await ws.send_json({"type": "file_start", "file_id": "up000001", "name": "_uv_up_test.bin", "size": len(upload_bytes)})
                            await ws.send_bytes(pack_file_chunk("up000001", upload_bytes, download=False))
                            await ws.send_json({"type": "file_end", "file_id": "up000001"})
                        elif t == "fs_list_result":
                            assert len(d.get("items", [])) >= 1
                            roots_ok = True
                        elif t == "file_saved":
                            upload_saved = Path(d["path"])
                        elif t == "file_down_end":
                            down_done = True
                    elif msg.type == aiohttp.WSMsgType.BINARY:
                        if msg.data[0] == BinType.FILE_DOWN_CHUNK:
                            _fid, chunk = unpack_file_chunk(msg.data)
                            down_buf.extend(chunk)
                    if authed and roots_ok and upload_saved and down_done:
                        break

                assert authed, "Custom personal password auth failed!"
                assert roots_ok, "Remote fs_list failed!"
                assert upload_saved and upload_saved.exists()
                assert hashlib.sha256(upload_saved.read_bytes()).hexdigest() == expected_up_sha
                upload_saved.unlink(missing_ok=True)
                assert down_done and hashlib.sha256(bytes(down_buf)).hexdigest() == expected_down_sha
                print("[PASS] Custom Personal Password + 2-Way File Transfer (Upload 180KB + Download 200KB SHA-256) verified")
    finally:
        host_file_path.unlink(missing_ok=True)
        await host.stop()


async def test_live_public_internet_connection() -> None:
    host_port = 19879
    cfg = AppConfig(device_id=generate_device_id(), device_name="UV-InternetHost", host_port=host_port, relay_enabled=False)
    host = HostService(cfg)
    await host.start()
    tun = InternetTunnelManager(local_port=host_port)
    await tun.start()
    try:
        for _ in range(150):
            if tun.status == "online":
                break
            await asyncio.sleep(0.1)
        assert tun.status == "online" and tun.public_url.startswith("wss://"), f"Internet tunnel failed: {tun.get_info()}"

        async with aiohttp.ClientSession() as sess:
            async with sess.ws_connect(tun.public_url, timeout=12.0) as ws:
                ch = json.loads((await asyncio.wait_for(ws.receive(), timeout=8.0)).data)
                await ws.send_json({
                    "type": "auth_response",
                    "digest": hash_auth_response_ci(host.session_password, ch["nonce"]),
                    "capabilities": {"webcodecs_h264": True, "gpu_tier": "high", "preset": "ultra_low_latency"},
                })
                authed = False
                frames = 0
                rtt = None
                t0 = time.monotonic()
                while time.monotonic() - t0 < 8.0:
                    m = await asyncio.wait_for(ws.receive(), timeout=5.0)
                    if m.type == aiohttp.WSMsgType.TEXT:
                        d = json.loads(m.data)
                        if d.get("type") == "auth_ok":
                            authed = True
                            await ws.send_bytes(pack_ping(time.perf_counter() * 1000.0))
                            await ws.send_json({"type": "request_keyframe"})
                    elif m.type == aiohttp.WSMsgType.BINARY:
                        if m.data[0] == BinType.H264_FRAME:
                            frames += 1
                        elif m.data[0] == BinType.PONG:
                            _, ts = unpack_ping(m.data)
                            rtt = time.perf_counter() * 1000.0 - ts
                    if authed and frames >= 1 and rtt is not None:
                        break
                assert authed and frames >= 1 and rtt is not None
                print(f"[PASS] Public Internet TLS WSS ({tun.internet_code}): H264={frames}, RTT={rtt:.1f}ms")
    finally:
        await tun.stop()
        await host.stop()


async def test_local_bridge_apis() -> None:
    core = UltimateVisionCore(ui_port=19892, start_local_relay=False, enable_internet_tunnel=False)
    port = await core.start()
    base = f"http://127.0.0.1:{port}"
    try:
        async with aiohttp.ClientSession() as s:
            for p in ["/", "/favicon.png", "/assets/app.js", "/assets/styles.css", "/api/state", "/api/system"]:
                async with s.get(base + p) as r:
                    assert r.status == 200, f"GET {p} -> {r.status}"
            # Saved IP add -> pin -> delete
            async with s.post(base + "/api/connections", json={"target": "192.168.1.99:19777", "mode": "lan", "label": "Test PC"}) as r:
                items = (await r.json())["saved_connections"]
                tid = next(x["id"] for x in items if x["target"] == "192.168.1.99:19777")
            async with s.post(base + "/api/connections/pin", json={"id": tid}) as r:
                assert r.status == 200
            async with s.post(base + "/api/connections/delete", json={"id": tid}) as r:
                assert r.status == 200
        print("[PASS] Ultimate Vision Light UI & Saved Connections REST APIs verified")
    finally:
        await core.stop()


def main() -> None:
    test_win32_and_capture_encoders()
    asyncio.run(test_personal_pwd_and_2way_file_transfer())
    asyncio.run(test_live_public_internet_connection())
    asyncio.run(test_local_bridge_apis())
    print("\n=== ALL ULTIMATE VISION CHECKS PASSED 100% ===")


if __name__ == "__main__":
    main()
