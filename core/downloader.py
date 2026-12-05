"""Multi-threaded segmented download engine with work-stealing, resume, speed limit, HLS, and scheduler."""

from __future__ import annotations

import asyncio
import hashlib
import os
import re
import shutil
import subprocess
import tempfile
import threading
import time
from contextlib import suppress
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple
from urllib.parse import urljoin, urlparse

import aiohttp

from .categories import (
    detect_extension_from_magic_bytes,
    ensure_filename_extension,
    infer_extension_from_mime,
    infer_filename_from_headers_or_url,
    is_generic_filename,
    make_unique_path,
    sanitize_filename,
)
from .config import ConfigManager
from .database import DownloadTask, SegmentState, TaskDatabase

MIN_STEAL_BYTES = 256 * 1024  # Split remaining segment if > 256 KB
CHUNK_READ_SIZE = 64 * 1024  # 64 KB socket read buffer
CONTENT_RANGE = re.compile(r"bytes (\d+)-(\d+)/(\d+|\*)")


class _RangeNotSupported(RuntimeError):
    """The server ignored a DASH byte-range request."""


def _default_referer_for_url(url: str) -> str:
    host = urlparse(url).hostname or ""
    if any(domain in host for domain in ("bilivideo.", "biliapi.", "hdslb.com")):
        return "https://www.bilibili.com/"
    if "googlevideo.com" in host:
        return "https://www.youtube.com/"
    if any(domain in host for domain in ("douyinvod.com", "byteimg.com")):
        return "https://www.douyin.com/"
    return ""


def _audio_part_path(video_part: Path) -> Path:
    return video_part.with_name(f"{video_part.name}.audio")


class TokenBucket:
    """Async smooth rate limiter (bytes/sec)."""

    def __init__(self, rate_bps: float = 0.0) -> None:
        self.rate_bps = max(0.0, float(rate_bps))
        self._tokens = self.rate_bps
        self._last = time.monotonic()
        self._lock = asyncio.Lock()

    def set_rate(self, rate_bps: float) -> None:
        self.rate_bps = max(0.0, float(rate_bps))
        self._tokens = min(self._tokens, self.rate_bps)

    async def consume(self, amount: int) -> None:
        if self.rate_bps <= 0 or amount <= 0:
            return
        remaining = float(amount)
        while remaining > 0:
            async with self._lock:
                if self.rate_bps <= 0:
                    return
                now = time.monotonic()
                elapsed = now - self._last
                self._last = now
                burst_cap = max(self.rate_bps, float(CHUNK_READ_SIZE))
                self._tokens = min(burst_cap, self._tokens + elapsed * self.rate_bps)
                step = min(remaining, self.rate_bps)
                if self._tokens >= step:
                    self._tokens -= step
                    remaining -= step
                    continue
                needed = (step - self._tokens) / self.rate_bps
            await asyncio.sleep(min(needed, 0.25))


def find_ffmpeg(configured_path: str = "") -> Optional[str]:
    """Locate ffmpeg executable from user config, PATH, or common Windows paths."""
    if configured_path and Path(configured_path).exists():
        return configured_path
    found = shutil.which("ffmpeg")
    if found:
        return found
    # Check common Windows install spots
    home = Path.home()
    candidates = [
        home / "AppData/Local/Programs/huashu-design/ffmpeg/ffmpeg-9.0.2-essentials_build/bin/ffmpeg.exe",
        Path("C:/ffmpeg/bin/ffmpeg.exe"),
        Path("C:/Program Files/ffmpeg/bin/ffmpeg.exe"),
    ]
    for c in candidates:
        if c.exists():
            return str(c)
    return None


def compute_file_hashes(file_path: str | Path) -> Dict[str, str]:
    """Calculate MD5 and SHA256 hashes of a completed file."""
    md5 = hashlib.md5()
    sha256 = hashlib.sha256()
    with open(file_path, "rb") as f:
        while True:
            block = f.read(1024 * 1024)
            if not block:
                break
            md5.update(block)
            sha256.update(block)
    return {"md5": md5.hexdigest(), "sha256": sha256.hexdigest()}


def _copy_completed_file(source: str, destination: str) -> None:
    """Publish the copy only after a cross-volume move has copied every byte."""
    with tempfile.TemporaryDirectory(dir=Path(destination).parent) as directory:
        staging = Path(directory) / "completed.part"
        shutil.copy2(source, staging)
        os.replace(staging, destination)


