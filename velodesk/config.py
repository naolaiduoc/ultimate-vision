"""Persistent configuration for Ultimate Vision: 9-digit ID, personal password, saved IPs/hosts, Internet tunnel."""

from __future__ import annotations

import json
import random
import secrets
import socket
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Dict

CONFIG_DIR = Path.home() / ".ultimate_vision"
CONFIG_FILE = CONFIG_DIR / "config.json"

DEFAULT_HOST_PORT = 19777
DEFAULT_RELAY_PORT = 19780
DEFAULT_UI_PORT = 19790
# Live Cloudflare Workers 9-Digit Directory & WebRTC P2P Signaling (Global Edge, Zero-Config)
DEFAULT_DIRECTORY_URL = "https://ultimate-vision-directory.ultimate-vision-remote.workers.dev"


def generate_device_id() -> str:
    """Generate a 9-digit device ID."""
    return "".join(str(random.SystemRandom().randint(0, 9)) for _ in range(9))


def format_device_id(raw_id: str) -> str:
    digits = "".join(ch for ch in raw_id if ch.isdigit())
    if len(digits) == 9:
        return f"{digits[:3]} {digits[3:6]} {digits[6:]}"
    return raw_id


def normalize_device_id(raw_id: str) -> str:
    return "".join(ch for ch in raw_id if ch.isdigit())


def generate_password(length: int = 6) -> str:
    alphabet = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
    return "".join(secrets.choice(alphabet) for _ in range(length))


def get_local_ips() -> list[str]:
    ips: list[str] = []
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))
        primary = s.getsockname()[0]
        s.close()
        if primary:
            ips.append(primary)
    except Exception:
        pass
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ip = info[4][0]
            if not ip.startswith("127.") and ip not in ips:
                ips.append(ip)
    except Exception:
        pass
    if not ips:
        ips.append("127.0.0.1")
    return ips


STREAM_PRESETS: Dict[str, Dict[str, Any]] = {
    "cad_crisp": {
        "label": "3ds Max / CAD Crisp",
        "description": "60 FPS siêu mượt khi xoay viewport + tự làm nét 4:4:4 sắc cạnh wireframe khi dừng chuột",
        "fps": 60,
        "bitrate_mbps": 12.0,
        "max_width": 2560,
        "max_height": 1440,
        "mode": "hybrid_h264",
        "jpeg_quality": 90,
        "still_refine": True,
    },
    "ultra_low_latency": {
        "label": "Ultra-Low Latency (60 FPS)",
        "description": "Độ trễ thấp nhất cho điều khiển thời gian thực, tối ưu băng thông Internet",
        "fps": 60,
        "bitrate_mbps": 8.0,
        "max_width": 1920,
        "max_height": 1080,
        "mode": "h264",
        "jpeg_quality": 82,
        "still_refine": False,
    },
    "low_gpu_client": {
        "label": "Low-GPU Client Safe",
        "description": "Giải mã siêu nhẹ cho máy điều khiển GPU yếu/laptop văn phòng khi điều khiển Host chạy 3ds Max",
        "fps": 45,
        "bitrate_mbps": 4.5,
        "max_width": 1600,
        "max_height": 900,
        "mode": "hybrid_h264",
        "jpeg_quality": 85,
        "still_refine": True,
    },
    "tile_safe": {
        "label": "Compatibility Tile Mode",
        "description": "Truyền vùng thay đổi (Dirty-Tile) không cần giải mã video GPU — chạy tốt trên mọi máy tính cũ",
        "fps": 30,
        "bitrate_mbps": 6.0,
        "max_width": 1920,
        "max_height": 1080,
        "mode": "tile",
        "jpeg_quality": 82,
        "still_refine": True,
    },
}


