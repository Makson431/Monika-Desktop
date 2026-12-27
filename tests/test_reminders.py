import tempfile
import threading
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

from conversation import respond
from memory import Memory
from reminders import AlarmBook, Request, parse
from settings import Settings


class Reminders(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.db = Memory(Path(tmp.name) / "memory.sqlite")
        self.book = AlarmBook(self.db.path)

    def test_spoken_relative_absolute_and_misleading_phrases(self):
        self.assertEqual(parse("Таймер на час и две минуты").seconds, 3720)
        self.assertEqual(parse("Напомни мне через полторы минуты собрать рюкзак"),
                         Request("start", "собрать рюкзак", 90, reminder=True))
        self.assertEqual(parse("Через полчаса напомни проверить сборку").seconds, 1800)
        now = datetime(2026, 12, 31, 23, 58)
        tomorrow = datetime(2027, 1, 1, 8, 15)
        for text in ("Напомни завтра в 08:15 взять книгу", "В 8:15 напомни мне взять книгу"):
            self.assertEqual(parse(text, now), Request("start", "взять книгу", when=tomorrow.timestamp(), reminder=True))
        for bad in ("Таймер на 0 минут", "Напомни в 25:35 поспать", "Напомни сегодня в 22:30 поесть",
                    "Таймер на 15 минут или открой калькулятор"):
            with self.assertRaises(ValueError):
                parse(bad, now)
        for chat in ("напиши программу таймер", "таймер для занятий", "как отменить таймер", "не ставь таймер"):
            self.assertIsNone(parse(chat))

    def test_paused_deadline_survives_restart_and_notifies_once(self):
        self.book.perform(parse("Поставь таймер на 60 секунд для чая"), now=20)
        self.assertEqual(self.book.next_due, 80)
        self.book.perform(parse("Поставь таймер на паузу"), now=25)
        restored = AlarmBook(self.db.path)
        self.assertIsNone(restored.next_due)
        self.assertEqual(restored.collect(200), [])
        self.assertEqual(restored.items[0].paused, 55)
        restored.perform(parse("Продолжи таймер чая"), now=300)
        self.assertEqual(restored.next_due, 355)
        self.assertEqual(restored.collect(354), [])
        after_sleep = AlarmBook(self.db.path)
        self.assertEqual([x.title for x in after_sleep.collect(400)], ["чая"])
        self.assertEqual(restored.collect(401), [])
        self.assertEqual(after_sleep.items, ())

    def test_ambiguous_request_does_not_cancel_unrelated_alarm(self):
        self.book.perform(parse("Таймер «Рис» на семь минут"), 1)
        self.book.perform(parse("Таймер на минуту для чая"), 2)
        self.assertIn("номер", self.book.perform(parse("Отмени таймер"), 3))
        self.assertEqual(len(self.book.items), 2)
        self.book.perform(parse("Отмени таймер номер 2"), 5)
        self.assertEqual(self.book.items[0].title, "Рис")
        self.assertIn("06:55", self.book.perform(parse("Сколько осталось на таймере"), 6))
        self.book.perform(Request("extend", number=1), 7)
        self.assertEqual(self.book.next_due, 721)
        self.book.perform(parse("Отмени таймер рис"), 8)
        self.assertEqual(self.book.items, ())

    def test_reminder_contents_are_only_data(self):
        with patch("conversation.classify", side_effect=AssertionError), patch("actions.open_vscode") as launch:
            result = respond("Напомни через минуту открой VS Code", Settings(), self.db, threading.Event())
            self.assertFalse(self.book.items)
            self.book.perform(result.alarm, now=2)
            self.assertEqual(self.book.collect(62)[0].title, "открой VS Code")
            launch.assert_not_called()

    def test_search_is_literal_local_and_handles_cyrillic(self):
        self.db.note("Проверить сборку на ёлке.")
        self.db.note("На 100% готово")
        self.db.turn("Проверка", "Отчёт собран.")
        self.assertEqual(self.db.recent(query="ОТЧЕТ")[0][2], "Проверка")
        self.assertEqual(self.db.notes("%")[0][1], "На 100% готово")
        self.assertEqual(self.db.notes("' OR 1=1 --"), [])
        with patch("conversation.classify", side_effect=AssertionError):
            for text in ("Что я записал про ЕЛКЕ?", "Найди в заметках ёлке", "Покажи заметки про сборку"):
                result = respond(text, Settings(), self.db, threading.Event())
                self.assertIn("Проверить", result.reply.text)
                self.assertNotIn("100%", result.reply.text)
                self.assertTrue(result.private)
