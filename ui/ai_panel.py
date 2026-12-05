"""Streaming GPT assistant panel."""

from __future__ import annotations

from html import escape

from PyQt5.QtCore import Qt, QTimer, pyqtSignal, pyqtSlot
from PyQt5.QtWidgets import (
    QApplication, QGridLayout, QHBoxLayout, QPlainTextEdit, QPushButton,
    QTextBrowser, QVBoxLayout, QWidget,
)

from .widgets import AsyncJobs, plain_label


class _ChatInput(QPlainTextEdit):
    send_requested = pyqtSignal()

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key_Return, Qt.Key_Enter) and not event.modifiers() & Qt.ShiftModifier:
            self.send_requested.emit()
            event.accept()
            return
        super().keyPressEvent(event)


class AIAssistantPanel(QWidget):
    collapse_requested = pyqtSignal()
    _chunk = pyqtSignal(int, str)

    def __init__(self, engine, gpt_service, selected_task_id=None, parent=None):
        super().__init__(parent)
        self.engine = engine
        self.gpt_service = gpt_service
        self.selected_task_id = selected_task_id or (lambda: "")
        self.jobs = AsyncJobs(engine, self)
        self._messages = [
            {"role": entry["role"], "content": entry["content"]}
            for entry in engine.db.get_ai_messages(limit=60)
        ]
        self._request_id = 0
        self._busy = False
        self._stream = []
        self.setMinimumWidth(300)
        layout = QVBoxLayout(self)

        heading = QHBoxLayout()
        title = plain_label("AI 助手")
        title.setObjectName("sectionTitle")
        heading.addWidget(title)
        heading.addStretch()
        collapse = QPushButton("收起")
        collapse.clicked.connect(lambda: self.collapse_requested.emit())
        heading.addWidget(collapse)
        layout.addLayout(heading)

        self.transcript = QTextBrowser()
        self.transcript.setOpenLinks(False)
        layout.addWidget(self.transcript, 1)
        chips = QGridLayout()
        for index, (label, slot) in enumerate((
            ("📋 分析剪贴板链接", self._audit_clipboard),
            ("⏸ 暂停全部任务", lambda: self._bulk(False)),
            ("▶ 恢复全部任务", lambda: self._bulk(True)),
            ("📄 总结选中文件", lambda: self.summarize_task(self.selected_task_id())),
            ("📊 诊断下载列表", lambda: self._send("诊断当前下载列表，并说明失败或缓慢任务的可能原因。")),
        )):
            button = QPushButton(label)
            button.clicked.connect(slot)
            chips.addWidget(button, index // 2, index % 2)
        layout.addLayout(chips)

        self.input = _ChatInput()
        self.input.setPlaceholderText("输入消息 · Enter 发送，Shift+Enter 换行")
        self.input.setMaximumHeight(105)
        self.input.send_requested.connect(self._send_input)
        layout.addWidget(self.input)

        controls = QHBoxLayout()
        self.status = plain_label()
        self.status.setWordWrap(True)
        controls.addWidget(self.status, 1)
        self.clear = QPushButton("清空")
        self.clear.clicked.connect(self._clear_history)
        self.send = QPushButton("发送", objectName="primary")
        self.send.clicked.connect(self._send_input)
        controls.addWidget(self.clear)
        controls.addWidget(self.send)
        layout.addLayout(controls)

        self._chunk.connect(self._append_chunk, Qt.QueuedConnection)
        self._render_timer = QTimer(self)
        self._render_timer.setSingleShot(True)
        self._render_timer.setInterval(45)
        self._render_timer.timeout.connect(self._render)
        self._render()

    def _render(self):
        palette = self.palette()
        text = palette.windowText().color().name()
        background = palette.alternateBase().color().name()
        dark = palette.window().color().lightness() < 128
        assistant_bg, user_bg = ("#25334b", "#34436e") if dark else ("#edf1fa", "#e0e8ff")
        action_bg = "#244239" if dark else "#e3f3ea"
        colors = {"user": user_bg, "assistant": assistant_bg, "action": action_bg}
        names = {"user": "你", "assistant": "NovaIDM 助手", "action": "任务操作"}
        messages = self._messages[-60:]
        if self._busy:
            messages = messages + [{"role": "assistant", "content": "".join(self._stream) or "正在处理…"}]
        cards = []
        for message in messages:
            role = message["role"]
            content = escape(message["content"]).replace("\n", "<br>")
            cards.append(
                f'<table width="100%" cellspacing="0" cellpadding="8" bgcolor="{colors.get(role, background)}">'
                f'<tr><td style="color:{text}"><b>{names.get(role, "NovaIDM")}</b><br>{content}</td></tr>'
                f'</table><p style="margin:2px">&nbsp;</p>'
            )
        self.transcript.setHtml("".join(cards))
        scrollbar = self.transcript.verticalScrollBar()
        scrollbar.setValue(scrollbar.maximum())

    def refresh_theme(self):
        self._render()

    def _remember(self, role, content):
        self._messages.append({"role": role, "content": content})
        self._messages = self._messages[-60:]
        try:
            self.engine.db.add_ai_message(role, content)
        except Exception as exc:
            self.status.setText(f"无法保存对话：{exc}")

    def _begin(self, prompt, needs_gpt=True):
        if self._busy:
            self.status.setText("请等待当前操作完成")
            return False
        if needs_gpt and not self.gpt_service.is_configured():
            self.status.setText("请先在设置中配置 GPT 模型")
            return False
        self._busy = True
        self._request_id += 1
        self._stream.clear()
        self.status.clear()
        self.send.setEnabled(False)
        self.clear.setEnabled(False)
        self._remember("user", prompt)
        self._render()
        return True

    def _finish(self, reply, actions=()):
        self._busy = False
        self._stream.clear()
        self.send.setEnabled(True)
        self.clear.setEnabled(True)
        if reply:
            self._remember("assistant", reply)
        for action in actions:
            self._remember("action", self._action_card(action))
        self._render()

    @staticmethod
    def _action_card(action):
        if not isinstance(action, dict):
            return str(action)
        name = action.get("name") or action.get("tool") or "任务操作"
        result = action.get("result") or {}
        if not isinstance(result, dict):
            return f"{name} → {result}"
        if result.get("ok") is False:
            return f"{name} → {result.get('error') or '操作失败'}"
        message = result.get("message")
        if not message and "count" in result:
            verb = {"pause_task": "暂停了", "resume_task": "恢复了"}.get(name, "处理了")
            message = f"{verb} {result['count']} 个任务"
        if not message and isinstance(result.get("tasks"), list):
            message = f"读取了 {len(result['tasks'])} 个任务"
        return f"已执行：{name} → {message or '完成'}"

    def _fail(self, error):
        self._finish(f"操作失败：{error}")

    def _send_input(self):
        if self._send(self.input.toPlainText().strip()):
            self.input.clear()

    def _send(self, text):
        history = [
            entry.copy() for entry in self._messages if entry["role"] in ("user", "assistant")
        ][-24:]
        if not text or not self._begin(text):
            return False
        request = self._request_id

        def chunk(value):
            try:
                self._chunk.emit(request, value)
            except RuntimeError:
                pass

        def done(result):
            self._finish(result.get("reply") or "".join(self._stream), result.get("actions_executed") or ())

        self.jobs.submit(
            self.gpt_service.assistant_turn(
                text, history, selected_task_id=self.selected_task_id() or "", on_chunk=chunk
            ),
            done, self._fail,
        )
        return True

    @pyqtSlot(int, str)
    def _append_chunk(self, request, value):
        if self._busy and request == self._request_id:
            self._stream.append(value)
            if not self._render_timer.isActive():
                self._render_timer.start()

    def summarize_task(self, task_id: str):
        task = self.engine.get_task(task_id) if task_id else None
        if task is None or task.status != "completed":
            self.status.setText("请先选择已完成的下载")
            return
        if not self._begin(f"总结文件：{task.filename}"):
            return

        def done(result):
            if result.get("ok"):
                self._finish(result.get("summary") or "未返回摘要")
            else:
                self._fail(result.get("error") or "无法总结文件")

        self.jobs.submit(self.gpt_service.summarize_downloaded_file(task_id), done, self._fail)

    def _bulk(self, resume):
        verb = "恢复" if resume else "暂停"
        if not self._begin(f"{verb}全部任务", needs_gpt=False):
            return

        async def change():
            operation = self.engine.resume_all if resume else self.engine.pause_all
            return operation()

        name = "resume_task" if resume else "pause_task"
        self.jobs.submit(
            change(),
            lambda count: self._finish("", [{"name": name, "result": {"ok": True, "count": count}}]),
            self._fail,
        )

    def _audit_clipboard(self):
        clipboard = QApplication.clipboard().text().strip()
        if not clipboard:
            self.status.setText("剪贴板中没有文本")
            return
        if not self._begin("分析剪贴板链接"):
            return

        def done(result):
            parts = [result.get("summary") or ""]
            for item in result.get("items") or ():
                parts.append(
                    " · ".join(str(item[key]) for key in ("url", "filename", "risk", "note") if item.get(key))
                )
            self._finish("\n".join(part for part in parts if part) or "未找到链接")

        self.jobs.submit(self.gpt_service.extract_and_audit_urls(clipboard), done, self._fail)

    def _clear_history(self):
        try:
            self.engine.db.clear_ai_messages()
        except Exception as exc:
            self.status.setText(f"无法清空对话：{exc}")
            return
        self._messages.clear()
        self.status.clear()
        self._render()

    def stop(self):
        self.jobs.cancel_all()
        self._render_timer.stop()
        self._busy = False

