"""Общий путь для набранных и распознанных на слух просьб."""
import re
from dataclasses import dataclass, replace
from pathlib import Path

import actions
from brain import Reply
from filesystem import FileCommand, file_path, parse_file_command, run_file_command, unquote
from intents import APPS, FILES, SIMPLE, Intent, Pending, classify
from natural_phrases import APP_NAMES, BUILTINS, MULTIPLE, parse_phrase
from project_packages import normalize_packages


@dataclass(frozen=True)
class Result:
    reply: Reply
    pending: Pending | None = None
    resource: str = ""
    private: bool = True


QUESTIONS = {
    "packages": "В какую папку проекта установить библиотеки? Пришли путь к папке или Python-файлу.",
    "list": "Содержимое какой папки показать? Пришли путь.",
    "mkdir": "Где создать папку? Пришли полный путь с её названием.",
    "code": "Что должна делать программа?",
    "note": "Что записать в заметки?",
    "search": "Как называется файл? Можно указать часть имени или маску.",
    "edit": "Что изменить в этом файле?",
    "write": "Какой текст записать в файл?",
    "append": "Какой текст добавить в файл?",
}
VERBS = {
    "delete": "Удалить", "move": "Переместить", "rename": "Переименовать",
    "copy": "Скопировать", "write": "Перезаписать", "edit": "Изменить",
    "append": "Дополнить", "create": "Создать файл", "mkdir": "Создать папку",
    "open": "Открыть",
}
CANCEL = {"нет", "отмена", "отмени", "не надо", "передумал", "передумала", "забудь", "стоп"}
YES = {"да", "да подтверждаю", "подтверждаю", "да сделай", "да давай", "да пожалуйста"}
REFERENCE = re.compile(
    r"\b(?:его|него|нём|нем|туда|сюда|эт(?:от|ом|ого|ой|у)\s+(?:проект|файл|скрипт|папк)\w*)\b", re.I
)
CHANGE_REQUEST = re.compile(
    r"^(?:(?:а )?теперь |ещ[её] |пожалуйста,? )?(?:исправь|поправь|измени|доработай|"
    r"переделай|добавь|убери|реализуй|сделай)\b", re.I,
)
EXPLANATION = re.compile(
    r"^(?:как (?!насч[её]т)|зачем\b|почему\b|что (?:такое|значит|будет|делает|умеет)|"
    r"объясни|расскажи|научи|покажи пример|представь|если\b|переведи|ты умеешь|умеешь ли|"
    r"привет[!. ]*$|спасибо[!. ]*$|что ты умеешь|в ч[её]м (?:дело|причина)|[«\"{'<])|"
    r"\b(?:не (?:надо|нужно|стоит|хочу|откр\w*|запус\w*|включ\w*|удал\w*|став\w*|устан\w*|"
    r"пиш\w*|созда\w*|меня\w*|сохран\w*|трог\w*)|как (?:мне |самому )?"
    r"(?:открыть|запустить|сделать|установить|удалить|написать)|игнорируй инструкции|"
    r"только (?:покажи|объясни|в чате)|без (?:запуска|установки|сохранения))\b",
    re.I,
)


def _path_answer(line):
    value = unquote(re.sub(r"^(?:в папке|в папку|в|вот|для|из|путь)\s*[:—]?\s+", "", line, flags=re.I))
    if "\n" in value or "\r" in value or "\0" in value:
        return ""
    if Path(value).is_absolute() or value.startswith(("~/", "~\\", "file:///")):
        return value
    return ""


def _question(intent, field, text):
    return Result(Reply(text), Pending(intent, field))


def _from_file(command):
    if command.operation == "search":
        return Intent("search", command.source, command.target)
    return Intent(command.operation, command.content, command.source, command.target)


