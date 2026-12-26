"""Real-time Win32 hardware cursor shape & hotspot capture (full support for 3ds Max & AutoCAD custom cursors).

Captures:
1. 32-bit ARGB color cursors (modern Windows, 3ds Max gizmo/select/orbit/move/rotate/scale cursors).
2. 24-bit color + monochrome AND mask cursors.
3. Monochrome & inverted XOR cursors (classic AutoCAD coordinate crosshair/pickbox, I-beam, precision cross):
   converts inverted XOR pixels into crisp white pixels with a subtle dark contrast outline so CAD
   crosshairs remain razor-sharp over both dark viewports and white backgrounds!
"""

from __future__ import annotations

import base64
import ctypes
from ctypes import wintypes
import hashlib
import io
from dataclasses import dataclass
from typing import Dict, Optional, Tuple

import numpy as np
from PIL import Image

user32 = ctypes.windll.user32
gdi32 = ctypes.windll.gdi32

CURSOR_SHOWING = 0x00000001
BI_RGB = 0
DIB_RGB_COLORS = 0


class POINT(ctypes.Structure):
    _fields_ = [("x", wintypes.LONG), ("y", wintypes.LONG)]


class CURSORINFO(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("flags", wintypes.DWORD),
        ("hCursor", wintypes.HANDLE),
        ("ptScreenPos", POINT),
    ]


class ICONINFO(ctypes.Structure):
    _fields_ = [
        ("fIcon", wintypes.BOOL),
        ("xHotspot", wintypes.DWORD),
        ("yHotspot", wintypes.DWORD),
        ("hbmMask", wintypes.HBITMAP),
        ("hbmColor", wintypes.HBITMAP),
    ]


class BITMAP(ctypes.Structure):
    _fields_ = [
        ("bmType", wintypes.LONG),
        ("bmWidth", wintypes.LONG),
        ("bmHeight", wintypes.LONG),
        ("bmWidthBytes", wintypes.LONG),
        ("bmPlanes", wintypes.WORD),
        ("bmBitsPixel", wintypes.WORD),
        ("bmBits", ctypes.c_void_p),
    ]


class BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [
        ("biSize", wintypes.DWORD),
        ("biWidth", wintypes.LONG),
        ("biHeight", wintypes.LONG),
        ("biPlanes", wintypes.WORD),
        ("biBitCount", wintypes.WORD),
        ("biCompression", wintypes.DWORD),
        ("biSizeImage", wintypes.DWORD),
        ("biXPelsPerMeter", wintypes.LONG),
        ("biYPelsPerMeter", wintypes.LONG),
        ("biClrUsed", wintypes.DWORD),
        ("biClrImportant", wintypes.DWORD),
    ]


class BITMAPINFO(ctypes.Structure):
    _fields_ = [
        ("bmiHeader", BITMAPINFOHEADER),
        ("bmiColors", wintypes.DWORD * 3),
    ]


# Explicit 64-bit safe argtypes/restypes
user32.GetCursorInfo.argtypes = [ctypes.POINTER(CURSORINFO)]
user32.GetCursorInfo.restype = wintypes.BOOL
user32.GetIconInfo.argtypes = [wintypes.HANDLE, ctypes.POINTER(ICONINFO)]
user32.GetIconInfo.restype = wintypes.BOOL
user32.GetDC.argtypes = [wintypes.HWND]
user32.GetDC.restype = wintypes.HDC
user32.ReleaseDC.argtypes = [wintypes.HWND, wintypes.HDC]
user32.ReleaseDC.restype = ctypes.c_int

gdi32.GetObjectW.argtypes = [wintypes.HGDIOBJ, ctypes.c_int, ctypes.c_void_p]
gdi32.GetObjectW.restype = ctypes.c_int
gdi32.GetDIBits.argtypes = [
    wintypes.HDC,
    wintypes.HBITMAP,
    wintypes.UINT,
    wintypes.UINT,
    ctypes.c_void_p,
    ctypes.POINTER(BITMAPINFO),
    wintypes.UINT,
]
gdi32.GetDIBits.restype = ctypes.c_int
gdi32.DeleteObject.argtypes = [wintypes.HGDIOBJ]
gdi32.DeleteObject.restype = wintypes.BOOL


@dataclass
class CursorShape:
    visible: bool
    cursor_hash: str
    width: int
    height: int
    hx: int
    hy: int
    png_data_url: str


