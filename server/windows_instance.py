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


def _bring_hwnd_to_front(hwnd: int) -> None:
    if sys.platform != "win32" or not hwnd:
        return
    try:
        user32 = ctypes.windll.user32
        kernel32 = ctypes.windll.kernel32
        user32.GetForegroundWindow.restype = wintypes.HWND
        user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
        user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
        user32.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int,
                                        ctypes.c_int, ctypes.c_int, wintypes.UINT]
        for method in (user32.IsIconic, user32.BringWindowToTop, user32.SetForegroundWindow, user32.SetActiveWindow):
            method.argtypes = [wintypes.HWND]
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
    user32.GetClipboardData.restype = wintypes.HANDLE
    user32.SetClipboardData.argtypes = [wintypes.UINT, wintypes.HANDLE]
    user32.SetClipboardData.restype = wintypes.HANDLE
    kernel32.GlobalLock.argtypes = [wintypes.HGLOBAL]
    kernel32.GlobalUnlock.argtypes = [wintypes.HGLOBAL]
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
    user32.GetClipboardData.restype = wintypes.HANDLE
    user32.SetClipboardData.argtypes = [wintypes.UINT, wintypes.HANDLE]
    user32.SetClipboardData.restype = wintypes.HANDLE
    kernel32.GlobalLock.argtypes = [wintypes.HGLOBAL]
    kernel32.GlobalUnlock.argtypes = [wintypes.HGLOBAL]
    if not user32.OpenClipboard(None):
        return False
    try:
        user32.EmptyClipboard()
        kernel32.GlobalAlloc.argtypes = [wintypes.UINT, ctypes.c_size_t]
        kernel32.GlobalAlloc.restype = wintypes.HGLOBAL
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


def process_window(pid: int) -> int:
    """Find a visible top-level window owned by the given child process."""
    if sys.platform != "win32":
        return 0
    user32 = ctypes.windll.user32
    window = 0
    callback_type = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    user32.IsWindowVisible.argtypes = [wintypes.HWND]

    @callback_type
    def find(hwnd, _):
        nonlocal window
        owner = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(owner))
        if owner.value == pid and user32.IsWindowVisible(hwnd):
            window = hwnd
            return False
        return True

    user32.EnumWindows(find, 0)
    return window


def close_window(hwnd: int) -> None:
    if sys.platform == "win32" and hwnd:
        post = ctypes.windll.user32.PostMessageW
        post.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
        post(hwnd, 0x0010, 0, 0)  # WM_CLOSE
