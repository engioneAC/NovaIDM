"""Transfer visualizations and shared Qt helpers styled with Notion's design language."""

from __future__ import annotations

from collections import deque
from collections.abc import Mapping
from urllib.parse import urlsplit

from PyQt5.QtCore import QObject, QPointF, QRectF, Qt, QTimer, pyqtSignal, pyqtSlot
from PyQt5.QtGui import QColor, QFont, QLinearGradient, QPainter, QPainterPath, QPen
from PyQt5.QtWidgets import (
    QCheckBox, QDialog, QFrame, QGridLayout, QHBoxLayout, QHeaderView, QLabel,
    QMessageBox, QPushButton, QSpinBox, QTableWidget, QTableWidgetItem,
    QVBoxLayout, QWidget,
)

if __package__ == "ui":
    from core.categories import format_bytes, format_eta, format_speed
else:
    from ..core.categories import format_bytes, format_eta, format_speed

from .theme import active_palette, get_status_sticker, is_dark_theme


STATUS_LABELS = {
    "queued": "排队中", "probing": "正在探测", "downloading": "正在下载",
    "merging": "正在合并", "paused": "已暂停", "completed": "已完成",
    "error": "失败", "scheduled": "已计划",
}
ACTIVE_STATUSES = frozenset(("probing", "downloading", "merging"))


def is_http_url(value: str) -> bool:
    if not value or any(char.isspace() for char in value):
        return False
    try:
        parsed = urlsplit(value)
        return parsed.scheme in ("http", "https") and bool(parsed.hostname)
    except ValueError:
        return False


def plain_label(text="", parent=None):
    label = QLabel(text, parent)
    label.setTextFormat(Qt.PlainText)
    return label


def size_label(size: int) -> str:
    return format_bytes(size) if size > 0 else "未知"


def confirm_download_removal(parent, delete_file: bool) -> bool:
    body = (
        "删除选中的任务及其本地文件？此操作无法撤销。"
        if delete_file else "移除选中的任务？已完成的文件会保留，未完成的临时数据将删除。"
    )
    return QMessageBox.question(
        parent, "删除下载", body, QMessageBox.Yes | QMessageBox.No, QMessageBox.No
    ) == QMessageBox.Yes


def update_table_cell(table, row, column, value):
    item = table.item(row, column)
    if item is None:
        item = QTableWidgetItem()
        table.setItem(row, column, item)
    if item.text() != value:
        item.setText(value)
    return item


class AsyncJobs(QObject):
    """Run jobs on the engine loop and deliver their outcomes to Qt."""

    _ready = pyqtSignal(object)

    def __init__(self, engine, parent):
        super().__init__(parent)
        self._engine = engine
        self._callbacks = {}
        self._ready.connect(self._deliver, Qt.QueuedConnection)

    def submit(self, coroutine, success, failure):
        try:
            future = self._engine.submit_coro(coroutine)
        except Exception as exc:
            coroutine.close()
            failure(str(exc))
            return None
        self._callbacks[future] = (success, failure)
        future.add_done_callback(self._notify)
        return future

    def _notify(self, future):
        try:
            self._ready.emit(future)
        except RuntimeError:
            pass  # The owning widget was destroyed before the job finished.

    @pyqtSlot(object)
    def _deliver(self, future):
        callbacks = self._callbacks.pop(future, None)
        if callbacks is None or future.cancelled():
            return
        success, failure = callbacks
        try:
            result = future.result()
        except Exception as exc:
            failure(str(exc))
        else:
            success(result)

    def cancel(self, future):
        if future is not None:
            self._callbacks.pop(future, None)
            future.cancel()

    def cancel_all(self):
        for future in tuple(self._callbacks):
            self.cancel(future)


