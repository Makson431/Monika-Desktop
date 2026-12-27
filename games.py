"""Игры не обращаются к модели и не зависят от Qt."""
import random
from collections import deque
from functools import lru_cache

TITLES = {"chess": "Шахматы", "grid": "Крестики-нолики", "mines": "Сапёр",
          "quiz": "Викторина", "rps": "Камень, ножницы, бумага", "sequence": "Запомни последовательность"}
LINES = ((0, 1, 2), (3, 4, 5), (6, 7, 8), (0, 3, 6), (1, 4, 7), (2, 5, 8), (0, 4, 8), (2, 4, 6))


def outcome(board):
    for a, b, c in LINES:
        if board[a] and board[a] == board[b] == board[c]:
            return "win" if board[a] == "X" else "loss"
    return None if "" in board else "draw"


def place(board, index, mark):
    return board[:index] + (mark,) + board[index+1:]


@lru_cache(maxsize=6000)
def minimax(board, turn):
    result = outcome(board)
    if result:
        return {"win": -1, "loss": 1, "draw": 0}[result] * (1 + board.count(""))
    other = "O" if turn == "X" else "X"
    choose = max if turn == "O" else min
    return choose(minimax(place(board, i, turn), other) for i, v in enumerate(board) if not v)


class Grid:
    def __init__(self):
        self.board = ("",) * 9
        self.result = None

    def play(self, i):
        if self.result or not 0 <= i < 9 or self.board[i]:
            return
        self.board = place(self.board, i, "X")
        if not outcome(self.board):
            answers = [place(self.board, j, "O") for j, v in enumerate(self.board) if not v]
            random.shuffle(answers)
            self.board = max(answers, key=lambda move: minimax(move, "X"))
        self.result = outcome(self.board)


def neighbours(i):
    row, col = divmod(i, 8)
    return {r * 8 + c for r in range(max(0, row-1), min(row+2, 8))
            for c in range(max(0, col-1), min(col+2, 8)) if (r, c) != (row, col)}


NEAR = tuple(neighbours(i) for i in range(64))


class Mines:
    count = 10

    def __init__(self):
        self.mines = set()
        self.open = set()
        self.flags = set()
        self.result = None

    def mark(self, i):
        if self.result or not 0 <= i < 64 or i in self.open:
            return
        if i in self.flags:
            self.flags.remove(i)
        elif len(self.flags) < self.count:
            self.flags.add(i)

    def number(self, i):
        return len(NEAR[i] & self.mines)

    def play(self, i):
        if self.result or not 0 <= i < 64 or i in self.flags:
            return
        if not self.mines:
            possible = sorted(set(range(64)) - {i} - NEAR[i])
            self.mines = set(random.sample(possible, self.count))
        todo = deque([i])
        if i in self.open and self.number(i) == len(self.flags & NEAR[i]):
            todo.extend(NEAR[i])
        while todo:
            cell = todo.popleft()
            if cell in self.flags or cell in self.open:
                continue
            if cell in self.mines:
                self.result = "loss"
                return
            self.open.add(cell)
            if not self.number(cell):
                todo.extend(NEAR[cell] - self.open)
        if len(self.open) == 64 - self.count:
            self.result = "win"


QUESTIONS = (
    ("Кто написал «Мастера и Маргариту»?", "М. Булгаков", "А. Чехов", "И. Тургенев", "Ф. Достоевский"),
    ("В каком городе происходит действие «Преступления и наказания»?",
     "Санкт-Петербург", "Москва", "Казань", "Тверь"),
    ("Кто написал «Маленького принца»?", "Сент-Экзюпери", "Жюль Верн", "Виктор Гюго", "Александр Дюма"),
    ("Как называют повтор начальных слов в соседних строках?", "Анафора", "Эпифора", "Гипербола", "Метафора"),
    ("Сколько строк в классическом сонете?", "14", "16", "12", "8"),
    ("Какой тип данных в Python неизменяемый?", "tuple", "list", "set", "dict"),
    ("Чему равно 2 ** 3 в Python?", "8", "6", "5", "9"),
    ("Что вернёт len('Моника') в Python 3?", "6", "12", "5", "7"),
    ("Какое слово объявляет функцию в Python?", "def", "fn", "func", "function"),
    ("Сколько бит в одном октете?", "8", "4", "16", "32"),
    ("Какая планета ближе всего к Солнцу?", "Меркурий", "Венера", "Марс", "Земля"),
    ("Какой знак повышает ноту на полтона?", "Диез", "Бемоль", "Бекар", "Акцент"),
    ("В каком слове правильно выделена ударная гласная?", "звонИт", "тортЫ",
     "красивЕе", "дОговор"),
    ("Что измеряют в герцах?", "Частоту", "Заряд", "Энергию", "Силу"),
    ("Сколько граней у куба?", "6", "8", "12", "4"),
)


class Quiz:
    rounds = 5

    def __init__(self):
        self.questions = random.sample(QUESTIONS, self.rounds)
        self.index = self.score = 0
        self.result = None
        self.previous = ""
        self.start()

    def start(self):
        self.question, *self.answers = self.questions[self.index]
        self.correct = self.answers[0]
        random.shuffle(self.answers)

    def play(self, i):
        if self.result or not 0 <= i < 4:
            return
        if self.answers[i] == self.correct:
            self.score += 1
            self.previous = "Верно!"
        else:
            self.previous = "Правильный ответ — " + self.correct
        self.index += 1
        if self.index == self.rounds:
            self.result = "win" if self.score >= 3 else "loss"
        else:
            self.start()


class RPS:
    names = ("Камень", "Ножницы", "Бумага")

    def __init__(self):
        self.player = self.monika = 0
        self.result = None
        self.next = random.randrange(3)
        self.previous = ""

    def play(self, i):
        if self.result or not 0 <= i < 3:
            return
        reply = self.next
        self.next = random.randrange(3)
        self.previous = f"Твой выбор — {self.names[i].lower()}. Мой — {self.names[reply].lower()}."
        if i == reply:
            self.previous += " Ничья."
        elif (reply - i) % 3 == 1:
            self.player += 1
        else:
            self.monika += 1
        if max(self.player, self.monika) == 3:
            self.result = "win" if self.player == 3 else "loss"


class Sequence:
    goal = 7

    def __init__(self):
        self.pattern = [random.randrange(4) for _ in range(3)]
        self.index = 0
        self.result = None

    def play(self, i):
        """True — начался следующий раунд и нужно показать новую серию."""
        if self.result or not 0 <= i < 4:
            return False
        if i != self.pattern[self.index]:
            self.result = "loss"
            return False
        self.index += 1
        if self.index == len(self.pattern):
            if self.index == self.goal:
                self.result = "win"
            else:
                self.pattern.append(random.randrange(4))
                self.index = 0
                return True
        return False