@dataclass
class AppConfig:
    device_id: str = field(default_factory=generate_device_id)
    device_name: str = field(default_factory=socket.gethostname)
    personal_password: str = ""  # Custom user-created permanent password (works alongside session password)
    host_port: int = DEFAULT_HOST_PORT
    internet_tunnel_enabled: bool = True
    directory_url: str = DEFAULT_DIRECTORY_URL  # Cloudflare Workers 9-digit Directory + WebRTC P2P Signaling
    relay_url: str = f"ws://127.0.0.1:{DEFAULT_RELAY_PORT}"
    relay_enabled: bool = False
    preferred_encoder: str = "auto"
    preferred_capture: str = "auto"
    default_preset: str = "cad_crisp"
    saved_connections: list[dict[str, Any]] = field(default_factory=list)

    @classmethod
    def load(cls) -> "AppConfig":
        CONFIG_DIR.mkdir(parents=True, exist_ok=True)
        if CONFIG_FILE.exists():
            try:
                data = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
                # Migrate old key names gracefully if present
                if "fixed_password" in data and "personal_password" not in data:
                    data["personal_password"] = data["fixed_password"]
                if "recent_connections" in data and "saved_connections" not in data:
                    data["saved_connections"] = data["recent_connections"]
                valid_fields = {f.name for f in cls.__dataclass_fields__.values()}
                filtered = {k: v for k, v in data.items() if k in valid_fields}
                cfg = cls(**filtered)
                migrated = False
                if len(normalize_device_id(cfg.device_id)) != 9:
                    cfg.device_id = generate_device_id()
                    migrated = True
                # Auto-upgrade old localhost placeholder configs to live Cloudflare 9-digit Directory
                old_local_dirs = ("", f"http://127.0.0.1:{DEFAULT_RELAY_PORT}", f"http://localhost:{DEFAULT_RELAY_PORT}")
                if (cfg.directory_url or "").strip().rstrip("/") in old_local_dirs:
                    cfg.directory_url = DEFAULT_DIRECTORY_URL
                    migrated = True
                if cfg.relay_enabled and (cfg.relay_url or "").startswith(("ws://127.0.0.1", "ws://localhost")):
                    cfg.relay_enabled = False
                    migrated = True
                if migrated:
                    cfg.save()
                return cfg
            except Exception:
                pass
        cfg = cls()
        cfg.save()
        return cfg

    def save(self) -> None:
        CONFIG_DIR.mkdir(parents=True, exist_ok=True)
        CONFIG_FILE.write_text(
            json.dumps(asdict(self), indent=2, ensure_ascii=False),
            encoding="utf-8",
        )

    def upsert_connection(
        self,
        target: str,
        mode: str,
        label: str = "",
        pinned: bool | None = None,
    ) -> list[dict[str, Any]]:
        target = target.strip()
        if not target:
            return self.saved_connections
        existing = None
        remaining = []
        for item in self.saved_connections:
            if item.get("target") == target and item.get("mode") == mode:
                existing = item
            else:
                remaining.append(item)

        entry = {
            "id": existing.get("id") if existing else secrets.token_hex(4),
            "target": target,
            "mode": mode,
            "label": label.strip() if label.strip() else (existing.get("label") if existing else target),
            "pinned": bool(pinned) if pinned is not None else bool(existing.get("pinned", False) if existing else False),
            "last_connected": int(time.time()),
        }
        # Keep pinned items first, then most recently connected
        all_items = [entry] + remaining
        pinned_items = [x for x in all_items if x.get("pinned")]
        unpinned_items = [x for x in all_items if not x.get("pinned")]
        self.saved_connections = (pinned_items + unpinned_items)[:20]
        self.save()
        return self.saved_connections

    def delete_connection(self, conn_id: str) -> list[dict[str, Any]]:
        self.saved_connections = [x for x in self.saved_connections if x.get("id") != conn_id]
        self.save()
        return self.saved_connections

    def toggle_pin_connection(self, conn_id: str) -> list[dict[str, Any]]:
        for x in self.saved_connections:
            if x.get("id") == conn_id:
                x["pinned"] = not bool(x.get("pinned", False))
                break
        pinned_items = [x for x in self.saved_connections if x.get("pinned")]
        unpinned_items = [x for x in self.saved_connections if not x.get("pinned")]
        self.saved_connections = pinned_items + unpinned_items
        self.save()
        return self.saved_connections
