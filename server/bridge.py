"""FastAPI bridge for NovaIDM's desktop app, browser extension, and Web Console."""

from __future__ import annotations

import asyncio
import json
import logging
import mimetypes
import os
import re
import secrets
import subprocess
import sys
import threading
import time
from collections import OrderedDict, deque
from contextlib import asynccontextmanager
from copy import deepcopy
from dataclasses import asdict
from ipaddress import ip_address
from pathlib import Path
from types import SimpleNamespace
from typing import Any, AsyncIterator, Awaitable, Callable, Dict, List, Optional
from urllib.parse import urlsplit

import uvicorn
from fastapi import FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.background import BackgroundTasks
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response, StreamingResponse
from pydantic import BaseModel, ConfigDict, Field
from starlette.requests import HTTPConnection

# The desktop launcher imports server and core as top-level packages.
if __package__ == "server":
    from core import windows_integration
    from core.batch import extract_urls_from_text, grab_links_from_webpage
    from core.categories import detect_category, infer_filename_from_headers_or_url, sanitize_filename
    from core.config import CategoryRule, ConfigManager, GPTConfig, _DEFAULT_INTERCEPT_EXTENSIONS
    from core.downloader import DownloadEngine, compute_file_hashes, find_ffmpeg
    from core.gpt_client import GPTService, GPTServiceError
else:
    from ..core import windows_integration
    from ..core.batch import extract_urls_from_text, grab_links_from_webpage
    from ..core.categories import detect_category, infer_filename_from_headers_or_url, sanitize_filename
    from ..core.config import CategoryRule, ConfigManager, GPTConfig, _DEFAULT_INTERCEPT_EXTENSIONS
    from ..core.downloader import DownloadEngine, compute_file_hashes, find_ffmpeg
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
    speed_limit_kbps: int | None = Field(default=None, ge=0)
    schedule_at: str | None = None
    ai_risk_note: str | None = None
    extra_headers: Dict[str, str] | None = None
    auto_start: bool | None = None
    show_dialog: bool | None = None


class _ProbeRequest(BaseModel):
    url: str
    referer: str = ""
    cookies: str = ""
    user_agent: str = ""
    extra_headers: Dict[str, str] | None = None


class _SpeedLimitRequest(BaseModel):
    speed_limit_kbps: int = Field(ge=0)


class _ScheduleRequest(BaseModel):
    schedule_at: str = ""


class _TaskRenameRequest(BaseModel):
    filename: str
    category: str = ""


class _GrabWebpageRequest(BaseModel):
    url: str
    extensions: List[str] = Field(default_factory=list)


class _GPTDraftRequest(BaseModel):
    enabled: bool | None = None
    provider: str | None = None
    base_url: str | None = None
    api_key: str | None = None
    model: str | None = None
    temperature: float | None = None
    timeout: int | None = None
    auto_ai_rename: bool | None = None
    system_prompt: str | None = None


def _app_base_dir() -> Path:
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        return Path(sys._MEIPASS)
    return Path(__file__).resolve().parents[1]


def _web_dist_dir() -> Path:
    return _app_base_dir() / "web" / "dist"


def _extension_dir() -> Path:
    if getattr(sys, "frozen", False):
        portable = Path(sys.executable).resolve().parent / "extension"
        if portable.is_dir():
            return portable
    return _app_base_dir() / "extension"


def _open_local_path(path: Path) -> None:
    if not path.exists():
        raise HTTPException(404, f"路径不存在：{path}")
    try:
        if os.name == "nt":
            os.startfile(str(path.resolve()))
        elif sys.platform == "darwin":
            subprocess.Popen(["open", str(path.resolve())])
        else:
            subprocess.Popen(["xdg-open", str(path.resolve())])
    except OSError as exc:
        raise HTTPException(500, f"无法打开路径：{exc}") from exc


