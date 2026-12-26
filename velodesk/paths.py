"""Resource path resolution supporting both source execution and PyInstaller frozen .exe bundles."""

from __future__ import annotations

import sys
from pathlib import Path


def get_bundle_root() -> Path:
    """Root directory containing bundled read-only assets (ui/, assets/, bin/)."""
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        return Path(sys._MEIPASS)
    return Path(__file__).resolve().parent.parent


def get_exe_dir() -> Path:
    """Directory where the executable (or project root) resides."""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent.parent


def get_ui_dir() -> Path:
    return get_bundle_root() / "ui"


def get_assets_dir() -> Path:
    return get_bundle_root() / "assets"


def get_cloudflared_path() -> Path | None:
    """Locate bundled cloudflared.exe (either inside bundle bin/, beside exe, or in PATH)."""
    candidates = [
        get_exe_dir() / "bin" / "cloudflared.exe",
        get_bundle_root() / "bin" / "cloudflared.exe",
        get_exe_dir() / "cloudflared.exe",
    ]
    for p in candidates:
        if p.exists() and p.is_file():
            return p
    import shutil

    found = shutil.which("cloudflared")
    return Path(found) if found else None
