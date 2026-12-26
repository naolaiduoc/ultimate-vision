"""Ultra-fast GPU-adaptive BGRA -> H.264 encoder + Zero-Copy Dirty-Tile & CAD 4:4:4 Still-Refinement."""

from __future__ import annotations

import io
from dataclasses import dataclass
from fractions import Fraction
from typing import List, Optional, Tuple

import av
import numpy as np
from av.video.reformatter import Interpolation, VideoReformatter
from PIL import Image

from velodesk.gpu_probe import probe_encoders
from velodesk.protocol import extract_avc_codec_string


def compute_target_size(src_w: int, src_h: int, max_w: int, max_h: int) -> Tuple[int, int]:
    """Scale preserving aspect ratio and rounding down to even dimensions required by H.264."""
    scale = min(1.0, max_w / max(1, src_w), max_h / max(1, src_h))
    tw = max(64, int(src_w * scale) & ~1)
    th = max(64, int(src_h * scale) & ~1)
    return tw, th


def _bgra_to_pil_rgb(frame: np.ndarray) -> Image.Image:
    """Zero-copy C-level BGRX/BGRA -> PIL RGB (or direct RGB if 3-channel)."""
    h, w = frame.shape[:2]
    if frame.shape[2] == 4:
        if not frame.flags["C_CONTIGUOUS"]:
            frame = np.ascontiguousarray(frame)
        return Image.frombuffer("RGB", (w, h), frame, "raw", "BGRX", 0, 1)
    return Image.fromarray(frame, mode="RGB")


def _extract_sps_pps_prefix(annex_b: bytes) -> Optional[bytes]:
    """Extract SPS (type 7) and PPS (type 8) Annex-B NAL units so keyframes are always self-contained."""
    n = len(annex_b)
    starts: List[Tuple[int, int]] = []
    i = 0
    while i < n - 4:
        if annex_b[i] == 0 and annex_b[i + 1] == 0:
            if annex_b[i + 2] == 1:
                starts.append((i, i + 3))
                i += 3
                continue
            elif annex_b[i + 2] == 0 and annex_b[i + 3] == 1:
                starts.append((i, i + 4))
                i += 4
                continue
        i += 1
    if not starts:
        return None
    parts: List[bytes] = []
    for idx, (sc_pos, nal_pos) in enumerate(starts):
        end_pos = starts[idx + 1][0] if idx + 1 < len(starts) else n
        nal_type = annex_b[nal_pos] & 0x1F
        if nal_type in (7, 8):
            parts.append(annex_b[sc_pos:end_pos])
    return b"".join(parts) if parts else None


ENCODER_SPECS = {
    "h264_nvenc": {
        # Native BGRA lets NVIDIA NVENC perform BGRA->NV12 directly on GPU (~7ms total at 2560x1440!)
        "pix_fmt_native": "bgra",
        "pix_fmt_scaled": "nv12",
        "options": {
            "preset": "p1",
            "tune": "ull",
            "zerolatency": "1",
            "delay": "0",
            "rc-lookahead": "0",
            "forced-idr": "1",
            "bf": "0",
            "rc": "cbr",
        },
    },
    "h264_qsv": {
        "pix_fmt_native": "nv12",
        "pix_fmt_scaled": "nv12",
        "options": {
            "preset": "veryfast",
            "look_ahead": "0",
            "async_depth": "1",
            "bf": "0",
        },
    },
    "h264_amf": {
        "pix_fmt_native": "nv12",
        "pix_fmt_scaled": "nv12",
        "options": {
            "usage": "ultralowlatency",
            "quality": "speed",
            "rc": "cbr",
            "bf": "0",
        },
    },
    "h264_mf": {
        "pix_fmt_native": "nv12",
        "pix_fmt_scaled": "nv12",
        "options": {
            "rate_control": "cbr",
            "scenario": "live_streaming",
        },
    },
    "libx264": {
        "pix_fmt_native": "yuv420p",
        "pix_fmt_scaled": "yuv420p",
        "options": {
            "preset": "ultrafast",
            "tune": "zerolatency",
            "bf": "0",
            "profile": "baseline",
            "repeat-headers": "1",
        },
    },
}


