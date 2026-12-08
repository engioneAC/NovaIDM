"""Configuration management for NovaIDM."""

from __future__ import annotations

import json
import os
import secrets
import sys
import threading
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Dict, List, Optional
from urllib.parse import unquote, urlparse

from .categories import (
    CATEGORY_META,
    detect_category,
    infer_extension_from_mime,
    infer_extension_from_url_query,
)


_DEFAULT_INTERCEPT_EXTENSIONS = (
    "zip rar 7z tar gz exe msi dmg iso apk mp4 mkv avi mov flv webm mp3 flac wav "
    "pdf doc docx ppt pptx xls xlsx epub bin"
)


def get_app_data_dir() -> Path:
    """Return persistent local data directory next to the executable or project root."""
    if getattr(sys, "frozen", False):
        base = Path(sys.executable).resolve().parent / "data"
    else:
        base = Path(__file__).resolve().parent.parent / "data"
    base.mkdir(parents=True, exist_ok=True)
    return base


def get_default_download_dir() -> str:
    """Return user's Downloads/NovaIDM directory."""
    downloads = Path.home() / "Downloads" / "NovaIDM"
    downloads.mkdir(parents=True, exist_ok=True)
    return str(downloads)


@dataclass
class GPTConfig:
    enabled: bool = True
    provider: str = "openai"  # openai | deepseek | ollama | custom
    base_url: str = field(
        default_factory=lambda: os.environ.get("OPENAI_BASE_URL", "https://api.openai.com/v1")
    )
    api_key: str = field(default_factory=lambda: os.environ.get("OPENAI_API_KEY", ""))
    model: str = "gpt-4o-mini"
    temperature: float = 0.3
    timeout: int = 60
    auto_ai_rename: bool = False
    system_prompt: str = (
        "你是 NovaIDM 的内置 AI 下载助手，精通网络下载管理、媒体流分析、文件安全评估与文件整理。"
        "回答要简洁、准确、使用中文。当用户要求执行下载操作时，优先调用可用操作指令。"
    )


@dataclass
class CategoryRule:
    key: str
    name: str
    extensions: str
    save_dir: str
    use_last_save_dir: bool = False
    last_save_dir: str = ""
    builtin: bool = True


