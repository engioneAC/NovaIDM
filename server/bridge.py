"""FastAPI bridge for NovaIDM's desktop app, browser extension, and Web Console."""

from __future__ import annotations

import asyncio
import logging
import os
import re
import secrets
import threading
import time
from collections import OrderedDict
from contextlib import asynccontextmanager
from ipaddress import ip_address
from pathlib import Path
from typing import Any, AsyncIterator, Awaitable, Callable, Dict, List, Optional
from urllib.parse import urlsplit

import uvicorn
from fastapi import FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.background import BackgroundTasks
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse, JSONResponse, Response
from pydantic import BaseModel, ConfigDict, Field
from starlette.requests import HTTPConnection

# The desktop launcher imports server and core as top-level packages.
if __package__ == "server":
    from core.categories import infer_filename_from_headers_or_url, sanitize_filename
    from core.config import ConfigManager
    from core.downloader import DownloadEngine
    from core.gpt_client import GPTService, GPTServiceError
else:
    from ..core.categories import infer_filename_from_headers_or_url, sanitize_filename
    from ..core.config import ConfigManager
    from ..core.downloader import DownloadEngine
    from ..core.gpt_client import GPTService, GPTServiceError


logger = logging.getLogger(__name__)
_ACTIVE = {"probing", "downloading", "merging"}
_MEDIA_TTL_SECONDS = 30 * 60
_MEDIA_SOURCE_LIMIT = 64
_MEDIA_ITEMS_PER_SOURCE = 250


class _DownloadItem(BaseModel):
    url: str
    audio_url: str = ""
    quality_label: str = ""
    filename: str | None = None
    referer: str | None = None
    cookies: str | None = None
    user_agent: str | None = None
    page_title: str | None = None
    mime_type: str = ""
    ext: str = ""

    def engine_args(self) -> Dict[str, Any]:
        data = self.model_dump(exclude_none=True)
        data["url"] = data["url"].strip()
        if not _is_http_url(data["url"]):
            raise HTTPException(422, "需要有效的 HTTP 或 HTTPS 下载链接。")
        data["audio_url"] = self.audio_url.strip()
        if data["audio_url"] and not _is_http_url(data["audio_url"]):
            raise HTTPException(422, "需要有效的 HTTP 或 HTTPS 音频下载链接。")
        ext = data.pop("ext").strip().lower().lstrip(".")
        if re.fullmatch(r"[a-z0-9]{1,16}", ext) and ext != "bin":
            filename = sanitize_filename(data.get("filename") or infer_filename_from_headers_or_url(data["url"]))
            if Path(filename).suffix.lower() in {"", ".bin"}:
                data["filename"] = sanitize_filename(f"{Path(filename).stem}.{ext}")
        return data


class _DownloadRequest(_DownloadItem):
    save_dir: str | None = None
    category: str | None = None
    threads: int | None = None
    auto_start: bool | None = None
    show_dialog: bool | None = None


class _BatchRequest(BaseModel):
    items: List[_DownloadItem]
    auto_start: bool = True


class _MediaRequest(BaseModel):
    model_config = ConfigDict(extra="allow")

    tab_id: int | str | None = None
    page_url: str | None = None
    page_title: str | None = None
    media: List[Dict[str, Any]] | None = None
    media_list: List[Dict[str, Any]] | None = None
    items: List[Dict[str, Any]] | None = None
    url: str | None = None

    def media_items(self) -> List[Dict[str, Any]]:
        for items in (self.media, self.media_list, self.items):
            if items is not None:
                return items
        return []


class _RenameRequest(BaseModel):
    url: str
    page_title: str | None = None
    current_filename: str | None = None
    mime_type: str | None = None
    total_size: int | None = Field(default=None, ge=0)


class _ExtractRequest(BaseModel):
    raw_text: str


class _ChatRequest(BaseModel):
    user_text: str | None = None
    message: str | None = None
    history: List[Dict[str, str]] = Field(default_factory=list)
    selected_task_id: str | None = None


def _is_http_url(url: str) -> bool:
    try:
        parsed = urlsplit(url)
        return parsed.scheme in {"http", "https"} and bool(parsed.hostname)
    except ValueError:
        return False


def _is_loopback(host: str) -> bool:
    if host.lower().rstrip(".") == "localhost":
        return True
    try:
        address = ip_address(host)
    except ValueError:
        return False
    return address.is_loopback or bool(
        getattr(address, "ipv4_mapped", None) and address.ipv4_mapped.is_loopback
    )