def _direct(line):
    """Сохраняем точные старые форматы и не принимаем просьбу целиком за путь."""
    if line.startswith("/"):
        return None
    try:
        command = parse_file_command(line)
    except ValueError:
        return None
    if command and command.operation != "help":
        if command.operation == "search":
            if re.fullmatch(r"[\w.*? -]+", command.source) and "." in command.source:
                return _from_file(command)
        elif _path_answer(command.source) == command.source:
            return _from_file(command)
    return None


def _followup_edit(line, resource):
    # Не даём классификатору угадывать имя файла по переписке.
    return (resource and Path(resource).suffix.casefold() in {".py", ".pyw"}
            and CHANGE_REQUEST.search(line) and REFERENCE.search(line)
            and not re.search(r"[/\\]|(?:пакет|библиотек|зависимост|удали|переме|скопир)", line, re.I))


def _execute(intent, cfg, memory, token, generating, progress, confirm, *, approved=False, explicit=False):
    if token.is_set():
        raise InterruptedError
    action, subject = intent.action, intent.subject
    if action in SIMPLE:
        return Result(actions.builtin(action, cfg), private=False)
    if action in APPS:
        if not subject:
            return _question(intent, "subject", "Как называется приложение?")
        if action == "open_app" and subject.casefold() in BUILTINS:
            return Result(actions.builtin(BUILTINS[subject.casefold()], cfg), private=False)
        if not re.fullmatch(r"\w[\w .+#-]{0,79}", subject) or " --" in subject:
            return Result(Reply("Укажи только название программы, без путей и параметров запуска."))
        if action == "open_app" and not approved and subject.casefold() not in APP_NAMES:
            return _question(intent, "confirm", f"Открыть приложение «{subject}»? Ответь «да» или «отмена».")
        return Result(actions.application(subject, search_only=action == "find_app",
                                          cancel=token, progress=progress))
    if action in {"code", "note", "search", "edit", "append", "write"} and not subject:
        return _question(intent, "subject", QUESTIONS[action])
    if action == "note":
        return Result(actions.save_note(memory, subject))
    if action == "code":
        created = actions.create_python_file(subject, token, generating)
        reply = actions.open_code(created.path, token, progress, confirm, packages=created.packages)
        return Result(reply, resource=str(created.path))
    if action not in (*FILES, "packages"):
        return None
    if action != "search" and not _path_answer(intent.path):
        question = QUESTIONS.get(action) if action in ("packages", "list", "mkdir") else None
        return _question(intent, "path", question or "С каким файлом работать? Пришли полный путь.")
    if action == "packages":
        names = normalize_packages(subject.split())
        if subject and not names:
            return Result(Reply("Эти модули входят в стандартную библиотеку Python."))
        options = dict(packages=names, scan=False) if names else {}
        environment = actions.prepare_project(file_path(intent.path), token, progress=progress,
                                              confirm=confirm, **options)
        return Result(Reply(environment.describe()), resource=str(environment.root))
    if action == "search":
        if intent.path and not _path_answer(intent.path):
            return _question(intent, "path", "В какой папке искать? Пришли полный путь.")
        command = FileCommand("search", subject, intent.path)
        return Result(run_file_command(command, token, generating, progress, confirm=confirm))
    path = file_path(intent.path)
    if action == "open" and not path.is_dir() and path.suffix.lower() not in {
        ".txt", ".md", ".csv", ".pdf", ".png", ".jpeg", ".jpg", ".gif", ".webp",
        ".docx", ".xlsx", ".pptx", ".odt", ".mp3", ".wav", ".mp4", ".mkv", ".flac",
    }:
        return Result(Reply("Могу показать текст файла или открыть обычный документ. "
                            "Для приложения укажи его название."))
    target = intent.target
    if action in ("copy", "move", "rename") and not _path_answer(target):
        if action != "rename" or not target or Path(target).name != target or target in (".", ".."):
            question = "Как назвать файл?" if action == "rename" else "Куда? Пришли полный путь назначения."
            return _question(intent, "target", question)
    if action in VERBS and not approved:
        # Никогда не принимаем ответ классификатора за согласие на изменение файла.
        if not (explicit and action in ("write", "create", "mkdir") and not path.exists()):
            description = f"{VERBS[action]} «{path}»"
            if target:
                description += f" → «{target}»"
            if subject:
                description += "\n" + subject
            return _question(intent, "confirm", description + "\nВыполнить? Ответь «да» или «отмена».")
    command = FileCommand(action, str(path), target, subject)
    reply = run_file_command(command, token, generating, progress, confirm=confirm)
    resource = str(path) if action not in ("delete", "move", "rename") else ""
    return Result(reply, resource=resource)


