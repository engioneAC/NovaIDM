"""On-demand Windows Mica windows for the NovaIDM desktop daemon."""

from __future__ import annotations

import ctypes
import logging
import os
import subprocess
import sys
from ctypes import wintypes
from pathlib import Path
from typing import Any, Callable, Optional
from urllib.parse import urlencode

from core.config import get_app_data_dir
from server.windows_instance import (
    _bring_hwnd_to_front,
    _win32_get_clipboard_text,
    _win32_set_clipboard_text,
    process_window,
)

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
    """Owns one frameless WebView2 window and its native API."""

    def __init__(self, app_root: Path, base_url: str, config) -> None:
        self.app_root = app_root
        self.base_url = base_url
        self.config = config
        self.window = None
        self.mica_enabled = False
        self._maximized = False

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
                return process_window(os.getpid())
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
        import httpx

        with httpx.Client(timeout=2, trust_env=False) as client:
            client.post(
                f"{self.base_url}/api/system/show",
                headers={"X-NovaIDM-Token": self.config.bridge_token},
            ).raise_for_status()

    def request_close(self) -> None:
        if self.window is not None:
            self.window.destroy()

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

    def run(self, popup_id: str | None = None, *, add_download: bool = False) -> int:
        import webview

        query = {"mode": "popup", "popupId": popup_id} if popup_id else {}
        if add_download:
            query["addDownload"] = "1"
        api = PopupApi(self) if popup_id else DesktopApi(self)
        dark = self.config.theme == "dark"
        self.window = webview.create_window(
            title="???? ? NovaIDM" if popup_id else "NovaIDM",
            url=f"{self.base_url}/?{urlencode(query)}" if query else f"{self.base_url}/",
            js_api=api,
            width=540 if popup_id else 1260,
            height=540 if popup_id else 780,
            min_size=(420, 190) if popup_id else (940, 600),
            frameless=True,
            easy_drag=False,
            transparent=_windows_build_number() >= 22000,
            background_color="#16161a" if dark else "#f4f4f6",
        )
        if isinstance(api, PopupApi):
            api._window = self.window

        def shown() -> None:
            self.apply_theme(dark)
            _bring_hwnd_to_front(self._get_hwnd())

        self.window.events.shown += shown

        # Private popup windows get a temporary profile per process.
        storage_dir = None if popup_id else str(get_app_data_dir() / "webview2")
        icon_file = self.app_root / "assets" / "icon.ico"
        webview.start(
            gui="edgechromium" if sys.platform == "win32" else None,
            storage_path=storage_dir,
            private_mode=bool(popup_id),
            **({"icon": str(icon_file)} if icon_file.is_file() else {}),
        )
        return 0
