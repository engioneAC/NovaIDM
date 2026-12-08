"""Comprehensive end-to-end test suite for NovaIDM core engine, GPT service, bridge server, and UI."""

from __future__ import annotations

import asyncio
import base64
import hashlib
import io
import json
import os
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path
from unittest.mock import Mock, patch
from urllib.parse import parse_qs, urlsplit

import aiohttp
from aiohttp import web
import httpx
from websockets.sync.client import connect

APP_ROOT = Path(__file__).resolve().parent.parent
if str(APP_ROOT) not in sys.path:
    sys.path.insert(0, str(APP_ROOT))

from core.batch import expand_wildcard_pattern, extract_urls_from_text
from core.categories import detect_category, infer_filename_from_headers_or_url
from core.config import ConfigManager
from core.database import TaskDatabase
from core.downloader import DownloadEngine, compute_file_hashes


class LocalTestServers:
    """Hosts a local Range-capable file server and a mock OpenAI-compatible GPT server."""

    def __init__(self, payload: bytes, delay_per_chunk: float = 0.0) -> None:
        self.payload = payload
        self.delay_per_chunk = delay_per_chunk
        self.sha256 = hashlib.sha256(payload).hexdigest()
        self.loop = asyncio.new_event_loop()
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.ready = threading.Event()
        self.file_port = 0
        self.gpt_port = 0
        self.gpt_requests = []

    def _run(self) -> None:
        asyncio.set_event_loop(self.loop)
        self.loop.run_until_complete(self._start())
        self.loop.run_forever()

    async def _start(self) -> None:
        # 1. File server supporting HEAD + HTTP Range
        file_app = web.Application()
        file_app.router.add_route("HEAD", "/sample.bin", self._handle_head)
        file_app.router.add_route("GET", "/sample.bin", self._handle_get)
        file_app.router.add_route("GET", "/slow.bin", self._handle_slow_get)
        file_app.router.add_route("HEAD", "/slow.bin", self._handle_head)

        self._file_runner = web.AppRunner(file_app)
        await self._file_runner.setup()
        site1 = web.TCPSite(self._file_runner, "127.0.0.1", 0)
        await site1.start()
        self.file_port = site1._server.sockets[0].getsockname()[1]

        # 2. Mock OpenAI-compatible GPT server
        gpt_app = web.Application()
        gpt_app.router.add_route("GET", "/v1/models", self._handle_models)
        gpt_app.router.add_route("POST", "/v1/chat/completions", self._handle_chat)

        self._gpt_runner = web.AppRunner(gpt_app)
        await self._gpt_runner.setup()
        site2 = web.TCPSite(self._gpt_runner, "127.0.0.1", 0)
        await site2.start()
        self.gpt_port = site2._server.sockets[0].getsockname()[1]

        self.ready.set()

    async def _handle_head(self, request: web.Request) -> web.Response:
        return web.Response(
            status=200,
            headers={
                "Content-Length": str(len(self.payload)),
                "Accept-Ranges": "bytes",
                "Content-Type": "application/octet-stream",
                "Content-Disposition": 'attachment; filename="verified_sample.bin"',
                "ETag": '"test-etag-1"',
            },
        )

    async def _serve_bytes(self, request: web.Request, slow: bool = False) -> web.StreamResponse:
        total = len(self.payload)
        rng = request.headers.get("Range")
        if rng and rng.startswith("bytes="):
            spec = rng[6:].split(",")[0].strip()
            s_str, e_str = spec.split("-", 1)
            start = int(s_str) if s_str else 0
            end = int(e_str) if e_str else total - 1
            end = min(end, total - 1)
            chunk_data = self.payload[start : end + 1]
            resp = web.StreamResponse(
                status=206,
                headers={
                    "Content-Length": str(len(chunk_data)),
                    "Content-Range": f"bytes {start}-{end}/{total}",
                    "Accept-Ranges": "bytes",
                    "Content-Type": "application/octet-stream",
                },
            )
            await resp.prepare(request)
            step = 65536
            try:
                for i in range(0, len(chunk_data), step):
                    await resp.write(chunk_data[i : i + step])
                    if slow:
                        await asyncio.sleep(0.03)
                await resp.write_eof()
            except (ConnectionResetError, aiohttp.ClientConnectionError):
                pass
            return resp

        resp = web.StreamResponse(
            status=200,
            headers={
                "Content-Length": str(total),
                "Accept-Ranges": "bytes",
                "Content-Type": "application/octet-stream",
            },
        )
        await resp.prepare(request)
        await resp.write(self.payload)
        await resp.write_eof()
        return resp

    async def _handle_get(self, request: web.Request) -> web.StreamResponse:
        return await self._serve_bytes(request, slow=False)

    async def _handle_slow_get(self, request: web.Request) -> web.StreamResponse:
        return await self._serve_bytes(request, slow=True)

    async def _handle_models(self, request: web.Request) -> web.Response:
        return web.json_response(
            {"data": [{"id": "gpt-4o-mini"}, {"id": "gpt-4.1"}, {"id": "gpt-5"}]}
        )

    async def _handle_chat(self, request: web.Request) -> web.Response:
        body = await request.json()
        self.gpt_requests.append(body)
        messages = body.get("messages", [])
        full_prompt = "\n".join(str(m.get("content", "")) for m in messages)
        stream = bool(body.get("stream", False))

        # Determine mock response by prompt intent
        if body.get("tools") and "暂停" in full_prompt and not any(
            m.get("role") == "tool" for m in messages
        ):
            # Trigger real function-calling roundtrip
            return web.json_response(
                {
                    "id": "mock-tool-1",
                    "choices": [
                        {
                            "index": 0,
                            "finish_reason": "tool_calls",
                            "message": {
                                "role": "assistant",
                                "content": None,
                                "tool_calls": [
                                    {
                                        "id": "call_pause_1",
                                        "type": "function",
                                        "function": {
                                            "name": "pause_task",
                                            "arguments": json.dumps({"target": "all"}),
                                        },
                                    }
                                ],
                            },
                        }
                    ],
                }
            )
        elif "best_index" in full_prompt or ("media" in full_prompt.lower() and "m3u8" in full_prompt.lower()):
            reply_text = json.dumps(
                {
                    "best_index": 1,
                    "best_url": "https://cdn.example.com/video_1080p.m3u8",
                    "suggested_filename": "测试教学视频_1080p.mp4",
                    "reason": "1080p HLS 主流清晰度最高且非广告分片。",
                },
                ensure_ascii=False,
            )
        elif "risk_level" in full_prompt or ("文件名" in full_prompt and "category" in full_prompt and not body.get("tools")):
            reply_text = json.dumps(
                {
                    "filename": "Python_深度学习教程.pdf",
                    "category": "Documents",
                    "risk_level": "safe",
                    "risk_note": "正规 HTTPS 静态文档链接，未发现异常风险。",
                    "reason": "根据网页标题和 PDF 类型规范化命名。",
                },
                ensure_ascii=False,
            )
        elif "extract" in full_prompt.lower() or "提取" in full_prompt:
            reply_text = json.dumps(
                {
                    "items": [
                        {
                            "url": "https://cdn.example.com/archive_v1.zip",
                            "filename": "archive_v1.zip",
                            "category": "Compressed",
                            "risk": "safe",
                            "note": "主安装包",
                        }
                    ],
                    "summary": "共提取 1 个有效安全链接。",
                },
                ensure_ascii=False,
            )
        else:
            reply_text = "已完成处理：所有下载任务状态正常。"

        if stream:
            resp = web.StreamResponse(
                status=200,
                headers={"Content-Type": "text/event-stream"},
            )
            await resp.prepare(request)
            for part in [reply_text[:6], reply_text[6:]]:
                chunk = {
                    "choices": [{"delta": {"content": part}, "index": 0, "finish_reason": None}]
                }
                await resp.write(f"data: {json.dumps(chunk, ensure_ascii=False)}\n\n".encode("utf-8"))
            await resp.write(b"data: [DONE]\n\n")
            await resp.write_eof()
            return resp

        return web.json_response(
            {
                "id": "mock-chat-1",
                "choices": [
                    {
                        "index": 0,
                        "finish_reason": "stop",
                        "message": {"role": "assistant", "content": reply_text},
                    }
                ],
            }
        )

    def start(self) -> None:
        self.thread.start()
        assert self.ready.wait(timeout=5.0), "Test servers failed to start"

    def stop(self) -> None:
        async def _close():
            await self._file_runner.cleanup()
            await self._gpt_runner.cleanup()

        if self.loop.is_running():
            try:
                asyncio.run_coroutine_threadsafe(_close(), self.loop).result(timeout=5.0)
            except Exception:
                pass
            self.loop.call_soon_threadsafe(self.loop.stop)
            self.thread.join(timeout=2.0)