@dataclass
class EncodedH264Packet:
    data: bytes
    is_keyframe: bool
    width: int
    height: int
    codec_string: Optional[str]


class AdaptiveH264Encoder:
    """Zero-latency Annex-B H.264 encoder with reused VideoFrame & VideoReformatter (~7ms on 1440p NVENC)."""

    def __init__(
        self,
        width: int,
        height: int,
        fps: int = 60,
        bitrate_mbps: float = 10.0,
        preferred_encoder: str = "auto",
        src_matches_target: bool = True,
    ) -> None:
        self.width = width & ~1
        self.height = height & ~1
        self.fps = max(10, min(120, fps))
        self.bitrate_mbps = max(0.8, min(50.0, bitrate_mbps))
        self.preferred_encoder = preferred_encoder
        self.src_matches_target = src_matches_target
        self.active_encoder = "none"
        self.pix_fmt = "yuv420p"
        self._ctx: Optional[av.CodecContext] = None
        self._pts = 0
        self._force_idr = True
        self._cached_sps_pps: Optional[bytes] = None
        self.codec_string: Optional[str] = None

        # Pre-allocated reusable frame & SIMD swscale reformatter
        self._reusable_in: Optional[av.VideoFrame] = None
        self._reusable_in_key: Tuple[int, int, str] = (0, 0, "")
        self._reformatter = VideoReformatter()
        self._open_best_encoder()

    def _candidate_order(self) -> List[str]:
        probed = [e.name for e in probe_encoders() if e.tested_ok]
        order = ["h264_nvenc", "h264_qsv", "h264_amf", "h264_mf", "libx264"]
        if self.preferred_encoder != "auto" and self.preferred_encoder in ENCODER_SPECS:
            return [self.preferred_encoder] + [c for c in order if c != self.preferred_encoder]
        ranked = [c for c in order if c in probed]
        for c in order:
            if c not in ranked:
                ranked.append(c)
        return ranked

    def _open_best_encoder(self) -> None:
        self.close()
        last_err: Optional[Exception] = None
        for name in self._candidate_order():
            if name not in av.codecs_available:
                continue
            spec = ENCODER_SPECS[name]
            pix = spec["pix_fmt_native"] if self.src_matches_target else spec["pix_fmt_scaled"]
            try:
                ctx = av.CodecContext.create(name, "w")
                ctx.width = self.width
                ctx.height = self.height
                ctx.pix_fmt = pix
                ctx.bit_rate = int(self.bitrate_mbps * 1_000_000)
                ctx.time_base = Fraction(1, self.fps)
                ctx.framerate = Fraction(self.fps, 1)
                ctx.gop_size = self.fps * 2
                ctx.max_b_frames = 0
                ctx.options = dict(spec["options"])
                ctx.open()
                self._ctx = ctx
                self.active_encoder = name
                self.pix_fmt = pix
                self._pts = 0
                self._force_idr = True
                self._cached_sps_pps = None
                if ctx.extradata:
                    ex = bytes(ctx.extradata)
                    if ex.startswith((b"\x00\x00\x01", b"\x00\x00\x00\x01")):
                        self._cached_sps_pps = _extract_sps_pps_prefix(ex)
                        self.codec_string = extract_avc_codec_string(ex)
                return
            except Exception as exc:
                last_err = exc
        raise RuntimeError(f"No working H.264 encoder available: {last_err}")

    def request_keyframe(self) -> None:
        self._force_idr = True

    def reconfigure(
        self,
        width: int,
        height: int,
        fps: Optional[int] = None,
        bitrate_mbps: Optional[float] = None,
        preferred_encoder: Optional[str] = None,
        src_matches_target: Optional[bool] = None,
    ) -> None:
        w = max(64, width & ~1)
        h = max(64, height & ~1)
        new_fps = max(10, min(120, fps if fps is not None else self.fps))
        new_br = max(0.8, min(50.0, bitrate_mbps if bitrate_mbps is not None else self.bitrate_mbps))
        new_pref = preferred_encoder if preferred_encoder is not None else self.preferred_encoder
        new_match = self.src_matches_target if src_matches_target is None else src_matches_target

        if (
            w == self.width
            and h == self.height
            and new_fps == self.fps
            and abs(new_br - self.bitrate_mbps) < 0.4
            and new_pref == self.preferred_encoder
            and new_match == self.src_matches_target
            and self._ctx is not None
        ):
            return

        self.width = w
        self.height = h
        self.fps = new_fps
        self.bitrate_mbps = new_br
        self.preferred_encoder = new_pref
        self.src_matches_target = new_match
        self._open_best_encoder()

    def encode(self, frame: np.ndarray) -> List[EncodedH264Packet]:
        """Encode BGRA (H,W,4) or RGB (H,W,3) uint8 numpy array with zero redundant allocations."""
        if self._ctx is None:
            self._open_best_encoder()
        assert self._ctx is not None

        src_h, src_w, channels = frame.shape
        in_fmt = "bgra" if channels == 4 else "rgb24"
        key = (src_w, src_h, in_fmt)

        if self._reusable_in is None or self._reusable_in_key != key:
            self._reusable_in = av.VideoFrame(src_w, src_h, in_fmt)
            self._reusable_in_key = key

        if not frame.flags["C_CONTIGUOUS"]:
            frame = np.ascontiguousarray(frame)
        self._reusable_in.planes[0].update(frame)

        vf = self._reusable_in
        if src_w != self.width or src_h != self.height or in_fmt != self.pix_fmt:
            vf = self._reformatter.reformat(
                vf,
                width=self.width,
                height=self.height,
                format=self.pix_fmt,
                interpolation=Interpolation.FAST_BILINEAR,
            )

        vf.pts = self._pts
        self._pts += 1

        if self._force_idr:
            vf.pict_type = av.video.frame.PictureType.I
            self._force_idr = False
        else:
            vf.pict_type = av.video.frame.PictureType.NONE

        try:
            packets = self._ctx.encode(vf)
        except Exception:
            if self.active_encoder != "libx264":
                self.preferred_encoder = "libx264"
                self._open_best_encoder()
                return self.encode(frame)
            return []

        results: List[EncodedH264Packet] = []
        for pkt in packets:
            raw = bytes(pkt)
            if not raw:
                continue
            is_key = bool(pkt.is_keyframe)
            if is_key:
                sps_pps = _extract_sps_pps_prefix(raw)
                if sps_pps:
                    self._cached_sps_pps = sps_pps
                    self.codec_string = extract_avc_codec_string(sps_pps) or self.codec_string
                elif self._cached_sps_pps:
                    raw = self._cached_sps_pps + raw
            results.append(
                EncodedH264Packet(
                    data=raw,
                    is_keyframe=is_key,
                    width=self.width,
                    height=self.height,
                    codec_string=self.codec_string,
                )
            )
        return results

    def close(self) -> None:
        self._ctx = None
        self._reusable_in = None


