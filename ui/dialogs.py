"""NovaIDM's download, batch, settings, and browser integration dialogs."""

from __future__ import annotations

import re
import sqlite3
from copy import deepcopy
from dataclasses import MISSING
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

from PyQt5.QtCore import QPointF, QSignalBlocker, Qt, QTimer, QUrl
from PyQt5.QtGui import QDesktopServices, QPainter, QPen
from PyQt5.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QDialog, QDialogButtonBox, QDoubleSpinBox,
    QFileDialog, QFormLayout, QFrame, QHBoxLayout, QHeaderView, QInputDialog, QLineEdit, QListWidget,
    QMessageBox, QPlainTextEdit, QPushButton, QScrollArea, QSizePolicy, QSpinBox, QStackedWidget,
    QStyle, QStyleOptionButton, QTableWidget, QTabWidget, QToolButton, QVBoxLayout, QWidget,
)

if __package__ == "ui":
    from core.batch import extract_urls_from_text, grab_links_from_webpage
    from core.categories import (
        CATEGORY_LABELS, detect_category, infer_filename_from_headers_or_url,
        is_generic_filename, sanitize_filename,
    )
    from core.downloader import find_ffmpeg
else:
    from ..core.batch import extract_urls_from_text, grab_links_from_webpage
    from ..core.categories import (
        CATEGORY_LABELS, detect_category, infer_filename_from_headers_or_url,
        is_generic_filename, sanitize_filename,
    )
    from ..core.downloader import find_ffmpeg

from .widgets import (
    ACTIVE_STATUSES, STATUS_LABELS, AsyncJobs, is_http_url, plain_label,
    size_label, update_table_cell,
)


EXTENSION_DIR = Path(__file__).resolve().parents[1] / "extension"
DEFAULT_COMPLETE_SOUND = EXTENSION_DIR.parents[1] / "download-complete.wav"
_SCHEDULE = re.compile(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]\Z")


def _spin(minimum, maximum, value, suffix="", parent=None):
    field = QSpinBox(parent)
    field.setRange(minimum, maximum)
    field.setValue(value)
    field.setSuffix(suffix)
    return field


def limit_spin(value=0, parent=None):
    field = _spin(0, 1_000_000, value, " KB/s", parent)
    field.setSpecialValueText("不限速")
    return field


def _directory_picker(edit, parent):
    row = QWidget(objectName="formRow")
    layout = QHBoxLayout(row)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.addWidget(edit, 1)
    button = QPushButton("浏览…")
    layout.addWidget(button)

    def browse():
        selected = QFileDialog.getExistingDirectory(parent, "选择保存目录", edit.text())
        if selected:
            edit.setText(selected)
            edit.textEdited.emit(selected)

    button.clicked.connect(browse)
    return row


def _dialog_buttons(dialog, accept="保存"):
    buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
    buttons.button(QDialogButtonBox.Save).setText(accept)
    buttons.button(QDialogButtonBox.Cancel).setText("取消")
    buttons.accepted.connect(dialog.accept)
    buttons.rejected.connect(dialog.reject)
    return buttons


def _role_label(text, role):
    label = plain_label(text)
    label.setObjectName(role)
    label.setWordWrap(True)
    return label


def _info_callout(text):
    frame = QFrame(objectName="infoCallout")
    layout = QVBoxLayout(frame)
    layout.setContentsMargins(14, 10, 14, 10)
    layout.addWidget(_role_label(text, "calloutText"))
    return frame


def _dialog_header(title, subtitle=""):
    frame = QFrame(objectName="dialogHeader")
    layout = QVBoxLayout(frame)
    layout.setContentsMargins(24, 18, 24, 14)
    layout.setSpacing(4)
    layout.addWidget(_role_label(title, "pageTitle"))
    if subtitle:
        layout.addWidget(_role_label(subtitle, "pageSubtitle"))
    return frame


def _next_schedule(value):
    if not value:
        return ""
    if not _SCHEDULE.fullmatch(value):
        raise ValueError("请输入有效的 24 小时时间（HH:MM）。")
    now = datetime.now()
    hour, minute = map(int, value.split(":"))
    target = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
    if target <= now:
        target += timedelta(days=1)
    return target.isoformat(timespec="minutes")


def _warning(parent, message):
    box = QMessageBox(QMessageBox.Warning, "NovaIDM", str(message), QMessageBox.Ok, parent)
    box.setTextFormat(Qt.PlainText)
    box.exec_()


def play_completion_sound(sound_path=""):
    import winsound

    if sound_path or DEFAULT_COMPLETE_SOUND.is_file():
        winsound.PlaySound(
            sound_path or str(DEFAULT_COMPLETE_SOUND),
            winsound.SND_FILENAME | winsound.SND_ASYNC,
        )
    else:
        winsound.PlaySound("SystemNotification", winsound.SND_ALIAS | winsound.SND_ASYNC)


def category_labels(config):
    return getattr(config, "get_category_labels", lambda: CATEGORY_LABELS)()


def _detect_category(config, filename="", content_type="", url=""):
    return getattr(config, "detect_category_for_file", detect_category)(filename, content_type, url)


def _normalized_extensions(value):
    return list(dict.fromkeys(
        extension for token in re.split(r"[,，\s]+", value.lower())
        if (extension := token.lstrip("."))
    ))


def open_extension_directory(parent):
    if not QDesktopServices.openUrl(QUrl.fromLocalFile(str(EXTENSION_DIR))):
        _warning(parent, f"无法打开扩展目录：{EXTENSION_DIR}")


def _risk_note(result):
    level = result.get("risk_level") or result.get("risk") or ""
    labels = {
        "safe": "可见风险较低", "low": "低风险", "medium": "中风险",
        "caution": "需核实来源", "high": "高风险", "unknown": "风险未知",
    }
    label = labels.get(str(level).lower(), str(level))
    note = str(result.get("risk_note") or result.get("note") or result.get("reason") or "")
    return " · ".join(part for part in (label, note) if part)


def _add_task(engine, **options):
    """Reserve distinct names even for tasks whose output files do not exist yet."""
    url = options["url"]
    name = sanitize_filename(options.get("filename") or infer_filename_from_headers_or_url(url))
    if ".m3u8" in QUrl(url).path().lower() and not name.lower().endswith(".mp4"):
        name = sanitize_filename(f"{Path(name).stem}.mp4")
    category = options.get("category") or _detect_category(
        engine.config, name, options.get("mime_type", ""), url,
    )
    directory = options.get("save_dir") or engine.config.get_save_dir_for_category(category)
    options.update(filename=name, category=category, save_dir=directory)
    if getattr(engine.config, "duplicate_file_action", "rename") != "rename":
        return engine.add_task(**options)
    used = {
        str(task.file_path.resolve()).casefold() for task in engine.get_all_tasks()
    }
    candidate = name
    counter = 1
    while True:
        path = Path(directory) / candidate
        if (str(path.resolve()).casefold() not in used
                and not path.exists() and not path.with_name(f"{candidate}.novaidm.part").exists()):
            break
        candidate = f"{Path(name).stem} ({counter}){Path(name).suffix}"
        counter += 1
    options.update(filename=candidate, category=category, save_dir=directory)
    return engine.add_task(**options)


