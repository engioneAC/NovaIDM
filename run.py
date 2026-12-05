"""NovaIDM - Main entry point for the local Windows desktop application."""

from __future__ import annotations

import os
import sys
from pathlib import Path

# Ensure package root is importable whether run directly or via PyInstaller
APP_ROOT = Path(__file__).resolve().parent
if str(APP_ROOT) not in sys.path:
    sys.path.insert(0, str(APP_ROOT))


def main() -> int:
    # Enable HiDPI scaling on Windows before QApplication instantiation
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

    # Clean Chinese-friendly Windows font
    font = QFont("Microsoft YaHei UI", 9)
    app.setFont(font)

    from core.config import ConfigManager
    from core.database import TaskDatabase
    from core.downloader import DownloadEngine
    from core.gpt_client import GPTService
    from server.bridge import LocalBridgeServer
    from ui.main_window import MainWindow

    config_manager = ConfigManager()
    db = TaskDatabase()
    engine = DownloadEngine(config_manager, db)
    gpt_service = GPTService(config_manager, engine)

    window = MainWindow(config_manager, engine, gpt_service)
    bridge = LocalBridgeServer(
        config_manager,
        engine,
        gpt_service,
        on_browser_download_request=window.handle_browser_download_request,
    )
    window.attach_bridge(bridge)
    bridge.start()

    window.show()
    exit_code = app.exec_()

    window._shutdown()
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
