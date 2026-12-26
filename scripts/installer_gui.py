"""Clean Light-Theme Windows Installer GUI for Ultimate Vision (UltimateVision_Setup.exe).

Extracts embedded UltimateVision payload to %LOCALAPPDATA%\\Programs\\UltimateVision,
creates Desktop & Start Menu shortcuts with the Ultimate Vision icon, and registers
Windows Add/Remove Programs uninstall entry (no admin UAC required).
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import threading
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk
import winreg
import zipfile

APP_NAME = "Ultimate Vision"
APP_VERSION = "2.0.0"
PUBLISHER = "Ultimate Vision Studio"
EXE_NAME = "UltimateVision.exe"
UNINSTALL_KEY = r"Software\Microsoft\Windows\CurrentVersion\Uninstall\UltimateVision"


def _bundle_root() -> Path:
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        return Path(sys._MEIPASS)
    return Path(__file__).resolve().parent.parent


def _create_shortcut(lnk_path: Path, target_exe: Path, icon_path: Path, desc: str) -> None:
    lnk_path.parent.mkdir(parents=True, exist_ok=True)
    ps = (
        f"$s=(New-Object -COM WScript.Shell).CreateShortcut('{str(lnk_path)}');"
        f"$s.TargetPath='{str(target_exe)}';"
        f"$s.WorkingDirectory='{str(target_exe.parent)}';"
        f"$s.IconLocation='{str(icon_path)}';"
        f"$s.Description='{desc}';"
        f"$s.Save()"
    )
    subprocess.run(
        ["powershell", "-NoProfile", "-WindowStyle", "Hidden", "-Command", ps],
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        check=False,
    )


def _write_uninstaller_bat(install_dir: Path, desktop_lnk: Path, start_dir: Path) -> Path:
    uninst = install_dir / "Uninstall_UltimateVision.bat"
    script = f"""@echo off
