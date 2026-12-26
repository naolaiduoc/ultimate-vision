"""Direct UDP WebRTC P2P DataChannel transport for Ultimate Vision (15-35ms full-fiber speed over Internet).

Wraps aiortc.RTCPeerConnection + RTCDataChannel into the exact same async adapter interface as
WebSocket sessions, with transparent 16KB SCTP binary fragmentation & reassembly.
"""

from __future__ import annotations

import asyncio
import json
from dataclasses import dataclass
from typing import Any, Callable, Coroutine, Dict, Optional

from aiohttp import WSMsgType
from aiortc import RTCConfiguration, RTCIceServer, RTCPeerConnection, RTCSessionDescription
import aiortc.rtcdtlstransport as _dtls_mod

from velodesk.protocol import BinaryReassembler, split_binary_fragments

# Fix OpenSSL 3.5+ Post-Quantum ML-KEM inflating DTLS ClientHello >1500B UDP MTU inside aiortc
if not getattr(_dtls_mod, "_uv_dtls_mtu_patched", False):
    _orig_create_ssl_ctx = _dtls_mod.RTCCertificate._create_ssl_context

    def _uv_patched_create_ssl_ctx(self, *args, **kwargs):
        ctx = _orig_create_ssl_ctx(self, *args, **kwargs)
        try:
            from OpenSSL._util import lib as _ossl_lib

            _ossl_lib.SSL_CTX_set1_curves_list(ctx._context, b"X25519:P-256:P-384")
        except Exception:
            pass
        return ctx

    _dtls_mod.RTCCertificate._create_ssl_context = _uv_patched_create_ssl_ctx
    _dtls_mod._uv_dtls_mtu_patched = True

STUN_SERVERS = [
    RTCIceServer(urls=["stun:stun.l.google.com:19302", "stun:stun1.l.google.com:19302"]),
    RTCIceServer(urls=["stun:stun.cloudflare.com:3478"]),
]


@dataclass
class _DCMessage:
    type: WSMsgType
    data: Any


class WebRTCChannelAdapter:
    """Async adapter making an aiortc RTCDataChannel look identical to _WSAdapter for HostService."""

    def __init__(self, pc: RTCPeerConnection, dc: Any) -> None:
        self.pc = pc
        self.dc = dc
        self._closed = False
        self._queue: asyncio.Queue[Optional[_DCMessage]] = asyncio.Queue()
        self._reassembler = BinaryReassembler()
        self._frag_seq = 0

        @dc.on("message")
        def on_message(message: Any) -> None:
            if self._closed:
                return
            if isinstance(message, bytes):
                full = self._reassembler.feed(message)
                if full is not None:
                    self._queue.put_nowait(_DCMessage(WSMsgType.BINARY, full))
            elif isinstance(message, str):
                self._queue.put_nowait(_DCMessage(WSMsgType.TEXT, message))

        @dc.on("close")
        def on_close() -> None:
            self._mark_closed()

        @pc.on("connectionstatechange")
        async def on_state() -> None:
            if pc.connectionState in ("failed", "closed", "disconnected"):
                self._mark_closed()

    def _mark_closed(self) -> None:
        if not self._closed:
            self._closed = True
            self._queue.put_nowait(None)

    @property
    def closed(self) -> bool:
        return self._closed or getattr(self.dc, "readyState", "") != "open"

    def write_buffer_size(self) -> int:
        try:
            return int(getattr(self.dc, "bufferedAmount", 0) or 0)
        except Exception:
            return 0

    async def send_json(self, obj: Dict[str, Any]) -> None:
        if self.closed:
            return
        try:
            self.dc.send(json.dumps(obj))
        except Exception:
            self._mark_closed()

    async def send_bytes(self, data: bytes) -> None:
        if self.closed:
            return
        try:
            self._frag_seq = (self._frag_seq + 1) & 0xFFFF
            for part in split_binary_fragments(data, self._frag_seq):
                if self.closed:
                    break
                self.dc.send(part)
        except Exception:
            self._mark_closed()

    async def close(self) -> None:
        self._mark_closed()
        try:
            self.dc.close()
        except Exception:
            pass
        try:
            await self.pc.close()
        except Exception:
            pass

    def __aiter__(self):
        return self

    async def __anext__(self) -> _DCMessage:
        item = await self._queue.get()
        if item is None:
            raise StopAsyncIteration
        return item


async def create_webrtc_host_answer(
    offer_sdp: str,
    offer_type: str,
    on_session_ready: Callable[[WebRTCChannelAdapter], Coroutine[Any, Any, None]],
) -> Dict[str, str]:
    """Accept a Client's WebRTC SDP Offer, gather full STUN ICE candidates, and return SDP Answer.

    When the Client's 'uv' DataChannel opens, automatically dispatches `on_session_ready(adapter)`.
    """
    pc = RTCPeerConnection(configuration=RTCConfiguration(iceServers=STUN_SERVERS))
    session_started = False

    @pc.on("datachannel")
    def on_datachannel(channel: Any) -> None:
        nonlocal session_started
        if session_started:
            return
        session_started = True
        adapter = WebRTCChannelAdapter(pc, channel)

        def _launch() -> None:
            asyncio.create_task(on_session_ready(adapter))

        if channel.readyState == "open":
            _launch()
        else:
            @channel.on("open")
            def on_open() -> None:
                _launch()

    await pc.setRemoteDescription(RTCSessionDescription(sdp=offer_sdp, type=offer_type))
    answer = await pc.createAnswer()
    await pc.setLocalDescription(answer)

    # Wait up to 2.5s for full ICE gathering (host + srflx STUN public IP/port)
    gather_done = asyncio.Event()
    if pc.iceGatheringState == "complete":
        gather_done.set()
    else:
        @pc.on("icegatheringstatechange")
        def _on_gather() -> None:
            if pc.iceGatheringState == "complete":
                gather_done.set()

        try:
            await asyncio.wait_for(gather_done.wait(), timeout=2.5)
        except asyncio.TimeoutError:
            pass

    # Auto-close orphaned PeerConnection if client never completes ICE within 25s
    async def _guard_orphan() -> None:
        await asyncio.sleep(25.0)
        if not session_started and pc.connectionState not in ("connected", "closed"):
            try:
                await pc.close()
            except Exception:
                pass

    asyncio.create_task(_guard_orphan())
    assert pc.localDescription is not None
    return {
        "sdp": pc.localDescription.sdp,
        "type": pc.localDescription.type,
    }
