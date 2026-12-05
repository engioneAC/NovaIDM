"""Native Windows 11 Mica desktop shell for NovaIDM using pywebview (WebView2) + pystray."""

from __future__ import annotations

import ctypes
import logging
import os
import subprocess
import sys
import threading
import time
from ctypes import wintypes
from pathlib import Path
from typing import Any, Callable, Optional
from urllib.parse import parse_qsl, unquote, urlencode, urlsplit

from core.categories import EXT_TO_CATEGORY
from core.config import get_app_data_dir

logger = logging.getLogger(__name__)

# Win32 DWM constants
DWMWA_USE_IMMERSIVE_DARK_MODE = 20
DWMWA_WINDOW_CORNER_PREFERENCE = 33
DWMWA_SYSTEMBACKDROP_TYPE = 38
DWMWA_MICA_EFFECT = 1029

DWMWCP_ROUND = 2
DWMSBT_MAINWINDOW = 2  # Windows 11 Mica
DWMSBT_TABBEDWINDOW = 4  # Windows 11 Mica Alt


class _MARGINS(ctypes.Structure):
    _fields_ = [
        ("cxLeftWidth", ctypes.c_int),
        ("cxRightWidth", ctypes.c_int),
        ("cyTopHeight", ctypes.c_int),
        ("cyBottomHeight", ctypes.c_int),
    ]


def _windows_build_number() -> int:
    if sys.platform != "win32":
        return 0
    try:
        return int(sys.getwindowsversion().build)
    except Exception:
        return 0


def _dwm_set_int(hwnd: int, attr: int, value: int) -> bool:
    if sys.platform != "win32" or not hwnd:
        return False
    try:
        dwmapi = ctypes.windll.dwmapi
        val = ctypes.c_int(value)
        hr = dwmapi.DwmSetWindowAttribute(
            wintypes.HWND(hwnd),
            wintypes.DWORD(attr),
            ctypes.byref(val),
            ctypes.sizeof(val),
        )
        return hr == 0
    except Exception:
        return False


def apply_windows_mica(hwnd: int, dark: bool = False, form: Any = None) -> bool:
    """Apply native Windows 11 DWM Mica backdrop & dark mode synchronization."""
    if sys.platform != "win32" or not hwnd:
        return False
    build = _windows_build_number()
    _dwm_set_int(hwnd, DWMWA_USE_IMMERSIVE_DARK_MODE, 1 if dark else 0)

    if build < 22000:
        # Windows 10 graceful fallback: solid modern surface color without DWM Mica
        if form is not None:
            try:
                from System.Drawing import ColorTranslator

                form.BackColor = ColorTranslator.FromHtml("#16161a" if dark else "#f4f4f6")
            except Exception:
                pass
        return False

    try:
        if form is not None:
            try:
                from System.Drawing import Color

                # Zero-alpha black lets DWM paint the native Mica sheet underneath WebView2
                form.BackColor = Color.Black
            except Exception:
                pass

        margins = _MARGINS(-1, -1, -1, -1)
        ctypes.windll.dwmapi.DwmExtendFrameIntoClientArea(
            wintypes.HWND(hwnd), ctypes.byref(margins)
        )
        _dwm_set_int(hwnd, DWMWA_WINDOW_CORNER_PREFERENCE, DWMWCP_ROUND)
        if build >= 22621:
            return _dwm_set_int(hwnd, DWMWA_SYSTEMBACKDROP_TYPE, DWMSBT_MAINWINDOW)
        return _dwm_set_int(hwnd, DWMWA_MICA_EFFECT, 1)
    except Exception as exc:
        logger.debug("Mica DWM setup skipped: %s", exc)
        return False


def _bring_hwnd_to_front(hwnd: int) -> None:
    if sys.platform != "win32" or not hwnd:
        return
    try:
        user32 = ctypes.windll.user32
        kernel32 = ctypes.windll.kernel32
        SW_RESTORE = 9
        SW_SHOW = 5
        HWND_TOPMOST = -1
        HWND_NOTOPMOST = -2
        SWP_NOMOVE = 0x0002
        SWP_NOSIZE = 0x0001
        SWP_SHOWWINDOW = 0x0040
        ASFW_ANY = 0xFFFFFFFF

        user32.AllowSetForegroundWindow(ASFW_ANY)
        if user32.IsIconic(hwnd):
            user32.ShowWindow(hwnd, SW_RESTORE)
        else:
            user32.ShowWindow(hwnd, SW_SHOW)

        fg_hwnd = user32.GetForegroundWindow()
        cur_tid = kernel32.GetCurrentThreadId()
        fg_tid = user32.GetWindowThreadProcessId(fg_hwnd, None) if fg_hwnd else 0
        attached = False
        if fg_tid and fg_tid != cur_tid:
            attached = bool(user32.AttachThreadInput(fg_tid, cur_tid, True))
        try:
            user32.SetWindowPos(hwnd, HWND_TOPMOST, 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE | SWP_SHOWWINDOW)
            user32.BringWindowToTop(hwnd)
            user32.SetForegroundWindow(hwnd)
            user32.SetActiveWindow(hwnd)
            user32.SetWindowPos(hwnd, HWND_NOTOPMOST, 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE | SWP_SHOWWINDOW)
        finally:
            if attached:
                user32.AttachThreadInput(fg_tid, cur_tid, False)
    except Exception:
        pass


