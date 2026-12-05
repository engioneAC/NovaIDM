"""SQLite persistence layer for NovaIDM tasks, segments, schedules, and AI chat history."""

from __future__ import annotations

import json
import sqlite3
import threading
import time
import uuid
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional

from .config import get_app_data_dir


@dataclass
class SegmentState:
    index: int
    start: int
    end: int  # inclusive byte offset; -1 means unknown/single stream
    downloaded: int = 0
    done: bool = False
    status: str = "pending"  # pending | active | done | error


@dataclass
class DownloadTask:
    id: str = field(default_factory=lambda: uuid.uuid4().hex[:12])
    url: str = ""
    final_url: str = ""
    filename: str = ""
    save_dir: str = ""
    category: str = "General"
    status: str = "queued"  # queued | probing | downloading | merging | paused | completed | error | scheduled
    total_size: int = 0
    downloaded_size: int = 0
    speed: float = 0.0  # bytes/sec (live, not persisted except 0)
    threads: int = 8
    supports_range: bool = False
    is_hls: bool = False
    speed_limit_kbps: int = 0  # 0 means inherit global / unlimited
    referer: str = ""
    cookies: str = ""
    user_agent: str = ""
    extra_headers: Dict[str, str] = field(default_factory=dict)
    page_title: str = ""
    mime_type: str = ""
    etag: str = ""
    error_message: str = ""
    schedule_at: str = ""  # ISO timestamp or HH:MM
    sha256: str = ""
    md5: str = ""
    ai_summary: str = ""
    ai_risk_note: str = ""
    created_at: float = field(default_factory=time.time)
    completed_at: float = 0.0
    segments: List[SegmentState] = field(default_factory=list)
    audio_url: str = ""
    quality_label: str = ""

    @property
    def file_path(self) -> Path:
        return Path(self.save_dir) / self.filename

    @property
    def part_path(self) -> Path:
        return Path(self.save_dir) / f"{self.filename}.novaidm.part"

    @property
    def progress(self) -> float:
        if self.status == "completed":
            return 100.0
        if self.total_size > 0:
            return min(100.0, (self.downloaded_size / self.total_size) * 100.0)
        return 0.0

    @property
    def eta_seconds(self) -> Optional[float]:
        if self.status != "downloading" or self.speed <= 0 or self.total_size <= 0:
            return None
        remaining = max(0, self.total_size - self.downloaded_size)
        return remaining / self.speed

    def to_dict(self) -> Dict[str, Any]:
        d = asdict(self)
        d["progress"] = round(self.progress, 2)
        d["eta_seconds"] = self.eta_seconds
        d["file_path"] = str(self.file_path)
        return d