chcp 65001 >nul
echo Dang go cai dat Ultimate Vision...
taskkill /F /IM "{EXE_NAME}" >nul 2>&1
timeout /t 1 /nobreak >nul
if exist "{desktop_lnk}" del /f /q "{desktop_lnk}"
if exist "{start_dir}" rmdir /s /q "{start_dir}"
reg delete "HKCU\\{UNINSTALL_KEY}" /f >nul 2>&1
cd /d "%TEMP%"
start "" cmd /c "timeout /t 2 /nobreak >nul & rmdir /s /q \\"{install_dir}\\""
echo Da go cai dat Ultimate Vision thanh cong!
"""
    uninst.write_text(script, encoding="utf-8")
    return uninst


def _register_uninstall(install_dir: Path, icon_path: Path, uninst_bat: Path) -> None:
    try:
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, UNINSTALL_KEY) as k:
            winreg.SetValueEx(k, "DisplayName", 0, winreg.REG_SZ, APP_NAME)
            winreg.SetValueEx(k, "DisplayVersion", 0, winreg.REG_SZ, APP_VERSION)
            winreg.SetValueEx(k, "Publisher", 0, winreg.REG_SZ, PUBLISHER)
            winreg.SetValueEx(k, "DisplayIcon", 0, winreg.REG_SZ, str(icon_path))
            winreg.SetValueEx(k, "InstallLocation", 0, winreg.REG_SZ, str(install_dir))
            winreg.SetValueEx(k, "UninstallString", 0, winreg.REG_SZ, f'cmd /c "{uninst_bat}"')
            winreg.SetValueEx(k, "NoModify", 0, winreg.REG_DWORD, 1)
            winreg.SetValueEx(k, "NoRepair", 0, winreg.REG_DWORD, 1)
    except Exception:
        pass


class InstallerApp:
    def __init__(self) -> None:
        self.root = tk.Tk()
        self.root.title(f"Cài đặt {APP_NAME} {APP_VERSION}")
        self.root.geometry("540x380")
        self.root.resizable(False, False)
        self.root.configure(bg="#f8fafc")

        ico = _bundle_root() / "assets" / "ultimate_vision.ico"
        if ico.exists():
            try:
                self.root.iconbitmap(str(ico))
            except Exception:
                pass

        default_dir = Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "Programs" / "UltimateVision"
        self.install_dir_var = tk.StringVar(value=str(default_dir))
        self.desktop_shortcut_var = tk.BooleanVar(value=True)
        self.launch_after_var = tk.BooleanVar(value=True)
        self.status_var = tk.StringVar(value="Sẵn sàng cài đặt Ultimate Vision lên máy tính của bạn.")

        self._build_ui()

    def _build_ui(self) -> None:
        # Header banner
        header = tk.Frame(self.root, bg="#ffffff", height=84)
        header.pack(fill="x")
        header.pack_propagate(False)
        tk.Frame(self.root, bg="#e2e8f0", height=1).pack(fill="x")

        title_wrap = tk.Frame(header, bg="#ffffff")
        title_wrap.pack(side="left", padx=22, pady=16)
        tk.Label(
            title_wrap, text=f"{APP_NAME} {APP_VERSION}", font=("Segoe UI Semibold", 16),
            bg="#ffffff", fg="#0f172a"
        ).pack(anchor="w")
        tk.Label(
            title_wrap, text="Điều khiển máy tính từ xa qua Internet & LAN — Tối ưu 3ds Max / GPU",
            font=("Segoe UI", 9), bg="#ffffff", fg="#64748b"
        ).pack(anchor="w", pady=(2, 0))

        # Body
        body = tk.Frame(self.root, bg="#f8fafc")
        body.pack(fill="both", expand=True, padx=22, pady=18)

        tk.Label(body, text="Thư mục cài đặt:", font=("Segoe UI Semibold", 10), bg="#f8fafc", fg="#334155").pack(anchor="w")
        dir_row = tk.Frame(body, bg="#f8fafc")
        dir_row.pack(fill="x", pady=(6, 14))

        self.entry_dir = tk.Entry(
            dir_row, textvariable=self.install_dir_var, font=("Consolas", 10),
            bg="#ffffff", fg="#0f172a", relief="solid", bd=1
        )
        self.entry_dir.pack(side="left", fill="x", expand=True, ipady=6)
        tk.Button(
            dir_row, text="Chọn...", command=self._browse_dir, font=("Segoe UI", 9),
            bg="#ffffff", fg="#334155", relief="solid", bd=1, padx=12, cursor="hand2"
        ).pack(side="left", padx=(8, 0), ipady=3)

        tk.Checkbutton(
            body, text="Tạo biểu tượng Ultimate Vision trên màn hình Desktop",
            variable=self.desktop_shortcut_var, font=("Segoe UI", 10),
            bg="#f8fafc", fg="#1e293b", activebackground="#f8fafc"
        ).pack(anchor="w", pady=3)
        tk.Checkbutton(
            body, text="Khởi chạy Ultimate Vision ngay sau khi cài xong",
            variable=self.launch_after_var, font=("Segoe UI", 10),
            bg="#f8fafc", fg="#1e293b", activebackground="#f8fafc"
        ).pack(anchor="w", pady=3)

        # Progress bar
        style = ttk.Style()
        try:
            style.theme_use("clam")
        except Exception:
            pass
        style.configure("Blue.Horizontal.TProgressbar", troughcolor="#e2e8f0", background="#2563eb", thickness=10)
        self.progress = ttk.Progressbar(body, style="Blue.Horizontal.TProgressbar", mode="determinate", maximum=100)
        self.progress.pack(fill="x", pady=(18, 6))

        tk.Label(body, textvariable=self.status_var, font=("Segoe UI", 9), bg="#f8fafc", fg="#475569").pack(anchor="w")

        # Footer buttons
        footer = tk.Frame(self.root, bg="#ffffff", height=58)
        footer.pack(fill="x", side="bottom")
        footer.pack_propagate(False)
        tk.Frame(self.root, bg="#e2e8f0", height=1).pack(fill="x", side="bottom")

        self.btn_cancel = tk.Button(
            footer, text="Đóng", command=self.root.destroy, font=("Segoe UI", 10),
            bg="#ffffff", fg="#475569", relief="solid", bd=1, padx=16, cursor="hand2"
        )
        self.btn_cancel.pack(side="right", padx=(8, 18), pady=12)

        self.btn_install = tk.Button(
            footer, text="Cài đặt ngay", command=self._start_install, font=("Segoe UI Semibold", 10),
            bg="#2563eb", fg="#ffffff", relief="flat", padx=22, cursor="hand2",
            activebackground="#1d4ed8", activeforeground="#ffffff"
        )
        self.btn_install.pack(side="right", pady=12)

    def _browse_dir(self) -> None:
        chosen = filedialog.askdirectory(initialdir=self.install_dir_var.get())
        if chosen:
            self.install_dir_var.set(str(Path(chosen) / "UltimateVision"))

    def _start_install(self) -> None:
        self.btn_install.config(state="disabled")
        self.entry_dir.config(state="disabled")
        threading.Thread(target=self._do_install, daemon=True).start()

    def _set_progress(self, pct: float, msg: str) -> None:
        self.root.after(0, lambda: (self.progress.config(value=pct), self.status_var.set(msg)))

    def _do_install(self) -> None:
        try:
            payload_zip = _bundle_root() / "payload.zip"
            if not payload_zip.exists():
                raise FileNotFoundError("Không tìm thấy gói dữ liệu payload.zip trong bộ cài.")

            target_dir = Path(self.install_dir_var.get().strip())
            self._set_progress(5, "Đang dừng tiến trình cũ (nếu có)...")
            subprocess.run(
                ["taskkill", "/F", "/IM", EXE_NAME],
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )

            if target_dir.exists():
                self._set_progress(10, "Đang dọn thư mục phiên bản cũ...")
                shutil.rmtree(target_dir, ignore_errors=True)
            target_dir.mkdir(parents=True, exist_ok=True)

            self._set_progress(15, "Đang giải nén tệp chương trình...")
            with zipfile.ZipFile(payload_zip, "r") as zf:
                members = zf.infolist()
                total = max(1, len(members))
                for idx, member in enumerate(members, start=1):
                    zf.extract(member, target_dir)
                    if idx % 10 == 0 or idx == total:
                        pct = 15 + (idx / total) * 70
                        self._set_progress(pct, f"Đang cài đặt ({idx}/{total})...")

            exe_path = target_dir / EXE_NAME
            icon_path = target_dir / "_internal" / "assets" / "ultimate_vision.ico"
            if not icon_path.exists():
                icon_path = exe_path

            self._set_progress(90, "Đang tạo biểu tượng Desktop & Start Menu...")
            desktop_lnk = Path.home() / "Desktop" / f"{APP_NAME}.lnk"
            if self.desktop_shortcut_var.get():
                _create_shortcut(desktop_lnk, exe_path, icon_path, "Ultimate Vision Remote Desktop")

            start_dir = Path(os.environ.get("APPDATA", str(Path.home()))) / "Microsoft" / "Windows" / "Start Menu" / "Programs" / APP_NAME
            _create_shortcut(start_dir / f"{APP_NAME}.lnk", exe_path, icon_path, "Ultimate Vision Remote Desktop")

            uninst_bat = _write_uninstaller_bat(target_dir, desktop_lnk, start_dir)
            _register_uninstall(target_dir, icon_path, uninst_bat)

            self._set_progress(100, "Cài đặt Ultimate Vision hoàn tất!")

            def finish() -> None:
                if self.launch_after_var.get() and exe_path.exists():
                    subprocess.Popen([str(exe_path)], cwd=str(target_dir))
                messagebox.showinfo("Hoàn tất", f"Đã cài đặt {APP_NAME} thành công vào:\n{target_dir}")
                self.root.destroy()

            self.root.after(200, finish)
        except Exception as exc:
            self.root.after(0, lambda: (
                messagebox.showerror("Lỗi cài đặt", f"Không thể cài đặt:\n{exc}"),
                self.btn_install.config(state="normal"),
                self.entry_dir.config(state="normal"),
            ))

    def run(self) -> None:
        self.root.mainloop()


if __name__ == "__main__":
    InstallerApp().run()