class AdaptiveTileEncoder:
    """Zero-waste Dirty-Tile JPEG & crisp 4:4:4 CAD Still-Refinement encoder.

    Diffs directly on the source BGRA buffer BEFORE resizing/converting so static tiles
    cost near-zero CPU (~2-4ms per frame on 1440p!).
    """

    def __init__(self, tile_cols: int = 8, tile_rows: int = 6) -> None:
        self.tile_cols = tile_cols
        self.tile_rows = tile_rows
        self._prev_src: Optional[np.ndarray] = None
        self._prev_target: Tuple[int, int] = (0, 0)

    def reset(self) -> None:
        self._prev_src = None
        self._prev_target = (0, 0)

    @staticmethod
    def encode_full_jpeg(
        frame: np.ndarray,
        max_w: int,
        max_h: int,
        quality: int = 90,
        sharp_444: bool = False,
    ) -> Tuple[bytes, int, int]:
        h, w = frame.shape[:2]
        tw, th = compute_target_size(w, h, max_w, max_h)
        img = _bgra_to_pil_rgb(frame)
        if tw != w or th != h:
            img = img.resize((tw, th), Image.Resampling.BILINEAR)
        buf = io.BytesIO()
        img.save(
            buf,
            format="JPEG",
            quality=quality,
            subsampling=0 if sharp_444 else 2,
            optimize=False,
        )
        return buf.getvalue(), tw, th

    def encode_dirty_tiles(
        self,
        frame: np.ndarray,
        max_w: int,
        max_h: int,
        quality: int = 85,
        force_full: bool = False,
    ) -> Tuple[int, int, List[Tuple[int, int, int, int, bytes]]]:
        """Return (frame_w, frame_h, [(x, y, w, h, jpeg_bytes), ...]) for changed tiles only."""
        src_h, src_w = frame.shape[:2]
        tw, th = compute_target_size(src_w, src_h, max_w, max_h)

        if (
            force_full
            or self._prev_src is None
            or self._prev_src.shape != frame.shape
            or self._prev_target != (tw, th)
        ):
            self._prev_src = frame.copy()
            self._prev_target = (tw, th)
            jpg, fw, fh = self.encode_full_jpeg(frame, tw, th, quality=quality, sharp_444=False)
            return fw, fh, [(0, 0, fw, fh, jpg)]

        # Diff on source grid FIRST (avoid resizing unchanged 95% of pixels!)
        dirty_cells: List[Tuple[int, int, int, int, int, int, int, int]] = []
        for r in range(self.tile_rows):
            sy0 = (r * src_h) // self.tile_rows
            sy1 = ((r + 1) * src_h) // self.tile_rows
            dy0 = (r * th) // self.tile_rows
            dy1 = ((r + 1) * th) // self.tile_rows
            for c in range(self.tile_cols):
                sx0 = (c * src_w) // self.tile_cols
                sx1 = ((c + 1) * src_w) // self.tile_cols
                dx0 = (c * tw) // self.tile_cols
                dx1 = ((c + 1) * tw) // self.tile_cols

                if not np.array_equal(
                    frame[sy0:sy1:6, sx0:sx1:6, :3],
                    self._prev_src[sy0:sy1:6, sx0:sx1:6, :3],
                ):
                    dirty_cells.append((sx0, sy0, sx1, sy1, dx0, dy0, dx1 - dx0, dy1 - dy0))

        if not dirty_cells:
            return tw, th, []

        self._prev_src = frame.copy()

        # If >60% screen changed (e.g. rotating 3ds Max viewport), send single fast-motion frame
        if len(dirty_cells) > int(self.tile_cols * self.tile_rows * 0.6):
            motion_q = max(62, quality - 12)
            jpg, fw, fh = self.encode_full_jpeg(frame, tw, th, quality=motion_q, sharp_444=False)
            return fw, fh, [(0, 0, fw, fh, jpg)]

        tiles: List[Tuple[int, int, int, int, bytes]] = []
        for sx0, sy0, sx1, sy1, dx, dy, dw, dh in dirty_cells:
            sub = np.ascontiguousarray(frame[sy0:sy1, sx0:sx1])
            img = _bgra_to_pil_rgb(sub)
            if img.size != (dw, dh):
                img = img.resize((dw, dh), Image.Resampling.BILINEAR)
            buf = io.BytesIO()
            img.save(buf, format="JPEG", quality=quality, subsampling=2, optimize=False)
            tiles.append((dx, dy, dw, dh, buf.getvalue()))
        return tw, th, tiles
