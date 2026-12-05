"""Notion-inspired native NovaIDM download manager window."""

from __future__ import annotations

import asyncio
import sys
from collections import deque
from datetime import datetime
from pathlib import Path
from urllib.parse import parse_qsl, unquote, urlsplit

from PyQt5.QtCore import QObject, QPointF, QRectF, QSignalBlocker, QSize, Qt, QTimer, QUrl, pyqtSignal, pyqtSlot
from PyQt5.QtGui import QColor, QDesktopServices, QFont, QIcon, QPainter, QPainterPath, QPalette, QPen, QPixmap
from PyQt5.QtWidgets import (
    QAction, QApplication, QButtonGroup, QComboBox, QDialog, QFrame, QHBoxLayout, QHeaderView,
    QInputDialog, QLineEdit, QMainWindow, QMenu, QMessageBox, QPushButton, QSplitter,
    QStackedWidget, QStyle, QStyledItemDelegate, QSystemTrayIcon, QTableWidget,
    QToolButton, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget,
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
from .theme import (
    active_palette, get_category_sticker, get_palette, get_status_sticker,
    get_stylesheet, is_dark_theme, set_active_theme,
)
from .widgets import (
    ACTIVE_STATUSES, STATUS_LABELS, AsyncJobs, DownloadProgressDialog, SegmentProgressWidget,
    SpeedChartWidget, confirm_download_removal, is_http_url, plain_label, size_label, update_table_cell,
)

_COUNT_ROLE = Qt.UserRole + 1
_CATEGORY_ROLE = Qt.UserRole + 2
_STATUS_ROLE = Qt.UserRole + 3


class EngineSignalBridge(QObject):
    event_received = pyqtSignal(str, dict)
    browser_download_requested = pyqtSignal(dict)
    shutdown_requested = pyqtSignal()
    show_requested = pyqtSignal()

    def on_engine_event(self, event, payload):
        self.event_received.emit(event, payload)

    def on_browser_download_request(self, payload):
        self.browser_download_requested.emit(dict(payload))


def _is_dark_widget(widget) -> bool:
    return is_dark_theme()


class _SidebarItemDelegate(QStyledItemDelegate):
    """Render Notion sidebar rows with decorative sticker dots and right-aligned muted counts."""

    def paint(self, painter, option, index):
        dark = _is_dark_widget(option.widget)
        pal = get_palette("dark" if dark else "light")
        selected = bool(option.state & QStyle.State_Selected)
        hovered = bool(option.state & QStyle.State_MouseOver)

        painter.save()
        painter.setRenderHint(QPainter.Antialiasing)
        row_rect = QRectF(option.rect).adjusted(2, 1, -2, -1)
        if selected:
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(pal["sidebar_active"]))
            painter.drawRoundedRect(row_rect, 5, 5)
            # Subtle Notion Blue active indicator bar
            painter.setBrush(QColor(pal["primary"]))
            painter.drawRoundedRect(QRectF(row_rect.left() + 2, row_rect.top() + 6, 3, row_rect.height() - 12), 1.5, 1.5)
        elif hovered:
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(pal["sidebar_hover"]))
            painter.drawRoundedRect(row_rect, 5, 5)

        key = index.data(Qt.UserRole) or "all"
        dot_hex, _, _ = get_category_sticker(key, dark)
        dot_x = row_rect.left() + 13
        dot_y = row_rect.center().y()
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(dot_hex))
        painter.drawEllipse(QPointF(dot_x, dot_y), 3.6, 3.6)

        count = index.data(_COUNT_ROLE)
        count_text = str(count) if count is not None else ""
        count_w = 0
        if count_text:
            cfont = QFont(option.font)
            cfont.setPointSizeF(8.5)
            cfont.setWeight(QFont.Medium)
            painter.setFont(cfont)
            count_w = painter.fontMetrics().horizontalAdvance(count_text) + 12
            painter.setPen(QColor(pal["ink_muted"] if selected else pal["ink_faint"]))
            count_rect = QRectF(row_rect.right() - count_w, row_rect.top(), count_w - 8, row_rect.height())
            painter.drawText(count_rect, Qt.AlignRight | Qt.AlignVCenter, count_text)

        label = str(index.data(Qt.DisplayRole) or "")
        lfont = QFont(option.font)
        lfont.setPointSizeF(9.3)
        lfont.setWeight(QFont.DemiBold if selected else QFont.Normal)
        painter.setFont(lfont)
        painter.setPen(QColor(pal["ink"] if selected else pal["ink_secondary"]))
        text_rect = QRectF(dot_x + 11, row_rect.top(), max(20, row_rect.width() - (dot_x - row_rect.left()) - 14 - count_w), row_rect.height())
        elided = painter.fontMetrics().elidedText(label, Qt.ElideRight, int(text_rect.width()))
        painter.drawText(text_rect, Qt.AlignLeft | Qt.AlignVCenter, elided)
        painter.restore()

    def sizeHint(self, option, index):
        hint = super().sizeHint(option, index)
        return QSize(hint.width(), 32)


