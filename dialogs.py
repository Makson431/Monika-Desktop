import sys
from dataclasses import replace

from PySide6.QtMultimedia import QMediaDevices
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QSlider,
    QTabWidget,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from interface import TOP, HeaderIcon, IconButton, label


class Window(QDialog):
    def __init__(self, title, parent):
        super().__init__(parent, TOP)
        self.setWindowTitle(title)
        self.setModal(True)
        self.page = QVBoxLayout(self)
        self.page.setContentsMargins(19, 16, 19, 17)
        self.page.setSpacing(12)
        head = QHBoxLayout()
        head.addWidget(HeaderIcon())
        heading = QVBoxLayout()
        heading.addWidget(label("MONIKA.EXE", "eyebrow"))
        heading.addWidget(label(title, "pageTitle"))
        head.addLayout(heading, 1)
        close = IconButton("close", "Закрыть")
        close.clicked.connect(self.reject)
        head.addWidget(close)
        self.page.addLayout(head)

    def mousePressEvent(self, event):
        if (
            event.button() == Qt.MouseButton.LeftButton
            and event.position().y() < 64
            and self.windowHandle()
        ):
            self.windowHandle().startSystemMove()
        super().mousePressEvent(event)


class PackageDialog(Window):
    def __init__(self, parent, environment, packages, manifests):
        super().__init__("Установка пакетов Python", parent)
        self.resize(510, 365)
        details = ["Окружение проекта", str(environment)]
        if packages:
            details += ["", "Пакеты", ", ".join(packages)]
        if manifests:
            details += ["", "Также будут учтены зависимости из файлов"]
            details.extend(str(path) for path in manifests)
        self.summary = QTextEdit()
        self.summary.setReadOnly(True)
        self.summary.setPlainText("\n".join(details))
        self.page.addWidget(self.summary)
        info = QLabel("Проверь имена пакетов и файлы проекта. uv может скачать Python "
                      "и дополнительные зависимости. Устанавливай только из доверенных источников.")
        info.setWordWrap(True)
        self.page.addWidget(info)
        buttons = QDialogButtonBox()
        skip = buttons.addButton("Пропустить", QDialogButtonBox.ButtonRole.RejectRole)
        install = buttons.addButton("Установить", QDialogButtonBox.ButtonRole.AcceptRole)
        install.setAutoDefault(False)
        install.clicked.connect(self.accept)
        skip.setDefault(True)
        skip.clicked.connect(self.reject)
        self.page.addWidget(buttons)