class SegmentProgressWidget(QWidget):
    """Draw byte ranges in place with Notion blue & decorative sticker segment accents."""

    _COLORS = ("#0075de", "#2a9d99", "#62aef0", "#1aae39", "#dd5b00", "#9a6dd7")

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumHeight(28)
        self.setAccessibleName("分片进度")
        self.set_progress()

    def set_progress(self, total_size=0, downloaded_size=0, segments=(), progress=None):
        self._total = max(0, total_size)
        self._downloaded = max(0, downloaded_size)
        self._segments = tuple(segments)
        computed = self._downloaded * 100 / self._total if self._total else 0
        self._progress = max(0, min(100, computed if progress is None else progress))
        self.setToolTip(f"{format_bytes(self._downloaded)} / {size_label(self._total)}")
        self.update()

    def set_task(self, task):
        if task is None:
            self.set_progress()
        elif isinstance(task, Mapping):
            self.set_progress(
                task["total_size"], task["downloaded_size"], task["segments"], task["progress"]
            )
        else:
            self.set_progress(task.total_size, task.downloaded_size, task.segments, task.progress)

    def paintEvent(self, event):
        dark = is_dark_theme()
        pal = active_palette()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        bar = QRectF(self.rect()).adjusted(0.5, 2.5, -0.5, -2.5)
        outline = QPainterPath()
        outline.addRoundedRect(bar, 6, 6)
        painter.fillPath(outline, QColor(pal["track"]))

        painter.save()
        painter.setClipPath(outline)
        if self._total and self._segments:
            for segment in self._segments:
                if isinstance(segment, Mapping):
                    index, start, end, count = (
                        segment[key] for key in ("index", "start", "end", "downloaded")
                    )
                else:
                    index, start, end, count = (
                        segment.index, segment.start, segment.end, segment.downloaded
                    )
                end = min(self._total, end + 1 if end >= 0 else self._total)
                if not 0 <= start < end:
                    continue
                x = bar.left() + bar.width() * start / self._total
                width = bar.width() * (end - start) / self._total
                color = QColor(self._COLORS[index % len(self._COLORS)])
                color.setAlpha(38 if not dark else 52)
                painter.fillRect(QRectF(x, bar.top(), width, bar.height()), color)
                color.setAlpha(235)
                filled = bar.width() * min(max(0, count), end - start) / self._total
                painter.fillRect(QRectF(x, bar.top(), filled, bar.height()), color)
                if start:
                    sep = QColor("#ffffff" if not dark else "#191919")
                    sep.setAlpha(155)
                    painter.setPen(QPen(sep, 1))
                    painter.drawLine(QPointF(x, bar.top()), QPointF(x, bar.bottom()))
        else:
            filled = bar.width() * self._progress / 100
            fill_color = QColor(pal["success"] if self._progress >= 100 else pal["primary"])
            painter.fillRect(QRectF(bar.left(), bar.top(), filled, bar.height()), fill_color)
        painter.restore()

        painter.setPen(QPen(QColor(pal["hairline"]), 1))
        painter.drawPath(outline)

        caption = f"{self._progress:.1f}%" if self._total or self._progress else "等待任务"
        font = painter.font()
        font.setPointSizeF(8.5)
        font.setWeight(QFont.DemiBold)
        painter.setFont(font)
        text_w = painter.fontMetrics().horizontalAdvance(caption) + 14
        pill_h = min(bar.height() - 4, 18)
        pill_rect = QRectF(
            bar.center().x() - text_w / 2,
            bar.center().y() - pill_h / 2,
            text_w,
            pill_h,
        )
        pill_bg = QColor("#ffffff" if not dark else "#202020")
        pill_bg.setAlpha(224)
        painter.setPen(Qt.NoPen)
        painter.setBrush(pill_bg)
        painter.drawRoundedRect(pill_rect, pill_h / 2, pill_h / 2)
        painter.setPen(QColor(pal["ink"]))
        painter.drawText(pill_rect, Qt.AlignCenter, caption)