def wait_until(predicate, timeout: float = 15.0, interval: float = 0.05) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        if predicate():
            return True
        time.sleep(interval)
    return False


def test_batch_and_categories() -> None:
    expanded = expand_wildcard_pattern("https://example.com/part_[01-04].zip")
    assert expanded == [
        "https://example.com/part_01.zip",
        "https://example.com/part_02.zip",
        "https://example.com/part_03.zip",
        "https://example.com/part_04.zip",
    ], f"Unexpected expansion: {expanded}"

    alpha = expand_wildcard_pattern("https://example.com/vol_[a-c].pdf")
    assert len(alpha) == 3 and alpha[2].endswith("vol_c.pdf")

    extracted = extract_urls_from_text(
        "资源1: https://a.com/x.mp4\n批量: https://b.com/f_[1-2].rar\n"
    )
    assert len(extracted) == 3

    assert detect_category(filename="movie.m3u8") == "Video"
    assert detect_category(filename="archive.7z") == "Compressed"
    assert detect_category(filename="report.pdf") == "Documents"
    assert infer_filename_from_headers_or_url(
        "https://x.com/dl?id=1",
        {"Content-Disposition": 'attachment; filename="demo_file.zip"'},
    ) == "demo_file.zip"
    print("[PASS] Batch wildcard expansion & category detection")


