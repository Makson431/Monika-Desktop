import datetime as dt
import os
import re
import subprocess
import webbrowser
import tempfile
import threading
from pathlib import Path

from app_search import application
from brain import Reply
from emotions import Emotion
from file_editor import create_python_file
from filesystem import file_path, parse_file_command, run_file_command
from ide import open_pycharm
from project_packages import prepare_project

APP_REQUEST = re.compile(
    r"(найди приложение|открой(?: приложение)?|запусти(?: приложение)?|/приложение)\s+(.+)", re.I
)
CODE_REQUEST = re.compile(
    r"^(?:/код|(?:напиши|создай|сгенерируй)\s+(?:мне\s+)?(?:код|(?:python[- ]|питон[- ])?скрипт))"
    r"(?=$|[\s:,.!])\s*[:,]?\s*(.*)$", re.I | re.S
)
PACKAGES_REQUEST = re.compile(
    r"^(?:/(?:пакеты|зависимости|packages)|(?:установи|скачай)\s+(?:нужные\s+)?"
    r"(?:пакеты|зависимости)(?:\s+для)?(?:\s+проекта)?)(?:\s+(.+))?$", re.I | re.S
)


def command_line(text):
    return re.sub(r"^(?:моника|monika)\b[\s,!:—-]*", "", text.strip(), flags=re.I)


def is_file_request(text):
    line = command_line(text)
    if CODE_REQUEST.fullmatch(line) or PACKAGES_REQUEST.fullmatch(line) or APP_REQUEST.fullmatch(line):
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


def run_command(user_text, cfg, memory, cancel=None, generating=None, progress=None):
    # Единственная точка входа — точный пользовательский ввод. Ответ модели сюда не поступает.
    line = command_line(user_text)
    token = cancel if cancel is not None else threading.Event()
    if token.is_set():
        raise InterruptedError
    packages = PACKAGES_REQUEST.fullmatch(line)
    if packages:
        if not packages[1]:
            return Reply('Укажи папку проекта или Python-файл: Установи зависимости для проекта "D:\\Проект"')
        environment = prepare_project(file_path(packages[1]), token, progress=progress)
        return Reply(environment.describe(), Emotion.HAPPY)
    code = CODE_REQUEST.fullmatch(line)
    if code:
        task = code[1].strip()
        if not task:
            return Reply("Что должна делать программа? Например: «Напиши код для калькулятора».")
        created = create_python_file(task, token, generating)
        details = []
        try:
            environment = prepare_project(created.path, token, packages=created.packages, progress=progress)
            details.append(environment.describe())
        except InterruptedError:
            raise
        except (OSError, ValueError) as exc:
            details.append("Код сохранён. Установка зависимостей не завершена: " + str(exc))
        try:
            if token.is_set():
                raise InterruptedError
            open_pycharm(created.path)
        except OSError as exc:
            details.append("Не удалось открыть PyCharm: " + str(exc))
            return Reply(f"Создала файл с кодом:\n{created.path}\n\n" + "\n\n".join(details))
        return Reply(f"Написала код и открыла файл в PyCharm:\n{created.path}\n\n" + "\n\n".join(details), Emotion.HAPPY)
    file_command = parse_file_command(line)
    if file_command is not None:
        return run_file_command(file_command, token, generating, progress)
    note = re.fullmatch(
        r"(?:/заметка|создай заметку|запиши заметку)(?:\s*:\s*|\s+)(.+)",
        line,
        re.IGNORECASE | re.DOTALL,
    )
    if note:
        memory.note(note[1].strip())
        return Reply(
            "Записала. Заметка доступна в разделе «История и заметки».", Emotion.HAPPY
        )
    pad = re.fullmatch(r"(?:/блокнот|открой блокнот)(?:\s+и\s+напиши(?:\s+в нём)?)?\s*[: ]\s*(.+)", line, re.I | re.S)
    if pad and not pad[1].startswith(("&", "|")):
        with tempfile.NamedTemporaryFile(prefix="Monika-", suffix=".txt", delete=False,
                                         mode="w", encoding="utf-8-sig") as draft:
            draft.write(pad[1])
        subprocess.Popen([str(Path(os.environ["SystemRoot"]) / "System32/notepad.exe"), draft.name])
        return Reply("Открыла Блокнот с текстом. Сохрани черновик в нужную папку.")
    if line.casefold() in {"/проводник", "открой проводник"}:
        subprocess.Popen([str(Path(os.environ["SystemRoot"]) / "explorer.exe")])
        return Reply("Открыла Проводник.")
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
    now = dt.datetime.now()
    if command == "time":
        return Reply(now.strftime("Сейчас %H:%M."))
    if command == "date":
        return Reply(now.strftime("Сегодня %d.%m.%Y."))
    if command == "browser":
        if not webbrowser.open("https://www.google.com/"):
            raise OSError("Не удалось открыть браузер по умолчанию.")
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
        os.startfile(str(path.resolve()))
        return Reply("Открыла выбранную музыку в проигрывателе.")
    program = {"calc": "calc.exe", "notepad": "notepad.exe"}[command]
    system = Path(os.environ["SystemRoot"]) / "System32"
    subprocess.Popen([str(system / program)], shell=False)
    return Reply("Открыла калькулятор." if command == "calc" else "Открыла Блокнот.")
