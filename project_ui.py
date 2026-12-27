"""Локальная рабочая область проекта. Чтение, генерация и запись разделены."""
from pathlib import Path
from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QTextCursor
from PySide6.QtWidgets import (QComboBox, QDialog, QFileDialog, QHBoxLayout, QLineEdit,
                               QPlainTextEdit, QPushButton, QSplitter, QTabWidget, QTreeWidget,
                               QTreeWidgetItem, QVBoxLayout, QWidget)

from dialogs import Window
from file_editor import DiffColors, commit_changes
from ide import git_status, open_symbol, open_vscode
from interface import label
from project_edits import explain, propose
from project_index import Project
from tasks import Tasks

ROLE = Qt.ItemDataRole.UserRole
CHECK = Qt.CheckState.Checked


def button(text, fn, primary=False):
    b = QPushButton(text)
    b.setAutoDefault(False)
    if primary:
        b.setObjectName("primary")
    b.clicked.connect(fn)
    return b


def viewer():
    text = QPlainTextEdit()
    text.setReadOnly(True)
    text.setObjectName("codeView")
    text.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
    return text


class ReviewBatch(Window):
    def __init__(self, parent, changes, undo):
        super().__init__("Отмена изменений" if undo else "Проверка изменений", parent)
        self.resize(min(890, self.screen().availableSize().width() - 12),
                    min(630, self.screen().availableSize().height() - 16))
        tabs = QTabWidget()
        self.page.addWidget(tabs, 1)
        self.colors = []
        for change in changes:
            page = QWidget()
            box = QVBoxLayout(page)
            box.addWidget(label(change.name, "hint"))
            text = viewer()
            text.setPlainText(change.diff())
            self.colors.append(DiffColors(text.document()))
            box.addWidget(text)
            tabs.addTab(page, Path(change.name).name)
        line = QHBoxLayout()
        line.addWidget(label(f"Файлов в наборе · {len(changes)}", "hint"), 1)
        line.addWidget(button("Закрыть", self.reject))
        line.addWidget(button("Вернуть файлы" if undo else "Применить все", self.accept, True))
        self.page.addLayout(line)


