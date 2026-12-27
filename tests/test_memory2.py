import sqlite3
import tempfile
import threading
import unittest
from pathlib import Path

from conversation import respond
from memory import Memory, sensitive
from settings import Settings


class Memories(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        path = Path(folder.name) / "existing.sqlite3"
        db = sqlite3.connect(path)
        db.executescript("""CREATE TABLE turns(id INTEGER PRIMARY KEY, ts TEXT DEFAULT CURRENT_TIMESTAMP,
                           question TEXT, answer TEXT);
                           INSERT INTO turns(question,answer) VALUES ('Вопрос','Ответ');""")
        db.close()
        self.db = Memory(path)

    def test_existing_database_and_project_ranking(self):
        db = self.db
        self.assertEqual(db.recent()[0][2:], ("Вопрос", "Ответ"))
        db.remember("project", "Атлас", "Физика на Python")
        db.remember("project", "Лилия", "не относится к делу")
        db.remember("preference", "Краткость")
        db.remember("task", "Отладить", project="Атлас")
        db.remember("task", "Завершено", project="Атлас", done=True)
        for _ in range(9):
            db.turn("старый вопрос", "текст")
        results = db.context(600, "Проект Атлас")
        text = " ".join(item["content"] for item in results)
        for word in ("Физика", "Краткость", "Отладить"):
            self.assertIn(word, text)
        self.assertNotIn("Лилия", text)
        self.assertNotIn("Завершено", text)
        self.assertLessEqual(sum(len(x["content"]) for x in results), 600)
        self.assertEqual(len(results), 5)
        self.assertFalse(any("Атлас" in x["content"] for x in db.context(600, "Атлас", False)))

    def test_revision_and_delete(self):
        self.db.remember("task", "Уроки")
        old, = self.db.records()
        self.db.remember("task", "Уроки", "Подготовиться", done=True, previous=old)
        self.assertFalse(self.db.records(active=True))
        with self.assertRaises(ValueError):
            self.db.forget(old)
        self.db.forget(self.db.records()[0])
        self.assertFalse(self.db.records())

    def test_sensitive_data_and_temporary(self):
        for secret in ("пароль: example", "api_key = " + "x"*14, "token: 123abc", "Bearer value"):
            self.assertTrue(sensitive(secret), secret)
            self.db.turn(secret, "ok")
            with self.assertRaises(ValueError):
                self.db.remember("fact", "Доступ", secret)
        self.assertEqual(len(self.db.recent()), 1)
        for temporary in (True, False):
            cfg = Settings(temporary=temporary)
            reply = respond("Запомни проект Атлас: читаем карту", cfg, self.db, threading.Event())
            self.assertFalse(reply.record_history)
            self.assertEqual(len(self.db.records()), int(not temporary))