class AddDownloadDialog(QDialog):
    def __init__(self, engine, gpt_service, prefill=None, parent=None, *, config_manager=None):
        super().__init__(parent)
        self.engine = engine
        self.config_manager = config_manager or getattr(engine, "config_manager", None)
        self.gpt_service = gpt_service
        self.prefill = dict(prefill or {})
        self.task = None
        self._info = {}
        self._probed_key = None
        self._probe_future = None
        self._suggestion_future = None
        self._custom_dir_edited = bool(self.prefill.get("save_dir"))
        self._category_edited = False
        self._filename_edited = False
        self._name_suggested = False
        self._edit_revision = 0
        self._risk = ""
        self._auto_suggested_key = None
        self.jobs = AsyncJobs(engine, self)
        self.finished.connect(lambda: self.jobs.cancel_all())
        self.setWindowTitle("新建下载")
        self.resize(700, 510)
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        root.addWidget(_dialog_header("新建下载", "多线程断点续传下载 · 自动探测文件大小与智能分类"))

        body = QWidget()
        layout = QVBoxLayout(body)
        layout.setContentsMargins(24, 18, 24, 16)
        layout.setSpacing(14)
        self.dash_banner = None
        if self.prefill.get("audio_url"):
            quality = self.prefill.get("quality_label")
            stream = f"DASH · {quality}" if quality else "DASH"
            self.dash_banner = _info_callout(
                f"检测到音视频分离流（{stream}），下载完成后将自动通过 FFmpeg 无损合并音画。"
            )
            layout.addWidget(self.dash_banner)

        card = QFrame(objectName="settingsCard")
        card_layout = QVBoxLayout(card)
        card_layout.setContentsMargins(18, 16, 18, 16)
        card_layout.setSpacing(12)
        form = QFormLayout()
        form.setHorizontalSpacing(16)
        form.setVerticalSpacing(11)
        form.setFieldGrowthPolicy(QFormLayout.AllNonFixedFieldsGrow)
        card_layout.addLayout(form)
        self.url = QLineEdit(self.prefill.get("url") or "")
        self.url.setPlaceholderText("https://example.com/file.zip")
        self.filename = QLineEdit(self.prefill.get("filename") or "")
        self.category = QComboBox()
        for key, label in category_labels(engine.config).items():
            self.category.addItem(label, key)
        self.directory = QLineEdit(self.prefill.get("save_dir") or "")
        self.threads = _spin(1, 32, engine.config.default_threads)
        self.speed_limit = limit_spin()
        self.schedule = QLineEdit()
        self.schedule.setPlaceholderText("HH:MM（留空立即）")
        initial_category = self.prefill.get("category") or _detect_category(
            engine.config, self.filename.text(), self._prefill_mime_type(), self.url.text().strip(),
        )
        self._set_category(initial_category)
        self._sync_directory()

        cat_threads = QWidget(objectName="formRow")
        ct_layout = QHBoxLayout(cat_threads)
        ct_layout.setContentsMargins(0, 0, 0, 0)
        ct_layout.setSpacing(12)
        ct_layout.addWidget(self.category, 2)
        t_lbl = _role_label("线程数", "fieldHint")
        t_lbl.setWordWrap(False)
        ct_layout.addWidget(t_lbl)
        ct_layout.addWidget(self.threads, 1)

        limit_sched = QWidget(objectName="formRow")
        ls_layout = QHBoxLayout(limit_sched)
        ls_layout.setContentsMargins(0, 0, 0, 0)
        ls_layout.setSpacing(12)
        ls_layout.addWidget(self.speed_limit, 1)
        s_lbl = _role_label("计划时间", "fieldHint")
        s_lbl.setWordWrap(False)
        ls_layout.addWidget(s_lbl)
        ls_layout.addWidget(self.schedule, 1)

        form.addRow("下载链接", self.url)
        form.addRow("文件名", self.filename)
        form.addRow("分类与线程", cat_threads)
        form.addRow("保存目录", _directory_picker(self.directory, self))
        form.addRow("限速与计划", limit_sched)
        layout.addWidget(card)

        status_row = QHBoxLayout()
        status_row.setSpacing(10)
        self.metadata = plain_label()
        self.metadata.setObjectName("badge")
        self.metadata.setWordWrap(True)
        status_row.addWidget(self.metadata, 1)
        self.suggest = QPushButton("✦ GPT 智能命名 && 评估", objectName="primarySubtle")
        self.suggest.clicked.connect(self._suggest_name)
        status_row.addWidget(self.suggest)
        layout.addLayout(status_row)

        self.risk_badge = plain_label()
        self.risk_badge.setObjectName("badge")
        self.risk_badge.setWordWrap(True)
        self.risk_badge.hide()
        layout.addWidget(self.risk_badge)

        advanced_toggle = QToolButton()
        advanced_toggle.setObjectName("headerGhost")
        advanced_toggle.setText("高级请求选项（Referer / Cookies / User-Agent）")
        advanced_toggle.setCheckable(True)
        advanced_toggle.setArrowType(Qt.RightArrow)
        advanced_toggle.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
        layout.addWidget(advanced_toggle, alignment=Qt.AlignLeft)
        self.advanced = QFrame(objectName="settingsCard")
        advanced_form = QFormLayout(self.advanced)
        advanced_form.setContentsMargins(16, 12, 16, 12)
        advanced_form.setHorizontalSpacing(14)
        advanced_form.setVerticalSpacing(9)
        self.referer = QLineEdit(self.prefill.get("referer") or "")
        self.cookies = QLineEdit(self.prefill.get("cookies") or "")
        self.cookies.setEchoMode(QLineEdit.Password)
        self.user_agent = QLineEdit(self.prefill.get("user_agent") or "")
        self.user_agent.setPlaceholderText(engine.config.user_agent)
        advanced_form.addRow("Referer", self.referer)
        advanced_form.addRow("Cookies", self.cookies)
        advanced_form.addRow("User-Agent", self.user_agent)
        layout.addWidget(self.advanced)
        advanced_toggle.toggled.connect(self.advanced.setVisible)
        advanced_toggle.toggled.connect(
            lambda visible: advanced_toggle.setArrowType(Qt.DownArrow if visible else Qt.RightArrow)
        )
        self.advanced.hide()
        layout.addStretch()
        root.addWidget(body, 1)

        footer = QFrame(objectName="dialogFooter")
        controls = QHBoxLayout(footer)
        controls.setContentsMargins(24, 12, 24, 12)
        controls.setSpacing(10)
        controls.addStretch()
        cancel = QPushButton("取消")
        self.later = QPushButton("稍后下载（加入队列）")
        self.start = QPushButton("立即下载", objectName="primaryPill")
        self.start.setDefault(True)
        self.start.clicked.connect(lambda: self._submit(True))
        self.later.clicked.connect(lambda: self._submit(False))
        cancel.clicked.connect(self.reject)
        for button in (cancel, self.later, self.start):
            controls.addWidget(button)
        root.addWidget(footer)

        self._probe_timer = QTimer(self)
        self._probe_timer.setSingleShot(True)
        self._probe_timer.setInterval(450)
        self._probe_timer.timeout.connect(self._probe)
        self.finished.connect(lambda: self._probe_timer.stop())
        self.url.textChanged.connect(self._source_changed)
        for field in (self.referer, self.cookies, self.user_agent):
            field.textChanged.connect(self._source_changed)
        self.category.currentIndexChanged.connect(self._sync_directory)
        self.category.activated.connect(self._category_changed)
        self.filename.textEdited.connect(self._name_edited)
        self.directory.textEdited.connect(self._save_dir_edited)
        self._source_changed()

    def _set_category(self, value):
        match = self.category.findData(value)
        if match < 0:
            match = self.category.findText(str(value))
        if match >= 0:
            self.category.setCurrentIndex(match)
        return match >= 0

    def _sync_directory(self):
        if self._custom_dir_edited:
            return
        cfg = self.engine.config
        try:
            self.directory.setText(cfg.get_save_dir_for_category(self.category.currentData()))
        except OSError:
            self.directory.setText(cfg.download_dir)

    def _category_changed(self):
        self._category_edited = True
        self._edit_revision += 1

    def _name_edited(self):
        self._filename_edited = True
        self._edit_revision += 1
        if not self._category_edited:
            self._set_category(_detect_category(
                self.engine.config, self.filename.text(), self._mime_type(), self.url.text().strip(),
            ))

    def _save_dir_edited(self):
        self._custom_dir_edited = True

    def _matches_prefill_url(self):
        return self.url.text().strip() == (self.prefill.get("url") or "").strip()

    def _prefill_mime_type(self):
        return (self.prefill.get("mime_type") or "") if self._matches_prefill_url() else ""

    def _mime_type(self):
        probed = (self._info.get("mime_type") or "").partition(";")[0].strip().lower()
        prefill = self._prefill_mime_type()
        if prefill and probed in ("", "application/octet-stream"):
            return prefill
        return self._info.get("mime_type") or prefill

    def _source(self):
        return tuple(
            field.text().strip() for field in (self.url, self.referer, self.cookies, self.user_agent)
        )

    def _source_changed(self):
        self.jobs.cancel(self._probe_future)
        self.jobs.cancel(self._suggestion_future)
        self._probe_future = self._suggestion_future = None
        self._info = {}
        self._probed_key = None
        self._risk = ""
        self.risk_badge.hide()
        self._probe_timer.stop()
        url = self.url.text().strip()
        valid = is_http_url(url)
        if self.dash_banner is not None:
            self.dash_banner.setVisible(valid and self._matches_prefill_url())
        self.start.setEnabled(valid)
        self.later.setEnabled(valid)
        self.suggest.setEnabled(valid and self.gpt_service.is_configured())
        self.metadata.setText("正在探测链接…" if valid else "请输入 HTTP 或 HTTPS 下载链接")
        if valid:
            if not self._filename_edited and not self._name_suggested:
                hint = self.prefill.get("filename") if self._matches_prefill_url() else ""
                self.filename.setText(hint or infer_filename_from_headers_or_url(url))
            if not self._category_edited:
                category = self.prefill.get("category") if self._matches_prefill_url() else ""
                if not category or not self._set_category(category):
                    self._set_category(_detect_category(
                        self.engine.config, self.filename.text(), self._mime_type(), url,
                    ))
            self._probe_timer.start()

    def _probe(self):
        source = self._source()
        url, referer, cookies, agent = source
        self._probe_future = self.jobs.submit(
            self.engine.probe_url(url, referer=referer, cookies=cookies, user_agent=agent,
                                  extra_headers=self.prefill.get("extra_headers")),
            lambda info: self._show_probe(source, info),
            lambda error: self.metadata.setText(f"探测失败：{error}"),
        )

    def _show_probe(self, source, info):
        if source != self._source():
            return
        self._info = info
        self._probed_key = source
        range_text = "支持断点续传" if info.get("supports_range") else "未确认断点续传"
        file_size = size_label(info.get("total_size", 0))
        self.metadata.setText(f"大小 {file_size}  ·  {range_text}")
        current_name = self.filename.text().strip()
        probed_name = info.get("filename") or ""
        current_suffix = Path(current_name).suffix.lower()
        probed_suffix = Path(probed_name).suffix.lower()
        has_dash_audio = bool(self.prefill.get("audio_url") and self._matches_prefill_url())
        has_meaningful_current = bool(current_name) and not is_generic_filename(current_name)

        if probed_name and not (self._filename_edited or self._name_suggested):
            if not has_meaningful_current:
                if not is_generic_filename(probed_name) or not current_name:
                    candidate = probed_name
                    if has_dash_audio and Path(candidate).suffix.lower() == ".m4s":
                        candidate = f"{Path(candidate).stem}.mp4"
                    self.filename.setText(candidate)
                elif current_suffix in ("", ".bin") and probed_suffix not in ("", ".bin"):
                    ext = ".mp4" if (has_dash_audio and probed_suffix == ".m4s") else probed_suffix
                    self.filename.setText(f"{Path(current_name).stem}{ext}")
            elif current_suffix in ("", ".bin") and probed_suffix not in ("", ".bin"):
                # Preserve meaningful prefilled title; only append missing real extension
                ext = ".mp4" if (has_dash_audio and probed_suffix == ".m4s") else probed_suffix
                self.filename.setText(f"{Path(current_name).stem}{ext}")
        if not self._category_edited:
            self._set_category(_detect_category(
                self.engine.config, self.filename.text(), self._mime_type(), info.get("final_url") or source[0],
            ))
        if (self.engine.config.gpt.auto_ai_rename and not self._filename_edited
                and not self._name_suggested
                and self._auto_suggested_key != source and self.suggest.isEnabled()):
            self._auto_suggested_key = source
            self._suggest_name()

    def _suggest_name(self):
        source = self._source()
        revision = self._edit_revision
        info = self._info if self._probed_key == source else {}
        self.suggest.setEnabled(False)
        self._show_risk("正在请求 GPT 评估…")

        def show(result):
            if source != self._source():
                return
            if revision == self._edit_revision:
                if result.get("filename"):
                    self.filename.setText(sanitize_filename(result["filename"]))
                    self._name_suggested = True
                if not self._category_edited:
                    category = result.get("category")
                    if not category or not self._set_category(category):
                        self._set_category(_detect_category(
                            self.engine.config, self.filename.text(), self._mime_type(), source[0],
                        ))
            self._risk = _risk_note(result)
            self._show_risk(self._risk or "GPT 未返回风险说明", result.get("risk_level") or "")
            self.suggest.setEnabled(True)

        def failed(error):
            self._show_risk(f"GPT 评估失败：{error}")
            self.suggest.setEnabled(True)

        self._suggestion_future = self.jobs.submit(
            self.gpt_service.suggest_filename_and_category(
                source[0], page_title=self.prefill.get("page_title") or "",
                current_filename=self.filename.text().strip(),
                mime_type=self._mime_type(), total_size=info.get("total_size", 0),
            ),
            show, failed,
        )

    def _show_risk(self, text, level=""):
        self.risk_badge.setProperty("risk", str(level).lower())
        style = self.risk_badge.style()
        style.unpolish(self.risk_badge)
        style.polish(self.risk_badge)
        self.risk_badge.setText(text)
        self.risk_badge.show()

    def accept(self):
        self._submit(True)

    def _submit(self, start):
        url, referer, cookies, agent = self._source()
        if not is_http_url(url):
            return
        tracks = {}
        if self.prefill.get("audio_url") and self._matches_prefill_url():
            tracks = dict(audio_url=self.prefill["audio_url"], quality_label=self.prefill.get("quality_label") or "")
        try:
            scheduled = _next_schedule(self.schedule.text().strip())
            self.task = _add_task(
                self.engine, url=url, filename=self.filename.text().strip(),
                category=self.category.currentData(), save_dir=self.directory.text().strip(),
                threads=self.threads.value(), speed_limit_kbps=self.speed_limit.value(),
                schedule_at=scheduled, referer=referer, cookies=cookies, user_agent=agent,
                page_title=self.prefill.get("page_title") or "",
                mime_type=self._mime_type(),
                extra_headers=self.prefill.get("extra_headers"), ai_risk_note=self._risk,
                auto_start=start, **tracks,
            )
        except TypeError as exc:
            if not any(f"unexpected keyword argument '{key}'" in str(exc) for key in tracks):
                raise
            _warning(self, "当前下载引擎尚未支持 DASH 音视频分离流。")
            return
        except (ValueError, OSError, RuntimeError, sqlite3.Error) as exc:
            _warning(self, str(exc))
            return
        if self.task is None:
            return
        record = getattr(self.engine.config, "record_last_save_dir", None)
        if record is not None and self.config_manager is not None and self.task.save_dir:
            try:
                record(self.task.category, self.task.save_dir)
                self.config_manager.save()
            except (ValueError, OSError) as exc:
                _warning(self, f"任务已添加，但无法保存上次使用的目录：{exc}")
        super().accept()


