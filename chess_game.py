"""Локальные шахматы. a8 имеет индекс 0, белые обозначены заглавными буквами."""
from collections import Counter
from dataclasses import dataclass
from random import choice
from typing import NamedTuple

INITIAL = "rnbqkbnrpppppppp" + "." * 32 + "PPPPPPPPRNBQKBNR"
VALUES = {".": 0, "p": 100, "n": 320, "b": 330, "r": 500, "q": 900, "k": 0}
CORNERS = {0: "q", 7: "k", 56: "Q", 63: "K"}
ADJACENT = ((0, 1), (1, 0), (0, -1), (-1, 0), (1, 1), (1, -1), (-1, 1), (-1, -1))
KNIGHT = ((1, 2), (-1, 2), (1, -2), (-1, -2), (2, 1), (2, -1), (-2, 1), (-2, -1))


def square(i):
    return "abcdefgh"[i % 8] + str(8 - i // 8)


def ray(i, dr, dc):
    r, c = divmod(i, 8)
    while True:
        r, c = r + dr, c + dc
        if not (0 <= r < 8 and 0 <= c < 8):
            return
        yield r * 8 + c


RAYS = tuple(tuple(tuple(ray(i, *d)) for d in ADJACENT) for i in range(64))
JUMPS = tuple(tuple(j for d in KNIGHT if (j := next(ray(i, *d), None)) is not None) for i in range(64))


class Move(NamedTuple):
    start: int
    end: int
    promote: str = ""

    def label(self):
        return square(self.start) + "–" + square(self.end) + self.promote.upper()


@dataclass(frozen=True, slots=True)
class Position:
    board: str = INITIAL
    white: bool = True
    rights: str = "KQkq"
    ep: int = -1
    half: int = 0

    def attacked(self, i, white):
        """Угрозы указанного цвета, включая связанные фигуры и пустые клетки."""
        board = self.board
        knight = "N" if white else "n"
        if any(board[j] == knight for j in JUMPS[i]):
            return True
        for direction, path in enumerate(RAYS[i]):
            for distance, j in enumerate(path):
                piece = board[j]
                if piece == ".":
                    continue
                if piece.isupper() == white:
                    kind = piece.lower()
                    if kind == "q" or kind == ("r" if direction < 4 else "b"):
                        return True
                    if distance == 0 and (kind == "k" or
                            (kind == "p" and direction >= 4 and (j > i) == white)):
                        return True
                break
        return False

    def checked(self, white=None):
        side = self.white if white is None else white
        return self.attacked(self.board.index("K" if side else "k"), not side)

    def pawns(self, i):
        board = self.board
        step = -8 if self.white else 8
        j = i + step
        choices = "qrbn" if j // 8 in (0, 7) else ("",)
        if board[j] == ".":
            for piece in choices:
                yield Move(i, j, piece)
            if i // 8 == (6 if self.white else 1) and board[j + step] == ".":
                yield Move(i, j + step)
        for k in (j - 1, j + 1):
            if k // 8 != j // 8:
                continue
            target = board[k]
            if ((target != "." and target.isupper() != self.white and target.lower() != "k")
                    or (k == self.ep and target == "." and board[k-step] == ("p" if self.white else "P"))):
                for piece in choices:
                    yield Move(i, k, piece)

    def castles(self, i):
        if i != (60 if self.white else 4) or not self.rights or self.checked():
            return
        rook = "R" if self.white else "r"
        for sign, corner in ((1, i + 3), (-1, i - 4)):
            if (CORNERS[corner] in self.rights and self.board[corner] == rook
                    and all(self.board[j] == "." for j in range(i + sign, corner, sign))
                    and not self.attacked(i + sign, not self.white)):
                yield Move(i, i + 2 * sign)

    def candidates(self):
        for i, piece in enumerate(self.board):
            if piece == "." or piece.isupper() != self.white:
                continue
            kind = piece.lower()
            if kind == "p":
                yield from self.pawns(i)
                continue
            if kind == "k":
                yield from self.castles(i)
            if kind == "n":
                paths = ((j,) for j in JUMPS[i])
            else:
                paths = RAYS[i]
                if kind == "b":
                    paths = paths[4:]
                if kind == "r":
                    paths = paths[:4]
            for path in paths:
                for j in path:
                    target = self.board[j]
                    if target != ".":
                        if target.isupper() != self.white and target.lower() != "k":
                            yield Move(i, j)
                        break
                    yield Move(i, j)
                    if kind == "k":
                        break

    def after(self, move):
        i, j, promotion = move
        board = list(self.board)
        kind = board[i].lower()
        rights = self.rights
        reset = kind == "p" or board[j] != "."
        ep = -1
        if kind == "k":
            rights = "".join(c for c in rights if c.isupper() != self.white)
            if abs(j - i) == 2:
                rook = i + 3 if j > i else i - 4
                board[(i+j)//2], board[rook] = board[rook], "."
        if kind == "p":
            if j == self.ep:
                board[j + (8 if self.white else -8)] = "."
            if abs(j - i) == 16:
                ep = (i + j) // 2
        for corner in (i, j):
            if corner in CORNERS:
                rights = rights.replace(CORNERS[corner], "")
        board[j], board[i] = (promotion.upper() if self.white else promotion) or board[i], "."
        return Position("".join(board), not self.white, rights, ep, 0 if reset else self.half + 1)

    def legal(self):
        for move in self.candidates():
            if not self.after(move).checked(self.white):
                yield move

    def key(self, moves):
        ep = self.ep if any(m.end == self.ep and self.board[m.start].lower() == "p" for m in moves) else -1
        return self.board, self.white, self.rights, ep

    def insufficient(self):
        others = [(i, piece.lower()) for i, piece in enumerate(self.board) if piece not in ".kK"]
        if not others:
            return True
        if len(others) == 1 and others[0][1] == "n":
            return True
        return all(p == "b" for _, p in others) and len({(i // 8 + i % 8) % 2 for i, _ in others}) == 1

    def gain(self, move):
        score = VALUES[self.board[move.end].lower()]
        if move.end == self.ep and self.board[move.start].lower() == "p":
            score += 100
        return score + (VALUES[move.promote] - 100 if move.promote else 0)


def opponent(position, stop):
    """Моника выбирает ход с учётом мата, угроз в ответ и контроля центра."""
    best, choices = -100000, []
    for move in position.legal():
        if stop.is_set():
            raise InterruptedError
        child = position.after(move)
        replies = tuple(child.legal())
        score = position.gain(move)
        if not replies:
            score = 100000 if child.checked() else 0
        else:
            score -= max(child.gain(reply) for reply in replies)
            row, col = divmod(move.end, 8)
            score += 14 - abs(2*row - 7) - abs(2*col - 7)
            if child.checked():
                score += 15
            if position.board[move.start].lower() == "k" and abs(move.end - move.start) == 2:
                score += 20
        if score > best:
            best, choices = score, []
        if score == best:
            choices.append(move)
    return choice(choices)


class Chess:
    def __init__(self, position=Position()):
        self.position = position
        self.seen = Counter()
        self.last = None
        self.result = None
        self.reason = ""
        self.update()

    def update(self):
        pos = self.position
        self.moves = tuple(pos.legal())
        key = pos.key(self.moves)
        self.seen[key] += 1
        if not self.moves and pos.checked():
            self.result = "loss" if pos.white else "win"
            self.reason = "Мат"
        elif not self.moves:
            self.result, self.reason = "draw", "Пат"
        elif pos.insufficient():
            self.result, self.reason = "draw", "Мат невозможен"
        elif self.seen[key] >= 3:
            self.result, self.reason = "draw", "Троекратное повторение"
        elif pos.half >= 100:
            self.result, self.reason = "draw", "Правило 50 ходов"

    def play(self, move):
        if self.result or move not in self.moves:
            raise ValueError("Недопустимый ход.")
        self.position = self.position.after(move)
        self.last = move
        self.update()
