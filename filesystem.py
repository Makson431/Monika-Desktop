import fnmatch
import os
import re
import shutil
import sys
from urllib.parse import unquote as decode_uri, urlsplit
from dataclasses import dataclass
from pathlib import Path

from system_apps import open_default, show_created
from brain import Reply
from emotions import Emotion
from file_editor import Document, check_cancelled, disk_roots, generate_file, validate_python
from project_packages import prepare_project


HELP = """Можешь описать задачу своими словами. Файлы читаю без дополнительных подтверждений.
Перед удалением или заменой файла уточню действие. Если путь содержит пробелы, используй кавычки.

Прочитай файл "C:\\папка\\текст.txt"
Покажи файлы в папке "D:\\Проекты"
Найди файл *.py в папке "D:\\Проекты"
Найди файл report.txt
Создай папку "D:\\Новая папка"
Создай файл "D:\\Новая папка\\текст.txt": Привет!
Запиши в файл "D:\\Новая папка\\текст.txt": Новый текст
Добавь в файл "D:\\Новая папка\\текст.txt": Ещё одна строка
Измени файл "D:\\Проекты\\main.py": добавь обработку ошибок
Скопируй файл "D:\\Проекты\\main.py" в "C:\\Копии\\main.py"
Перемести файл "C:\\Копии\\main.py" в "D:\\Архив\\main.py"
Переименуй файл "D:\\Архив\\main.py" в example.py
Открой файл "D:\\Архив\\example.py"
Удали файл "D:\\Архив\\example.py"

Без указания папки поиск идёт по всем локальным дискам.
Напиши код для калькулятора — создам новый .py на диске со свободным местом и открою PyCharm."""

HELP += ('\nПеред установкой пакетов покажу список для подтверждения.'
         '\nУстанови зависимости для проекта "D:\\Проект"'
         '\nУстанови пакеты requests pillow в "D:\\Проект"')


if os.name != "nt":
    HELP = re.sub(r'[CD]:\\([^\n"]*)', lambda m: "~/" + m[1].replace("\\", "/"), HELP)


@dataclass(frozen=True)
class FileCommand:
    operation: str
    source: str = ""
    target: str = ""
    content: str = ""


PREFIXES = (
    ("read", r"(?:/прочитай|прочитай(?:\s+файл)?|покажи\s+(?:файл|содержимое\s+файла))"),
    ("list", r"(?:/папка|покажи\s+файлы(?:\s+в\s+папке)?|покажи\s+содержимое\s+папки)"),
    ("mkdir", r"(?:/создай-папку|создай\s+(?:новую\s+)?папку)"),
    ("create", r"(?:/создай-файл|создай\s+(?:новый\s+)?файл)"),
    ("write", r"(?:/запиши|(?:запиши|напиши)\s+в\s+файл|перезапиши\s+файл)"),
    ("append", r"(?:/добавь|добавь\s+в\s+файл)"),
    ("edit", r"(?:/измени|(?:измени|отредактируй|исправь)\s+файл)"),
    ("copy", r"(?:/копируй|/скопируй|скопируй(?:\s+файл)?)"),
    ("move", r"(?:/перемести|перемести(?:\s+файл)?)"),
    ("rename", r"(?:/переименуй|переименуй(?:\s+файл)?)"),
    ("delete", r"(?:/удали|удали\s+(?:файл|папку))"),
    ("open", r"(?:/открой|открой\s+(?:файл|папку))"),
    ("search", r"(?:/найди|найди\s+файлы?)"),
)


def unquote(value):
    value = value.strip()
    if len(value) >= 2 and (value[0], value[-1]) in {('"', '"'), ("«", "»")}:
        return value[1:-1]
    return value


def file_path(value):
    value = unquote(value)
    if not value:
        raise ValueError("Укажи путь к файлу или папке. Напиши «Команды для файлов».")
    if sys.platform.startswith("linux") and value.startswith("file:"):
        uri = urlsplit(value)
        if uri.netloc not in ("", "localhost") or not uri.path.startswith("/") or uri.query or uri.fragment:
            raise ValueError("Укажи локальный путь Linux или ссылку file:/// на файл.")
        return Path(os.path.abspath(decode_uri(uri.path)))
    return Path(os.path.abspath(Path(os.path.expandvars(value)).expanduser()))


