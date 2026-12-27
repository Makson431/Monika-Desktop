import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import Mock

from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import QApplication
from PySide6.QtTest import QTest
from chess_game import Chess, Position, Move, opponent, square
from games import Grid, Mines, NEAR, Quiz, RPS, Sequence, TITLES, minimax
from games_ui import GameWindow, Scores
from memory import Memory


def sq(label):
    return "abcdefgh".index(label[0]) + (8 - int(label[1])) * 8


def position(pieces, **kwargs):
    board = ["."] * 64
    for notation in pieces.split():
        board[sq(notation[1:])] = notation[0]
    return Position("".join(board), **kwargs)


def move(text):
    return Move(sq(text[:2]), sq(text[2:4]), text[4:])


def perft(p, depth):
    if depth == 1:
        return len(tuple(p.legal()))
    return sum(perft(p.after(m), depth-1) for m in p.legal())


class ChessRules(unittest.TestCase):
    def test_move_counts(self):
        for i in range(64):
            self.assertEqual(sq(square(i)), i)
        self.assertEqual([perft(Position(), n) for n in (1, 2, 3)], [20, 400, 8902])
        special = position("Ka5 Pb5 rh5 kh4 pc7 pd6 pf4 Pe2 Pg2 Rb4")
        self.assertEqual([perft(special, n) for n in (1, 2, 3)], [14, 191, 2812])

    def test_castle_rook_and_check(self):
        p = position("Ke1 Ra1 Rh1 ke8 rf8")
        self.assertNotIn(move("e1g1"), p.legal())
        self.assertIn(move("e1c1"), p.legal())
        after = p.after(move("e1c1"))
        self.assertEqual(after.board[56:], "..KR...R")
        self.assertEqual(after.rights, "kq")
        self.assertNotIn(move("e1c1"), position("Ke1 Ra1 ke8 re7").legal())
        self.assertNotIn(move("e1c1"), position("Ke1 Ra1 ke8 rc7").legal())

    def test_ep_and_promotion(self):
        p = position("Ke1 ke8 Pe5 pd5", ep=sq("d6"))
        self.assertIn(move("e5d6"), p.legal())
        self.assertEqual(p.after(move("e5d6")).board[sq("d5")], ".")
        pinned = position("Ke1 ka8 re8 Pe5 pd5", ep=sq("d6"))
        self.assertNotIn(move("e5d6"), pinned.legal())
        self.assertEqual(pinned.key(pinned.legal())[-1], -1)
        p = position("Ke1 ke8 Pa7")
        for piece in "qrbn":
            m = move("a7a8" + piece)
            self.assertIn(m, p.legal())
            self.assertEqual(p.after(m).board[0], piece.upper())

    def test_mate_and_stalemate(self):
        game = Chess()
        for m in ("f2f3", "e7e5", "g2g4"):
            game.play(move(m))
        game.play(opponent(game.position, threading.Event()))
        self.assertEqual(game.result, "loss")
        with self.assertRaises(ValueError):
            game.play(move("b1c3"))
        self.assertEqual(Chess(position("ka8 Kc6 Qb6", white=False)).reason, "Пат")
        self.assertEqual(Chess(position("ka8 Kc6 Qb7", white=False)).result, "win")
        self.assertEqual(Chess(position("Kc1 ka8 Bc2")).result, "draw")

    def test_repetition_and_counter(self):
        game = Chess()
        for m in ("g1f3", "g8f6", "f3g1", "f6g8") * 2:
            game.play(move(m))
        self.assertEqual(game.reason, "Троекратное повторение")
        game = Chess(position("Ka1 kh8 Rb1", half=99))
        game.play(move("b1b2"))
        self.assertEqual(game.reason, "Правило 50 ходов")


