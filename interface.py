import math
import os
from snippets import blocks
import time
from datetime import datetime

from PySide6.QtCore import (
    QEasingCurve,
    QEvent,
    QPointF,
    QPropertyAnimation,
    QRect,
    QRectF,
    QSize,
    Qt,
    QTimer,
    Signal,
)
from PySide6.QtGui import (
    QBrush,
    QColor,
    QFont,
    QIcon,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QTextCursor,
)
from PySide6.QtWidgets import (
    QApplication,
    QFrame,
    QGraphicsDropShadowEffect,
    QHBoxLayout,
    QLabel,
    QMenu,
    QLayout,
    QPushButton,
    QStackedWidget,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from effects import HeaderIcon, Interference, SignalStrip, Welcome, emblem
from physics import clamp

TOP = (
    Qt.WindowType.Tool
    | Qt.WindowType.FramelessWindowHint
    | Qt.WindowType.WindowStaysOnTopHint
)
ONLINE = "SYSTEM ONLINE"
LISTEN = "LISTENING..."
PROCESS = "PROCESSING..."
GENERATE = "GENERATING RESPONSE..."
SPEAK = "SPEAKING..."
SLEEP = "STANDBY"
LOST = "CONNECTION LOST"


def label(text, name):
    w = QLabel(text)
    w.setObjectName(name)
    w.setTextFormat(Qt.TextFormat.PlainText)
    return w


def app_icon():
    pix = QPixmap(64, 64)
    pix.fill(Qt.GlobalColor.transparent)
    p = QPainter(pix)
    emblem(p, QRectF(0, 0, 64, 64))
    p.end()
    return QIcon(pix)


def symbol(name, color="#B7D9C2"):
    pix = QPixmap(48, 48)
    pix.fill(Qt.GlobalColor.transparent)
    p = QPainter(pix)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.scale(2, 2)
    pen = QPen(
        QColor(color),
        1.55,
        Qt.PenStyle.SolidLine,
        Qt.PenCapStyle.RoundCap,
        Qt.PenJoinStyle.RoundJoin,
    )
    p.setPen(pen)

    def line(a, b, c, d):
        p.drawLine(QPointF(a, b), QPointF(c, d))

    if name == "mic":
        p.drawRoundedRect(QRectF(9, 3, 6, 12), 3, 3)
        p.drawArc(QRectF(5, 4, 14, 14), 180 * 16, 180 * 16)
        line(12, 18, 12, 21)
        line(8, 21, 16, 21)
    elif name == "send":
        line(5, 12, 19, 12)
        line(13, 6, 19, 12)
        line(19, 12, 13, 18)
    elif name == "stop":
        p.setBrush(QColor(color))
        p.drawRoundedRect(QRectF(6.5, 6.5, 11, 11), 2, 2)
    elif name == "code":
        line(7, 7, 2, 12)
        line(2, 12, 7, 17)
        line(14, 4, 10, 20)
        line(17, 7, 22, 12)
        line(22, 12, 17, 17)
    elif name == "copy":
        p.drawRoundedRect(QRectF(8, 8, 11, 13), 2, 2)
        line(15, 4, 5, 4)
        line(5, 4, 5, 16)
    elif name == "settings":
        for x, y in ((5, 8), (12, 15), (19, 9)):
            line(x, 4, x, y - 2)
            line(x, y + 2, x, 20)
            p.drawEllipse(QPointF(x, y), 2, 2)
    elif name == "close":
        line(6, 6, 18, 18)
        line(18, 6, 6, 18)
    elif name == "hide":
        line(5, 14, 19, 14)
    elif name == "history":
        p.drawArc(QRectF(4, 4, 16, 16), 25 * 16, 300 * 16)
        line(12, 7, 12, 12)
        line(12, 12, 16, 14)
    elif name == "speaker":
        path = QPainterPath(QPointF(4, 10))
        path.lineTo(8, 10)
        path.lineTo(13, 5)
        path.lineTo(13, 19)
        path.lineTo(8, 14)
        path.lineTo(4, 14)
        path.closeSubpath()
        p.drawPath(path)
        p.drawArc(QRectF(10, 6, 9, 12), -60 * 16, 120 * 16)
    p.end()
    return QIcon(pix)


class IconButton(QPushButton):
    def __init__(self, icon, tip, primary=False):
        super().__init__()
        self.setObjectName("send" if primary else "icon")
        self.setIcon(symbol(icon, "#082513" if primary else "#B7D9C2"))
        self.setIconSize(QSize(19, 19))
        self.setFixedSize(36, 34)
        self.setAccessibleName(tip)
        self.setToolTip(tip)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.glow = QGraphicsDropShadowEffect(self)
        self.glow.setOffset(0, 0)
        self.glow.setBlurRadius(0)
        self.glow.setColor(QColor(0, 255, 102, 100))
        self.setGraphicsEffect(self.glow)
        self.anim = QPropertyAnimation(self.glow, b"blurRadius", self)
        self.anim.setDuration(145)

    def event(self, event):
        if hasattr(self, "anim") and event.type() in (
            QEvent.Type.Enter,
            QEvent.Type.Leave,
        ):
            self.anim.stop()
            self.anim.setStartValue(self.glow.blurRadius())
            self.anim.setEndValue(9.0 if event.type() == QEvent.Type.Enter else 0.0)
            self.anim.start()
        return super().event(event)


class Title(QWidget):
    def __init__(self, fx):
        super().__init__()
        self.fx = fx
        self.setMinimumWidth(113)
        self.setFixedHeight(23)

    def paintEvent(self, event):
        p = QPainter(self)
        font = QFont("Consolas", 13, QFont.Weight.Bold)
        font.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, 1.3)
        self.fx.title(p, QRectF(self.rect()), "MONIKA.EXE", font)


