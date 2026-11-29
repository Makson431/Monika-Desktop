import datetime as dt
import os
import re
import subprocess
import webbrowser
import tempfile
import shutil
from pathlib import Path

from brain import Reply
from emotions import Emotion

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


def run_command(user_text, cfg, memory):
    # Единственная точка входа — точный пользовательский ввод. Ответ модели сюда не поступает.
    line = user_text.strip()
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
        open_pycharm()
        return Reply("Запустила PyCharm.")
    command = ALIASES.get(line.casefold().rstrip(" .!?"))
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


def open_pycharm(path=None):
    launcher = shutil.which("pycharm64.exe")
    if not launcher:
        roots = [Path(os.environ["ProgramFiles"]) / "JetBrains",
                 Path(os.environ["LOCALAPPDATA"]) / "Programs"]
        launcher = next((p for root in roots for p in
                         sorted(root.glob("*[Cc]harm*/bin/pycharm64.exe"), reverse=True)), None)
    if not launcher:
        raise OSError("Не найден PyCharm. Добавь его папку bin в PATH.")
    subprocess.Popen([str(launcher)] + ([str(path)] if path else []))