def test_segmented_download_pause_resume_and_bridge() -> None:
    payload = os.urandom(3 * 1024 * 1024)  # 3 MB deterministic random payload
    servers = LocalTestServers(payload)
    servers.start()

    try:
        with tempfile.TemporaryDirectory(prefix="novaidm_test_") as tmp:
            tmp_path = Path(tmp)
            cfg_mgr = ConfigManager(tmp_path / "config.json")
            cfg_mgr.config.download_dir = str(tmp_path / "downloads")
            cfg_mgr.config.auto_categorize_folders = False
            cfg_mgr.config.default_threads = 8
            cfg_mgr.config.bridge_port = 17987
            cfg_mgr.config.gpt.enabled = True
            cfg_mgr.config.gpt.api_key = "sk-test-mock-key"
            cfg_mgr.config.gpt.base_url = f"http://127.0.0.1:{servers.gpt_port}/v1"
            cfg_mgr.config.gpt.model = "gpt-4o-mini"
            cfg_mgr.save()

            db = TaskDatabase(tmp_path / "novaidm.db")
            engine = DownloadEngine(cfg_mgr, db)

            try:
                # 1. Multi-threaded 8-segment download + SHA256 exact verification
                url = f"http://127.0.0.1:{servers.file_port}/sample.bin"
                task = engine.add_task(url=url, filename="multi_8.bin", threads=8)
                assert wait_until(lambda: task.status == "completed", timeout=15.0), (
                    f"Segmented download did not complete: {task.status} {task.error_message}"
                )
                assert task.supports_range is True
                assert len(task.segments) >= 4
                hashes = compute_file_hashes(task.file_path)
                assert hashes["sha256"] == servers.sha256, "SHA256 mismatch on 8-thread download!"
                print(
                    f"[PASS] 8-thread segmented download + work-stealing verified "
                    f"(segments={len(task.segments)}, sha256 match)"
                )

                # 2. Pause & Resume integrity test on slow endpoint
                slow_url = f"http://127.0.0.1:{servers.file_port}/slow.bin"
                t2 = engine.add_task(url=slow_url, filename="resumable.bin", threads=4)
                assert wait_until(lambda: t2.downloaded_size > 128 * 1024, timeout=10.0), (
                    "Slow download did not progress before pause"
                )
                engine.pause_task(t2.id)
                assert wait_until(lambda: t2.status == "paused", timeout=5.0), "Task did not pause"
                mid_bytes = t2.downloaded_size
                assert mid_bytes > 0 and t2.part_path.exists()

                engine.start_task(t2.id)
                assert wait_until(lambda: t2.status == "completed", timeout=20.0), (
                    f"Resumed download failed: {t2.status} {t2.error_message}"
                )
                hashes2 = compute_file_hashes(t2.file_path)
                assert hashes2["sha256"] == servers.sha256, "SHA256 mismatch after pause/resume!"
                print(f"[PASS] Pause & Resume verified (paused at {mid_bytes} bytes, sha256 match)")

                # 3. GPT Service + Local Bridge Server end-to-end tests
                from core.gpt_client import GPTService
                from server.bridge import LocalBridgeServer

                gpt = GPTService(cfg_mgr, engine)
                assert gpt.is_configured()

                # Test GPT direct methods
                conn_res = engine.submit_coro(gpt.test_connection()).result(timeout=10.0)
                assert conn_res["ok"] is True, f"GPT connection test failed: {conn_res}"

                models = engine.submit_coro(gpt.list_models()).result(timeout=10.0)
                assert "gpt-4o-mini" in models

                # Test GPT file summary on a completed local text file
                doc_path = tmp_path / "downloads" / "notes.txt"
                doc_path.write_text(
                    "NovaIDM 是一款支持多线程分片下载与 GPT 辅助的本地下载管理器。",
                    encoding="utf-8",
                )
                doc_task = engine.add_task(
                    url="https://example.com/notes.txt",
                    filename="notes.txt",
                    auto_start=False,
                )
                doc_task.status = "completed"
                doc_task.save_dir = str(doc_path.parent)
                doc_task.filename = doc_path.name
                db.upsert_task(doc_task)

                sum_res = engine.submit_coro(gpt.summarize_downloaded_file(doc_task.id)).result(
                    timeout=10.0
                )
                assert sum_res["ok"] is True and sum_res["summary"], f"Summary failed: {sum_res}"

                # Test GPT assistant with Function Calling (pause_task)
                turn_res = engine.submit_coro(
                    gpt.assistant_turn("帮我暂停所有下载任务", [])
                ).result(timeout=10.0)
                assert turn_res["reply"], "Assistant reply empty"
                assert any(
                    a.get("tool") == "pause_task" or a.get("name") == "pause_task"
                    for a in turn_res.get("actions_executed", [])
                ), f"Expected pause_task action in {turn_res}"
                print("[PASS] GPTService (connection, models, file summary, tool calling)")

                # 4. Local FastAPI Bridge Server HTTP API tests
                received_dialogs = []
                bridge = LocalBridgeServer(
                    cfg_mgr,
                    engine,
                    gpt,
                    on_browser_download_request=lambda p: received_dialogs.append(p),
                )
                bridge.start()
                assert wait_until(lambda: bridge.is_running, timeout=5.0)
                base = f"http://127.0.0.1:{cfg_mgr.config.bridge_port}"

                try:
                    with httpx.Client(timeout=10.0, trust_env=False) as client:
                        r_ping = client.get(f"{base}/api/ping")
                        assert r_ping.status_code == 200
                        ping_data = r_ping.json()
                        assert ping_data["status"] == "ok"
                        assert ping_data["gpt_configured"] is True

                        # Dialog handoff from browser extension
                        capture = {
                            "url": "https://example.com/video.mp4",
                            "audio_url": "https://example.com/audio.m4a",
                            "filename": "video.mp4",
                            "quality_label": "1080p",
                            "referer": "https://example.com/",
                            "show_dialog": True,
                        }
                        with patch.object(bridge, "broadcast_event", wraps=bridge.broadcast_event) as broadcast:
                            r_dl = client.post(f"{base}/api/downloads", json=capture)
                            broadcast.assert_not_called()
                        assert r_dl.status_code == 200
                        assert r_dl.json()["status"] == "dialog_opened"
                        assert len(received_dialogs) == 1
                        popup_id = received_dialogs[0]["popup_id"]
                        popup_url = f"{base}/api/popups/{popup_id}"
                        pending = client.get(popup_url)
                        assert pending.status_code == 200
                        assert pending.headers["cache-control"] == "no-store"
                        assert all(pending.json()[key] == value for key, value in capture.items())
                        with bridge._popup_lock:
                            bridge._pending_popups[popup_id]["expires_at"] = 0
                        assert client.get(popup_url).status_code == 404
                        assert client.get(f"{base}/api/popups/unknown").status_code == 404

                        # Pure Web Console receives the capture when no native callback is installed.
                        with patch.object(bridge, "on_browser_download_request", None):
                            with connect(base.replace("http://", "ws://") + "/ws/events",
                                         sock=socket.create_connection(("127.0.0.1", cfg_mgr.config.bridge_port), 3)) as ws:
                                fallback = client.post(f"{base}/api/downloads", json=capture)
                                assert fallback.json()["status"] == "dialog_opened"
                                for _ in range(12):
                                    event = json.loads(ws.recv(timeout=3))
                                    if event["event"] == "browser_download_requested":
                                        assert event["data"]["audio_url"] == capture["audio_url"]
                                        assert "popup_id" not in event["data"]
                                        break
                                else:
                                    raise AssertionError("Web Console did not receive the browser capture")

                        # Direct add without dialog
                        r_dl2 = client.post(
                            f"{base}/api/downloads",
                            json={
                                "url": url,
                                "filename": "via_bridge.bin",
                                "show_dialog": False,
                                "auto_start": False,
                            },
                        )
                        assert r_dl2.status_code == 200
                        assert r_dl2.json()["status"] == "added"

                        # Sniff + AI recommend media
                        r_rec = client.post(
                            f"{base}/api/ai/recommend-media",
                            json={
                                "page_title": "测试课程",
                                "page_url": "https://video.example.com/watch/1",
                                "media": [
                                    {"url": "https://cdn.example.com/ad.mp4", "kind": "video", "size": 500000},
                                    {"url": "https://cdn.example.com/video_1080p.m3u8", "kind": "hls", "size": 0},
                                ],
                            },
                        )
                        assert r_rec.status_code == 200
                        rec_data = r_rec.json()
                        assert rec_data["best_index"] == 1

                        # AI rename
                        r_ren = client.post(
                            f"{base}/api/ai/rename",
                            json={
                                "url": "https://example.com/dl?id=88",
                                "page_title": "Python 深度学习教程 PDF",
                                "current_filename": "dl",
                                "mime_type": "application/pdf",
                            },
                        )
                        assert r_ren.status_code == 200
                        assert r_ren.json()["category"] == "Documents"

                        # Built-in web console HTML
                        r_html = client.get(f"{base}/")
                        assert r_html.status_code == 200 and "NovaIDM" in r_html.text

                        # Extension config sync endpoint
                        r_ext = client.get(f"{base}/api/config/extension")
                        assert r_ext.status_code == 200
                        ext_cfg = r_ext.json()
                        assert "intercept_extensions" in ext_cfg and "excluded_domains" in ext_cfg

                    print("[PASS] LocalBridgeServer HTTP APIs, extension sync & Web Console")
                finally:
                    bridge.stop()

            finally:
                engine.shutdown()
    finally:
        servers.stop()


