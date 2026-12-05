"""Transfer visualizations and shared Qt helpers."""

from __future__ import annotations

from collections import deque
from collections.abc import Mapping
from urllib.parse import urlsplit

from PyQt5.QtCore import QObject, QPointF, QRectF, Qt, QTimer, pyqtSignal, pyqtSlot
from PyQt5.QtGui import QColor, QLinearGradient, QPainter, QPainterPath, QPen
from PyQt5.QtWidgets import (
    QCheckBox, QDialog, QFormLayout, QHBoxLayout, QHeaderView, QLabel,
    QMessageBox, QPushButton, QSpinBox, QTableWidget, QTableWidgetItem,
    QVBoxLayout, QWidget,
)

if __package__ == "ui":
    from core.categories import format_bytes, format_eta, format_speed
else:
    from ..core.categories import format_bytes, format_eta, format_speed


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
    """Draw byte ranges in place, with each segment's downloaded prefix filled."""

    _COLORS = ("#5366d6", "#108293", "#8559c1", "#4274b1", "#278269", "#a05287")

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumHeight(24)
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
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        bar = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        outline = QPainterPath()
        outline.addRoundedRect(bar, 6, 6)
        painter.fillPath(outline, QColor("#25334b"))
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
                color.setAlpha(75)
                painter.fillRect(QRectF(x, bar.top(), width, bar.height()), color)
                color.setAlpha(255)
                filled = bar.width() * min(max(0, count), end - start) / self._total
                painter.fillRect(QRectF(x, bar.top(), filled, bar.height()), color)
                if start:
                    painter.setPen(QPen(QColor(229, 235, 255, 110), 1))
                    painter.drawLine(QPointF(x, bar.top()), QPointF(x, bar.bottom()))
        else:
            filled = bar.width() * self._progress / 100
            painter.fillRect(QRectF(bar.left(), bar.top(), filled, bar.height()), QColor("#5366d6"))
        caption = f"{self._progress:.1f}%" if self._total or self._progress else "大小未知"
        painter.setPen(QColor("#172033"))
        painter.drawText(bar.translated(0, 1), Qt.AlignCenter, caption)
        painter.setPen(QColor("#ffffff"))
        painter.drawText(bar, Qt.AlignCenter, caption)


class SpeedChartWidget(QWidget):
    """Compact rolling transfer rate chart."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._samples = deque(maxlen=60)
        self.setMinimumHeight(76)
        self.setAccessibleName("下载速度图")

    def add_sample(self, speed):
        self._samples.append(max(0, float(speed)))
        self.update()

    def set_samples(self, samples):
        self._samples.clear()
        self._samples.extend(max(0, float(speed)) for speed in samples)
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        chart = QRectF(self.rect()).adjusted(7, 26, -7, -6)
        peak = max(self._samples, default=0)
        current = self._samples[-1] if self._samples else 0
        painter.setPen(self.palette().windowText().color())
        painter.drawText(7, 17, f"当前 {format_speed(current)}    峰值 {format_speed(peak)}")
        grid = QColor("#8193b0")
        grid.setAlpha(80)
        painter.setPen(QPen(grid, 1, Qt.DotLine))
        for index in range(4):
            y = chart.top() + chart.height() * index / 3
            painter.drawLine(QPointF(chart.left(), y), QPointF(chart.right(), y))
        if not self._samples:
            return
        scale = max(peak, 1) * 1.08
        points = [
            QPointF(chart.left() + chart.width() * (60 - len(self._samples) + index) / 59,
                    chart.bottom() - chart.height() * rate / scale)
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
        gradient.setColorAt(0, QColor(104, 119, 241, 155))
        gradient.setColorAt(1, QColor(104, 119, 241, 8))
        painter.fillPath(area, gradient)
        painter.setPen(QPen(QColor("#7383ee"), 2))
        painter.drawPath(line)
        painter.drawEllipse(points[-1], 2, 2)


class DownloadProgressDialog(QDialog):
    """Live transfer details for one engine task."""

    def __init__(self, engine, task_id: str, parent=None):
        super().__init__(parent)
        self.engine = engine
        self.task_id = task_id
        self.resize(690, 560)
        self.setWindowTitle("下载详情")
        layout = QVBoxLayout(self)
        form = QFormLayout()
        layout.addLayout(form)
        self.fields = {}
        for key, label in (
            ("url", "链接"), ("status", "状态"), ("size", "文件大小"),
            ("downloaded", "已下载"), ("speed", "传输速度"), ("eta", "剩余时间"),
            ("range", "断点续传"),
        ):
            value = plain_label()
            value.setTextInteractionFlags(Qt.TextSelectableByMouse)
            if key in ("url", "status"):
                value.setWordWrap(True)
            form.addRow(label, value)
            self.fields[key] = value
        self.fields["range"].setObjectName("badge")

        self.progress = SegmentProgressWidget()
        layout.addWidget(self.progress)
        self.segments = QTableWidget(0, 4)
        self.segments.setHorizontalHeaderLabels(("分片", "字节范围 / 序号", "已下载", "状态"))
        self.segments.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.segments.verticalHeader().hide()
        self.segments.setEditTriggers(QTableWidget.NoEditTriggers)
        self.segments.setAlternatingRowColors(True)
        layout.addWidget(self.segments, 1)
        self.chart = SpeedChartWidget()
        layout.addWidget(self.chart)

        controls = QHBoxLayout()
        layout.addLayout(controls)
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
        self.toggle = QPushButton("暂停")
        self.toggle.clicked.connect(self._toggle)
        self.cancel_task = QPushButton("取消下载")
        self.cancel_task.clicked.connect(self._cancel)
        close = QPushButton("关闭")
        close.clicked.connect(self.close)
        for button in (self.toggle, self.cancel_task, close):
            controls.addWidget(button)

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
        detail = STATUS_LABELS.get(task.status, task.status)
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

