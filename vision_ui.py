"""Явный выбор источника. Захват выбранного окна никогда не заменяется снимком рабочего стола."""
from PySide6.QtCore import QObject, QPoint, QRect, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QGuiApplication, QPainter, QPen
from PySide6.QtMultimedia import QMediaCaptureSession, QVideoSink, QWindowCapture
from PySide6.QtWidgets import QDialog, QHBoxLayout, QListWidget, QPushButton

from dialogs import Window
from interface import TOP, label
from tasks import Tasks
from screen_capture import x11_windows


class RegionPicker(QDialog):
    def __init__(self, screen):
        super().__init__(None, TOP)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setGeometry(screen.geometry())
        self.name = screen.name()
        self.start = None
        self.selection = QRect()
        self.setCursor(Qt.CursorShape.CrossCursor)
        self.setWindowTitle("Выдели область · Esc для отмены")

    def mousePressEvent(self, e):
        if e.button() == Qt.MouseButton.RightButton:
            self.reject()
        elif e.button() == Qt.MouseButton.LeftButton:
            self.start = e.position().toPoint()

    def mouseMoveEvent(self, e):
        if self.start is not None:
            self.selection = QRect(self.start, e.position().toPoint()).normalized().intersected(self.rect())
            self.update()

    def mouseReleaseEvent(self, e):
        if self.start is None:
            return
        self.mouseMoveEvent(e)
        if min(self.selection.width(), self.selection.height()) >= 12:
            self.accept()
        else:
            self.start = None

    def result_area(self):
        return self.name, self.selection.translated(self.mapToGlobal(QPoint()))

    def paintEvent(self, event):
        p = QPainter(self)
        p.fillRect(self.rect(), QColor(0, 15, 8, 102))
        p.setPen(QPen(QColor("#00FF66"), 2))
        if self.selection.isValid():
            p.setCompositionMode(QPainter.CompositionMode.CompositionMode_Source)
            p.fillRect(self.selection, QColor(0, 0, 0, 1))
            p.drawRect(self.selection)
        p.fillRect(QRect(20, 20, 375, 38), QColor("#0D120F"))
        p.drawText(32, 44, "Выдели область мышью  ·  Esc для отмены")
        p.end()


class WindowPicker(Window):
    def __init__(self, parent):
        super().__init__("Выбери одно окно", parent)
        self.resize(520, 390)
        self.windows = []
        self.list = QListWidget()
        self.page.addWidget(self.list)
        buttons = QHBoxLayout()
        cancel = QPushButton("Отмена")
        cancel.clicked.connect(self.reject)
        self.choose = QPushButton("Выбрать")
        self.choose.setObjectName("primary")
        self.choose.setEnabled(False)
        self.choose.clicked.connect(self.accept)
        buttons.addWidget(cancel)
        buttons.addWidget(self.choose)
        self.list.currentRowChanged.connect(lambda index: self.choose.setEnabled(index >= 0))
        self.hint = label("Запрашиваю список окон…", "hint")
        self.hint.setWordWrap(True)
        self.page.addWidget(self.hint)
        self.page.addLayout(buttons)
        if QGuiApplication.platformName() == "xcb":
            self.jobs = Tasks(self)
            self.jobs.run("windows", x11_windows, self.loaded, lambda exc: self.loaded([]))
        else:
            own = {w.windowTitle() for w in QGuiApplication.topLevelWindows()}
            self.loaded([(w, w.description()) for w in QWindowCapture.capturableWindows()
                         if w.isValid() and w.description() and w.description() not in own])

    def loaded(self, windows):
        for win, title in windows:
            self.windows.append(win)
            self.list.addItem(title)
        self.hint.setText("Снимок выбранного окна будет сделан только при отправке вопроса."
                          if self.windows else "Нет доступных окон. Попробуй выделить область.")


class WindowFrame(QObject):
    ready = Signal(object)
    failed = Signal(str)

    def __init__(self, parent):
        super().__init__(parent)
        self.capture = QWindowCapture(self)
        self.session = QMediaCaptureSession(self)
        self.session.setWindowCapture(self.capture)
        self.sink = QVideoSink(self)
        self.session.setVideoSink(self.sink)
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self.error)
        self.capture.errorOccurred.connect(self.error)
        self.sink.videoFrameChanged.connect(self.receive)
        self.active = True

    def start(self, win):
        if not win or not win.isValid() or win not in QWindowCapture.capturableWindows():
            self.error()
            return
        self.capture.setWindow(win)
        if self.active:
            self.timer.start(8000)
            self.capture.start()

    def stop(self):
        self.active = False
        self.timer.stop()
        self.capture.stop()
        self.deleteLater()

    def error(self, *_):
        if self.active:
            self.stop()
            self.failed.emit("Нет доступа к окну. Выбери его снова или выдели область.")

    def receive(self, frame):
        if self.active and frame.isValid():
            image = frame.toImage().copy()
            if image.isNull():
                self.error()
                return
            self.stop()
            self.ready.emit(image)