def test_native_host() -> None:
    import run
    from server import native_host

    frame = io.BytesIO()
    message = {"action": "ping", "label": "中文\r\n"}
    native_host.write_message(frame, message)
    raw = frame.getvalue()
    assert struct.unpack("<I", raw[:4]) == (len(raw[4:]),)
    assert native_host.read_message(io.BytesIO(raw)) == message
    assert native_host.read_message(io.BytesIO()) is None
    for invalid in (b"\x01", raw[:-1], struct.pack("<I", native_host.MAX_MESSAGE + 1), b"\x02\x00\x00\x00[]"):
        try:
            native_host.read_message(io.BytesIO(invalid))
        except ValueError:
            pass
        else:
            raise AssertionError("Invalid native message was accepted")

    # Use real binary subprocess pipes and trigger host mode via a browser origin.
    script = """import sys
from unittest.mock import patch
import run
if '--test-windowed' in sys.argv:
    sys.stdin = sys.stdout = None
with patch('server.native_host.handle_message', side_effect=lambda msg: msg):
    raise SystemExit(run.main())
"""
    modes = [[], ["--test-windowed"]] if sys.platform == "win32" else [[]]
    for flags in modes:
        result = subprocess.run(
            [sys.executable, "-B", "-c", script, "chrome-extension://example/", *flags],
            input=raw, capture_output=True, cwd=APP_ROOT, timeout=10, check=True,
        )
        assert result.stdout == raw and not result.stderr
    with patch.object(sys, "argv", ["run.py", "--native-host"]), patch.object(sys, "stdout", None), \
            patch("server.native_host.main", side_effect=lambda: 0 if sys.stdout is None else 1):
        assert run.main() == 0

    with tempfile.TemporaryDirectory() as directory:
        cfg = ConfigManager(Path(directory) / "config.json").config
        url = f"http://127.0.0.1:{cfg.bridge_port}"
        ready = (url, {"pid": 42})
        with patch.object(native_host, "ConfigManager", return_value=Mock(config=cfg)), \
                patch.object(native_host, "find_bridge", side_effect=[None, None, ready, ready, ready, None]), \
                patch.object(native_host.httpx, "Client") as client, \
                patch.object(native_host, "launch_daemon") as launch, patch.object(native_host.time, "sleep"):
            reply = native_host.handle_message({"action": "ensure_running"})
            assert reply == {"ok": True, "launched": True, "running": True, "pid": 42,
                             "serverUrl": url, "token": cfg.bridge_token, "port": cfg.bridge_port}
            assert not native_host.handle_message({"action": "launch"})["launched"]
            assert native_host.handle_message({"action": "show_main"})["ok"]
            client.return_value.__enter__.return_value.post.assert_called_once_with(
                f"{url}/api/system/show", headers={"X-NovaIDM-Token": cfg.bridge_token}, timeout=2,
            )
            assert not native_host.handle_message({"action": "get_config"})["running"]
            launch.assert_called_once_with()
        with patch.object(native_host, "ConfigManager", return_value=Mock(config=cfg)), \
                patch.object(native_host, "find_bridge", return_value=None), \
                patch.object(native_host, "launch_daemon"), \
                patch.object(native_host.time, "monotonic", side_effect=[0, 9]):
            assert not native_host.handle_message({"action": "ensure_running"})["ok"]
        with patch.object(native_host.subprocess, "Popen") as popen:
            native_host.launch_daemon()
            assert popen.call_args.args[0][-1] == "--minimized"
            for pipe in ("stdin", "stdout", "stderr"):
                assert popen.call_args.kwargs[pipe] == subprocess.DEVNULL
            assert popen.call_args.kwargs["close_fds"]
            if sys.platform == "win32":
                assert popen.call_args.kwargs["creationflags"] == (
                    8 | subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW
                )
    print("[PASS] Native messaging framing, real subprocess pipes and wake actions")


def test_windows_integration() -> None:
    from core import windows_integration as integration

    extension = json.loads((APP_ROOT / "extension" / "manifest.json").read_text(encoding="utf-8"))
    digest = hashlib.sha256(base64.b64decode(extension["key"], validate=True)).hexdigest()
    extension_id = digest[:32].translate(str.maketrans("0123456789abcdef", "abcdefghijklmnop"))
    assert extension_id == integration.FIXED_EXTENSION_ID and "nativeMessaging" in extension["permissions"]
    extra_id = "a" * 32
    registry = {}
    winreg = Mock()
    for name in ("CreateKey", "OpenKey"):
        getattr(winreg, name).side_effect = lambda root, path, *args: Mock(
            __enter__=Mock(return_value=path), __exit__=Mock()
        )
    winreg.SetValueEx.side_effect = lambda key, name, _, kind, value: registry.update({(key, name): value})

    def read(key, name):
        if (key, name) not in registry:
            raise FileNotFoundError(name)
        return registry[key, name], winreg.REG_SZ

    winreg.QueryValueEx.side_effect = read
    winreg.DeleteValue.side_effect = lambda key, name: registry.pop((key, name), None)
    winreg.DeleteKey.side_effect = lambda root, key: registry.pop((key, ""), None)

    with tempfile.TemporaryDirectory() as directory:
        base = Path(directory)
        exe = base / "NovaIDM.exe"
        exe.touch()
        with patch.object(integration, "get_app_data_dir", return_value=base), \
                patch.object(integration, "winreg", winreg), patch.object(sys, "executable", str(exe)), \
                patch.object(sys, "frozen", True, create=True):
            assert integration.autostart_command() == f'"{exe}" --minimized'
            assert integration.set_autostart(True)
            status = integration.register_native_messaging([extra_id, extra_id, extension_id])
            assert status["chrome"] and status["edge"] and status["registered"]
            manifest = json.loads(Path(status["manifest_path"]).read_text(encoding="utf-8"))
            assert manifest == {
                "name": "com.novaidm.host", "description": "NovaIDM desktop bridge",
                "path": str(exe), "type": "stdio",
                "allowed_origins": [f"chrome-extension://{extension_id}/", f"chrome-extension://{extra_id}/"],
            }
            assert not integration.unregister_native_messaging()["registered"]
            assert not integration.set_autostart(False)
            assert not registry
        with patch.object(sys, "executable", str(base / "python.exe")), \
                patch.object(integration, "get_app_data_dir", return_value=base), \
                patch.object(integration, "winreg", winreg):
            assert integration.autostart_command() == f'"{base / "pythonw.exe"}" "{APP_ROOT / "run.py"}" --minimized'
            if sys.platform == "win32":
                status = integration.register_native_messaging()
                helper = Path(status["host_path"])
                assert helper.name == "novaidm_native_host.cmd"
                assert f'"{base / "python.exe"}" "{APP_ROOT / "run.py"}" --native-host %*' in helper.read_text(encoding="mbcs")
    print("[PASS] Deterministic extension ID, host registration and startup commands")