class _FilenameDelegate(QStyledItemDelegate):
    """Render filename cell with a subtle category sticker dot and clean bold text."""

    def paint(self, painter, option, index):
        dark = _is_dark_widget(option.widget)
        pal = get_palette("dark" if dark else "light")
        selected = bool(option.state & QStyle.State_Selected)
        hovered = bool(option.state & QStyle.State_MouseOver)

        painter.save()
        painter.setRenderHint(QPainter.Antialiasing)
        if selected:
            painter.fillRect(option.rect, QColor(pal["selection"]))
        elif hovered:
            painter.fillRect(option.rect, QColor(pal["row_hover"]))
        painter.setPen(QPen(QColor(pal["hairline"]), 1))
        painter.drawLine(option.rect.bottomLeft(), option.rect.bottomRight())

        cat_key = index.data(_CATEGORY_ROLE) or "General"
        dot_hex, _, _ = get_category_sticker(cat_key, dark)
        cx = option.rect.left() + 14
        cy = option.rect.center().y()
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(dot_hex))
        painter.drawEllipse(QPointF(cx, cy), 3.8, 3.8)

        text = str(index.data(Qt.DisplayRole) or "")
        font = QFont(option.font)
        font.setWeight(QFont.Medium)
        painter.setFont(font)
        painter.setPen(QColor(pal["ink"]))
        rect = option.rect.adjusted(26, 0, -10, 0)
        elided = painter.fontMetrics().elidedText(text, Qt.ElideMiddle, max(20, rect.width()))
        painter.drawText(rect, Qt.AlignLeft | Qt.AlignVCenter, elided)
        painter.restore()


class _PillBadgeDelegate(QStyledItemDelegate):
    """Draw Notion multi-select / status pills with optional semantic dot."""

    def __init__(self, kind: str, parent=None):
        super().__init__(parent)
        self._kind = kind

    def paint(self, painter, option, index):
        dark = _is_dark_widget(option.widget)
        pal = get_palette("dark" if dark else "light")
        selected = bool(option.state & QStyle.State_Selected)
        hovered = bool(option.state & QStyle.State_MouseOver)

        painter.save()
        painter.setRenderHint(QPainter.Antialiasing)
        if selected:
            painter.fillRect(option.rect, QColor(pal["selection"]))
        elif hovered:
            painter.fillRect(option.rect, QColor(pal["row_hover"]))
        painter.setPen(QPen(QColor(pal["hairline"]), 1))
        painter.drawLine(option.rect.bottomLeft(), option.rect.bottomRight())

        text = str(index.data(Qt.DisplayRole) or "")
        if not text:
            painter.restore()
            return
        if self._kind == "category":
            key = index.data(_CATEGORY_ROLE) or "General"
            dot_hex, bg_hex, fg_hex = get_category_sticker(key, dark)
            show_dot = False
        else:
            key = index.data(_STATUS_ROLE) or "paused"
            dot_hex, bg_hex, fg_hex = get_status_sticker(key, dark)
            show_dot = True

        font = QFont(option.font)
        font.setPointSizeF(8.3)
        font.setWeight(QFont.DemiBold)
        painter.setFont(font)
        fm = painter.fontMetrics()
        max_pill_w = max(36, option.rect.width() - 14)
        dot_space = 11 if show_dot else 0
        elided = fm.elidedText(text, Qt.ElideRight, max(16, max_pill_w - 16 - dot_space))
        pill_w = min(max_pill_w, fm.horizontalAdvance(elided) + 16 + dot_space)
        pill_h = 22
        pill_x = option.rect.left() + 8
        pill_y = option.rect.center().y() - pill_h / 2
        pill_rect = QRectF(pill_x, pill_y, pill_w, pill_h)

        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(bg_hex))
        painter.drawRoundedRect(pill_rect, 5, 5)

        text_left = pill_rect.left() + 8
        if show_dot:
            painter.setBrush(QColor(dot_hex))
            painter.drawEllipse(QPointF(pill_rect.left() + 9, pill_rect.center().y()), 3.0, 3.0)
            text_left = pill_rect.left() + 16

        painter.setPen(QColor(fg_hex))
        painter.drawText(
            QRectF(text_left, pill_rect.top(), pill_rect.right() - text_left - 6, pill_rect.height()),
            Qt.AlignLeft | Qt.AlignVCenter,
            elided,
        )
        painter.restore()