def _win32_get_clipboard_text() -> str:
    if sys.platform != "win32":
        return ""
    CF_UNICODETEXT = 13
    user32 = ctypes.windll.user32
    kernel32 = ctypes.windll.kernel32
    if not user32.OpenClipboard(None):
        return ""
    try:
        handle = user32.GetClipboardData(CF_UNICODETEXT)
        if not handle:
            return ""
        kernel32.GlobalLock.restype = ctypes.c_void_p
        ptr = kernel32.GlobalLock(handle)
        if not ptr:
            return ""
        try:
            return ctypes.wstring_at(ptr) or ""
        finally:
            kernel32.GlobalUnlock(handle)
    except Exception:
        return ""
    finally:
        user32.CloseClipboard()


def _win32_set_clipboard_text(text: str) -> bool:
    if sys.platform != "win32":
        return False
    CF_UNICODETEXT = 13
    GMEM_MOVEABLE = 0x0002
    user32 = ctypes.windll.user32
    kernel32 = ctypes.windll.kernel32
    data = (text + "\0").encode("utf-16-le")
    if not user32.OpenClipboard(None):
        return False
    try:
        user32.EmptyClipboard()
        kernel32.GlobalAlloc.restype = ctypes.c_void_p
        hmem = kernel32.GlobalAlloc(GMEM_MOVEABLE, len(data))
        if not hmem:
            return False
        kernel32.GlobalLock.restype = ctypes.c_void_p
        ptr = kernel32.GlobalLock(hmem)
        if not ptr:
            return False
        try:
            ctypes.memmove(ptr, data, len(data))
        finally:
            kernel32.GlobalUnlock(hmem)
        user32.SetClipboardData(CF_UNICODETEXT, hmem)
        return True
    except Exception:
        return False
    finally:
        user32.CloseClipboard()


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


class DesktopApi:
    """Native methods exposed to the WebView frontend as `window.pywebview.api`."""

    def __init__(self, shell: "MicaDesktopShell") -> None:
        self._shell = shell

    def minimize(self) -> None:
        self._shell.minimize_window()

    def toggle_maximize(self) -> bool:
        return self._shell.toggle_maximize_window()

    def is_maximized(self) -> bool:
        return self._shell.is_maximized()

    def close(self) -> None:
        self._shell.request_close()

    def select_directory(self, initial_dir: str = "") -> str:
        return self._shell.select_directory(initial_dir)

    def select_file(
        self, title: str = "选择文件", initial_path: str = "", file_types: Optional[list[str]] = None
    ) -> str:
        return self._shell.select_file(initial_path, file_types)

    def open_path(self, path: str) -> bool:
        target = Path(path)
        if not target.exists():
            return False
        try:
            if os.name == "nt":
                os.startfile(str(target.resolve()))
            elif sys.platform == "darwin":
                subprocess.Popen(["open", str(target.resolve())])
            else:
                subprocess.Popen(["xdg-open", str(target.resolve())])
            return True
        except OSError:
            return False

    def reveal_path(self, file_path: str, fallback_dir: str = "") -> bool:
        fp = Path(file_path) if file_path else None
        sd = Path(fallback_dir) if fallback_dir else (fp.parent if fp else None)
        try:
            if os.name == "nt":
                if fp and fp.exists():
                    subprocess.Popen(["explorer", "/select,", str(fp.resolve())])
                    return True
                if sd and sd.exists():
                    os.startfile(str(sd.resolve()))
                    return True
            elif sd and sd.exists():
                subprocess.Popen(["open" if sys.platform == "darwin" else "xdg-open", str(sd.resolve())])
                return True
        except OSError:
            return False
        return False

    def open_extension_dir(self) -> bool:
        if getattr(sys, "frozen", False):
            portable = Path(sys.executable).resolve().parent / "extension"
            if portable.is_dir():
                return self.open_path(str(portable))
        return self.open_path(str(self._shell.app_root / "extension"))

    def get_clipboard(self) -> str:
        return _win32_get_clipboard_text()

    def set_clipboard(self, text: str) -> bool:
        return _win32_set_clipboard_text(str(text))

    def set_theme(self, mode: str) -> bool:
        return self._shell.apply_theme(mode == "dark")

    def get_platform_info(self) -> dict[str, Any]:
        return {
            "is_desktop": True,
            "mica_enabled": self._shell.mica_enabled,
            "os_build": _windows_build_number(),
        }


