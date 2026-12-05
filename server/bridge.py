"""FastAPI bridge for NovaIDM's desktop app, browser extension, and Web Console."""

from __future__ import annotations

import asyncio
import logging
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
    ) -> None:
        self.config_manager = config_manager
        self.engine = engine
        self.gpt_service = gpt_service
        self.on_browser_download_request = on_browser_download_request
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

    def start(self) -> None:
        with self._lifecycle_lock:
            if self._thread and self._thread.is_alive():
                return
            config = self.config_manager.config
            self._server = uvicorn.Server(uvicorn.Config(
                self.app, host=config.bridge_host, port=config.bridge_port,
                access_log=False, log_level="warning", proxy_headers=False,
                timeout_graceful_shutdown=3,
            ))
            self._thread = threading.Thread(
                target=self._server.run, name="NovaIDM-Bridge", daemon=True,
            )
            self._thread.start()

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
                    "active_downloads": sum(task.status in _ACTIVE for task in self.engine.get_all_tasks()),
                    "total_speed": float(self.engine.get_total_speed()),
                    "gpt_configured": self.gpt_service.is_configured(),
                    "gpt_model": config.gpt.model, "port": config.bridge_port}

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
<title>NovaIDM</title>
<style>
  :root { color-scheme: dark; font-family: system-ui, "Microsoft YaHei UI", sans-serif;
    background: #111318; color: #f2f3f7; }
  * { box-sizing: border-box; }
  body { margin: 0; }
  main { max-width: 1160px; margin: auto; padding: clamp(16px, 4vw, 48px); }
  header, form, .task { display: flex; align-items: center; gap: 10px; }
  header { justify-content: space-between; flex-wrap: wrap; margin-bottom: 24px; }
  h1, h2, p { margin: 0; }
  h1 { font-size: 30px; font-weight: 650; }
  h2 { font-size: 18px; margin-bottom: 14px; }
  #connection, .task-detail { color: #b8c1d3; font-size: 14px; }
  #notices { min-height: 24px; color: #ffc1b4; }
  .panels { display: grid; grid-template-columns: minmax(0, 3fr) minmax(0, 2fr); gap: 16px; }
  section { background: #191d26; border: 1px solid #333b4d; border-radius: 14px; padding: 18px; }
  input, button { font: inherit; padding: 9px 12px; border: 1px solid #48556d; border-radius: 7px; }
  input { min-width: 0; flex: 1; background: #111318; color: inherit; }
  button { color: #e4edff; background: #29334a; cursor: pointer; }
  button:hover, button:focus-visible { background: #394969; }
  button[type="submit"] { background: #91b5ff; color: #10182b; font-weight: 650; }
  button:disabled { opacity: .6; cursor: wait; }
  .task { align-items: start; justify-content: space-between; padding: 12px 0; border-bottom: 1px solid #333b4d; }
  .task > div { min-width: 0; flex: 1; overflow-wrap: anywhere; }
  .task:last-child { border-bottom: 0; }
  progress { width: 100%; accent-color: #91b5ff; }
  #tasks { margin-top: 6px; }
  #messages { display: grid; align-content: start; gap: 10px; min-height: 136px;
    max-height: 420px; overflow: auto; padding: 5px 0 14px; }
  .message { width: fit-content; max-width: 100%; background: #29334a; border-radius: 9px;
    padding: 9px 12px; white-space: pre-wrap; overflow-wrap: anywhere; }
  .message.user { justify-self: end; background: #294576; }
  @media (max-width: 760px) { .panels { grid-template-columns: 1fr; } }
</style>
</head>
<body>
<main>
  <header><h1>NovaIDM</h1><span id="connection" role="status">连接中…</span></header>
  <p id="notices" role="alert"></p>
  <div class="panels">
    <section>
      <h2>下载任务</h2>
      <form id="download-form">
        <input id="download-link" type="url" required aria-label="下载链接" placeholder="https://example.com/file.zip">
        <button type="submit">添加</button>
      </form>
      <div id="tasks"></div>
    </section>
    <section>
      <h2>AI 助手</h2>
      <div id="messages" role="log" aria-label="对话"></div>
      <form id="chat-form">
        <input id="question" required aria-label="消息" placeholder="询问下载进度或管理任务">
        <button type="submit">发送</button>
      </form>
    </section>
  </div>
</main>
<script>
  const get = id => document.getElementById(id);
  const statuses = {queued:"排队", probing:"检测", downloading:"下载中", merging:"合并中",
    paused:"已暂停", completed:"已完成", error:"出错", scheduled:"已排程"};
  const conversation = [];
  let connected = false, speed = 0, refreshTimer = null, retryDelay = 1000;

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
    get("connection").textContent = connected ? "实时连接 · " + (speed / 1024).toFixed(1) + " KB/s" : "正在重新连接…";
  }

  function renderTask(task) {
    const row = document.createElement("div");
    row.className = "task";
    const details = document.createElement("div");
    const name = document.createElement("strong");
    name.textContent = task.filename;
    const status = document.createElement("p");
    status.className = "task-detail";
    status.textContent = (statuses[task.status] || task.status) + " · " + task.progress.toFixed(1) + "%";
    const bar = document.createElement("progress");
    bar.max = 100;
    bar.value = task.progress;
    bar.setAttribute("aria-label", task.filename + " 下载进度");
    details.append(name, status, bar);
    row.append(details);
    if (task.status !== "completed") {
      const action = ["paused", "error"].includes(task.status) ? "resume" : "pause";
      const button = document.createElement("button");
      button.textContent = action === "pause" ? "暂停" : "继续";
      button.setAttribute("aria-label", button.textContent + " " + task.filename);
      button.onclick = () => operate(button, async () => {
        await request("/api/tasks/" + encodeURIComponent(task.id) + "/" + action, {});
        scheduleRefresh();
      });
      row.append(button);
    }
    return row;
  }

  async function refreshTasks() {
    const result = await request("/api/tasks");
    speed = result.total_speed;
    showConnection();
    const rows = result.tasks.map(renderTask);
    get("tasks").replaceChildren(...(rows.length ? rows : ["暂无下载任务"]));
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
