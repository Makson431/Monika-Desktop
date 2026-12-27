import datetime as dt
import os
import re
import webbrowser
from contextlib import nullcontext
import tempfile
import threading
from pathlib import Path

from system_apps import open_default, open_editor, open_calculator, show_created
from websites import website_request
if os.name == "nt":
    from app_search import application
else:
    from unix_apps import application
from brain import Reply
from emotions import Emotion
from file_editor import create_python_file
from filesystem import file_path, parse_file_command, run_file_command
from ide import EDITORS, open_pycharm, open_vscode
from project_packages import normalize_packages, prepare_project

APP_REQUEST = re.compile(
    r"(найди приложение|открой(?: приложение)?|запусти(?: приложение)?|/приложение)\s+(.+)", re.I
)
CODE_REQUEST = re.compile(
    r"^(?:/код|(?:напиши|создай|сгенерируй)\s+(?:мне\s+)?"
    r"(?:(?:python[- ]|питон[- ])?(?:код|скрипт|программу)))"
    r"(?=$|[\s:,.!])\s*[:,]?\s*(.*)$", re.I | re.S
)
PACKAGES_REQUEST = re.compile(
    r"^(?:/(?:пакеты|зависимости|packages)|(?:установи|скачай)\s+(?:нужные\s+)?"
    r"(?:пакеты|зависимости)(?:\s+для)?(?:\s+проекта)?)(?:\s+(.+))?$", re.I | re.S
)
NAMED_PACKAGES = re.compile(
    r"^(?:/(?:пакет|package)|(?:установи|скачай)\s+(?:пакет|библиотек[уи]))"
    r"(?:\s+(.+))?$", re.I
)
PACKAGE_HELP = 'Укажи имена пакетов и папку проекта. Например, установи пакеты requests pillow в "D:\\Проект"'


def command_line(text):
    return re.sub(r"^(?:моника|monika)\b[\s,!:—-]*", "", text.strip(), flags=re.I)


def is_file_request(text):
    line = command_line(text)
    if any(rule.fullmatch(line) for rule in (CODE_REQUEST, PACKAGES_REQUEST, NAMED_PACKAGES, APP_REQUEST)):
        return True
    try:
        return parse_file_command(line) is not None
    except ValueError:
        return True

ALIASES = {
    "/время": "time",
    "который час": "time",
    "сколько времени": "time",
    "/дата": "date",
    "какая сегодня дата": "date",
    "какое сегодня число": "date",
    "/браузер": "browser",
    "открой браузер": "browser",
    "/калькулятор": "calc",
    "открой калькулятор": "calc",
    "/блокнот": "notepad",
    "открой блокнот": "notepad",
    "/музыка": "music",
    "включи музыку": "music",
}


def open_code(path, token, progress, confirm, *, packages=(), edited=False, editor="pycharm"):
    if token.is_set():
        raise InterruptedError
    details = []
    action = "Сохранила изменения" if edited else "Написала код"
    try:
        (open_vscode if editor == "vscode" else open_pycharm)(path)
        action += " и открыла файл в " + EDITORS[editor]
    except OSError as exc:
        details.append(f"Не удалось открыть {EDITORS[editor]}: {exc}")
        if not edited and editor == "pycharm":
            details.append(show_created(path, token))
    if path.suffix.casefold() in {".py", ".pyw"}:
        try:
            environment = prepare_project(path, token, packages=packages, progress=progress,
                                          always=False, confirm=confirm)
            details.append(environment.describe())
        except InterruptedError:
            raise
        except (OSError, ValueError) as exc:
            details.append("Код сохранён. Установка зависимостей не завершена: " + str(exc))
    if token.is_set():
        raise InterruptedError
    return Reply("\n\n".join([f"{action}:\n{path}", *details]), Emotion.HAPPY)


def save_note(memory, text):
    memory.note(text.strip())
    return Reply("Записала. Заметка доступна в разделе «История и заметки».", Emotion.HAPPY)


def _browse(url):
    # Windows ShellExecute can delegate to a COM handler on the worker thread.
    if os.name == "nt":
        from app_identity import com_apartment
        context = com_apartment()
    else:
        context = nullcontext()
    with context:
        if not webbrowser.open(url, new=2):
            raise OSError("Не удалось открыть браузер по умолчанию.")


def open_website(line, token):
    target = website_request(line)
    if target is None:
        return None
    title, url = target
    if not url:
        return Reply("Уточни адрес сайта, например «Открой сайт example.org».")
    if token.is_set():
        raise InterruptedError
    _browse(url)
    return Reply(f"Открыла {title} в браузере.")


