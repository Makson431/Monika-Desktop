"""Игровое меню MONIKA.EXE. Таймеры принадлежат окну, ход шахматного соперника — пулу."""
from PySide6.QtCore import QObject, QThreadPool, Qt, QTimer, Signal
from PySide6.QtWidgets import QComboBox, QGridLayout, QHBoxLayout, QPushButton

from chess_game import Chess, opponent, square
from dialogs import Window
from emotions import Emotion
from games import Grid, Mines, Quiz, RPS, Sequence, TITLES
from interface import label
from movement import State
from tasks import Tasks

FACTORY = {"chess": Chess, "grid": Grid, "mines": Mines, "quiz": Quiz, "rps": RPS, "sequence": Sequence}
PIECES = dict(zip("KQRBNPkqrbnp.", "♔♕♖♗♘♙♚♛♜♝♞♟ "))
PIECE_NAMES = dict(zip("kqrbnp", ("король", "ферзь", "ладья", "слон", "конь", "пешка")))
RESULT = {"win": ("Твоя победа! Отличная партия.", Emotion.HAPPY, State.WAVE),
          "draw": ("Ничья. Думаем одинаково?", Emotion.SURPRISED, State.THINK),
          "loss": ("В этот раз я выиграла. Сыграем ещё?", Emotion.LAUGHING, State.SIT)}
CENTER = Qt.AlignmentFlag.AlignCenter


class Scores(QObject):
    """Отложенные записи переживают закрытие игрового окна и выполняются по очереди."""
    changed = Signal(str, str)

    def __init__(self, parent, memory):
        super().__init__(parent)
        self.memory = memory
        self.queue = QThreadPool(self)
        self.queue.setMaxThreadCount(1)

    def update(self, game, result=None):
        def save():
            try:
                w, l, d = self.memory.game_stats(game, result)
                text = f"Побед {w}     Поражений {l}     Ничьих {d}"
            except Exception:
                text = "Счёт не сохранён. Проверь доступ к базе."
            try:
                self.changed.emit(game, text)
            except RuntimeError:
                pass  # приложение закрыто
        self.queue.start(save)


def button(text, fn):
    btn = QPushButton(text)
    btn.setAutoDefault(False)
    btn.clicked.connect(fn)
    return btn


