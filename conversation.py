"""Общий путь для набранных и распознанных на слух просьб."""
import re
from dataclasses import dataclass, replace
from functools import lru_cache
from pathlib import Path

from PySide6.QtCore import QStandardPaths

import actions
from brain import Reply
from filesystem import FileCommand, file_path, parse_file_command, run_file_command, unquote
from intents import APPS, FILES, SIMPLE, Intent, Pending, classify
from natural_phrases import APP_NAMES, BUILTINS, MULTIPLE, PREFIX, TAIL, parse_phrase
from project_packages import normalize_packages
from system_apps import show_created


@dataclass(frozen=True)
class Result:
    reply: Reply
    pending: Pending | None = None
    resource: str = ""
    private: bool = True
    timer_seconds: int = 0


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


LOCAL_FOLDERS = {
    "на рабочем столе": QStandardPaths.StandardLocation.DesktopLocation,
    "на рабочий стол": QStandardPaths.StandardLocation.DesktopLocation,
    "в документах": QStandardPaths.StandardLocation.DocumentsLocation,
    "в документы": QStandardPaths.StandardLocation.DocumentsLocation,
    "в загрузках": QStandardPaths.StandardLocation.DownloadLocation,
    "в загрузки": QStandardPaths.StandardLocation.DownloadLocation,
}


def _document_location(name):
    name = name.strip()
    for phrase, folder in LOCAL_FOLDERS.items():
        if name.casefold() == phrase:
            return "", folder
        if name.casefold().startswith(phrase + " "):
            return name[len(phrase):].strip(), folder
        if name.casefold().endswith(" " + phrase):
            return name[:-len(phrase)].strip(), folder
    return name, QStandardPaths.StandardLocation.DocumentsLocation


def _document_path(name, location):
    directory = QStandardPaths.writableLocation(location)
    return (Path(directory) if directory else Path.home()) / name


def _direct(line):
    """Сохраняем точные форматы и не принимаем просьбу целиком за путь."""
    try:
        command = parse_file_command(line)
    except ValueError:
        return None
    if not command or command.operation == "help":
        return None
    if command.operation == "search":
        if re.fullmatch(r"[\w.*? -]+", command.source) and "." in command.source:
            return _from_file(command)
    elif _path_answer(command.source) == command.source:
        return _from_file(command)
    elif command.operation in {"read", "open", "write", "append", "edit", "create"}:
        name, location = _document_location(command.source)
        name = unquote(name)
        if re.fullmatch(r"[\w-][\w .()-]*\.[\w-]+", name):
            return replace(_from_file(command), path=str(_document_path(name, location)))
    return None


CREATE_TEXT = re.compile(
    r"(?:создай|сделай|создать|создашь)\s+(?:мне\s+)?"
    r"(?:(на рабочем столе|в документах|в загрузках)\s+)?(?:новый\s+)?"
    r"(?:(txt|тхт|текстовый|тэ икс тэ|ти экс ти)[ -]+)?файл\b(.*)", re.I | re.S,
)
WRITE_TEXT = re.compile(
    r"\s*,?\s+(?:и\s+)?(?:напиши|запиши|добавь)(?:\s+(?:в\s+н[её]м|в\s+него|туда))?"
    r"(?:\s*:\s*|\s+)(.+)", re.I | re.S,
)


def _create_text(line, cancel):
    request = CREATE_TEXT.fullmatch(line)
    if not request:
        return None
    prefix, kind, tail = request.groups()
    write = WRITE_TEXT.search(tail)
    if write:
        name, content = tail[:write.start()], write[1]
    elif MULTIPLE.search(tail):
        return None
    elif re.search(r":\s|\n", tail):
        from filesystem import split_content

        name, content = split_content(tail) if not tail.strip().startswith(":") else ("", tail.strip()[1:].lstrip())
    else:
        name, content = tail, ""
    name, location = _document_location(name.strip().rstrip("!?"))
    if prefix:
        location = LOCAL_FOLDERS[prefix.casefold()]
    name = re.sub(r"^(?:с именем|под названием|с названием)\s+", "", name, flags=re.I)
    name = unquote(name)
    if name.casefold() in {"txt", "тхт", "формата txt"}:
        name, kind = "", "txt"
    absolute = _path_answer(name)
    if absolute:
        if not name.casefold().endswith(".txt"):
            return None
    elif name:
        if not re.fullmatch(r"[\w-][\w .()-]*", name) or MULTIPLE.search(name):
            return None
        if not Path(name).suffix:
            if not kind and not write:
                return None
            name += ".txt"
        if not name.casefold().endswith(".txt"):
            return None
    elif not kind and not write:
        return None
    content = unquote(content) if write else content
    for number in range(1, 10001):
        if cancel.is_set():
            raise InterruptedError
        filename = name or ("Заметка.txt" if number == 1 else f"Заметка ({number}).txt")
        path = file_path(absolute) if absolute else _document_path(filename, location)
        path.parent.mkdir(parents=True, exist_ok=True)
        try:
            stream = path.open("x", encoding="utf-8")
        except FileExistsError:
            if name:
                return Result(Reply(f"Файл уже существует. Выбери другое имя.\n{path}"))
            continue
        try:
            with stream:
                stream.write(content)
        except OSError:
            path.unlink(missing_ok=True)
            raise
        opened = show_created(path, cancel)
        return Result(Reply(f"Создала файл {path.name}. {opened}\n{path}"), resource=str(path))
    raise FileExistsError("Укажи свободное имя для файла.")


