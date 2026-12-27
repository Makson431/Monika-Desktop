"""Локальные таймеры и напоминания. Текст напоминания никогда не исполняется."""
import math
import re
import sqlite3
import time
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime, timedelta
from functools import lru_cache


@dataclass(frozen=True)
class Request:
    action: str
    label: str = ""
    seconds: int = 0
    when: float = 0
    reminder: bool = False
    number: int = 0


@lru_cache(maxsize=1)
def _spoken_numbers():
    from num2words import num2words
    words = {num2words(n, lang="ru"): n for n in range(1, 100)}
    for word, value in list(words.items()):
        words[re.sub(r"\bодин$", "одну", re.sub(r"\bдва$", "две", word))] = value
    words.update({"одна": 1, "полторы": 1.5, "полтора": 1.5})
    return words


PART = re.compile(r"(?:(\d{1,6}|[а-яё]+(?:\s+[а-яё]+)??)\s*)??"
                  r"(час(?:а|ов)?|ч|минут(?:у|ы|а)?|мин|м|секунд(?:у|ы|а)?|сек|с)\b", re.I)
SIMPLE = re.compile(r"(полчаса|полчасика|четверть часа|полминуты)\b", re.I)
START = re.compile(r"(?:(?:поставь|поставить|запусти|засеки|установи|включи)\s+(?:мне\s+)?)?"
                   r"таймер(?:\s+(.*))?", re.I)
REMIND = re.compile(r"напомни(?:\s+мне)?[,\s]+(?:(через)\s+(.+)|"
                    r"(?:(сегодня|завтра)\s+)?в\s+(\d{1,2})(?:[:.](\d{1,2}))?\b(.*))", re.I)
CONTROL = re.compile(r"(отмени|отключи|останови|удали|поставь на паузу|приостанови|"
                     r"продолжи|возобнови|сколько (?:времени )?осталось (?:на|до|у))\s+"
                     r"(?:мой |мо[её] )?(таймер[ае]?|напоминани[ея])(?:\s+(.+))?", re.I)


def duration(value):
    """Длительность и остаток исходной фразы с сохранённым регистром."""
    total = 0
    rest = value.strip()
    if simple := SIMPLE.match(rest):
        total = {"полчаса": 1800, "полчасика": 1800, "четверть часа": 900, "полминуты": 30}[simple[1].casefold()]
        rest = rest[simple.end():]
    while rest:
        part = PART.match(rest)
        if not part:
            break
        amount = (part[1] or "1").casefold()
        value = int(amount) if amount.isdecimal() else _spoken_numbers().get(amount)
        if not value:
            break
        total += value * {"ч": 3600, "м": 60, "с": 1}[part[2][0].casefold()]
        rest = rest[part.end():].lstrip(" ,")
        if rest.lower().startswith("и ") and PART.match(rest[2:]):
            rest = rest[2:]
    if not 1 <= total <= 2_147_483:
        raise ValueError("Укажи длительность. Например, «Поставь таймер на 15 минут».")
    return int(total), rest.lstrip(" ,:—-")


def label(text):
    text = text.strip(' «»"')
    if len(text) > 250:
        raise ValueError("Сократи текст напоминания до 250 символов.")
    return text


def parse(line, now=None):
    line = " ".join(line.strip(" .!?").split())
    if not line or len(line) > 650:
        return None
    if re.fullmatch(r"(?:(?:покажи|перечисли|какие)(?: у меня)? )?(?:все |мои |активные )*"
                    r"(?:таймеры|напоминания)(?: (?:сейчас |у меня )?активны)?", line, re.I):
        return Request("list")
    if control := CONTROL.fullmatch(line):
        verb = control[1].casefold()
        action = ("remaining" if verb.startswith("сколько") else
                  "resume" if verb in ("продолжи", "возобнови") else
                  "pause" if verb in ("поставь на паузу", "приостанови") else "cancel")
        name = label(control[3] or "")
        if name.casefold() == "на паузу":
            if verb != "останови":
                return None
            name, action = "", "pause"
        number = re.fullmatch(r"(?:номер\s*|№\s*|#)(\d{1,12})", name, re.I)
        return Request(action, "" if number else name, reminder=control[2].lower().startswith("нап"),
                       number=int(number[1]) if number else 0)
    if pause := re.fullmatch(r"поставь таймер(?: (.+))? на паузу", line, re.I):
        return Request("pause", label(pause[1] or ""))
    if start := START.fullmatch(line):
        text = start[1] or ""
        if line.casefold().startswith("таймер ") and not text.casefold().startswith(("на ", "«", '"')):
            return None
        name = ""
        if named := re.fullmatch(r'(["«][^"»]+["»])\s+на\s+(.+)', text, re.I):
            name, text = label(named[1]), named[2]
        seconds, rest = duration(re.sub(r"^на\s+", "", text, flags=re.I))
        if rest:
            if name or not re.match(r'^(?:для\s+|["«])', rest, re.I):
                raise ValueError('Укажи время и название. Например, «Таймер на 10 минут для чая».')
            name = label(re.sub(r"^для\s+", "", rest, flags=re.I))
        return Request("start", name, seconds)
    # Допускаем перестановку «Через пять минут напомни мне…».
    if inverted := re.fullmatch(r"((?:через .+|(?:(?:сегодня|завтра) )?в \d{1,2}(?:[:.]\d{1,2})?))"
                                r",? напомни(?: мне)? (.+)", line, re.I):
        line = f"Напомни {inverted[1]} {inverted[2]}"
    if remind := REMIND.fullmatch(line):
        if remind[1]:
            seconds, rest = duration(remind[2])
            when = 0
        else:
            now = now or datetime.now()
            day = (remind[3] or "").lower()
            hour, minute = int(remind[4]), int(remind[5] or 0)
            if hour > 23 or minute > 59:
                raise ValueError("Укажи местное время от 00:00 до 23:59.")
            target = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
            if day == "сегодня" and target <= now:
                raise ValueError("Это время сегодня уже прошло. Укажи более позднее время или завтра.")
            if day == "завтра" or target <= now:
                target += timedelta(days=1)
            when = target.timestamp()
            seconds, rest = 0, remind[6].lstrip(" ,:—-")
        name = label(rest)
        if not name:
            raise ValueError("Добавь текст. Например, «Напомни через час сдать работу».")
        return Request("start", name, seconds, when, reminder=True)
    return None