class MessageEdit(QTextEdit):
    returnPressed = Signal()

    def canInsertFromMimeData(self, source):
        return source.hasUrls() or super().canInsertFromMimeData(source)

    def insertFromMimeData(self, source):
        if source.hasUrls() and all(url.isLocalFile() for url in source.urls()):
            paths = [os.path.normpath(url.toLocalFile()) for url in source.urls()]
            if all(not any(c in path for c in '"\r\n') for path in paths):
                self.insertPlainText(" ".join(f'"{path}"' for path in paths))
        elif source.hasUrls() and all(url.scheme() in {"https", "http"} for url in source.urls()):
            self.insertPlainText(" ".join(url.toString() for url in source.urls()) + " ")
        else:
            super().insertFromMimeData(source)

    def text(self):
        return self.toPlainText()

    def setText(self, value):
        self.setPlainText(value)
        self.moveCursor(QTextCursor.MoveOperation.End)

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and not (
            event.modifiers() & Qt.KeyboardModifier.ShiftModifier
        ):
            self.returnPressed.emit()
            return
        super().keyPressEvent(event)


class ReplyPanel(QWidget):
    submit = Signal(str)
    contentChanged = Signal()
    stopAudio = Signal()
    stopCapture = Signal()
    settings = Signal()
    history = Signal()
    hidden = Signal()
    replayRequested = Signal()
    chooseRequested = Signal(str)
    holdStarted = Signal()
    holdFinished = Signal(bool)

    def __init__(self, cfg):
        super().__init__(None, TOP)
        self.setWindowTitle("MONIKA.EXE · Диалог")
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.cfg = cfg
        self.fx = Interference()
        self.full = ""
        self.count = 0
        self.raw_status = ONLINE
        self.hiding = False
        self.side = 1
        root = QVBoxLayout(self)
        root.setSizeConstraint(QLayout.SizeConstraint.SetNoConstraint)
        self.compact_parts = []
        self.layout_mode = None
        root.setContentsMargins(21, 17, 21, 14)
        root.setSpacing(8)
        header = QHBoxLayout()
        header.addWidget(HeaderIcon())
        headings = QVBoxLayout()
        headings.setSpacing(0)
        self.title = Title(self.fx)
        headings.addWidget(self.title)
        self.status = label("●  " + ONLINE, "status")
        headings.addWidget(self.status)
        header.addLayout(headings, 1)
        hist = IconButton("history", "История и заметки")
        hist.clicked.connect(self.history)
        gear = IconButton("settings", "Настройки")
        gear.clicked.connect(self.settings)
        hide = IconButton("hide", "Свернуть диалог")
        hide.clicked.connect(self.conceal)
        self.tools = [hist, gear]
        for b in (hist, gear, hide):
            b.setFixedSize(29, 28)
            header.addWidget(b)
        root.addLayout(header)
        rule = QFrame()
        rule.setFixedHeight(1)
        rule.setStyleSheet("background:#2C4534;")
        root.addWidget(rule)
        self.capture_stop = QPushButton()
        self.capture_stop.setObjectName("captureStop")
        self.capture_stop.setAccessibleName("Остановить захват экрана")
        self.capture_stop.clicked.connect(self.stopCapture)
        self.capture_stop.hide()
        root.addWidget(self.capture_stop)
        row = QHBoxLayout()
        self.author = label("МОНИКА", "eyebrow")
        row.addWidget(self.author)
        row.addStretch()
        self.timestamp = label(datetime.now().strftime("%d.%m  /  %H:%M"), "meta")
        row.addWidget(self.timestamp)
        self.copy_code = IconButton("code", "Скопировать только код")
        self.copy_code.clicked.connect(self.copy_snippet)
        self.replay = IconButton("speaker", "Озвучить ответ ещё раз")
        self.replay.clicked.connect(self.replayRequested)
        for button in (self.copy_code, self.replay):
            button.setFixedSize(26, 23)
            button.hide()
            row.addWidget(button)
        self.copy = IconButton("copy", "Скопировать полный ответ")
        self.copy.setFixedSize(26, 23)
        self.copy.clicked.connect(self.copy_answer)
        self.copy.hide()
        row.addWidget(self.copy)
        root.addLayout(row)
        self.stack = QStackedWidget()
        root.addWidget(self.stack, 1)
        welcome = Welcome()
        welcome_box = QVBoxLayout(welcome)
        welcome_box.setContentsMargins(0, 0, 0, 0)
        welcome_box.setSpacing(5)
        welcome_box.addStretch()
        self.greeting = label("Привет,\nя Моника.", "hero")
        welcome_box.addWidget(self.greeting)
        blurb = label("Что сегодня обсудим?", "hint")
        welcome_box.addWidget(blurb)
        self.compact_parts.append(blurb)
        choices = QHBoxLayout()
        for txt, cmd in (
            ("Который час?", "Который час?"),
            ("Создать заметку", "Запомни "),
        ):
            button = QPushButton(txt)
            button.setObjectName("small")
            button.clicked.connect(lambda checked=False, c=cmd: self.suggest(c))
            choices.addWidget(button)
            self.compact_parts.append(button)
        choices.addStretch()
        welcome_box.addSpacing(4)
        welcome_box.addLayout(choices)
        welcome_box.addStretch()
        self.stack.addWidget(welcome)
        self.reply = QTextEdit()
        self.reply.setReadOnly(True)
        self.reply.setAcceptRichText(False)
        self.reply.setObjectName("reply")
        self.reply.setAccessibleName("Ответ Моники")
        self.reply.document().setDocumentMargin(1)
        self.stack.addWidget(self.reply)
        self.choices = QWidget()
        buttons = QHBoxLayout(self.choices)
        buttons.setContentsMargins(0, 0, 0, 0)
        buttons.setSpacing(5)
        buttons.addStretch()

        def choice(text, action):
            button = QPushButton(text)
            button.setObjectName("small")
            button.clicked.connect(lambda: self.chooseRequested.emit(action))
            buttons.addWidget(button)
            return button

        self.cancel = choice("Отмена", "cancel")
        self.pick_file = choice("Файл…", "file")
        self.pick_folder = choice("Папка…", "folder")
        self.approve = choice("Подтвердить", "confirm")
        self.choices.hide()
        root.addWidget(self.choices)
        self.notice = label("", "error")
        self.notice.setWordWrap(True)
        self.notice.hide()
        root.addWidget(self.notice)
        self.wave = SignalStrip()
        root.addWidget(self.wave)
        composer = QFrame()
        composer.setObjectName("composer")
        box = QHBoxLayout(composer)
        box.setContentsMargins(7, 5, 5, 5)
        box.setSpacing(4)
        self.entry = MessageEdit()
        self.entry.setAcceptRichText(False)
        self.entry.setTabChangesFocus(True)
        self.entry.document().setDocumentMargin(2)
        self.entry.setFixedHeight(32)
        self.entry.textChanged.connect(self.contentChanged)
        self.entry.setObjectName("message")
        self.entry.setPlaceholderText("Временный диалог…" if cfg.temporary else "Напиши Монике…")
        self.entry.setAccessibleName("Сообщение Монике")
        self.question = ""
        self.watching = False
        self.entry.returnPressed.connect(self.send)
        box.addWidget(self.entry, 1)
        self.hold_source = None
        self.mic = IconButton("mic", "Удерживай для разговора · Ctrl+Пробел в поле ввода")
        self.mic.setObjectName("mic")
        self.mic.installEventFilter(self)
        self.entry.installEventFilter(self)
        box.addWidget(self.mic)
        self.stop = IconButton("stop", "Прервать ответ или речь · Esc")
        self.stop.clicked.connect(self.stopAudio)
        self.stop.setEnabled(False)
        box.addWidget(self.stop)
        self.send_button = IconButton("send", "Отправить · Enter", True)
        self.send_button.clicked.connect(self.send)
        box.addWidget(self.send_button)
        root.addWidget(composer)
        self.fade = QPropertyAnimation(self, b"windowOpacity", self)
        self.fade.setDuration(160)
        self.fade.setEasingCurve(QEasingCurve.Type.OutCubic)
        self.fade.finished.connect(self._faded)
        self.resize(384, 258)
        self.last_type = time.monotonic()
        self.progress = 0.0

    def end_hold(self, discard=False):
        if self.hold_source is not None:
            self.hold_source = None
            self.mic.setDown(False)
            self.holdFinished.emit(discard)

    def eventFilter(self, obj, event):
        kind = event.type()
        mouse = obj is self.mic and kind in (QEvent.Type.MouseButtonPress, QEvent.Type.MouseButtonRelease)
        keyboard = kind in (QEvent.Type.KeyPress, QEvent.Type.KeyRelease)
        if kind == QEvent.Type.FocusOut and self.hold_source == "key":
            self.end_hold(True)
        if keyboard and event.key() == Qt.Key.Key_Escape and self.hold_source:
            self.end_hold(True)
            return True
        if mouse and event.button() == Qt.MouseButton.LeftButton:
            if kind == QEvent.Type.MouseButtonRelease:
                if self.hold_source == "mouse":
                    self.end_hold(not self.mic.rect().contains(event.position().toPoint()))
                return True
            source = "mouse"
        elif keyboard and event.key() == Qt.Key.Key_Space:
            if event.isAutoRepeat():
                return self.hold_source == "key"
            if kind == QEvent.Type.KeyRelease:
                if self.hold_source == "key":
                    self.end_hold()
                    return True
                return False
            if obj is not self.mic and event.modifiers() != Qt.KeyboardModifier.ControlModifier:
                return False
            source = "key"
        else:
            return super().eventFilter(obj, event)
        if self.hold_source is None:
            self.hold_source = source
            self.mic.setDown(True)
            self.holdStarted.emit()
        return True

    def changeEvent(self, event):
        if event.type() == QEvent.Type.ActivationChange and not self.isActiveWindow() and hasattr(self, "mic"):
            self.end_hold(True)
        super().changeEvent(event)

    def hideEvent(self, event):
        self.end_hold(True)
        super().hideEvent(event)

    def suggest(self, cmd):
        if cmd.endswith(" "):
            self.entry.setText(cmd)
            self.entry.setFocus()
        else:
            self.submit.emit(cmd)

    def send(self):
        value = self.entry.text().strip()
        if value and self.send_button.isEnabled():
            self.submit.emit(value)

    def request_buttons(self, pending=None):
        field = pending.field if pending else ""
        self.choices.setVisible(field in {"path", "confirm"})
        self.approve.setVisible(field == "confirm")
        self.pick_file.setVisible(field == "path" and pending.intent.action not in {"list", "search", "mkdir"})
        self.pick_folder.setVisible(field == "path" and pending.intent.action not in {"edit", "read", "write", "append"})
        self.contentChanged.emit()

    def finish_answer(self):
        self.copy.setVisible(bool(self.full))
        self.replay.setVisible(bool(self.full))
        self.copy_code.setVisible(bool(blocks(self.full)))

    def copy_snippet(self):
        parts = blocks(self.full)
        if not parts:
            return
        if len(parts) == 1:
            part = parts[0]
        else:
            menu = QMenu(self)
            for i, part in enumerate(parts, 1):
                menu.addAction(f"Блок {i}  ·  {len(part.splitlines())} строк").setData(part)
            choice = menu.exec(self.copy_code.mapToGlobal(self.copy_code.rect().bottomLeft()))
            menu.deleteLater()
            if not choice:
                return
            part = choice.data()
        QApplication.clipboard().setText(part)
        self.notice_text("Код скопирован")

    def copy_answer(self):
        QApplication.clipboard().setText(self.full)
        self.copy.setToolTip("Ответ скопирован")
        self.notice_text("Ответ скопирован")
        QTimer.singleShot(
            1300,
            lambda: (
                self.notice.hide() if self.notice.text() == "Ответ скопирован" else None
            ),
        )

    def notice_text(self, text):
        self.notice.setText(text)
        self.notice.setVisible(bool(text))

    def show_answer(self, text):
        self.notice_text("")
        self.stack.setCurrentIndex(1)
        self.full, self.count = text, 0
        self.contentChanged.emit()
        self.reply.clear()
        self.finish_answer()
        self.copy.setToolTip("Скопировать полный ответ")
        self.timestamp.setText(datetime.now().strftime("%d.%m  /  %H:%M"))
        self.last_type = time.monotonic()
        self.progress = 0.0
        self._type(1 if self.cfg.glitches else len(text))

    def stream_text(self, text):
        if text == self.full:
            return
        if not text.startswith(self.full):
            self.reply.clear()
            self.count = 0
        self.full = text
        self._type(len(text))
        self.contentChanged.emit()

    def _type(self, n):
        end = min(len(self.full), self.count + n)
        if end <= self.count:
            return
        bar = self.reply.verticalScrollBar()
        follow = bar.value() >= bar.maximum() - 2
        cursor = QTextCursor(self.reply.document())
        cursor.movePosition(QTextCursor.MoveOperation.End)
        cursor.insertText(self.full[self.count : end])
        self.count = end
        if follow:
            bar.setValue(bar.maximum())

    def update_ui(self, level):
        if not self.isVisible():
            return
        now = time.monotonic()
        dt = min(0.18, now - self.last_type)
        self.last_type = now
        if self.count < len(self.full):
            self.progress += dt * max(64, len(self.full) / 6)
            n = int(self.progress)
            self.progress -= n
            self._type(n if self.cfg.glitches else len(self.full))
        self.fx.strength = self.cfg.glitches / 100
        self.wave.sample(level)
        self.title.update()
        self.update()
        self.reply.viewport().update()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = QRectF(self.rect()).adjusted(4, 4, -4, -4)
        now = time.monotonic()
        for extra, alpha in ((3, 10), (2, 20), (1, 26)):
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.setPen(QPen(QColor(0, 255, 102, alpha), 1.3))
            p.drawRoundedRect(r.adjusted(-extra, -extra, extra, extra), 12, 12)
        grad = QLinearGradient(0, 4, 0, self.height())
        grad.setColorAt(0, QColor(15, 27, 18, 248))
        grad.setColorAt(0.19, QColor(9, 15, 11, 244))
        grad.setColorAt(1, QColor(5, 7, 5, 246))
        p.setBrush(QBrush(grad))
        pulse = 90 + round(32 * math.sin(now * 1.5) * self.fx.strength)
        p.setPen(QPen(QColor(45, 166, 80, pulse + 62), 1))
        p.drawRoundedRect(r, 10, 10)
        p.setPen(QPen(QColor("#00FF66"), 2))
        p.drawLine(25, 5, 67, 5)
        p.setPen(QPen(QColor("#37794B"), 1))
        for i in range(5):
            p.drawLine(self.width() - 46 + i * 4, 5, self.width() - 50 + i * 4, 10)
        self.fx.paint(p, r, now)
        if self.raw_status in (PROCESS, GENERATE):
            width = self.width() - 44
            x = (
                22 + int((now * 0.7 % 1) * max(1, width - 42))
                if self.cfg.glitches
                else 22
            )
            p.setPen(QPen(QColor("#39FF14"), 2))
            p.drawLine(x, 72, x + 40, 72)
        # Курсор рисуется отдельно и никогда не попадает в буфер обмена.
        if (
            self.full
            and self.stack.currentIndex() == 1
            and self.cfg.glitches
            and int(now * 1.6) % 2 == 0
        ):
            cursor = QTextCursor(self.reply.document())
            cursor.movePosition(QTextCursor.MoveOperation.End)
            end = self.reply.cursorRect(cursor)
            if self.reply.viewport().rect().contains(end.center()):
                pt = self.reply.viewport().mapTo(self, end.bottomLeft())
                p.fillRect(QRect(pt.x() + 2, pt.y() - 2, 7, 2), QColor("#00FF66"))

    def set_capture(self, mode):
        self.watching = bool(mode)
        title = {"window": "Окно", "region": "Область", "desktop": "Весь экран · 60 с",
                 "portal": "Системный выбор"}.get(mode, "")
        self.capture_stop.setText(f"●  {title}    ×")
        self.capture_stop.setVisible(bool(mode))
        self.set_status(self.raw_status)
        self.contentChanged.emit()

    def set_status(self, value):
        self.raw_status = value
        prefix = "◌ " if self.cfg.temporary else "●  "
        self.status.setText(prefix + value)
        self.status.setToolTip("Временный диалог" if self.cfg.temporary else "История сохраняется на компьютере")
        busy = value in (LISTEN, PROCESS, GENERATE, SPEAK)
        self.stop.setEnabled(busy)
        self.send_button.setEnabled(True)

    def reveal(self, focus=False):
        self.hiding = False
        self.fade.stop()
        was = self.isVisible()
        if not was:
            self.setWindowOpacity(0)
            self.show()
        self.fade.setStartValue(self.windowOpacity())
        self.fade.setEndValue(1.0)
        self.fade.start()
        if focus:
            self.raise_()
            self.activateWindow()
            self.entry.setFocus()

    def conceal(self):
        self.end_hold(True)
        self.hiding = True
        self.fade.stop()
        self.fade.setStartValue(self.windowOpacity())
        self.fade.setEndValue(0.0)
        self.fade.start()

    def _faded(self):
        if self.hiding:
            self.hide()
            self.hidden.emit()

    def follow(self, pet, screen):
        a = screen.availableGeometry().adjusted(4, 4, -4, -4)
        gap = 5
        def rows(value):
            return sum(max(1, math.ceil(len(line) / 45)) for line in value.split("\n"))

        draft_rows = rows(self.entry.text())
        lines = max(draft_rows, rows(self.question), rows(self.full))
        extra = min(12, max(0, lines - 4))
        w = min(384 + extra * 14, a.width())
        h = min(258 + extra * 18 + (34 if self.watching else 0) + (0 if self.choices.isHidden() else 34), a.height())
        self.entry.setFixedHeight(min(94, 32 + 18 * max(0, draft_rows - 1)))
        left = pet.left() - a.left() - gap
        right = a.right() - pet.right() - gap
        above = pet.top() - a.top() - gap
        below = a.bottom() - pet.bottom() - gap
        minimum = (
            min(w, 318)
            if max(left, right) >= 318 or max(above, below) >= 300
            else min(w, 225)
        )
        if max(left, right) >= minimum:
            if self.side < 0 and left < minimum or self.side > 0 and right < minimum:
                self.side *= -1
            room = right if self.side > 0 else left
            w = min(w, room)
            x = pet.right() + gap if self.side > 0 else pet.left() - gap - w
            y = pet.center().y() - h // 2
        else:
            top = above >= below
            h = min(h, max(1, above if top else below))
            x = pet.center().x() - w // 2
            y = pet.top() - gap - h if top else pet.bottom() + gap
        mode = w < 345, h < 300, h < 240
        if mode != self.layout_mode:
            narrow, short, very_short = self.layout_mode = mode
            for button in (self.mic, self.stop, self.send_button):
                button.setFixedWidth(29 if narrow else 36)
            for tool in self.tools:
                tool.setVisible(not narrow)
            for part in self.compact_parts:
                part.setVisible(not short)
            self.greeting.setText("Привет!" if short else "Привет,\nя Моника.")
            self.author.setVisible(not very_short)
            self.timestamp.setVisible(not very_short)
            self.wave.setFixedHeight(20 if very_short else 36)
            self.layout().setSpacing(3 if short else 8)
            self.layout().setContentsMargins(
                11 if narrow else 21,
                8 if short else 17,
                11 if narrow else 21,
                7 if short else 14,
            )
        self.setGeometry(
            round(clamp(x, a.left(), a.right() - w + 1)),
            round(clamp(y, a.top(), a.bottom() - h + 1)),
            w,
            h,
        )

    def closeEvent(self, event):
        event.ignore()
        self.conceal()

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Escape:
            self.stopAudio.emit()
        else:
            super().keyPressEvent(event)