class PopupApi(DesktopApi):
    """Scope native window operations to a single browser capture."""

    def __init__(self, shell: "MicaDesktopShell") -> None:
        super().__init__(shell)
        self._window = None

    def minimize(self) -> None:
        if self._window is not None:
            self._window.minimize()

    def close(self) -> None:
        if self._window is not None:
            self._window.destroy()

    def resize_popup(self, width: int, height: int) -> None:
        window = self._window
        if window is not None:
            width = max(420, min(1200, int(width)))
            height = max(190, min(1000, int(height)))
            self._shell._invoke_ui(lambda: window.resize(width, height), window)

    def show_main_window(self) -> None:
        self._shell.show_window()

    def toggle_maximize(self) -> bool:
        return False

    def is_maximized(self) -> bool:
        return False

    def select_directory(self, initial_dir: str = "") -> str:
        return self._shell.select_directory(initial_dir, window=self._window) if self._window else ""

    def select_file(
        self, title: str = "选择文件", initial_path: str = "", file_types: Optional[list[str]] = None
    ) -> str:
        return self._shell.select_file(initial_path, file_types, window=self._window) if self._window else ""

    def set_theme(self, mode: str) -> bool:
        return self._shell.apply_theme(mode == "dark", self._window) if self._window else False


class MicaDesktopShell:
    """Manages the frameless pywebview Edge WebView2 window, Win11 Mica DWM, tray, and clipboard."""

    def __init__(self, app_root: Path, config_manager, engine, gpt_service, bridge) -> None:
        self.app_root = app_root
        self.config_manager = config_manager
        self.engine = engine
        self.gpt_service = gpt_service
        self.bridge = bridge

        self.window = None
        self.mica_enabled = False
        self._maximized = False
        self._hidden_to_tray = False
        self._quitting = False
        self._shutdown_lock = threading.Lock()
        self._shutdown_done = False
        self._tray = None
        self._stop_event = threading.Event()
        self._clipboard_seen: set[str] = set()
        self._api = DesktopApi(self)
        self._popup_ready = threading.Event()
        self._popup_lock = threading.Lock()
        self._popups: dict[str, Any] = {}

    def _get_hwnd(self, window: Any = None) -> int:
        window = self.window if window is None else window
        if window is None:
            return 0
        native = getattr(window, "native", None)
        if native is not None:
            try:
                return int(native.Handle.ToInt64())
            except Exception:
                try:
                    return int(native.Handle.ToInt32())
                except Exception:
                    pass
        if sys.platform == "win32" and window is self.window:
            try:
                return int(ctypes.windll.user32.FindWindowW(None, window.title))
            except Exception:
                pass
        return 0

    def _invoke_ui(self, fn: Callable[[], None], window: Any = None) -> None:
        window = self.window if window is None else window
        native = getattr(window, "native", None)
        if native is not None and getattr(native, "InvokeRequired", False):
            from System import Action

            native.Invoke(Action(fn))
        else:
            fn()

    def apply_theme(self, dark: bool, window: Any = None) -> bool:
        window = self.window if window is None else window
        hwnd = self._get_hwnd(window)
        native = getattr(window, "native", None)
        if not hwnd:
            return False

        result = [False]

        def _do():
            result[0] = apply_windows_mica(hwnd, dark=dark, form=native)
            if window is self.window:
                self.mica_enabled = result[0]

        self._invoke_ui(_do, window)
        return result[0]

    def minimize_window(self) -> None:
        if self.window is not None:
            self.window.minimize()

    def is_maximized(self) -> bool:
        native = getattr(self.window, "native", None)
        if native is not None:
            try:
                import System.Windows.Forms as WinForms

                self._maximized = native.WindowState == WinForms.FormWindowState.Maximized
            except Exception:
                pass
        return self._maximized

    def toggle_maximize_window(self) -> bool:
        if self.window is None:
            return False
        if self.is_maximized():
            self.window.restore()
            self._maximized = False
        else:
            self.window.maximize()
            self._maximized = True
        return self._maximized

    def show_window(self) -> None:
        if self.window is None or self._quitting:
            return
        self._hidden_to_tray = False
        try:
            self.window.show()
        except Exception:
            pass
        hwnd = self._get_hwnd()
        if hwnd:
            _bring_hwnd_to_front(hwnd)

    def hide_window(self) -> None:
        if self.window is None:
            return
        self._hidden_to_tray = True
        try:
            self.window.hide()
        except Exception:
            pass

    def toggle_visibility(self) -> None:
        if self._hidden_to_tray:
            self.show_window()
        else:
            self.hide_window()

    def request_close(self) -> None:
        if (
            not self._quitting
            and self.config_manager.config.minimize_to_tray
            and self._tray is not None
        ):
            self.hide_window()
            return
        self.quit()

    def quit(self) -> None:
        self._quitting = True
        self._stop_event.set()
        self._close_popups()
        if self.window is not None:
            try:
                self.window.destroy()
            except Exception:
                pass
        self.shutdown()

    def select_directory(self, initial_dir: str = "", *, window: Any = None) -> str:
        window = self.window if window is None else window
        if window is None:
            return ""
        import webview

        directory = initial_dir if initial_dir and Path(initial_dir).exists() else ""
        try:
            res = window.create_file_dialog(webview.FileDialog.FOLDER, directory=directory)
            if res and len(res) > 0:
                return str(res[0])
        except Exception:
            pass
        return ""

    def select_file(self, initial_path: str = "", file_types: Optional[list[str]] = None, *, window: Any = None) -> str:
        window = self.window if window is None else window
        if window is None:
            return ""
        import webview

        directory = str(Path(initial_path).parent) if initial_path else ""
        try:
            kwargs: dict[str, Any] = {"directory": directory}
            if file_types:
                kwargs["file_types"] = tuple(file_types)
            res = window.create_file_dialog(webview.FileDialog.OPEN, **kwargs)
            if res and len(res) > 0:
                return str(res[0])
        except Exception:
            pass
        return ""

    def _on_browser_download_request(self, payload: dict[str, Any]) -> None:
        threading.Thread(
            target=self._open_download_popup, args=(payload["popup_id"],),
            name="NovaIDM-DownloadPopup", daemon=True,
        ).start()

    def _open_download_popup(self, popup_id: str) -> None:
        import webview

        if not self._popup_ready.wait(timeout=8) or self._quitting:
            self.bridge.discard_popup(popup_id)
            return

        cfg = self.config_manager.config
        query = urlencode({"mode": "popup", "popupId": popup_id})
        dark = cfg.theme == "dark"
        api = PopupApi(self)
        try:
            # pywebview 6.2.1 dispatches secondary windows through WinForms Invoke
            # when create_window is called from a worker after webview.start().
            window = webview.create_window(
                title="新建下载 · NovaIDM",
                url=f"http://{cfg.bridge_host}:{cfg.bridge_port}/?{query}",
                js_api=api,
                width=540,
                height=540,
                min_size=(420, 190),
                frameless=True,
                easy_drag=False,
                transparent=_windows_build_number() >= 22000,
                background_color="#16161a" if dark else "#f4f4f6",
            )
            api._window = window

            def forget() -> None:
                with self._popup_lock:
                    self._popups.pop(popup_id, None)
                self.bridge.discard_popup(popup_id)

            with self._popup_lock:
                self._popups[popup_id] = window
                window.events.closed += forget
            if window.events.closed.is_set():
                forget()
                return
            if self._quitting:
                window.destroy()
                return
            self.apply_theme(dark, window)
            if window.events.shown.wait(timeout=5) and not window.events.closed.is_set():
                _bring_hwnd_to_front(self._get_hwnd(window))
        except Exception:
            self.bridge.discard_popup(popup_id)
            logger.exception("Could not open the browser download window")

    def _close_popups(self) -> None:
        with self._popup_lock:
            windows = tuple(self._popups.values())
        for window in windows:
            try:
                window.destroy()
            except Exception:
                logger.debug("Could not close download window", exc_info=True)

    def _on_window_closed(self) -> None:
        self._quitting = True
        self._close_popups()

    def _on_window_closing(self) -> bool:
        if (
            not self._quitting
            and self.config_manager.config.minimize_to_tray
            and self._tray is not None
        ):
            self.hide_window()
            return False
        return True

    def _on_window_shown(self) -> None:
        self._popup_ready.set()
        theme = str(self.config_manager.config.theme or "light").lower()
        dark = theme == "dark"
        self.apply_theme(dark)
        if self.window is not None:
            try:
                marker = "true" if self.mica_enabled else "false"
                self.window.evaluate_js(
                    f"window.__NOVAIDM_DESKTOP__ = true;"
                    f"if ({marker}) document.documentElement.classList.add('is-desktop');"
                )
            except Exception:
                pass

    def _start_tray(self) -> None:
        try:
            import pystray

            image = _load_tray_image(self.app_root)
            menu = pystray.Menu(
                pystray.MenuItem("显示 / 隐藏 NovaIDM", lambda _icon, _item: self.toggle_visibility(), default=True),
                pystray.MenuItem(
                    "新建下载",
                    lambda _icon, _item: (
                        self.show_window(),
                        self.bridge.broadcast_event("open_add_dialog", {}),
                    ),
                ),
                pystray.MenuItem("全部暂停", lambda _icon, _item: self.engine.pause_all()),
                pystray.Menu.SEPARATOR,
                pystray.MenuItem("退出", lambda _icon, _item: self.quit()),
            )
            self._tray = pystray.Icon("NovaIDM", image, "NovaIDM", menu)
            threading.Thread(target=self._tray.run, name="NovaIDM-Tray", daemon=True).start()
        except Exception as exc:
            logger.warning("Tray icon unavailable: %s", exc)
            self._tray = None

    def _start_clipboard_watcher(self) -> None:
        def _loop() -> None:
            # Seed with current clipboard so we don't fire on stale copy at startup
            initial = _win32_get_clipboard_text().strip()
            if initial:
                self._clipboard_seen.add(initial)
            while not self._stop_event.wait(0.9):
                if not self.config_manager.config.clipboard_monitor:
                    continue
                text = _win32_get_clipboard_text().strip()
                if not text or text in self._clipboard_seen:
                    continue
                if _is_downloadable_clipboard_url(text):
                    self._clipboard_seen.add(text)
                    self.bridge.broadcast_event("clipboard_url_detected", {"url": text})

        threading.Thread(target=_loop, name="NovaIDM-Clipboard", daemon=True).start()

    def shutdown(self) -> None:
        with self._shutdown_lock:
            if self._shutdown_done:
                return
            self._shutdown_done = True
            self._quitting = True
            self._stop_event.set()
        if self._tray is not None:
            try:
                self._tray.stop()
            except Exception:
                pass
            self._tray = None
        try:
            self.bridge.stop()
        finally:
            self.engine.shutdown()

    def run(self, on_bridge_ready: Optional[Callable[[], None]] = None) -> int:
        import webview

        # Attach callbacks to bridge before starting it
        self.bridge.on_browser_download_request = self._on_browser_download_request
        self.bridge.on_show_request = self.show_window
        self.bridge.on_shutdown_request = self.quit
        self.bridge.start()

        # Wait briefly for FastAPI bridge to bind before opening WebView2
        deadline = time.monotonic() + 5.0
        while not self.bridge.is_running and not self.bridge.last_error and time.monotonic() < deadline:
            time.sleep(0.05)
        if on_bridge_ready is not None:
            on_bridge_ready()

        cfg = self.config_manager.config
        url = f"http://{cfg.bridge_host}:{cfg.bridge_port}/"
        icon_file = self.app_root / "assets" / "icon.ico"
        use_mica_transparent = _windows_build_number() >= 22000

        self.window = webview.create_window(
            title="NovaIDM",
            url=url,
            js_api=self._api,
            width=1260,
            height=780,
            min_size=(940, 600),
            frameless=True,
            easy_drag=False,
            transparent=use_mica_transparent,
            background_color="#16161a" if cfg.theme == "dark" else "#f4f4f6",
        )
        self.window.events.closing += self._on_window_closing
        self.window.events.closed += self._on_window_closed
        self.window.events.shown += self._on_window_shown
        self.window.events.loaded += self._on_window_shown

        self._start_tray()
        self._start_clipboard_watcher()

        storage_dir = str(get_app_data_dir() / "webview2")
        Path(storage_dir).mkdir(parents=True, exist_ok=True)
        start_kwargs: dict[str, Any] = {
            "gui": "edgechromium" if sys.platform == "win32" else None,
            "storage_path": storage_dir,
            "private_mode": False,
        }
        if icon_file.is_file():
            start_kwargs["icon"] = str(icon_file)

        try:
            webview.start(**start_kwargs)
        finally:
            self.shutdown()
        return 0