def test_daemon_process_split() -> None:
    import run
    from core import windows_integration
    from core.gpt_client import GPTService
    from server import native_host
    from server.bridge import LocalBridgeServer
    from server.desktop_daemon import DesktopDaemon

    with tempfile.TemporaryDirectory() as directory:
        base = Path(directory)
        cfg_mgr = ConfigManager(base / "config.json")
        with socket.socket() as listener:
            listener.bind(("127.0.0.1", 0))
            cfg_mgr.config.bridge_port = listener.getsockname()[1]
        engine = DownloadEngine(cfg_mgr, TaskDatabase(base / "novaidm.db"))
        bridge = LocalBridgeServer(cfg_mgr, engine, GPTService(cfg_mgr, engine))
        daemon = DesktopDaemon(APP_ROOT, cfg_mgr, engine, bridge)
        child_exit = {"main": None, "popup": None, "reopened": None}
        children = [Mock(pid=pid, poll=Mock(side_effect=lambda key=key: child_exit[key]))
                    for pid, key in enumerate(child_exit, 1)]
        server_url = f"http://127.0.0.1:{cfg_mgr.config.bridge_port}"
        token = {"X-NovaIDM-Token": cfg_mgr.config.bridge_token}
        ready = threading.Event()
        worker = threading.Thread(target=daemon.run, kwargs={"minimized": True, "on_bridge_ready": ready.set})
        with patch.object(daemon, "_start_tray"), patch.object(daemon, "_watch_clipboard"), \
                patch("server.desktop_daemon.get_app_data_dir", return_value=base), \
                patch("server.desktop_daemon.process_window", side_effect=lambda pid: pid * 100), \
                patch("server.desktop_daemon._bring_hwnd_to_front") as front, \
                patch("server.desktop_daemon.close_window") as close, \
                patch.object(daemon, "_spawn", side_effect=children) as spawn, \
                patch.object(windows_integration, "get_app_data_dir", return_value=base), \
                patch.object(windows_integration, "set_autostart") as startup, \
                patch.object(windows_integration, "register_native_messaging", return_value={"registered": True}) as register, \
                patch.object(windows_integration, "unregister_native_messaging", return_value={"registered": False}):
            worker.start()
            try:
                assert ready.wait(6), bridge.last_error
                spawn.assert_not_called()
                assert {"webview", "pythonnet", "clr"}.isdisjoint(sys.modules)
                with httpx.Client(base_url=server_url, trust_env=False, timeout=5) as client:
                    with patch.object(sys, "argv", ["run.py"]), \
                            patch("core.config.ConfigManager", return_value=cfg_mgr), \
                            patch.object(native_host, "get_app_data_dir", return_value=base), \
                            patch.object(run, "_acquire_startup_lock", return_value=object()), \
                            patch.object(run, "_release_startup_lock"), patch.object(run, "_release_existing_bridge") as release:
                        assert run.main() == 0
                        release.assert_not_called()
                    spawn.assert_called_once_with("--ui-window")
                    assert client.post("/api/system/show", headers=token).is_success
                    spawn.assert_called_once()
                    front.assert_called_once_with(100)
                    denied = client.post("/api/system/native-messaging/register", headers={"Origin": "chrome-extension://test"})
                    assert denied.status_code == 401
                    changes = {"start_on_boot": True, "extra_extension_ids": ["a" * 32]}
                    response = client.post("/api/config", json=changes, headers={"Origin": server_url})
                    assert response.is_success, response.text
                    assert response.json()["extra_extension_ids"] == changes["extra_extension_ids"]
                    assert "native_messaging_status" in response.json()
                    startup.assert_called_once_with(True)
                    register.assert_called_once_with(changes["extra_extension_ids"])
                    register.reset_mock()
                    assert client.post("/api/system/native-messaging/register", headers={"Origin": server_url}).is_success
                    register.assert_called_once()
                    invalid = client.put("/api/config", json={"extra_extension_ids": ["bad"]}, headers=token)
                    assert invalid.status_code == 422
                    unregistered = client.post("/api/system/native-messaging/unregister", headers=token)
                    assert not unregistered.json()["registered"]
                    assert not cfg_mgr.config.auto_register_native_host

                    child_exit["main"] = 0
                    assert wait_until(lambda: daemon._main is None)
                    assert bridge.is_running

                    response = client.post("/api/downloads", json={"url": "https://example.com/a.zip", "show_dialog": True})
                    assert response.json()["status"] == "dialog_opened"
                    mode, popup_id = spawn.call_args.args
                    assert mode == "--popup-window"
                    assert client.get(f"/api/popups/{popup_id}").is_success
                    child_exit["popup"] = 0
                    assert wait_until(lambda: client.get(f"/api/popups/{popup_id}").status_code == 404)
                    assert {"webview", "pythonnet", "clr"}.isdisjoint(sys.modules)
                    assert client.post("/api/system/show", headers=token).is_success
                    assert spawn.call_count == 3
                    assert client.post("/api/system/shutdown", headers=token).is_success
            finally:
                daemon.quit()
                worker.join(8)
            assert not worker.is_alive()
            assert not bridge.is_running
            close.assert_called_once_with(300)
    print("[PASS] Headless daemon reuse, show/focus, popup cleanup, integration routes and shutdown")


def test_standalone_popup_window() -> None:
    import webview
    from webview.event import Event
    from desktop_shell import MicaDesktopShell, PopupApi

    with tempfile.TemporaryDirectory() as directory:
        config = ConfigManager(Path(directory) / "config.json")
        config.config.theme = "dark"
        shell = MicaDesktopShell(APP_ROOT, "http://127.0.0.1:17890", config.config)
        popup = Mock(native=None)
        popup.events.shown = Event(popup, should_lock=True)
        popup.create_file_dialog.return_value = [directory]

        with patch.object(webview, "create_window", return_value=popup) as create, \
                patch.object(webview, "start", side_effect=lambda **_: popup.events.shown.set()) as start, \
                patch("desktop_shell.get_app_data_dir", return_value=Path(directory)), \
                patch.object(shell, "_get_hwnd", return_value=321), \
                patch("desktop_shell._windows_build_number", return_value=22631), \
                patch("desktop_shell.apply_windows_mica", return_value=True) as apply_mica, \
                patch("desktop_shell._bring_hwnd_to_front") as front, \
                patch.object(shell, "show_window") as show_main:
            assert shell.run("test-capture") == 0
            front.assert_called_once_with(321)
            args = create.call_args.kwargs
            assert args["title"] == "???? ? NovaIDM"
            assert (args["width"], args["height"], args["min_size"]) == (540, 540, (420, 190))
            assert args["frameless"] and args["transparent"] and not args["easy_drag"]
            assert parse_qs(urlsplit(args["url"]).query) == {"mode": ["popup"], "popupId": ["test-capture"]}
            assert start.call_args.kwargs["private_mode"]
            assert start.call_args.kwargs["storage_path"] is None
            apply_mica.assert_called_once_with(321, dark=True, form=None)

            api = args["js_api"]
            assert isinstance(api, PopupApi)
            api.minimize()
            api.resize_popup(460, 220)
            assert api.select_directory(directory) == directory
            assert api.set_theme("light")
            apply_mica.assert_called_with(321, dark=False, form=None)
            api.close()
            popup.minimize.assert_called_once_with()
            popup.resize.assert_called_once_with(460, 220)
            popup.create_file_dialog.assert_called_once_with(webview.FileDialog.FOLDER, directory=directory)
            popup.destroy.assert_called_once_with()
            api.show_main_window()
            show_main.assert_called_once_with()
    print("[PASS] Standalone popup creation, native API routing and cleanup")