def _reveal_local_path(file_path: Path, save_dir: Path) -> None:
    target = file_path if file_path.exists() else save_dir
    if not target.exists():
        raise HTTPException(404, f"路径不存在：{target}")
    try:
        if os.name == "nt":
            if file_path.exists():
                subprocess.Popen(["explorer", "/select,", str(file_path.resolve())])
            else:
                os.startfile(str(save_dir.resolve()))
        elif sys.platform == "darwin":
            subprocess.Popen(["open", "-R", str(target.resolve())])
        else:
            subprocess.Popen(["xdg-open", str(save_dir.resolve())])
    except OSError as exc:
        raise HTTPException(500, f"无法在文件管理器中定位：{exc}") from exc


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
        self._popup_lock = threading.Lock()
        self._pending_popups: OrderedDict[str, dict] = OrderedDict()
        self._media: OrderedDict[
            tuple[int | str | None, str], tuple[float, Dict[str, Dict[str, Any]]]
        ] = OrderedDict()
        self._subscribers: set[asyncio.Queue[Dict[str, Any]]] = set()
        self._ws_loop: asyncio.AbstractEventLoop | None = None
        self._task_speed_histories: Dict[str, deque[float]] = {}
        self.app = FastAPI(title="NovaIDM", version="1.0.0", lifespan=self._lifespan,
                           docs_url=None, redoc_url=None, openapi_url=None)
        self._register_routes()
        self.app.add_middleware(CORSMiddleware, allow_origins=["*"],
                                allow_methods=["*"], allow_headers=["*"])

    def discard_popup(self, popup_id: str) -> None:
        with self._popup_lock:
            self._pending_popups.pop(popup_id, None)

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
        self._ws_loop = loop

        def on_event(event: str, payload: Dict[str, Any]) -> None:
            self._record_speed_sample(event, payload)
            loop.call_soon_threadsafe(self._broadcast, {"event": event, "data": payload})

        self.engine.add_listener(on_event)
        try:
            yield
        finally:
            self.engine.remove_listener(on_event)
            self._ws_loop = None
            self._subscribers.clear()

    def _record_speed_sample(self, event: str, payload: Dict[str, Any]) -> None:
        if event == "task_deleted":
            self._task_speed_histories.pop(str(payload.get("id") or ""), None)
            return
        if event == "stats_tick":
            for task in self.engine.get_all_tasks():
                if task.status in _ACTIVE:
                    self._task_speed_histories.setdefault(task.id, deque(maxlen=60)).append(float(task.speed))
                elif task.id in self._task_speed_histories and self._task_speed_histories[task.id][-1] != 0.0:
                    self._task_speed_histories[task.id].append(0.0)
        elif event in ("task_progress", "task_updated") and payload.get("id"):
            tid = str(payload["id"])
            status = payload.get("status", "")
            speed = float(payload.get("speed") or 0.0)
            if status in _ACTIVE:
                self._task_speed_histories.setdefault(tid, deque(maxlen=60)).append(speed)

    def broadcast_event(self, event: str, data: Dict[str, Any]) -> None:
        """Thread-safe broadcast of custom UI/shell events over /ws/events."""
        message = {"event": event, "data": data}
        loop = self._ws_loop
        if loop is not None and loop.is_running():
            try:
                loop.call_soon_threadsafe(self._broadcast, message)
                return
            except RuntimeError:
                pass
        self._broadcast(message)

    def _broadcast(self, event: Dict[str, Any]) -> None:
        for queue in tuple(self._subscribers):
            if queue.full():
                try:
                    queue.get_nowait()
                except asyncio.QueueEmpty:
                    pass
            try:
                queue.put_nowait(event)
            except asyncio.QueueFull:
                pass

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
        def console() -> Response:
            dist_index = _web_dist_dir() / "index.html"
            if dist_index.is_file():
                return HTMLResponse(
                    dist_index.read_text(encoding="utf-8"),
                    headers={
                        "Cache-Control": "no-store",
                        "Content-Security-Policy": (
                            "default-src 'self'; style-src 'self' 'unsafe-inline'; "
                            "script-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; "
                            "font-src 'self' data:; connect-src 'self' ws: wss:; "
                            "base-uri 'self'; frame-ancestors 'none'"
                        ),
                    },
                )
            return HTMLResponse(_CONSOLE, headers={
                "Cache-Control": "no-store",
                "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; "
                                           "script-src 'unsafe-inline'; connect-src 'self' ws: wss:; "
                                           "base-uri 'none'; frame-ancestors 'none'; form-action 'self'",
            })

        @app.get("/assets/{asset_path:path}")
        def web_assets(asset_path: str) -> Response:
            base = (_web_dist_dir() / "assets").resolve()
            target = (base / asset_path).resolve()
            try:
                target.relative_to(base)
            except ValueError as exc:
                raise HTTPException(404, "资源不存在。") from exc
            if not target.is_file():
                raise HTTPException(404, "资源不存在。")
            media_type, _ = mimetypes.guess_type(str(target))
            return FileResponse(target, media_type=media_type or "application/octet-stream")

        @app.get("/api/ping")
        def ping() -> Dict[str, Any]:
            config = self.config_manager.config
            return {"status": "ok", "app": "NovaIDM", "version": "1.0.0",
                    "pid": os.getpid(),
                    "active_downloads": sum(task.status in _ACTIVE for task in self.engine.get_all_tasks()),
                    "total_speed": float(self.engine.get_total_speed()),
                    "gpt_configured": self.gpt_service.is_configured(),
                    "gpt_model": config.gpt.model, "port": config.bridge_port}

        def require_local_system(request: Request, *, allow_web_ui: bool = False) -> None:
            if not request.client or not _is_loopback(request.client.host):
                raise HTTPException(403, "此操作仅允许本机调用。")
            origin = request.headers.get("Origin")
            same_origin = origin == f"{request.url.scheme}://{request.url.netloc}"
            if not request.headers.get("X-NovaIDM-Token") and not (allow_web_ui and same_origin):
                raise HTTPException(401, "此操作需要 NovaIDM 令牌。")

        def require_system_callback(callback: Callable[[], None] | None) -> Callable[[], None]:
            if callback is None:
                raise HTTPException(503, "此操作当前不可用。")
            return callback

        @app.post("/api/system/shutdown")
        def shutdown(request: Request, background: BackgroundTasks) -> Dict[str, str]:
            require_local_system(request)
            background.add_task(require_system_callback(self.on_shutdown_request))
            return {"status": "ok"}

        @app.post("/api/system/show")
        def show(request: Request) -> Dict[str, str]:
            require_local_system(request)
            callback = require_system_callback(self.on_show_request)
            try:
                callback()
            except OSError as exc:
                raise HTTPException(503, "无法打开 NovaIDM 窗口。") from exc
            return {"status": "ok"}

        @app.post("/api/system/native-messaging/register")
        def register_native_host(request: Request) -> Dict[str, Any]:
            require_local_system(request, allow_web_ui=True)
            try:
                return windows_integration.register_native_messaging(self.config_manager.config.extra_extension_ids)
            except (OSError, ValueError) as exc:
                raise HTTPException(500, f"无法注册浏览器自动唤醒：{exc}") from exc

        @app.post("/api/system/native-messaging/unregister")
        def unregister_native_host(request: Request) -> Dict[str, Any]:
            require_local_system(request, allow_web_ui=True)
            try:
                status = windows_integration.unregister_native_messaging()
                cfg = deepcopy(self.config_manager.config)
                if cfg.auto_register_native_host:
                    cfg.auto_register_native_host = False
                    self.config_manager.save(cfg)
                return status
            except OSError as exc:
                raise HTTPException(500, f"无法取消注册浏览器自动唤醒：{exc}") from exc

        @app.get("/api/tasks")
        def tasks() -> Dict[str, Any]:
            return {"tasks": [task.to_dict() for task in self.engine.get_all_tasks()],
                    "total_speed": float(self.engine.get_total_speed())}

        @app.post("/api/tasks/pause-all")
        def pause_all() -> Dict[str, Any]:
            return {"status": "ok", "count": int(self.engine.pause_all())}

        @app.post("/api/tasks/resume-all")
        def resume_all() -> Dict[str, Any]:
            return {"status": "ok", "count": int(self.engine.resume_all())}

        @app.post("/api/tasks/probe")
        async def probe_task(payload: _ProbeRequest) -> Dict[str, Any]:
            url = payload.url.strip()
            if not _is_http_url(url):
                raise HTTPException(422, "需要有效的 HTTP 或 HTTPS 下载链接。")
            info = await self.engine.probe_url(
                url,
                referer=payload.referer.strip(),
                cookies=payload.cookies.strip(),
                user_agent=payload.user_agent.strip(),
                extra_headers=payload.extra_headers,
            )
            info.pop("magic_bytes", None)
            category = info.get("category") or "General"
            try:
                info["save_dir"] = self.config_manager.config.get_save_dir_for_category(category)
            except OSError:
                info["save_dir"] = self.config_manager.config.download_dir
            return info

        @app.get("/api/tasks/{task_id}")
        def task_detail(task_id: str) -> Dict[str, Any]:
            task = self.engine.get_task(task_id)
            if task is None:
                raise HTTPException(404, "未找到任务。")
            history = list(self._task_speed_histories.get(task_id, ()))
            if not history and task.speed > 0:
                history = [float(task.speed)]
            return {
                "task": task.to_dict(),
                "speed_history": history,
                "global_speed_history": [
                    {"ts": ts, "speed": spd} for ts, spd in self.engine.get_speed_history()[-60:]
                ],
            }

        @app.post("/api/tasks/{task_id}/speed-limit")
        def task_speed_limit(task_id: str, payload: _SpeedLimitRequest) -> Dict[str, Any]:
            task = self.engine.get_task(task_id)
            if task is None:
                raise HTTPException(404, "未找到任务。")
            self.engine.set_task_speed_limit(task_id, payload.speed_limit_kbps)
            return {"status": "ok", "task": task.to_dict()}

        @app.post("/api/tasks/{task_id}/schedule")
        def task_schedule(task_id: str, payload: _ScheduleRequest) -> Dict[str, Any]:
            task = self.engine.get_task(task_id)
            if task is None:
                raise HTTPException(404, "未找到任务。")
            if task.status in _ACTIVE or task.status == "completed":
                raise HTTPException(409, "活动或已完成任务无法修改计划时间。")
            schedule_at = payload.schedule_at.strip()
            task.schedule_at = schedule_at
            task.status = "scheduled" if schedule_at else "paused"
            self.engine.db.upsert_task(task)
            self.engine._emit("task_updated", task.to_dict())
            return {"status": "ok", "task": task.to_dict()}

        @app.post("/api/tasks/{task_id}/rename")
        def task_rename(task_id: str, payload: _TaskRenameRequest) -> Dict[str, Any]:
            task = self.engine.get_task(task_id)
            if task is None:
                raise HTTPException(404, "未找到任务。")
            if task.status in _ACTIVE or task.status == "queued":
                raise HTTPException(409, "请先暂停任务后再重命名。")
            new_name = sanitize_filename(payload.filename.strip())
            if not new_name:
                raise HTTPException(422, "文件名不能为空。")
            if not self.engine.rename_task_file(task_id, new_name, payload.category.strip()):
                raise HTTPException(409, "无法重命名任务（目标文件名可能已存在）。")
            return {"status": "ok", "task": task.to_dict()}

        @app.post("/api/tasks/{task_id}/hash")
        async def task_hash(task_id: str) -> Dict[str, Any]:
            task = self.engine.get_task(task_id)
            if task is None:
                raise HTTPException(404, "未找到任务。")
            if task.status != "completed" or not task.file_path.exists():
                raise HTTPException(409, "仅支持计算已完成且存在本地文件的任务校验和。")
            hashes = await asyncio.to_thread(compute_file_hashes, task.file_path)
            task.md5 = hashes["md5"]
            task.sha256 = hashes["sha256"]
            self.engine.db.upsert_task(task)
            self.engine._emit("task_updated", task.to_dict())
            return {"status": "ok", **hashes}

        @app.post("/api/tasks/{task_id}/open")
        def task_open(task_id: str) -> Dict[str, str]:
            task = self.engine.get_task(task_id)
            if task is None:
                raise HTTPException(404, "未找到任务。")
            if task.status != "completed":
                raise HTTPException(409, "任务尚未完成。")
            _open_local_path(task.file_path)
            return {"status": "ok"}

        @app.post("/api/tasks/{task_id}/reveal")
        def task_reveal(task_id: str) -> Dict[str, str]:
            task = self.engine.get_task(task_id)
            if task is None:
                raise HTTPException(404, "未找到任务。")
            _reveal_local_path(task.file_path, Path(task.save_dir))
            return {"status": "ok"}

        @app.post("/api/queue/start")
        async def queue_start() -> Dict[str, Any]:
            count = 0
            for task in self.engine.get_all_tasks():
                if task.status == "paused":
                    task.status = "scheduled" if task.schedule_at else "queued"
                    self.engine.db.upsert_task(task)
                    self.engine._emit("task_updated", task.to_dict())
                    count += 1
            self.engine.submit_coro(self.engine._dispatch_queue())
            return {"status": "ok", "count": count}

        @app.post("/api/queue/stop")
        def queue_stop() -> Dict[str, Any]:
            tasks_list = self.engine.get_all_tasks()
            waiting = [t.id for t in tasks_list if t.status in ("queued", "scheduled")]
            active = [t.id for t in tasks_list if t.status in _ACTIVE]
            for tid in waiting + active:
                self.engine.pause_task(tid)
            return {"status": "ok", "count": len(waiting) + len(active)}

        def _serialize_config() -> Dict[str, Any]:
            cfg = self.config_manager.config
            data = asdict(cfg)
            data["ffmpeg_detected"] = find_ffmpeg(cfg.ffmpeg_path) or ""
            data["extension_dir"] = str(_extension_dir())
            data["gpt_configured"] = self.gpt_service.is_configured()
            data["default_intercept_extensions"] = _DEFAULT_INTERCEPT_EXTENSIONS.split()
            data["autostart_enabled"] = (
                windows_integration.get_autostart_status() if windows_integration.winreg is not None else cfg.start_on_boot
            )
            data["native_messaging_status"] = windows_integration.get_native_messaging_status()
            return data

        @app.get("/api/config")
        def get_config(request: Request) -> Dict[str, Any]:
            if request.headers.get("Origin") and not request.headers.get("X-NovaIDM-Token"):
                require_local_system(request, allow_web_ui=True)
            return _serialize_config()

        @app.post("/api/config")
        @app.put("/api/config")
        async def update_config(request: Request) -> Dict[str, Any]:
            try:
                body = await request.json()
            except Exception as exc:
                raise HTTPException(422, "无效的 JSON 配置。") from exc
            if not isinstance(body, dict):
                raise HTTPException(422, "配置内容必须是 JSON 对象。")
            old = self.config_manager.config
            cfg = deepcopy(old)
            integration_keys = {"start_on_boot", "auto_register_native_host", "extra_extension_ids"}
            if integration_keys.intersection(body):
                require_local_system(request, allow_web_ui=True)
            for key in ("start_on_boot", "auto_register_native_host"):
                if key in body:
                    if not isinstance(body[key], bool):
                        raise HTTPException(422, f"{key} 必须为布尔值。")
                    setattr(cfg, key, body[key])
            if "extra_extension_ids" in body:
                try:
                    cfg.extra_extension_ids = windows_integration.normalize_extension_ids(body["extra_extension_ids"])
                except ValueError as exc:
                    raise HTTPException(422, str(exc)) from exc

            gpt_raw = body.get("gpt")
            if isinstance(gpt_raw, dict):
                base_url = str(gpt_raw.get("base_url", cfg.gpt.base_url) or "").strip()
                if base_url and not _is_http_url(base_url):
                    raise HTTPException(422, "请输入有效的 GPT Base URL。")
                for k, v in gpt_raw.items():
                    if k in GPTConfig.__dataclass_fields__:
                        setattr(cfg.gpt, k, v)
                cfg.gpt.base_url = base_url

            cats_raw = body.get("categories")
            if isinstance(cats_raw, list):
                new_rules: List[CategoryRule] = []
                for entry in cats_raw:
                    if not isinstance(entry, dict) or not entry.get("key"):
                        continue
                    key = str(entry["key"]).strip()
                    save_dir = str(entry.get("save_dir") or "").strip()
                    if not save_dir:
                        raise HTTPException(422, f"分类「{entry.get('name') or key}」的保存目录不能为空。")
                    prev = old.get_category_rule(key)
                    new_rules.append(CategoryRule(
                        key=key,
                        name=str(entry.get("name") or key).strip(),
                        extensions=" ".join(
                            ext.lstrip(".") for ext in re.split(r"[,，\s]+", str(entry.get("extensions") or "").lower()) if ext.lstrip(".")
                        ),
                        save_dir=save_dir,
                        use_last_save_dir=bool(entry.get("use_last_save_dir", False)),
                        last_save_dir=prev.last_save_dir if prev else str(entry.get("last_save_dir") or ""),
                        builtin=bool(entry.get("builtin", prev.builtin if prev else False)),
                    ))
                if new_rules:
                    cfg.categories = new_rules
                    cfg.category_dirs = {r.key: r.save_dir for r in new_rules}

            scalar_keys = (
                "download_dir", "default_threads", "max_concurrent_downloads",
                "global_speed_limit_kbps", "retry_count", "retry_delay_sec",
                "connect_timeout_sec", "user_agent", "proxy_url",
                "clipboard_monitor", "minimize_to_tray", "show_notifications",
                "auto_categorize_folders", "theme", "bridge_port",
                "show_dialog_on_browser_capture", "ffmpeg_path", "temp_dir",
                "use_server_timestamp", "duplicate_file_action",
                "play_sound_on_complete", "complete_sound_path",
                "min_intercept_size_mb",
            )
            for key in scalar_keys:
                if key in body and body[key] is not None:
                    setattr(cfg, key, body[key])

            if "intercept_extensions" in body and isinstance(body["intercept_extensions"], list):
                cfg.intercept_extensions = list(dict.fromkeys(
                    str(ext).strip().lower().lstrip(".") for ext in body["intercept_extensions"] if str(ext).strip()
                ))
            if "excluded_domains" in body and isinstance(body["excluded_domains"], list):
                cfg.excluded_domains = list(dict.fromkeys(
                    str(d).strip().lower() for d in body["excluded_domains"] if str(d).strip()
                ))
            if not str(cfg.download_dir or "").strip():
                raise HTTPException(422, "默认保存目录不能为空。")

            try:
                self.config_manager.save(cfg)
            except OSError as exc:
                self.config_manager.config = old
                raise HTTPException(500, f"无法保存配置：{exc}") from exc
            self.engine.apply_config_updates()
            try:
                if "start_on_boot" in body and (
                    cfg.start_on_boot != old.start_on_boot
                    or cfg.start_on_boot != windows_integration.get_autostart_status()
                ):
                    windows_integration.set_autostart(cfg.start_on_boot)
                if (cfg.auto_register_native_host and not old.auto_register_native_host) or (
                    cfg.extra_extension_ids != old.extra_extension_ids
                    and (cfg.auto_register_native_host or windows_integration.get_native_messaging_status()["registered"])
                ):
                    windows_integration.register_native_messaging(cfg.extra_extension_ids)
            except OSError as exc:
                raise HTTPException(500, f"设置已保存，但 Windows 集成更新失败：{exc}") from exc
            return _serialize_config()

        @app.get("/api/config/extension")
        def extension_config() -> Dict[str, Any]:
            config = self.config_manager.config
            return {
                "intercept_extensions": config.intercept_extensions,
                "excluded_domains": config.excluded_domains,
                "min_intercept_size_mb": config.min_intercept_size_mb,
                "show_dialog": config.show_dialog_on_browser_capture,
            }

        @app.post("/api/batch/extract")
        def batch_extract(payload: _ExtractRequest) -> Dict[str, Any]:
            try:
                urls = extract_urls_from_text(payload.raw_text)
            except ValueError as exc:
                raise HTTPException(422, f"无法展开通配符：{exc}") from exc
            items = []
            for url in urls:
                if not _is_http_url(url):
                    continue
                fname = infer_filename_from_headers_or_url(url)
                cat = self.config_manager.config.detect_category_for_file(filename=fname, url=url)
                items.append({"url": url, "filename": fname, "category": cat})
            return {"items": items}

        @app.post("/api/batch/grab-webpage")
        async def batch_grab_webpage(payload: _GrabWebpageRequest) -> Dict[str, Any]:
            url = payload.url.strip()
            if not _is_http_url(url):
                raise HTTPException(422, "请输入有效的 HTTP 或 HTTPS 网页链接。")
            cfg = self.config_manager.config
            try:
                items = await grab_links_from_webpage(
                    url, user_agent=cfg.user_agent, proxy=cfg.proxy_url,
                    extensions_filter=payload.extensions or None,
                )
            except Exception as exc:
                raise HTTPException(502, f"抓取网页失败：{exc}") from exc
            return {"items": items}

        @app.get("/api/popups/{popup_id}")
        def get_download_popup(popup_id: str) -> JSONResponse:
            with self._popup_lock:
                entry = self._pending_popups.get(popup_id)
                if entry is None or entry["expires_at"] <= time.monotonic():
                    self._pending_popups.pop(popup_id, None)
                    raise HTTPException(404, "下载确认已过期或不存在。")
                return JSONResponse(entry["payload"], headers={"Cache-Control": "no-store"})

        @app.post("/api/downloads")
        def add_download(download: _DownloadRequest) -> Dict[str, Any]:
            data = download.engine_args()
            show_dialog = data.pop("show_dialog", self.config_manager.config.show_dialog_on_browser_capture)
            callback = self.on_browser_download_request
            if show_dialog and (callback is not None or self._subscribers):
                dialog_payload = {**data, "ext": download.ext, "show_dialog": True}
                if callback is not None:
                    popup_id = secrets.token_urlsafe(24)
                    with self._popup_lock:
                        now = time.monotonic()
                        while self._pending_popups and (
                            len(self._pending_popups) >= 32
                            or next(iter(self._pending_popups.values()))["expires_at"] <= now
                        ):
                            self._pending_popups.popitem(last=False)
                        self._pending_popups[popup_id] = {"expires_at": now + 600, "payload": dialog_payload}
                    try:
                        callback({**dialog_payload, "popup_id": popup_id})
                    except OSError as exc:
                        self.discard_popup(popup_id)
                        raise HTTPException(503, "无法打开下载确认窗口。") from exc
                else:
                    self.broadcast_event("browser_download_requested", dialog_payload)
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

        def _draft_gpt_service(draft: _GPTDraftRequest | None) -> GPTService:
            if draft is None:
                return self.gpt_service
            overrides = draft.model_dump(exclude_none=True)
            if not overrides:
                return self.gpt_service
            cfg = deepcopy(self.config_manager.config)
            for k, v in overrides.items():
                if k in GPTConfig.__dataclass_fields__:
                    setattr(cfg.gpt, k, v)
            cfg.gpt.enabled = True
            return type(self.gpt_service)(SimpleNamespace(config=cfg), self.engine)

        @app.post("/api/ai/test")
        async def ai_test(payload: _GPTDraftRequest | None = None) -> Dict[str, Any]:
            return await _draft_gpt_service(payload).test_connection()

        @app.post("/api/ai/models")
        async def ai_models(payload: _GPTDraftRequest | None = None) -> Dict[str, Any]:
            models = await _draft_gpt_service(payload).list_models()
            return {"models": models}

        @app.post("/api/ai/summarize/{task_id}")
        async def ai_summarize(task_id: str) -> Dict[str, Any]:
            return await self.gpt_service.summarize_downloaded_file(task_id)

        @app.get("/api/ai/history")
        def ai_history() -> Dict[str, Any]:
            return {"messages": self.engine.db.get_ai_messages(limit=80)}

        @app.delete("/api/ai/history")
        def ai_clear_history() -> Dict[str, str]:
            self.engine.db.clear_ai_messages()
            return {"status": "ok"}

        @app.post("/api/ai/chat")
        async def chat(payload: _ChatRequest) -> Dict[str, Any]:
            message = (payload.user_text or payload.message or "").strip()
            if not message:
                raise HTTPException(422, "请输入消息。")
            return await self.gpt_service.assistant_turn(message, payload.history, payload.selected_task_id or "")

        @app.post("/api/ai/chat/stream")
        async def chat_stream(payload: _ChatRequest) -> StreamingResponse:
            message = (payload.user_text or payload.message or "").strip()
            if not message:
                raise HTTPException(422, "请输入消息。")

            async def event_generator() -> AsyncIterator[str]:
                queue: asyncio.Queue[Dict[str, Any] | None] = asyncio.Queue()
                self.engine.db.add_ai_message("user", message)

                def on_chunk(text: str) -> None:
                    if text:
                        queue.put_nowait({"type": "delta", "content": text})

                async def run_turn() -> None:
                    try:
                        result = await self.gpt_service.assistant_turn(
                            message,
                            payload.history,
                            payload.selected_task_id or "",
                            on_chunk=on_chunk,
                        )
                        reply = str(result.get("reply") or "")
                        actions = result.get("actions_executed") or []
                        if reply:
                            self.engine.db.add_ai_message("assistant", reply)
                        for action in actions:
                            self.engine.db.add_ai_message("action", json.dumps(action, ensure_ascii=False))
                        queue.put_nowait({"type": "done", "reply": reply, "actions_executed": actions})
                    except Exception as exc:
                        queue.put_nowait({"type": "error", "detail": str(exc)})
                    finally:
                        queue.put_nowait(None)

                worker = asyncio.create_task(run_turn())
                try:
                    while True:
                        item = await queue.get()
                        if item is None:
                            break
                        yield f"data: {json.dumps(item, ensure_ascii=False)}\n\n"
                finally:
                    if not worker.done():
                        worker.cancel()

            return StreamingResponse(
                event_generator(),
                media_type="text/event-stream",
                headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
            )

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
      <p class="subtitle">实时查看多线程分片下载进度。</p>
    </div>
  </div>
  <p id="notices" role="alert"></p>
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
</main>
<script>
  const get = id => document.getElementById(id);
  const statuses = {queued:"排队中", probing:"探测中", downloading:"下载中", merging:"合并中",
    paused:"已暂停", completed:"已完成", error:"失败", scheduled:"已计划"};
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

  get("download-form").addEventListener("submit", event => {
    event.preventDefault();
    const input = get("download-link");
    operate(event.submitter, async () => {
      await request("/api/downloads", {url: input.value.trim(), show_dialog: false});
      input.value = "";
      scheduleRefresh();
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
