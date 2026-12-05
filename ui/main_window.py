"""Native NovaIDM download manager window."""

from __future__ import annotations

import asyncio
import sys
from collections import deque
from datetime import datetime
from pathlib import Path
from urllib.parse import parse_qsl, unquote, urlsplit

from PyQt5.QtCore import QObject, QPointF, QRectF, QSignalBlocker, Qt, QTimer, QUrl, pyqtSignal, pyqtSlot
from PyQt5.QtGui import QColor, QDesktopServices, QIcon, QPainter, QPainterPath, QPalette, QPen, QPixmap
from PyQt5.QtWidgets import (
    QAction, QApplication, QComboBox, QDialog, QFrame, QHBoxLayout, QHeaderView,
    QInputDialog, QLineEdit, QMainWindow, QMenu, QMessageBox, QPushButton, QSplitter,
    QStyle, QStyledItemDelegate, QStyleOptionProgressBar, QSystemTrayIcon, QTableWidget,
    QToolBar, QToolButton, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget,
)

if __package__ == "ui":
    from core.categories import EXT_TO_CATEGORY, format_eta, format_speed, sanitize_filename
    from core.downloader import compute_file_hashes
else:
    from ..core.categories import EXT_TO_CATEGORY, format_eta, format_speed, sanitize_filename
    from ..core.downloader import compute_file_hashes

from .ai_panel import AIAssistantPanel
from .dialogs import (
    AddDownloadDialog, BatchDownloadDialog, ExtensionGuideDialog, ScheduleDialog,
    SettingsDialog, category_labels, play_completion_sound,
)
from .theme import get_stylesheet
from .widgets import (
    ACTIVE_STATUSES, STATUS_LABELS, AsyncJobs, DownloadProgressDialog, SegmentProgressWidget,
    SpeedChartWidget, confirm_download_removal, is_http_url, plain_label, size_label, update_table_cell,
)


class EngineSignalBridge(QObject):
    event_received = pyqtSignal(str, dict)
    browser_download_requested = pyqtSignal(dict)

    def on_engine_event(self, event, payload):
        self.event_received.emit(event, payload)

    def on_browser_download_request(self, payload):
        self.browser_download_requested.emit(dict(payload))


class _ProgressDelegate(QStyledItemDelegate):
    def paint(self, painter, option, index):
        value = index.data(Qt.UserRole)
        if value is None:
            super().paint(painter, option, index)
            return
        style = option.widget.style() if option.widget is not None else QApplication.style()
        style.drawPrimitive(QStyle.PE_PanelItemViewItem, option, painter, option.widget)
        bar = QStyleOptionProgressBar()
        bar.rect = option.rect.adjusted(5, 4, -5, -4)
        bar.state = option.state
        bar.palette = option.palette
        bar.minimum, bar.maximum = 0, 1000
        bar.progress = min(1000, max(0, round(value * 10)))
        bar.text = f"{value:.1f}%"
        bar.textVisible = True
        bar.textAlignment = Qt.AlignCenter
        style.drawControl(QStyle.CE_ProgressBar, bar, painter, option.widget)


def _app_icon():
    path = Path(__file__).resolve().parents[1] / "assets" / "icon.png"
    icon = QIcon(str(path))
    if path.is_file() and not icon.isNull():
        return icon
    pixmap = QPixmap(64, 64)
    pixmap.fill(Qt.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.Antialiasing)
    painter.setPen(Qt.NoPen)
    painter.setBrush(QColor("#5158d5"))
    painter.drawRoundedRect(QRectF(2, 2, 60, 60), 14, 14)
    pen = QPen(QColor("#ffffff"), 5)
    pen.setCapStyle(Qt.RoundCap)
    pen.setJoinStyle(Qt.RoundJoin)
    painter.setPen(pen)
    path = QPainterPath(QPointF(32, 13))
    path.lineTo(32, 40)
    path.moveTo(21, 30)
    path.lineTo(32, 41)
    path.lineTo(43, 30)
    path.moveTo(19, 50)
    path.lineTo(45, 50)
    painter.drawPath(path)
    painter.end()
    return QIcon(pixmap)


def _bring_window_to_front(widget):
    """Reliably bring a Qt top-level window above active browser windows on Windows."""
    if widget is None:
        return
    if widget.isMinimized():
        widget.showNormal()
    else:
        widget.show()
    widget.raise_()
    widget.activateWindow()

    if sys.platform != "win32" or QApplication.platformName() == "offscreen":
        return

    try:
        import ctypes

        user32 = ctypes.windll.user32
        kernel32 = ctypes.windll.kernel32
        hwnd = int(widget.winId())
        if not hwnd:
            return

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
            # Briefly pulse TOPMOST -> NOTOPMOST to reliably appear over Chrome/Edge without sticking forever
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