def clock(seconds):
    m, s = divmod(max(0, math.ceil(seconds)), 60)
    h, m = divmod(m, 60)
    return (f"{h}:" if h else "") + f"{m:02}:{s:02}"


@dataclass(frozen=True)
class Alarm:
    number: int
    name: str
    reminder: bool
    due: float | None
    paused: float

    @property
    def title(self):
        return self.name or ("Напоминание" if self.reminder else "Таймер")

    def describe(self, now):
        left = clock(self.paused) + " · пауза" if self.due is None else clock(self.due - now)
        return f"№{self.number}  ·  {left}  ·  {self.title}"


class AlarmBook:
    """Секундный такт не читает диск, пока не наступит ближайший срок."""
    def __init__(self, path):
        self.path = path
        with closing(self.connect()) as db, db:
            db.execute("""CREATE TABLE IF NOT EXISTS alarms(
                id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL, reminder INTEGER NOT NULL,
                due REAL, paused REAL NOT NULL DEFAULT 0)""")
            self._refresh(db)

    def connect(self):
        return sqlite3.connect(self.path, timeout=0.25)

    def _refresh(self, db):
        self.items = tuple(Alarm(*row) for row in db.execute(
            "SELECT id,name,reminder,due,paused FROM alarms ORDER BY due IS NULL,due,id"))
        self.next_due = next((item.due for item in self.items if item.due is not None), None)

    def collect(self, now=None):
        now = time.time() if now is None else now
        if self.next_due is None or now < self.next_due:
            return []
        with closing(self.connect()) as db, db:
            expired = db.execute("DELETE FROM alarms WHERE due<=? RETURNING id,name,reminder,due,paused", (now,))
            alerts = sorted((Alarm(*row) for row in expired), key=lambda a: a.due)
            self._refresh(db)
        return alerts

    def perform(self, request, now=None):
        now = time.time() if now is None else now
        with closing(self.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            self._refresh(db)
            result = self._perform(db, request, now)
            self._refresh(db)
        return result

    def _perform(self, db, request, now):
        action = request.action
        if action == "start":
            if len(self.items) >= 50:
                return "Уже есть 50 таймеров и напоминаний. Отмени ненужные перед добавлением."
            due = request.when or now + request.seconds
            if due <= now:
                return "Выбранное время уже прошло."
            db.execute("INSERT INTO alarms(name,reminder,due) VALUES (?,?,?)",
                       (label(request.label), request.reminder, due))
            if request.reminder:
                stamp = datetime.fromtimestamp(due).strftime("%d.%m в %H:%M:%S")
                return f"Напомню {stamp} — {request.label}."
            name = f" «{request.label}»" if request.label else ""
            return f"Поставила таймер{name} на {clock(request.seconds)}."
        if action == "list":
            return "\n".join(item.describe(now) for item in self.items) or "Активных таймеров и напоминаний нет."
        matches = [item for item in self.items if (
            item.number == request.number if request.number else
            item.reminder == request.reminder and (not request.label or
                item.name.casefold().replace("ё", "е") == request.label.casefold().replace("ё", "е"))
        )]
        if not matches:
            return "Такого таймера или напоминания нет. Скажи «Покажи таймеры»."
        if len(matches) > 1:
            return "Укажи название или номер. Например, «Отмени таймер номер " + str(matches[0].number) + "».\n" + \
                "\n".join(item.describe(now) for item in matches)
        alarm = matches[0]
        if action == "remaining":
            return alarm.describe(now)
        if action == "cancel":
            db.execute("DELETE FROM alarms WHERE id=?", (alarm.number,))
            return f"Отменила «{alarm.title}»."
        if action == "pause":
            if alarm.due is None:
                return "Уже на паузе."
            db.execute("UPDATE alarms SET due=NULL,paused=? WHERE id=?", (max(0, alarm.due - now), alarm.number))
            return f"Поставила «{alarm.title}» на паузу."
        if action == "resume":
            if alarm.due is not None:
                return "Отсчёт уже идёт."
            db.execute("UPDATE alarms SET due=?,paused=0 WHERE id=?", (now + alarm.paused, alarm.number))
            return f"Продолжаю отсчёт. Осталось {clock(alarm.paused)}."
        if action == "extend":
            db.execute("UPDATE alarms SET due=due+300,paused=CASE WHEN due IS NULL THEN paused+300 ELSE 0 END WHERE id=?",
                       (alarm.number,))
            return "Добавила пять минут."
        raise ValueError("Неизвестное действие с таймером.")