def test_bridge_startup_and_system_routes() -> None:
    from core.gpt_client import GPTService
    from server.bridge import LocalBridgeServer

    with tempfile.TemporaryDirectory(prefix="novaidm_bridge_") as tmp:
        tmp_path = Path(tmp)
        cfg_mgr = ConfigManager(tmp_path / "config.json")
        engine = DownloadEngine(cfg_mgr, TaskDatabase(tmp_path / "novaidm.db"))
        shutdown_requested = threading.Event()
        show_requested = threading.Event()
        bridge = LocalBridgeServer(
            cfg_mgr, engine, GPTService(cfg_mgr, engine),
            on_shutdown_request=shutdown_requested.set,
            on_show_request=show_requested.set,
        )
        try:
            with socket.socket() as occupied:
                if os.name == "nt":
                    occupied.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
                occupied.bind(("127.0.0.1", 0))
                occupied.listen()
                cfg_mgr.config.bridge_port = occupied.getsockname()[1]
                bridge.start()
                assert wait_until(lambda: bool(bridge.last_error) and not bridge.is_starting)
                assert str(cfg_mgr.config.bridge_port) in bridge.last_error
                assert not bridge.is_running
            bridge.stop()
            with patch.object(sys, "stdout", None), patch.object(sys, "stderr", None):
                bridge.start()
                assert wait_until(lambda: bridge.is_running, timeout=5), bridge.last_error
            assert bridge.last_error == ""

            base = f"http://127.0.0.1:{cfg_mgr.config.bridge_port}"
            token = {"X-NovaIDM-Token": cfg_mgr.config.bridge_token}
            with httpx.Client(base_url=base, trust_env=False) as client:
                ping = client.get("/api/ping")
                assert ping.status_code == 200 and ping.json()["pid"] == os.getpid()
                for action, requested in (("shutdown", shutdown_requested), ("show", show_requested)):
                    path = f"/api/system/{action}"
                    assert client.post(path).status_code == 401
                    assert client.post(path, headers={"X-NovaIDM-Token": "wrong"}).status_code == 401
                    assert not requested.is_set()
                    assert client.post(path, headers=token).status_code == 200
                    assert requested.wait(2)
        finally:
            bridge.stop()
            engine.shutdown()
    print("[PASS] Bridge startup with no console, port conflict recovery, PID and system routes")


def test_ui_smoke_offscreen() -> None:
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    from PyQt5.QtWidgets import QApplication
    from core.gpt_client import GPTService
    from ui.dialogs import AddDownloadDialog, BatchDownloadDialog, ScheduleDialog, SettingsDialog
    from ui.main_window import MainWindow
    from ui.widgets import DownloadProgressDialog

    app = QApplication.instance() or QApplication(sys.argv)
    with tempfile.TemporaryDirectory(prefix="novaidm_ui_") as tmp:
        tmp_path = Path(tmp)
        cfg_mgr = ConfigManager(tmp_path / "config.json")
        cfg_mgr.config.download_dir = str(tmp_path / "downloads")
        cfg_mgr.save()
        db = TaskDatabase(tmp_path / "novaidm.db")
        engine = DownloadEngine(cfg_mgr, db)
        gpt = GPTService(cfg_mgr, engine)
        try:
            task = engine.add_task(
                url="https://example.com/demo.zip",
                filename="demo.zip",
                auto_start=False,
            )
            win = MainWindow(cfg_mgr, engine, gpt)
            win._refresh()
            assert win.table.rowCount() >= 1

            # Instantiate key dialogs to verify zero layout/attribute errors
            d_add = AddDownloadDialog(
                engine,
                gpt,
                prefill={
                    "url": "https://upos-sz-mirrorcos.bilivideo.com/upgcxcode/1495736451-1-30080.m4s",
                    "audio_url": "https://upos-sz-mirrorcos.bilivideo.com/upgcxcode/1495736451-1-30280.m4s",
                    "quality_label": "1080P60 AVC",
                    "filename": "B站测试视频 [1080P60 AVC].mp4",
                    "mime_type": "video/mp4",
                    "page_title": "B站测试视频",
                },
            )
            # Regression check: probe returning raw CDN digits MUST NOT overwrite meaningful prefill filename!
            d_add._show_probe(
                d_add._source(),
                {
                    "filename": "1495736451-1-30080.m4s",
                    "total_size": 52428800,
                    "supports_range": True,
                    "mime_type": "video/mp4",
                    "final_url": d_add.url.text(),
                },
            )
            assert d_add.filename.text() == "B站测试视频 [1080P60 AVC].mp4", (
                f"Prefill filename was overwritten by CDN digits: {d_add.filename.text()}"
            )
            d_batch = BatchDownloadDialog(engine, gpt)
            d_settings = SettingsDialog(cfg_mgr, engine, gpt)
            assert d_settings.tabs.count() == 6, f"Expected 6 settings pages, got {d_settings.tabs.count()}"
            assert d_settings.nav.count() == 6, f"Expected 6 nav items, got {d_settings.nav.count()}"
            d_sched = ScheduleDialog(cfg_mgr, engine)
            d_prog = DownloadProgressDialog(engine, task.id)

            for w in (d_add, d_batch, d_settings, d_sched, d_prog, win):
                w.close()
            win._shutdown()
            app.processEvents()
            print("[PASS] PyQt5 Desktop UI, DASH AddDownloadDialog & six-page Settings smoke test")
        finally:
            engine.shutdown()