class _ProgressDelegate(QStyledItemDelegate):
    """Minimal Notion inline progress track + tabular percentage label."""

    def paint(self, painter, option, index):
        value = index.data(Qt.UserRole)
        if value is None:
            super().paint(painter, option, index)
            return
        dark = _is_dark_widget(option.widget)
        pal = get_palette("dark" if dark else "light")
        selected = bool(option.state & QStyle.State_Selected)
        hovered = bool(option.state & QStyle.State_MouseOver)

        painter.save()
        painter.setRenderHint(QPainter.Antialiasing)
        if selected:
            painter.fillRect(option.rect, QColor(pal["selection"]))
        elif hovered:
            painter.fillRect(option.rect, QColor(pal["row_hover"]))
        painter.setPen(QPen(QColor(pal["hairline"]), 1))
        painter.drawLine(option.rect.bottomLeft(), option.rect.bottomRight())

        pct = max(0.0, min(100.0, float(value)))
        status = index.data(_STATUS_ROLE) or ""
        label_text = f"{pct:.0f}%" if pct >= 100 or pct == 0 else f"{pct:.1f}%"

        font = QFont(option.font)
        font.setPointSizeF(8.3)
        font.setWeight(QFont.DemiBold)
        painter.setFont(font)
        label_w = 40
        track_rect = QRectF(
            option.rect.left() + 8,
            option.rect.center().y() - 3,
            max(24, option.rect.width() - label_w - 18),
            6,
        )

        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(pal["track"]))
        painter.drawRoundedRect(track_rect, 3, 3)

        if pct > 0:
            fill_w = max(6.0, track_rect.width() * pct / 100.0)
            fill_rect = QRectF(track_rect.left(), track_rect.top(), min(track_rect.width(), fill_w), track_rect.height())
            if status == "error":
                fill_color = pal["danger"]
            elif pct >= 100 or status == "completed":
                fill_color = pal["success"]
            elif status == "paused":
                fill_color = pal["ink_faint"]
            else:
                fill_color = pal["primary"]
            painter.setBrush(QColor(fill_color))
            painter.drawRoundedRect(fill_rect, 3, 3)

        painter.setPen(QColor(pal["ink_muted"]))
        label_rect = QRectF(track_rect.right() + 6, option.rect.top(), label_w, option.rect.height())
        painter.drawText(label_rect, Qt.AlignRight | Qt.AlignVCenter, label_text)
        painter.restore()