class LocalBridgeServer:
    """Run the local HTTP and WebSocket bridge on its own uvicorn thread."""

    def __init__(
        self,
        config_manager: ConfigManager,
        engine: DownloadEngine,
        gpt_service: GPTService,
        on_browser_download_request: Optional[Callable[[Dict[str, Any]], None]] = None,
        on_shutdown_request: Callable[[], None] | None = None,
        on_show_request: Callable[[], None] | None = None,
    ) -> None:
        self.config_manager = config_manager
        self.engine = engine
        self.gpt_service = gpt_service
        self.on_browser_download_request = on_browser_download_request
        self.on_shutdown_request = on_shutdown_request
        self.on_show_request = on_show_request
        self.last_error: str = ""
        self._lifecycle_lock = threading.Lock()
        self._server: uvicorn.Server | None = None
        self._thread: threading.Thread | None = None
        self._media_lock = threading.Lock()
        self._media: OrderedDict[
            tuple[int | str | None, str], tuple[float, Dict[str, Dict[str, Any]]]
        ] = OrderedDict()
        self._subscribers: set[asyncio.Queue[Dict[str, Any]]] = set()
        self.app = FastAPI(title="NovaIDM", version="1.0.0", lifespan=self._lifespan,
                           docs_url=None, redoc_url=None, openapi_url=None)
        self._register_routes()
        self.app.add_middleware(CORSMiddleware, allow_origins=["*"],
                                allow_methods=["*"], allow_headers=["*"])

    @property
    def is_running(self) -> bool:
        with self._lifecycle_lock:
            return bool(self._thread and self._thread.is_alive() and self._server
                        and self._server.started and not self._server.should_exit)

    @property
    def is_starting(self) -> bool:
        with self._lifecycle_lock:
            return bool(self._thread and self._thread.is_alive() and self._server
                        and not self._server.started and not self._server.should_exit)

    def start(self) -> None:
        with self._lifecycle_lock:
            if self._thread and self._thread.is_alive():
                return
            config = self.config_manager.config
            self.last_error = ""
            try:
                self._server = uvicorn.Server(uvicorn.Config(
                    self.app, host=config.bridge_host, port=config.bridge_port,
                    access_log=False, log_config=None, log_level="warning",
                    proxy_headers=False, timeout_graceful_shutdown=3,
                ))
                self._thread = threading.Thread(
                    target=self._serve, args=(self._server,), name="NovaIDM-Bridge", daemon=True,
                )
                self._thread.start()
            except Exception as exc:
                self._server = self._thread = None
                self.last_error = str(exc) or type(exc).__name__

    def _serve(self, server: uvicorn.Server) -> None:
        try:
            server.run()
            if not server.started and getattr(server.lifespan, "should_exit", False):
                self.last_error = "浏览器桥接服务初始化失败。"
        except (Exception, SystemExit) as exc:
            # Uvicorn exits from its OSError handler when binding fails.
            if isinstance(exc, SystemExit):
                detail = str(exc.__context__) if exc.__context__ else f"Uvicorn exited ({exc.code})"
            else:
                detail = str(exc) or type(exc).__name__
            self.last_error = f"{server.config.host}:{server.config.port} — {detail}"

    def stop(self) -> None:
        with self._lifecycle_lock:
            server, thread = self._server, self._thread
            if server is not None:
                server.should_exit = True
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=5)
            if thread.is_alive():
                logger.warning("NovaIDM bridge is still shutting down")
                return
        with self._lifecycle_lock:
            if self._thread is thread and (thread is None or not thread.is_alive()):
                self._server = None
                self._thread = None

    def _authorization_error(self, connection: HTTPConnection) -> str | None:
        provided = connection.headers.get("X-NovaIDM-Token", "")
        config = self.config_manager.config
        if provided:
            if not secrets.compare_digest(provided.encode(), config.bridge_token.encode()):
                return "NovaIDM 令牌无效。"
            return None
        host = connection.url.hostname or ""
        if not connection.client or not _is_loopback(connection.client.host):
            return "远程访问需要 NovaIDM 令牌。"
        if not (_is_loopback(host) or host.lower() == config.bridge_host.lower()):
            return "本地桥接地址无效。"
        origin = connection.headers.get("Origin")
        if origin:
            scheme = {"ws": "http", "wss": "https"}.get(connection.url.scheme, connection.url.scheme)
            expected = f"{scheme}://{connection.url.netloc}"
            if origin != expected and not origin.startswith(("chrome-extension://", "moz-extension://")):
                return "此网页来源需要 NovaIDM 令牌。"
        return None

    @asynccontextmanager
    async def _lifespan(self, app: FastAPI) -> AsyncIterator[None]:
        loop = asyncio.get_running_loop()

        def on_event(event: str, payload: Dict[str, Any]) -> None:
            loop.call_soon_threadsafe(self._broadcast, {"event": event, "data": payload})

        self.engine.add_listener(on_event)
        try:
            yield
        finally:
            self.engine.remove_listener(on_event)
            self._subscribers.clear()

    def _broadcast(self, event: Dict[str, Any]) -> None:
        for queue in self._subscribers:
            if queue.full():
                queue.get_nowait()
            queue.put_nowait(event)

    async def _websocket(self, socket: WebSocket) -> None:
        if self._authorization_error(socket):
            await socket.close(code=1008)
            return
        await socket.accept()
        queue: asyncio.Queue[Dict[str, Any]] = asyncio.Queue(maxsize=128)
        self._subscribers.add(queue)

        async def send_events() -> None:
            while True:
                await socket.send_json(await queue.get())

        async def wait_for_disconnect() -> None:
            while (await socket.receive())["type"] != "websocket.disconnect":
                pass

        workers = [asyncio.create_task(send_events()), asyncio.create_task(wait_for_disconnect())]
        try:
            await asyncio.wait(workers, return_when=asyncio.FIRST_COMPLETED)
        finally:
            self._subscribers.discard(queue)
            for worker in workers:
                worker.cancel()
            results = await asyncio.gather(*workers, return_exceptions=True)
            for result in results:
                if isinstance(result, Exception) and not isinstance(result, (WebSocketDisconnect, OSError)):
                    raise result

    def _prune_media(self, now: float) -> None:
        while self._media:
            first = next(iter(self._media))
            if now - self._media[first][0] <= _MEDIA_TTL_SECONDS:
                break
            self._media.popitem(last=False)

    def _record_media(self, source: _MediaRequest, items: List[Dict[str, Any]]) -> int:
        page_url = source.page_url or ""
        key = (source.tab_id, page_url)
        with self._media_lock:
            now = time.monotonic()
            self._prune_media(now)
            _, recent = self._media.pop(key, (now, {}))
            count = 0
            for item in items:
                raw_url = item.get("url")
                if not isinstance(raw_url, str) or not _is_http_url(raw_url.strip()):
                    continue
                url = raw_url.strip()
                previous = recent.pop(url, {})
                recent[url] = {**previous, **item, "url": url, "tab_id": source.tab_id,
                               "page_url": page_url, "page_title": source.page_title or ""}
                count += 1
            self._media[key] = (now, dict(list(recent.items())[-_MEDIA_ITEMS_PER_SOURCE:]))
            if len(self._media) > _MEDIA_SOURCE_LIMIT:
                self._media.popitem(last=False)
        return count

    def get_sniffed_media(self) -> List[Dict[str, Any]]:
        with self._media_lock:
            self._prune_media(time.monotonic())
            return [dict(item) for _, items in reversed(self._media.values())
                    for item in reversed(items.values())]

    def _task_action(self, task_id: str, action: Callable[..., bool], **kwargs: Any) -> Dict[str, Any]:
        if self.engine.get_task(task_id) is None:
            raise HTTPException(404, "未找到任务。")
        if not action(task_id, **kwargs):
            raise HTTPException(409, "任务当前无法执行此操作。")
        return {"status": "ok", "task_id": task_id}

    def _register_routes(self) -> None:
        app = self.app

        @app.middleware("http")
        async def verify_token(request: Request, call_next: Callable[[Request], Awaitable[Response]]) -> Response:
            error = self._authorization_error(request)
            if error:
                return JSONResponse({"detail": error}, status_code=401)
            return await call_next(request)

        @app.exception_handler(GPTServiceError)
        async def ai_error(request: Request, error: GPTServiceError) -> JSONResponse:
            return JSONResponse({"detail": str(error)}, status_code=502 if self.gpt_service.is_configured() else 503)

        @app.get("/", response_class=HTMLResponse)
        def console() -> HTMLResponse:
            return HTMLResponse(_CONSOLE, headers={
                "Cache-Control": "no-store",
                "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; "
                                           "script-src 'unsafe-inline'; connect-src 'self' ws: wss:; "
                                           "base-uri 'none'; frame-ancestors 'none'; form-action 'self'",
            })

        @app.get("/api/ping")
        def ping() -> Dict[str, Any]:
            config = self.config_manager.config
            return {"status": "ok", "app": "NovaIDM", "version": "1.0.0",
                    "pid": os.getpid(),
                    "active_downloads": sum(task.status in _ACTIVE for task in self.engine.get_all_tasks()),
                    "total_speed": float(self.engine.get_total_speed()),
                    "gpt_configured": self.gpt_service.is_configured(),
                    "gpt_model": config.gpt.model, "port": config.bridge_port}

        def queue_system_action(request: Request, background: BackgroundTasks,
                                callback: Callable[[], None] | None) -> Dict[str, str]:
            if not request.client or not _is_loopback(request.client.host):
                raise HTTPException(403, "此操作仅允许本机调用。")
            # The middleware validates supplied tokens. Here a token is mandatory.
            if not request.headers.get("X-NovaIDM-Token"):
                raise HTTPException(401, "此操作需要 NovaIDM 令牌。")
            if callback is None:
                raise HTTPException(503, "此操作当前不可用。")
            background.add_task(callback)
            return {"status": "ok"}

        @app.post("/api/system/shutdown")
        def shutdown(request: Request, background: BackgroundTasks) -> Dict[str, str]:
            return queue_system_action(request, background, self.on_shutdown_request)

        @app.post("/api/system/show")
        def show(request: Request, background: BackgroundTasks) -> Dict[str, str]:
            return queue_system_action(request, background, self.on_show_request)

        @app.get("/api/tasks")
        def tasks() -> Dict[str, Any]:
            return {"tasks": [task.to_dict() for task in self.engine.get_all_tasks()],
                    "total_speed": float(self.engine.get_total_speed())}

        @app.get("/api/config/extension")
        def extension_config() -> Dict[str, Any]:
            config = self.config_manager.config
            return {
                "intercept_extensions": config.intercept_extensions,
                "excluded_domains": config.excluded_domains,
                "min_intercept_size_mb": config.min_intercept_size_mb,
                "show_dialog": config.show_dialog_on_browser_capture,
            }

        @app.post("/api/downloads")
        def add_download(download: _DownloadRequest) -> Dict[str, Any]:
            data = download.engine_args()
            show_dialog = data.pop("show_dialog", self.config_manager.config.show_dialog_on_browser_capture)
            callback = self.on_browser_download_request
            if show_dialog and callback is not None:
                callback({**data, "ext": download.ext, "show_dialog": True})
                return {"status": "dialog_opened", "url": data["url"]}
            task = self.engine.add_task(**data)
            return {"status": "added", "task": task.to_dict()}

        @app.post("/api/downloads/batch")
        def add_batch(batch: _BatchRequest) -> Dict[str, Any]:
            entries = [item.engine_args() for item in batch.items]
            tasks = [self.engine.add_task(**entry, auto_start=batch.auto_start).to_dict() for entry in entries]
            return {"status": "added", "count": len(tasks), "tasks": tasks}

        @app.post("/api/tasks/{task_id}/pause")
        def pause(task_id: str) -> Dict[str, Any]:
            return self._task_action(task_id, self.engine.pause_task)

        @app.post("/api/tasks/{task_id}/resume")
        def resume(task_id: str) -> Dict[str, Any]:
            return self._task_action(task_id, self.engine.start_task)

        @app.post("/api/tasks/{task_id}/restart")
        def restart(task_id: str) -> Dict[str, Any]:
            return self._task_action(task_id, self.engine.restart_task)

        @app.post("/api/tasks/{task_id}/delete")
        def delete(task_id: str, delete_file: bool = False) -> Dict[str, Any]:
            return self._task_action(task_id, self.engine.delete_task, delete_file=delete_file)

        @app.post("/api/media/sniff")
        def record_media(source: _MediaRequest) -> Dict[str, Any]:
            items = source.media_items()
            if source.url:
                # Single-item senders may include arbitrary media metadata.
                raw_item = source.model_extra or {}
                items = [*items, {**raw_item, "url": source.url}]
            return {"status": "ok", "count": self._record_media(source, items)}

        @app.get("/api/media/sniff")
        def sniffed_media() -> List[Dict[str, Any]]:
            return self.get_sniffed_media()

        @app.post("/api/ai/recommend-media")
        async def recommend_media(source: _MediaRequest) -> Dict[str, Any]:
            return await self.gpt_service.pick_best_media(
                source.media_items(), page_title=source.page_title or "", page_url=source.page_url or "",
            )

        @app.post("/api/ai/rename")
        async def rename(payload: _RenameRequest) -> Dict[str, Any]:
            return await self.gpt_service.suggest_filename_and_category(**payload.model_dump(exclude_none=True))

        @app.post("/api/ai/extract-urls")
        async def extract(payload: _ExtractRequest) -> Dict[str, Any]:
            return await self.gpt_service.extract_and_audit_urls(payload.raw_text)

        @app.post("/api/ai/chat")
        async def chat(payload: _ChatRequest) -> Dict[str, Any]:
            message = (payload.user_text or payload.message or "").strip()
            if not message:
                raise HTTPException(422, "请输入消息。")
            return await self.gpt_service.assistant_turn(message, payload.history, payload.selected_task_id or "")

        app.add_api_websocket_route("/ws/events", self._websocket)