class Preferences(Window):
    def __init__(self, cfg, parent, tab=0):
        super().__init__("Настройки", parent)
        self.cfg = cfg
        self.widgets = {}
        pages = QTabWidget()
        self.page.addWidget(pages, 1)

        def add_page(name):
            w = QWidget()
            f = QFormLayout(w)
            f.setContentsMargins(13, 15, 13, 15)
            f.setVerticalSpacing(13)
            pages.addTab(w, name)
            return f

        general = add_page("Общие")
        audio = add_page("Голос")
        visual = add_page("Внешний вид")
        self.check(general, "motion", "Самостоятельное движение")
        self.check(general, "economy", "Экономный режим · лёгкая модель для чата и 30 кадров/с")
        self.file(
            general, "music", "Музыка", "Аудиофайлы (*.mp3 *.wav *.flac *.ogg *.m4a)"
        )
        self.file(general, "assets", "Спрайты", None)
        info = label(
            "Неофициальный фан-проект по Doki Doki Literature Club. "
            "Моника использует локальные файлы. Изображения остаются на компьютере.",
            "hint",
        )
        info.setWordWrap(True)
        general.addRow(info)
        self.check(audio, "wake_enabled", "Слушать обращение «Моника» на этом компьютере")
        inputs = QComboBox()
        inputs.addItem("Системный микрофон", "")
        for microphone in QMediaDevices.audioInputs():
            inputs.addItem(microphone.description(), bytes(microphone.id()).hex())
        if cfg.microphone_id and inputs.findData(cfg.microphone_id) < 0:
            inputs.addItem("Выбранный микрофон отключён", cfg.microphone_id)
        inputs.setCurrentIndex(inputs.findData(cfg.microphone_id))
        self.widgets["microphone_id"] = inputs
        audio.addRow("Микрофон", inputs)
        self.check(audio, "tts", "Озвучивать ответы")
        dev = QComboBox()
        dev.addItem("CPU · int8", "cpu")
        if sys.platform != "darwin":
            dev.addItem("CUDA · int8 / FP16", "cuda")
        dev.setCurrentIndex(max(0, dev.findData(cfg.device)))
        self.widgets["device"] = dev
        audio.addRow("Обработка речи", dev)
        quality = QComboBox()
        quality.addItem("Small · быстрее", "small")
        quality.addItem("Medium · точнее, медленнее", "medium")
        quality.setCurrentIndex(quality.findData(cfg.speech_model))
        self.widgets["speech_model"] = quality
        audio.addRow("Модель Whisper", quality)
        self.slider(audio, "volume", "Громкость", 0, 100, "%")
        self.slider(audio, "rate", "Темп", -45, 75, "%")
        self.file(audio, "piper_model", "Голос Piper", "Модель Piper (*.onnx)")
        desc = label(
            "Голос Моники входит в готовую сборку и работает локально. При запуске из исходников "
            "первое озвучивание загрузит голос (429 МБ). Можно выбрать свой голос Piper. "
            "Запись микрофона обрабатывает Whisper на компьютере.",
            "hint",
        )
        desc.setWordWrap(True)
        audio.addRow(desc)
        self.slider(visual, "size", "Высота спрайта", 100, 520, " px")
        self.slider(visual, "glitches", "Интенсивность глитчей", 0, 100, "%")
        visual.addRow(
            label("При 0 % текст появляется сразу, глитчи выключены.", "hint")
        )
        pages.setCurrentIndex(tab)
        buttons = QDialogButtonBox()
        cancel = buttons.addButton("Отмена", QDialogButtonBox.ButtonRole.RejectRole)
        save = buttons.addButton("Сохранить", QDialogButtonBox.ButtonRole.AcceptRole)
        save.setObjectName("primary")
        cancel.clicked.connect(self.reject)
        save.clicked.connect(self.accept)
        self.page.addWidget(buttons)
        self.resize(540, 420)

    def check(self, form, key, text):
        widget = QCheckBox(text)
        widget.setChecked(getattr(self.cfg, key))
        form.addRow(widget)
        self.widgets[key] = widget

    def slider(self, form, key, text, lo, hi, unit):
        line = QHBoxLayout()
        widget = QSlider(Qt.Orientation.Horizontal)
        widget.setRange(lo, hi)
        widget.setValue(getattr(self.cfg, key))
        value = QLabel(f"{widget.value()}{unit}")
        value.setMinimumWidth(57)
        widget.valueChanged.connect(lambda v: value.setText(f"{v}{unit}"))
        line.addWidget(widget, 1)
        line.addWidget(value)
        form.addRow(text, line)
        self.widgets[key] = widget

    def file(self, form, key, text, pattern):
        line = QHBoxLayout()
        edit = QLineEdit(getattr(self.cfg, key))
        edit.setClearButtonEnabled(True)
        button = QPushButton("Выбрать")

        def pick():
            dialog = QFileDialog(self, "Выбрать " + text.lower())
            dialog.setOption(QFileDialog.Option.DontUseNativeDialog, True)
            dialog.setFileMode(
                QFileDialog.FileMode.ExistingFile
                if pattern
                else QFileDialog.FileMode.Directory
            )
            if pattern:
                dialog.setNameFilter(pattern)
            if dialog.exec() and dialog.selectedFiles():
                edit.setText(dialog.selectedFiles()[0])

        button.clicked.connect(pick)
        line.addWidget(edit, 1)
        line.addWidget(button)
        form.addRow(text, line)
        self.widgets[key] = edit

    def result_settings(self):
        changes = {}
        for key, widget in self.widgets.items():
            if isinstance(widget, QCheckBox):
                changes[key] = widget.isChecked()
            elif isinstance(widget, QSlider):
                changes[key] = widget.value()
            elif isinstance(widget, QComboBox):
                changes[key] = widget.currentData()
            else:
                changes[key] = widget.text().strip()
        return replace(self.cfg, **changes)


class Journal(Window):
    def __init__(self, memory, parent):
        super().__init__("История и заметки", parent)
        self.memory = memory
        self.before = 2**63 - 1
        tabs = QTabWidget()
        self.page.addWidget(tabs)
        chats = QWidget()
        box = QVBoxLayout(chats)
        self.text = QTextEdit()
        self.text.setReadOnly(True)
        box.addWidget(self.text)
        self.more = QPushButton("Более ранние сообщения")
        self.more.clicked.connect(self.load_more)
        box.addWidget(self.more)
        tabs.addTab(chats, "Разговоры")
        notes = QTextEdit()
        notes.setReadOnly(True)
        notes.setPlainText(
            "\n\n".join(f"{ts}\n{body}" for ts, body in memory.notes())
            or "Заметок пока нет. Напиши «Запомни» и текст."
        )
        tabs.addTab(notes, "Заметки")
        self.load_more()
        self.resize(525, 420)

    def load_more(self):
        rows = self.memory.recent(21, self.before)
        self.more.setVisible(len(rows) > 20)
        rows = rows[:20]
        if rows:
            self.before = rows[-1][0]
        entries = "\n\n".join(
            f"{ts}\nТы  ·  {q}\nМоника  ·  {a}" for _, ts, q, a in rows
        )
        current = self.text.toPlainText()
        self.text.setPlainText(
            (current + "\n\n" + entries).strip()
            or "Здесь появятся завершённые диалоги."
        )

