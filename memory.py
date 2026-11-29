import sqlite3
from contextlib import closing
from pathlib import Path


class Memory:
    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.path = path
        with closing(sqlite3.connect(path)) as db, db:
            db.executescript("""
                PRAGMA journal_mode=WAL;
                CREATE TABLE IF NOT EXISTS turns(
                    id INTEGER PRIMARY KEY, ts TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    question TEXT NOT NULL, answer TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS notes(
                    id INTEGER PRIMARY KEY, ts TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    body TEXT NOT NULL);
            """)

    def turn(self, question, answer):
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute(
                "INSERT INTO turns(question,answer) VALUES (?,?)", (question, answer)
            )

    def recent(self, limit=12, before=2**63 - 1):
        with closing(sqlite3.connect(self.path)) as db:
            return db.execute(
                """SELECT id,datetime(ts,'localtime'),question,answer FROM turns
                WHERE id < ? ORDER BY id DESC LIMIT ?""",
                (before, limit),
            ).fetchall()

    def context(self, budget=5000):
        pairs = []
        for _, _, question, answer in self.recent():
            cost = len(question) + len(answer)
            if cost > budget:
                if not pairs:
                    pairs.append((question[: budget // 2], answer[-(budget // 2) :]))
                break
            pairs.append((question, answer))
            budget -= cost
        return [
            {"role": role, "content": content}
            for q, a in reversed(pairs)
            for role, content in (("user", q), ("assistant", a))
        ]

    def note(self, body):
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("INSERT INTO notes(body) VALUES (?)", (body,))

    def notes(self):
        with closing(sqlite3.connect(self.path)) as db:
            return db.execute(
                "SELECT datetime(ts,'localtime'),body FROM notes ORDER BY id DESC"
            ).fetchall()