class ProjectWindow(Window):
    def __init__(self, parent, undo):
        super().__init__("Проект", parent)
        self.jobs = Tasks(self)
        self.undo = undo
        self.project = None
        self.chosen = {}
        self.busy = self.writing = False
        area = self.screen().availableGeometry()
        self.resize(min(970, area.width() - 12), min(710, area.height() - 16))
        self.folder = button("Выбрать папку…", self.choose)
        self.refresh = button("Обновить", self.reload)
        self.git = button("Статус Git", self.status)
        self.ide = button("Открыть в VS Code", self.open_editor)
        self.revert = button("Отменить правку", self.undo_last)
        top = QHBoxLayout()
        for w in (self.folder, self.refresh, self.git, self.ide, self.revert):
            top.addWidget(w)
        self.page.addLayout(top)
        self.info = label("Выбери папку проекта. Файлы с ключами и ссылки не индексируются.", "hint")
        self.info.setWordWrap(True)
        self.page.addWidget(self.info)
        split = QSplitter()
        side = QWidget()
        left = QVBoxLayout(side)
        left.setContentsMargins(0, 0, 0, 0)
        self.search = QLineEdit()
        self.search.setPlaceholderText("Файл, функция или класс…")
        self.search.setClearButtonEnabled(True)
        self.debounce = QTimer(self)
        self.debounce.setSingleShot(True)
        self.debounce.timeout.connect(self.filter)
        self.search.textChanged.connect(lambda: self.debounce.start(180))
        left.addWidget(self.search)
        self.tree = QTreeWidget()
        self.tree.setHeaderHidden(True)
        self.tree.setUniformRowHeights(True)
        self.tree.currentItemChanged.connect(self.inspect)
        self.tree.itemChanged.connect(self.select)
        self.tree.itemExpanded.connect(self.expand_file)
        left.addWidget(self.tree)
        self.reset = button("Снять отметки", self.clear_selection)
        left.addWidget(self.reset)
        split.addWidget(side)
        self.output = viewer()
        self.output.setPlaceholderText("Выбери файл для просмотра. Для правок отметь до пяти файлов или отдельных определений.")
        split.addWidget(self.output)
        split.setSizes([325, 595])
        self.page.addWidget(split, 1)
        self.prompt = QPlainTextEdit()
        self.prompt.setMaximumHeight(94)
        self.prompt.setPlaceholderText("Опиши задачу или вставь traceback без паролей и токенов…")
        self.page.addWidget(self.prompt)
        line = QHBoxLayout()
        self.mode = QComboBox()
        self.mode.addItem("Объяснить код или traceback", "explain")
        self.mode.addItem("Рефакторинг Python", "edit")
        self.mode.addItem("Тесты unittest", "test")
        self.run = button("Подготовить", self.generate, True)
        self.cancel = button("Остановить", self.stop)
        line.addWidget(self.mode, 1)
        line.addWidget(self.cancel)
        line.addWidget(self.run)
        self.page.addLayout(line)
        self.notice = label("Изменения требуют подтверждения. Код не запускается.", "hint")
        self.notice.setWordWrap(True)
        self.page.addWidget(self.notice)
        self.enable()

    def enable(self):
        for w in (self.refresh, self.git, self.ide, self.tree, self.run, self.mode, self.reset, self.search):
            w.setEnabled(self.project is not None and not self.busy)
        self.folder.setEnabled(not self.busy)
        self.cancel.setEnabled(self.busy and not self.writing)
        self.revert.setEnabled(bool(self.project and self.undo and self.undo[-1][0] == self.project.root
                                    and not self.busy))

    def reject(self):
        if not self.writing:
            super().reject()

    def stop(self):
        if not self.writing:
            self.jobs.cancel("work")
            self.finish("Остановлено.")

    def finish(self, text=""):
        self.writing = self.busy = False
        self.enable()
        self.notice.setText(text[:350])

    def work(self, message, fn, done):
        self.jobs.cancel("preview")
        self.busy = True
        self.enable()
        self.notice.setText(message)
        self.jobs.run("work", fn, done, lambda exc: self.finish(str(exc)))

    def choose(self):
        folder = QFileDialog.getExistingDirectory(self, "Выбери корень проекта", "",
                    QFileDialog.Option.ShowDirsOnly | QFileDialog.Option.DontUseNativeDialog)
        if folder:
            self.load(folder)

    def reload(self):
        self.load(self.project.root)

    def load(self, root):
        self.work("Индексирую исходники…", lambda stop: Project(root, stop), self.loaded)

    def loaded(self, project):
        self.project = project
        self.info.setText(project.summary())
        self.info.setToolTip(str(project.root))
        self.chosen.clear()
        self.search.clear()
        self.output.setPlainText(str(project.root) + "\n\n" + "\n".join(
            f"{f.name}    {f.lines} стр.    {f.problem}" for f in project.files.values()))
        self.filter()
        self.finish("Для изменений отметь файлы или определения. Вычисления выполняются локально.")

    def filter(self):
        if not self.project:
            return
        self.debounce.stop()
        self.tree.blockSignals(True)
        self.tree.clear()
        self.nodes = {}
        count = 0
        query = self.search.text().strip()
        for name, sym in self.project.search(query):
            if count >= 500:
                break
            self.insert(self.tree, name, sym)
            count += 1
        self.tree.blockSignals(False)
        self.reset.setText(f"Снять отметки · {len(self.chosen)}")
        if count == 500:
            self.notice.setText("Показано 500 совпадений. Уточни поиск.")

    def insert(self, parent, name, sym):
        title = name if not sym else f"{sym.name}  ·  {name}:{sym.start}"
        node = QTreeWidgetItem(parent, [title])
        node.setToolTip(0, title if not sym else f"{sym.kind} · {title}")
        node.setData(0, ROLE, (name, sym))
        self.nodes.setdefault(name, []).append(node)
        if not sym and self.project.files[name].symbols and not self.search.text().strip():
            node.setChildIndicatorPolicy(QTreeWidgetItem.ChildIndicatorPolicy.ShowIndicator)
        node.setCheckState(0, CHECK if (name in self.chosen and self.chosen[name] == sym) else Qt.CheckState.Unchecked)

    def expand_file(self, item):
        name, sym = item.data(0, ROLE)
        if sym or item.childCount():
            return
        self.tree.blockSignals(True)
        for definition in self.project.files[name].symbols:
            self.insert(item, name, definition)
        self.tree.blockSignals(False)

    def select(self, item, column):
        name, sym = item.data(0, ROLE)
        if item.checkState(0) == CHECK:
            if len(self.chosen) >= 5 and name not in self.chosen:
                item.setCheckState(0, Qt.CheckState.Unchecked)
                self.notice.setText("Можно выбрать до пяти файлов.")
                return
            self.chosen[name] = sym
            self.tree.blockSignals(True)
            for other in self.nodes[name]:
                if other is not item:
                    other.setCheckState(0, Qt.CheckState.Unchecked)
            self.tree.blockSignals(False)
        elif self.chosen.get(name) == sym:
            self.chosen.pop(name, None)
        self.reset.setText(f"Снять отметки · {len(self.chosen)}")

    def clear_selection(self):
        self.chosen.clear()
        self.filter()

    def inspect(self, item, *_):
        if not item or self.busy:
            return
        name, sym = item.data(0, ROLE)
        project = self.project

        def show(doc):
            self.output.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
            self.output.setPlainText(doc.text)
            if sym:
                cursor = QTextCursor(self.output.document().findBlockByNumber(sym.start - 1))
                cursor.select(QTextCursor.SelectionType.LineUnderCursor)
                self.output.setTextCursor(cursor)
                self.output.centerCursor()
            self.notice.setText(project.files[name].problem or name)
        self.jobs.run("preview", lambda stop: project.load(name), show, lambda exc: self.notice.setText(str(exc)))

    def show_text(self, text):
        self.output.setLineWrapMode(QPlainTextEdit.LineWrapMode.WidgetWidth)
        self.output.setPlainText(text)
        self.finish("Готово.")

    def status(self):
        root = self.project.root
        self.work("Читаю статус Git…", lambda stop: git_status(root), self.show_text)

    def open_editor(self):
        item = self.tree.currentItem()
        project = self.project
        selection = item.data(0, ROLE) if item else None

        def launch(stop):
            if selection:
                name, sym = selection
                open_symbol(project.load(name).path, sym.start if sym else 1)
            else:
                open_vscode(project.root)
        self.work("Открываю VS Code…", launch, lambda _: self.finish("Готово."))

    def generate(self):
        selected = tuple(self.chosen.items())
        text = self.prompt.toPlainText().strip()
        mode = self.mode.currentData()
        project = self.project
        if mode == "explain":
            if not selected and self.tree.currentItem():
                selected = (self.tree.currentItem().data(0, ROLE),)
            if not text and not selected:
                self.notice.setText("Опиши проблему или выбери файл.")
                return
            text = text or "Объясни выделенный код."
            self.work("Разбираю вопрос…", lambda stop: explain(project, text, selected, stop), self.show_text)
        elif not selected or (mode == "edit" and not text):
            self.notice.setText("Отметь исходники галочками и опиши правку.")
        else:
            self.work("Подготовка предложений в Ollama…",
                      lambda stop: propose(project, selected, text, stop, testing=mode == "test"),
                      self.review)

    def undo_last(self):
        if self.undo and self.undo[-1][0] == self.project.root:
            self.review(self.undo[-1][1], True)

    def review(self, changes, undo=False):
        self.finish()
        if not changes:
            self.notice.setText("Изменений нет.")
            return
        dialog = ReviewBatch(self, changes, undo)
        accepted = dialog.exec() == QDialog.DialogCode.Accepted
        dialog.deleteLater()
        if not accepted:
            self.finish("Запись отменена.")
            return
        root = self.project.root

        def committed(reverse):
            if undo:
                self.undo.pop()
            else:
                self.undo.append((root, reverse))
            self.writing = False
            self.reload()
        self.writing = True
        self.work("Сохраняю файлы…", lambda stop: commit_changes(root, changes), committed)
