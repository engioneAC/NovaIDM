"""NovaIDM - Main entry point for the local Windows desktop application.

Default: headless download daemon with an on-demand Windows Mica window.
Fallback: Pass `--legacy-qt` to launch the classic PyQt5 desktop window.
"""

from __future__ import annotations

import os
import socket
import sys
import time
from ipaddress import ip_address
from pathlib import Path

# Ensure package root is importable whether run directly or via PyInstaller
if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
    APP_ROOT = Path(sys._MEIPASS)
else:
    APP_ROOT = Path(__file__).resolve().parent
if str(APP_ROOT) not in sys.path:
    sys.path.insert(0, str(APP_ROOT))


def _release_existing_bridge(config, *, replace: bool = False, active_url: str | None = None) -> None:
    import httpx
    from urllib.parse import urlsplit

    parsed = urlsplit(active_url) if active_url else None
    host = parsed.hostname if parsed else config.bridge_host
    port = parsed.port if parsed else config.bridge_port
    if host.lower() == "localhost":
        addresses = ("127.0.0.1", "::1")
    else:
        try:
            address = ip_address(host)
        except ValueError:
            return
        if not address.is_loopback:
            return
        addresses = (str(address),)

    with httpx.Client(timeout=0.5, trust_env=False) as client:
        for address in addresses:
            url_host = f"[{address}]" if ":" in address else address
            base = f"http://{url_host}:{port}"
            try:
                ping = client.get(f"{base}/api/ping")
                if not ping.is_success:
                    continue
                identity = ping.json()
                if not isinstance(identity, dict) or identity.get("app") != "NovaIDM":
                    continue
                if identity.get("pid") == os.getpid():
                    continue
                result = client.post(
                    f"{base}/api/system/shutdown",
                    headers={"X-NovaIDM-Token": config.bridge_token},
                )
            except (httpx.HTTPError, ValueError):
                continue

            if os.name == "nt" and (
                result.status_code in (404, 405) or (replace and result.status_code == 401)
            ):
                from server.windows_instance import close_legacy_instance

                if not close_legacy_instance(address, port, identity.get("pid"), APP_ROOT):
                    continue
            elif not result.is_success:
                continue

            deadline = time.monotonic() + 3
            while time.monotonic() < deadline:
                try:
                    with socket.create_connection((address, port), timeout=0.15):
                        pass
                except OSError:
                    break
                time.sleep(0.1)


def _acquire_startup_lock(timeout_ms: int = 12000):
    """Serialize concurrent launches on Windows so double-clicks never spawn two windows."""
    if os.name != "nt":
        return None
    try:
        import ctypes
        from ctypes import wintypes

        kernel32 = ctypes.windll.kernel32
        kernel32.CreateMutexW.argtypes = [wintypes.LPVOID, wintypes.BOOL, wintypes.LPCWSTR]
        kernel32.CreateMutexW.restype = wintypes.HANDLE
        kernel32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
        kernel32.WaitForSingleObject.restype = wintypes.DWORD
        kernel32.ReleaseMutex.argtypes = [wintypes.HANDLE]
        kernel32.ReleaseMutex.restype = wintypes.BOOL
        kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
        kernel32.CloseHandle.restype = wintypes.BOOL

        handle = kernel32.CreateMutexW(None, False, "Local\\NovaIDM_Startup_Lock")
        if not handle:
            return None
        wait_res = kernel32.WaitForSingleObject(handle, timeout_ms)
        # WAIT_OBJECT_0 (0) or WAIT_ABANDONED (0x80) both grant ownership
        if wait_res in (0, 0x80):
            return handle
        kernel32.CloseHandle(handle)
        return None
    except Exception:
        return None


def _release_startup_lock(handle) -> None:
    if not handle or os.name != "nt":
        return
    try:
        import ctypes

        kernel32 = ctypes.windll.kernel32
        kernel32.ReleaseMutex(handle)
        kernel32.CloseHandle(handle)
    except Exception:
        pass