@lru_cache(maxsize=1)
def _spoken_numbers():
    from num2words import num2words

    numbers = {num2words(n, lang="ru"): n for n in range(1, 100)}
    for word, value in list(numbers.items()):
        numbers[re.sub(r"\bодин$", "одну", re.sub(r"\bдва$", "две", word))] = value
    return numbers


def _timer(line):
    match = re.fullmatch(r"(?:(?:поставь|поставить|запусти|засеки|установи|включи)\s+(?:мне\s+)?)?"
                         r"таймер(?:\s+(?:на\s+)?(.+))?", line, re.I)
    if not match:
        return None
    duration = (match[1] or "").casefold().strip()
    if line.casefold().startswith("таймер ") and not line.casefold().startswith("таймер на "):
        return None
    rest = duration
    seconds = 0
    while rest:
        part = re.match(r"(?:(\d{1,6}|[а-яё]+(?:\s+[а-яё]+)??)\s*)??"
                        r"(час(?:а|ов)?|ч|минут(?:у|ы|а)?|мин|м|секунд(?:у|ы|а)?|сек|с)\b", rest)
        if not part:
            break
        amount = part[1] or "1"
        value = int(amount) if amount.isdecimal() else _spoken_numbers().get(amount)
        if not value:
            break
        seconds += value * {"ч": 3600, "м": 60, "с": 1}[part[2][0]]
        rest = re.sub(r"^,?\s*(?:и\s+)?", "", rest[part.end():])
    if rest or not 1 <= seconds <= 2_147_483:
        return Result(Reply("Укажи длительность, например «Поставь таймер на 15 минут»."))
    return Result(Reply(f"Поставила таймер на {duration}."), timer_seconds=seconds)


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
    if line.startswith("/"):
        return Result(Reply("Скажи обычной фразой, например «Открой браузер» или «Создай текстовый файл»."))
    if short in ("команды для файлов", "помощь с файлами"):
        return Result(actions.run_command(text, cfg, memory, cancel, generating, progress, confirm))
    # Отрицания в имени документа («не трогать.txt») не относятся к просьбе.
    instruction = re.sub(r'"[^"\n]+"|«[^»\n]+»', "…", line)
    if line.startswith(('"', "«")) or EXPLANATION.search(instruction):
        return None
    website = actions.open_website(line, cancel)
    if website:
        return Result(website)
    local = PREFIX.sub("", line)
    result = _timer(TAIL.sub("", local.rstrip(" .!?"))) or _create_text(local, cancel)
    if result:
        return result
    intent = _direct(local)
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
        elif app := re.fullmatch(r"(?:открой|запусти)\s+(?:мне\s+)?(?:программу\s+)?(?!файл\b|папку\b)([\w][\w .+#-]{0,79})[!?]?", line, re.I):
            intent = Intent("open_app", app[1].rstrip(" ."))
        else:
            if re.match(r"^(?:кто|почему|зачем|когда появились|чем отличается|что думаешь|"
                        r"что ты думаешь|расскажи|объясни|посоветуй|придумай|сочини|"
                        r"как дела|мне интересно|давай поговорим)\b", local, re.I):
                return None
            intent = classify(line, cancel, cfg.economy)
    if intent is None:
        return None
    if resource and not intent.path and intent.action in ("read", "edit", "packages", "open", "append"):
        if REFERENCE.search(line):
            intent = replace(intent, path=resource)
    return _execute(intent, *callbacks)