_CONSOLE = """<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>NovaIDM · 工作台</title>
<style>
  :root {
    color-scheme: light;
    --primary: #0075de;
    --primary-active: #005bab;
    --primary-tint: #edf5fd;
    --primary-border: #c2dff9;
    --canvas: #ffffff;
    --canvas-soft: #f6f5f4;
    --surface: #ffffff;
    --surface-hover: #efeeec;
    --ink: #111110;
    --ink-secondary: #31302e;
    --ink-muted: #615d59;
    --ink-faint: #a39e98;
    --hairline: #e6e6e6;
    --input-border: #dddddd;
    --track: #ecebe8;
    --green: #1aae39;
    --green-bg: #eaf7ec;
    --green-fg: #136c25;
    --orange-bg: #fdf1e8;
    --orange-fg: #793400;
    --purple-bg: #f5effd;
    --purple-fg: #391c57;
    --teal-bg: #e9f6f5;
    --teal-fg: #175c59;
    --danger-bg: #fdecec;
    --danger-fg: #9e2a25;
    --shadow-soft: 0 0.175px 1.04px rgba(0,0,0,.01), 0 0.8px 2.9px rgba(0,0,0,.02), 0 2px 7.8px rgba(0,0,0,.027), 0 4px 18px rgba(0,0,0,.04);
    font-family: Inter, -apple-system, BlinkMacSystemFont, "Segoe UI", "Microsoft YaHei UI", sans-serif;
    font-feature-settings: "lnum", "locl";
  }
  [data-theme="dark"] {
    color-scheme: dark;
    --primary: #2383e2;
    --primary-active: #1b6ec2;
    --primary-tint: #1b2b3d;
    --primary-border: #284c73;
    --canvas: #191919;
    --canvas-soft: #202020;
    --surface: #252525;
    --surface-hover: #2d2d2d;
    --ink: #f1f0ee;
    --ink-secondary: #d4d2ce;
    --ink-muted: #9b9a97;
    --ink-faint: #6f6d6a;
    --hairline: #2f2f2f;
    --input-border: #3c3c3c;
    --track: #2f2f2f;
    --green: #29b84a;
    --green-bg: #1c3424;
    --green-fg: #8ce09e;
    --orange-bg: #3b2b1d;
    --orange-fg: #f5c694;
    --purple-bg: #2d233b;
    --purple-fg: #d6b6f6;
    --teal-bg: #1b3332;
    --teal-fg: #7fd6d2;
    --danger-bg: #3b2324;
    --danger-fg: #f7a8a4;
    --shadow-soft: 0 2px 12px rgba(0,0,0,.28);
  }
  * { box-sizing: border-box; }
  body { margin: 0; background: var(--canvas-soft); color: var(--ink); font-size: 15px; line-height: 1.45; }
  .nav {
    position: sticky; top: 0; z-index: 10;
    display: flex; align-items: center; justify-content: space-between; gap: 12px;
    padding: 12px clamp(16px, 4vw, 40px);
    background: var(--canvas); border-bottom: 1px solid var(--hairline);
  }
  .brand { display: flex; align-items: center; gap: 10px; }
  .mark {
    width: 28px; height: 28px; border-radius: 6px;
    display: grid; place-items: center;
    background: var(--ink); color: var(--canvas);
    font-weight: 700; font-size: 14px; letter-spacing: -0.02em;
  }
  .brand-name { font-size: 16px; font-weight: 700; letter-spacing: -0.02em; }
  .brand-sub { font-size: 12px; color: var(--ink-muted); font-weight: 500; }
  .nav-right { display: flex; align-items: center; gap: 10px; }
  .pill {
    display: inline-flex; align-items: center; gap: 6px;
    padding: 4px 10px; border-radius: 9999px;
    font-size: 12px; font-weight: 600;
    background: var(--canvas-soft); color: var(--ink-secondary);
    border: 1px solid var(--hairline); white-space: nowrap;
  }
  .pill.online { background: var(--green-bg); color: var(--green-fg); border-color: transparent; }
  .dot { width: 7px; height: 7px; border-radius: 50%; background: var(--ink-faint); }
  .pill.online .dot { background: var(--green); }
  main { max-width: 1200px; margin: 0 auto; padding: clamp(20px, 4vw, 36px) clamp(16px, 4vw, 40px); }
  .page-head { display: flex; align-items: flex-end; justify-content: space-between; gap: 16px; flex-wrap: wrap; margin-bottom: 20px; }
  h1 { margin: 0; font-size: 28px; font-weight: 700; letter-spacing: -0.03em; line-height: 1.15; }
  .subtitle { margin: 4px 0 0; font-size: 14px; color: var(--ink-muted); }
  #notices { min-height: 20px; margin: 0 0 12px; font-size: 13px; color: var(--danger-fg); }
  .panels { display: grid; grid-template-columns: minmax(0, 1.55fr) minmax(0, 1fr); gap: 20px; align-items: start; }
  .card {
    background: var(--surface); border: 1px solid var(--hairline);
    border-radius: 12px; padding: 20px; box-shadow: var(--shadow-soft);
  }
  .card-head { display: flex; align-items: center; justify-content: space-between; gap: 10px; margin-bottom: 14px; flex-wrap: wrap; }
  h2 { margin: 0; font-size: 17px; font-weight: 700; letter-spacing: -0.015em; }
  .filters { display: flex; gap: 4px; flex-wrap: wrap; margin-top: 12px; }
  .chip {
    padding: 4px 11px; border-radius: 9999px; border: 1px solid transparent;
    background: transparent; color: var(--ink-muted); font-size: 12.5px; font-weight: 500; cursor: pointer;
  }
  .chip:hover { background: var(--canvas-soft); color: var(--ink); }
  .chip.active { background: var(--primary-tint); color: var(--primary); border-color: var(--primary-border); font-weight: 600; }
  form { display: flex; align-items: center; gap: 8px; }
  input, button { font: inherit; }
  input {
    min-width: 0; flex: 1; padding: 7px 10px; font-size: 14px;
    background: var(--surface); color: var(--ink);
    border: 1px solid var(--input-border); border-radius: 4px; outline: none;
  }
  input:focus { border-color: var(--primary); box-shadow: var(--shadow-soft); }
  input::placeholder { color: var(--ink-faint); }
  button {
    padding: 6px 14px; border-radius: 8px; font-size: 13.5px; font-weight: 500;
    border: 1px solid var(--hairline); background: var(--surface); color: var(--ink-secondary);
    cursor: pointer; white-space: nowrap; transition: background .12s ease, transform .08s ease;
  }
  button:hover:enabled { background: var(--surface-hover); color: var(--ink); }
  button:active:enabled { transform: scale(.98); }
  button.primary {
    background: var(--primary); color: #ffffff; border-color: var(--primary);
    border-radius: 9999px; padding: 7px 18px; font-weight: 600;
  }
  button.primary:hover:enabled { background: var(--primary-active); border-color: var(--primary-active); color: #ffffff; }
  button.ghost { border-color: transparent; background: transparent; padding: 5px 10px; }
  button.danger-btn { color: var(--danger-fg); }
  button.danger-btn:hover:enabled { background: var(--danger-bg); }
  button:disabled { opacity: .55; cursor: wait; }
  #tasks { margin-top: 10px; }
  .task {
    display: flex; align-items: center; justify-content: space-between; gap: 14px;
    padding: 13px 4px; border-top: 1px solid var(--hairline);
  }
  .task-main { min-width: 0; flex: 1; }
  .task-title { font-size: 14.5px; font-weight: 600; color: var(--ink); overflow-wrap: anywhere; }
  .task-meta { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; margin-top: 5px; font-size: 12.5px; color: var(--ink-muted); }
  .tag {
    display: inline-flex; align-items: center; padding: 2px 8px; border-radius: 5px;
    font-size: 11.5px; font-weight: 600; background: var(--canvas-soft); color: var(--ink-muted);
  }
  .tag.downloading, .tag.probing { background: var(--primary-tint); color: var(--primary); }
  .tag.completed { background: var(--green-bg); color: var(--green-fg); }
  .tag.merging { background: var(--purple-bg); color: var(--purple-fg); }
  .tag.queued { background: var(--teal-bg); color: var(--teal-fg); }
  .tag.scheduled { background: var(--orange-bg); color: var(--orange-fg); }
  .tag.error { background: var(--danger-bg); color: var(--danger-fg); }
  .bar-row { display: flex; align-items: center; gap: 10px; margin-top: 8px; }
  .bar-track { flex: 1; height: 6px; border-radius: 9999px; background: var(--track); overflow: hidden; }
  .bar-fill { height: 100%; border-radius: 9999px; background: var(--primary); transition: width .2s ease; }
  .bar-fill.completed { background: var(--green); }
  .bar-pct { font-size: 12px; font-weight: 600; color: var(--ink-muted); font-variant-numeric: tabular-nums; min-width: 42px; text-align: right; }
  .task-actions { display: flex; gap: 6px; flex-shrink: 0; }
  .empty {
    margin-top: 10px; padding: 32px 18px; text-align: center;
    background: var(--canvas-soft); border: 1px solid var(--hairline);
    border-radius: 12px; color: var(--ink-muted); font-size: 14px;
  }
  #messages {
    display: grid; align-content: start; gap: 10px;
    min-height: 220px; max-height: 440px; overflow: auto; padding: 4px 2px 14px;
  }
  .message {
    max-width: 92%; padding: 10px 13px; border-radius: 10px; font-size: 14px;
    line-height: 1.5; white-space: pre-wrap; overflow-wrap: anywhere; margin: 0;
    border: 1px solid var(--hairline); background: var(--surface); color: var(--ink-secondary);
  }
  .message.user { justify-self: end; background: var(--canvas-soft); color: var(--ink); }
  .ai-welcome {
    padding: 14px; border-radius: 10px; background: var(--canvas-soft);
    border: 1px solid var(--hairline); font-size: 13.5px; color: var(--ink-muted);
  }
  .ai-welcome strong { display: block; color: var(--ink); margin-bottom: 4px; }
  @media (max-width: 820px) { .panels { grid-template-columns: 1fr; } }
</style>
</head>
<body>
<nav class="nav">
  <div class="brand">
    <div class="mark">N</div>
    <div>
      <div class="brand-name">NovaIDM</div>
      <div class="brand-sub">本地 Web 控制台</div>
    </div>
  </div>
  <div class="nav-right">
    <span id="connection" class="pill" role="status"><span class="dot"></span><span id="conn-text">连接中…</span></span>
    <button id="theme-toggle" class="ghost" type="button" aria-label="切换主题">☾ 深色</button>
  </div>
</nav>
<main>
  <div class="page-head">
    <div>
      <h1>下载工作台</h1>
      <p class="subtitle">实时查看多线程分片下载进度，或使用内置 AI 助手管理任务。</p>
    </div>
  </div>
  <p id="notices" role="alert"></p>
  <div class="panels">
    <section class="card">
      <div class="card-head">
        <h2>下载任务</h2>
        <span id="task-count" class="brand-sub">0 项任务</span>
      </div>
      <form id="download-form">
        <input id="download-link" type="url" required aria-label="下载链接" placeholder="粘贴 HTTP / HTTPS 下载链接…">
        <button class="primary" type="submit">+ 添加</button>
      </form>
      <div class="filters" role="tablist" aria-label="状态筛选">
        <button class="chip active" type="button" data-filter="all">全部</button>
        <button class="chip" type="button" data-filter="active">下载中</button>
        <button class="chip" type="button" data-filter="paused">已暂停</button>
        <button class="chip" type="button" data-filter="completed">已完成</button>
      </div>
      <div id="tasks"></div>
    </section>
    <section class="card">
      <div class="card-head">
        <h2>✦ NovaIDM AI</h2>
      </div>
      <div id="messages" role="log" aria-label="对话">
        <div class="ai-welcome">
          <strong>有什么可以帮你？</strong>
          可以直接说「暂停所有任务」「查看当前下载状态」或粘贴链接进行审查。
        </div>
      </div>
      <form id="chat-form">
        <input id="question" required aria-label="消息" placeholder="向 AI 助手提问或下达指令…">
        <button class="primary" type="submit">发送</button>
      </form>
    </section>
  </div>
</main>
<script>
  const get = id => document.getElementById(id);
  const statuses = {queued:"排队中", probing:"探测中", downloading:"下载中", merging:"合并中",
    paused:"已暂停", completed:"已完成", error:"失败", scheduled:"已计划"};
  const conversation = [];
  let connected = false, speed = 0, refreshTimer = null, retryDelay = 1000;
  let allTasks = [], activeFilter = "all";

  function formatSpeed(bps) {
    if (bps >= 1024 * 1024) return (bps / 1024 / 1024).toFixed(2) + " MB/s";
    if (bps >= 1024) return (bps / 1024).toFixed(1) + " KB/s";
    return Math.round(bps) + " B/s";
  }

  function applyTheme(theme) {
    document.documentElement.dataset.theme = theme;
    get("theme-toggle").textContent = theme === "dark" ? "☀ 浅色" : "☾ 深色";
    try { localStorage.setItem("novaidm_theme", theme); } catch {}
  }
  get("theme-toggle").addEventListener("click", () => {
    applyTheme(document.documentElement.dataset.theme === "dark" ? "light" : "dark");
  });
  try {
    const saved = localStorage.getItem("novaidm_theme");
    if (saved === "dark" || saved === "light") applyTheme(saved);
  } catch {}

  document.querySelectorAll(".chip").forEach(btn => {
    btn.addEventListener("click", () => {
      activeFilter = btn.dataset.filter;
      document.querySelectorAll(".chip").forEach(c => c.classList.toggle("active", c === btn));
      renderTaskList();
    });
  });

  async function request(path, data) {
    const options = data === undefined ? {} : {
      method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify(data)
    };
    const response = await fetch(path, options);
    const body = await response.json();
    if (!response.ok) {
      throw new Error(typeof body.detail === "string" ? body.detail : "操作失败 (" + response.status + ")");
    }
    return body;
  }

  function showConnection() {
    const pill = get("connection");
    pill.classList.toggle("online", connected);
    get("conn-text").textContent = connected ? "实时在线 · " + formatSpeed(speed) : "正在重新连接…";
  }

  function renderTask(task) {
    const row = document.createElement("div");
    row.className = "task";
    const main = document.createElement("div");
    main.className = "task-main";
    const name = document.createElement("div");
    name.className = "task-title";
    name.textContent = task.filename;
    const meta = document.createElement("div");
    meta.className = "task-meta";
    const tag = document.createElement("span");
    tag.className = "tag " + task.status;
    tag.textContent = statuses[task.status] || task.status;
    meta.append(tag);
    if (task.speed > 0) {
      const sp = document.createElement("span");
      sp.textContent = formatSpeed(task.speed);
      meta.append(sp);
    }
    const barRow = document.createElement("div");
    barRow.className = "bar-row";
    const track = document.createElement("div");
    track.className = "bar-track";
    const fill = document.createElement("div");
    fill.className = "bar-fill" + (task.status === "completed" ? " completed" : "");
    fill.style.width = Math.max(0, Math.min(100, task.progress)) + "%";
    track.append(fill);
    const pct = document.createElement("span");
    pct.className = "bar-pct";
    pct.textContent = task.progress.toFixed(1) + "%";
    barRow.append(track, pct);
    main.append(name, meta, barRow);

    const actions = document.createElement("div");
    actions.className = "task-actions";
    if (task.status !== "completed") {
      const action = ["paused", "error"].includes(task.status) ? "resume" : "pause";
      const btn = document.createElement("button");
      btn.type = "button";
      btn.textContent = action === "pause" ? "暂停" : "继续";
      btn.onclick = () => operate(btn, async () => {
        await request("/api/tasks/" + encodeURIComponent(task.id) + "/" + action, {});
        scheduleRefresh();
      });
      actions.append(btn);
    }
    const del = document.createElement("button");
    del.type = "button";
    del.className = "ghost danger-btn";
    del.textContent = "移除";
    del.onclick = () => operate(del, async () => {
      await request("/api/tasks/" + encodeURIComponent(task.id) + "/delete", {});
      scheduleRefresh();
    });
    actions.append(del);
    row.append(main, actions);
    return row;
  }

  function renderTaskList() {
    const filtered = allTasks.filter(t => {
      if (activeFilter === "active") return ["downloading","probing","merging","queued","scheduled"].includes(t.status);
      if (activeFilter === "paused") return t.status === "paused";
      if (activeFilter === "completed") return t.status === "completed";
      return true;
    });
    get("task-count").textContent = filtered.length + " 项任务";
    if (!filtered.length) {
      const empty = document.createElement("div");
      empty.className = "empty";
      empty.textContent = allTasks.length ? "当前筛选下暂无匹配任务" : "暂无下载任务，在上方粘贴链接即可开始。";
      get("tasks").replaceChildren(empty);
      return;
    }
    get("tasks").replaceChildren(...filtered.map(renderTask));
  }

  async function refreshTasks() {
    const result = await request("/api/tasks");
    speed = result.total_speed;
    allTasks = result.tasks;
    showConnection();
    renderTaskList();
  }

  function scheduleRefresh() {
    if (refreshTimer !== null) return;
    refreshTimer = setTimeout(async () => {
      try { await refreshTasks(); }
      catch (error) { get("notices").textContent = error.message; }
      finally { refreshTimer = null; }
    }, 350);
  }

  async function operate(button, operation) {
    button.disabled = true;
    get("notices").textContent = "";
    try { await operation(); }
    catch (error) { get("notices").textContent = error.message; }
    finally { button.disabled = false; }
  }

  function addMessage(role, text) {
    const thread = get("messages");
    const welcome = thread.querySelector(".ai-welcome");
    if (welcome) welcome.remove();
    const message = document.createElement("p");
    message.className = "message " + role;
    message.textContent = text;
    thread.append(message);
    thread.scrollTop = thread.scrollHeight;
    return message;
  }

  get("download-form").addEventListener("submit", event => {
    event.preventDefault();
    const input = get("download-link");
    operate(event.submitter, async () => {
      await request("/api/downloads", {url: input.value.trim(), show_dialog: false});
      input.value = "";
      scheduleRefresh();
    });
  });

  get("chat-form").addEventListener("submit", event => {
    event.preventDefault();
    const input = get("question");
    const text = input.value.trim();
    if (!text) return;
    operate(event.submitter, async () => {
      const message = addMessage("user", text);
      input.value = "";
      try {
        const result = await request("/api/ai/chat", {user_text: text, history: conversation.slice(-24)});
        conversation.push({role: "user", content: text}, {role: "assistant", content: result.reply});
        addMessage("assistant", result.reply);
        scheduleRefresh();
      } catch (error) {
        message.remove();
        if (!input.value) input.value = text;
        throw error;
      }
    });
  });

  function connect() {
    const socket = new WebSocket((location.protocol === "https:" ? "wss://" : "ws://") + location.host + "/ws/events");
    socket.onopen = () => {
      connected = true;
      retryDelay = 1000;
      showConnection();
      scheduleRefresh();
    };
    socket.onmessage = event => {
      const update = JSON.parse(event.data);
      if (update.event === "stats_tick") {
        speed = update.data.total_speed;
        showConnection();
      } else if (update.event.startsWith("task_")) scheduleRefresh();
    };
    socket.onclose = () => {
      connected = false;
      showConnection();
      setTimeout(connect, retryDelay);
      retryDelay = Math.min(retryDelay * 2, 10000);
    };
  }

  scheduleRefresh();
  connect();
</script>
</body>
</html>
"""