def _get_bitmap_bgra(hdc: wintypes.HDC, hbmp: wintypes.HBITMAP, width: int, height: int) -> Optional[np.ndarray]:
    """Extract top-down 32-bit BGRA pixels (height, width, 4) from any Win32 HBITMAP."""
    bmi = BITMAPINFO()
    bmi.bmiHeader.biSize = ctypes.sizeof(BITMAPINFOHEADER)
    bmi.bmiHeader.biWidth = width
    bmi.bmiHeader.biHeight = -height  # negative = top-down scanlines
    bmi.bmiHeader.biPlanes = 1
    bmi.bmiHeader.biBitCount = 32
    bmi.bmiHeader.biCompression = BI_RGB

    buf = (ctypes.c_ubyte * (width * height * 4))()
    lines = gdi32.GetDIBits(hdc, hbmp, 0, height, buf, ctypes.byref(bmi), DIB_RGB_COLORS)
    if lines == 0:
        return None
    return np.frombuffer(buf, dtype=np.uint8).reshape((height, width, 4)).copy()


def _add_contrast_outline(rgba: np.ndarray, xor_mask: np.ndarray) -> None:
    """Add a crisp 1px dark contrast halo around inverted XOR cursor pixels (AutoCAD crosshair / I-beam)."""
    h, w = xor_mask.shape
    if not np.any(xor_mask):
        return
    padded = np.pad(xor_mask, 1, mode="constant", constant_values=False)
    dilated = (
        padded[:-2, 1:-1]
        | padded[2:, 1:-1]
        | padded[1:-1, :-2]
        | padded[1:-1, 2:]
    )
    outline = dilated & (~xor_mask) & (rgba[:, :, 3] == 0)
    rgba[outline] = [15, 23, 42, 215]


def _extract_cursor_rgba(hcursor: wintypes.HANDLE) -> Optional[Tuple[np.ndarray, int, int]]:
    ii = ICONINFO()
    if not user32.GetIconInfo(hcursor, ctypes.byref(ii)):
        return None

    hdc = user32.GetDC(None)
    try:
        hx = int(ii.xHotspot)
        hy = int(ii.yHotspot)

        if ii.hbmColor:
            bm = BITMAP()
            if gdi32.GetObjectW(ii.hbmColor, ctypes.sizeof(BITMAP), ctypes.byref(bm)) == 0:
                return None
            w = int(bm.bmWidth)
            h = int(bm.bmHeight)
            if w <= 0 or h <= 0 or w > 256 or h > 256:
                return None

            color_bgra = _get_bitmap_bgra(hdc, ii.hbmColor, w, h)
            if color_bgra is None:
                return None

            rgba = np.empty((h, w, 4), dtype=np.uint8)
            rgba[:, :, 0] = color_bgra[:, :, 2]  # R
            rgba[:, :, 1] = color_bgra[:, :, 1]  # G
            rgba[:, :, 2] = color_bgra[:, :, 0]  # B
            rgba[:, :, 3] = color_bgra[:, :, 3]  # A

            # If color bitmap has no per-pixel alpha (legacy 24/32bpp cursor), derive alpha from hbmMask
            if not np.any(rgba[:, :, 3]) and ii.hbmMask:
                mask_bgra = _get_bitmap_bgra(hdc, ii.hbmMask, w, h)
                if mask_bgra is not None:
                    # Mask pixel == 0 means opaque foreground; 255 means transparent background
                    is_bg = mask_bgra[:, :, 0] > 127
                    has_rgb = (rgba[:, :, 0] | rgba[:, :, 1] | rgba[:, :, 2]) > 0
                    xor_inv = is_bg & has_rgb
                    rgba[:, :, 3] = np.where(is_bg & (~xor_inv), 0, 255).astype(np.uint8)
                    if np.any(xor_inv):
                        rgba[xor_inv] = [255, 255, 255, 255]
                        _add_contrast_outline(rgba, xor_inv)
            return rgba, hx, hy

        elif ii.hbmMask:
            # Monochrome cursor (classic AutoCAD crosshair, 3ds Max precision cross, text I-beam!)
            bm = BITMAP()
            if gdi32.GetObjectW(ii.hbmMask, ctypes.sizeof(BITMAP), ctypes.byref(bm)) == 0:
                return None
            w = int(bm.bmWidth)
            full_h = int(bm.bmHeight)
            h = full_h // 2
            if w <= 0 or h <= 0 or w > 256 or h > 256:
                return None

            mask_bgra = _get_bitmap_bgra(hdc, ii.hbmMask, w, full_h)
            if mask_bgra is None:
                return None

            and_plane = mask_bgra[:h, :, 0] > 127
            xor_plane = mask_bgra[h : 2 * h, :, 0] > 127

            rgba = np.zeros((h, w, 4), dtype=np.uint8)
            # AND=0, XOR=0 -> solid black
            black = (~and_plane) & (~xor_plane)
            rgba[black] = [0, 0, 0, 255]
            # AND=0, XOR=1 -> solid white
            white = (~and_plane) & xor_plane
            rgba[white] = [255, 255, 255, 255]
            # AND=1, XOR=1 -> XOR invert (AutoCAD crosshair / I-beam!) -> crisp white + dark halo
            inv = and_plane & xor_plane
            rgba[inv] = [255, 255, 255, 255]
            _add_contrast_outline(rgba, inv)
            return rgba, hx, hy
        return None
    finally:
        if hdc:
            user32.ReleaseDC(None, hdc)
        if ii.hbmMask:
            gdi32.DeleteObject(ii.hbmMask)
        if ii.hbmColor:
            gdi32.DeleteObject(ii.hbmColor)


