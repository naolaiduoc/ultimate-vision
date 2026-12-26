"""Deep GPU, display adapter, and hardware video encoder diagnostics for Windows."""

from __future__ import annotations

import platform
import re
import subprocess
from dataclasses import asdict, dataclass
from fractions import Fraction
from typing import Any, Dict, List

import av
import numpy as np
import psutil


@dataclass
class GPUInfo:
    name: str
    vendor: str
    vram_mb: int
    driver: str


@dataclass
class EncoderCandidate:
    name: str
    label: str
    backend: str  # gpu_nvidia | gpu_intel | gpu_amd | gpu_winmf | cpu
    pix_fmt: str
    available: bool
    tested_ok: bool
    reason: str = ""


def _detect_vendor(name: str) -> str:
    low = name.lower()
    if "nvidia" in low or "geforce" in low or "rtx" in low or "quadro" in low:
        return "NVIDIA"
    if "amd" in low or "radeon" in low:
        return "AMD"
    if "intel" in low or "uhd" in low or "iris" in low or "arc" in low:
        return "Intel"
    if "microsoft" in low or "basic" in low or "virtual" in low or "parsec" in low:
        return "Virtual/Software"
    return "Other"


def detect_gpus() -> List[GPUInfo]:
    gpus: List[GPUInfo] = []
    if platform.system() == "Windows":
        try:
            ps = (
                "Get-CimInstance Win32_VideoController | "
                "ForEach-Object { \"$($_.Name)|$($_.AdapterRAM)|$($_.DriverVersion)\" }"
            )
            res = subprocess.run(
                ["powershell", "-NoProfile", "-Command", ps],
                capture_output=True,
                text=True,
                timeout=4,
            )
            for line in res.stdout.splitlines():
                line = line.strip()
                if not line or "|" not in line:
                    continue
                parts = line.split("|")
                name = parts[0].strip()
                try:
                    ram = int(parts[1]) // (1024 * 1024) if parts[1].strip() else 0
                except ValueError:
                    ram = 0
                driver = parts[2].strip() if len(parts) > 2 else ""
                gpus.append(GPUInfo(name=name, vendor=_detect_vendor(name), vram_mb=ram, driver=driver))
        except Exception:
            pass
    # Supplement with dxcam VRAM (more accurate for >4GB GPUs since WMI AdapterRAM is uint32)
    try:
        import dxcam

        info_text = dxcam.device_info()
        for m in re.finditer(r"Device Name:([^>]+?)\s+Dedicated VRAM:(\d+)Mb", info_text):
            d_name = m.group(1).strip()
            vram = int(m.group(2))
            matched = False
            for g in gpus:
                if d_name.lower() in g.name.lower() or g.name.lower() in d_name.lower():
                    g.vram_mb = max(g.vram_mb, vram)
                    matched = True
            if not matched:
                gpus.append(GPUInfo(name=d_name, vendor=_detect_vendor(d_name), vram_mb=vram, driver="DXGI"))
    except Exception:
        pass
    return gpus


def probe_encoders() -> List[EncoderCandidate]:
    """Probe real usability of each H.264 encoder by encoding a tiny 256x144 test frame."""
    specs = [
        ("h264_nvenc", "NVIDIA NVENC (Zero 3D Impact)", "gpu_nvidia", "yuv420p", {
            "preset": "p1", "tune": "ull", "zerolatency": "1", "delay": "0", "rc-lookahead": "0", "bf": "0"
        }),
        ("h264_qsv", "Intel QuickSync (iGPU Offload)", "gpu_intel", "nv12", {
            "preset": "veryfast", "look_ahead": "0"
        }),
        ("h264_amf", "AMD AMF / VCE Hardware", "gpu_amd", "nv12", {
            "usage": "ultralowlatency", "quality": "speed"
        }),
        ("h264_mf", "Windows Media Foundation HW", "gpu_winmf", "nv12", {
            "rate_control": "cbr"
        }),
        ("libx264", "x264 CPU UltraFast (Universal Fallback)", "cpu", "yuv420p", {
            "preset": "ultrafast", "tune": "zerolatency", "bf": "0", "profile": "baseline"
        }),
    ]
    test_rgb = np.zeros((360, 640, 3), dtype=np.uint8)
    base_frame = av.VideoFrame.from_ndarray(test_rgb, format="rgb24")

    results: List[EncoderCandidate] = []
    avail = av.codecs_available
    for name, label, backend, pix_fmt, opts in specs:
        if name not in avail:
            results.append(EncoderCandidate(name, label, backend, pix_fmt, False, False, "Not compiled in FFmpeg"))
            continue
        try:
            ctx = av.CodecContext.create(name, "w")
            ctx.width = 640
            ctx.height = 360
            ctx.pix_fmt = pix_fmt
            ctx.bit_rate = 1_000_000
            ctx.time_base = Fraction(1, 30)
            ctx.framerate = Fraction(30, 1)
            ctx.gop_size = 30
            ctx.max_b_frames = 0
            ctx.options = opts
            ctx.open()
            f = base_frame.reformat(format=pix_fmt)
            f.pts = 0
            ctx.encode(f)
            del ctx
            results.append(EncoderCandidate(name, label, backend, pix_fmt, True, True, "OK"))
        except Exception as exc:
            results.append(EncoderCandidate(name, label, backend, pix_fmt, True, False, str(exc)[:120]))
    return results