class MainWindow(QMainWindow):
    def __init__(self, config_manager, engine, gpt_service, bridge=None, parent=None):
        super().__init__(parent)
        self.config_manager = config_manager
        self.engine = engine
        self.gpt_service = gpt_service
        self.bridge = None
        self.jobs = AsyncJobs(engine, self)
        self.signals = EngineSignalBridge(self)
        self.signals.event_received.connect(self._on_engine_event, Qt.QueuedConnection)
        self.signals.browser_download_requested.connect(self._on_browser_download, Qt.QueuedConnection)
        self.engine.add_listener(self.signals.on_engine_event)
        self._quitting = False
        self._shutdown_done = False
        self._tray_hint_shown = False
        self._browser_queue = deque()
        self._add_dialog = None
        self._progress_dialogs = {}
        self._clipboard_seen = set()
        self._clipboard_url = ""
        self._rows = ()
        self._detail_id = ""
        self._histories = {}
        self._tree_items = {}
        self._user_dialog = None

        self.setWindowTitle("NovaIDM")
        self.setWindowIcon(_app_icon())
        QApplication.setWindowIcon(self.windowIcon())
        self.setMinimumSize(860, 540)
        self.resize(1280, 780)
        self._build_toolbar()
        self._build_workspace()
        self._build_status()
        self._build_tray()
        self.attach_bridge(bridge)
        self._apply_theme()
        self._refresh()
        self._refresh_timer = QTimer(self)
        self._refresh_timer.setInterval(500)
        self._refresh_timer.timeout.connect(self._refresh)
        self._refresh_timer.start()
        QApplication.clipboard().dataChanged.connect(self._check_clipboard)
        app = QApplication.instance()
        app.aboutToQuit.connect(self._shutdown)

    def attach_bridge(self, bridge):
        self.bridge = bridge
        if bridge is not None:
            bridge.on_browser_download_request = self.handle_browser_download_request

    def handle_browser_download_request(self, payload):
        """FastAPI callback. It can be called from any non-Qt thread."""
        self.signals.on_browser_download_request(payload)

    def _build_toolbar(self):
        toolbar = QToolBar("下载操作", self)
        toolbar.setObjectName("downloadsToolbar")
        toolbar.setMovable(False)
        self.addToolBar(Qt.TopToolBarArea, toolbar)

        def action(label, slot, shortcut=None, checkable=False):
            item = QAction(label, self, checkable=checkable)
            item.triggered.connect(slot)
            if shortcut:
                item.setShortcut(shortcut)
            toolbar.addAction(item)
            return item

        new = action("新建下载", lambda: self._open_add(), "Ctrl+N")
        toolbar.widgetForAction(new).setObjectName("primary")
        self.resume_action = action("继续", lambda: self._operate(self.engine.start_task))
        self.pause_action = action("暂停", lambda: self._operate(self.engine.pause_task))
        action("全部暂停", self._pause_all)
        self.delete_action = action("删除", lambda: self._delete(False), "Delete")
        toolbar.addSeparator()
        action("批量抓取", self._batch)
        action("计划任务", self._schedule)
        action("设置", self._settings)
        action("浏览器扩展", self._extension)
        toolbar.addSeparator()
        self.ai_action = action("✨ AI 助手", self._toggle_ai, checkable=True)
        self.theme_action = action("切换为浅色", self._toggle_theme)

    def _build_workspace(self):
        root = QWidget()
        self.setCentralWidget(root)
        layout = QVBoxLayout(root)
        layout.setContentsMargins(10, 10, 10, 8)
        layout.setSpacing(8)
        self.banner = QFrame(objectName="clipboardBanner")
        banner_layout = QHBoxLayout(self.banner)
        self.banner_text = plain_label()
        self.banner_text.setWordWrap(True)
        banner_layout.addWidget(self.banner_text, 1)
        download = QPushButton("立即下载", objectName="primary")
        download.clicked.connect(self._add_clipboard)
        ignore = QPushButton("忽略")
        ignore.clicked.connect(self.banner.hide)
        banner_layout.addWidget(download)
        banner_layout.addWidget(ignore)
        self.banner.hide()
        layout.addWidget(self.banner)

        self.splitter = QSplitter(Qt.Horizontal)
        self.splitter.setChildrenCollapsible(False)
        layout.addWidget(self.splitter, 1)
        sidebar = QFrame(objectName="surface")
        sidebar.setMinimumWidth(165)
        sidebar.setMaximumWidth(290)
        side_layout = QVBoxLayout(sidebar)
        brand = plain_label("NovaIDM")
        brand.setObjectName("sectionTitle")
        side_layout.addWidget(brand)
        self.search = QLineEdit()
        self.search.setPlaceholderText("搜索文件名或链接")
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self._refresh)
        side_layout.addWidget(self.search)
        self.tree = QTreeWidget()
        self.tree.setHeaderHidden(True)
        self.tree.setIndentation(12)
        self.tree.setUniformRowHeights(True)
        side_layout.addWidget(self.tree, 1)
        self._rebuild_category_tree()
        self.tree.currentItemChanged.connect(self._refresh)
        self.splitter.addWidget(sidebar)

        center = QWidget()
        center_layout = QVBoxLayout(center)
        center_layout.setContentsMargins(4, 0, 4, 0)
        self.table = QTableWidget(0, 9)
        self.table.setHorizontalHeaderLabels(
            ("文件名", "分类", "大小", "状态", "进度", "下载速度", "剩余时间", "线程数", "添加时间")
        )
        self.table.setSelectionMode(QTableWidget.ExtendedSelection)
        self.table.setSelectionBehavior(QTableWidget.SelectRows)
        self.table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.table.setAlternatingRowColors(True)
        self.table.setShowGrid(False)
        self.table.verticalHeader().hide()
        self.table.verticalHeader().setDefaultSectionSize(32)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.Stretch)
        header.setMinimumSectionSize(50)
        for column, width in enumerate((95, 88, 86, 105, 104, 85, 65, 129), start=1):
            self.table.setColumnWidth(column, width)
        self.table.setItemDelegateForColumn(4, _ProgressDelegate(self.table))
        self.table.setContextMenuPolicy(Qt.CustomContextMenu)
        self.table.customContextMenuRequested.connect(self._context_menu)
        self.table.cellDoubleClicked.connect(self._double_click)
        self.table.itemSelectionChanged.connect(self._selection_changed)
        center_layout.addWidget(self.table, 1)

        self.detail_toggle = QToolButton()
        self.detail_toggle.setText("传输详情")
        self.detail_toggle.setCheckable(True)
        self.detail_toggle.setChecked(True)
        self.detail_toggle.setArrowType(Qt.DownArrow)
        self.detail_toggle.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
        center_layout.addWidget(self.detail_toggle, alignment=Qt.AlignLeft)
        self.detail = QFrame(objectName="surface")
        details = QHBoxLayout(self.detail)
        progress_column = QVBoxLayout()
        self.detail_name = plain_label("选择任务以查看分片进度")
        self.detail_name.setMaximumHeight(25)
        progress_column.addWidget(self.detail_name)
        self.segments = SegmentProgressWidget()
        progress_column.addWidget(self.segments)
        progress_column.addStretch()
        details.addLayout(progress_column, 1)
        self.chart = SpeedChartWidget()
        details.addWidget(self.chart, 2)
        center_layout.addWidget(self.detail)
        self.detail_toggle.toggled.connect(self.detail.setVisible)
        self.detail_toggle.toggled.connect(
            lambda visible: self.detail_toggle.setArrowType(Qt.DownArrow if visible else Qt.RightArrow)
        )
        self.splitter.addWidget(center)
        self.splitter.setStretchFactor(1, 1)

        self.assistant = AIAssistantPanel(self.engine, self.gpt_service, self.selected_task_id)
        self.assistant.collapse_requested.connect(lambda: self.ai_action.setChecked(False))
        self.ai_action.toggled.connect(self.assistant.setVisible)
        self.splitter.addWidget(self.assistant)
        self.assistant.hide()
        self.splitter.setSizes([182, 990, 320])

    def _build_status(self):
        status = self.statusBar()
        self.speed_status = plain_label()
        status.addWidget(self.speed_status, 1)
        self.bridge_status = plain_label()
        self.bridge_status.setObjectName("badge")
        status.addPermanentWidget(self.bridge_status)
        self.gpt_status = plain_label()
        self.gpt_status.setObjectName("badge")
        status.addPermanentWidget(self.gpt_status)
        self.speed_limit = QComboBox()
        self.speed_limit.setAccessibleName("全局限速")
        self.speed_limit.addItem("不限速", 0)
        for rate in (128, 256, 512, 1024, 2048, 5120):
            self.speed_limit.addItem(f"{rate} KB/s", rate)
        self._preset_limit_count = self.speed_limit.count()
        self.speed_limit.activated.connect(self._change_limit)
        status.addPermanentWidget(plain_label("全局限速"))
        status.addPermanentWidget(self.speed_limit)

    def _build_tray(self):
        self.tray = QSystemTrayIcon(self.windowIcon(), self)
        self.tray.setToolTip("NovaIDM")
        menu = QMenu(self)
        menu.addAction("显示 / 隐藏", self._toggle_visibility)
        menu.addAction("新建下载", lambda: self._open_add())
        menu.addAction("全部暂停", self._pause_all)
        menu.addSeparator()
        menu.addAction("退出", self._quit)
        self.tray.setContextMenu(menu)
        self.tray.activated.connect(self._tray_activated)
        if self.tray.isSystemTrayAvailable():
            self.tray.show()

    def _tray_activated(self, reason):
        if reason in (QSystemTrayIcon.Trigger, QSystemTrayIcon.DoubleClick):
            self._toggle_visibility()

    def _toggle_visibility(self):
        if self.isVisible() and not self.isMinimized():
            self.hide()
        else:
            self._show_window()

    def _show_window(self):
        _bring_window_to_front(self)

    def _rebuild_category_tree(self):
        current = self.tree.currentItem()
        selected = current.data(0, Qt.UserRole) if current else "all"
        labels = category_labels(self.config_manager.config)
        with QSignalBlocker(self.tree):
            self.tree.clear()
            self._tree_items.clear()
            for key, label in (
                ("all", "全部任务"), ("unfinished", "未完成"), ("completed", "已完成"),
                ("queue", "队列 / 计划"), *labels.items(),
            ):
                item = QTreeWidgetItem([label])
                item.setData(0, Qt.UserRole, key)
                self.tree.addTopLevelItem(item)
                self._tree_items[key] = (item, label)
            self.tree.setCurrentItem(self._tree_items.get(selected, self._tree_items["all"])[0])

    @staticmethod
    def _in_filter(task, key):
        if key == "all":
            return True
        if key == "unfinished":
            return task.status != "completed"
        if key == "completed":
            return task.status == "completed"
        if key == "queue":
            return task.status in ("queued", "scheduled", "paused")
        return task.category == key

    def _refresh(self):
        if self._quitting:
            return
        tasks = self.engine.get_all_tasks()
        current = self.tree.currentItem()
        category = current.data(0, Qt.UserRole) if current else "all"
        search = self.search.text().strip().casefold()
        visible = [
            task for task in tasks
            if self._in_filter(task, category)
            and (not search or search in task.filename.casefold() or search in task.url.casefold())
        ]
        for key, (item, label) in self._tree_items.items():
            title = f"{label}  {sum(self._in_filter(task, key) for task in tasks)}"
            if title != item.text(0):
                item.setText(0, title)
        self._refresh_table(visible)

        active = 0
        speed = 0.0
        for task in tasks:
            if task.status in ACTIVE_STATUSES:
                active += 1
                speed += task.speed
                self._histories.setdefault(task.id, deque(maxlen=60)).append(task.speed)
            elif task.id in self._histories and self._histories[task.id][-1] != 0:
                self._histories[task.id].append(0)
        self._refresh_detail()
        self.speed_status.setText(f"总速度 {format_speed(speed)}    ·    传输中 {active}")
        self.bridge_status.setText(
            "浏览器桥接在线" if self.bridge is not None and self.bridge.is_running else "浏览器桥接离线"
        )
        self.gpt_status.setText(
            f"GPT · {self.config_manager.config.gpt.model}" if self.gpt_service.is_configured() else "GPT 未配置"
        )
        self._sync_limit()
        if self._browser_queue and QApplication.activeModalWidget() is None:
            QTimer.singleShot(0, self._next_browser_download)

    def _refresh_table(self, tasks):
        ids = tuple(task.id for task in tasks)
        blocker = QSignalBlocker(self.table)
        if ids != self._rows:
            selected = set(self._selected_ids())
            previous = self.selected_task_id()
            scrollbar = self.table.verticalScrollBar()
            position = scrollbar.value()
            self._rows = ids
            self.table.clearContents()
            self.table.setRowCount(len(tasks))
            model = self.table.selectionModel()
            for row, task in enumerate(tasks):
                cell = update_table_cell(self.table, row, 0, task.filename)
                cell.setData(Qt.UserRole, task.id)
                index = self.table.model().index(row, 0)
                if task.id == previous:
                    model.setCurrentIndex(index, model.NoUpdate)
                if task.id in selected:
                    model.select(index, model.Select | model.Rows)
            scrollbar.setValue(position)

        labels = category_labels(self.config_manager.config)
        for row, task in enumerate(tasks):
            scheduled = task.schedule_at.replace("T", " ") if task.status == "scheduled" else ""
            status = STATUS_LABELS.get(task.status, task.status)
            values = (
                task.filename, labels.get(task.category, task.category), size_label(task.total_size),
                status, "", format_speed(task.speed), format_eta(task.eta_seconds), str(task.threads),
                datetime.fromtimestamp(task.created_at).strftime("%Y-%m-%d %H:%M"),
            )
            for column, value in enumerate(values):
                cell = update_table_cell(self.table, row, column, value)
                if column == 4 and cell.data(Qt.UserRole) != task.progress:
                    cell.setData(Qt.UserRole, task.progress)
                    cell.setData(Qt.AccessibleTextRole, f"{task.progress:.1f}%")
                elif column == 3:
                    cell.setToolTip(task.error_message or scheduled or status)
                elif column == 0:
                    cell.setToolTip(f"{task.filename}\n{task.url}")
        del blocker
        self._update_toolbar()

    def _selected_ids(self):
        ids = []
        for index in self.table.selectionModel().selectedRows():
            cell = self.table.item(index.row(), 0)
            if cell and cell.data(Qt.UserRole):
                ids.append(cell.data(Qt.UserRole))
        return ids

    def selected_task_id(self):
        ids = self._selected_ids()
        cell = self.table.item(self.table.currentRow(), 0)
        if cell and cell.data(Qt.UserRole) in ids:
            return cell.data(Qt.UserRole)
        return ids[0] if ids else ""

    def _selection_changed(self):
        self._update_toolbar()
        self._refresh_detail()

    def _update_toolbar(self):
        tasks = [self.engine.get_task(task_id) for task_id in self._selected_ids()]
        states = {task.status for task in tasks if task is not None}
        self.resume_action.setEnabled(bool(states & {"paused", "error", "scheduled", "queued"}))
        self.pause_action.setEnabled(bool(states & (ACTIVE_STATUSES | {"queued", "scheduled"})))
        self.delete_action.setEnabled(bool(states))

    def _refresh_detail(self):
        task_id = self.selected_task_id()
        task = self.engine.get_task(task_id) if task_id else None
        if task_id != self._detail_id or task:
            text = task.filename if task else "选择任务以查看分片进度"
            metrics = self.detail_name.fontMetrics()
            self.detail_name.setText(metrics.elidedText(text, Qt.ElideMiddle, max(140, self.segments.width())))
            self.detail_name.setToolTip(text if task else "")
            self.segments.set_task(task)
            self._detail_id = task_id
        self.chart.set_samples(self._histories.get(task_id, ()))

    @pyqtSlot(str, dict)
    def _on_engine_event(self, event, payload):
        if self._quitting:
            return
        if event == "task_deleted":
            self._histories.pop(payload.get("id"), None)
        elif event == "task_completed":
            name = payload.get("filename", "")
            config = self.config_manager.config
            self.statusBar().showMessage(f"下载完成：{name}", 6500)
            if config.show_notifications and self.tray.isVisible():
                self.tray.showMessage("下载完成", name, QSystemTrayIcon.Information, 4500)
            if getattr(config, "play_sound_on_complete", False):
                try:
                    play_completion_sound(getattr(config, "complete_sound_path", ""))
                except (ImportError, OSError, RuntimeError, ValueError):
                    pass

    def _sync_limit(self):
        current = self.config_manager.config.global_speed_limit_kbps
        if self.speed_limit.currentData() == current:
            return
        with QSignalBlocker(self.speed_limit):
            while self.speed_limit.count() > self._preset_limit_count:
                self.speed_limit.removeItem(self._preset_limit_count)
            index = self.speed_limit.findData(current)
            if index < 0:
                self.speed_limit.addItem(f"{current} KB/s", current)
                index = self.speed_limit.count() - 1
            self.speed_limit.setCurrentIndex(index)

    def _change_limit(self):
        config = self.config_manager.config
        old = config.global_speed_limit_kbps
        config.global_speed_limit_kbps = int(self.speed_limit.currentData())
        try:
            self.config_manager.save()
        except OSError as exc:
            config.global_speed_limit_kbps = old
            self.statusBar().showMessage(f"无法保存限速：{exc}", 6500)
            self._sync_limit()
            return
        self.engine.apply_config_updates()

    @pyqtSlot(dict)
    def _on_browser_download(self, payload):
        if not self._quitting and is_http_url(str(payload.get("url") or "").strip()):
            self._browser_queue.append(payload)
            self._next_browser_download()

    def _next_browser_download(self):
        if (not self._quitting and self._browser_queue and self._add_dialog is None
                and self._user_dialog is None and QApplication.activeModalWidget() is None):
            self._open_add(self._browser_queue.popleft(), from_browser=True)

    def _open_add(self, prefill=None, *, from_browser=False):
        if self._quitting:
            return
        if self._add_dialog is not None:
            _bring_window_to_front(self._add_dialog)
            return
        main_hidden = (not self.isVisible()) or self.isMinimized()
        dialog_parent = None if (from_browser and main_hidden) else self
        if not from_browser:
            self._show_window()
        dialog = AddDownloadDialog(
            self.engine, self.gpt_service, prefill=prefill, parent=dialog_parent,
            config_manager=self.config_manager,
        )
        if dialog_parent is None:
            dialog.setWindowFlags(dialog.windowFlags() | Qt.Window)
            dialog.setWindowIcon(self.windowIcon())
        self._add_dialog = dialog
        if from_browser:
            QTimer.singleShot(25, lambda: self._elevate_popup(dialog))
        result = dialog.exec_()
        self._add_dialog = None
        if result == QDialog.Accepted and dialog.task is not None:
            self.statusBar().showMessage(f"已添加：{dialog.task.filename}", 4500)
            if from_browser and main_hidden and self.tray.isVisible() and self.config_manager.config.show_notifications:
                self.tray.showMessage("开始下载", dialog.task.filename, QSystemTrayIcon.Information, 3000)
        dialog.deleteLater()
        if not self._quitting:
            self._refresh()
            QTimer.singleShot(0, self._next_browser_download)

    def _elevate_popup(self, dialog):
        if dialog is self._add_dialog and not self._quitting:
            _bring_window_to_front(dialog)
            dialog.start.setFocus(Qt.OtherFocusReason)

    def _run_dialog(self, dialog):
        previous = self._user_dialog
        self._user_dialog = dialog
        try:
            return dialog.exec_()
        finally:
            self._user_dialog = previous
            dialog.deleteLater()
            QTimer.singleShot(0, self._next_browser_download)

    def _batch(self):
        self._run_dialog(BatchDownloadDialog(self.engine, self.gpt_service, self))
        self._refresh()

    def _schedule(self):
        self._run_dialog(ScheduleDialog(self.config_manager, self.engine, self))
        self._refresh()

    def _settings(self):
        previous_port = self.config_manager.config.bridge_port
        dialog = SettingsDialog(self.config_manager, self.engine, self.gpt_service, self)
        if self._run_dialog(dialog) != QDialog.Accepted:
            return
        self._rebuild_category_tree()
        self._apply_theme()
        if not self.config_manager.config.clipboard_monitor:
            self.banner.hide()
        if self.bridge is not None and previous_port != self.config_manager.config.bridge_port:
            try:
                self.bridge.stop()
                self.bridge.start()
            except Exception as exc:
                self.statusBar().showMessage(f"无法重新启动浏览器桥接：{exc}", 6500)
        self._refresh()

    def _extension(self):
        self._run_dialog(ExtensionGuideDialog(self.config_manager, self.bridge, self))

    def _toggle_ai(self, checked):
        if checked:
            self._focus_assistant()

    def _focus_assistant(self):
        self.ai_action.setChecked(True)
        self.assistant.show()
        sizes = self.splitter.sizes()
        if sizes[2] < 300:
            width = max(300, min(390, self.width() // 3))
            self.splitter.setSizes([sizes[0], max(360, self.width() - sizes[0] - width), width])
        self.assistant.input.setFocus(Qt.OtherFocusReason)

    def _apply_theme(self):
        theme = self.config_manager.config.theme
        dark = theme != "light"
        palette = QPalette()
        for role, pair in (
            (QPalette.Window, ("#111827", "#f4f6fb")),
            (QPalette.WindowText, ("#eef2ff", "#182641")),
            (QPalette.Base, ("#1b2537", "#ffffff")),
            (QPalette.AlternateBase, ("#202c40", "#eef2f9")),
            (QPalette.Text, ("#eef2ff", "#182641")),
            (QPalette.Button, ("#1b2537", "#ffffff")),
            (QPalette.ButtonText, ("#eef2ff", "#182641")),
            (QPalette.Highlight, ("#344777", "#dce5ff")),
            (QPalette.HighlightedText, ("#eef2ff", "#182641")),
        ):
            palette.setColor(role, QColor(pair[0 if dark else 1]))
        QApplication.setPalette(palette)
        QApplication.instance().setStyleSheet(get_stylesheet(theme))
        self.theme_action.setText("切换为浅色" if dark else "切换为深色")
        self.assistant.refresh_theme()

    def _toggle_theme(self):
        config = self.config_manager.config
        previous = config.theme
        config.theme = "dark" if previous == "light" else "light"
        try:
            self.config_manager.save()
        except OSError as exc:
            config.theme = previous
            self.statusBar().showMessage(f"无法保存主题：{exc}", 6500)
            return
        self._apply_theme()

    @staticmethod
    def _downloadable_clipboard_url(text):
        if not is_http_url(text):
            return False
        parsed = urlsplit(text)
        candidates = [unquote(parsed.path)]
        candidates.extend(value for key, value in parse_qsl(parsed.query)
                          if key.casefold() in {"filename", "file", "download", "url"})
        for candidate in candidates:
            suffix = Path(candidate.split("?", 1)[0]).suffix.lower().lstrip(".")
            if suffix in EXT_TO_CATEGORY and suffix not in {"html", "htm"}:
                return True
        return False

    def _check_clipboard(self):
        if self._quitting or not self.config_manager.config.clipboard_monitor:
            return
        url = QApplication.clipboard().text().strip()
        if url in self._clipboard_seen or not self._downloadable_clipboard_url(url):
            return
        self._clipboard_seen.add(url)
        self._clipboard_url = url
        display = url if len(url) < 140 else f"{url[:137]}…"
        self.banner_text.setText(f"检测到剪贴板链接：{display}")
        self.banner_text.setToolTip(url)
        self.banner.show()

    def _add_clipboard(self):
        self.banner.hide()
        if self._clipboard_url:
            self._open_add({"url": self._clipboard_url})

    def _operate(self, operation, ids=None):
        for task_id in self._selected_ids() if ids is None else ids:
            if self.engine.get_task(task_id) is not None:
                operation(task_id)
        self._refresh()

    def _pause_all(self):
        count = self.engine.pause_all()
        self.statusBar().showMessage(f"已请求暂停 {count} 个任务", 4000)
        self._refresh()

    def _delete(self, delete_file, ids=None):
        selected = self._selected_ids() if ids is None else ids
        if selected and confirm_download_removal(self, delete_file):
            self._operate(lambda task_id: self.engine.delete_task(task_id, delete_file=delete_file), selected)

    def _context_menu(self, point):
        cell = self.table.itemAt(point)
        if cell is None:
            return
        if not cell.isSelected():
            self.table.selectRow(cell.row())
        task_id = self.table.item(cell.row(), 0).data(Qt.UserRole)
        task = self.engine.get_task(task_id)
        if task is None:
            return
        ids = self._selected_ids()
        menu = QMenu(self)
        active = task.status in ACTIVE_STATUSES
        complete = task.status == "completed"

        def add(label, callback, enabled=True):
            action = menu.addAction(label, callback)
            action.setEnabled(enabled)

        add("继续下载", lambda: self._operate(self.engine.start_task, ids), not complete and not active)
        add("暂停下载", lambda: self._operate(self.engine.pause_task, ids),
            active or task.status in ("queued", "scheduled"))
        add("查看分片详情", lambda: self._show_progress(task_id))
        add("重新下载", lambda: self._operate(self.engine.restart_task, [task_id]), not active)
        menu.addSeparator()
        add("打开文件", lambda: self._open_task_path(task_id), complete)
        add("打开所在文件夹", lambda: self._open_task_path(task_id, folder=True))
        add("复制下载链接", lambda: QApplication.clipboard().setText(task.url))
        add("计算 MD5 / SHA256 校验和", lambda: self._hashes(task_id), complete)
        menu.addSeparator()
        gpt = self.gpt_service.is_configured()
        add("✨ AI 智能重命名", lambda: self._rename_task(task_id), gpt and not active and task.status != "queued")
        add("✨ AI 总结文件内容", lambda: self._summarize(task_id), complete and gpt)
        menu.addSeparator()
        add("删除任务（保留文件）", lambda: self._delete(False, ids))
        add("删除任务及本地文件", lambda: self._delete(True, ids))
        menu.exec_(self.table.viewport().mapToGlobal(point))
        menu.deleteLater()
        QTimer.singleShot(0, self._next_browser_download)

    def _double_click(self, row, _column):
        item = self.table.item(row, 0)
        task = self.engine.get_task(item.data(Qt.UserRole)) if item else None
        if task:
            if task.status == "completed":
                self._open_task_path(task.id)
            else:
                self._show_progress(task.id)

    def _show_progress(self, task_id):
        if self.engine.get_task(task_id) is None:
            return
        dialog = self._progress_dialogs.get(task_id)
        if dialog is None:
            dialog = DownloadProgressDialog(self.engine, task_id, self)
            dialog.setAttribute(Qt.WA_DeleteOnClose)
            dialog.finished.connect(lambda: self._progress_dialogs.pop(task_id, None))
            self._progress_dialogs[task_id] = dialog
        dialog.show()
        dialog.raise_()
        dialog.activateWindow()

    def _open_task_path(self, task_id, folder=False):
        task = self.engine.get_task(task_id)
        if task is None or (not folder and task.status != "completed"):
            return
        path = Path(task.save_dir) if folder else task.file_path
        if not path.exists() or not QDesktopServices.openUrl(QUrl.fromLocalFile(str(path.resolve()))):
            self.statusBar().showMessage(f"无法打开：{path}", 6500)

    def _hashes(self, task_id):
        task = self.engine.get_task(task_id)
        if task is None or task.status != "completed":
            return
        path = task.file_path
        self.statusBar().showMessage(f"正在计算校验和：{task.filename}")

        def show(result):
            text = f"MD5  {result['md5']}\nSHA256  {result['sha256']}"
            message = QMessageBox(self)
            message.setWindowTitle("文件校验和")
            message.setTextFormat(Qt.PlainText)
            message.setTextInteractionFlags(Qt.TextSelectableByMouse)
            message.setText(f"{path.name}\n\n{text}")
            copy = message.addButton("复制", QMessageBox.ActionRole)
            message.addButton("关闭", QMessageBox.RejectRole)
            self.statusBar().clearMessage()
            self._run_dialog(message)
            if message.clickedButton() == copy:
                QApplication.clipboard().setText(text)

        self.jobs.submit(
            asyncio.to_thread(compute_file_hashes, path),
            show, lambda error: self.statusBar().showMessage(f"计算校验和失败：{error}", 6500),
        )

    def _rename_task(self, task_id):
        task = self.engine.get_task(task_id)
        if task is None or task.status in ACTIVE_STATUSES or task.status == "queued":
            return
        self.statusBar().showMessage("GPT 正在建议文件名…")

        def show(result):
            current = self.engine.get_task(task_id)
            if current is None:
                self.statusBar().clearMessage()
                return
            suggested = result.get("filename") or current.filename
            prompt = QInputDialog(self)
            prompt.setWindowTitle("AI 智能重命名")
            note = result.get("risk_note") or result.get("reason")
            prompt.setLabelText("确认文件名")
            prompt.setTextValue(suggested)
            self.statusBar().clearMessage()
            accepted = self._run_dialog(prompt) == QDialog.Accepted
            if not accepted:
                return
            value = prompt.textValue().strip()
            if not value:
                return
            name = sanitize_filename(value)
            category = result.get("category", "")
            changed = self.engine.get_task(task_id)
            if not changed or changed.status in ACTIVE_STATUSES or changed.status == "queued":
                self.statusBar().showMessage("任务状态已变化，请暂停后再重命名", 6500)
                return
            target = Path(changed.save_dir, name)
            path_key = str(target.resolve()).casefold()
            occupied = any(str(other.file_path.resolve()).casefold() == path_key
                           for other in self.engine.get_all_tasks() if other.id != task_id)
            part = target.with_name(f"{name}.novaidm.part")
            if name.casefold() != changed.filename.casefold() and (occupied or target.exists() or part.exists()):
                self.statusBar().showMessage("目标文件名已存在", 6500)
                return
            labels = category_labels(self.config_manager.config)
            if self.engine.rename_task_file(task_id, name, category if category in labels else ""):
                if note:
                    self.engine.update_task_ai_info(task_id, ai_risk_note=str(note))
                self.statusBar().showMessage(f"已重命名：{name}", 5000)
                self._refresh()
            else:
                self.statusBar().showMessage("无法重命名任务", 6500)

        self.jobs.submit(
            self.gpt_service.suggest_filename_and_category(
                task.url, page_title=task.page_title, current_filename=task.filename,
                mime_type=task.mime_type, total_size=task.total_size,
            ),
            show, lambda error: self.statusBar().showMessage(f"GPT 重命名建议失败：{error}", 6500),
        )

    def _summarize(self, task_id):
        self._focus_assistant()
        self.assistant.summarize_task(task_id)

    def _quit(self):
        self._quitting = True
        self.close()

    def closeEvent(self, event):
        if (not self._quitting and self.config_manager.config.minimize_to_tray
                and self.tray.isVisible() and self.tray.isSystemTrayAvailable()):
            event.ignore()
            self.hide()
            if not self._tray_hint_shown:
                self.tray.showMessage("NovaIDM", "下载将在后台继续，点击托盘图标可恢复窗口。")
                self._tray_hint_shown = True
            return
        self._shutdown()
        event.accept()
        QApplication.quit()

    def _shutdown(self):
        if self._shutdown_done:
            return
        self._quitting = True
        self._shutdown_done = True
        self._refresh_timer.stop()
        self._browser_queue.clear()
        if self._add_dialog is not None:
            self._add_dialog.reject()
        if self._user_dialog is not None:
            self._user_dialog.reject()
        for dialog in tuple(self._progress_dialogs.values()):
            dialog.close()
        self.jobs.cancel_all()
        self.assistant.stop()
        self.tray.hide()
        self.engine.remove_listener(self.signals.on_engine_event)
        try:
            if self.bridge is not None:
                self.bridge.stop()
        finally:
            self.engine.shutdown()

