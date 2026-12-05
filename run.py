"""NovaIDM - Main entry point for the local Windows desktop application.

Default: Windows 11 native Mica desktop shell (pywebview Edge WebView2 + React UI).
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
APP_ROOT = Path(__file__).resolve().parent
if str(APP_ROOT) not in sys.path:
    sys.path.insert(0, str(APP_ROOT))


def _release_existing_bridge(config) -> None:
    import httpx

    host, port = config.bridge_host, config.bridge_port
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

            if os.name == "nt" and result.status_code in (404, 405):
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


def _run_legacy_qt(config_manager, engine, gpt_service) -> int:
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

    window.show()
    exit_code = app.exec_()

    window._shutdown()
    return exit_code


def _run_mica_shell(config_manager, engine, gpt_service) -> int:
    from desktop_shell import MicaDesktopShell
    from server.bridge import LocalBridgeServer

    bridge = LocalBridgeServer(config_manager, engine, gpt_service)
    shell = MicaDesktopShell(APP_ROOT, config_manager, engine, gpt_service, bridge)
    return shell.run()


def main() -> int:
    # Windows GUI launchers leave both streams unset for the lifetime of the process.
    if sys.stdout is None:
        sys.stdout = open(os.devnull, "w", encoding="utf-8")
    if sys.stderr is None:
        sys.stderr = open(os.devnull, "w", encoding="utf-8")

    legacy_qt = "--legacy-qt" in sys.argv

    from core.config import ConfigManager
    from core.database import TaskDatabase
    from core.downloader import DownloadEngine
    from core.gpt_client import GPTService

    config_manager = ConfigManager()
    _release_existing_bridge(config_manager.config)
    db = TaskDatabase()
    engine = DownloadEngine(config_manager, db)
    gpt_service = GPTService(config_manager, engine)

    if not legacy_qt:
        try:
            import webview  # noqa: F401

            return _run_mica_shell(config_manager, engine, gpt_service)
        except ImportError:
            pass

    return _run_legacy_qt(config_manager, engine, gpt_service)


if __name__ == "__main__":
    raise SystemExit(main())