class SpeedChartWidget(QWidget):
    """Compact rolling transfer rate chart in Notion's calm daylight/dark style."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._samples = deque(maxlen=60)
        self.setMinimumHeight(82)
        self.setAccessibleName("下载速度图")

    def add_sample(self, speed):
        self._samples.append(max(0, float(speed)))
        self.update()

    def set_samples(self, samples):
        self._samples.clear()
        self._samples.extend(max(0, float(speed)) for speed in samples)
        self.update()

    def paintEvent(self, event):
        dark = is_dark_theme()
        pal = active_palette()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        chart = QRectF(self.rect()).adjusted(6, 26, -6, -6)
        peak = max(self._samples, default=0)
        current = self._samples[-1] if self._samples else 0

        # Clean header metrics
        header_rect = QRectF(6, 2, self.width() - 12, 20)
        font = painter.font()
        font.setPointSizeF(8.5)
        font.setWeight(QFont.DemiBold)
        painter.setFont(font)
        painter.setPen(QColor(pal["ink"]))
        painter.drawText(header_rect, Qt.AlignLeft | Qt.AlignVCenter, f"实时速度  {format_speed(current)}")

        font.setWeight(QFont.Normal)
        painter.setFont(font)
        painter.setPen(QColor(pal["ink_muted"]))
        painter.drawText(header_rect, Qt.AlignRight | Qt.AlignVCenter, f"峰值 {format_speed(peak)}")

        # Subtle hairline grid
        grid_color = QColor(pal["chart_grid"])
        painter.setPen(QPen(grid_color, 1, Qt.DotLine))
        for index in range(4):
            y = chart.top() + chart.height() * index / 3
            painter.drawLine(QPointF(chart.left(), y), QPointF(chart.right(), y))

        if not self._samples:
            painter.setPen(QColor(pal["ink_faint"]))
            painter.drawText(chart, Qt.AlignCenter, "暂无实时传输采样")
            return

        scale = max(peak, 1) * 1.12
        points = [
            QPointF(
                chart.left() + chart.width() * (60 - len(self._samples) + index) / 59,
                chart.bottom() - chart.height() * rate / scale,
            )
            for index, rate in enumerate(self._samples)
        ]
        line = QPainterPath(points[0])
        for point in points[1:]:
            line.lineTo(point)
        area = QPainterPath(line)
        area.lineTo(points[-1].x(), chart.bottom())
        area.lineTo(points[0].x(), chart.bottom())
        area.closeSubpath()

        gradient = QLinearGradient(chart.topLeft(), chart.bottomLeft())
        gradient.setColorAt(0, QColor(*pal["chart_fill_top"]))
        gradient.setColorAt(1, QColor(*pal["chart_fill_bottom"]))
        painter.fillPath(area, gradient)
        painter.setPen(QPen(QColor(pal["chart_line"]), 2, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        painter.drawPath(line)

        # Crisp endpoint indicator
        painter.setPen(Qt.NoPen)
        halo = QColor(pal["chart_line"])
        halo.setAlpha(45)
        painter.setBrush(halo)
        painter.drawEllipse(points[-1], 5, 5)
        painter.setBrush(QColor(pal["chart_line"]))
        painter.drawEllipse(points[-1], 2.5, 2.5)


class DownloadProgressDialog(QDialog):
    """Live transfer details modal styled in Notion's clean card & property layout."""

    def __init__(self, engine, task_id: str, parent=None):
        super().__init__(parent)
        self.engine = engine
        self.task_id = task_id
        self.resize(740, 660)
        self.setWindowTitle("下载详情")
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # Header
        header = QFrame(objectName="dialogHeader")
        header_layout = QVBoxLayout(header)
        header_layout.setContentsMargins(24, 18, 24, 14)
        header_layout.setSpacing(6)
        title_row = QHBoxLayout()
        title_row.setSpacing(10)
        self.title_label = plain_label("下载详情")
        self.title_label.setObjectName("pageTitle")
        self.title_label.setWordWrap(True)
        title_row.addWidget(self.title_label, 1)
        self.status_pill = plain_label()
        self.status_pill.setObjectName("badge")
        title_row.addWidget(self.status_pill, 0, Qt.AlignTop)
        header_layout.addLayout(title_row)
        self.fields = {}
        url_label = plain_label()
        url_label.setObjectName("pageSubtitle")
        url_label.setWordWrap(True)
        url_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        header_layout.addWidget(url_label)
        self.fields["url"] = url_label
        root.addWidget(header)

        # Content body
        body = QWidget()
        body_layout = QVBoxLayout(body)
        body_layout.setContentsMargins(24, 16, 24, 16)
        body_layout.setSpacing(14)

        # Properties card (2-column Notion property grid)
        prop_card = QFrame(objectName="settingsCard")
        prop_grid = QGridLayout(prop_card)
        prop_grid.setContentsMargins(16, 14, 16, 14)
        prop_grid.setHorizontalSpacing(18)
        prop_grid.setVerticalSpacing(8)
        for index, (key, caption) in enumerate((
            ("status", "状态"), ("size", "文件大小"),
            ("downloaded", "已下载"), ("speed", "传输速度"),
            ("eta", "剩余时间"), ("range", "断点续传"),
        )):
            row_i, col_i = divmod(index, 2)
            lbl = plain_label(caption)
            lbl.setObjectName("fieldHint")
            val = plain_label()
            val.setTextInteractionFlags(Qt.TextSelectableByMouse)
            if key == "status":
                val.setWordWrap(True)
            prop_grid.addWidget(lbl, row_i, col_i * 2)
            prop_grid.addWidget(val, row_i, col_i * 2 + 1, Qt.AlignLeft if key == "range" else Qt.Alignment())
            self.fields[key] = val
        prop_grid.setColumnStretch(1, 1)
        prop_grid.setColumnStretch(3, 1)
        self.fields["range"].setObjectName("badge")
        body_layout.addWidget(prop_card)

        # Segment progress + table card
        seg_card = QFrame(objectName="settingsCard")
        seg_layout = QVBoxLayout(seg_card)
        seg_layout.setContentsMargins(16, 14, 16, 14)
        seg_layout.setSpacing(10)
        seg_heading = plain_label("多线程分片进度")
        seg_heading.setObjectName("cardTitle")
        seg_layout.addWidget(seg_heading)
        self.progress = SegmentProgressWidget()
        seg_layout.addWidget(self.progress)
        self.segments = QTableWidget(0, 4)
        self.segments.setHorizontalHeaderLabels(("分片", "字节范围 / 序号", "已下载", "状态"))
        self.segments.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.segments.verticalHeader().hide()
        self.segments.verticalHeader().setDefaultSectionSize(30)
        self.segments.setEditTriggers(QTableWidget.NoEditTriggers)
        self.segments.setShowGrid(False)
        seg_layout.addWidget(self.segments, 1)
        body_layout.addWidget(seg_card, 1)

        # Speed chart card
        chart_card = QFrame(objectName="settingsCard")
        chart_layout = QVBoxLayout(chart_card)
        chart_layout.setContentsMargins(16, 12, 16, 12)
        self.chart = SpeedChartWidget()
        chart_layout.addWidget(self.chart)
        body_layout.addWidget(chart_card)
        root.addWidget(body, 1)

        # Warm paper footer
        footer = QFrame(objectName="dialogFooter")
        controls = QHBoxLayout(footer)
        controls.setContentsMargins(24, 12, 24, 12)
        controls.setSpacing(10)
        self.limit_enabled = QCheckBox("任务限速")
        self.limit = QSpinBox()
        self.limit.setRange(1, 1_000_000)
        self.limit.setSuffix(" KB/s")
        task = engine.get_task(task_id)
        rate = task.speed_limit_kbps if task else 0
        self.limit.setValue(rate or 512)
        self.limit_enabled.setChecked(rate > 0)
        self.limit.setEnabled(rate > 0)
        self.limit_enabled.toggled.connect(self._update_limit)
        self.limit.valueChanged.connect(self._update_limit)
        controls.addWidget(self.limit_enabled)
        controls.addWidget(self.limit)
        controls.addStretch()
        self.toggle = QPushButton("暂停", objectName="primary")
        self.toggle.clicked.connect(self._toggle)
        self.cancel_task = QPushButton("取消下载", objectName="danger")
        self.cancel_task.clicked.connect(self._cancel)
        close = QPushButton("关闭")
        close.clicked.connect(self.close)
        for button in (self.cancel_task, close, self.toggle):
            controls.addWidget(button)
        root.addWidget(footer)

        self._timer = QTimer(self)
        self._timer.setInterval(600)
        self._timer.timeout.connect(self.refresh)
        self.finished.connect(self._timer.stop)
        self.refresh()
        self._timer.start()

    def refresh(self):
        task = self.engine.get_task(self.task_id)
        if task is None:
            self.close()
            return
        self.setWindowTitle(f"{task.filename} · 下载详情")
        self.title_label.setText(task.filename)
        status_label = STATUS_LABELS.get(task.status, task.status)
        self.status_pill.setText(status_label)
        dark = is_dark_theme()
        _, bg, fg = get_status_sticker(task.status, dark)
        self.status_pill.setStyleSheet(
            f"background: {bg}; color: {fg}; border: 0; border-radius: 10px; padding: 3px 10px; font-weight: 600;"
        )
        detail = status_label
        if task.error_message:
            detail += f" · {task.error_message}"
        values = {
            "url": task.url, "status": detail, "size": size_label(task.total_size),
            "downloaded": format_bytes(task.downloaded_size), "speed": format_speed(task.speed),
            "eta": format_eta(task.eta_seconds), "range": "支持" if task.supports_range else "未确认或不支持",
        }
        for key, value in values.items():
            if self.fields[key].text() != value:
                self.fields[key].setText(value)
        segments = tuple(task.segments)
        self.progress.set_task(task)
        self.segments.setRowCount(len(segments))
        labels = dict(pending="等待", active="传输中", done="完成", error="失败")
        for row, segment in enumerate(segments):
            byte_range = f"{segment.start:,} – {segment.end:,}" if segment.end >= 0 else f"{segment.start:,} – 未知"
            status = labels.get(segment.status, segment.status)
            if segment.done:
                status = "完成"
            elif task.status == "paused":
                status = "已暂停"
            for column, value in enumerate((
                str(segment.index + 1), byte_range, format_bytes(segment.downloaded), status
            )):
                update_table_cell(self.segments, row, column, value)
        self.chart.add_sample(task.speed)
        self.toggle.setText("暂停" if self._is_running(task) else "继续")
        self.toggle.setEnabled(task.status != "completed")
        self.cancel_task.setEnabled(task.status != "completed")
        self.limit_enabled.setEnabled(task.status != "completed")
        self.limit.setEnabled(task.status != "completed" and self.limit_enabled.isChecked())

    @staticmethod
    def _is_running(task):
        return task.status in ACTIVE_STATUSES or task.status in ("queued", "scheduled")

    def _toggle(self):
        task = self.engine.get_task(self.task_id)
        if task is not None:
            operation = self.engine.pause_task if self._is_running(task) else self.engine.start_task
            operation(task.id)
            self.refresh()

    def _update_limit(self):
        enabled = self.limit_enabled.isChecked()
        self.limit.setEnabled(enabled)
        self.engine.set_task_speed_limit(self.task_id, self.limit.value() if enabled else 0)

    def _cancel(self):
        if confirm_download_removal(self, False):
            self.engine.delete_task(self.task_id)
            self.close()