class Win32CursorTracker:
    """Tracks real-time Windows cursor shape changes with zero-overhead handle caching."""

    def __init__(self) -> None:
        self._cache: Dict[int, CursorShape] = {}
        self._last_key: Tuple[bool, int] = (False, 0)
        self._last_hash: str = ""

    def reset(self) -> None:
        self._last_key = (False, -1)
        self._last_hash = ""

    def poll(self, force: bool = False) -> Optional[CursorShape]:
        """Return a new CursorShape ONLY when the Host cursor shape or visibility changed."""
        ci = CURSORINFO()
        ci.cbSize = ctypes.sizeof(CURSORINFO)
        if not user32.GetCursorInfo(ctypes.byref(ci)):
            return None

        visible = bool(ci.flags & CURSOR_SHOWING)
        hcur = int(ci.hCursor or 0)
        key = (visible, hcur)

        if not force and key == self._last_key:
            return None
        self._last_key = key

        if not visible or hcur == 0:
            self._last_hash = "hidden"
            return CursorShape(visible=False, cursor_hash="hidden", width=0, height=0, hx=0, hy=0, png_data_url="")

        cached = self._cache.get(hcur)
        if cached is not None:
            if not force and cached.cursor_hash == self._last_hash:
                return None
            self._last_hash = cached.cursor_hash
            return cached

        extracted = _extract_cursor_rgba(wintypes.HANDLE(hcur))
        if extracted is None:
            return None

        rgba, hx, hy = extracted
        h, w = rgba.shape[:2]

        # CSS custom url() cursors support up to 128x128 in Chromium/Edge; scale proportionally if larger
        img = Image.fromarray(rgba, mode="RGBA")
        if w > 128 or h > 128:
            scale = min(128.0 / w, 128.0 / h)
            nw = max(16, int(round(w * scale)))
            nh = max(16, int(round(h * scale)))
            img = img.resize((nw, nh), Image.Resampling.LANCZOS)
            hx = int(round(hx * scale))
            hy = int(round(hy * scale))
            w, h = nw, nh

        hx = max(0, min(w - 1, hx))
        hy = max(0, min(h - 1, hy))

        buf = io.BytesIO()
        img.save(buf, format="PNG", optimize=True)
        png_bytes = buf.getvalue()
        hsh = hashlib.md5(png_bytes).hexdigest()[:12]
        data_url = "data:image/png;base64," + base64.b64encode(png_bytes).decode("ascii")

        shape = CursorShape(
            visible=True,
            cursor_hash=hsh,
            width=w,
            height=h,
            hx=hx,
            hy=hy,
            png_data_url=data_url,
        )

        # Keep cache bounded (prevent growth if apps dynamically allocate many cursor handles)
        if len(self._cache) > 128:
            self._cache.clear()
        self._cache[hcur] = shape

        if not force and hsh == self._last_hash:
            return None
        self._last_hash = hsh
        return shape
