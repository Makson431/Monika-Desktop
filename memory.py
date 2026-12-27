import sqlite3
from contextlib import closing
from pathlib import Path


def folded(text):
    return " ".join(text.casefold().replace("ё", "е").split())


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

    def recent(self, limit=12, before=2**63 - 1, query=""):
        term = folded(query)
        with closing(sqlite3.connect(self.path)) as db:
            db.create_function("fold", 1, folded, deterministic=True)
            return db.execute(
                """SELECT id,datetime(ts,'localtime'),question,answer FROM turns
                WHERE id < ? AND (? = '' OR instr(fold(question), ?) OR instr(fold(answer), ?))
                ORDER BY id DESC LIMIT ?""",
                (before, term, term, term, limit),
            ).fetchall()

    def context(self, budget=5000):
        return self.messages(((q, a) for _, _, q, a in self.recent()), budget)

    @staticmethod
    def messages(recent, budget):
        pairs = []
        for question, answer in recent:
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

    def notes(self, query="", limit=-1):
        return [(stamp, body) for _, stamp, body in self.note_page(query, limit)]

    def note_page(self, query="", limit=20, before=2**63 - 1):
        with closing(sqlite3.connect(self.path)) as db:
            db.create_function("fold", 1, folded, deterministic=True)
            return db.execute(
                """SELECT id,datetime(ts,'localtime'),body FROM notes
                WHERE id < ? AND (? = '' OR instr(fold(body), ?))
                ORDER BY id DESC LIMIT ?""", (before, folded(query), folded(query), limit)
            ).fetchall()
