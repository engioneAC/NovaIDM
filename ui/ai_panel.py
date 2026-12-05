"""Notion AI-inspired streaming GPT assistant panel for NovaIDM."""

from __future__ import annotations

from html import escape

from PyQt5.QtCore import Qt, QTimer, pyqtSignal, pyqtSlot
from PyQt5.QtWidgets import (
    QApplication, QFrame, QGridLayout, QHBoxLayout, QPlainTextEdit, QPushButton,
    QTextBrowser, QToolButton, QVBoxLayout, QWidget,
)

from .theme import active_palette
from .widgets import AsyncJobs, plain_label


class _ChatInput(QPlainTextEdit):
    send_requested = pyqtSignal()

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key_Return, Qt.Key_Enter) and not event.modifiers() & Qt.ShiftModifier:
            self.send_requested.emit()
            event.accept()
            return
        super().keyPressEvent(event)


class AIAssistantPanel(QFrame):
    collapse_requested = pyqtSignal()
    _chunk = pyqtSignal(int, str)

    def __init__(self, engine, gpt_service, selected_task_id=None, parent=None):
        super().__init__(parent)
        self.setObjectName("aiPanel")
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
        self.setMinimumWidth(310)

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # Header aligned with main canvas top bar (52px)
        header = QFrame(objectName="aiHeader")
        header.setFixedHeight(52)
        heading = QHBoxLayout(header)
        heading.setContentsMargins(16, 0, 12, 0)
        heading.setSpacing(8)
        spark = plain_label("✦")
        spark.setObjectName("badge")
        spark.setProperty("state", "ai")
        spark.setFixedSize(26, 26)
        spark.setAlignment(Qt.AlignCenter)
        heading.addWidget(spark, 0, Qt.AlignVCenter)
        title = plain_label("NovaIDM AI")
        title.setObjectName("sectionTitle")
        heading.addWidget(title)
        heading.addStretch()
        collapse = QToolButton()
        collapse.setObjectName("iconGhost")
        collapse.setText("收起")
        collapse.clicked.connect(lambda: self.collapse_requested.emit())
        heading.addWidget(collapse)
        root.addWidget(header)

        # Main body
        body = QWidget()
        layout = QVBoxLayout(body)
        layout.setContentsMargins(14, 12, 14, 14)
        layout.setSpacing(10)

        self.transcript = QTextBrowser()
        self.transcript.setObjectName("aiTranscript")
        self.transcript.setOpenLinks(False)
        layout.addWidget(self.transcript, 1)

        # Quick action prompt chips
        chips_label = plain_label("快捷指令")
        chips_label.setObjectName("eyebrow")
        layout.addWidget(chips_label)

        chips = QGridLayout()
        chips.setSpacing(6)
        for index, (label, slot) in enumerate((
            ("分析剪贴板链接", self._audit_clipboard),
            ("暂停全部任务", lambda: self._bulk(False)),
            ("恢复全部任务", lambda: self._bulk(True)),
            ("总结选中文件", lambda: self.summarize_task(self.selected_task_id())),
            ("诊断下载列表", lambda: self._send("诊断当前下载列表，并说明失败或缓慢任务的可能原因。")),
        )):
            button = QPushButton(label, objectName="promptChip")
            button.clicked.connect(slot)
            chips.addWidget(button, index // 2, index % 2)
        layout.addLayout(chips)

        # Composer
        self.input = _ChatInput()
        self.input.setObjectName("aiInput")
        self.input.setPlaceholderText("向 AI 助手提问… (Enter 发送，Shift+Enter 换行)")
        self.input.setMaximumHeight(92)
        self.input.send_requested.connect(self._send_input)
        layout.addWidget(self.input)

        controls = QHBoxLayout()
        controls.setSpacing(8)
        self.status = plain_label()
        self.status.setObjectName("fieldHint")
        self.status.setWordWrap(True)
        controls.addWidget(self.status, 1)
        self.clear = QPushButton("清空", objectName="headerGhost")
        self.clear.clicked.connect(self._clear_history)
        self.send = QPushButton("发送", objectName="primaryPill")
        self.send.clicked.connect(self._send_input)
        controls.addWidget(self.clear)
        controls.addWidget(self.send)
        layout.addLayout(controls)
        root.addWidget(body, 1)

        self._chunk.connect(self._append_chunk, Qt.QueuedConnection)
        self._render_timer = QTimer(self)
        self._render_timer.setSingleShot(True)
        self._render_timer.setInterval(45)
        self._render_timer.timeout.connect(self._render)
        self._render()

    def _render(self):
        pal = active_palette()
        messages = self._messages[-60:]
        if self._busy:
            messages = messages + [{"role": "assistant", "content": "".join(self._stream) or "正在思考…"}]

        if not messages:
            welcome = (
                f'<div style="background:{pal["canvas_soft"]}; border:1px solid {pal["hairline"]}; '
                f'border-radius:10px; padding:14px 14px; color:{pal["ink_secondary"]}; line-height:1.55;">'
                f'<div style="font-weight:700; font-size:13.5px; color:{pal["ink"]}; margin-bottom:6px;">'
                f'✦ 你好，我是 NovaIDM AI</div>'
                f'<div style="font-size:12.5px; color:{pal["ink_muted"]};">'
                f'你可以直接用自然语言控制下载任务、审查链接安全、调整限速或总结已下载的本地文档。</div>'
                f'</div>'
            )
            self.transcript.setHtml(welcome)
            return

        cards = []
        for message in messages:
            role = message["role"]
            content = escape(message["content"]).replace("\n", "<br>")
            if role == "user":
                cards.append(
                    f'<table width="100%" cellspacing="0" cellpadding="10" '
                    f'style="background:{pal["canvas_soft"]}; border:1px solid {pal["hairline"]}; '
                    f'border-radius:8px; margin-bottom:8px;">'
                    f'<tr><td style="color:{pal["ink"]}; font-size:13px; line-height:1.5;">'
                    f'<div style="font-size:11px; font-weight:600; color:{pal["ink_muted"]}; margin-bottom:3px;">你</div>'
                    f'{content}</td></tr></table>'
                )
            elif role == "action":
                cards.append(
                    f'<table width="100%" cellspacing="0" cellpadding="9" '
                    f'style="background:{pal["success_bg"]}; border-left:3px solid {pal["success"]}; '
                    f'border-radius:6px; margin-bottom:8px;">'
                    f'<tr><td style="color:{pal["success_text"]}; font-size:12.5px; line-height:1.45;">'
                    f'<b>✓ 任务操作</b><br>{content}</td></tr></table>'
                )
            else:
                cards.append(
                    f'<table width="100%" cellspacing="0" cellpadding="10" '
                    f'style="background:{pal["canvas"]}; border:1px solid {pal["hairline"]}; '
                    f'border-radius:8px; margin-bottom:8px;">'
                    f'<tr><td style="color:{pal["ink_secondary"]}; font-size:13px; line-height:1.55;">'
                    f'<div style="font-size:11px; font-weight:600; color:{pal["ai_text"]}; margin-bottom:3px;">✦ NovaIDM AI</div>'
                    f'{content}</td></tr></table>'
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