class GameWindow(Window):
    def __init__(self, parent, key, scores, art, react):
        super().__init__(TITLES[key], parent)
        self.key, self.scores, self.art, self.react = key, scores, art, react
        self.jobs = Tasks(self)
        self.page.setSpacing(8)
        self.setMinimumWidth(min(470, self.screen().availableGeometry().width() - 12))
        row = QHBoxLayout()
        self.face = label("", "face")
        self.face.setFixedSize(60, 65)
        self.face.setAlignment(CENTER)
        self.message = label("", "gamePrompt")
        self.message.setWordWrap(True)
        self.message.setMinimumWidth(250)
        row.addWidget(self.face)
        row.addWidget(self.message, 1)
        self.page.addLayout(row)
        self.info = label("", "hint")
        self.info.setWordWrap(True)
        self.info.setAlignment(CENTER)
        self.page.addWidget(self.info)
        self.board = QGridLayout()
        self.board.setSpacing(2 if key in ("mines", "chess") else 7)
        self.board.setAlignment(CENTER)
        self.page.addLayout(self.board, 1)
        self.cells = []
        self.build()
        if key == "chess":
            line = QHBoxLayout()
            line.addStretch()
            line.addWidget(label("Превращение пешки", "hint"))
            self.promote = QComboBox()
            for piece in "qrbn":
                self.promote.addItem(PIECE_NAMES[piece].capitalize(), piece)
            line.addWidget(self.promote)
            line.addStretch()
            self.page.addLayout(line)
        self.stats = label("Загружаю статистику…", "hint")
        self.stats.setAlignment(CENTER)
        self.page.addWidget(self.stats)
        self.scores.changed.connect(self.show_stats)
        self.scores.update(key)
        buttons = QHBoxLayout()
        buttons.addWidget(button("Закрыть", self.reject))
        buttons.addStretch()
        self.restart = button("Новая партия", self.reset)
        self.restart.setObjectName("primary")
        buttons.addWidget(self.restart)
        self.page.addLayout(buttons)
        self.flash = QTimer(self)
        self.flash.setSingleShot(True)
        self.flash.timeout.connect(self.step)
        self.finished.connect(self.flash.stop)
        self.reset()

    def show_stats(self, key, text):
        if key == self.key:
            self.stats.setText(text)

    def portrait(self, mood):
        pic = self.art.select(mood, State.IDLE, 0, 0, False)
        self.face.setPixmap(pic.scaled(self.face.size(), Qt.AspectRatioMode.KeepAspectRatio,
                                        Qt.TransformationMode.SmoothTransformation))

    def build(self):
        count, cols = {"chess": (64, 8), "mines": (64, 8), "grid": (9, 3),
                       "quiz": (4, 1), "rps": (3, 3), "sequence": (4, 2)}[self.key]
        height = self.screen().availableGeometry().height()
        size = min(50, max(24, (height - (325 if self.key == "chess" else 275)) // 8))
        if self.key == "chess":
            for i in range(8):
                self.board.addWidget(label(str(8-i), "meta"), i, 0)
                self.board.addWidget(label("abcdefgh"[i], "meta"), 8, i+1, CENTER)
        for i in range(count):
            cell = button("", lambda checked=False, n=i: self.play(n))
            cell.setObjectName("gameCell")
            cell.setProperty("mode", self.key)
            if self.key == "mines":
                cell.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
                cell.customContextMenuRequested.connect(lambda point, n=i: self.flag(n))
                cell.setAccessibleName("Клетка " + square(i))
            if cols == 8:
                cell.setFixedSize(size, size)
                cell.setProperty("tile", "light" if (i // 8 + i) % 2 == 0 else "dark")
                if self.key == "chess":
                    cell.setStyleSheet("font-size: %dpx;" % int(size * .72))
            elif self.key == "grid":
                edge = min(110, max(54, (height - 280) // 3))
                cell.setFixedSize(edge, edge)
            elif self.key == "quiz":
                cell.setMinimumSize(320, 43)
            elif self.key == "sequence":
                cell.setFixedSize(154, 90)
                cell.setProperty("pad", str(i))
            else:
                cell.setMinimumSize(110, 75)
            self.cells.append(cell)
            self.board.addWidget(cell, i // cols, i % cols + int(self.key == "chess"))

    def cell(self, i, text, tag=""):
        b = self.cells[i]
        b.setText(text)
        if b.property("mark") != tag:
            b.setProperty("mark", tag)
            b.style().unpolish(b)
            b.style().polish(b)
            b.update()

    def reset(self):
        self.jobs.cancel("turn")
        self.flash.stop()
        self.selected = None
        self.ended = self.showing = False
        self.game = FACTORY[self.key]()
        self.portrait(Emotion.CALM)
        self.refresh()
        if self.key == "sequence":
            self.demonstrate()

    def flag(self, i):
        if not self.ended:
            self.game.mark(i)
            self.refresh()

    def play(self, i):
        if self.ended or self.showing:
            return
        if self.key == "chess":
            self.chess_turn(i)
            return
        next_round = self.game.play(i)
        self.refresh()
        if next_round:
            self.demonstrate()

    def refresh(self):
        g = self.game
        prompt, info = "", ""
        if self.key == "chess":
            prompt, info = self.draw_chess()
        elif self.key == "mines":
            prompt = "Открой все безопасные клетки. Правая кнопка ставит флажок."
            info = f"Осталось флажков {g.count - len(g.flags)}    ·    Открыто {len(g.open)} из {64 - g.count}"
            for i in range(64):
                if g.result and i in g.mines:
                    self.cell(i, "✹", "ok" if i in g.flags else "bad")
                elif i in g.flags:
                    self.cell(i, "⚑", "bad" if g.result else "target")
                elif i in g.open:
                    self.cell(i, str(g.number(i) or ""), "open" if not g.number(i) else "number")
                else:
                    self.cell(i, "")
        elif self.key == "grid":
            prompt = "Ты играешь крестиками. Я отвечаю ноликами."
            info = "Собери три знака в ряд."
            for i, value in enumerate(g.board):
                self.cell(i, value, "target" if value == "X" else "")
        elif self.key == "quiz":
            prompt = f"{min(g.index+1, g.rounds)} / {g.rounds}   {g.question}"
            info = f"{g.previous or 'Нужно 3 верных ответа.'}   ·   Счёт {g.score} из {g.rounds}"
            for i, value in enumerate(g.answers):
                self.cell(i, value, "ok" if g.result and value == g.correct else "")
        elif self.key == "rps":
            prompt = g.previous or "До трёх побед. Я уже сделала свой выбор!"
            info = f"Ты   {g.player}   —   {g.monika}   Моника"
            for i, value in enumerate(g.names):
                self.cell(i, value)
        else:
            prompt = "Запоминай порядок…" if self.showing else "Повтори мою последовательность."
            info = f"Длина {len(g.pattern)} из {g.goal}    ·    Введено {g.index}"
            if g.result:
                info = "Порядок    " + "   →   ".join(str(i+1) for i in g.pattern)
            for i in range(4):
                self.cell(i, str(i+1))
        if g.result:
            prompt = RESULT[g.result][0]
            if g.result == "loss" and self.key in ("sequence", "quiz", "mines"):
                prompt = "Почти получилось. Попробуем ещё раз?"
            if not self.ended:
                self.ended = True
                self.scores.update(self.key, g.result)
                _, mood, state = RESULT[g.result]
                if g.result == "loss" and self.key in ("sequence", "quiz", "mines"):
                    mood, state = Emotion.SAD, State.THINK
                self.portrait(mood)
                self.react(mood, state)
        self.message.setText(prompt)
        self.info.setText(info)

    def demonstrate(self):
        self.showing = True
        self.phase = 0
        self.refresh()
        self.flash.start(700)

    def step(self):
        if not self.showing:
            return
        pattern = self.game.pattern
        if self.phase >= len(pattern) * 2:
            self.showing = False
            self.refresh()
            return
        i = pattern[self.phase//2]
        on = self.phase % 2 == 0
        self.cell(i, str(i+1), "flash" if on else "")
        self.info.setText(f"Шаг {self.phase//2+1} из {len(pattern)}")
        self.phase += 1
        self.flash.start(510 if on else 210)

    def draw_chess(self):
        g = self.game
        targets = {m.end for m in g.moves if m.start == self.selected}
        for i, piece in enumerate(g.position.board):
            tag = ""
            if i in targets:
                tag = "target"
            elif i == self.selected:
                tag = "chosen"
            elif g.last and i in (g.last.start, g.last.end):
                tag = "last"
            if piece == ("K" if g.position.white else "k") and g.position.checked():
                tag = "bad"
            self.cell(i, "·" if piece == "." and i in targets else PIECES[piece], tag)
            name = PIECE_NAMES.get(piece.lower(), "")
            if name:
                name += " · " + ("белые" if piece.isupper() else "чёрные")
            self.cells[i].setAccessibleName(square(i) + " " + name)
            self.cells[i].setToolTip(square(i) + "  " + name)
        info = g.last.label() if g.last else "Выбери фигуру и клетку назначения."
        if g.reason:
            info += "   ·   " + g.reason
        elif g.position.checked():
            info += "   ·   Шах"
        return ("Твой ход. Ты играешь белыми." if g.position.white else "Обдумываю ход…"), info

    def chess_turn(self, i):
        g = self.game
        if not g.position.white:
            return
        move = next((m for m in g.moves if m.start == self.selected and m.end == i and
                     (not m.promote or m.promote == self.promote.currentData())), None)
        if not move:
            self.selected = i if self.selected != i and g.position.board[i].isupper() else None
            self.refresh()
            return
        self.selected = None
        g.play(move)
        self.refresh()
        if not g.result:
            position = g.position

            def answer(reply):
                if g is self.game and g.position is position:
                    g.play(reply)
                    self.refresh()
            self.jobs.run("turn", lambda stop: opponent(position, stop), answer,
                          lambda exc: self.info.setText("Не удалось выбрать ход. Начни новую партию."))
