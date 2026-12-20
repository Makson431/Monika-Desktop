"""Быстрый локальный разбор однозначных просьб. Остальное оставляем диалогу."""
import re

from app_names import ALIASES
from intents import Intent


APP_NAMES = set(ALIASES) | set(ALIASES.values())
BUILTINS = {
    "калькулятор": "calc", "программа для вычислений": "calc", "браузер": "browser", "блокнот": "notepad",
    "проводник": "explorer", "домашнюю папку": "explorer", "файловый менеджер": "explorer",
}
PREFIX = re.compile(
    r"^(?:моника|monika|пожалуйста|будь добра|(?:ты\s+)?(?:можешь|сможешь|могла бы|не могла бы)"
    r"(?:\s+ты)?(?:\s+мне)?|давай)(?:[\s,:!—-]+)", re.I,
)
TAIL = re.compile(r"[,\s]+(?:пожалуйста|если не сложно|моника|monika)$", re.I)
ASK = re.compile(r"^(?:(?:не\s+)?подскажешь|подскажи|скажи|покажи|подсказать|сказать)(?:\s+мне)?[,\s:]+", re.I)
TIME = re.compile(r"(?:(?:сейчас|у нас) )?(?:который (?:сейчас )?час|сколько (?:сейчас )?времени|"
                  r"какое (?:сейчас )?время)(?: сейчас| у нас)?")
DATE = re.compile(r"(?:(?:сегодня|у нас) )?(?:какое (?:(?:сегодня|нынче) )?число|"
                  r"какая (?:(?:сегодня|ныне) )?дата)(?: сегодня| у нас)?")
OPEN = re.compile(
    r"(?P<verb>открой|откроешь|открыть|запусти|запустишь|запустить|включи|"
    r"(?:мне )?(?:нужен|нужна|нужно|нужно открыть)|мне бы|хочу открыть|найди|найти|поищи)"
    r"(?: (?:приложение|программу))? (.+)", re.I,
)
MUSIC = re.compile(
    r"(?:включи|включить|поставь|поставить|запусти|хочу(?: послушать)?|"
    r"я бы послушала?|(?:мне )?хочется послушать) (?:немного )?музык[уи]"
)
NOTE = re.compile(
    r"(?:запомни|(?:сохрани|запиши|добавь) в заметк(?:и|ах)|(?:создай|сделай|запиши) заметку)"
    r"(?:\s*,?\s+что\b)?(?:\s*:\s*|,\s*|\s+)(.+)", re.I,
)
CODE = re.compile(
    r"(?:(?:напиши|написать|сделай|сделать|создай|создать|сгенерируй)|(?:мне )?нужен(?= скрипт))\s+"
    r"(?:(?:код|скрипт|программу)(?:\s+на\s+(?:python|питоне|пайтоне))?|"
    r"на\s+(?:python|питоне|пайтоне))[\s,:]+(.+)", re.I,
)
INSTALL = re.compile(
    r"(?:поставь|поставить|установи|установить|скачай|скачать|добавь)\s+"
    r"(?:(пакет[ы]?|библиотек[уи])\s+)?(.+)", re.I,
)
MULTIPLE = re.compile(r"\b(?:и|затем|потом|или|а)\s+(?:ещё\s+)?(?:откро|откры|запус|включ|"
                      r"удал|напиш|созда|постав|установ|сдела|скача|сохран|запиш|найд|переме)", re.I)


def _packages(match):
    kind, payload = match.groups()
    parts = re.split(r"\s+(?:в|для)\s+", payload, maxsplit=1, flags=re.I)
    path = ""
    if len(parts) == 2:
        path = re.sub(r"^(?:(?:мой|моего|этот|этого)\s+)?проект(?:а)?(?:\s+|$)", "", parts[1], flags=re.I)
        if (path[:1], path[-1:]) in {('"', '"'), ("«", "»")}:
            path = path[1:-1]
        if path and not re.fullmatch(r"(?:[A-Za-z]:[\\/]|~?[\\/])[^\"«»\r\n]+", path):
            return None
    if re.fullmatch(r"(?:(?:нужные|все)\s+)?зависимости", parts[0], re.I):
        return Intent("packages", path=path)
    # «Поставь Chrome» может означать установку приложения, а не пакета PyPI.
    if not kind and len(parts) == 1:
        return None
    names = re.split(r"\s*,\s*|\s+и\s+|\s+", parts[0], flags=re.I)
    if len(names) <= 32 and all(re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,99}", name) for name in names):
        return Intent("packages", " ".join(names), path=path)
    return None


def parse_phrase(text: str) -> Intent | None:
    line = text.strip()
    if not line or line.startswith("/") or any(c in line for c in "\n\r\0"):
        return None
    for _ in range(3):
        line = PREFIX.sub("", line)
    # Вежливые вставки убираем только возле начального глагола, не внутри данных.
    line = re.sub(r"^(\w+)[,\s]+(?:мне[,\s]+)?пожалуйста[,\s]+", r"\1 ", line, flags=re.I)
    if not line.casefold().startswith("запомни"):
        line = re.sub(r"^(\w+)\s+мне\s+", r"\1 ", line, flags=re.I)
    simple = TAIL.sub("", line.rstrip(" .!?"))
    question = " ".join(ASK.sub("", simple).casefold().split())
    if MULTIPLE.search(line) or re.search(r"\b(?:не|нельзя|никогда|если|вместо)\b", simple, re.I):
        if not TIME.fullmatch(question) and not DATE.fullmatch(question):
            return None
    note = NOTE.fullmatch(line)
    if note:
        return Intent("note", note[1].strip())
    if TIME.fullmatch(question):
        return Intent("time")
    if DATE.fullmatch(question) or DATE.fullmatch(question.rsplit(", ", 1)[-1]):
        return Intent("date")
    code = CODE.fullmatch(line)
    if code:
        return Intent("code", code[1].strip())
    install = INSTALL.fullmatch(simple)
    if install:
        result = _packages(install)
        if result:
            return result
    if MUSIC.fullmatch(simple.casefold()):
        return Intent("music")
    app = OPEN.fullmatch(simple)
    if app:
        verb, name = app.groups()
        key = name.casefold()
        search = verb.casefold() in {"найди", "найти", "поищи"}
        if key in BUILTINS and not search:
            return Intent(BUILTINS[key])
        if key in APP_NAMES:
            return Intent("find_app" if search else "open_app", name)
    return None
