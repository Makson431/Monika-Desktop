"""Локальная картотека. Поиск и запись выполняются вне потока интерфейса."""
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import (QCheckBox, QComboBox, QFormLayout, QHBoxLayout, QLineEdit,
                               QListWidget, QPlainTextEdit, QPushButton)
from dialogs import Window
from interface import label
from memory import KINDS
from tasks import Tasks


class MemoryEditor(Window):
    def __init__(self, parent, memory):
        super().__init__("Память Моники", parent)
        self.jobs = Tasks(self)
        self.memory = memory
        self.rows = []
        self.selected = None
        self.offset = 0
        self.resize(555, 600)
        self.query = QLineEdit()
        self.query.setPlaceholderText("Поиск по названию, проекту или тексту")
        self.query.setClearButtonEnabled(True)
        self.filter = QComboBox()
        self.filter.addItem("Все категории", "")
        self.kind = QComboBox()
        for code, name in KINDS.items():
            self.filter.addItem(name, code)
            self.kind.addItem(name, code)
        self.active = QCheckBox("Без завершённых")
        line = QHBoxLayout()
        line.addWidget(self.filter)
        line.addWidget(self.active)
        self.prev, self.next = QPushButton("Назад"), QPushButton("Далее")
        line.addWidget(self.prev)
        line.addWidget(self.next)
        self.page.addWidget(self.query)
        self.page.addLayout(line)
        self.list = QListWidget()
        self.page.addWidget(self.list, 1)
        form = QFormLayout()
        self.title, self.project = QLineEdit(), QLineEdit()
        self.title.setMaxLength(140)
        self.project.setMaxLength(120)
        self.body = QPlainTextEdit()
        self.body.setMaximumHeight(110)
        self.completed = QCheckBox("Завершена")
        line = QHBoxLayout()
        line.addWidget(self.kind)
        line.addWidget(self.completed)
        form.addRow("Категория", line)
        form.addRow("Название", self.title)
        form.addRow("Проект", self.project)
        form.addRow("Описание", self.body)
        self.page.addLayout(form)
        self.hint = label("Записывай только то, что можно использовать в будущих ответах.", "hint")
        self.hint.setWordWrap(True)
        self.page.addWidget(self.hint)
        line = QHBoxLayout()
        new, self.delete, self.save = QPushButton("Новая запись"), QPushButton("Удалить"), QPushButton("Сохранить")
        self.save.setObjectName("primary")
        for button in (new, self.delete, self.save):
            button.setAutoDefault(False)
            line.addWidget(button)
        self.page.addLayout(line)
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self.reload)
        self.query.textChanged.connect(self.search)
        self.active.toggled.connect(self.search)
        self.filter.currentIndexChanged.connect(self.search)
        self.kind.currentIndexChanged.connect(lambda: self.completed.setVisible(self.kind.currentData() == "task"))
        self.list.currentRowChanged.connect(self.select)
        new.clicked.connect(lambda: self.select(-1))
        self.prev.clicked.connect(lambda: self.page_by(-25))
        self.next.clicked.connect(lambda: self.page_by(25))
        self.delete.clicked.connect(self.remove)
        self.save.clicked.connect(self.write)
        self.select(-1)
        self.reload()

    def search(self):
        self.offset = 0
        self.timer.start(180)

    def page_by(self, count):
        self.offset = max(0, self.offset + count)
        self.reload()

    def reload(self):
        args = (self.query.text(), self.filter.currentData(), self.active.isChecked(), 26, self.offset)
        self.jobs.run("read", lambda stop: self.memory.records(*args), self.loaded, self.error)

    def loaded(self, rows):
        self.list.clear()
        self.rows = rows[:25]
        self.prev.setEnabled(self.offset > 0)
        self.next.setEnabled(len(rows) > 25)
        for row in self.rows:
            state = "✓ " if row.done else ""
            self.list.addItem(f"{state}{KINDS[row.kind]}  ·  {row.title}  {row.project}")

    def select(self, index):
        self.selected = item = self.rows[index] if index >= 0 else None
        if not item:
            self.list.setCurrentRow(-1)
        self.title.setText(item.title if item else "")
        self.project.setText(item.project if item else "")
        self.body.setPlainText(item.body if item else "")
        self.kind.setCurrentIndex(self.kind.findData(item.kind if item else self.filter.currentData() or "project"))
        self.completed.setVisible(self.kind.currentData() == "task")
        self.completed.setChecked(bool(item and item.done))
        self.delete.setEnabled(bool(item))
        self.delete.setText("Удалить")
        self.save.setText("Сохранить" if item else "Добавить")

    def remove(self):
        if self.delete.text() == "Удалить":
            self.delete.setText("Точно удалить?")
            return
        item = self.selected
        self.submit(lambda stop: self.memory.forget(item))

    def write(self):
        args = (self.kind.currentData(), self.title.text(), self.body.toPlainText(),
                self.project.text(), self.completed.isChecked(), self.selected)
        self.submit(lambda stop: self.memory.remember(*args))

    def submit(self, job):
        self.save.setEnabled(False)
        self.delete.setEnabled(False)
        self.jobs.run("write", job, self.saved, self.error)

    def error(self, exc):
        self.hint.setText(str(exc)[:180])
        self.save.setEnabled(True)
        self.delete.setEnabled(bool(self.selected))

    def saved(self, result):
        self.select(-1)
        self.save.setEnabled(True)
        self.hint.setText("Готово.")
        self.offset = 0
        self.reload()
