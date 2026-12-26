"""Zero-config Global Internet Tunnel for Ultimate Vision.

Allows ANY two computers anywhere on the Internet to connect securely over TLS (wss://)
without sharing a LAN, without router port-forwarding, and without needing a VPS.

Engine priority:
1. Native Pinggy SDK (embedded inside UltimateVision.exe — Asia-Pacific edge `ap.a.pinggy.io:443`
   with fallback to global `a.pinggy.io:443`, full binary WebSocket support & auto-reconnect).
2. Optional local `cloudflared.exe` if present in `bin/`.
"""

from __future__ import annotations

import asyncio
import re
import subprocess
from typing import Callable, Optional

from velodesk.paths import get_cloudflared_path

TRYCF_PATTERN = re.compile(r"https://([a-z0-9-]+\.trycloudflare\.com)", re.IGNORECASE)


class InternetTunnelManager:
    """Exposes the local Ultimate Vision Host over encrypted TLS (wss://) on the public Internet."""

    def __init__(
        self,
        local_port: int,
        on_change: Optional[Callable[[], None]] = None,
    ) -> None:
        self.local_port = local_port
        self.on_change = on_change
        self.status: str = "stopped"  # stopped | starting | online | error | unavailable
        self.provider: str = ""       # pinggy | cloudflare
        self.public_host: str = ""
        self.public_url: str = ""     # wss://<host>/ws
        self.internet_code: str = ""  # Clean shareable host code
        self.error: str = ""
        self._pinggy_tunnel = None
        self._cf_proc: Optional[asyncio.subprocess.Process] = None
        self._task: Optional[asyncio.Task] = None
        self._want_running = False

    def get_info(self) -> dict:
        has_pinggy = False
        try:
            import pinggy  # noqa: F401
            has_pinggy = True
        except Exception:
            pass
        return {
            "status": self.status,
            "provider": self.provider,
            "internet_code": self.internet_code,
            "public_host": self.public_host,
            "public_url": self.public_url,
            "error": self.error,
            "binary_available": has_pinggy or (get_cloudflared_path() is not None),
        }

    def _notify(self) -> None:
        if self.on_change:
            try:
                self.on_change()
            except Exception:
                pass

    async def start(self) -> None:
        if self._want_running and self.status in ("starting", "online"):
            return
        self._want_running = True
        self.status = "starting"
        self.error = ""
        self.internet_code = ""
        self.public_host = ""
        self.public_url = ""
        self._notify()
        self._task = asyncio.create_task(self._run_loop())

    async def stop(self) -> None:
        self._want_running = False
        if self._pinggy_tunnel is not None:
            try:
                self._pinggy_tunnel.stop()
            except Exception:
                pass
            self._pinggy_tunnel = None
        if self._cf_proc is not None:
            try:
                self._cf_proc.kill()
                await asyncio.wait_for(self._cf_proc.wait(), timeout=2.0)
            except Exception:
                pass
            self._cf_proc = None
        if self._task is not None:
            self._task.cancel()
            try:
                await self._task
            except BaseException:
                pass
            self._task = None
        self.status = "stopped"
        self.internet_code = ""
        self.public_host = ""
        self.public_url = ""
        self.error = ""
        self._notify()

    def _start_pinggy_sync(self):
        import pinggy

        pinggy.disable_log()
        last_err = None
        for srv in ("ap.a.pinggy.io:443", "a.pinggy.io:443"):
            try:
                tun = pinggy.start_tunnel(
                    forwardto=f"127.0.0.1:{self.local_port}",
                    type="http",
                    serveraddress=srv,
                    autoreconnect=True,
                )
                urls = list(getattr(tun, "urls", []) or [])
                https_url = next((u for u in urls if u.startswith("https://")), "")
                if https_url:
                    return tun, https_url
                tun.stop()
            except Exception as exc:
                last_err = exc
        raise RuntimeError(f"Pinggy unavailable: {last_err}")

    async def _run_loop(self) -> None:
        loop = asyncio.get_running_loop()

        # Prefer bundled cloudflared if present; otherwise embedded native Pinggy SDK
        cf_bin = get_cloudflared_path()
        if cf_bin is not None:
            await self._run_cloudflared(str(cf_bin))
            return

        while self._want_running:
            try:
                self.provider = "pinggy"
                self.status = "starting"
                self.error = ""
                self._notify()

                tun, https_url = await asyncio.wait_for(
                    loop.run_in_executor(None, self._start_pinggy_sync),
                    timeout=18.0,
                )
                if not self._want_running:
                    tun.stop()
                    return

                self._pinggy_tunnel = tun
                host = https_url.replace("https://", "").rstrip("/")
                self.public_host = host
                self.internet_code = host
                self.public_url = f"wss://{host}/ws"
                self.status = "online"
                self.error = ""
                self._notify()

                # Monitor tunnel health & refresh URL if Pinggy auto-reconnected
                while self._want_running and self._pinggy_tunnel is not None:
                    await asyncio.sleep(5.0)
                    try:
                        cur_urls = list(getattr(self._pinggy_tunnel, "urls", []) or [])
                        cur_https = next((u for u in cur_urls if u.startswith("https://")), "")
                        if cur_https:
                            new_host = cur_https.replace("https://", "").rstrip("/")
                            if new_host != self.public_host:
                                self.public_host = new_host
                                self.internet_code = new_host
                                self.public_url = f"wss://{new_host}/ws"
                                self._notify()
                    except Exception:
                        break
            except asyncio.CancelledError:
                break
            except Exception as exc:
                self.status = "error"
                self.internet_code = ""
                self.public_host = ""
                self.public_url = ""
                self.error = f"Không thể mở kết nối Internet ({str(exc)[:80]}), đang thử lại..."
                self._notify()
                await asyncio.sleep(5.0)

    async def _run_cloudflared(self, cf_bin: str) -> None:
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        while self._want_running:
            try:
                self.provider = "cloudflare"
                self.status = "starting"
                self.error = ""
                self._notify()
                proc = await asyncio.create_subprocess_exec(
                    cf_bin, "tunnel", "--url", f"http://127.0.0.1:{self.local_port}",
                    "--no-autoupdate", "--protocol", "http2",
                    stdin=asyncio.subprocess.DEVNULL,
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.STDOUT,
                    creationflags=creationflags,
                )
                self._cf_proc = proc
                assert proc.stdout is not None
                while self._want_running:
                    line_bytes = await proc.stdout.readline()
                    if not line_bytes:
                        break
                    m = TRYCF_PATTERN.search(line_bytes.decode("utf-8", errors="ignore"))
                    if m and not self.public_host:
                        host = m.group(1).lower()
                        self.public_host = host
                        self.internet_code = host
                        self.public_url = f"wss://{host}/ws"
                        self.status = "online"
                        self._notify()
                await proc.wait()
                self._cf_proc = None
                if not self._want_running:
                    break
                await asyncio.sleep(3.5)
            except asyncio.CancelledError:
                break
            except Exception as exc:
                self.status = "error"
                self.error = str(exc)[:100]
                self._notify()
                await asyncio.sleep(5.0)