def _brand_monogram(dark: bool) -> QPixmap:
    pixmap = QPixmap(26, 26)
    pixmap.fill(Qt.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.Antialiasing)
    bg = QColor("#f1f0ee" if dark else "#111110")
    fg = QColor("#191919" if dark else "#ffffff")
    painter.setPen(Qt.NoPen)
    painter.setBrush(bg)
    painter.drawRoundedRect(QRectF(1, 1, 24, 24), 6, 6)
    font = QFont("Inter", 12, QFont.Bold)
    painter.setFont(font)
    painter.setPen(fg)
    painter.drawText(QRectF(0, 0, 26, 26), Qt.AlignCenter, "N")
    painter.end()
    return pixmap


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
    painter.setBrush(QColor("#0075de"))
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
        self.signals.shutdown_requested.connect(self._quit, Qt.QueuedConnection)
        self.signals.show_requested.connect(self._show_window, Qt.QueuedConnection)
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
        self._status_filter = "all"

        self.setWindowTitle("NovaIDM")
        self.setWindowIcon(_app_icon())
        QApplication.setWindowIcon(self.windowIcon())
        self.setMinimumSize(920, 580)
        self.resize(1320, 820)
        self._build_actions()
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
            bridge.on_shutdown_request = self.signals.shutdown_requested.emit
            bridge.on_show_request = self.signals.show_requested.emit

    def handle_browser_download_request(self, payload):
        """FastAPI callback. It can be called from any non-Qt thread."""
        self.signals.on_browser_download_request(payload)

    def _build_actions(self):
        def make(label, slot, shortcut=None, checkable=False):
            act = QAction(label, self, checkable=checkable)
            act.triggered.connect(slot)
            if shortcut:
                act.setShortcut(shortcut)
            self.addAction(act)
            return act

        self.new_action = make("+ 新建下载", lambda: self._open_add(), "Ctrl+N")
        self.resume_action = make("继续", lambda: self._operate(self.engine.start_task))
        self.pause_action = make("暂停", lambda: self._operate(self.engine.pause_task))
        self.pause_all_action = make("全部暂停", self._pause_all)
        self.delete_action = make("删除", lambda: self._delete(False), "Delete")
        self.ai_action = make("✦ AI 助手", self._toggle_ai, checkable=True)
        self.theme_action = make("深色", self._toggle_theme)

    def _make_action_button(self, action, object_name="headerGhost"):
        btn = QToolButton()
        btn.setObjectName(object_name)
        btn.setDefaultAction(action)
        btn.setToolButtonStyle(Qt.ToolButtonTextOnly)
        btn.setCursor(Qt.PointingHandCursor)
        return btn

    def _build_workspace(self):
        root = QWidget()
        self.setCentralWidget(root)
        outer = QHBoxLayout(root)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        self.splitter = QSplitter(Qt.Horizontal)
        self.splitter.setChildrenCollapsible(False)
        self.splitter.setHandleWidth(1)
        outer.addWidget(self.splitter, 1)

        # ── Left Notion Sidebar ───────────────────────────────────────────────
        sidebar = QFrame(objectName="sidebarPanel")
        sidebar.setMinimumWidth(205)
        sidebar.setMaximumWidth(295)
        side_layout = QVBoxLayout(sidebar)
        side_layout.setContentsMargins(12, 0, 12, 12)
        side_layout.setSpacing(10)

        brand_bar = QWidget(objectName="sidebarBrand")
        brand_bar.setFixedHeight(52)
        brand_row = QHBoxLayout(brand_bar)
        brand_row.setContentsMargins(4, 0, 0, 0)
        brand_row.setSpacing(9)
        self.brand_icon = plain_label()
        self.brand_icon.setFixedSize(26, 26)
        brand_row.addWidget(self.brand_icon)
        brand = plain_label("NovaIDM")
        brand.setObjectName("brandTitle")
        brand_row.addWidget(brand)
        brand_row.addStretch()
        self.theme_btn = self._make_action_button(self.theme_action, "iconGhost")
        self.theme_btn.setToolTip("切换浅色 / 深色主题")
        brand_row.addWidget(self.theme_btn)
        side_layout.addWidget(brand_bar)

        self.search = QLineEdit()
        self.search.setObjectName("sidebarSearch")
        self.search.setPlaceholderText("搜索文件名或链接…")
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self._refresh)
        side_layout.addWidget(self.search)

        nav_eyebrow = plain_label("视图与分类")
        nav_eyebrow.setObjectName("eyebrow")
        nav_eyebrow.setContentsMargins(6, 4, 0, 0)
        side_layout.addWidget(nav_eyebrow)

        self.tree = QTreeWidget()
        self.tree.setObjectName("sidebarTree")
        self.tree.setHeaderHidden(True)
        self.tree.setRootIsDecorated(False)
        self.tree.setIndentation(0)
        self.tree.setUniformRowHeights(True)
        self.tree.setMouseTracking(True)
        self.tree.setItemDelegate(_SidebarItemDelegate(self.tree))
        side_layout.addWidget(self.tree, 1)
        self._rebuild_category_tree()
        self.tree.currentItemChanged.connect(self._refresh)

        divider = QFrame(objectName="sidebarDivider")
        divider.setFixedHeight(1)
        side_layout.addWidget(divider)

        tools_eyebrow = plain_label("工具与扩展")
        tools_eyebrow.setObjectName("eyebrow")
        tools_eyebrow.setContentsMargins(6, 2, 0, 0)
        side_layout.addWidget(tools_eyebrow)

        tools_col = QVBoxLayout()
        tools_col.setSpacing(2)
        for label, slot in (
            ("⊞  批量导入与抓取", self._batch),
            ("◷  队列与计划任务", self._schedule),
            ("⬡  浏览器扩展", self._extension),
            ("⚙  偏好设置", self._settings),
        ):
            btn = QPushButton(label, objectName="sidebarBtn")
            btn.setCursor(Qt.PointingHandCursor)
            btn.clicked.connect(slot)
            tools_col.addWidget(btn)
        side_layout.addLayout(tools_col)
        self.splitter.addWidget(sidebar)

        # ── Main Document Canvas ──────────────────────────────────────────────
        canvas = QFrame(objectName="canvasPanel")
        canvas_layout = QVBoxLayout(canvas)
        canvas_layout.setContentsMargins(0, 0, 0, 0)
        canvas_layout.setSpacing(0)

        # Slim Notion Top Bar
        top_bar = QFrame(objectName="topHeaderBar")
        top_bar.setFixedHeight(52)
        top_row = QHBoxLayout(top_bar)
        top_row.setContentsMargins(24, 0, 20, 0)
        top_row.setSpacing(6)

        self.breadcrumb = plain_label("NovaIDM  /  全部任务")
        self.breadcrumb.setObjectName("breadcrumb")
        top_row.addWidget(self.breadcrumb)
        top_row.addStretch()

        top_row.addWidget(self._make_action_button(self.resume_action))
        top_row.addWidget(self._make_action_button(self.pause_action))
        top_row.addWidget(self._make_action_button(self.pause_all_action))
        top_row.addWidget(self._make_action_button(self.delete_action))

        vdiv = QFrame(objectName="headerDivider")
        vdiv.setFixedSize(1, 18)
        top_row.addSpacing(4)
        top_row.addWidget(vdiv)
        top_row.addSpacing(4)

        top_row.addWidget(self._make_action_button(self.ai_action, "aiToggle"))
        top_row.addSpacing(4)
        new_btn = QPushButton("+ 新建下载", objectName="primaryPill")
        new_btn.setCursor(Qt.PointingHandCursor)
        new_btn.clicked.connect(lambda: self._open_add())
        top_row.addWidget(new_btn)
        canvas_layout.addWidget(top_bar)

        # Inner Document Body
        content = QWidget()
        center_layout = QVBoxLayout(content)
        center_layout.setContentsMargins(24, 18, 24, 14)
        center_layout.setSpacing(12)

        # Clipboard callout banner
        self.banner = QFrame(objectName="clipboardBanner")
        banner_layout = QHBoxLayout(self.banner)
        banner_layout.setContentsMargins(14, 9, 12, 9)
        banner_layout.setSpacing(10)
        self.banner_text = plain_label()
        self.banner_text.setObjectName("calloutText")
        self.banner_text.setWordWrap(True)
        banner_layout.addWidget(self.banner_text, 1)
        download = QPushButton("立即下载", objectName="primary")
        download.clicked.connect(self._add_clipboard)
        ignore = QPushButton("忽略")
        ignore.clicked.connect(self.banner.hide)
        banner_layout.addWidget(download)
        banner_layout.addWidget(ignore)
        self.banner.hide()
        center_layout.addWidget(self.banner)

        # Page Title & Quiet Summary Pills
        title_row = QHBoxLayout()
        title_row.setSpacing(10)
        self.view_title = plain_label("全部任务")
        self.view_title.setObjectName("viewTitle")
        title_row.addWidget(self.view_title)
        title_row.addStretch()
        self.metric_active = plain_label("传输中 0")
        self.metric_active.setObjectName("metricPill")
        self.metric_speed = plain_label("0 B/s")
        self.metric_speed.setObjectName("metricPill")
        self.metric_completed = plain_label("已完成 0")
        self.metric_completed.setObjectName("metricPill")
        for pill in (self.metric_active, self.metric_speed, self.metric_completed):
            title_row.addWidget(pill)
        center_layout.addLayout(title_row)

        # Inline Database View Status Filter Bar
        filter_row = QHBoxLayout()
        filter_row.setSpacing(6)
        self._filter_group = QButtonGroup(self)
        self._filter_group.setExclusive(True)
        self._filter_buttons = {}
        for key, label in (
            ("all", "全部"),
            ("active", "下载中"),
            ("paused", "已暂停"),
            ("completed", "已完成"),
            ("error", "失败"),
        ):
            chip = QPushButton(label, objectName="filterChip")
            chip.setCheckable(True)
            chip.setCursor(Qt.PointingHandCursor)
            chip.setChecked(key == "all")
            chip.clicked.connect(lambda _checked=False, status_key=key: self._set_status_filter(status_key))
            self._filter_group.addButton(chip)
            self._filter_buttons[key] = chip
            filter_row.addWidget(chip)
        filter_row.addStretch()
        self.visible_count_label = plain_label("0 项任务")
        self.visible_count_label.setObjectName("fieldHint")
        filter_row.addWidget(self.visible_count_label)
        center_layout.addLayout(filter_row)

        # Database Table + Empty State Stack
        self.table_stack = QStackedWidget()
        self.table = QTableWidget(0, 9)
        self.table.setObjectName("taskTable")
        self.table.setHorizontalHeaderLabels(
            ("文件名", "分类", "大小", "状态", "进度", "下载速度", "剩余时间", "线程", "添加时间")
        )
        self.table.setSelectionMode(QTableWidget.ExtendedSelection)
        self.table.setSelectionBehavior(QTableWidget.SelectRows)
        self.table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.table.setAlternatingRowColors(False)
        self.table.setShowGrid(False)
        self.table.setMouseTracking(True)
        self.table.verticalHeader().hide()
        self.table.verticalHeader().setDefaultSectionSize(40)
        header = self.table.horizontalHeader()
        header.setDefaultAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        header.setSectionResizeMode(0, QHeaderView.Stretch)
        header.setMinimumSectionSize(52)
        for column, width in enumerate((98, 88, 98, 128, 98, 76, 52, 136), start=1):
            self.table.setColumnWidth(column, width)
        self.table.setItemDelegateForColumn(0, _FilenameDelegate(self.table))
        self.table.setItemDelegateForColumn(1, _PillBadgeDelegate("category", self.table))
        self.table.setItemDelegateForColumn(3, _PillBadgeDelegate("status", self.table))
        self.table.setItemDelegateForColumn(4, _ProgressDelegate(self.table))
        self.table.setContextMenuPolicy(Qt.CustomContextMenu)
        self.table.customContextMenuRequested.connect(self._context_menu)
        self.table.cellDoubleClicked.connect(self._double_click)
        self.table.itemSelectionChanged.connect(self._selection_changed)
        self.table_stack.addWidget(self.table)

        # Calm Notion Empty State Card
        empty_page = QWidget()
        empty_outer = QVBoxLayout(empty_page)
        empty_outer.setContentsMargins(0, 12, 0, 12)
        empty_outer.addStretch(1)
        empty_card = QFrame(objectName="emptyCard")
        empty_card.setMaximumWidth(440)
        empty_card_layout = QVBoxLayout(empty_card)
        empty_card_layout.setContentsMargins(32, 30, 32, 30)
        empty_card_layout.setSpacing(10)
        empty_card_layout.setAlignment(Qt.AlignCenter)
        self.empty_title = plain_label("暂无下载任务")
        self.empty_title.setObjectName("emptyTitle")
        self.empty_title.setAlignment(Qt.AlignCenter)
        self.empty_subtitle = plain_label("粘贴下载链接或使用浏览器扩展自动接管，多线程分片高速下载。")
        self.empty_subtitle.setObjectName("emptySubtitle")
        self.empty_subtitle.setWordWrap(True)
        self.empty_subtitle.setAlignment(Qt.AlignCenter)
        empty_btn_row = QHBoxLayout()
        empty_btn_row.setSpacing(8)
        empty_btn_row.setAlignment(Qt.AlignCenter)
        self.empty_primary_btn = QPushButton("+ 新建下载", objectName="primaryPill")
        self.empty_primary_btn.setCursor(Qt.PointingHandCursor)
        self.empty_primary_btn.clicked.connect(lambda: self._open_add())
        self.empty_reset_btn = QPushButton("清除筛选")
        self.empty_reset_btn.setCursor(Qt.PointingHandCursor)
        self.empty_reset_btn.clicked.connect(self._clear_filters)
        self.empty_reset_btn.hide()
        empty_btn_row.addWidget(self.empty_primary_btn)
        empty_btn_row.addWidget(self.empty_reset_btn)
        empty_card_layout.addWidget(self.empty_title)
        empty_card_layout.addWidget(self.empty_subtitle)
        empty_card_layout.addSpacing(6)
        empty_card_layout.addLayout(empty_btn_row)
        empty_outer.addWidget(empty_card, 0, Qt.AlignCenter)
        empty_outer.addStretch(2)
        self.table_stack.addWidget(empty_page)
        center_layout.addWidget(self.table_stack, 1)

        # Collapsible Bottom Transfer Inspector
        inspector_bar = QHBoxLayout()
        inspector_bar.setSpacing(8)
        self.detail_toggle = QToolButton()
        self.detail_toggle.setObjectName("headerGhost")
        self.detail_toggle.setText("传输详情")
        self.detail_toggle.setCheckable(True)
        self.detail_toggle.setChecked(True)
        self.detail_toggle.setArrowType(Qt.DownArrow)
        self.detail_toggle.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
        self.detail_toggle.setCursor(Qt.PointingHandCursor)
        inspector_bar.addWidget(self.detail_toggle)
        inspector_bar.addStretch()
        self.open_detail_btn = QPushButton("打开详情窗口", objectName="headerGhost")
        self.open_detail_btn.setCursor(Qt.PointingHandCursor)
        self.open_detail_btn.clicked.connect(self._open_selected_progress)
        self.open_detail_btn.setEnabled(False)
        inspector_bar.addWidget(self.open_detail_btn)
        center_layout.addLayout(inspector_bar)

        self.detail = QFrame(objectName="inspectorCard")
        details = QHBoxLayout(self.detail)
        details.setContentsMargins(16, 12, 16, 12)
        details.setSpacing(18)
        progress_column = QVBoxLayout()
        progress_column.setSpacing(6)
        self.detail_name = plain_label("选择任务以查看分片进度与实时速率")
        self.detail_name.setObjectName("cardTitle")
        self.detail_name.setMaximumHeight(22)
        progress_column.addWidget(self.detail_name)
        self.detail_meta = plain_label("点击表格中的任意任务行可查看详细分片分布")
        self.detail_meta.setObjectName("fieldHint")
        progress_column.addWidget(self.detail_meta)
        self.segments = SegmentProgressWidget()
        progress_column.addWidget(self.segments)
        progress_column.addStretch()
        details.addLayout(progress_column, 5)

        insp_div = QFrame(objectName="headerDivider")
        insp_div.setFixedWidth(1)
        details.addWidget(insp_div)

        self.chart = SpeedChartWidget()
        details.addWidget(self.chart, 6)
        center_layout.addWidget(self.detail)
        self.detail_toggle.toggled.connect(self.detail.setVisible)
        self.detail_toggle.toggled.connect(
            lambda visible: self.detail_toggle.setArrowType(Qt.DownArrow if visible else Qt.RightArrow)
        )

        canvas_layout.addWidget(content, 1)
        self.splitter.addWidget(canvas)
        self.splitter.setStretchFactor(1, 1)

        # ── Right Notion AI Panel ─────────────────────────────────────────────
        self.assistant = AIAssistantPanel(self.engine, self.gpt_service, self.selected_task_id)
        self.assistant.collapse_requested.connect(lambda: self.ai_action.setChecked(False))
        self.ai_action.toggled.connect(self.assistant.setVisible)
        self.splitter.addWidget(self.assistant)
        self.assistant.hide()
        self.splitter.setSizes([232, 1088, 340])

    def _build_status(self):
        status = self.statusBar()
        status.setSizeGripEnabled(False)
        self.speed_status = plain_label()
        self.speed_status.setObjectName("fieldHint")
        status.addWidget(self.speed_status, 1)
        self.bridge_status = QToolButton()
        self.bridge_status.setObjectName("badge")
        self.bridge_status.clicked.connect(self._retry_bridge)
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
        limit_lbl = plain_label("全局限速")
        limit_lbl.setObjectName("fieldHint")
        status.addPermanentWidget(limit_lbl)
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

    def _set_status_filter(self, status_key: str):
        self._status_filter = status_key
        self._refresh()

    def _clear_filters(self):
        self.search.clear()
        self._status_filter = "all"
        if "all" in self._filter_buttons:
            self._filter_buttons["all"].setChecked(True)
        if "all" in self._tree_items:
            self.tree.setCurrentItem(self._tree_items["all"][0])
        self._refresh()

    def _open_selected_progress(self):
        task_id = self.selected_task_id()
        if task_id:
            self._show_progress(task_id)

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
                item.setData(0, _COUNT_ROLE, 0)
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

    @staticmethod
    def _matches_status_filter(task, status_key):
        if status_key == "all":
            return True
        if status_key == "active":
            return task.status in ACTIVE_STATUSES or task.status in ("queued", "scheduled")
        if status_key == "paused":
            return task.status == "paused"
        if status_key == "completed":
            return task.status == "completed"
        if status_key == "error":
            return task.status == "error"
        return True

    @staticmethod
    def _set_badge_state(widget, state: str):
        if widget.property("state") != state:
            widget.setProperty("state", state)
            style = widget.style()
            style.unpolish(widget)
            style.polish(widget)

    def _refresh(self):
        if self._quitting:
            return
        tasks = self.engine.get_all_tasks()
        current = self.tree.currentItem()
        category = current.data(0, Qt.UserRole) if current else "all"
        category_label = self._tree_items.get(category, (None, "全部任务"))[1]
        self.view_title.setText(category_label)
        self.breadcrumb.setText(f"NovaIDM  /  {category_label}")

        search = self.search.text().strip().casefold()
        visible = [
            task for task in tasks
            if self._in_filter(task, category)
            and self._matches_status_filter(task, self._status_filter)
            and (not search or search in task.filename.casefold() or search in task.url.casefold())
        ]
        for key, (item, _label) in self._tree_items.items():
            count = sum(self._in_filter(task, key) for task in tasks)
            if item.data(0, _COUNT_ROLE) != count:
                item.setData(0, _COUNT_ROLE, count)
        self._refresh_table(visible)

        # Switch smoothly between table and calm Notion empty state
        has_filters = bool(search or self._status_filter != "all" or category != "all")
        if visible:
            self.table_stack.setCurrentIndex(0)
        else:
            if tasks and has_filters:
                self.empty_title.setText("没有匹配的任务")
                self.empty_subtitle.setText("尝试切换状态筛选条件或清空搜索关键词。")
                self.empty_reset_btn.show()
            else:
                self.empty_title.setText("暂无下载任务")
                self.empty_subtitle.setText("粘贴下载链接或使用浏览器扩展自动接管，多线程分片高速下载。")
                self.empty_reset_btn.hide()
            self.table_stack.setCurrentIndex(1)
        self.visible_count_label.setText(f"{len(visible)} 项任务")

        active = 0
        completed = 0
        speed = 0.0
        for task in tasks:
            if task.status == "completed":
                completed += 1
            if task.status in ACTIVE_STATUSES:
                active += 1
                speed += task.speed
                self._histories.setdefault(task.id, deque(maxlen=60)).append(task.speed)
            elif task.id in self._histories and self._histories[task.id][-1] != 0:
                self._histories[task.id].append(0)
        self._refresh_detail()

        self.metric_active.setText(f"传输中 {active}")
        self.metric_speed.setText(format_speed(speed))
        self.metric_completed.setText(f"已完成 {completed}")
        self.speed_status.setText(f"总速度 {format_speed(speed)}  ·  活动任务 {active}  ·  全部 {len(tasks)}")

        self._refresh_bridge_status()

        gpt_ok = self.gpt_service.is_configured()
        self.gpt_status.setText(f"✦ {self.config_manager.config.gpt.model}" if gpt_ok else "GPT 未配置")
        self._set_badge_state(self.gpt_status, "ai" if gpt_ok else "")

        self._sync_limit()
        if self._browser_queue and QApplication.activeModalWidget() is None:
            QTimer.singleShot(0, self._next_browser_download)

    def _refresh_bridge_status(self):
        bridge = self.bridge
        if bridge is not None and bridge.is_running:
            text, tooltip, state = "● 浏览器桥接在线", "浏览器桥接在线", "online"
        elif bridge is not None and bridge.is_starting:
            text, tooltip, state = "◌ 正在启动浏览器桥接", "正在启动浏览器桥接", ""
        else:
            text, tooltip, state = "○ 浏览器桥接离线", "浏览器桥接不可用", "offline"
            if bridge is not None:
                tooltip = "\n".join(filter(None, (bridge.last_error, "点击重试")))
        self.bridge_status.setText(text)
        self.bridge_status.setToolTip(tooltip)
        self.bridge_status.setEnabled(bridge is not None and state == "offline")
        self._set_badge_state(self.bridge_status, state)

    def _retry_bridge(self):
        if self.bridge is not None and not self.bridge.is_running:
            self.bridge.start()
            self._refresh_bridge_status()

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
                if column == 0:
                    cell.setData(_CATEGORY_ROLE, task.category)
                    cell.setToolTip(f"{task.filename}\n{task.url}")
                elif column == 1:
                    cell.setData(_CATEGORY_ROLE, task.category)
                elif column == 3:
                    cell.setData(_STATUS_ROLE, task.status)
                    cell.setToolTip(task.error_message or scheduled or status)
                elif column == 4:
                    if cell.data(Qt.UserRole) != task.progress:
                        cell.setData(Qt.UserRole, task.progress)
                        cell.setData(Qt.AccessibleTextRole, f"{task.progress:.1f}%")
                    cell.setData(_STATUS_ROLE, task.status)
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
        self.open_detail_btn.setEnabled(bool(self.selected_task_id()))

    def _refresh_detail(self):
        task_id = self.selected_task_id()
        task = self.engine.get_task(task_id) if task_id else None
        if task_id != self._detail_id or task:
            text = task.filename if task else "选择任务以查看分片进度与实时速率"
            metrics = self.detail_name.fontMetrics()
            self.detail_name.setText(metrics.elidedText(text, Qt.ElideMiddle, max(160, self.segments.width())))
            self.detail_name.setToolTip(text if task else "")
            if task:
                status_text = STATUS_LABELS.get(task.status, task.status)
                range_text = "支持断点续传" if task.supports_range else "单流传输"
                self.detail_meta.setText(
                    f"{status_text}  ·  {size_label(task.total_size)}  ·  {task.threads} 线程  ·  {range_text}"
                )
            else:
                self.detail_meta.setText("点击表格中的任意任务行可查看详细分片分布")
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
        if sizes[2] < 310:
            width = max(320, min(400, self.width() // 3))
            self.splitter.setSizes([sizes[0], max(420, self.width() - sizes[0] - width), width])
        self.assistant.input.setFocus(Qt.OtherFocusReason)

    def _apply_theme(self):
        theme = self.config_manager.config.theme
        set_active_theme(theme)
        dark = is_dark_theme()
        pal_tokens = active_palette()
        palette = QPalette()
        for role, key in (
            (QPalette.Window, "canvas"),
            (QPalette.WindowText, "ink"),
            (QPalette.Base, "surface"),
            (QPalette.AlternateBase, "canvas_soft"),
            (QPalette.Text, "ink"),
            (QPalette.Button, "surface"),
            (QPalette.ButtonText, "ink_secondary"),
            (QPalette.Highlight, "selection"),
            (QPalette.HighlightedText, "ink"),
            (QPalette.PlaceholderText, "ink_faint"),
        ):
            palette.setColor(role, QColor(pal_tokens[key]))
        QApplication.setPalette(palette)
        QApplication.instance().setStyleSheet(get_stylesheet(theme))
        self.brand_icon.setPixmap(_brand_monogram(dark))
        self.theme_action.setText("☀" if dark else "☾")
        self.theme_action.setToolTip("切换为浅色（Notion 暖白）" if dark else "切换为深色（Notion 炭黑）")
        self.assistant.refresh_theme()
        self.tree.viewport().update()
        self.table.viewport().update()
        self.segments.update()
        self.chart.update()

    def _toggle_theme(self):
        config = self.config_manager.config
        previous = config.theme
        config.theme = "light" if str(previous or "").strip().lower() == "dark" else "dark"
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
        add("✦ AI 智能重命名", lambda: self._rename_task(task_id), gpt and not active and task.status != "queued")
        add("✦ AI 总结文件内容", lambda: self._summarize(task_id), complete and gpt)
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
