"""Compact binary & JSON wire protocol for Ultimate Vision streaming, control, and 2-way file transfer."""

from __future__ import annotations

import hashlib
import socket
import struct
from enum import IntEnum
from typing import Any, Tuple


class BinType(IntEnum):
    """First byte of every binary WebSocket message."""

    H264_FRAME = 0x01       # Header + Annex-B H.264 NAL units
    JPEG_FULL = 0x02        # Full-frame crisp JPEG (also CAD 4:4:4 Still Refinement)
    JPEG_TILE = 0x03        # Dirty-rect JPEG tile update
    PING = 0x04             # 8-byte float64 client timestamp (ms)
    PONG = 0x05             # 8-byte float64 echoed timestamp (ms)
    FILE_CHUNK = 0x06       # Upload Client -> Host: 1B type + 8B file_id + payload
    FILE_DOWN_CHUNK = 0x07  # Download Host -> Client: 1B type + 8B file_id + payload
    FRAG = 0x08             # WebRTC 16KB SCTP binary fragment: 1B type + 2B msg_id + 2B idx + 2B total + chunk
    MOUSE_MOVE_BIN = 0x10   # Ultra-fast 14-byte binary mouse move


H264_HEADER = struct.Struct("!BBIHHd")
JPEG_FULL_HEADER = struct.Struct("!BBIHHd")
JPEG_TILE_HEADER = struct.Struct("!BBIHHHHHHd")
PING_STRUCT = struct.Struct("!Bd")
MOUSE_MOVE_STRUCT = struct.Struct("!BBffhh")
FILE_CHUNK_HEADER = struct.Struct("!B8s")
FRAG_HEADER = struct.Struct("!BHHH")
WEBRTC_SAFE_CHUNK = 14800  # Safe below 16KB SCTP maxMessageSize across Chrome/Edge/Firefox/aiortc


def enable_tcp_nodelay(ws: Any) -> None:
    try:
        transport = None
        if hasattr(ws, "_req") and ws._req is not None:
            transport = ws._req.transport
        elif hasattr(ws, "_response") and ws._response is not None:
            transport = ws._response.connection.transport
        elif hasattr(ws, "_writer") and ws._writer is not None:
            transport = ws._writer.transport
        if transport is not None:
            sock = transport.get_extra_info("socket")
            if sock is not None:
                sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
    except Exception:
        pass


def get_ws_write_buffer_size(ws: Any) -> int:
    try:
        transport = None
        if hasattr(ws, "_writer") and ws._writer is not None:
            transport = ws._writer.transport
        elif hasattr(ws, "_req") and ws._req is not None:
            transport = ws._req.transport
        if transport is not None and hasattr(transport, "get_write_buffer_size"):
            return int(transport.get_write_buffer_size())
    except Exception:
        pass
    return 0


def pack_h264_frame(
    payload: bytes, seq: int, width: int, height: int, ts_ms: float, is_keyframe: bool
) -> bytes:
    flags = 0x01 if is_keyframe else 0x00
    return H264_HEADER.pack(BinType.H264_FRAME, flags, seq & 0xFFFFFFFF, width, height, ts_ms) + payload


def unpack_h264_header(data: bytes) -> Tuple[bool, int, int, int, float, bytes]:
    _, flags, seq, width, height, ts_ms = H264_HEADER.unpack_from(data, 0)
    return bool(flags & 0x01), seq, width, height, ts_ms, data[H264_HEADER.size :]


def pack_jpeg_full(
    payload: bytes, seq: int, width: int, height: int, ts_ms: float, is_still_refine: bool = False
) -> bytes:
    flags = 0x01 if is_still_refine else 0x00
    return JPEG_FULL_HEADER.pack(BinType.JPEG_FULL, flags, seq & 0xFFFFFFFF, width, height, ts_ms) + payload


def pack_jpeg_tile(
    payload: bytes, seq: int, frame_w: int, frame_h: int, x: int, y: int, w: int, h: int, ts_ms: float
) -> bytes:
    return (
        JPEG_TILE_HEADER.pack(BinType.JPEG_TILE, 0, seq & 0xFFFFFFFF, frame_w, frame_h, x, y, w, h, ts_ms)
        + payload
    )