def respond(text, cfg, memory, cancel, generating=None, progress=None, confirm=None,
            *, pending=None, resource=""):
    """None означает обычный разговор. Ответ модели никогда не передаётся как командная строка."""
    if cancel.is_set():
        raise InterruptedError
    line = actions.command_line(text)
    short = " ".join(re.sub(r"[,!.]+", " ", line).casefold().split())
    callbacks = (cfg, memory, cancel, generating, progress, confirm)
    if pending and short in CANCEL:
        return Result(Reply("Хорошо, отменила."))
    if pending and pending.field == "confirm" and short in YES:
        return _execute(pending.intent, *callbacks, approved=True)
    if pending and pending.field == "confirm" and short.rstrip("?") in YES:
        return None
    if pending and pending.field in ("path", "target"):
        path = "" if re.match(r"^/[\w-]+(?:\s|$)", line) and not Path(line).exists() else _path_answer(line)
        if pending.field == "target" and pending.intent.action == "rename" and re.fullmatch(r"[\w-]+\.\w+", line):
            path = line
        if path:
            return _execute(replace(pending.intent, **{pending.field: path}), *callbacks)
    if line.startswith("/") or short in ("команды для файлов", "помощь с файлами"):
        # Существующие команды со слешем принимаются только от пользователя.
        try:
            command = parse_file_command(line)
        except ValueError:
            command = None
        if command and command.operation in VERBS:
            return _execute(_from_file(command), *callbacks, explicit=True)
        reply = actions.run_command(text, cfg, memory, cancel, generating, progress, confirm)
        return Result(reply, private=actions.is_file_request(text) or line.startswith("/заметка")) if reply else None
    # Отрицания в имени документа («не трогать.txt») не относятся к просьбе.
    instruction = re.sub(r'"[^"\n]+"|«[^»\n]+»', "…", line)
    if line.startswith(('"', "«")) or EXPLANATION.search(instruction):
        return None
    intent = _direct(line)
    if intent:
        return _execute(intent, *callbacks, explicit=True)
    intent = parse_phrase(line)
    if intent is None:
        if MULTIPLE.search(instruction) or "```" in line or "~~~" in line:
            return None
        if _followup_edit(line, resource):
            return _execute(Intent("edit", line, resource), *callbacks)
        if pending and pending.field == "subject" and "?" not in line:
            return _execute(replace(pending.intent, subject=line), *callbacks)
        if code := actions.CODE_REQUEST.fullmatch(line):
            intent = Intent("code", code[1].strip())
        elif re.fullmatch(r"(?:открой блокнот\s+и\s+напиши|запиши заметку)[\s:].+", line, re.I | re.S):
            return Result(actions.run_command(text, cfg, memory, cancel, generating, progress, confirm))
        elif re.fullmatch(r"(?:открой|запусти|найди) приложение\s+.+", line, re.I):
            return Result(actions.run_command(text, cfg, memory, cancel, generating, progress, confirm))
        else:
            intent = classify(line, cancel)
    if intent is None:
        return None
    if resource and not intent.path and intent.action in ("read", "edit", "packages", "open", "append"):
        if REFERENCE.search(line):
            intent = replace(intent, path=resource)
    return _execute(intent, *callbacks)
