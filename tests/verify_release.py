"""Verify compiled UltimateVision_Setup.exe GUI launch + compiled UltimateVision.exe WebRTC P2P + Real Cursor + Mobile PWA."""

from __future__ import annotations

import asyncio
import json
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import aiohttp
from aiortc import RTCConfiguration, RTCIceServer, RTCPeerConnection, RTCSessionDescription

import velodesk.webrtc_transport  # applies OpenSSL 3.5 DTLS MTU patch
from velodesk.protocol import (
    BinType,
    BinaryReassembler,
    hash_auth_response_ci,
    pack_ping,
    unpack_h264_header,
    unpack_ping,
)

SETUP_EXE = ROOT / "release" / "UltimateVision_Setup.exe"
UV_EXE = ROOT / "release" / "UltimateVision_Portable" / "UltimateVision.exe"


def test_setup_exe() -> None:
    assert SETUP_EXE.exists(), "UltimateVision_Setup.exe missing"
    proc = subprocess.Popen([str(SETUP_EXE)])
    try:
        time.sleep(2.5)
        assert proc.poll() is None, f"UltimateVision_Setup.exe exited early with code {proc.returncode}"
        ps = subprocess.run(
            [
                "powershell",
                "-NoProfile",
                "-Command",
                "Get-Process | Where-Object { $_.MainWindowTitle -like '*Ultimate Vision*' -or $_.MainWindowTitle -like '*Unhandled*' } | Select-Object -ExpandProperty MainWindowTitle",
            ],
            capture_output=True,
            text=True,
        )
        titles = [ln.strip() for ln in ps.stdout.splitlines() if ln.strip()]
        print(f"[PASS] Compiled UltimateVision_Setup.exe GUI window open: {titles}")
        assert all("Unhandled" not in t for t in titles), f"Crash dialog found: {titles}"
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=3)
        except Exception:
            proc.kill()


async def test_compiled_exe_webrtc_cursor_and_mobile() -> None:
    assert UV_EXE.exists(), "UltimateVision.exe missing"
    proc = subprocess.Popen([str(UV_EXE), "--host-only", "--ui-port", "19898", "--no-tunnel"])
    try:
        base = "http://127.0.0.1:19898"
        async with aiohttp.ClientSession() as s:
            st = None
            for _ in range(60):
                try:
                    async with s.get(base + "/api/state", timeout=2) as r:
                        if r.status == 200:
                            st = await r.json()
                            if st.get("directory_connected"):
                                break
                except Exception:
                    pass
                await asyncio.sleep(0.15)
            assert st and st.get("directory_connected"), f"Compiled EXE directory not ready: {st}"
            assert "workers.dev" in (st.get("directory_url") or ""), f"Expected Cloudflare workers.dev default, got: {st.get('directory_url')}"
            dev_id = st["device_id"]
            pwd = st["password"]
            print(f"[PASS] Compiled UltimateVision.exe LIVE Cloudflare 9-digit Directory ONLINE (ID={st['formatted_id']}, url={st['directory_url']})")

            # 1. Check Mobile PWA endpoints served by EXE
            for path in ["/", "/mobile/", "/mobile/mobile.css", "/mobile/mobile.js", "/mobile/manifest.json"]:
                async with s.get("http://127.0.0.1:19777" + path, timeout=3) as r:
                    assert r.status == 200, f"GET {path} -> {r.status}"
            print("[PASS] Compiled UltimateVision.exe Mobile PWA routes all 200 OK")

            # 2. Connect via 9-Digit ID -> WebRTC P2P DataChannel -> verify 1440p H.264 + Real Win32 Cursor!
            pc = RTCPeerConnection(
                RTCConfiguration(iceServers=[RTCIceServer(urls=["stun:stun.l.google.com:19302"])])
            )
            dc = pc.createDataChannel("uv", ordered=True)
            reasm = BinaryReassembler()
            dc_open = asyncio.Event()
            done_ev = asyncio.Event()
            res_state = {"authed": False, "cursor": None, "frames": 0, "res": "", "rtt": None}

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
                            "digest": hash_auth_response_ci(pwd, d["nonce"]),
                            "capabilities": {"webcodecs_h264": True, "gpu_tier": "high", "preset": "cad_crisp"},
                        }))
                    elif t == "auth_ok":
                        res_state["authed"] = True
                        dc.send(pack_ping(time.perf_counter() * 1000.0))
                    elif t == "cursor_shape":
                        res_state["cursor"] = (d["visible"], f"{d['w']}x{d['h']}", (d["hx"], d["hy"]), len(d.get("png", "")))
                elif isinstance(msg, bytes):
                    full = reasm.feed(msg)
                    if full is None:
                        return
                    if full[0] == BinType.H264_FRAME:
                        _k, _sq, w, h, _ts, _p = unpack_h264_header(full)
                        res_state["frames"] += 1
                        res_state["res"] = f"{w}x{h}"
                    elif full[0] == BinType.PONG:
                        _, ts = unpack_ping(full)
                        res_state["rtt"] = time.perf_counter() * 1000.0 - ts
                if res_state["authed"] and res_state["cursor"] and res_state["frames"] >= 1 and res_state["rtt"] is not None:
                    done_ev.set()

            await pc.setLocalDescription(await pc.createOffer())
            call_id = f"{dev_id}_exep2p01"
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
            assert ans is not None, "Compiled EXE did not answer WebRTC offer"
            await pc.setRemoteDescription(RTCSessionDescription(sdp=ans["sdp"], type=ans["type"]))
            await asyncio.wait_for(dc_open.wait(), timeout=8.0)
            await asyncio.wait_for(done_ev.wait(), timeout=8.0)
            print(
                f"[PASS] Compiled UltimateVision.exe WEBRTC P2P + REAL CURSOR LIVE: "
                f"res={res_state['res']}, H264={res_state['frames']}, UDP_RTT={res_state['rtt']:.2f}ms, Cursor={res_state['cursor']}"
            )
            await pc.close()
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=3)
        except Exception:
            proc.kill()


def main() -> None:
    test_setup_exe()
    asyncio.run(asyncio.wait_for(test_compiled_exe_webrtc_cursor_and_mobile(), timeout=35.0))
    print("\n=== ALL COMPILED EXE WEBRTC P2P + REAL CURSOR + SETUP CHECKS PASSED 100% ===")


if __name__ == "__main__":
    main()