@dataclass
class AppConfig:
    download_dir: str = field(default_factory=get_default_download_dir)
    default_threads: int = 8
    max_concurrent_downloads: int = 3
    global_speed_limit_kbps: int = 0  # 0 means unlimited
    retry_count: int = 5
    retry_delay_sec: float = 2.0
    connect_timeout_sec: int = 20
    user_agent: str = (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
    )
    proxy_url: str = ""  # e.g. http://127.0.0.1:7890 or socks5://127.0.0.1:1080
    clipboard_monitor: bool = True
    minimize_to_tray: bool = True
    start_on_boot: bool = False
    auto_register_native_host: bool = True
    extra_extension_ids: List[str] = field(default_factory=list)
    show_notifications: bool = True
    auto_categorize_folders: bool = True
    theme: str = "light"  # light | dark (Notion daylight default)
    bridge_host: str = "127.0.0.1"
    bridge_port: int = 17890
    bridge_token: str = field(default_factory=lambda: secrets.token_hex(16))
    show_dialog_on_browser_capture: bool = True
    ffmpeg_path: str = ""
    category_dirs: Dict[str, str] = field(default_factory=dict)
    gpt: GPTConfig = field(default_factory=GPTConfig)
    categories: List[CategoryRule] = field(default_factory=list)
    temp_dir: str = ""
    use_server_timestamp: bool = False
    duplicate_file_action: str = "rename"
    play_sound_on_complete: bool = True
    complete_sound_path: str = ""
    intercept_extensions: List[str] = field(default_factory=_DEFAULT_INTERCEPT_EXTENSIONS.split)
    excluded_domains: List[str] = field(default_factory=lambda: ["localhost", "127.0.0.1"])
    min_intercept_size_mb: float = 1.0

    def __post_init__(self) -> None:
        self.ensure_category_dirs()

    def ensure_category_dirs(self) -> None:
        previous_dirs = getattr(self, "_mirrored_category_dirs", {})
        previous_base = Path(getattr(self, "_category_base_dir", self.download_dir))
        rules = {rule.key: rule for rule in self.categories}
        base = Path(self.download_dir)
        defaults = {key: str(base if key == "General" else base / key) for key, _, _ in CATEGORY_META}
        for key, name, extensions in CATEGORY_META:
            if key not in rules:
                rule = CategoryRule(key, name, extensions, self.category_dirs.get(key) or defaults[key])
                self.categories.append(rule)
                rules[key] = rule
            rules[key].builtin = True
        for rule in self.categories:
            key = rule.key
            current = self.category_dirs.get(key)
            previous = previous_dirs.get(key)
            if previous is not None and rule.save_dir == previous:
                if current != previous:
                    rule.save_dir = current or defaults.get(key, self.download_dir)
                elif base != previous_base and rule.builtin:
                    old_default = previous_base if key == "General" else previous_base / key
                    if Path(previous) == old_default:
                        rule.save_dir = defaults[key]
                    elif key == "General" and Path(previous) == previous_base / key:
                        rule.save_dir = str(base / key)
            rule.save_dir = rule.save_dir or current or defaults.get(key, self.download_dir)
            self.category_dirs[key] = rule.save_dir
        self._mirrored_category_dirs = {rule.key: rule.save_dir for rule in self.categories}
        self._category_base_dir = self.download_dir

    def get_category_rule(self, key: str) -> Optional[CategoryRule]:
        return next((rule for rule in self.categories if rule.key == key), None)

    def get_category_labels(self) -> Dict[str, str]:
        return {rule.key: rule.name for rule in self.categories}

    def detect_category_for_file(self, filename: str = "", content_type: str = "", url: str = "") -> str:
        extensions = (
            Path(filename).suffix,
            Path(unquote(urlparse(url).path)).suffix,
            infer_extension_from_url_query(url),
            infer_extension_from_mime(content_type),
        )
        rules = sorted(self.categories, key=lambda rule: rule.builtin)
        for extension in extensions:
            ext = extension.lower().lstrip(".")
            if ext:
                for rule in rules:
                    if ext in rule.extensions.lower().split():
                        return rule.key
        return detect_category(filename, content_type, url)

    def get_save_dir_for_category(self, category: str) -> str:
        self.ensure_category_dirs()
        rule = self.get_category_rule(category)
        target = self.download_dir
        if rule and rule.use_last_save_dir and rule.last_save_dir:
            target = rule.last_save_dir
        elif rule and self.auto_categorize_folders:
            target = rule.save_dir
        Path(target).mkdir(parents=True, exist_ok=True)
        return target

    def record_last_save_dir(self, category: str, save_dir: str) -> None:
        rule = self.get_category_rule(category)
        if rule:
            rule.last_save_dir = save_dir

    def add_custom_category(
        self, name: str, extensions: str, save_dir: str, use_last_save_dir: bool = False
    ) -> CategoryRule:
        index = 1
        while self.get_category_rule(f"Custom_{index}"):
            index += 1
        normalized = " ".join(ext.lstrip(".") for ext in extensions.lower().replace(",", " ").split())
        rule = CategoryRule(
            f"Custom_{index}", name, normalized, save_dir or self.download_dir,
            use_last_save_dir=use_last_save_dir, builtin=False,
        )
        self.categories.append(rule)
        self.ensure_category_dirs()
        return rule

    def delete_custom_category(self, key: str) -> bool:
        rule = self.get_category_rule(key)
        if not rule or rule.builtin:
            return False
        self.categories.remove(rule)
        self.category_dirs.pop(key, None)
        self._mirrored_category_dirs.pop(key, None)
        return True


class ConfigManager:
    """Loads and saves AppConfig as JSON."""

    def __init__(self, config_path: Path | None = None) -> None:
        self.config_path = config_path or (get_app_data_dir() / "config.json")
        self._save_lock = threading.RLock()
        self.config = self.load()

    def load(self) -> AppConfig:
        if self.config_path.exists():
            try:
                raw = json.loads(self.config_path.read_text(encoding="utf-8"))
                gpt_raw = raw.pop("gpt", {})
                gpt_fields = {k: v for k, v in gpt_raw.items() if k in GPTConfig.__dataclass_fields__}
                rules = []
                for rule in raw.get("categories") or []:
                    if not isinstance(rule, dict) or not rule.get("key"):
                        continue
                    key = rule["key"]
                    fields = {k: v for k, v in rule.items() if k in CategoryRule.__dataclass_fields__}
                    fields.setdefault("name", key)
                    fields.setdefault("extensions", "")
                    fields.setdefault("save_dir", "")
                    fields.setdefault("builtin", key in {key for key, _, _ in CATEGORY_META})
                    rules.append(CategoryRule(**fields))
                raw["categories"] = rules
                app_fields = {k: v for k, v in raw.items() if k in AppConfig.__dataclass_fields__}
                return AppConfig(**app_fields, gpt=GPTConfig(**gpt_fields))
            except Exception:
                pass
        cfg = AppConfig()
        cfg.ensure_category_dirs()
        self.save(cfg)
        return cfg

    def save(self, config: AppConfig | None = None) -> None:
        with self._save_lock:
            if config is not None:
                self.config = config
            self.config.ensure_category_dirs()
            self.config_path.parent.mkdir(parents=True, exist_ok=True)
            data = asdict(self.config)
            temporary = self.config_path.with_suffix(".tmp")
            temporary.write_text(
                json.dumps(data, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
            temporary.replace(self.config_path)