def split_content(value, required=True):
    value = value.strip()
    if value.startswith(('"', "«")):
        end = value.find('"' if value[0] == '"' else "»", 1)
        if end < 0:
            raise ValueError("Закрой кавычки в пути. Напиши «Команды для файлов».")
        path, rest = value[:end + 1], value[end + 1:].lstrip(" \t")
        if rest.startswith(":"):
            return unquote(path), rest[1:].removeprefix(" ")
        if rest.startswith(("\n", "\r\n")):
            return unquote(path), rest.lstrip("\r\n")
        if not rest and not required:
            return unquote(path), ""
    else:
        match = re.search(r":(?=\s)|\r?\n", value)
        if match:
            return value[:match.start()].strip(), value[match.end():].removeprefix(" ")
        if not required:
            return value, ""
    raise ValueError('Укажи путь, двоеточие и текст: Запиши в файл "D:\\текст.txt": Привет')


def split_paths(value, optional=False):
    token = r'(?:"[^"\r\n]+"|«[^»\r\n]+»|\S+)'
    match = re.fullmatch(rf"({token})\s+(?:в(?:\s+папку|\s+папке)?|->)\s+(.+)", value, re.I | re.S)
    if match:
        return unquote(match[1]), unquote(match[2])
    if optional:
        return unquote(value), ""
    raise ValueError('Укажи два пути: Скопируй файл "D:\\a.txt" в "C:\\Копии\\a.txt"')


def parse_file_command(line):
    if line.casefold().rstrip(" .!?") in {"/файлы", "команды для файлов", "помощь с файлами"}:
        return FileCommand("help")
    for operation, prefix in PREFIXES:
        match = re.fullmatch(rf"{prefix}(?:\s+(.+))?", line, re.I | re.S)
        if not match:
            continue
        value = (match[1] or "").strip()
        if not value:
            raise ValueError("Укажи путь или имя файла. Напиши «Команды для файлов».")
        if operation in {"create", "write", "append", "edit"}:
            path, content = split_content(value, required=operation != "create")
            if not path:
                raise ValueError("Укажи путь к файлу. Напиши «Команды для файлов».")
            if operation == "edit" and not content.strip():
                raise ValueError("Опиши, что изменить в файле после двоеточия.")
            return FileCommand(operation, path, content=content)
        if operation in {"copy", "move", "rename", "search"}:
            source, target = split_paths(value, optional=operation == "search")
            return FileCommand(operation, source, target)
        return FileCommand(operation, unquote(value))
    return None


def _search(command, cancel):
    roots = [file_path(command.target)] if command.target else disk_roots()
    pattern = command.source.casefold()
    found = []
    for root in roots:
        check_cancelled(cancel)
        if not root.is_dir():
            raise NotADirectoryError(str(root))
        for folder, directories, files in os.walk(root, followlinks=False):
            check_cancelled(cancel)
            # Junctions can point back to an ancestor on Windows even with followlinks=False.
            visible = []
            for name in directories:
                try:
                    item = Path(folder) / name
                    if sys.platform.startswith("linux") and not command.target and item in (Path("/proc"), Path("/sys"), Path("/dev")):
                        continue
                    if not item.is_symlink() and not (getattr(item.lstat(), "st_file_attributes", 0) & 0x400):
                        visible.append(name)
                except OSError:
                    continue
            directories[:] = visible
            for name in files:
                check_cancelled(cancel)
                if fnmatch.fnmatchcase(name.casefold(), pattern):
                    found.append(str(Path(folder) / name))
                    if len(found) >= 80:
                        return Reply("Первые 80 найденных файлов:\n" + "\n".join(found)[:10000])
    return Reply("Найденные файлы:\n" + "\n".join(found)[:10000] if found else "Файлы не найдены.")