class BatchDownloadDialog(QDialog):
    def __init__(self, engine, gpt_service, parent=None):
        super().__init__(parent)
        self.engine = engine
        self.gpt_service = gpt_service
        self.jobs = AsyncJobs(engine, self)
        self.finished.connect(lambda: self.jobs.cancel_all())
        self.setWindowTitle("批量导入链接")
        self.resize(920, 660)
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        root.addWidget(_dialog_header("批量导入与站点抓取", "支持通配符范围展开、GPT 文本链接筛选与整页资源解析"))

        body = QWidget()
        layout = QVBoxLayout(body)
        layout.setContentsMargins(24, 16, 24, 16)
        layout.setSpacing(12)
        self.tabs = QTabWidget()
        layout.addWidget(self.tabs, 1)
        self.tables = []
        self.items = [[], []]

        manual = QWidget()
        manual_layout = QVBoxLayout(manual)
        manual_layout.setContentsMargins(16, 14, 16, 14)
        manual_layout.setSpacing(10)
        self.source = QPlainTextEdit()
        self.source.setPlaceholderText("粘贴含链接的文本或输入 https://example.com/file_[01-20].zip")
        self.source.setMaximumHeight(125)
        manual_layout.addWidget(self.source)
        actions = QHBoxLayout()
        actions.setSpacing(8)
        preview = QPushButton("预览链接")
        preview.clicked.connect(self._preview)
        actions.addWidget(preview)
        self.audit = QPushButton("✦ GPT 智能提取并安全审查", objectName="primarySubtle")
        self.audit.setEnabled(gpt_service.is_configured())
        self.audit.clicked.connect(self._audit)
        actions.addWidget(self.audit)
        actions.addStretch()
        self.audit_status = _role_label("", "fieldHint")
        actions.addWidget(self.audit_status)
        manual_layout.addLayout(actions)
        self._make_results(manual_layout)
        self.tabs.addTab(manual, "通配符 / 文本链接")

        site = QWidget()
        site_layout = QVBoxLayout(site)
        site_layout.setContentsMargins(16, 14, 16, 14)
        site_layout.setSpacing(10)
        fields = QFormLayout()
        fields.setHorizontalSpacing(14)
        fields.setVerticalSpacing(10)
        self.page = QLineEdit()
        self.page.setPlaceholderText("https://")
        self.extensions = QLineEdit()
        self.extensions.setPlaceholderText("mp4,zip,pdf（可留空）")
        fields.addRow("网页链接", self.page)
        fields.addRow("后缀筛选", self.extensions)
        site_layout.addLayout(fields)
        site_actions = QHBoxLayout()
        self.grab = QPushButton("抓取网页链接", objectName="primarySubtle")
        self.grab.clicked.connect(self._grab)
        site_actions.addWidget(self.grab)
        self.grab_status = _role_label("", "fieldHint")
        site_actions.addWidget(self.grab_status, 1)
        site_layout.addLayout(site_actions)
        self._make_results(site_layout)
        self.tabs.addTab(site, "网页站点抓取")
        root.addWidget(body, 1)

        footer = QFrame(objectName="dialogFooter")
        controls = QHBoxLayout(footer)
        controls.setContentsMargins(24, 12, 24, 12)
        controls.setSpacing(10)
        for checked, text in ((True, "全选"), (False, "全不选")):
            button = QPushButton(text)
            button.clicked.connect(lambda _unused=False, state=checked: self._set_checked(state))
            controls.addWidget(button)
        controls.addStretch()
        self.start = QCheckBox("立即下载")
        self.start.setChecked(True)
        controls.addWidget(self.start)
        close = QPushButton("关闭")
        close.clicked.connect(self.reject)
        add = QPushButton("添加勾选的链接", objectName="primaryPill")
        add.clicked.connect(self._add_selected)
        controls.addWidget(close)
        controls.addWidget(add)
        root.addWidget(footer)

        self._preview_timer = QTimer(self)
        self._preview_timer.setSingleShot(True)
        self._preview_timer.setInterval(400)
        self._preview_timer.timeout.connect(self._preview)
        self.source.textChanged.connect(self._source_edited)
        self.page.textChanged.connect(self._site_edited)
        self.extensions.textChanged.connect(self._site_edited)
        self.finished.connect(lambda: self._preview_timer.stop())

    def _source_edited(self):
        self.items[0] = []
        self.tables[0].setRowCount(0)
        self.audit_status.clear()
        self._preview_timer.start()

    def _site_edited(self):
        self.items[1] = []
        self.tables[1].setRowCount(0)
        self.grab_status.clear()

    def _make_results(self, layout):
        table = QTableWidget(0, 4)
        table.setHorizontalHeaderLabels(("文件名", "分类", "风险 / 说明", "链接"))
        table.horizontalHeader().setSectionResizeMode(3, QHeaderView.Stretch)
        for column, width in enumerate((200, 98, 175)):
            table.setColumnWidth(column, width)
        table.verticalHeader().hide()
        table.setAlternatingRowColors(True)
        table.setEditTriggers(QTableWidget.NoEditTriggers)
        layout.addWidget(table, 1)
        self.tables.append(table)

    def _show(self, tab, items, status, summary=""):
        table = self.tables[tab]
        table.setUpdatesEnabled(False)
        table.setRowCount(0)
        seen = set()
        self.items[tab] = []
        for item in items:
            url = str(item.get("url") or "").strip()
            if url in seen or not is_http_url(url):
                continue
            seen.add(url)
            row = table.rowCount()
            table.insertRow(row)
            name = item.get("filename") or infer_filename_from_headers_or_url(url)
            category = item.get("category") or ""
            if category not in CATEGORY_LABELS:
                category = detect_category(name, url=url)
            risk = _risk_note(item)
            self.items[tab].append(dict(url=url, filename=name, category=category, ai_risk_note=risk))
            for column, text in enumerate((name, CATEGORY_LABELS[category], risk, url)):
                cell = update_table_cell(table, row, column, str(text))
                cell.setToolTip(str(text))
                if column == 0:
                    cell.setFlags(cell.flags() | Qt.ItemIsUserCheckable)
                    state = Qt.Unchecked if str(item.get("risk", "")).lower() == "high" else Qt.Checked
                    cell.setCheckState(state)
        table.setUpdatesEnabled(True)
        status.setText(f"找到 {len(seen)} 条链接" + (f" · {summary}" if summary else ""))

    def _preview(self):
        self._preview_timer.stop()
        raw = self.source.toPlainText()
        try:
            lines = extract_urls_from_text(raw)
        except ValueError as exc:
            self.audit_status.setText(f"无法展开通配符：{exc}")
            return
        self._show(0, [{"url": url} for url in lines], self.audit_status)

    def _audit(self):
        self._preview_timer.stop()
        raw = self.source.toPlainText().strip()
        if not raw:
            self.audit_status.setText("请先粘贴含下载链接的文本")
            return
        self.audit.setEnabled(False)
        self.audit_status.setText("GPT 正在提取和审查链接…")

        def show(result):
            self.audit.setEnabled(True)
            if raw == self.source.toPlainText().strip():
                self._show(0, result.get("items", []), self.audit_status, result.get("summary", ""))

        def failed(error):
            self.audit.setEnabled(True)
            if raw == self.source.toPlainText().strip():
                self.audit_status.setText(f"GPT 审查失败：{error}")

        self.jobs.submit(self.gpt_service.extract_and_audit_urls(raw), show, failed)

    def _grab(self):
        url = self.page.text().strip()
        if not is_http_url(url):
            self.grab_status.setText("请输入有效的 HTTP 或 HTTPS 网页链接")
            return
        self.grab.setEnabled(False)
        self.grab_status.setText("正在读取网页…")
        filter_text = self.extensions.text()
        extensions = [part.strip() for part in filter_text.split(",") if part.strip()]
        config = self.engine.config

        def show(items):
            self.grab.setEnabled(True)
            if url == self.page.text().strip() and filter_text == self.extensions.text():
                self._show(1, items, self.grab_status)

        def failed(error):
            self.grab.setEnabled(True)
            if url == self.page.text().strip() and filter_text == self.extensions.text():
                self.grab_status.setText(f"抓取失败：{error}")

        self.jobs.submit(
            grab_links_from_webpage(url, user_agent=config.user_agent, proxy=config.proxy_url,
                                    extensions_filter=extensions),
            show, failed,
        )

    def _set_checked(self, checked):
        table = self.tables[self.tabs.currentIndex()]
        for row in range(table.rowCount()):
            table.item(row, 0).setCheckState(Qt.Checked if checked else Qt.Unchecked)

    def _add_selected(self):
        tab = self.tabs.currentIndex()
        table = self.tables[tab]
        status = (self.audit_status, self.grab_status)[tab]
        count = 0
        errors = []
        for row, options in enumerate(self.items[tab]):
            cell = table.item(row, 0)
            if cell.checkState() != Qt.Checked:
                continue
            try:
                _add_task(self.engine, auto_start=self.start.isChecked(), **options)
            except (ValueError, OSError, RuntimeError, sqlite3.Error) as exc:
                errors.append(str(exc))
            else:
                cell.setCheckState(Qt.Unchecked)
                count += 1
        status.setText(f"已添加 {count} 个任务" + (f" · 失败 {len(errors)} 个：{errors[0]}" if errors else ""))



