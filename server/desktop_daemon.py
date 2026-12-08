"""Headless desktop daemon with tray and on-demand window processes."""

from __future__ import annotations

import json
import logging
import os
import subprocess
import sys
import threading
import time
from pathlib import Path
from urllib.parse import parse_qsl, unquote, urlsplit

from core.categories import EXT_TO_CATEGORY
from core.config import get_app_data_dir
from core.windows_integration import app_command, register_native_messaging, set_autostart
from server.windows_instance import _bring_hwnd_to_front, _win32_get_clipboard_text, process_window, close_window

logger = logging.getLogger(__name__)


def _is_downloadable_clipboard_url(text: str) -> bool:
    text = text.strip()
    if not text or any(ch.isspace() for ch in text):
        return False
    try:
        parsed = urlsplit(text)
    except ValueError:
        return False
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        return False
    candidates = [unquote(parsed.path)]
    candidates.extend(
        value
        for key, value in parse_qsl(parsed.query)
        if key.casefold() in {"filename", "file", "download", "url"}
    )
    for candidate in candidates:
        suffix = Path(candidate.split("?", 1)[0]).suffix.lower().lstrip(".")
        if suffix in EXT_TO_CATEGORY and suffix not in {"html", "htm"}:
            return True
    return False


def _load_tray_image(app_root: Path):
    from PIL import Image, ImageDraw

    icon_path = app_root / "assets" / "icon.png"
    if icon_path.is_file():
        try:
            return Image.open(icon_path)
        except Exception:
            pass
    img = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    draw.rounded_rectangle((4, 4, 60, 60), radius=14, fill=(24, 24, 27, 255))
    draw.line((32, 16, 32, 42), fill=(255, 255, 255, 255), width=5)
    draw.line((21, 31, 32, 42, 43, 31), fill=(255, 255, 255, 255), width=5)
    draw.line((18, 49, 46, 49), fill=(255, 255, 255, 255), width=5)
    return img


class DesktopDaemon:
    def __init__(self, app_root, config_manager, engine, bridge) -> None:
        self.app_root = app_root
        self.config_manager = config_manager
        self.engine = engine
        self.bridge = bridge
        cfg = config_manager.config
        self.host, self.port = cfg.bridge_host, cfg.bridge_port
        self._stop = threading.Event()
        self._lock = threading.Lock()
        self._main: subprocess.Popen | None = None
        self._popups: dict[str, subprocess.Popen] = {}
        self._tray = None

    def _spawn(self, *args: str) -> subprocess.Popen:
        options = {"creationflags": subprocess.CREATE_NO_WINDOW} if sys.platform == "win32" else {}
        return subprocess.Popen(
            app_command(*args, "--bridge-port", str(self.port)),
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            close_fds=True, **options,
        )

    def show_window(self, *, add_download: bool = False) -> None:
        with self._lock:
            if self._stop.is_set():
                return
            if self._main is None or self._main.poll() is not None:
                args = ("--ui-window", "--add-download") if add_download else ("--ui-window",)
                self._main = self._spawn(*args)
                return
            _bring_hwnd_to_front(process_window(self._main.pid))
            if add_download:
                self.bridge.broadcast_event("open_add_dialog", {})

    def open_popup(self, payload: dict) -> None:
        popup_id = payload["popup_id"]
        with self._lock:
            if self._stop.is_set():
                raise OSError("NovaIDM is shutting down")
            self._popups[popup_id] = self._spawn("--popup-window", popup_id)

    def quit(self) -> None:
        self._stop.set()

    def _reap_windows(self) -> None:
        with self._lock:
            if self._main is not None and (code := self._main.poll()) is not None:
                self._main = None
                if code == 0 and not self.config_manager.config.minimize_to_tray:
                    self.quit()
            for popup_id, process in list(self._popups.items()):
                if process.poll() is not None:
                    del self._popups[popup_id]
                    self.bridge.discard_popup(popup_id)

    def _close_windows(self) -> None:
        with self._lock:
            children = [process for process in [self._main, *self._popups.values()]
                        if process is not None and process.poll() is None]
        deadline = time.monotonic() + 2
        for process in children:
            close_window(process_window(process.pid))
        for process in children:
            try:
                try:
                    process.wait(timeout=max(0, deadline - time.monotonic()))
                except subprocess.TimeoutExpired:
                    process.terminate()
                    process.wait(timeout=2)
            except (OSError, subprocess.TimeoutExpired):
                logger.debug("Could not close child window", exc_info=True)

    def _start_tray(self) -> None:
        try:
            import pystray

            menu = pystray.Menu(
                pystray.MenuItem("显示 NovaIDM", lambda _icon, _item: self.show_window(), default=True),
                pystray.MenuItem("新建下载", lambda _icon, _item: self.show_window(add_download=True)),
                pystray.MenuItem("全部暂停", lambda _icon, _item: self.engine.pause_all()),
                pystray.Menu.SEPARATOR,
                pystray.MenuItem("退出", lambda _icon, _item: self.quit()),
            )
            self._tray = pystray.Icon("NovaIDM", _load_tray_image(self.app_root), "NovaIDM", menu)
            threading.Thread(target=self._tray.run, name="NovaIDM-Tray", daemon=True).start()
        except Exception as exc:
            logger.warning("Tray icon unavailable: %s", exc)

    def _watch_clipboard(self) -> None:
        previous = _win32_get_clipboard_text().strip()
        while not self._stop.wait(0.9):
            text = _win32_get_clipboard_text().strip()
            if text == previous:
                continue
            previous = text
            if self.config_manager.config.clipboard_monitor and _is_downloadable_clipboard_url(text):
                self.bridge.broadcast_event("clipboard_url_detected", {"url": text})

    def run(self, *, minimized: bool, on_bridge_ready=None) -> int:
        self.bridge.on_show_request = self.show_window
        self.bridge.on_shutdown_request = self.quit
        self.bridge.on_browser_download_request = self.open_popup
        marker = get_app_data_dir() / "daemon.json"
        try:
            self.bridge.start()
            deadline = time.monotonic() + 5
            while not self.bridge.is_running and not self.bridge.last_error and time.monotonic() < deadline:
                time.sleep(0.05)
            if not self.bridge.is_running:
                logger.error("Bridge startup failed: %s", self.bridge.last_error)
                return 1
            temporary = marker.with_suffix(".tmp")
            temporary.write_text(json.dumps({"host": self.host, "port": self.port, "pid": os.getpid()}))
            temporary.replace(marker)
            if on_bridge_ready is not None:
                on_bridge_ready()
            self._start_tray()
            if sys.platform == "win32":
                threading.Thread(target=self._watch_clipboard, name="NovaIDM-Clipboard", daemon=True).start()
            if not minimized:
                self.show_window()
            while not self._stop.wait(0.25):
                self._reap_windows()
            return 0
        finally:
            self.quit()
            try:
                self._close_windows()
            finally:
                try:
                    if self._tray is not None:
                        self._tray.stop()
                finally:
                    try:
                        self.bridge.stop()
                    finally:
                        self.engine.shutdown()


def sync_windows_integration(config) -> None:
    """Refresh install paths on startup and apply configured Windows defaults."""
    if sys.platform != "win32":
        return
    if config.auto_register_native_host:
        try:
            register_native_messaging(config.extra_extension_ids)
        except (OSError, ValueError):
            logger.warning("Could not register native messaging", exc_info=True)
    if config.start_on_boot:
        try:
            set_autostart(True)
        except OSError:
            logger.warning("Could not register Windows startup", exc_info=True)


