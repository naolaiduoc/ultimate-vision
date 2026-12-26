"""Main entry point for Ultimate Vision Remote Desktop (.exe and source)."""

from __future__ import annotations

import argparse
import asyncio
import threading
import webbrowser

from velodesk.capture import enable_per_monitor_dpi_awareness
from velodesk.config import DEFAULT_RELAY_PORT, DEFAULT_UI_PORT, format_device_id
from velodesk.local_bridge import UltimateVisionCore
from velodesk.paths import get_assets_dir
from velodesk.relay_server import run_standalone_relay


def main() -> None:
    enable_per_monitor_dpi_awareness()

    parser = argparse.ArgumentParser(description="Ultimate Vision — GPU-Adaptive Internet & LAN Remote Desktop")
    parser.add_argument("--relay-only", action="store_true", help="Run standalone 9-digit ID Relay Server")
    parser.add_argument("--relay-port", type=int, default=DEFAULT_RELAY_PORT, help="Port for standalone relay")
    parser.add_argument("--host-only", action="store_true", help="Run background Host service without GUI window")
    parser.add_argument("--browser", action="store_true", help="Open UI in default browser")
    parser.add_argument("--ui-port", type=int, default=DEFAULT_UI_PORT, help="Local UI HTTP port")
    parser.add_argument("--no-local-relay", action="store_true", help="Do not auto-start embedded local relay")
    parser.add_argument("--no-tunnel", action="store_true", help="Disable auto Cloudflare Internet Tunnel")
    args = parser.parse_args()

    if args.relay_only:
        asyncio.run(run_standalone_relay(host="0.0.0.0", port=args.relay_port))
        return

    core = UltimateVisionCore(
        ui_port=args.ui_port,
        start_local_relay=not args.no_local_relay,
        enable_internet_tunnel=False if args.no_tunnel else None,
    )
    ready_event = threading.Event()
    started_port = [args.ui_port]
    loop_holder: list[asyncio.AbstractEventLoop] = []

    def backend_thread() -> None:
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        loop_holder.append(loop)
        try:
            started_port[0] = loop.run_until_complete(core.start())
            ready_event.set()
            loop.run_forever()
        finally:
            try:
                loop.run_until_complete(core.stop())
            except Exception:
                pass
            loop.close()

    t = threading.Thread(target=backend_thread, daemon=True)
    t.start()
    ready_event.wait(timeout=15.0)

    url = f"http://127.0.0.1:{started_port[0]}"
    st = core.host_service.get_status()
    print("=" * 64)
    print("  Ultimate Vision — GPU-Adaptive Internet & LAN Remote Desktop")
    print(f"  Device ID (Relay) : {format_device_id(st['device_id'])}")
    print(f"  Session Password  : {st['password']}")
    print(f"  LAN Address       : {', '.join(st['lan_ips'])}:{st['host_port']}")
    print(f"  Local UI          : {url}")
    print("=" * 64)

    if args.host_only:
        try:
            while t.is_alive():
                t.join(timeout=0.5)
        except KeyboardInterrupt:
            pass
    elif args.browser:
        webbrowser.open(url)
        try:
            while t.is_alive():
                t.join(timeout=0.5)
        except KeyboardInterrupt:
            pass
    else:
        try:
            import webview

            ico_path = get_assets_dir() / "ultimate_vision.ico"
            webview.create_window(
                "Ultimate Vision — Remote Desktop",
                url=url,
                width=1340,
                height=860,
                min_size=(960, 640),
                background_color="#f4f7fb",
                text_select=True,
            )
            start_kwargs = {"gui": "edgechromium"}
            if ico_path.exists():
                start_kwargs["icon"] = str(ico_path)
            webview.start(**start_kwargs)
        except Exception as exc:
            print(f"[Info] Fallback to browser ({exc})...")
            webbrowser.open(url)
            try:
                while t.is_alive():
                    t.join(timeout=0.5)
            except KeyboardInterrupt:
                pass

    if loop_holder:
        loop_holder[0].call_soon_threadsafe(loop_holder[0].stop)
    t.join(timeout=4.0)


if __name__ == "__main__":
    main()
