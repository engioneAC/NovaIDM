"""Chrome and Edge native messaging transport and daemon discovery."""

from __future__ import annotations

import json
import os
import struct
import subprocess
import sys
import time
from ipaddress import ip_address
from typing import BinaryIO

import httpx

from core.config import ConfigManager, get_app_data_dir
from core.windows_integration import app_command

MAX_MESSAGE = 1024 * 1024


def read_message(stream: BinaryIO) -> dict | None:
    header = stream.read(4)
    if not header:
        return None
    if len(header) != 4:
        raise ValueError("Incomplete message length")
    length, = struct.unpack("<I", header)
    if not 0 < length <= MAX_MESSAGE:
        raise ValueError("Invalid message length")
    payload = stream.read(length)
    if len(payload) != length:
        raise ValueError("Incomplete message")
    message = json.loads(payload.decode("utf-8"))
    if not isinstance(message, dict):
        raise ValueError("Expected a JSON object")
    return message


def write_message(stream: BinaryIO, message: dict) -> None:
    payload = json.dumps(message, ensure_ascii=False).encode("utf-8")
    stream.write(struct.pack("<I", len(payload)) + payload)
    stream.flush()


def bridge_url(host: str, port: int) -> str:
    if type(port) is not int or not 1 <= port <= 65535:
        raise ValueError("Invalid bridge port")
    if host.lower() == "localhost":
        return f"http://localhost:{port}"
    address = ip_address(host)
    if not address.is_loopback:
        raise ValueError("Desktop bridge must use a loopback address")
    url_host = f"[{address}]" if address.version == 6 else str(address)
    return f"http://{url_host}:{port}"


def find_bridge(client: httpx.Client, config) -> tuple[str, dict] | None:
    """Require the configured token, even when a process answers on the right port."""
    candidates = [(config.bridge_host, config.bridge_port, None)]
    # A configured port change takes effect when the running daemon restarts.
    try:
        active = json.loads((get_app_data_dir() / "daemon.json").read_text(encoding="utf-8"))
        candidates.insert(0, (active["host"], active["port"], active["pid"]))
    except (OSError, ValueError, KeyError, TypeError):
        pass
    for host, port, pid in candidates:
        try:
            url = bridge_url(host, port)
            result = client.get(f"{url}/api/ping", headers={"X-NovaIDM-Token": config.bridge_token})
            result.raise_for_status()
            identity = result.json()
            if (isinstance(identity, dict) and identity.get("app") == "NovaIDM"
                    and identity.get("status") == "ok" and (pid is None or identity.get("pid") == pid)):
                return url, identity
        except (httpx.HTTPError, ValueError, AttributeError, TypeError):
            continue
    return None


def launch_daemon() -> None:
    kwargs = {"start_new_session": True}
    if sys.platform == "win32":
        # DETACHED_PROCESS takes precedence over CREATE_NO_WINDOW on Windows.
        kwargs = {"creationflags": 0x00000008 | subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW}
    subprocess.Popen(
        app_command("--minimized"), stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL, close_fds=True, **kwargs,
    )


def handle_message(message: dict) -> dict:
    action = message.get("action", "ping")
    if action not in ("ping", "get_config", "ensure_running", "launch", "show_main"):
        return {"ok": False, "error": "Unknown native messaging action"}
    config = ConfigManager().config
    server_url = bridge_url(config.bridge_host, config.bridge_port)
    launched = False
    with httpx.Client(timeout=0.35, trust_env=False) as client:
        result = find_bridge(client, config)
        if not result and action in ("ensure_running", "launch", "show_main"):
            launch_daemon()
            launched = True
            deadline = time.monotonic() + 8
            while time.monotonic() < deadline:
                result = find_bridge(client, config)
                if result:
                    break
                time.sleep(0.12)
            if not result:
                return {"ok": False, "error": "NovaIDM did not start within 8 seconds"}
        identity = {}
        if result:
            server_url, identity = result
        if action == "show_main":
            client.post(
                f"{server_url}/api/system/show", headers={"X-NovaIDM-Token": config.bridge_token},
                timeout=2,
            ).raise_for_status()
    return {
        "ok": True, "launched": launched, "running": bool(result), "pid": identity.get("pid"),
        "serverUrl": server_url, "token": config.bridge_token, "port": int(server_url.rsplit(":", 1)[1]),
    }


def _binary_stream(stream, *, writing: bool) -> BinaryIO:
    if sys.platform != "win32":
        return stream.buffer
    import msvcrt

    if stream is None:
        # PyInstaller's windowed bootloader leaves Python's stdio unset.
        import ctypes
        from ctypes import wintypes

        get_handle = ctypes.windll.kernel32.GetStdHandle
        get_handle.argtypes = [wintypes.DWORD]
        get_handle.restype = wintypes.HANDLE
        handle = get_handle(-11 if writing else -10)
        if handle in (None, ctypes.c_void_p(-1).value):
            raise OSError("Native messaging pipe is unavailable")
        fd = msvcrt.open_osfhandle(handle, os.O_BINARY | (os.O_WRONLY if writing else os.O_RDONLY))
        msvcrt.setmode(fd, os.O_BINARY)
        return os.fdopen(fd, "wb" if writing else "rb")
    msvcrt.setmode(stream.fileno(), os.O_BINARY)
    return stream.buffer


def main() -> int:
    try:
        source = _binary_stream(sys.stdin, writing=False)
        sink = _binary_stream(sys.stdout, writing=True)
        while True:
            try:
                message = read_message(source)
            except ValueError:
                write_message(sink, {"ok": False, "error": "Invalid native messaging frame"})
                return 1
            if message is None:
                return 0
            try:
                reply = handle_message(message)
            except (OSError, httpx.HTTPError, ValueError):
                reply = {"ok": False, "error": "Could not connect to the NovaIDM desktop bridge"}
            write_message(sink, reply)
    except OSError:
        return 1
