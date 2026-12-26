"""Automated build pipeline for Ultimate Vision (.exe + Portable + Single-File Setup Installer)."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PY = str(ROOT / ".venv" / "Scripts" / "python.exe")
ICO = str(ROOT / "assets" / "ultimate_vision.ico")
BUILD_DIR = ROOT / "build_out"
DIST_DIR = ROOT / "dist_out"
RELEASE_DIR = ROOT / "release"


def run(cmd: list[str]) -> None:
    print(">>>", " ".join(cmd))
    res = subprocess.run(cmd, cwd=str(ROOT))
    if res.returncode != 0:
        raise SystemExit(f"Command failed with exit code {res.returncode}")


def main() -> None:
    # 1. Regenerate crisp SDF icon
    run([PY, str(ROOT / "scripts" / "generate_icon.py")])

    # Clean previous build outputs
    for d in (BUILD_DIR, DIST_DIR, RELEASE_DIR):
        if d.exists():
            shutil.rmtree(d, ignore_errors=True)
    RELEASE_DIR.mkdir(parents=True, exist_ok=True)

    # 2. Build UltimateVision.exe (fast-start --onedir windowed EXE with Ultimate Vision icon)
    pyi_app = [
        PY, "-m", "PyInstaller",
        "--noconfirm",
        "--clean",
        "--windowed",
        "--onedir",
        "--name", "UltimateVision",
        "--icon", ICO,
        "--distpath", str(DIST_DIR),
        "--workpath", str(BUILD_DIR / "app"),
        "--specpath", str(BUILD_DIR),
        "--add-data", f"{ROOT / 'ui'};ui",
        "--add-data", f"{ROOT / 'assets'};assets",
        "--collect-all", "av",
        "--collect-all", "dxcam",
        "--collect-all", "comtypes",
        "--collect-all", "webview",
        "--collect-all", "pythonnet",
        "--collect-all", "clr_loader",
        "--collect-all", "pinggy",
        "--collect-all", "aiortc",
        "--collect-all", "aioice",
        "--collect-all", "pylibsrtp",
        "--collect-all", "google_crc32c",
        "--hidden-import", "cryptography",
        "--hidden-import", "OpenSSL",
        "--hidden-import", "dns",
        "--hidden-import", "ifaddr",
        "--hidden-import", "pyee",
        "--hidden-import", "mss",
        "--hidden-import", "aiohttp",
        "--hidden-import", "websockets",
        "--hidden-import", "psutil",
        "--hidden-import", "PIL",
        "--hidden-import", "numpy",
        str(ROOT / "launch_uv.py"),
    ]
    run(pyi_app)

    app_dir = DIST_DIR / "UltimateVision"
    assert (app_dir / "UltimateVision.exe").exists(), "UltimateVision.exe was not produced!"

    # Copy portable folder into release/UltimateVision_Portable
    portable_dir = RELEASE_DIR / "UltimateVision_Portable"
    shutil.copytree(app_dir, portable_dir)

    # 3. Zip portable contents into build_out/payload.zip for the Single-File Windows Installer
    payload_zip = BUILD_DIR / "payload.zip"
    print(f">>> Compressing payload -> {payload_zip}")
    with zipfile.ZipFile(payload_zip, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        for root_dir, _dirs, files in os.walk(app_dir):
            for fname in files:
                full = Path(root_dir) / fname
                rel = full.relative_to(app_dir)
                zf.write(full, rel.as_posix())
    print(f">>> Payload compressed: {payload_zip.stat().st_size / (1024 * 1024):.1f} MB")

    # 4. Build UltimateVision_Setup.exe (Single-File GUI Installer with embedded payload & icon!)
    pyi_setup = [
        PY, "-m", "PyInstaller",
        "--noconfirm",
        "--clean",
        "--windowed",
        "--onefile",
        "--name", "UltimateVision_Setup",
        "--icon", ICO,
        "--distpath", str(RELEASE_DIR),
        "--workpath", str(BUILD_DIR / "setup"),
        "--specpath", str(BUILD_DIR),
        "--add-data", f"{payload_zip};.",
        "--add-data", f"{ROOT / 'assets' / 'ultimate_vision.ico'};assets",
        str(ROOT / "scripts" / "installer_gui.py"),
    ]
    run(pyi_setup)

    setup_exe = RELEASE_DIR / "UltimateVision_Setup.exe"
    assert setup_exe.exists(), "UltimateVision_Setup.exe was not produced!"

    print("\n" + "=" * 64)
    print("  BUILD COMPLETE!")
    print(f"  1) Single-file Installer : {setup_exe} ({setup_exe.stat().st_size / (1024*1024):.1f} MB)")
    print(f"  2) Portable EXE          : {portable_dir / 'UltimateVision.exe'}")
    print("=" * 64)


if __name__ == "__main__":
    main()
