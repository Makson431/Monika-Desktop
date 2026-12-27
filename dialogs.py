import sys
import sqlite3
import time
from dataclasses import replace

from PySide6.QtMultimedia import QMediaDevices
from PySide6.QtCore import Qt, QTimer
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
    QListWidget,
    QSpinBox,
    QPushButton,
    QSlider,
    QScrollArea,
    QTabWidget,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from interface import TOP, HeaderIcon, IconButton, label
from ide import EDITORS
from reminders import Request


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


class SettingsPage(QScrollArea):
    def __init__(self):
        super().__init__()
        self.setWidgetResizable(True)
        self.setFrameShape(QScrollArea.Shape.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        form = QWidget()
        form.setObjectName("settingsPage")
        self.form = QFormLayout(form)
        self.form.setContentsMargins(13, 15, 13, 15)
        self.form.setVerticalSpacing(12)
        self.form.setHorizontalSpacing(12)
        self.form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        self.setWidget(form)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        # У перенесённых описаний высота зависит от текущего масштаба экрана.
        self.widget().setMinimumHeight(max(self.form.minimumSize().height(),
                                           self.form.heightForWidth(self.viewport().width())))


class Preferences(Window):
    def __init__(self, cfg, parent, tab=0):
        super().__init__("Настройки", parent)
        self.cfg = cfg
        self.widgets = {}
        pages = QTabWidget()
        self.page.addWidget(pages, 1)

        def add_page(name):
            section = SettingsPage()
            pages.addTab(section, name)
            return section.form

        general = add_page("Общие")
        audio = add_page("Голос")
        visual = add_page("Внешний вид")
        code = add_page("Код")
        features = add_page("Модули")
        for key, title in (
            ("contextual", "Реакции на приложение и бездействие"),
            ("smart_memory", "Память проектов и предпочтений"),
            ("objects", "Предметы на рабочем столе"),
            ("vision", "Анализ экрана по разрешению"),
            ("expressive", "Живые движения и реакции на курсор"),
            ("developer", "Инструменты проекта"),
            ("games", "Локальные мини-игры"),
        ):
            self.check(features, key, title)
        hint = label("Отключение модуля сохраняет его данные. Анализ экрана требует отдельного выбора источника.", "hint")
        hint.setWordWrap(True)
        features.addRow(hint)
        editor = QComboBox()
        for key, name in EDITORS.items():
            editor.addItem(name, key)
        editor.setCurrentIndex(max(0, editor.findData(cfg.editor)))
        self.widgets["editor"] = editor
        code.addRow("Редактор", editor)
        self.file(code, "code_directory", "Новые файлы", None)
        self.widgets["code_directory"].setPlaceholderText("Автоматически · MonikaCode")
        hint = label(
            "Можно выбрать редактор на один раз. Например, «Напиши в VS Code калькулятор». "
            "Перед сохранением в VS Code ты увидишь результат. Для правок в открытом файле "
            "сначала сохрани свою версию в редакторе. Моника не запускает созданный код.",
            "hint",
        )
        hint.setWordWrap(True)
        code.addRow(hint)
        self.check(general, "temporary", "Временный диалог · не записывать переписку на диск")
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
        self.check(audio, "microphone_muted", "Отключить микрофон, включая кнопку разговора")
        self.check(audio, "review_dictation", "После диктовки ждать Enter перед отправкой")
        self.check(audio, "wake_enabled", "Слушать обращение «Моника» на этом компьютере")
        muted, wake = self.widgets["microphone_muted"], self.widgets["wake_enabled"]
        muted.toggled.connect(wake.setDisabled)
        wake.setDisabled(muted.isChecked())
        inputs = QComboBox()
        inputs.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        inputs.setMinimumContentsLength(12)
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
            "В сборке голос уже установлен. При запуске из исходников он загрузится в фоне "
            "(429 МБ). Whisper и Vosk обрабатывают звук на компьютере.",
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
        available = self.screen().availableGeometry()
        self.resize(min(565, available.width() - 12), min(660, available.height() - 18))

    def check(self, form, key, text):
        widget = QCheckBox(text)
        widget.setChecked(getattr(self.cfg, key))
        form.addRow(widget)
        self.widgets[key] = widget

    def slider(self, form, key, text, lo, hi, unit):
        line = QHBoxLayout()
        line.setSpacing(8)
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
        line.setSpacing(8)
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


class SearchPage(QWidget):
    def __init__(self, memory, notes=False):
        super().__init__()
        self.memory, self.notes = memory, notes
        box = QVBoxLayout(self)
        self.search = QLineEdit()
        self.search.setClearButtonEnabled(True)
        self.search.setPlaceholderText("Поиск по заметкам" if notes else "Поиск по вопросам и ответам")
        self.search.setAccessibleName(self.search.placeholderText())
        box.addWidget(self.search)
        self.text = QTextEdit()
        self.text.setReadOnly(True)
        box.addWidget(self.text)
        self.more = QPushButton("Загрузить ещё")
        self.more.clicked.connect(self.load_more)
        box.addWidget(self.more)
        self.delay = QTimer(self)
        self.delay.setSingleShot(True)
        self.delay.setInterval(180)
        self.delay.timeout.connect(self.reload)
        self.search.textChanged.connect(lambda: self.delay.start())
        self.search.returnPressed.connect(self.reload)
        self.reload()

    def reload(self):
        self.delay.stop()
        self.before = 2**63 - 1
        self.text.clear()
        self.load_more()

    def load_more(self):
        if self.delay.isActive():
            self.reload()
            return
        query = self.search.text().strip()
        try:
            if self.notes:
                rows = self.memory.note_page(query, 21, self.before)
            else:
                rows = self.memory.recent(21, self.before, query)
        except sqlite3.Error:
            self.text.setPlainText("Не удалось прочитать локальную базу.")
            self.more.hide()
            return
        self.more.setVisible(len(rows) > 20)
        if not rows:
            if not self.text.toPlainText():
                self.text.setPlainText("Совпадений нет." if query else
                    "Заметок пока нет. Напиши «Запомни» и текст." if self.notes else
                    "Здесь появятся завершённые диалоги.")
            return
        rows = rows[:20]
        self.before = rows[-1][0]
        if self.notes:
            entries = "\n\n".join(f"{ts}\n{body}" for _, ts, body in rows)
        else:
            entries = "\n\n".join(f"{ts}\nТы  ·  {q}\nМоника  ·  {a}" for _, ts, q, a in rows)
        bar = self.text.verticalScrollBar()
        offset = bar.value()
        current = self.text.toPlainText()
        self.text.setPlainText((current + "\n\n" + entries).strip())
        bar.setValue(offset)


class TimersPage(QWidget):
    def __init__(self, book, action):
        super().__init__()
        self.book, self.action = book, action
        self.ids = []
        box = QVBoxLayout(self)
        create = QHBoxLayout()
        self.title = QLineEdit()
        self.title.setMaxLength(250)
        self.title.setPlaceholderText("Название таймера")
        self.minutes = QSpinBox()
        self.minutes.setRange(1, 1440)
        self.minutes.setButtonSymbols(QSpinBox.ButtonSymbols.NoButtons)
        self.minutes.setAlignment(Qt.AlignmentFlag.AlignCenter)
        less, more = QPushButton("−"), QPushButton("+")
        for button, text in ((less, "Уменьшить время"), (more, "Увеличить время")):
            button.setAccessibleName(text)
            button.setFixedWidth(32)
            button.setAutoRepeat(True)
        less.clicked.connect(self.minutes.stepDown)
        more.clicked.connect(self.minutes.stepUp)
        self.minutes.setValue(25)
        self.minutes.setSuffix(" мин")
        self.minutes.setAccessibleName("Длительность таймера")
        start = QPushButton("Запустить")
        start.setObjectName("primary")
        start.clicked.connect(self.add_timer)
        self.title.returnPressed.connect(self.add_timer)
        create.addWidget(self.title, 1)
        create.addWidget(less)
        create.addWidget(self.minutes)
        create.addWidget(more)
        create.addWidget(start)
        box.addLayout(create)
        self.list = QListWidget()
        self.list.setObjectName("alarms")
        self.list.setAccessibleName("Таймеры и напоминания")
        self.list.currentRowChanged.connect(self.update_buttons)
        box.addWidget(self.list)
        self.status = label("Напиши в чат «Напомни завтра в 09:00 взять тетрадь».", "hint")
        self.status.setWordWrap(True)
        box.addWidget(self.status)
        buttons = QHBoxLayout()
        self.pause, self.extend, self.cancel = QPushButton("Пауза"), QPushButton("+5 минут"), QPushButton("Отменить")
        self.pause.clicked.connect(lambda: self.change("toggle"))
        self.extend.clicked.connect(lambda: self.change("extend"))
        self.cancel.clicked.connect(lambda: self.change("cancel"))
        for button in (self.pause, self.extend, self.cancel):
            buttons.addWidget(button)
        box.addLayout(buttons)
        self.tick = QTimer(self)
        self.tick.setInterval(1000)
        self.tick.timeout.connect(self.refresh)
        self.refresh()

    def showEvent(self, event):
        super().showEvent(event)
        self.refresh()
        self.tick.start()

    def hideEvent(self, event):
        self.tick.stop()
        super().hideEvent(event)

    def selected(self):
        index = self.list.currentRow()
        if 0 <= index < len(self.ids):
            return next((a for a in self.book.items if a.number == self.ids[index]), None)

    def update_buttons(self):
        item = self.selected()
        for button in (self.pause, self.extend, self.cancel):
            button.setEnabled(item is not None)
        self.pause.setText("Продолжить" if item and item.due is None else "Пауза")

    def refresh(self):
        now = time.time()
        ids = [item.number for item in self.book.items]
        if ids != self.ids:
            current = self.selected()
            self.list.clear()
            self.ids = ids
            self.list.addItems([""] * len(ids))
            if ids:
                self.list.setCurrentRow(ids.index(current.number) if current else 0)
        for i, alarm in enumerate(self.book.items):
            item = self.list.item(i)
            item.setText(alarm.describe(now))
            item.setToolTip(alarm.title)
        self.update_buttons()

    def run(self, request):
        try:
            self.status.setText(self.action(request))
        except (sqlite3.Error, ValueError):
            self.status.setText("Не удалось изменить таймер. Попробуй ещё раз.")
        self.refresh()

    def add_timer(self):
        self.run(Request("start", self.title.text().strip(), self.minutes.value() * 60))
        self.title.clear()

    def change(self, action):
        item = self.selected()
        if item:
            if action == "toggle":
                action = "resume" if item.due is None else "pause"
            self.run(Request(action, number=item.number))


class Journal(Window):
    def __init__(self, memory, parent, alarms=None, action=None, tab=0):
        super().__init__("История и заметки", parent)
        self.tabs = QTabWidget()
        self.page.addWidget(self.tabs)
        self.chats = SearchPage(memory)
        self.notes = SearchPage(memory, notes=True)
        self.text, self.more = self.chats.text, self.chats.more
        self.tabs.addTab(self.chats, "Разговоры")
        self.tabs.addTab(self.notes, "Заметки")
        if alarms is not None:
            self.timers = TimersPage(alarms, action)
            self.tabs.addTab(self.timers, "Таймеры")
        self.tabs.setCurrentIndex(tab)
        self.resize(550, 455)