class LocalGames(unittest.TestCase):
    def test_grid(self):
        self.assertEqual(minimax(("",)*9, "X"), 0)
        g = Grid()
        g.play(0)
        self.assertEqual(g.board[4], "O")
        g.play(0)
        self.assertEqual(g.board.count("X"), 1)
        g.board = ("O", "O", "", "X", "X", "", "", "", "")
        g.play(7)
        self.assertEqual(g.result, "loss")

    def test_safe_first_and_finish(self):
        for i in range(64):
            g = Mines()
            g.play(i)
            self.assertEqual(len(g.mines), 10)
            self.assertTrue(({i} | NEAR[i]).isdisjoint(g.mines))
            self.assertTrue({i} | NEAR[i] <= g.open)
        for j in set(range(64)) - g.mines:
            g.play(j)
        self.assertEqual(g.result, "win")
        g.play(next(iter(g.mines)))
        self.assertEqual(g.result, "win")

    def test_flags_and_loss(self):
        g = Mines()
        g.mark(0)
        g.play(0)
        self.assertFalse(g.mines)
        g.mark(0)
        g.play(0)
        g.play(next(iter(g.mines)))
        self.assertEqual(g.result, "loss")

    def test_quiz_and_rps(self):
        for win in (True, False):
            g = Quiz()
            for _ in range(g.rounds):
                g.play(next(i for i, t in enumerate(g.answers) if (t == g.correct) == win))
            self.assertEqual(g.result, "win" if win else "loss")
        r = RPS()
        r.play(r.next)
        self.assertEqual((r.player, r.monika), (0, 0))
        for _ in range(3):
            r.play((r.next - 1) % 3)
        self.assertEqual(r.result, "win")
        self.assertEqual(r.player, 3)

    def test_sequence_grows(self):
        g = Sequence()
        lengths = []
        while not g.result:
            lengths.append(len(g.pattern))
            for n in g.pattern.copy():
                g.play(n)
        self.assertEqual(lengths, [3, 4, 5, 6, 7])
        self.assertEqual(g.result, "win")
        g = Sequence()
        g.play((g.pattern[0]+1) % 4)
        self.assertEqual(g.result, "loss")


class GameWidgets(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "memory.db"
        self.scores = Scores(None, Memory(self.path))
        self.addCleanup(self.scores.queue.waitForDone, 2000)
        self.art, self.react = Mock(), Mock()
        self.art.select.return_value = QPixmap(4, 4)

    def window(self, name):
        w = GameWindow(None, name, self.scores, self.art, self.react)
        self.addCleanup(w.deleteLater)
        self.addCleanup(w.reject)
        return w

    def test_all_windows_and_stats(self):
        for game in TITLES:
            w = self.window(game)
            self.assertGreater(len(w.cells), 2)
            w.reset()
            w.reject()
        w = self.window("rps")
        for _ in range(3):
            w.cells[(w.game.next+2) % 3].click()
        w.refresh()
        w.cells[1].click()
        w.reset()
        w.reject()
        self.react.assert_called_once()
        self.assertTrue(self.scores.queue.waitForDone(2000))
        self.assertEqual(Memory(self.path).game_stats("rps"), (1, 0, 0))
        self.assertEqual(Memory(self.path).game_stats("chess"), (0, 0, 0))

    def test_timer_ignores_early_input_and_reset(self):
        w = self.window("sequence")
        w.cells[w.game.pattern[0]].click()
        self.assertEqual(w.game.index, 0)
        for _ in range(7):
            w.flash.stop()
            w.step()
        self.assertFalse(w.showing)
        w.cells[w.game.pattern[0]].click()
        self.assertEqual(w.game.index, 1)
        w.reset()
        self.assertEqual(w.phase, 0)
        w.reject()
        self.assertFalse(w.flash.isActive())

    def test_async_chess_cancel(self):
        w = self.window("chess")
        for cell in ("e2", "e4"):
            w.cells[sq(cell)].click()
        w.reset()
        QTest.qWait(50)
        self.assertIsNone(w.game.last)
        for cell in ("d2", "d4"):
            w.cells[sq(cell)].click()
        until = time.monotonic() + 3
        while not w.game.position.white and time.monotonic() < until:
            QTest.qWait(20)
        self.assertTrue(w.game.position.white)
        self.assertEqual(w.game.position.board[sq("d4")], "P")