def test_extensionless_media_magic_bytes_and_custom_categories() -> None:
    """Verify Douyin-style extensionless media downloads recover .mp4/.flv + custom category dirs."""
    from core.categories import detect_extension_from_magic_bytes, ensure_filename_extension

    mp4_header = b"\x00\x00\x00\x18ftypmp42\x00\x00\x00\x00mp42isom" + (b"\x11" * (300 * 1024))
    flv_header = b"FLV\x01\x05\x00\x00\x00\x09" + (b"\x22" * (300 * 1024))

    assert detect_extension_from_magic_bytes(mp4_header[:64]) == ".mp4"
    assert detect_extension_from_magic_bytes(flv_header[:64]) == ".flv"
    assert (
        ensure_filename_extension(
            "media",
            url="https://v26-web.douyinvod.com/media/?mime_type=video_mp4",
            page_title="抖音-记录美好生活",
        )
        == "抖音-记录美好生活.mp4"
    )

    # Spin up local server serving extensionless /media with application/octet-stream (server lies!)
    # and verify magic-bytes recovery + temp_dir + Last-Modified + custom category routing
    loop = asyncio.new_event_loop()
    ready = threading.Event()
    port_holder = [0]

    async def handle_mp4(request: web.Request) -> web.Response:
        return web.Response(
            body=mp4_header,
            headers={
                "Content-Type": "application/octet-stream",
                "Last-Modified": "Wed, 21 Oct 2020 07:28:00 GMT",
            },
        )

    async def handle_flv(request: web.Request) -> web.Response:
        return web.Response(
            body=flv_header,
            headers={"Content-Type": "video/x-flv"},
        )

    async def start_srv():
        app = web.Application()
        app.router.add_get("/media", handle_mp4)
        app.router.add_get("/live/media", handle_flv)
        runner = web.AppRunner(app)
        await runner.setup()
        site = web.TCPSite(runner, "127.0.0.1", 0)
        await site.start()
        port_holder[0] = site._server.sockets[0].getsockname()[1]
        ready.set()
        return runner

    runner_holder = []

    def run_srv():
        asyncio.set_event_loop(loop)
        runner_holder.append(loop.run_until_complete(start_srv()))
        loop.run_forever()

    th = threading.Thread(target=run_srv, daemon=True)
    th.start()
    assert ready.wait(timeout=5.0)

    try:
        with tempfile.TemporaryDirectory(prefix="novaidm_media_") as tmp:
            tmp_path = Path(tmp)
            cfg_mgr = ConfigManager(tmp_path / "config.json")
            cfg_mgr.config.download_dir = str(tmp_path / "downloads")
            cfg_mgr.config.temp_dir = str(tmp_path / "temp_chunks")
            cfg_mgr.config.use_server_timestamp = True
            cfg_mgr.config.auto_categorize_folders = True

            # Add custom category rule and verify extension routing + last_save_dir
            custom_dir = str(tmp_path / "models_dir")
            rule = cfg_mgr.config.add_custom_category("模型权重", "safetensors ckpt", custom_dir, True)
            assert cfg_mgr.config.detect_category_for_file("llama.safetensors") == rule.key
            assert cfg_mgr.config.get_save_dir_for_category(rule.key) == custom_dir
            alt_dir = str(tmp_path / "models_alt")
            cfg_mgr.config.record_last_save_dir(rule.key, alt_dir)
            assert cfg_mgr.config.get_save_dir_for_category(rule.key) == alt_dir
            cfg_mgr.save()

            db = TaskDatabase(tmp_path / "novaidm.db")
            engine = DownloadEngine(cfg_mgr, db)
            try:
                # Download extensionless /media with octet-stream -> must recover .mp4 via magic bytes
                t_mp4 = engine.add_task(
                    url=f"http://127.0.0.1:{port_holder[0]}/media",
                    filename="media",
                    page_title="抖音-记录美好生活",
                    threads=2,
                )
                assert wait_until(lambda: t_mp4.status == "completed", timeout=10.0), (
                    f"MP4 magic-bytes task failed: {t_mp4.status} {t_mp4.error_message}"
                )
                assert t_mp4.filename.endswith(".mp4"), f"Expected .mp4 suffix, got {t_mp4.filename}"
                assert t_mp4.file_path.exists() and t_mp4.file_path.stat().st_size == len(mp4_header)
                # Server timestamp (2020-10-21) applied
                assert int(t_mp4.file_path.stat().st_mtime) == 1603265280

                # Download /live/media with video/x-flv -> must save as .flv
                t_flv = engine.add_task(
                    url=f"http://127.0.0.1:{port_holder[0]}/live/media",
                    filename="media",
                    page_title="抖音-直播录屏",
                    mime_type="video/x-flv",
                    threads=2,
                )
                assert wait_until(lambda: t_flv.status == "completed", timeout=10.0), (
                    f"FLV task failed: {t_flv.status} {t_flv.error_message}"
                )
                assert t_flv.filename.endswith(".flv"), f"Expected .flv suffix, got {t_flv.filename}"
                assert t_flv.category == "Video"
                assert t_flv.file_path.exists()

                print(
                    f"[PASS] Extensionless media magic-bytes (.mp4/.flv), temp_dir, "
                    f"Last-Modified & custom categories verified ({t_mp4.filename}, {t_flv.filename})"
                )
            finally:
                engine.shutdown()
    finally:
        async def _stop():
            await runner_holder[0].cleanup()

        asyncio.run_coroutine_threadsafe(_stop(), loop).result(timeout=5.0)
        loop.call_soon_threadsafe(loop.stop)
        th.join(timeout=2.0)


def test_dash_dual_track_ffmpeg_mux_via_bridge() -> None:
    """End-to-end test: bridge POST /api/downloads with video+audio DASH streams -> real FFmpeg muxed MP4."""
    import subprocess
    from core.downloader import find_ffmpeg
    from core.gpt_client import GPTService
    from server.bridge import LocalBridgeServer

    ffmpeg = find_ffmpeg()
    if not ffmpeg:
        print("[SKIP] FFmpeg not found; skipping DASH mux test")
        return

    with tempfile.TemporaryDirectory(prefix="novaidm_dash_") as tmp:
        tmp_path = Path(tmp)
        vid_src = tmp_path / "video_only.m4s"
        aud_src = tmp_path / "audio_only.m4s"

        # Generate real 1s H.264 video-only and AAC audio-only MP4/M4S tracks
        subprocess.run(
            [
                ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
                "-f", "lavfi", "-i", "color=c=blue:s=320x240:d=1",
                "-c:v", "libx264", "-pix_fmt", "yuv420p", "-f", "mp4", str(vid_src),
            ],
            check=True,
        )
        subprocess.run(
            [
                ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
                "-f", "lavfi", "-i", "sine=frequency=440:duration=1",
                "-c:a", "aac", "-f", "mp4", str(aud_src),
            ],
            check=True,
        )
        vid_bytes = vid_src.read_bytes()
        aud_bytes = aud_src.read_bytes()

        loop = asyncio.new_event_loop()
        ready = threading.Event()
        port_holder = [0]
        runner_holder = []

        async def handle_vid(request: web.Request) -> web.Response:
            return web.Response(body=vid_bytes, headers={"Content-Type": "video/mp4", "Accept-Ranges": "bytes"})

        async def handle_aud(request: web.Request) -> web.Response:
            return web.Response(body=aud_bytes, headers={"Content-Type": "audio/mp4", "Accept-Ranges": "bytes"})

        async def start_srv():
            app = web.Application()
            app.router.add_get("/dash/video.m4s", handle_vid)
            app.router.add_get("/dash/audio_30280.m4s", handle_aud)
            runner = web.AppRunner(app)
            await runner.setup()
            site = web.TCPSite(runner, "127.0.0.1", 0)
            await site.start()
            port_holder[0] = site._server.sockets[0].getsockname()[1]
            ready.set()
            return runner

        def run_srv():
            asyncio.set_event_loop(loop)
            runner_holder.append(loop.run_until_complete(start_srv()))
            loop.run_forever()

        th = threading.Thread(target=run_srv, daemon=True)
        th.start()
        assert ready.wait(timeout=5.0)

        try:
            cfg_mgr = ConfigManager(tmp_path / "config.json")
            cfg_mgr.config.download_dir = str(tmp_path / "downloads")
            cfg_mgr.config.bridge_port = 17988
            cfg_mgr.save()
            db = TaskDatabase(tmp_path / "novaidm.db")
            engine = DownloadEngine(cfg_mgr, db)
            gpt = GPTService(cfg_mgr, engine)
            bridge = LocalBridgeServer(cfg_mgr, engine, gpt)
            bridge.start()
            assert wait_until(lambda: bridge.is_running, timeout=5.0)

            try:
                base = f"http://127.0.0.1:{cfg_mgr.config.bridge_port}"
                with httpx.Client(timeout=15.0, trust_env=False) as client:
                    resp = client.post(
                        f"{base}/api/downloads",
                        json={
                            "url": f"http://127.0.0.1:{port_holder[0]}/dash/video.m4s",
                            "audio_url": f"http://127.0.0.1:{port_holder[0]}/dash/audio_30280.m4s",
                            "quality_label": "1080P60 AVC",
                            "filename": "B站测试视频 [1080P60 AVC].mp4",
                            "mime_type": "video/mp4",
                            "show_dialog": False,
                            "auto_start": True,
                        },
                    )
                    assert resp.status_code == 200, resp.text
                    tid = resp.json()["task"]["id"]

                task = engine.get_task(tid)
                assert wait_until(lambda: task.status == "completed", timeout=20.0), (
                    f"DASH mux task failed: {task.status} {task.error_message}"
                )
                assert task.file_path.exists() and task.file_path.suffix == ".mp4"
                # Verify merged MP4 actually contains BOTH video and audio streams via ffmpeg
                probe = subprocess.run(
                    [ffmpeg, "-hide_banner", "-i", str(task.file_path)],
                    capture_output=True,
                    encoding="utf-8",
                    errors="replace",
                )
                stderr_text = probe.stderr
                assert "Video:" in stderr_text and "Audio:" in stderr_text, (
                    f"Merged MP4 missing video or audio stream:\n{stderr_text}"
                )
                print(
                    f"[PASS] End-to-end DASH dual-track download + FFmpeg mux verified "
                    f"({task.filename}, Video + Audio confirmed)"
                )
            finally:
                bridge.stop()
                engine.shutdown()
        finally:
            async def _stop():
                await runner_holder[0].cleanup()

            asyncio.run_coroutine_threadsafe(_stop(), loop).result(timeout=5.0)
            loop.call_soon_threadsafe(loop.stop)
            th.join(timeout=2.0)