class TaskDatabase:
    """Thread-safe SQLite database for tasks and AI conversations."""

    def __init__(self, db_path: Path | None = None) -> None:
        self.db_path = db_path or (get_app_data_dir() / "novaidm.db")
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._init_schema()

    def _init_schema(self) -> None:
        with self._lock, self._conn:
            cur = self._conn.cursor()
            cur.execute("BEGIN IMMEDIATE")
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS tasks (
                    id TEXT PRIMARY KEY,
                    url TEXT NOT NULL,
                    final_url TEXT DEFAULT '',
                    filename TEXT NOT NULL,
                    save_dir TEXT NOT NULL,
                    category TEXT DEFAULT 'General',
                    status TEXT DEFAULT 'queued',
                    total_size INTEGER DEFAULT 0,
                    downloaded_size INTEGER DEFAULT 0,
                    threads INTEGER DEFAULT 8,
                    supports_range INTEGER DEFAULT 0,
                    is_hls INTEGER DEFAULT 0,
                    speed_limit_kbps INTEGER DEFAULT 0,
                    referer TEXT DEFAULT '',
                    cookies TEXT DEFAULT '',
                    user_agent TEXT DEFAULT '',
                    extra_headers TEXT DEFAULT '{}',
                    page_title TEXT DEFAULT '',
                    mime_type TEXT DEFAULT '',
                    etag TEXT DEFAULT '',
                    error_message TEXT DEFAULT '',
                    schedule_at TEXT DEFAULT '',
                    sha256 TEXT DEFAULT '',
                    md5 TEXT DEFAULT '',
                    ai_summary TEXT DEFAULT '',
                    ai_risk_note TEXT DEFAULT '',
                    created_at REAL NOT NULL,
                    completed_at REAL DEFAULT 0,
                    segments_json TEXT DEFAULT '[]',
                    audio_url TEXT DEFAULT '',
                    quality_label TEXT DEFAULT ''
                )
                """
            )
            columns = {row["name"] for row in cur.execute("PRAGMA table_info(tasks)")}
            for name in ("audio_url", "quality_label"):
                if name not in columns:
                    cur.execute(f"ALTER TABLE tasks ADD COLUMN {name} TEXT DEFAULT ''")
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS ai_messages (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    role TEXT NOT NULL,
                    content TEXT NOT NULL,
                    created_at REAL NOT NULL
                )
                """
            )

    def upsert_task(self, task: DownloadTask) -> None:
        with self._lock:
            segments_json = json.dumps([asdict(s) for s in task.segments], ensure_ascii=False)
            headers_json = json.dumps(task.extra_headers or {}, ensure_ascii=False)
            self._conn.execute(
                """
                INSERT INTO tasks (
                    id, url, final_url, filename, save_dir, category, status,
                    total_size, downloaded_size, threads, supports_range, is_hls,
                    speed_limit_kbps, referer, cookies, user_agent, extra_headers,
                    page_title, mime_type, etag, error_message, schedule_at,
                    sha256, md5, ai_summary, ai_risk_note, created_at, completed_at,
                    segments_json, audio_url, quality_label
                ) VALUES (
                    ?, ?, ?, ?, ?, ?, ?,
                    ?, ?, ?, ?, ?,
                    ?, ?, ?, ?, ?,
                    ?, ?, ?, ?, ?,
                    ?, ?, ?, ?, ?, ?,
                    ?, ?, ?
                )
                ON CONFLICT(id) DO UPDATE SET
                    url=excluded.url,
                    final_url=excluded.final_url,
                    filename=excluded.filename,
                    save_dir=excluded.save_dir,
                    category=excluded.category,
                    status=excluded.status,
                    total_size=excluded.total_size,
                    downloaded_size=excluded.downloaded_size,
                    threads=excluded.threads,
                    supports_range=excluded.supports_range,
                    is_hls=excluded.is_hls,
                    speed_limit_kbps=excluded.speed_limit_kbps,
                    referer=excluded.referer,
                    cookies=excluded.cookies,
                    user_agent=excluded.user_agent,
                    extra_headers=excluded.extra_headers,
                    page_title=excluded.page_title,
                    mime_type=excluded.mime_type,
                    etag=excluded.etag,
                    error_message=excluded.error_message,
                    schedule_at=excluded.schedule_at,
                    sha256=excluded.sha256,
                    md5=excluded.md5,
                    ai_summary=excluded.ai_summary,
                    ai_risk_note=excluded.ai_risk_note,
                    completed_at=excluded.completed_at,
                    segments_json=excluded.segments_json,
                    audio_url=excluded.audio_url,
                    quality_label=excluded.quality_label
                """,
                (
                    task.id,
                    task.url,
                    task.final_url,
                    task.filename,
                    task.save_dir,
                    task.category,
                    task.status,
                    int(task.total_size),
                    int(task.downloaded_size),
                    int(task.threads),
                    1 if task.supports_range else 0,
                    1 if task.is_hls else 0,
                    int(task.speed_limit_kbps),
                    task.referer,
                    task.cookies,
                    task.user_agent,
                    headers_json,
                    task.page_title,
                    task.mime_type,
                    task.etag,
                    task.error_message,
                    task.schedule_at,
                    task.sha256,
                    task.md5,
                    task.ai_summary,
                    task.ai_risk_note,
                    float(task.created_at),
                    float(task.completed_at),
                    segments_json,
                    task.audio_url,
                    task.quality_label,
                ),
            )
            self._conn.commit()

    def _row_to_task(self, row: sqlite3.Row) -> DownloadTask:
        try:
            segs_raw = json.loads(row["segments_json"] or "[]")
            segments = [SegmentState(**s) for s in segs_raw]
        except Exception:
            segments = []
        try:
            extra_headers = json.loads(row["extra_headers"] or "{}")
        except Exception:
            extra_headers = {}

        status = row["status"]
        # Tasks left running before an unexpected exit should appear paused on restart
        if status in ("downloading", "probing", "merging"):
            status = "paused"

        return DownloadTask(
            id=row["id"],
            url=row["url"],
            final_url=row["final_url"] or "",
            filename=row["filename"],
            save_dir=row["save_dir"],
            category=row["category"] or "General",
            status=status,
            total_size=int(row["total_size"] or 0),
            downloaded_size=int(row["downloaded_size"] or 0),
            threads=int(row["threads"] or 8),
            supports_range=bool(row["supports_range"]),
            is_hls=bool(row["is_hls"]),
            speed_limit_kbps=int(row["speed_limit_kbps"] or 0),
            referer=row["referer"] or "",
            cookies=row["cookies"] or "",
            user_agent=row["user_agent"] or "",
            extra_headers=extra_headers,
            page_title=row["page_title"] or "",
            mime_type=row["mime_type"] or "",
            etag=row["etag"] or "",
            error_message=row["error_message"] or "",
            schedule_at=row["schedule_at"] or "",
            sha256=row["sha256"] or "",
            md5=row["md5"] or "",
            ai_summary=row["ai_summary"] or "",
            ai_risk_note=row["ai_risk_note"] or "",
            created_at=float(row["created_at"]),
            completed_at=float(row["completed_at"] or 0.0),
            segments=segments,
            audio_url=row["audio_url"] or "",
            quality_label=row["quality_label"] or "",
        )

    def load_all_tasks(self) -> List[DownloadTask]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM tasks ORDER BY created_at DESC"
            ).fetchall()
            return [self._row_to_task(r) for r in rows]

    def delete_task(self, task_id: str) -> None:
        with self._lock:
            self._conn.execute("DELETE FROM tasks WHERE id = ?", (task_id,))
            self._conn.commit()

    def add_ai_message(self, role: str, content: str) -> None:
        with self._lock:
            self._conn.execute(
                "INSERT INTO ai_messages (role, content, created_at) VALUES (?, ?, ?)",
                (role, content, time.time()),
            )
            self._conn.commit()

    def get_ai_messages(self, limit: int = 50) -> List[Dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT role, content, created_at FROM ai_messages ORDER BY id DESC LIMIT ?",
                (limit,),
            ).fetchall()
            return [dict(r) for r in reversed(rows)]

    def clear_ai_messages(self) -> None:
        with self._lock:
            self._conn.execute("DELETE FROM ai_messages")
            self._conn.commit()

    def close(self) -> None:
        with self._lock:
            self._conn.close()
