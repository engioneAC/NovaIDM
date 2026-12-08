"""Current-user Windows startup and browser host registration."""

from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path

from .config import get_app_data_dir

if sys.platform == "win32":
    import winreg
else:
    winreg = None

FIXED_EXTENSION_ID = "oljkedgpojklomcoikkhmpdpknnggacn"
HOST_NAME = "com.novaidm.host"
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
BROWSER_KEYS = {
    "chrome": rf"Software\Google\Chrome\NativeMessagingHosts\{HOST_NAME}",
    "edge": rf"Software\Microsoft\Edge\NativeMessagingHosts\{HOST_NAME}",
}
SOURCE_ENTRY = Path(__file__).resolve().parents[1] / "run.py"


def app_command(*args: str) -> list[str]:
    if getattr(sys, "frozen", False):
        return [sys.executable, *args]
    return [sys.executable, str(SOURCE_ENTRY), *args]


def autostart_command() -> str:
    if getattr(sys, "frozen", False):
        return f'"{sys.executable}" --minimized'
    pythonw = Path(sys.executable).with_name("pythonw.exe")
    return f'"{pythonw}" "{SOURCE_ENTRY}" --minimized'


def _read_value(path: str, name: str) -> str | None:
    if winreg is None:
        return None
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, path) as key:
            return winreg.QueryValueEx(key, name)[0]
    except OSError:
        return None


def get_autostart_status() -> bool:
    value = _read_value(RUN_KEY, "NovaIDM")
    return isinstance(value, str) and value.casefold() == autostart_command().casefold()


def set_autostart(enabled: bool) -> bool:
    if winreg is None:
        return False
    if enabled:
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as key:
            winreg.SetValueEx(key, "NovaIDM", 0, winreg.REG_SZ, autostart_command())
    else:
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as key:
                winreg.DeleteValue(key, "NovaIDM")
        except FileNotFoundError:
            pass
    return get_autostart_status()


def normalize_extension_ids(values: list[str]) -> list[str]:
    if not isinstance(values, list) or any(
        not isinstance(value, str) or not re.fullmatch(r"[a-p]{32}", value.strip().lower())
        for value in values
    ):
        raise ValueError("扩展 ID 必须由 32 个 a–p 字母组成。")
    return list(dict.fromkeys(value.strip().lower() for value in values))


def _host_paths() -> tuple[Path, Path]:
    directory = get_app_data_dir()
    target = Path(sys.executable).resolve() if getattr(sys, "frozen", False) else directory / "novaidm_native_host.cmd"
    return directory / f"{HOST_NAME}.json", target


def native_manifest(host_path: Path, extra_extension_ids: list[str] | None = None) -> dict:
    extension_ids = dict.fromkeys([FIXED_EXTENSION_ID, *normalize_extension_ids(extra_extension_ids or [])])
    return {
        "name": HOST_NAME,
        "description": "NovaIDM desktop bridge",
        "path": str(host_path),
        "type": "stdio",
        "allowed_origins": [f"chrome-extension://{extension_id}/" for extension_id in extension_ids],
    }


def register_native_messaging(extra_extension_ids: list[str] | None = None) -> dict:
    if winreg is None:
        return get_native_messaging_status()
    manifest, target = _host_paths()
    data = native_manifest(target, extra_extension_ids)
    if not getattr(sys, "frozen", False):
        python = Path(sys.executable).with_name("python.exe")
        quoted = [str(path).replace("%", "%%") for path in (python, SOURCE_ENTRY)]
        target.write_text(
            f'@echo off\nsetlocal DisableDelayedExpansion\n"{quoted[0]}" "{quoted[1]}" --native-host %*\n',
            encoding="mbcs",
        )
    temporary = manifest.with_suffix(".tmp")
    temporary.write_text(json.dumps(data, indent=2), encoding="utf-8")
    temporary.replace(manifest)
    for key_path in BROWSER_KEYS.values():
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, key_path) as key:
            winreg.SetValueEx(key, "", 0, winreg.REG_SZ, str(manifest))
    return get_native_messaging_status()


def unregister_native_messaging() -> dict:
    if winreg is not None:
        for key_path in BROWSER_KEYS.values():
            try:
                winreg.DeleteKey(winreg.HKEY_CURRENT_USER, key_path)
            except FileNotFoundError:
                pass
    return get_native_messaging_status()


def get_native_messaging_status() -> dict:
    manifest, target = _host_paths()
    try:
        data = json.loads(manifest.read_text(encoding="utf-8"))
        valid = target.is_file() and str(data["path"]).casefold() == str(target).casefold()
        valid = valid and f"chrome-extension://{FIXED_EXTENSION_ID}/" in data["allowed_origins"]
    except (OSError, ValueError, KeyError, TypeError):
        valid = False
    browsers = {
        browser: bool(valid and os.path.normcase(_read_value(path, "") or "") == os.path.normcase(str(manifest)))
        for browser, path in BROWSER_KEYS.items()
    }
    return {
        "registered": any(browsers.values()), **browsers, "supported": winreg is not None,
        "host_name": HOST_NAME, "extension_id": FIXED_EXTENSION_ID,
        "manifest_path": str(manifest), "host_path": str(target),
    }