class _SettingsCheckBox(QCheckBox):
    def paintEvent(self, event):
        super().paintEvent(event)
        if not self.isChecked():
            return
        option = QStyleOptionButton()
        self.initStyleOption(option)
        indicator = self.style().subElementRect(QStyle.SE_CheckBoxIndicator, option, self)
        center = QPointF(indicator.center())
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(QPen(Qt.white, 1.7, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        painter.drawLine(center + QPointF(-4, 0), center + QPointF(-1, 3))
        painter.drawLine(center + QPointF(-1, 3), center + QPointF(4, -3))


class SettingsDialog(QDialog):
    _PROVIDERS = (
        ("OpenAI", "openai", "https://api.openai.com/v1", "gpt-4o-mini"),
        ("DeepSeek", "deepseek", "https://api.deepseek.com/v1", "deepseek-chat"),
        ("Ollama 本地", "ollama", "http://localhost:11434/v1", ""),
        ("自定义 OpenAI 兼容", "custom", "", ""),
    )

    def __init__(self, config_manager, engine, gpt_service, parent=None):
        super().__init__(parent)
        self.config_manager = config_manager
        self.engine = engine
        self.gpt_service = gpt_service
        self.jobs = AsyncJobs(engine, self)
        self.finished.connect(lambda: self.jobs.cancel_all())
        self.setWindowTitle("NovaIDM 设置")
        self.resize(940, 660)
        self.setMinimumSize(800, 560)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        body = QHBoxLayout()
        body.setSpacing(0)
        layout.addLayout(body, 1)
        sidebar = QFrame(objectName="settingsSidebar")
        sidebar.setFixedWidth(205)
        rail = QVBoxLayout(sidebar)
        rail.setContentsMargins(0, 0, 0, 0)
        rail.setSpacing(0)
        heading = QVBoxLayout()
        heading.setContentsMargins(22, 22, 14, 16)
        heading.setSpacing(5)
        heading.addWidget(_role_label("设置中心", "pageTitle"))
        heading.addWidget(_role_label("NovaIDM 本地化配置", "pageSubtitle"))
        rail.addLayout(heading)
        self.nav = QListWidget(objectName="settingsNav")
        self.nav.setMouseTracking(True)
        self.nav.setUniformItemSizes(True)
        self.nav.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.nav.setAccessibleName("设置分类")
        rail.addWidget(self.nav, 1)
        body.addWidget(sidebar)
        self.pages = QStackedWidget()
        self.tabs = self.pages
        body.addWidget(self.pages, 1)
        cfg = config_manager.config
        self._category_draft = deepcopy(cfg)

        page = self._page("⚙", "常规与下载", "调整下载性能、默认行为和界面主题。")
        performance = self._form(self._card(page, "下载性能"))
        general = self._form(self._card(page, "基础与外观"))
        self.directory = QLineEdit(cfg.download_dir)
        general.addRow("默认根目录", _directory_picker(self.directory, self))
        self._fields = {"download_dir": self.directory}
        self._fields["default_threads"] = _spin(1, 32, cfg.default_threads)
        self._fields["max_concurrent_downloads"] = _spin(1, 64, cfg.max_concurrent_downloads)
        self._fields["global_speed_limit_kbps"] = limit_spin(cfg.global_speed_limit_kbps)
        performance.addRow("默认线程数", self._fields["default_threads"])
        performance.addRow("最大并发任务数", self._fields["max_concurrent_downloads"])
        performance.addRow("全局限速", self._fields["global_speed_limit_kbps"])
        duplicate = QComboBox()
        duplicate.addItem("自动重命名并编号", "rename")
        duplicate.addItem("覆盖已有文件", "overwrite")
        duplicate.addItem("跳过", "skip")
        duplicate.setCurrentIndex(max(0, duplicate.findData(getattr(cfg, "duplicate_file_action", "rename"))))
        self._fields["duplicate_file_action"] = duplicate
        general.addRow("同名文件处理", duplicate)
        self._add_setting_check(general, "clipboard_monitor", "监听剪贴板中的下载链接")
        self._add_setting_check(general, "minimize_to_tray", "关闭窗口时最小化到托盘")
        self.theme = QComboBox()
        self.theme.addItem("浅色（Notion 暖白）", "light")
        self.theme.addItem("深色（Notion 炭黑）", "dark")
        self.theme.setCurrentIndex(max(0, self.theme.findData(cfg.theme)))
        general.addRow("界面主题", self.theme)

        self._build_save_tab()
        self._build_file_types_tab()

        page = self._page("🌐", "网络与代理", "配置下载请求、代理和媒体合并工具。")
        network = self._form(self._card(page, "请求与连接"))
        media = self._form(self._card(page, "媒体工具"))
        self._fields["user_agent"] = QLineEdit(cfg.user_agent)
        self._fields["proxy_url"] = QLineEdit(cfg.proxy_url)
        self._fields["proxy_url"].setPlaceholderText("http://127.0.0.1:7890 或 socks5://127.0.0.1:1080")
        self._fields["retry_count"] = _spin(1, 50, cfg.retry_count)
        self._fields["connect_timeout_sec"] = _spin(1, 600, cfg.connect_timeout_sec, " 秒")
        self.ffmpeg = QLineEdit(cfg.ffmpeg_path)
        self.ffmpeg.setPlaceholderText("留空自动检测")
        self._fields["ffmpeg_path"] = self.ffmpeg
        network.addRow("User-Agent", self._fields["user_agent"])
        network.addRow("代理地址", self._fields["proxy_url"])
        network.addRow("重试次数", self._fields["retry_count"])
        network.addRow("连接超时", self._fields["connect_timeout_sec"])
        ffmpeg_browse = QPushButton("浏览…")
        ffmpeg_browse.clicked.connect(lambda: self._browse_file(
            self.ffmpeg, "选择 FFmpeg 可执行文件", "FFmpeg (ffmpeg.exe ffmpeg);;所有文件 (*)",
        ))
        media.addRow("FFmpeg 路径", self._row(self.ffmpeg, ffmpeg_browse))
        self.ffmpeg_detection = _role_label("", "fieldHint")
        self.ffmpeg_detection.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        media.addRow("检测结果", self.ffmpeg_detection)
        self.ffmpeg.textChanged.connect(self._detect_ffmpeg)
        self._detect_ffmpeg()

        self._build_sound_tab()

        page = self._page("✨", "GPT 智能模型", "连接模型服务，配置文件命名和安全评估。")
        ai = self._form(self._card(page, "模型连接"))
        behavior = self._form(self._card(page, "智能行为与提示词"))
        self.gpt_enabled = _SettingsCheckBox("启用 GPT 助手与智能操作")
        self.gpt_enabled.setChecked(cfg.gpt.enabled)
        self.provider = QComboBox()
        for label, key, _, _ in self._PROVIDERS:
            self.provider.addItem(label, key)
        self.provider.setCurrentIndex(max(0, self.provider.findData(cfg.gpt.provider)))
        self.base_url = QLineEdit(cfg.gpt.base_url)
        self.api_key = QLineEdit(cfg.gpt.api_key)
        self.api_key.setEchoMode(QLineEdit.Password)
        reveal = _SettingsCheckBox("显示")
        reveal.toggled.connect(
            lambda show: self.api_key.setEchoMode(QLineEdit.Normal if show else QLineEdit.Password)
        )
        self.model = QComboBox()
        self.model.setEditable(True)
        self.model.setCurrentText(cfg.gpt.model)
        self._provider_index = self.provider.currentIndex()
        self._provider_drafts = {}
        self.fetch_models = QPushButton("拉取模型列表")
        self.fetch_models.clicked.connect(self._list_models)
        self.temperature = QDoubleSpinBox()
        self.temperature.setRange(0, 2)
        self.temperature.setSingleStep(0.1)
        self.temperature.setValue(cfg.gpt.temperature)
        self.auto_rename = _SettingsCheckBox("探测链接后自动建议文件名")
        self.auto_rename.setChecked(cfg.gpt.auto_ai_rename)
        self.system_prompt = QPlainTextEdit(cfg.gpt.system_prompt)
        self.system_prompt.setMaximumHeight(90)
        self.test = QPushButton("测试连接")
        self.test.clicked.connect(self._test_connection)
        self.gpt_status = _role_label("", "fieldHint")
        self.gpt_status.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.provider.activated.connect(self._preset_changed)
        ai.addRow(self.gpt_enabled)
        ai.addRow("预设提供商", self.provider)
        ai.addRow("Base URL", self.base_url)
        ai.addRow("API Key", self._row(self.api_key, reveal))
        ai.addRow("Model", self._row(self.model, self.fetch_models))
        ai.addRow(self._row(self.gpt_status, self.test))
        behavior.addRow("Temperature", self.temperature)
        behavior.addRow("System Prompt", self.system_prompt)
        behavior.addRow(self.auto_rename)

        page = self._page("🧩", "浏览器扩展", "把 Chrome 或 Edge 的下载请求发送到 NovaIDM。")
        integration = self._form(self._card(page, "本地连接"))
        port = _spin(1, 65535, cfg.bridge_port)
        self._fields["bridge_port"] = port
        integration.addRow("监听端口", port)
        token = QLineEdit(cfg.bridge_token)
        token.setReadOnly(True)
        token.setEchoMode(QLineEdit.Password)
        copy = QPushButton("复制")
        copy.clicked.connect(lambda: QApplication.clipboard().setText(token.text()))
        integration.addRow("API Token", self._row(token, copy))
        instructions = self._card(page, "安装步骤")
        open_folder = QPushButton("打开扩展目录")
        open_folder.clicked.connect(lambda: open_extension_directory(self))
        for step in (
            "1. 在 Chrome 打开 chrome://extensions，或在 Edge 打开 edge://extensions。",
            "2. 开启开发者模式，选择「加载已解压的扩展程序」。",
            "3. 选择扩展目录，在扩展设置中填入监听端口和 API Token。",
        ):
            instructions.addWidget(_role_label(step, "fieldHint"))
        instructions.addWidget(open_folder, alignment=Qt.AlignLeft)

        footer = QFrame(objectName="dialogFooter")
        footer_row = QHBoxLayout(footer)
        footer_row.setContentsMargins(24, 12, 24, 12)
        footer_row.setSpacing(10)
        footer_row.addWidget(_role_label("提示：保存后分类目录、限速、主题与 GPT 配置将立即生效", "fieldHint"), 1)
        cancel = QPushButton("取消")
        cancel.clicked.connect(self.reject)
        save = QPushButton("保存设置", objectName="primaryPill")
        save.clicked.connect(self.accept)
        save.setDefault(True)
        footer_row.addWidget(cancel)
        footer_row.addWidget(save)
        layout.addWidget(footer)

        self.nav.currentRowChanged.connect(self.pages.setCurrentIndex)
        self.pages.currentChanged.connect(self.nav.setCurrentRow)
        self.nav.setCurrentRow(0)
        self.nav.setFocus()

    @staticmethod
    def _row(first, *buttons):
        row = QWidget(objectName="formRow")
        layout = QHBoxLayout(row)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(first, 1)
        for button in buttons:
            layout.addWidget(button)
        return row

    def _page(self, icon, title, subtitle):
        scroll = QScrollArea(objectName="settingsScroll")
        scroll.viewport().setObjectName("settingsViewport")
        scroll.viewport().setAttribute(Qt.WA_StyledBackground)
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        page = QWidget(objectName="settingsPage")
        page.setAttribute(Qt.WA_StyledBackground)
        scroll.setWidget(page)
        content = QVBoxLayout(page)
        content.setContentsMargins(26, 22, 26, 22)
        content.setSpacing(16)
        heading = QVBoxLayout()
        heading.setSpacing(5)
        heading.addWidget(_role_label(title, "pageTitle"))
        heading.addWidget(_role_label(subtitle, "pageSubtitle"))
        content.addLayout(heading)
        content.addStretch()
        self.pages.addWidget(scroll)
        self.nav.addItem(f"{icon}  {title}")
        return content

    @staticmethod
    def _card(page, title=""):
        frame = QFrame(objectName="settingsCard")
        card = QVBoxLayout(frame)
        card.setContentsMargins(18, 16, 18, 16)
        card.setSpacing(12)
        if title:
            card.addWidget(_role_label(title, "cardTitle"))
        page.insertWidget(page.count() - 1, frame)
        return card

    @staticmethod
    def _form(card):
        form = QFormLayout()
        form.setHorizontalSpacing(16)
        form.setVerticalSpacing(12)
        form.setRowWrapPolicy(QFormLayout.WrapLongRows)
        form.setFieldGrowthPolicy(QFormLayout.AllNonFixedFieldsGrow)
        card.addLayout(form)
        return form

    def _add_setting_check(self, form, key, text):
        check = _SettingsCheckBox(text)
        check.setChecked(getattr(self.config_manager.config, key, False))
        self._fields[key] = check
        form.addRow(check)

    def _build_save_tab(self):
        page = self._page("📁", "保存与分类", "为不同类型的文件分配保存目录，并管理临时下载块。")
        overview = self._card(page)
        self.category = QComboBox(self)
        self.category.hide()
        new_category = QPushButton("+ 新建分类", objectName="primarySubtle")
        self.edit_category = QPushButton("重命名")
        self.delete_category = QPushButton("删除", objectName="danger")
        overview.addWidget(self._row(
            _role_label("文件分类与自动归档目录", "cardTitle"),
            new_category, self.edit_category, self.delete_category,
        ))

        self.category_table = QTableWidget(0, 3)
        self.category_table.setHorizontalHeaderLabels(("分类名称", "自动归类后缀", "保存目录"))
        self.category_table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.category_table.setSelectionBehavior(QTableWidget.SelectRows)
        self.category_table.setSelectionMode(QTableWidget.SingleSelection)
        self.category_table.setShowGrid(False)
        self.category_table.setWordWrap(False)
        self.category_table.setAlternatingRowColors(True)
        self.category_table.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.category_table.verticalHeader().hide()
        header = self.category_table.horizontalHeader()
        header.setDefaultAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        header.setSectionResizeMode(QHeaderView.Fixed)
        header.resizeSection(0, 104)
        header.resizeSection(1, 150)
        header.setSectionResizeMode(2, QHeaderView.Stretch)
        header.setFixedHeight(32)
        self.category_table.verticalHeader().setSectionResizeMode(QHeaderView.Fixed)
        self.category_table.verticalHeader().setDefaultSectionSize(34)
        self.category_table.setFixedHeight(204)
        overview.addWidget(self.category_table)

        divider = QFrame(objectName="settingsDivider")
        divider.setFixedHeight(1)
        overview.addWidget(divider)
        self.category_heading = _role_label("", "cardTitle")
        self.category_heading.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        overview.addWidget(self.category_heading)
        category_form = self._form(overview)
        self.category_extensions = QLineEdit()
        self.category_directory = QLineEdit()
        self.category_use_last = _SettingsCheckBox("对该分类使用上次的保存路径")
        category_form.addRow("自动归类后缀", self.category_extensions)
        category_form.addRow("默认保存目录", _directory_picker(self.category_directory, self))
        category_form.addRow(self.category_use_last)

        new_category.clicked.connect(self._new_category)
        self.edit_category.clicked.connect(self._rename_category)
        self.delete_category.clicked.connect(self._remove_category)
        self.category.currentIndexChanged.connect(self._load_category)
        self.category_table.currentCellChanged.connect(
            lambda row: self.category.setCurrentIndex(row) if row >= 0 else None
        )
        self.category_extensions.textChanged.connect(self._update_category)
        self.category_directory.textChanged.connect(self._update_category)
        self.category_use_last.toggled.connect(self._update_category)
        self._populate_categories("General")

        folders = self._card(page, "文件夹行为与临时下载块目录")
        temp_form = self._form(folders)
        self._add_setting_check(temp_form, "auto_categorize_folders", "按分类自动保存到对应文件夹")
        self._add_setting_check(temp_form, "use_server_timestamp", "使用服务器提供的文件创建时间 (Last-Modified)")
        temp_dir = QLineEdit(getattr(self.config_manager.config, "temp_dir", ""))
        temp_dir.setPlaceholderText("留空则暂存在目标保存目录内")
        clear = QPushButton("清除")
        clear.clicked.connect(temp_dir.clear)
        temp_form.addRow("临时下载块文件夹", self._row(_directory_picker(temp_dir, self), clear))
        folders.addWidget(_info_callout(
            "若电脑有多个物理磁盘，可将临时目录与保存目录分别放在不同磁盘上，减少合并下载块时的读写争用。"
        ))
        self._fields["temp_dir"] = temp_dir

    def _populate_categories(self, selected):
        rules = sorted(getattr(self._category_draft, "categories", ()), key=lambda rule: rule.key != "General")
        with QSignalBlocker(self.category), QSignalBlocker(self.category_table):
            self.category.clear()
            self.category_table.setRowCount(len(rules))
            for row, rule in enumerate(rules):
                self.category.addItem(rule.name, rule.key)
                self._update_category_row(row, rule)
            self.category.setCurrentIndex(max(0, self.category.findData(selected)))
        self._load_category()

    def _current_category_rule(self):
        key = self.category.currentData()
        return self._category_draft.get_category_rule(key) if key is not None else None

    def _load_category(self):
        rule = self._current_category_rule()
        editable = rule is not None and not rule.builtin
        self.edit_category.setEnabled(editable)
        self.delete_category.setEnabled(editable)
        if rule is None:
            return
        self.category_heading.setText(f"当前编辑：{rule.name}")
        general = rule.key == "General"
        self.category_extensions.setEnabled(not general)
        self.category_extensions.setPlaceholderText("未匹配其他分类的文件将默认归入常规" if general else "例如 zip rar 7z")
        with QSignalBlocker(self.category_extensions), QSignalBlocker(self.category_directory), QSignalBlocker(self.category_use_last):
            self.category_extensions.setText("" if general else rule.extensions)
            self.category_directory.setText(rule.save_dir)
            self.category_use_last.setChecked(rule.use_last_save_dir)
        with QSignalBlocker(self.category_table):
            self.category_table.setCurrentCell(self.category.currentIndex(), 0)
            self.category_table.scrollToItem(self.category_table.item(self.category.currentIndex(), 0))

    def _update_category(self):
        rule = self._current_category_rule()
        if rule is None:
            return
        rule.extensions = "" if rule.key == "General" else " ".join(
            _normalized_extensions(self.category_extensions.text()),
        )
        rule.save_dir = self.category_directory.text().strip()
        rule.use_last_save_dir = self.category_use_last.isChecked()
        self._update_category_row(self.category.currentIndex(), rule)

    def _update_category_row(self, row, rule):
        for column, value in enumerate((rule.name, rule.extensions or "—", rule.save_dir)):
            update_table_cell(self.category_table, row, column, value).setToolTip(value)

    def _new_category(self):
        dialog = QDialog(self)
        dialog.setWindowTitle("新建分类")
        dialog.resize(470, 160)
        form = QFormLayout(dialog)
        name = QLineEdit()
        extensions = QLineEdit()
        extensions.setPlaceholderText("空格分隔，例如 psd sketch")
        directory = QLineEdit(self.directory.text().strip())
        form.addRow("分类名称", name)
        form.addRow("文件类型", extensions)
        form.addRow("保存目录", _directory_picker(directory, dialog))
        buttons = _dialog_buttons(dialog, "新建")
        form.addRow(buttons)
        create = buttons.button(QDialogButtonBox.Save)

        def enable_create():
            create.setEnabled(bool(name.text().strip() and directory.text().strip()))

        name.textChanged.connect(enable_create)
        directory.textChanged.connect(enable_create)
        enable_create()
        name.setFocus()
        while dialog.exec_() == QDialog.Accepted:
            category_name = name.text().strip()
            if not self._unique_category_name(category_name):
                _warning(self, "此分类名称已存在。")
                continue
            try:
                rule = self._category_draft.add_custom_category(
                    category_name, " ".join(_normalized_extensions(extensions.text())), directory.text().strip(),
                )
            except ValueError as exc:
                _warning(self, str(exc))
                continue
            self._populate_categories(rule.key)
            break

    def _unique_category_name(self, name, exclude=None):
        return all(
            rule.key == exclude or rule.name.casefold() != name.casefold()
            for rule in self._category_draft.categories
        )

    def _rename_category(self):
        rule = self._current_category_rule()
        if rule is None or rule.builtin:
            return
        name, ok = QInputDialog.getText(self, "编辑分类", "分类名称", text=rule.name)
        if not ok:
            return
        name = name.strip()
        if not name or not self._unique_category_name(name, rule.key):
            _warning(self, "请输入一个尚未使用的分类名称。")
            return
        rule.name = name
        self._populate_categories(rule.key)

    def _remove_category(self):
        rule = self._current_category_rule()
        if rule is not None and not rule.builtin and self._category_draft.delete_custom_category(rule.key):
            self._populate_categories("General")

    def _build_file_types_tab(self):
        page = self._page("🛡", "文件类型拦截", "选择由浏览器扩展接管的文件，以及需要排除的站点。")
        rules = self._card(page, "接管规则")
        options = self._card(page, "下载确认")
        form = self._form(options)
        cfg = self.config_manager.config
        self.intercept_extensions = QPlainTextEdit(" ".join(getattr(cfg, "intercept_extensions", ())))
        self.intercept_extensions.setFixedHeight(77)
        reset = QPushButton("恢复默认")
        reset.clicked.connect(self._reset_intercept_extensions)
        rules.addWidget(self._row(_role_label("自动接管后缀（空格或逗号分隔）", "fieldHint"), reset))
        rules.addWidget(self.intercept_extensions)

        self.excluded_domains = QPlainTextEdit("\n".join(getattr(cfg, "excluded_domains", ())))
        self.excluded_domains.setFixedHeight(77)
        rules.addWidget(_role_label("排除站点（每行一个域名）", "fieldHint"))
        rules.addWidget(self.excluded_domains)
        minimum = QDoubleSpinBox()
        minimum.setRange(0, 1_000_000)
        minimum.setSingleStep(0.5)
        minimum.setSpecialValueText("不限大小")
        minimum.setValue(getattr(cfg, "min_intercept_size_mb", 0))
        self._fields["min_intercept_size_mb"] = minimum
        form.addRow("最小自动接管文件大小 (MB)", minimum)
        self._add_setting_check(form, "show_dialog_on_browser_capture", "浏览器接管下载时弹出下载确认框")
        options.addWidget(_info_callout(
            "保存后，在浏览器扩展的设置中点击「从桌面端同步文件类型规则」，即可应用这些规则。"
        ))

    def _reset_intercept_extensions(self):
        field = self.config_manager.config.__dataclass_fields__.get("intercept_extensions")
        if field is not None:
            defaults = field.default_factory() if field.default_factory is not MISSING else field.default
            self.intercept_extensions.setPlainText(" ".join(defaults))

    def _build_sound_tab(self):
        page = self._page("🔔", "声音与通知", "选择下载完成时显示的通知和播放的提示音。")
        notification = self._form(self._card(page, "桌面通知"))
        form = self._form(self._card(page, "完成提示音"))
        self._add_setting_check(notification, "show_notifications", "下载完成时显示系统通知")
        self._add_setting_check(form, "play_sound_on_complete", "下载完成时播放提示音")
        self.complete_sound = QLineEdit(getattr(self.config_manager.config, "complete_sound_path", ""))
        self.complete_sound.setPlaceholderText("留空使用默认系统提示音")
        browse = QPushButton("浏览…")
        browse.clicked.connect(lambda: self._browse_file(self.complete_sound, "选择提示音", "WAV 音频 (*.wav)"))
        preview = QPushButton("试听")
        preview.clicked.connect(self._preview_sound)
        self._fields["complete_sound_path"] = self.complete_sound
        form.addRow("自定义提示音 (.wav)", self._row(self.complete_sound, browse, preview))

    def _browse_file(self, field, title, filters):
        path, _ = QFileDialog.getOpenFileName(self, title, field.text().strip(), filters)
        if path:
            field.setText(path)

    def _preview_sound(self):
        try:
            play_completion_sound(self.complete_sound.text().strip())
        except (ImportError, OSError, RuntimeError, ValueError) as exc:
            _warning(self, f"无法播放提示音：{exc}")

    def _detect_ffmpeg(self):
        found = find_ffmpeg(self.ffmpeg.text().strip())
        wrapped = re.sub(r"[/\\]", lambda match: match[0] + "\u200b", found) if found else ""
        self.ffmpeg_detection.setText(wrapped or "未检测到 FFmpeg")
        self.ffmpeg_detection.setToolTip(found or "")

    def _preset_changed(self, index):
        if self._provider_index == index:
            return
        self._provider_drafts[self._provider_index] = (
            self.base_url.text(), self.api_key.text(), self.model.currentText()
        )
        self._provider_index = index
        _, _, base, model = self._PROVIDERS[index]
        base, key, model = self._provider_drafts.get(index, (base, "", model))
        self.base_url.setText(base)
        self.api_key.setText(key)
        self.model.clear()
        self.model.setEditText(model)
        self.gpt_status.clear()

    def _draft_gpt(self):
        config = deepcopy(self.config_manager.config.gpt)
        config.enabled = self.gpt_enabled.isChecked()
        config.provider = self.provider.currentData()
        config.base_url = self.base_url.text().strip()
        config.api_key = self.api_key.text().strip()
        config.model = self.model.currentText().strip()
        config.temperature = self.temperature.value()
        config.auto_ai_rename = self.auto_rename.isChecked()
        config.system_prompt = self.system_prompt.toPlainText()
        return config

    def _draft_service(self):
        config = deepcopy(self.config_manager.config)
        config.gpt = self._draft_gpt()
        config.gpt.enabled = True
        return type(self.gpt_service)(SimpleNamespace(config=config), self.engine)

    def _request(self, operation, success):
        self.fetch_models.setEnabled(False)
        self.test.setEnabled(False)
        self.gpt_status.setText("正在连接…")
        draft = self._draft_gpt()

        def ready(result):
            self.fetch_models.setEnabled(True)
            self.test.setEnabled(True)
            if draft == self._draft_gpt():
                success(result)
            else:
                self.gpt_status.setText("配置已修改，请重新请求")

        def failed(error):
            self.fetch_models.setEnabled(True)
            self.test.setEnabled(True)
            self.gpt_status.setText(f"连接失败：{error}")

        self.jobs.submit(operation, ready, failed)

    def _test_connection(self):
        def show(result):
            state = "连接成功" if result.get("ok") else "连接失败"
            fields = [state, result.get("model"), result.get("message")]
            if result.get("latency_ms") is not None:
                fields.append(f"{result['latency_ms']} ms")
            self.gpt_status.setText(" · ".join(str(field) for field in fields if field))

        self._request(self._draft_service().test_connection(), show)

    def _list_models(self):
        def show(models):
            previous = self.model.currentText()
            with QSignalBlocker(self.model):
                self.model.clear()
                self.model.addItems(models)
                if previous:
                    self.model.setEditText(previous)
            self.gpt_status.setText(f"找到 {len(models)} 个模型")

        self._request(self._draft_service().list_models(), show)

    def accept(self):
        directory = self.directory.text().strip()
        if not directory:
            _warning(self, "请输入默认保存目录。")
            return
        base = self.base_url.text().strip()
        if base and not is_http_url(base):
            _warning(self, "请输入有效的 GPT Base URL。")
            return
        old = self.config_manager.config
        config = deepcopy(old)
        for key, field in self._fields.items():
            if isinstance(field, QLineEdit):
                value = field.text().strip()
            elif isinstance(field, QCheckBox):
                value = field.isChecked()
            elif isinstance(field, QComboBox):
                value = field.currentData()
            else:
                value = field.value()
            setattr(config, key, value)
        if hasattr(self._category_draft, "categories"):
            config.categories = deepcopy(self._category_draft.categories)
            for rule in config.categories:
                current_rule = old.get_category_rule(rule.key)
                if current_rule is not None:
                    rule.last_save_dir = current_rule.last_save_dir
                if not rule.save_dir:
                    self.tabs.setCurrentIndex(1)
                    self.category.setCurrentIndex(self.category.findData(rule.key))
                    _warning(self, f"请输入“{rule.name}”分类的默认下载目录。")
                    return
            config.category_dirs = {rule.key: rule.save_dir for rule in config.categories}
        config.intercept_extensions = _normalized_extensions(self.intercept_extensions.toPlainText())
        config.excluded_domains = list(dict.fromkeys(
            line.strip().lower() for line in self.excluded_domains.toPlainText().splitlines() if line.strip()
        ))
        config.theme = self.theme.currentData()
        config.gpt = self._draft_gpt()
        try:
            self.config_manager.save(config)
        except OSError as exc:
            self.config_manager.config = old
            _warning(self, f"无法保存设置：{exc}")
            return
        self.engine.apply_config_updates()
        super().accept()


class ScheduleDialog(QDialog):
    def __init__(self, config_manager, engine, parent=None):
        super().__init__(parent)
        self.config_manager = config_manager
        self.engine = engine
        self.jobs = AsyncJobs(engine, self)
        self.finished.connect(lambda: self.jobs.cancel_all())
        self.setWindowTitle("队列与计划任务")
        self.resize(740, 520)
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        root.addWidget(_dialog_header("队列与计划任务", "管理排队、已暂停任务以及定时启动计划与并发上限"))

        body = QWidget()
        layout = QVBoxLayout(body)
        layout.setContentsMargins(24, 16, 24, 16)
        layout.setSpacing(14)

        table_card = QFrame(objectName="settingsCard")
        table_layout = QVBoxLayout(table_card)
        table_layout.setContentsMargins(16, 14, 16, 14)
        table_layout.setSpacing(10)
        table_layout.addWidget(_role_label("待处理任务队列", "cardTitle"))
        self.table = QTableWidget(0, 3)
        self.table.setHorizontalHeaderLabels(("文件名", "状态", "计划时间"))
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        self.table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeToContents)
        self.table.verticalHeader().hide()
        self.table.verticalHeader().setDefaultSectionSize(32)
        self.table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.table.setSelectionBehavior(QTableWidget.SelectRows)
        self.table.setSelectionMode(QTableWidget.ExtendedSelection)
        self.table.setShowGrid(False)
        table_layout.addWidget(self.table, 1)
        layout.addWidget(table_card, 1)

        settings_card = QFrame(objectName="settingsCard")
        settings_layout = QVBoxLayout(settings_card)
        settings_layout.setContentsMargins(16, 14, 16, 14)
        fields = QFormLayout()
        fields.setHorizontalSpacing(14)
        fields.setVerticalSpacing(10)
        self.time = QLineEdit()
        self.time.setPlaceholderText("HH:MM")
        schedule = QPushButton("为选中任务设置计划", objectName="primarySubtle")
        schedule.clicked.connect(self._schedule)
        fields.addRow("计划时间", SettingsDialog._row(self.time, schedule))
        self.concurrency = _spin(1, 64, engine.config.max_concurrent_downloads)
        apply = QPushButton("应用")
        apply.clicked.connect(self._save_concurrency)
        fields.addRow("最大并发", SettingsDialog._row(self.concurrency, apply))
        settings_layout.addLayout(fields)
        layout.addWidget(settings_card)
        self.status = _role_label("", "fieldHint")
        layout.addWidget(self.status)
        root.addWidget(body, 1)

        footer = QFrame(objectName="dialogFooter")
        controls = QHBoxLayout(footer)
        controls.setContentsMargins(24, 12, 24, 12)
        controls.setSpacing(10)
        start = QPushButton("启动队列", objectName="primaryPill")
        start.clicked.connect(self._start_queue)
        stop = QPushButton("停止队列")
        stop.clicked.connect(self._stop_queue)
        close = QPushButton("关闭")
        close.clicked.connect(self.close)
        controls.addWidget(start)
        controls.addWidget(stop)
        controls.addStretch()
        controls.addWidget(close)
        root.addWidget(footer)
        self._ids = ()
        self._refresh_timer = QTimer(self)
        self._refresh_timer.setInterval(750)
        self._refresh_timer.timeout.connect(self._refresh)
        self.finished.connect(lambda: self._refresh_timer.stop())
        self._refresh()
        self._refresh_timer.start()

    def _refresh(self):
        queue = [task for task in self.engine.get_all_tasks()
                 if task.status in ("scheduled", "queued", "paused")]
        ids = tuple(task.id for task in queue)
        if ids != self._ids:
            selected = set(self._selection())
            self.table.clearContents()
            self.table.setRowCount(len(queue))
            self._ids = ids
            selection_model = self.table.selectionModel()
            for row, task in enumerate(queue):
                item = update_table_cell(self.table, row, 0, task.filename)
                item.setData(Qt.UserRole, task.id)
                if task.id in selected:
                    selection_model.select(
                        self.table.model().index(row, 0), selection_model.Select | selection_model.Rows
                    )
        for row, task in enumerate(queue):
            update_table_cell(self.table, row, 0, task.filename)
            status = "手动队列 / 已暂停" if task.status == "paused" else STATUS_LABELS[task.status]
            update_table_cell(self.table, row, 1, status)
            update_table_cell(self.table, row, 2, task.schedule_at.replace("T", " ") or "—")

    def _selection(self):
        return [self.table.item(index.row(), 0).data(Qt.UserRole)
                for index in self.table.selectionModel().selectedRows()]

    def _run(self, operation):
        def done(message):
            self.status.setText(message)
            self._refresh()
        self.jobs.submit(operation, done, lambda error: self.status.setText(f"操作失败：{error}"))

    def _save_concurrency(self):
        previous = self.engine.config.max_concurrent_downloads
        self.engine.config.max_concurrent_downloads = self.concurrency.value()
        try:
            self.config_manager.save()
        except OSError as exc:
            self.engine.config.max_concurrent_downloads = previous
            self.status.setText(f"无法保存并发设置：{exc}")
            return
        self.engine.apply_config_updates()

        async def dispatch():
            await self.engine._dispatch_queue()
            return "已保存并发上限"

        self._run(dispatch())

    def _schedule(self):
        ids = self._selection()
        if not ids:
            self.status.setText("请先选择要计划的任务")
            return
        try:
            value = _next_schedule(self.time.text().strip())
            if not value:
                raise ValueError("请输入有效的 24 小时时间（HH:MM）。")
        except ValueError as exc:
            self.status.setText(str(exc))
            return

        async def schedule():
            count = 0
            for task_id in ids:
                task = self.engine.get_task(task_id)
                if task and task.status in ("scheduled", "paused", "queued"):
                    task.schedule_at = value
                    task.status = "scheduled"
                    self.engine.db.upsert_task(task)
                    self.engine._emit("task_updated", task.to_dict())
                    count += 1
            return f"已设置 {count} 个计划任务"

        self._run(schedule())

    def _start_queue(self):
        async def start():
            count = 0
            for task in self.engine.get_all_tasks():
                if task.status == "paused":
                    task.status = "scheduled" if task.schedule_at else "queued"
                    self.engine.db.upsert_task(task)
                    self.engine._emit("task_updated", task.to_dict())
                    count += 1
            await self.engine._dispatch_queue()
            return f"已启动队列，恢复 {count} 个任务"

        self._run(start())

    def _stop_queue(self):
        async def stop():
            tasks = self.engine.get_all_tasks()
            # Hold waiting tasks before cancelling runners, whose cleanup dispatches the queue.
            waiting = [task.id for task in tasks if task.status in ("queued", "scheduled")]
            active = [task.id for task in tasks if task.status in ACTIVE_STATUSES]
            for task_id in waiting + active:
                self.engine.pause_task(task_id)
            return f"已请求暂停 {len(waiting) + len(active)} 个任务"

        self._run(stop())


class ExtensionGuideDialog(QDialog):
    def __init__(self, config_manager, bridge=None, parent=None):
        super().__init__(parent)
        self.config_manager = config_manager
        self.bridge = bridge
        self.setWindowTitle("Chrome / Edge 浏览器扩展")
        self.resize(620, 360)
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        root.addWidget(_dialog_header("浏览器扩展连接指南", "将 Chrome / Edge 下载接管与网页视频嗅探接入本地 NovaIDM"))

        body = QWidget()
        layout = QVBoxLayout(body)
        layout.setContentsMargins(24, 16, 24, 16)
        layout.setSpacing(14)

        card = QFrame(objectName="settingsCard")
        card_layout = QVBoxLayout(card)
        card_layout.setContentsMargins(18, 16, 18, 16)
        card_layout.setSpacing(10)
        card_layout.addWidget(_role_label("快速加载步骤", "cardTitle"))
        steps = _role_label(
            "1. 在 Chrome 地址栏打开 chrome://extensions，或在 Edge 打开 edge://extensions。\n"
            "2. 开启右上角「开发者模式」，点击「加载已解压的扩展程序」。\n"
            "3. 选择下方扩展目录，并在扩展设置中核对监听端口与 API Token。",
            "fieldHint",
        )
        card_layout.addWidget(steps)
        path = QLineEdit(str(EXTENSION_DIR))
        path.setReadOnly(True)
        card_layout.addWidget(path)
        self.status = plain_label()
        self.status.setObjectName("badge")
        card_layout.addWidget(self.status, alignment=Qt.AlignLeft)
        layout.addWidget(card)
        layout.addStretch()
        root.addWidget(body, 1)

        footer = QFrame(objectName="dialogFooter")
        controls = QHBoxLayout(footer)
        controls.setContentsMargins(24, 12, 24, 12)
        controls.setSpacing(10)
        folder = QPushButton("打开扩展目录", objectName="primaryPill")
        folder.clicked.connect(lambda: open_extension_directory(self))
        copy = QPushButton("复制 API Token")
        copy.clicked.connect(
            lambda: QApplication.clipboard().setText(self.config_manager.config.bridge_token)
        )
        close = QPushButton("关闭")
        close.clicked.connect(self.close)
        controls.addWidget(folder)
        controls.addWidget(copy)
        controls.addStretch()
        controls.addWidget(close)
        root.addWidget(footer)
        self._timer = QTimer(self)
        self._timer.setInterval(500)
        self._timer.timeout.connect(self._refresh)
        self.finished.connect(lambda: self._timer.stop())
        self._refresh()
        self._timer.start()

    def _refresh(self):
        config = self.config_manager.config
        state = "正在监听" if self.bridge is not None and self.bridge.is_running else "未连接"
        self.status.setText(f"本地桥接 · {state} · {config.bridge_host}:{config.bridge_port}")