_CACHED_REPORT: Dict[str, Any] | None = None


def get_system_report(force_refresh: bool = False) -> Dict[str, Any]:
    global _CACHED_REPORT
    if _CACHED_REPORT is not None and not force_refresh:
        return _CACHED_REPORT

    gpus = detect_gpus()
    encoders = probe_encoders()
    best_encoder = next((e.name for e in encoders if e.tested_ok), "libx264")
    has_dedicated_gpu = any(g.vendor in ("NVIDIA", "AMD") and g.vram_mb >= 2000 for g in gpus)
    is_hybrid_gpu = len({g.vendor for g in gpus if g.vendor in ("NVIDIA", "AMD", "Intel")}) >= 2

    dxgi_outputs: List[Dict[str, Any]] = []
    try:
        import dxcam

        out_text = dxcam.output_info()
        for m in re.finditer(
            r"Device\[(\d+)\]\s+Output\[(\d+)\]:\s+Res:\((\d+),\s*(\d+)\)\s+Rot:(\d+)\s+Primary:(True|False)",
            out_text,
        ):
            dxgi_outputs.append({
                "device_idx": int(m.group(1)),
                "output_idx": int(m.group(2)),
                "width": int(m.group(3)),
                "height": int(m.group(4)),
                "rotation": int(m.group(5)),
                "primary": m.group(6) == "True",
            })
    except Exception:
        pass

    advice: List[str] = []
    if best_encoder == "h264_nvenc":
        advice.append(
            "Đã kích hoạt NVIDIA NVENC Zero-Latency: Mã hóa chạy trên chip NVENC riêng, không chiếm nhân CUDA/3D của 3ds Max."
        )
    elif best_encoder in ("h264_qsv", "h264_amf", "h264_mf"):
        advice.append(f"Đã kích hoạt tăng tốc phần cứng {best_encoder}: Giảm tải tối đa cho CPU khi stream độ phân giải cao.")
    else:
        advice.append("Đang dùng chế độ x264 UltraFast CPU fallback + Dirty-Tile: Đảm bảo tương thích ngay cả khi GPU yếu/ảo.")

    if is_hybrid_gpu:
        advice.append(
            "Phát hiện hệ thống Dual-GPU (Card rời + iGPU): DXGI Multi-Adapter được bật để tránh đen màn hình viewport DirectX/OpenGL (3ds Max, Blender, AutoCAD)."
        )
    if not dxgi_outputs:
        advice.append(
            "Không thấy màn hình vật lý DXGI (Headless/RDP): Hệ thống tự chuyển sang GDI fallback. Khuyến nghị cài Virtual Display Driver nếu chạy 3ds Max không cắm màn hình."
        )

    _CACHED_REPORT = {
        "os": f"{platform.system()} {platform.release()} ({platform.machine()})",
        "cpu_cores": psutil.cpu_count(logical=True) or 4,
        "ram_gb": round(psutil.virtual_memory().total / (1024**3), 1),
        "gpus": [asdict(g) for g in gpus],
        "has_dedicated_gpu": has_dedicated_gpu,
        "is_hybrid_gpu": is_hybrid_gpu,
        "dxgi_outputs": dxgi_outputs,
        "encoders": [asdict(e) for e in encoders],
        "recommended_encoder": best_encoder,
        "advice": advice,
    }
    return _CACHED_REPORT