def run_command(user_text, cfg, memory, cancel=None, generating=None, progress=None, confirm=None):
    # Единственная точка входа — точный пользовательский ввод. Ответ модели сюда не поступает.
    line = command_line(user_text)
    token = cancel if cancel is not None else threading.Event()
    if token.is_set():
        raise InterruptedError
    website = open_website(line, token)
    if website:
        return website
    named = NAMED_PACKAGES.fullmatch(line)
    if named:
        parts = re.split(r"\s+(?:в|для)(?:\s+проект[а]?)?\s+", named[1] or "", maxsplit=1, flags=re.I)
        if len(parts) != 2 or not parts[0].strip(" ,") or not parts[1].strip():
            return Reply(PACKAGE_HELP)
        names = normalize_packages(re.split(r"[\s,]+", parts[0].strip(" ,")))
        if not names:
            return Reply("Эти модули входят в стандартную библиотеку Python.")
        environment = prepare_project(file_path(parts[1]), token, packages=names,
                                      progress=progress, confirm=confirm, scan=False)
        return Reply(environment.describe())
    packages = PACKAGES_REQUEST.fullmatch(line)
    if packages:
        if not packages[1]:
            return Reply('Укажи папку проекта или Python-файл: Установи зависимости для проекта "D:\\Проект"')
        environment = prepare_project(file_path(packages[1]), token, progress=progress, confirm=confirm)
        return Reply(environment.describe())
    code = CODE_REQUEST.fullmatch(line)
    if code:
        task = code[1].strip()
        if not task:
            return Reply("Что должна делать программа? Например: «Напиши код для калькулятора».")
        created = create_python_file(task, token, generating)
        return open_code(created.path, token, progress, confirm, packages=created.packages)
    file_command = parse_file_command(line)
    if file_command is not None:
        return run_file_command(file_command, token, generating, progress, confirm=confirm)
    note = re.fullmatch(
        r"(?:/заметка|создай заметку|запиши заметку)(?:\s*:\s*|\s+)(.+)",
        line,
        re.IGNORECASE | re.DOTALL,
    )
    if note:
        return save_note(memory, note[1])
    pad = re.fullmatch(r"(?:/блокнот|открой блокнот)(?:\s+и\s+напиши(?:\s+в нём)?)?\s*[: ]\s*(.+)", line, re.I | re.S)
    if pad and not pad[1].startswith(("&", "|")):
        with tempfile.NamedTemporaryFile(prefix="Monika-", suffix=".txt", delete=False,
                                         mode="w", encoding="utf-8-sig") as draft:
            draft.write(pad[1])
        open_editor(draft.name)
        return Reply("Открыла Блокнот с текстом. Сохрани черновик в нужную папку.")
    if line.casefold() in {"/проводник", "открой проводник"}:
        return builtin("explorer", cfg)
    if line.casefold() in {"/pycharm", "открой pycharm", "открой пайчарм"}:
        return application("pycharm", cancel=token, progress=progress)
    command = ALIASES.get(line.casefold().rstrip(" .!?"))
    if not command:
        app = APP_REQUEST.fullmatch(line)
        if app:
            return application(app[2], search_only=app[1].casefold() == "найди приложение",
                               cancel=token, progress=progress)
    if not command:
        return None
    return builtin(command, cfg)


def builtin(command, cfg):
    now = dt.datetime.now()
    if command == "explorer":
        open_default(Path.home())
        return Reply("Открыла домашнюю папку.")
    if command == "time":
        return Reply(now.strftime("Сейчас %H:%M."))
    if command == "date":
        return Reply(now.strftime("Сегодня %d.%m.%Y."))
    if command == "browser":
        _browse("https://www.google.com/")
        return Reply("Открыла браузер.")
    if command == "music":
        path = Path(cfg.music)
        if not path.is_file() or path.suffix.lower() not in {
            ".mp3",
            ".wav",
            ".flac",
            ".ogg",
            ".m4a",
        }:
            return Reply("Выбери аудиофайл в настройках на вкладке «Общие».")
        open_default(path)
        return Reply("Открыла выбранную музыку в проигрывателе.")
    if command == "calc":
        open_calculator()
    elif command == "notepad":
        open_editor()
    else:
        raise ValueError("Неизвестное действие.")
    return Reply("Открыла калькулятор." if command == "calc" else "Открыла Блокнот.")