def _run_legacy_qt(config_manager, engine, gpt_service, on_bridge_ready=None) -> int:
    os.environ.setdefault("QT_AUTO_SCREEN_SCALE_FACTOR", "1")

    from PyQt5.QtCore import Qt
    from PyQt5.QtGui import QFont
    from PyQt5.QtWidgets import QApplication

    QApplication.setAttribute(Qt.AA_EnableHighDpiScaling, True)
    QApplication.setAttribute(Qt.AA_UseHighDpiPixmaps, True)

    app = QApplication(sys.argv)
    app.setApplicationName("NovaIDM")
    app.setOrganizationName("NovaIDM")
    app.setQuitOnLastWindowClosed(False)

    font = QFont("Microsoft YaHei UI", 9)
    font.setStyleStrategy(QFont.PreferAntialias)
    app.setFont(font)

    from server.bridge import LocalBridgeServer
    from ui.main_window import MainWindow

    window = MainWindow(config_manager, engine, gpt_service)
    bridge = LocalBridgeServer(config_manager, engine, gpt_service)
    window.attach_bridge(bridge)
    bridge.start()
    deadline = time.monotonic() + 5.0
    while not bridge.is_running and not bridge.last_error and time.monotonic() < deadline:
        time.sleep(0.05)
    if on_bridge_ready is not None:
        on_bridge_ready()

    window.show()
    exit_code = app.exec_()

    window._shutdown()
    return exit_code


def main() -> int:
    argv = sys.argv[1:]
    if "--native-host" in argv or any(arg.startswith(("chrome-extension://", "edge-extension://")) for arg in argv):
        from server.native_host import main as native_main

        return native_main()

    # Windows GUI launchers leave both streams unset for the lifetime of the process.
    if sys.stdout is None:
        sys.stdout = open(os.devnull, "w", encoding="utf-8")
    if sys.stderr is None:
        sys.stderr = open(os.devnull, "w", encoding="utf-8")

    import argparse

    parser = argparse.ArgumentParser()
    parser.add_argument("--legacy-qt", action="store_true")
    parser.add_argument("--replace", action="store_true")
    parser.add_argument("--minimized", action="store_true")
    parser.add_argument("--ui-window", action="store_true")
    parser.add_argument("--popup-window")
    parser.add_argument("--bridge-port", type=int)
    parser.add_argument("--add-download", action="store_true")
    args = parser.parse_args(argv)

    from core.config import ConfigManager
    from server.native_host import bridge_url, find_bridge

    if args.ui_window or args.popup_window:
        from desktop_shell import MicaDesktopShell

        config = ConfigManager().config
        url = bridge_url(config.bridge_host, args.bridge_port or config.bridge_port)
        return MicaDesktopShell(APP_ROOT, url, config).run(args.popup_window, add_download=args.add_download)

    import httpx

    startup_lock = _acquire_startup_lock()
    if os.name == "nt" and startup_lock is None:
        return 1
    lock_released = False

    def release_lock() -> None:
        nonlocal lock_released
        if not lock_released:
            lock_released = True
            _release_startup_lock(startup_lock)

    try:
        config_manager = ConfigManager()
        config = config_manager.config
        active_url = None
        with httpx.Client(timeout=1, trust_env=False) as client:
            existing = find_bridge(client, config)
            if existing:
                active_url, _ = existing
                if not args.replace and not args.legacy_qt:
                    if args.minimized:
                        return 0
                    try:
                        response = client.post(
                            f"{active_url}/api/system/show", headers={"X-NovaIDM-Token": config.bridge_token},
                        )
                        if response.is_success:
                            return 0
                        if response.status_code not in (404, 405):
                            return 1
                    except httpx.HTTPError:
                        return 1
        _release_existing_bridge(config, replace=args.replace, active_url=active_url)

        from core.database import TaskDatabase
        from core.downloader import DownloadEngine
        from core.gpt_client import GPTService
        from server.desktop_daemon import DesktopDaemon, sync_windows_integration

        sync_windows_integration(config)
        db = TaskDatabase()
        engine = DownloadEngine(config_manager, db)
        gpt_service = GPTService(config_manager, engine)

        if args.legacy_qt:
            return _run_legacy_qt(config_manager, engine, gpt_service, on_bridge_ready=release_lock)

        from server.bridge import LocalBridgeServer

        bridge = LocalBridgeServer(config_manager, engine, gpt_service)
        return DesktopDaemon(APP_ROOT, config_manager, engine, bridge).run(
            minimized=args.minimized, on_bridge_ready=release_lock,
        )
    finally:
        release_lock()


if __name__ == "__main__":
    raise SystemExit(main())