def pack_ping(ts_ms: float, is_pong: bool = False) -> bytes:
    return PING_STRUCT.pack(BinType.PONG if is_pong else BinType.PING, ts_ms)


def unpack_ping(data: bytes) -> Tuple[int, float]:
    msg_type, ts_ms = PING_STRUCT.unpack_from(data, 0)
    return msg_type, ts_ms


def unpack_mouse_move(data: bytes) -> Tuple[int, float, float, int, int]:
    _, mode, nx, ny, dx, dy = MOUSE_MOVE_STRUCT.unpack_from(data, 0)
    return mode, nx, ny, dx, dy


def pack_file_chunk(file_id: str, payload: bytes, download: bool = False) -> bytes:
    fid_bytes = file_id.encode("ascii", errors="ignore")[:8].ljust(8, b"0")
    btype = BinType.FILE_DOWN_CHUNK if download else BinType.FILE_CHUNK
    return FILE_CHUNK_HEADER.pack(btype, fid_bytes) + payload


def unpack_file_chunk(data: bytes) -> Tuple[str, bytes]:
    _, fid_bytes = FILE_CHUNK_HEADER.unpack_from(data, 0)
    return fid_bytes.decode("ascii", errors="ignore"), data[FILE_CHUNK_HEADER.size :]


def split_binary_fragments(data: bytes, msg_id: int, max_chunk: int = WEBRTC_SAFE_CHUNK) -> list[bytes]:
    """Split binary payloads >15KB into WebRTC-SCTP-safe fragments with 7-byte header."""
    if len(data) <= max_chunk:
        return [data]
    total = (len(data) + max_chunk - 1) // max_chunk
    mid = msg_id & 0xFFFF
    out: list[bytes] = []
    for idx in range(total):
        chunk = data[idx * max_chunk : (idx + 1) * max_chunk]
        out.append(FRAG_HEADER.pack(BinType.FRAG, mid, idx, total) + chunk)
    return out


class BinaryReassembler:
    """Reassembles BinType.FRAG packets back into complete original binary payloads."""

    def __init__(self) -> None:
        self._pending: dict[int, list[bytes | None]] = {}

    def feed(self, data: bytes) -> bytes | None:
        if not data or data[0] != BinType.FRAG:
            return data
        if len(data) < FRAG_HEADER.size:
            return None
        _, mid, idx, total = FRAG_HEADER.unpack_from(data, 0)
        if total <= 0 or idx >= total:
            return None
        slots = self._pending.get(mid)
        if slots is None or len(slots) != total:
            if len(self._pending) > 32:
                self._pending.clear()
            slots = [None] * total
            self._pending[mid] = slots
        slots[idx] = data[FRAG_HEADER.size :]
        if all(s is not None for s in slots):
            self._pending.pop(mid, None)
            return b"".join(slots)  # type: ignore[arg-type]
        return None


def hash_auth_response(password: str, nonce: str) -> str:
    """Case-sensitive salted SHA-256 (for custom personal passwords) & case-insensitive helper."""
    return hashlib.sha256(f"{nonce}:{password.strip()}".encode("utf-8")).hexdigest()


def hash_auth_response_ci(password: str, nonce: str) -> str:
    return hashlib.sha256(f"{nonce}:{password.strip().upper()}".encode("utf-8")).hexdigest()


def extract_avc_codec_string(annex_b: bytes) -> str | None:
    n = len(annex_b)
    i = 0
    while i < n - 6:
        if annex_b[i] == 0 and annex_b[i + 1] == 0:
            if annex_b[i + 2] == 1:
                nal_start = i + 3
            elif annex_b[i + 2] == 0 and annex_b[i + 3] == 1:
                nal_start = i + 4
            else:
                i += 1
                continue
            if nal_start + 3 < n:
                nal_type = annex_b[nal_start] & 0x1F
                if nal_type == 7:
                    profile = annex_b[nal_start + 1]
                    constraints = annex_b[nal_start + 2]
                    level = annex_b[nal_start + 3]
                    return f"avc1.{profile:02x}{constraints:02x}{level:02x}"
            i = nal_start
        else:
            i += 1
    return None
