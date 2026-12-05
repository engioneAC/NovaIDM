"""Graceful Windows shutdown for NovaIDM versions without a shutdown endpoint."""

from __future__ import annotations

import ctypes
import json
import os
import subprocess
import sys
from ctypes import wintypes
from ipaddress import ip_address
from pathlib import Path


class _RestartManagerProcess(ctypes.Structure):
    _fields_ = [("pid", wintypes.DWORD), ("started", wintypes.FILETIME)]


def close_legacy_instance(address: str, port: int, reported_pid: int | None,
                          app_root: Path) -> bool:
    address = ip_address(address)
    if not address.is_loopback:
        return False

    # Collect the image, command line and creation time for the exact listener.
    # Restart Manager uses the creation time as well as the PID to identify it.
    script = f"""
        [Console]::OutputEncoding = [System.Text.Encoding]::UTF8
        $owner = @(Get-NetTCPConnection -State Listen -LocalAddress '{address}' -LocalPort {int(port)} -ErrorAction SilentlyContinue)
        if ($owner.Count -ne 1) {{ exit 1 }}
        $ownerId = $owner[0].OwningProcess
        $process = Get-Process -Id $ownerId -ErrorAction Stop
        $started = $process.StartTime.ToFileTimeUtc()
        $identity = Get-CimInstance Win32_Process -Filter "ProcessId = $ownerId" -ErrorAction Stop
        if ($identity.CreationDate.ToFileTimeUtc() -ne ($started - ($started % 10))) {{ exit 1 }}
        @{{ pid = $ownerId; image = $identity.ExecutablePath; command = $identity.CommandLine
            started = [string]$started }} | ConvertTo-Json -Compress
    """
    try:
        result = subprocess.run(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", script],
            capture_output=True, encoding="utf-8-sig", errors="replace", timeout=5,
            creationflags=subprocess.CREATE_NO_WINDOW, check=True,
        )
        identity = json.loads(result.stdout)
        pid = int(identity["pid"])
        if pid == os.getpid() or (reported_pid is not None and reported_pid != pid):
            return False
        if not _is_novaidm(identity["image"], identity["command"], app_root):
            return False
        return _shutdown_process(pid, int(identity["started"]))
    except (OSError, subprocess.SubprocessError, ValueError, KeyError, TypeError):
        return False


def _is_novaidm(image: str | None, command: str | None, app_root: Path) -> bool:
    if not image:
        return False
    path = Path(image).resolve()
    if path.name.lower() == "novaidm.exe":
        expected = app_root / "dist" / "NovaIDM" / "NovaIDM.exe"
        return path == expected.resolve() or (
            getattr(sys, "frozen", False) and path == Path(sys.executable).resolve()
        )
    if path.name.lower() not in {"python.exe", "pythonw.exe"} or not command:
        return False
    from ctypes import windll

    argc = ctypes.c_int()
    split = windll.shell32.CommandLineToArgvW
    split.argtypes = [wintypes.LPCWSTR, ctypes.POINTER(ctypes.c_int)]
    split.restype = ctypes.POINTER(wintypes.LPWSTR)
    argv = split(command, ctypes.byref(argc))
    if not argv:
        return False
    try:
        return argc.value >= 2 and Path(argv[1]).is_absolute() and (
            Path(argv[1]).resolve() == (app_root / "run.py").resolve()
        )
    finally:
        windll.kernel32.LocalFree(ctypes.cast(argv, ctypes.c_void_p))


def _shutdown_process(pid: int, started: int) -> bool:
    from ctypes import windll

    restart = windll.Rstrtmgr
    session = wintypes.DWORD()
    session_key = ctypes.create_unicode_buffer(33)
    if restart.RmStartSession(ctypes.byref(session), 0, session_key):
        return False
    try:
        owner = _RestartManagerProcess(
            pid, wintypes.FILETIME(started & 0xFFFFFFFF, started >> 32),
        )
        if restart.RmRegisterResources(session, 0, None, 1, ctypes.byref(owner), 0, None):
            return False
        return restart.RmShutdown(session, 0, None) == 0
    finally:
        restart.RmEndSession(session)