class DownloadEngine:
    """Central download orchestrator running an asyncio event loop in a dedicated daemon thread."""

    def __init__(self, config_manager: ConfigManager, db: TaskDatabase) -> None:
        self.config_manager = config_manager
        self.db = db
        self.tasks: Dict[str, DownloadTask] = {}
        self._task_order: List[str] = []
        self._lock = threading.RLock()

        # Runtime handles (accessed inside asyncio loop)
        self._runners: Dict[str, asyncio.Task[Any]] = {}
        self._pause_flags: Dict[str, asyncio.Event] = {}
        self._file_locks: Dict[str, threading.Lock] = {}
        self._speed_windows: Dict[str, List[Tuple[float, int]]] = {}
        self._speed_history: List[Tuple[float, float]] = []  # (timestamp, total_bps)
        self._global_bucket = TokenBucket(self.config.global_speed_limit_kbps * 1024)
        self._task_buckets: Dict[str, TokenBucket] = {}
        self._part_paths: Dict[str, Path] = {}

        self._listeners: List[Callable[[str, Dict[str, Any]], None]] = []

        # Load persisted tasks
        for task in self.db.load_all_tasks():
            self.tasks[task.id] = task
            self._task_order.append(task.id)

        # Start dedicated asyncio thread
        self._loop = asyncio.new_event_loop()
        self._loop_thread = threading.Thread(
            target=self._run_loop, name="NovaIDM-EngineLoop", daemon=True
        )
        self._loop_thread.start()
        self._scheduler_future = asyncio.run_coroutine_threadsafe(
            self._scheduler_loop(), self._loop
        )

    @property
    def config(self):
        return self.config_manager.config

    def _run_loop(self) -> None:
        asyncio.set_event_loop(self._loop)
        self._loop.run_forever()

    def add_listener(self, cb: Callable[[str, Dict[str, Any]], None]) -> None:
        if cb not in self._listeners:
            self._listeners.append(cb)

    def remove_listener(self, cb: Callable[[str, Dict[str, Any]], None]) -> None:
        if cb in self._listeners:
            self._listeners.remove(cb)

    def _emit(self, event: str, payload: Dict[str, Any]) -> None:
        for cb in list(self._listeners):
            try:
                cb(event, payload)
            except Exception:
                pass

    def get_all_tasks(self) -> List[DownloadTask]:
        with self._lock:
            return [self.tasks[tid] for tid in self._task_order if tid in self.tasks]

    def get_task(self, task_id: str) -> Optional[DownloadTask]:
        with self._lock:
            return self.tasks.get(task_id)

    def get_total_speed(self) -> float:
        with self._lock:
            return sum(t.speed for t in self.tasks.values() if t.status == "downloading")

    def get_speed_history(self) -> List[Tuple[float, float]]:
        with self._lock:
            return list(self._speed_history)

    def apply_config_updates(self) -> None:
        rate = self.config.global_speed_limit_kbps * 1024
        self._global_bucket.set_rate(rate)
        self._emit("config_updated", {"global_speed_limit_kbps": self.config.global_speed_limit_kbps})

    def set_task_speed_limit(self, task_id: str, limit_kbps: int) -> None:
        task = self.get_task(task_id)
        if not task:
            return
        task.speed_limit_kbps = max(0, int(limit_kbps))
        if task_id in self._task_buckets:
            self._task_buckets[task_id].set_rate(task.speed_limit_kbps * 1024)
        self.db.upsert_task(task)
        self._emit("task_updated", task.to_dict())

    def submit_coro(self, coro: Any):
        """Schedule a coroutine on the engine's asyncio event loop."""
        return asyncio.run_coroutine_threadsafe(coro, self._loop)

    async def probe_url(
        self,
        url: str,
        referer: str = "",
        cookies: str = "",
        user_agent: str = "",
        extra_headers: Optional[Dict[str, str]] = None,
    ) -> Dict[str, Any]:
        """Probe remote resource via HEAD and fallback Range GET to discover size, filename, Range support."""
        headers = self._build_headers(referer, cookies, user_agent, extra_headers, url=url)
        proxy = self.config.proxy_url or None
        timeout = aiohttp.ClientTimeout(total=self.config.connect_timeout_sec)

        info: Dict[str, Any] = {
            "url": url,
            "final_url": url,
            "filename": infer_filename_from_headers_or_url(url),
            "total_size": 0,
            "supports_range": False,
            "mime_type": "",
            "etag": "",
            "last_modified": "",
            "magic_bytes": b"",
            "is_hls": ".m3u8" in urlparse(url).path.lower(),
        }

        connector = aiohttp.TCPConnector(ssl=False)
        async with aiohttp.ClientSession(connector=connector, timeout=timeout) as session:
            resp_headers: Dict[str, str] = {}
            try:
                async with session.head(
                    url, headers=headers, allow_redirects=True, proxy=proxy
                ) as resp:
                    if resp.status < 400:
                        info["final_url"] = str(resp.url)
                        resp_headers = {k.lower(): v for k, v in resp.headers.items()}
                        cl = resp.headers.get("Content-Length")
                        if cl and cl.isdigit():
                            info["total_size"] = int(cl)
                        ar = resp.headers.get("Accept-Ranges", "").lower()
                        if "bytes" in ar:
                            info["supports_range"] = True
                        info["mime_type"] = resp.headers.get("Content-Type", "")
                        info["etag"] = resp.headers.get("ETag", "")
                        info["last_modified"] = resp.headers.get("Last-Modified", "")
            except Exception:
                pass

            filename = infer_filename_from_headers_or_url(info["final_url"], resp_headers)
            ct = info["mime_type"].split(";", 1)[0].strip().lower()
            sniff = ct in {"", "application/octet-stream"} or Path(filename).suffix.lower() in {"", ".bin"}
            if sniff or not info["supports_range"] or info["total_size"] <= 0:
                try:
                    probe_headers = dict(headers)
                    probe_headers["Range"] = "bytes=0-63" if sniff else "bytes=0-0"
                    async with session.get(
                        info["final_url"], headers=probe_headers, allow_redirects=True, proxy=proxy
                    ) as resp:
                        if resp.status in (200, 206):
                            info["final_url"] = str(resp.url)
                            resp_headers.update({k.lower(): v for k, v in resp.headers.items()})
                            info["mime_type"] = resp_headers.get("content-type", "")
                            info["etag"] = resp_headers.get("etag", "")
                            info["last_modified"] = resp_headers.get("last-modified", "")
                        if resp.status == 206:
                            info["supports_range"] = True
                            cr = resp.headers.get("Content-Range", "")
                            # Format: bytes 0-0/123456
                            if "/" in cr:
                                total_str = cr.rsplit("/", 1)[-1].strip()
                                if total_str.isdigit():
                                    info["total_size"] = int(total_str)
                        elif resp.status == 200:
                            cl = resp.headers.get("Content-Length")
                            if cl and cl.isdigit():
                                info["total_size"] = int(cl)
                            info["supports_range"] = False
                        if resp.status in (200, 206):
                            # A server may return fewer bytes per read or ignore Range entirely.
                            try:
                                info["magic_bytes"] = await resp.content.readexactly(64)
                            except asyncio.IncompleteReadError as exc:
                                info["magic_bytes"] = exc.partial
                except Exception:
                    pass

            filename = infer_filename_from_headers_or_url(info["final_url"], resp_headers)
            filename = ensure_filename_extension(filename, info["final_url"], headers=resp_headers,
                                                 magic_bytes=info["magic_bytes"])
            info["is_hls"] = (
                info["is_hls"] or Path(filename).suffix.lower() == ".m3u8"
                or infer_extension_from_mime(info["mime_type"]) == ".m3u8"
                or detect_extension_from_magic_bytes(info["magic_bytes"]) == ".m3u8"
            )
            if info["is_hls"] and not filename.lower().endswith(".mp4"):
                stem = Path(filename).stem
                filename = sanitize_filename(f"{stem}.mp4")

            info["filename"] = filename
            info["headers"] = resp_headers
            info["category"] = self.config.detect_category_for_file(
                filename=filename, content_type=info["mime_type"], url=info["final_url"]
            )
            return info

    def add_task(
        self,
        url: str,
        filename: str = "",
        save_dir: str = "",
        category: str = "",
        threads: int = 0,
        referer: str = "",
        cookies: str = "",
        user_agent: str = "",
        extra_headers: Optional[Dict[str, str]] = None,
        page_title: str = "",
        speed_limit_kbps: int = 0,
        schedule_at: str = "",
        auto_start: bool = True,
        ai_risk_note: str = "",
        mime_type: str = "",
        audio_url: str = "",
        quality_label: str = "",
    ) -> DownloadTask:
        """Create, persist, and optionally start/queue a new download task."""
        url = url.strip()
        audio_url = audio_url.strip()
        initial_name = filename or infer_filename_from_headers_or_url(url)
        if is_generic_filename(initial_name) and not Path(initial_name).suffix:
            initial_name += ".bin"
        inferred_name = ensure_filename_extension(
            initial_name, url, content_type=mime_type, page_title=page_title,
        )
        is_hls = (
            ".m3u8" in urlparse(url).path.lower() or Path(inferred_name).suffix.lower() == ".m3u8"
            or infer_extension_from_mime(mime_type) == ".m3u8"
        )
        if is_hls and not inferred_name.lower().endswith(".mp4"):
            inferred_name = sanitize_filename(f"{Path(inferred_name).stem}.mp4")
        elif audio_url and not is_hls:
            inferred_name = self._dash_filename(inferred_name)

        cat = category or self.config.detect_category_for_file(inferred_name, mime_type, url)
        target_dir = save_dir or self.config.get_save_dir_for_category(cat)
        Path(target_dir).mkdir(parents=True, exist_ok=True)

        status = "scheduled" if schedule_at else ("queued" if auto_start else "paused")

        task = DownloadTask(
            url=url.strip(),
            final_url=url.strip(),
            filename=inferred_name,
            save_dir=str(Path(target_dir)),
            category=cat,
            status=status,
            threads=max(1, min(32, threads or self.config.default_threads)),
            is_hls=is_hls,
            speed_limit_kbps=max(0, int(speed_limit_kbps)),
            referer=referer or "",
            cookies=cookies or "",
            user_agent=user_agent or self.config.user_agent,
            extra_headers=dict(extra_headers or {}),
            page_title=page_title or "",
            mime_type=mime_type,
            schedule_at=schedule_at or "",
            ai_risk_note=ai_risk_note or "",
            audio_url=audio_url,
            quality_label=quality_label,
        )

        with self._lock:
            rule = self.config.get_category_rule(cat)
            if rule and rule.last_save_dir != task.save_dir:
                self.config.record_last_save_dir(cat, task.save_dir)
                try:
                    self.config_manager.save()
                except OSError:
                    pass
            self.tasks[task.id] = task
            self._task_order.insert(0, task.id)
        self.db.upsert_task(task)
        self._emit("task_added", task.to_dict())

        if auto_start and not schedule_at:
            self.submit_coro(self._dispatch_queue())

        return task

    def start_task(self, task_id: str) -> bool:
        task = self.get_task(task_id)
        if not task or task.status == "completed":
            return False
        if task.status in ("downloading", "probing", "merging"):
            return True
        task.status = "queued"
        task.error_message = ""
        task.schedule_at = ""
        self.db.upsert_task(task)
        self._emit("task_updated", task.to_dict())
        self.submit_coro(self._dispatch_queue(force_task_id=task_id))
        return True

    def pause_task(self, task_id: str) -> bool:
        task = self.get_task(task_id)
        if not task:
            return False
        if task.status in ("completed", "paused"):
            return True
        if task.status in ("queued", "scheduled"):
            task.status = "paused"
            task.speed = 0.0
            self.db.upsert_task(task)
            self._emit("task_updated", task.to_dict())
            return True
        self.submit_coro(self._pause_task_async(task_id))
        return True

    def pause_all(self) -> int:
        count = 0
        for t in self.get_all_tasks():
            if t.status in ("downloading", "probing", "queued", "merging"):
                self.pause_task(t.id)
                count += 1
        return count

    def resume_all(self) -> int:
        count = 0
        for t in self.get_all_tasks():
            if t.status in ("paused", "error"):
                self.start_task(t.id)
                count += 1
        return count

    def restart_task(self, task_id: str) -> bool:
        if self.get_task(task_id) is None:
            return False
        self.submit_coro(self._restart_task_async(task_id))
        return True

    async def _restart_task_async(self, task_id: str) -> None:
        await self._cancel_runner_async(task_id)
        task = self.get_task(task_id)
        if task is None:
            return
        try:
            part_path = self._get_part_path(task)
            if task.audio_url:
                _audio_part_path(part_path).unlink(missing_ok=True)
            part_path.unlink(missing_ok=True)
        except OSError as exc:
            task.status = "error"
            task.error_message = str(exc)
            self.db.upsert_task(task)
            self._emit("task_error", task.to_dict())
            return
        self._part_paths.pop(task_id, None)
        task.downloaded_size = 0
        task.total_size = 0
        task.speed = 0.0
        task.segments = []
        task.error_message = ""
        task.completed_at = 0.0
        task.sha256 = ""
        task.md5 = ""
        task.status = "queued"
        self.db.upsert_task(task)
        self._emit("task_updated", task.to_dict())
        await self._dispatch_queue(force_task_id=task_id)

    def delete_task(self, task_id: str, delete_file: bool = False) -> bool:
        task = self.get_task(task_id)
        if not task:
            return False
        with self._lock:
            self.tasks.pop(task_id, None)
            if task_id in self._task_order:
                self._task_order.remove(task_id)
        self.db.delete_task(task_id)
        self.submit_coro(self._delete_task_files(task, delete_file))
        self._emit("task_deleted", {"id": task_id})
        return True

    async def _delete_task_files(self, task: DownloadTask, delete_file: bool) -> None:
        await self._cancel_runner_async(task.id)
        # Remove part file always; remove completed file if requested
        part_path = self._get_part_path(task)
        partials = (part_path, _audio_part_path(part_path)) if task.audio_url else (part_path,)
        for partial in partials:
            try:
                partial.unlink(missing_ok=True)
            except OSError:
                pass
        self._part_paths.pop(task.id, None)
        if delete_file:
            try:
                if task.file_path.exists():
                    task.file_path.unlink()
            except Exception:
                pass
        await self._dispatch_queue()

    def rename_task_file(self, task_id: str, new_filename: str, new_category: str = "") -> bool:
        task = self.get_task(task_id)
        if not task or not new_filename.strip() or task.status in {"probing", "downloading", "merging"}:
            return False
        clean_name = sanitize_filename(new_filename)
        old_path = task.file_path
        old_part = self._get_part_path(task)
        new_path = Path(task.save_dir) / clean_name
        part_prefix = "" if old_part == task.part_path else f"{task.id}_"
        new_part = old_part.with_name(f"{part_prefix}{clean_name}.novaidm.part")
        try:
            if task.status == "completed" and old_path.exists() and old_path != new_path:
                old_path.rename(new_path)
            elif old_part != new_part:
                old_audio = _audio_part_path(old_part)
                new_audio = _audio_part_path(new_part)
                move_video = old_part.exists()
                move_audio = bool(task.audio_url and old_audio.exists())
                if move_audio:
                    old_audio.rename(new_audio)
                try:
                    if move_video:
                        old_part.rename(new_part)
                except OSError:
                    if move_audio:
                        new_audio.rename(old_audio)
                    raise
                if move_video or move_audio:
                    self._part_paths[task_id] = new_part
        except Exception:
            return False
        task.filename = clean_name
        if new_category:
            task.category = new_category
        self.db.upsert_task(task)
        self._emit("task_updated", task.to_dict())
        return True

    def update_task_ai_info(
        self, task_id: str, ai_summary: str | None = None, ai_risk_note: str | None = None
    ) -> None:
        task = self.get_task(task_id)
        if not task:
            return
        if ai_summary is not None:
            task.ai_summary = ai_summary
        if ai_risk_note is not None:
            task.ai_risk_note = ai_risk_note
        self.db.upsert_task(task)
        self._emit("task_updated", task.to_dict())

    def shutdown(self) -> None:
        """Gracefully pause active downloads and stop background loop (idempotent)."""
        if getattr(self, "_shutdown_called", False):
            return
        self._shutdown_called = True

        async def _stop_all():
            for tid in list(self._runners.keys()):
                await self._pause_task_async(tid)
            if self._scheduler_future and not self._scheduler_future.done():
                self._scheduler_future.cancel()
            await asyncio.sleep(0.05)

        if self._loop.is_running():
            fut = asyncio.run_coroutine_threadsafe(_stop_all(), self._loop)
            try:
                fut.result(timeout=4.0)
            except Exception:
                pass
            self._loop.call_soon_threadsafe(self._loop.stop)
            self._loop_thread.join(timeout=2.0)
        self.db.close()

    # ---------------------- Internal Async Workers ----------------------

    def _get_part_path(self, task: DownloadTask) -> Path:
        active_path = self._part_paths.get(task.id)
        if active_path is not None:
            return active_path
        part_name = f"{task.id}_{task.filename}.novaidm.part"
        legacy_path = task.part_path
        isolated_path = legacy_path.with_name(part_name)
        configured_path = Path(self.config.temp_dir) / part_name if self.config.temp_dir else isolated_path
        if configured_path.exists() or (task.audio_url and _audio_part_path(configured_path).exists()):
            return configured_path
        if isolated_path.exists() or (task.audio_url and _audio_part_path(isolated_path).exists()):
            return isolated_path
        if task.audio_url and not task.is_hls:
            return configured_path
        if legacy_path in self._part_paths.values():
            return configured_path
        if legacy_path.exists():
            # A new download with the same name must not reuse another task's legacy partial.
            if not task.segments and any(
                other.id != task.id and other.segments and other.status != "completed"
                and other.part_path == legacy_path
                for other in self.get_all_tasks()
            ):
                return configured_path
            return legacy_path
        if not self.config.temp_dir:
            return legacy_path
        return configured_path

    def _build_headers(
        self,
        referer: str = "",
        cookies: str = "",
        user_agent: str = "",
        extra_headers: Optional[Dict[str, str]] = None,
        *,
        url: str = "",
    ) -> Dict[str, str]:
        headers: Dict[str, str] = {
            "User-Agent": user_agent or self.config.user_agent,
            "Accept": "*/*",
            "Accept-Encoding": "identity",
            "Connection": "keep-alive",
        }
        if not any(key.lower() == "referer" for key in extra_headers or {}):
            referer = referer or _default_referer_for_url(url)
            if referer:
                headers["Referer"] = referer
        if cookies:
            headers["Cookie"] = cookies
        if extra_headers:
            headers.update(extra_headers)
        return headers

    async def _scheduler_loop(self) -> None:
        """Periodically broadcast stats, persist active progress, and trigger scheduled tasks."""
        tick = 0
        while True:
            try:
                await asyncio.sleep(0.35)
                tick += 1
                now = time.time()

                # Check scheduled tasks every ~3 seconds
                if tick % 9 == 0:
                    self._check_scheduled_tasks()

                total_bps = 0.0
                active_tasks = []
                with self._lock:
                    for task in self.tasks.values():
                        if task.status in ("downloading", "probing", "merging"):
                            bps = self._compute_task_speed(task.id, now)
                            task.speed = bps
                            total_bps += bps
                            active_tasks.append(task)
                        else:
                            task.speed = 0.0

                    self._speed_history.append((now, total_bps))
                    if len(self._speed_history) > 120:
                        self._speed_history = self._speed_history[-120:]

                for task in active_tasks:
                    self._emit("task_progress", task.to_dict())
                    if tick % 6 == 0:
                        self.db.upsert_task(task)

                self._emit(
                    "stats_tick",
                    {
                        "total_speed": total_bps,
                        "active_count": len(active_tasks),
                        "timestamp": now,
                    },
                )
            except asyncio.CancelledError:
                break
            except Exception:
                pass

    def _check_scheduled_tasks(self) -> None:
        now_dt = datetime.now()
        to_start: List[str] = []
        with self._lock:
            for task in self.tasks.values():
                if task.status != "scheduled" or not task.schedule_at:
                    continue
                due = False
                sched = task.schedule_at.strip()
                try:
                    if len(sched) == 5 and ":" in sched:
                        hh, mm = map(int, sched.split(":"))
                        if now_dt.hour == hh and now_dt.minute >= mm:
                            due = True
                    else:
                        target_dt = datetime.fromisoformat(sched)
                        if now_dt >= target_dt:
                            due = True
                except Exception:
                    pass
                if due:
                    task.status = "queued"
                    task.schedule_at = ""
                    self.db.upsert_task(task)
                    to_start.append(task.id)
        if to_start:
            self.submit_coro(self._dispatch_queue())

    def _record_bytes(self, task_id: str, count: int) -> None:
        now = time.time()
        win = self._speed_windows.setdefault(task_id, [])
        win.append((now, count))

    def _compute_task_speed(self, task_id: str, now: float) -> float:
        win = self._speed_windows.get(task_id)
        if not win:
            return 0.0
        cutoff = now - 2.0
        while win and win[0][0] < cutoff:
            win.pop(0)
        if not win:
            return 0.0
        total = sum(b for _, b in win)
        span = max(0.35, now - win[0][0])
        return total / span

    async def _dispatch_queue(self, force_task_id: Optional[str] = None) -> None:
        active = len(self._runners)
        max_c = max(1, int(self.config.max_concurrent_downloads))

        candidates: List[DownloadTask] = []
        with self._lock:
            if force_task_id and force_task_id in self.tasks:
                t = self.tasks[force_task_id]
                if t.status == "queued" and t.id not in self._runners:
                    candidates.append(t)
            for tid in reversed(self._task_order):
                t = self.tasks.get(tid)
                if t and t.status == "queued" and t.id not in self._runners:
                    if t not in candidates:
                        candidates.append(t)

        for task in candidates:
            if active >= max_c and task.id != force_task_id:
                break
            self._pause_flags[task.id] = asyncio.Event()
            self._task_buckets[task.id] = TokenBucket(task.speed_limit_kbps * 1024)
            self._file_locks[task.id] = threading.Lock()
            runner = asyncio.create_task(self._run_download(task))
            self._runners[task.id] = runner
            active += 1

    async def _pause_task_async(self, task_id: str) -> None:
        flag = self._pause_flags.get(task_id)
        if flag:
            flag.set()
        runner = self._runners.get(task_id)
        if runner and not runner.done():
            runner.cancel()
            try:
                await runner
            except BaseException:
                pass
        task = self.get_task(task_id)
        if task and task.status != "completed":
            task.status = "paused"
            task.speed = 0.0
            self.db.upsert_task(task)
            self._emit("task_updated", task.to_dict())
        await self._dispatch_queue()

    async def _cancel_runner_async(self, task_id: str) -> None:
        flag = self._pause_flags.get(task_id)
        if flag:
            flag.set()
        runner = self._runners.pop(task_id, None)
        if runner and not runner.done():
            runner.cancel()
            try:
                await runner
            except BaseException:
                pass

    async def _run_download(self, task: DownloadTask) -> None:
        pause_event = self._pause_flags[task.id]
        try:
            task.status = "probing"
            task.error_message = ""
            self.db.upsert_task(task)
            self._emit("task_updated", task.to_dict())

            part_path = self._get_part_path(task)
            has_partial = part_path.exists() or bool(task.audio_url and _audio_part_path(part_path).exists())
            if has_partial:
                self._part_paths[task.id] = part_path
            last_modified = ""
            filename = task.filename
            previous_etag = task.etag
            video_size = 0
            needs_metadata = (
                (task.audio_url and not task.is_hls)
                or task.total_size <= 0 or not task.segments or not has_partial
            )
            if needs_metadata or self.config.use_server_timestamp:
                probe = await self.probe_url(
                    task.url,
                    referer=task.referer,
                    cookies=task.cookies,
                    user_agent=task.user_agent,
                    extra_headers=task.extra_headers,
                )
                if needs_metadata:
                    task.final_url = probe["final_url"] or task.url
                    video_size = probe["total_size"]
                    if not task.audio_url or task.is_hls or probe["is_hls"]:
                        task.total_size = video_size
                    task.supports_range = probe["supports_range"]
                    task.etag = probe["etag"]
                if probe["mime_type"] and (
                    infer_extension_from_mime(probe["mime_type"]) or not task.mime_type
                ):
                    task.mime_type = probe["mime_type"]
                task.is_hls = task.is_hls or probe["is_hls"]
                last_modified = probe["last_modified"]

                filename = ensure_filename_extension(
                    task.filename, probe["final_url"], task.mime_type,
                    headers=probe["headers"], page_title=task.page_title, magic_bytes=probe["magic_bytes"],
                )
                probe_name = Path(probe["filename"])
                if (
                    is_generic_filename(Path(filename).stem)
                    and not is_generic_filename(probe_name.stem)
                ):
                    filename = sanitize_filename(probe_name.stem + (Path(filename).suffix or probe_name.suffix))
                if task.is_hls and Path(filename).suffix.lower() != ".mp4":
                    filename = sanitize_filename(f"{Path(filename).stem}.mp4")
                if task.category == "General":
                    task.category = self.config.detect_category_for_file(filename, task.mime_type, task.final_url)

            if pause_event.is_set():
                raise asyncio.CancelledError()

            is_dash = bool(task.audio_url and not task.is_hls)
            if is_dash:
                filename = self._dash_filename(filename)
            final_path = Path(task.save_dir) / filename
            action = self.config.duplicate_file_action
            skipped = action == "skip" and final_path.is_file()
            if not skipped:
                if not has_partial:
                    self._part_paths.pop(task.id, None)
                    task.filename = filename
                    part_path = self._get_part_path(task)
                self._part_paths[task.id] = part_path
                part_path.parent.mkdir(parents=True, exist_ok=True)
                if is_dash:
                    await self._download_dash_tracks(task, pause_event, part_path, video_size, previous_etag)
                else:
                    task.status = "downloading"
                    self.db.upsert_task(task)
                    self._emit("task_updated", task.to_dict())

                    if task.is_hls:
                        await self._download_hls(task, pause_event, part_path)
                    elif task.supports_range and task.total_size > 0 and task.threads > 1:
                        await self._download_segmented(task, pause_event, part_path)
                    else:
                        await self._download_single_stream(task, pause_event, part_path)

                if pause_event.is_set():
                    raise asyncio.CancelledError()

                if not (task.is_hls or is_dash) and Path(filename).suffix.lower() in {"", ".bin"}:
                    with part_path.open("rb") as partial:
                        # TS detection needs two 188-byte packets.
                        filename = ensure_filename_extension(filename, magic_bytes=partial.read(376))
                    final_path = final_path.with_name(filename)
                    if task.category == "General":
                        task.category = self.config.detect_category_for_file(filename, task.mime_type, task.final_url)
                skipped = action == "skip" and final_path.is_file()

            if is_dash:
                if not skipped:
                    final_path, skipped = await self._mux_dash(task, pause_event, part_path, final_path, action)
                _audio_part_path(part_path).unlink(missing_ok=True)
                part_path.unlink(missing_ok=True)
            elif skipped:
                if has_partial or task.id in self._part_paths:
                    part_path.unlink(missing_ok=True)
            else:
                if action not in {"overwrite", "skip"}:
                    final_path = make_unique_path(task.save_dir, filename)
                if final_path.is_dir():
                    raise IsADirectoryError(str(final_path))
                shutil.move(str(part_path), str(final_path), copy_function=_copy_completed_file)
            if not skipped and self.config.use_server_timestamp and last_modified:
                try:
                    modified = parsedate_to_datetime(last_modified)
                    if modified.tzinfo is None:
                        modified = modified.replace(tzinfo=timezone.utc)
                    timestamp = modified.timestamp()
                    os.utime(final_path, (timestamp, timestamp))
                except (ValueError, OverflowError, OSError):
                    pass

            self._part_paths.pop(task.id, None)
            task.filename = final_path.name
            task.downloaded_size = final_path.stat().st_size
            if task.total_size <= 0 or task.is_hls or is_dash or skipped:
                task.total_size = task.downloaded_size

            task.status = "completed"
            task.speed = 0.0
            task.completed_at = time.time()
            self.db.upsert_task(task)
            self._emit("task_completed", task.to_dict())

        except asyncio.CancelledError:
            if task.id in self.tasks and task.status != "completed":
                task.status = "paused"
                task.speed = 0.0
                self.db.upsert_task(task)
                self._emit("task_updated", task.to_dict())
        except Exception as exc:
            if task.id in self.tasks:
                task.status = "error"
                task.speed = 0.0
                task.error_message = str(exc)[:400]
                self.db.upsert_task(task)
                self._emit("task_error", task.to_dict())
        finally:
            self._runners.pop(task.id, None)
            self._pause_flags.pop(task.id, None)
            self._speed_windows.pop(task.id, None)
            self._file_locks.pop(task.id, None)
            self._task_buckets.pop(task.id, None)
            await self._dispatch_queue()

    @staticmethod
    def _dash_filename(filename: str) -> str:
        suffix = ".mkv" if Path(filename).suffix.lower() == ".mkv" else ".mp4"
        return sanitize_filename(f"{Path(filename).stem}{suffix}")

    async def _download_dash_tracks(
        self, task: DownloadTask, pause_event: asyncio.Event, video_part: Path,
        video_size: int, previous_etag: str,
    ) -> None:
        audio_part = _audio_part_path(video_part)
        video_on_disk = video_part.stat().st_size if video_part.exists() else 0
        segment_size = max((seg.end for seg in task.segments), default=-1) + 1
        if (
            not task.segments or not video_on_disk
            or (previous_etag and task.etag and previous_etag != task.etag)
            or (video_size and segment_size and video_size != segment_size)
            or (video_size and video_on_disk > video_size)
            or (len(task.segments) > 1 and video_on_disk != segment_size)
        ):
            video_part.unlink(missing_ok=True)
            task.segments = []
        elif len(task.segments) == 1:
            segment = task.segments[0]
            if video_size:
                segment.end = video_size - 1
            segment.downloaded = min(segment.downloaded, video_on_disk)
            segment.done = segment.done and (not video_size or segment.downloaded == video_size)
        audio_probe = await self.probe_url(
            task.audio_url,
            referer=task.referer,
            cookies=task.cookies,
            user_agent=task.user_agent,
            extra_headers=task.extra_headers,
        )
        audio_size = audio_probe["total_size"]
        audio_on_disk = audio_part.stat().st_size if audio_part.exists() else 0
        if audio_size and audio_on_disk > audio_size:
            audio_part.unlink()
            audio_on_disk = 0
        if not audio_probe["supports_range"] and audio_on_disk != audio_size:
            audio_on_disk = 0

        task.total_size = video_size + audio_size if video_size and audio_size else 0
        task.downloaded_size = sum(seg.downloaded for seg in task.segments) + audio_on_disk
        task.status = "downloading"
        self.db.upsert_task(task)
        self._emit("task_updated", task.to_dict())

        use_segments = task.supports_range and video_size > 0 and (
            task.threads > 1 or len(task.segments) > 1
        )
        if use_segments:
            try:
                await self._download_segmented(
                    task, pause_event, video_part, track_size=video_size, progress_offset=audio_on_disk
                )
            except _RangeNotSupported:
                task.supports_range = False
                use_segments = False
        if not use_segments:
            if len(task.segments) > 1:
                if video_on_disk and all(seg.done for seg in task.segments):
                    task.segments = [SegmentState(0, 0, video_on_disk - 1, video_on_disk, True, "done")]
                else:
                    video_part.unlink(missing_ok=True)
                    task.segments = []
            await self._download_single_stream(
                task, pause_event, video_part, track_size=video_size, progress_offset=audio_on_disk
            )

        if pause_event.is_set():
            raise asyncio.CancelledError()
        video_downloaded = video_part.stat().st_size
        if audio_size:
            task.total_size = video_downloaded + audio_size
        await self._download_single_stream(
            task, pause_event, audio_part, audio_probe=audio_probe, progress_offset=video_downloaded
        )
        task.total_size = task.downloaded_size

    async def _mux_dash(
        self, task: DownloadTask, pause_event: asyncio.Event, video_part: Path, final_path: Path, action: str
    ) -> Tuple[Path, bool]:
        task.status = "merging"
        task.speed = 0.0
        self._speed_windows.pop(task.id, None)
        self.db.upsert_task(task)
        self._emit("task_updated", task.to_dict())
        ffmpeg = find_ffmpeg(self.config.ffmpeg_path)
        if not ffmpeg:
            raise RuntimeError("未检测到 FFmpeg，DASH 视频和音频需要 FFmpeg 合并。安装后可继续任务。")

        cmd = [
            ffmpeg, "-y", "-hide_banner", "-loglevel", "warning", "-nostdin",
            "-i", str(video_part), "-i", str(_audio_part_path(video_part)),
            "-map", "0:v:0", "-map", "1:a:0",
        ]
        copy = ["-c", "copy"]
        suffix = final_path.suffix
        attempts = [(suffix, copy)]
        if suffix == ".mp4":
            attempts += [(".mp4", ["-c:v", "copy", "-c:a", "aac", "-b:a", "192k"]), (".mkv", copy)]

        # Stage the output on the destination volume so failed or cancelled attempts
        # leave existing files intact and can be retried from the downloaded tracks.
        with tempfile.TemporaryDirectory(dir=final_path.parent) as directory:
            for suffix, codecs in attempts:
                staged = Path(directory) / f"merged{suffix}"
                staged.unlink(missing_ok=True)
                flags = ["-movflags", "+faststart"] if suffix == ".mp4" else []
                error = await self._run_dash_ffmpeg([*cmd, *codecs, *flags, str(staged)], pause_event)
                if error is None:
                    destination = final_path.with_suffix(suffix)
                    if action == "skip" and destination.is_file():
                        return destination, True
                    if action not in {"skip", "overwrite"}:
                        destination = make_unique_path(str(destination.parent), destination.name)
                    os.replace(staged, destination)
                    return destination, False
        raise RuntimeError(f"FFmpeg 合并 DASH 视频和音频失败: {error}")

    @staticmethod
    async def _run_dash_ffmpeg(cmd: List[str], pause_event: asyncio.Event) -> Optional[str]:
        if pause_event.is_set():
            raise asyncio.CancelledError()
        launch = asyncio.create_task(asyncio.create_subprocess_exec(
            *cmd,
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.PIPE,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        ))
        try:
            process = await asyncio.shield(launch)
        except asyncio.CancelledError:
            process = await launch
            if process.returncode is None:
                with suppress(ProcessLookupError):
                    process.kill()
            await process.communicate()
            raise
        result = asyncio.create_task(process.communicate())
        paused = asyncio.create_task(pause_event.wait())
        try:
            await asyncio.wait((result, paused), return_when=asyncio.FIRST_COMPLETED)
            if pause_event.is_set():
                raise asyncio.CancelledError()
            _, stderr = result.result()
            if process.returncode != 0:
                return stderr.decode("utf-8", errors="replace").strip()[-250:]
            return None
        finally:
            paused.cancel()
            if process.returncode is None:
                with suppress(ProcessLookupError):
                    process.kill()
            await result

    def _init_segments(self, task: DownloadTask, part_path: Path, total: int, progress_offset: int) -> None:
        """Create initial byte-range segments and pre-allocate partial file."""
        # Reuse valid persisted segments when resuming
        if task.segments and part_path.exists():
            for seg in task.segments:
                if not seg.done:
                    seg.status = "pending"
            task.downloaded_size = progress_offset + sum(s.downloaded for s in task.segments)
            return

        num_threads = max(1, min(task.threads, 32))
        # Avoid tiny fragments for very small files
        if total < 256 * 1024:
            num_threads = 1
        elif total < num_threads * 128 * 1024:
            num_threads = max(1, total // (128 * 1024))

        chunk_size = total // num_threads
        segments: List[SegmentState] = []
        for i in range(num_threads):
            start = i * chunk_size
            end = (total - 1) if i == num_threads - 1 else (start + chunk_size - 1)
            segments.append(SegmentState(index=i, start=start, end=end))

        task.segments = segments
        task.downloaded_size = progress_offset

        # Pre-allocate sparse/fixed size part file
        with open(part_path, "wb") as f:
            if total > 0:
                f.seek(total - 1)
                f.write(b"\0")

        self.db.upsert_task(task)

    def _try_steal_segment(self, task: DownloadTask) -> Optional[SegmentState]:
        """IDM-style dynamic work stealing: split largest unfinished segment in half."""
        best: Optional[SegmentState] = None
        best_remaining = 0
        for seg in task.segments:
            if seg.done or seg.end < 0:
                continue
            rem = (seg.end - seg.start + 1) - seg.downloaded
            if rem > best_remaining:
                best_remaining = rem
                best = seg

        if best is None or best_remaining < MIN_STEAL_BYTES * 2:
            return None

        current_pos = best.start + best.downloaded
        mid = current_pos + (best.end - current_pos) // 2
        if mid <= current_pos or mid >= best.end:
            return None

        new_seg = SegmentState(
            index=len(task.segments),
            start=mid + 1,
            end=best.end,
            downloaded=0,
            done=False,
            status="active",
        )
        best.end = mid
        task.segments.append(new_seg)
        return new_seg

    async def _download_segmented(
        self, task: DownloadTask, pause_event: asyncio.Event, part_path: Path,
        *, track_size: Optional[int] = None, progress_offset: int = 0,
    ) -> None:
        total = task.total_size if track_size is None else track_size
        self._init_segments(task, part_path, total, progress_offset)
        headers = self._build_headers(
            task.referer, task.cookies, task.user_agent, task.extra_headers, url=task.url
        )
        proxy = self.config.proxy_url or None
        timeout = aiohttp.ClientTimeout(
            total=None, sock_connect=self.config.connect_timeout_sec, sock_read=30
        )
        connector = aiohttp.TCPConnector(limit=max(32, task.threads * 2), ssl=False)
        file_lock = self._file_locks[task.id]
        seg_lock = asyncio.Lock()
        task_bucket = self._task_buckets[task.id]

        with open(part_path, "r+b") as fh:
            async with aiohttp.ClientSession(connector=connector, timeout=timeout) as session:

                async def worker(initial_seg: SegmentState) -> None:
                    seg: Optional[SegmentState] = initial_seg
                    while seg is not None and not pause_event.is_set():
                        await self._download_one_segment(
                            session, task, seg, fh, file_lock, headers, proxy, pause_event, task_bucket,
                            progress_offset=progress_offset, require_ranges=track_size is not None,
                        )
                        if pause_event.is_set():
                            return
                        # Try to pick another pending segment or dynamically steal work
                        async with seg_lock:
                            pending = next(
                                (s for s in task.segments if not s.done and s.status == "pending"),
                                None,
                            )
                            if pending is not None:
                                pending.status = "active"
                                seg = pending
                            else:
                                seg = self._try_steal_segment(task)

                initial_pending = [s for s in task.segments if not s.done][:task.threads]
                for s in initial_pending:
                    s.status = "active"

                workers = [asyncio.create_task(worker(seg)) for seg in initial_pending]
                try:
                    await asyncio.gather(*workers)
                finally:
                    for pending_worker in workers:
                        pending_worker.cancel()
                    await asyncio.gather(*workers, return_exceptions=True)

                fh.flush()

        # Verify all segments finished
        if not pause_event.is_set():
            incomplete = [s for s in task.segments if not s.done]
            if incomplete:
                raise RuntimeError(f"仍有 {len(incomplete)} 个分片未完成下载")

    async def _download_one_segment(
        self,
        session: aiohttp.ClientSession,
        task: DownloadTask,
        seg: SegmentState,
        fh: Any,
        file_lock: threading.Lock,
        base_headers: Dict[str, str],
        proxy: Optional[str],
        pause_event: asyncio.Event,
        task_bucket: TokenBucket,
        *,
        progress_offset: int,
        require_ranges: bool,
    ) -> None:
        retries = max(1, int(self.config.retry_count))
        attempt = 0

        while not seg.done and not pause_event.is_set():
            cur_start = seg.start + seg.downloaded
            if cur_start > seg.end:
                seg.done = True
                seg.status = "done"
                return

            req_headers = dict(base_headers)
            req_headers["Range"] = f"bytes={cur_start}-{seg.end}"

            try:
                async with session.get(
                    task.final_url or task.url,
                    headers=req_headers,
                    allow_redirects=True,
                    proxy=proxy,
                ) as resp:
                    if resp.status not in (200, 206):
                        raise RuntimeError(f"HTTP {resp.status}")

                    # If server ignored Range and returned 200 on non-zero offset, fail fast
                    if resp.status == 200 and require_ranges:
                        raise _RangeNotSupported()
                    if resp.status == 200 and cur_start > 0:
                        raise RuntimeError("服务器不支持断点 Range 请求")
                    if require_ranges:
                        content_range = CONTENT_RANGE.fullmatch(resp.headers.get("Content-Range", ""))
                        if not content_range or int(content_range[1]) != cur_start:
                            raise RuntimeError("服务器返回了无效的 DASH 字节范围")

                    async for chunk in resp.content.iter_chunked(CHUNK_READ_SIZE):
                        if pause_event.is_set():
                            return
                        if not chunk:
                            continue

                        await self._global_bucket.consume(len(chunk))
                        await task_bucket.consume(len(chunk))

                        # Bound write to current segment end (in case work-stealing shrank seg.end!)
                        write_offset = seg.start + seg.downloaded
                        max_allowed = seg.end - write_offset + 1
                        if max_allowed <= 0:
                            seg.done = True
                            seg.status = "done"
                            return
                        if len(chunk) > max_allowed:
                            chunk = chunk[:max_allowed]

                        with file_lock:
                            fh.seek(write_offset)
                            fh.write(chunk)

                        seg.downloaded += len(chunk)
                        task.downloaded_size = progress_offset + sum(s.downloaded for s in task.segments)
                        self._record_bytes(task.id, len(chunk))

                        if seg.start + seg.downloaded > seg.end:
                            seg.done = True
                            seg.status = "done"
                            return

                if seg.start + seg.downloaded > seg.end:
                    seg.done = True
                    seg.status = "done"
                    return
                else:
                    raise RuntimeError("连接提前中断")

            except (asyncio.CancelledError, _RangeNotSupported):
                raise
            except Exception:
                attempt += 1
                if attempt > retries:
                    seg.status = "error"
                    raise
                await asyncio.sleep(min(self.config.retry_delay_sec * attempt, 10.0))

    async def _download_single_stream(
        self, task: DownloadTask, pause_event: asyncio.Event, part_path: Path,
        *,
        track_size: Optional[int] = None,
        audio_probe: Optional[Dict[str, Any]] = None,
        progress_offset: int = 0,
    ) -> None:
        """Single-connection download with resume if supported."""
        is_dash = track_size is not None or audio_probe is not None
        existing = part_path.stat().st_size if part_path.exists() else 0
        if audio_probe is not None:
            source_url = task.audio_url
            url = audio_probe["final_url"] or source_url
            total = audio_probe["total_size"]
            supports_range = audio_probe["supports_range"]
            if total and existing == total:
                task.downloaded_size = progress_offset + existing
                return
            seg = SegmentState(index=0, start=0, end=total - 1)
        else:
            source_url = task.url
            url = task.final_url or source_url
            total = task.total_size if track_size is None else track_size
            supports_range = task.supports_range
            if existing and len(task.segments) == 1 and task.segments[0].done:
                if existing == task.segments[0].downloaded and (not total or existing == total):
                    task.downloaded_size = progress_offset + existing
                    return
            if not task.segments:
                task.segments = [SegmentState(index=0, start=0, end=total - 1)]
            seg = task.segments[0]
        if not supports_range or (is_dash and total and existing >= total):
            existing = 0

        seg.status = "active"
        seg.done = False
        seg.downloaded = existing
        task.downloaded_size = progress_offset + existing

        headers = self._build_headers(
            task.referer, task.cookies, task.user_agent, task.extra_headers, url=source_url
        )
        if existing > 0:
            headers["Range"] = f"bytes={existing}-"

        proxy = self.config.proxy_url or None
        timeout = aiohttp.ClientTimeout(
            total=None, sock_connect=self.config.connect_timeout_sec, sock_read=30
        )
        connector = aiohttp.TCPConnector(ssl=False)
        task_bucket = self._task_buckets[task.id]

        mode = "ab" if existing else "wb"
        async with aiohttp.ClientSession(connector=connector, timeout=timeout) as session:
            async with session.get(
                url,
                headers=headers,
                allow_redirects=True,
                proxy=proxy,
            ) as resp:
                if resp.status not in (200, 206):
                    raise RuntimeError(f"HTTP {resp.status}")
                if is_dash and resp.status == 206:
                    content_range = CONTENT_RANGE.fullmatch(resp.headers.get("Content-Range", ""))
                    if not content_range or int(content_range[1]) != existing:
                        raise RuntimeError("服务器返回了无效的 DASH 字节范围")
                    if content_range[3] != "*":
                        response_total = int(content_range[3])
                        if total and response_total != total:
                            raise RuntimeError("DASH 文件大小在下载期间发生变化")
                        total = response_total
                if resp.status == 200 and existing > 0:
                    mode = "wb"
                    existing = 0
                    seg.downloaded = 0
                    task.downloaded_size = progress_offset
                if not total and resp.content_length is not None:
                    total = resp.content_length + existing
                if total:
                    seg.end = total - 1
                    if audio_probe is not None:
                        task.total_size = progress_offset + total
                    elif not is_dash:
                        task.total_size = total

                with open(part_path, mode) as fh:
                    async for chunk in resp.content.iter_chunked(CHUNK_READ_SIZE):
                        if pause_event.is_set():
                            return
                        if not chunk:
                            continue
                        await self._global_bucket.consume(len(chunk))
                        await task_bucket.consume(len(chunk))
                        fh.write(chunk)
                        seg.downloaded += len(chunk)
                        task.downloaded_size = progress_offset + seg.downloaded
                        self._record_bytes(task.id, len(chunk))
                    fh.flush()

        if is_dash and (not seg.downloaded or (total and seg.downloaded != total)):
            raise RuntimeError("DASH 轨道下载不完整")
        seg.done = True
        seg.status = "done"

    async def _download_hls(
        self, task: DownloadTask, pause_event: asyncio.Event, out_path: Path
    ) -> None:
        """Download HLS (.m3u8) stream via local ffmpeg or native segment fallback."""
        ffmpeg = find_ffmpeg(self.config.ffmpeg_path)
        task.downloaded_size = 0

        if ffmpeg:
            header_lines = []
            referer = task.referer or _default_referer_for_url(task.url)
            if referer:
                header_lines.append(f"Referer: {referer}")
            if task.cookies:
                header_lines.append(f"Cookie: {task.cookies}")
            if task.user_agent:
                header_lines.append(f"User-Agent: {task.user_agent}")
            cmd = [ffmpeg, "-y", "-hide_banner", "-loglevel", "warning"]
            if header_lines:
                cmd += ["-headers", "\r\n".join(header_lines) + "\r\n"]
            cmd += [
                "-i",
                task.final_url or task.url,
                "-c",
                "copy",
                "-bsf:a",
                "aac_adtstoasc",
                "-f",
                "mp4",
                str(out_path),
            ]

            creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            proc = await asyncio.create_subprocess_exec(
                *cmd,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                creationflags=creationflags,
            )
            last_size = 0
            try:
                while proc.returncode is None:
                    if pause_event.is_set():
                        proc.terminate()
                        await proc.wait()
                        return
                    if out_path.exists():
                        cur_size = out_path.stat().st_size
                        delta = max(0, cur_size - last_size)
                        last_size = cur_size
                        task.downloaded_size = cur_size
                        if delta > 0:
                            self._record_bytes(task.id, delta)
                    await asyncio.sleep(0.5)
                    if proc.returncode is not None:
                        break
                    try:
                        await asyncio.wait_for(proc.wait(), timeout=0.05)
                    except asyncio.TimeoutError:
                        pass
                if proc.returncode != 0:
                    err_txt = (await proc.stderr.read()).decode("utf-8", errors="ignore")
                    raise RuntimeError(f"ffmpeg 合并失败: {err_txt[-250:]}")
                return
            except asyncio.CancelledError:
                proc.terminate()
                await proc.wait()
                raise

        # Pure Python fallback: download m3u8 ts segments and concatenate
        headers = self._build_headers(
            task.referer, task.cookies, task.user_agent, task.extra_headers, url=task.url
        )
        proxy = self.config.proxy_url or None
        connector = aiohttp.TCPConnector(ssl=False)
        async with aiohttp.ClientSession(connector=connector) as session:
            m3u8_url = task.final_url or task.url
            async with session.get(m3u8_url, headers=headers, proxy=proxy) as resp:
                resp.raise_for_status()
                playlist = await resp.text()

            lines = [ln.strip() for ln in playlist.splitlines() if ln.strip() and not ln.startswith("#")]
            # If master playlist, pick the last (usually highest bandwidth) variant
            if lines and ".m3u8" in lines[-1]:
                variant_url = urljoin(m3u8_url, lines[-1])
                async with session.get(variant_url, headers=headers, proxy=proxy) as resp:
                    resp.raise_for_status()
                    playlist = await resp.text()
                m3u8_url = variant_url
                lines = [ln.strip() for ln in playlist.splitlines() if ln.strip() and not ln.startswith("#")]

            seg_urls = [urljoin(m3u8_url, ln) for ln in lines]
            if not seg_urls:
                raise RuntimeError("M3U8 播放列表中未找到有效视频分片")

            task.segments = [
                SegmentState(index=i, start=i, end=i, downloaded=0, status="pending")
                for i in range(len(seg_urls))
            ]
            with open(out_path, "wb") as out_fh:
                for i, seg_url in enumerate(seg_urls):
                    if pause_event.is_set():
                        return
                    task.segments[i].status = "active"
                    async with session.get(seg_url, headers=headers, proxy=proxy) as sresp:
                        sresp.raise_for_status()
                        data = await sresp.read()
                        out_fh.write(data)
                        task.downloaded_size += len(data)
                        self._record_bytes(task.id, len(data))
                    task.segments[i].done = True
                    task.segments[i].downloaded = 1
                    task.segments[i].status = "done"