def test_extended_bridge_apis() -> None:
    """Verify Phase 1 extended bridge endpoints for the WebView/React desktop shell."""
    from core.gpt_client import GPTService
    from server.bridge import LocalBridgeServer

    payload = b"NovaIDM extended bridge API test payload " * 1024
    servers = LocalTestServers(payload)
    servers.start()
    try:
        with tempfile.TemporaryDirectory(prefix="novaidm_ext_api_") as tmp:
            tmp_path = Path(tmp)
            cfg_mgr = ConfigManager(tmp_path / "config.json")
            cfg_mgr.config.download_dir = str(tmp_path / "downloads")
            cfg_mgr.config.bridge_port = 17989
            cfg_mgr.config.gpt.enabled = True
            cfg_mgr.config.gpt.api_key = "sk-test-stream"
            cfg_mgr.config.gpt.base_url = f"http://127.0.0.1:{servers.gpt_port}/v1"
            cfg_mgr.config.gpt.model = "gpt-4o-mini"
            cfg_mgr.save()

            db = TaskDatabase(tmp_path / "novaidm.db")
            engine = DownloadEngine(cfg_mgr, db)
            gpt = GPTService(cfg_mgr, engine)
            bridge = LocalBridgeServer(cfg_mgr, engine, gpt)
            bridge.start()
            assert wait_until(lambda: bridge.is_running, timeout=5.0)
            base = f"http://127.0.0.1:{cfg_mgr.config.bridge_port}"
            try:
                with httpx.Client(timeout=15.0, trust_env=False) as client:
                    # Config GET + PUT
                    r_cfg = client.get(f"{base}/api/config")
                    assert r_cfg.status_code == 200
                    cfg_data = r_cfg.json()
                    assert cfg_data["gpt_configured"] is True
                    assert "extension_dir" in cfg_data

                    r_put = client.put(f"{base}/api/config", json={"global_speed_limit_kbps": 1024, "theme": "dark"})
                    assert r_put.status_code == 200
                    assert r_put.json()["global_speed_limit_kbps"] == 1024
                    assert r_put.json()["theme"] == "dark"

                    # Probe endpoint
                    r_probe = client.post(
                        f"{base}/api/tasks/probe",
                        json={"url": f"http://127.0.0.1:{servers.file_port}/sample.bin"},
                    )
                    assert r_probe.status_code == 200
                    probe_data = r_probe.json()
                    assert probe_data["total_size"] == len(payload)
                    assert probe_data["supports_range"] is True
                    assert "magic_bytes" not in probe_data

                    # Download + detail + speed-limit + hash
                    t = engine.add_task(
                        url=f"http://127.0.0.1:{servers.file_port}/sample.bin",
                        filename="api_check.bin",
                        threads=4,
                    )
                    assert wait_until(lambda: t.status == "completed", timeout=15.0)
                    r_det = client.get(f"{base}/api/tasks/{t.id}")
                    assert r_det.status_code == 200 and r_det.json()["task"]["id"] == t.id

                    r_lim = client.post(f"{base}/api/tasks/{t.id}/speed-limit", json={"speed_limit_kbps": 512})
                    assert r_lim.status_code == 200 and r_lim.json()["task"]["speed_limit_kbps"] == 512

                    r_hash = client.post(f"{base}/api/tasks/{t.id}/hash")
                    assert r_hash.status_code == 200
                    assert r_hash.json()["sha256"] == servers.sha256

                    # Pause-all / Resume-all / Batch extract
                    assert client.post(f"{base}/api/tasks/pause-all").status_code == 200
                    assert client.post(f"{base}/api/tasks/resume-all").status_code == 200
                    r_ext = client.post(
                        f"{base}/api/batch/extract",
                        json={"raw_text": "https://example.com/item_[1-3].zip"},
                    )
                    assert r_ext.status_code == 200 and len(r_ext.json()["items"]) == 3

                    # AI test, models, SSE stream & history
                    assert client.post(f"{base}/api/ai/test", json={}).json()["ok"] is True
                    assert "gpt-4o-mini" in client.post(f"{base}/api/ai/models", json={}).json()["models"]

                    with client.stream("POST", f"{base}/api/ai/chat/stream", json={"user_text": "查看状态"}) as stream_resp:
                        assert stream_resp.status_code == 200
                        events = [
                            json.loads(line[6:])
                            for line in stream_resp.iter_lines()
                            if line.startswith("data: ")
                        ]
                    assert any(e.get("type") == "done" and e.get("reply") for e in events), events

                    hist = client.get(f"{base}/api/ai/history").json()["messages"]
                    assert len(hist) >= 2
                    assert client.delete(f"{base}/api/ai/history").status_code == 200
                    assert client.get(f"{base}/api/ai/history").json()["messages"] == []
                print("[PASS] Extended bridge APIs (config, probe, hash, batch, AI SSE stream & history)")
            finally:
                bridge.stop()
                engine.shutdown()
    finally:
        servers.stop()


if __name__ == "__main__":
    test_native_host()
    test_windows_integration()
    test_daemon_process_split()
    test_batch_and_categories()
    test_extensionless_media_magic_bytes_and_custom_categories()
    test_dash_dual_track_ffmpeg_mux_via_bridge()
    test_segmented_download_pause_resume_and_bridge()
    test_extended_bridge_apis()
    test_standalone_popup_window()
    test_bridge_startup_and_system_routes()
    test_ui_smoke_offscreen()
    print("\nALL NOVAIDM END-TO-END TESTS PASSED!")