def run_file_command(command, cancel, generating=None, progress=None, *, confirm=None):
    check_cancelled(cancel)
    operation = command.operation
    if operation == "help":
        return Reply(HELP)
    if operation == "search":
        return _search(command, cancel)
    path = file_path(command.source)
    if operation == "read":
        doc = Document.load(path)
        if doc.before is None:
            raise FileNotFoundError(str(path))
        content = doc.text[:10000]
        suffix = "\n…Показаны первые 10 000 символов." if len(doc.text) > len(content) else ""
        return Reply(f"{path}\n\n{content or '(пустой файл)'}{suffix}")
    if operation == "list":
        if not path.is_dir():
            raise NotADirectoryError(str(path))
        entries = []
        with os.scandir(path) as items:
            for item in items:
                check_cancelled(cancel)
                entries.append(("[Папка] " if item.is_dir(follow_symlinks=False) else "") + item.name)
                if len(entries) >= 200:
                    entries.append("…Показаны первые 200 элементов.")
                    break
        return Reply(f"{path}\n\n" + ("\n".join(sorted(entries, key=str.casefold))[:10000] or "Папка пуста."))
    if operation == "mkdir":
        check_cancelled(cancel)
        path.mkdir(parents=True, exist_ok=True)
        return Reply(f"Создала папку:\n{path}", Emotion.HAPPY)
    if operation in {"create", "write", "append", "edit"}:
        if operation == "create" and path.exists():
            raise FileExistsError("Файл уже существует. Для замены используй «Запиши в файл»: " + str(path))
        doc = Document.load(path)
        if operation == "edit":
            if doc.before is None:
                raise FileNotFoundError(str(path))
            if generating:
                generating()
            content = generate_file(doc, command.content, cancel)
            if path.suffix.lower() == ".py":
                validate_python(content, path.name)
        elif operation == "append":
            separator = "\n" if doc.text and not doc.text.endswith(("\n", "\r")) else ""
            content = doc.text + separator + command.content
        else:
            content = command.content
        check_cancelled(cancel)
        doc.save(content)
        details = "\n\n" + show_created(doc.path, cancel) if doc.before is None else ""
        if path.suffix.casefold() in {".py", ".pyw"}:
            try:
                environment = prepare_project(path, cancel, progress=progress, always=False, confirm=confirm)
                if environment.python is not None or environment.declined:
                    details += "\n\n" + environment.describe()
            except InterruptedError:
                raise
            except (OSError, ValueError) as exc:
                details += "\n\nФайл сохранён. Установка зависимостей не завершена: " + str(exc)
        return Reply(f"Сохранила файл:\n{path}{details}", Emotion.HAPPY)
    if not path.exists() and not path.is_symlink():
        raise FileNotFoundError(str(path))
    if operation == "open":
        check_cancelled(cancel)
        open_default(path)
        return Reply(f"Открыла:\n{path}")
    if operation == "delete":
        check_cancelled(cancel)
        if path.is_dir() and not path.is_symlink():
            path.rmdir()
        else:
            path.unlink()
        return Reply(f"Удалила:\n{path}")
    target_value = Path(os.path.expandvars(command.target)).expanduser()
    target = file_path(command.target) if operation != "rename" or target_value.is_absolute() or command.target.startswith("file:") else path.parent / target_value
    if target.is_dir():
        target /= path.name
    if target == path:
        raise ValueError("Исходный и конечный пути совпадают.")
    check_cancelled(cancel)
    target.parent.mkdir(parents=True, exist_ok=True)
    if operation == "copy":
        if not path.is_file():
            raise ValueError("Для копирования укажи файл.")
        shutil.copy2(path, target)
        return Reply(f"Скопировала файл:\n{target}", Emotion.HAPPY)
    if operation in {"move", "rename"}:
        shutil.move(str(path), str(target))
        return Reply(f"Переместила:\n{path}\n→ {target}", Emotion.HAPPY)
    raise ValueError("Неизвестная файловая команда.")
