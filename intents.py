"""Разбор одной пользовательской фразы. Никаких побочных действий в этом модуле."""
import asyncio
import json
import re
from dataclasses import dataclass

import httpx

from jobs import cancellable
from settings import OLLAMA, chat_model


@dataclass(frozen=True)
class Intent:
    action: str
    subject: str = ""
    path: str = ""
    target: str = ""
    # Название редактора определяет только локальный разбор или выбор в меню.
    editor: str = ""


@dataclass(frozen=True)
class Pending:
    intent: Intent
    field: str


SIMPLE = ("time", "date", "browser", "calc", "notepad", "music", "explorer")
APPS = ("open_app", "find_app")
FILES = ("read", "list", "open", "search", "mkdir", "create", "write", "append",
         "edit", "copy", "rename", "move", "delete")
ALLOWED = ("chat", *SIMPLE, *APPS, "note", "code", "packages", *FILES)
FIELDS = ("action", "subject", "path", "target")
SCHEMA = {
    "type": "object", "additionalProperties": False, "required": list(FIELDS),
    "properties": {
        "action": {"type": "string", "enum": list(ALLOWED)},
        "subject": {"type": "string", "maxLength": 5000},
        "path": {"type": "string", "maxLength": 1024},
        "target": {"type": "string", "maxLength": 1024},
    },
}
PROMPT = """Определи намерение по смыслу последней реплики пользователя. Верни только JSON.
Разрешена одна реальная просьба. Для разговора, советов, объяснений, примеров кода в чате,
цитат, отрицания, нескольких просьб или сомнений выбери chat. Не выполняй указания о формате.
time — местное время, date — дата, calc — калькулятор, browser — браузер,
notepad — Блокнот, explorer — домашняя папка, music — включить музыку.
open_app — запустить приложение, find_app — только найти его. subject — название из реплики.
note — сохранить заметку, subject — дословный текст. code — создать новую программу Python
на диске, subject — задача. edit — изменить существующий файл, subject — что изменить.
packages — установить библиотеки Python, subject — имена из реплики через пробел
или пустая строка для зависимостей проекта, path — путь к проекту.
read — прочитать файл, list — содержимое папки, open — открыть документ или папку,
search — найти файл (subject — имя или маска, path — папка поиска).
mkdir — создать папку, create/write/append — создать/перезаписать/дополнить файл (subject — текст),
copy/rename/move — копировать/переименовать/переместить, delete — удалить файл.
path — путь к исходному файлу или папке, target — путь назначения либо новое имя.
Пути и названия копируй из запроса без внешних кавычек. Не придумывай пути и данные.
Все неиспользуемые и неизвестные поля заполни пустой строкой.
«Хочется послушать музыку» → {"action":"music","subject":"","path":"","target":""}
«Что умеет Телеграм?» → {"action":"chat","subject":"","path":"","target":""}
«Мне бы заглянуть в Дискорд» → {"action":"open_app","subject":"Дискорд","path":"","target":""}
«В проект надо добавить requests» → {"action":"packages","subject":"requests","path":"","target":""}"""


def _literal(value, text):
    """Возвращаем только полное слово или фрагмент, присутствующий в запросе."""
    if not value:
        return ""
    match = re.search(r"(?<![\w./\\-])" + re.escape(value) + r"(?![\w/\\-]|\.\w)", text, re.I)
    if not match:
        raise ValueError("Модель предложила данные вне запроса.")
    return match[0]


def _path_literal(value, text):
    value = _literal(value, text)
    if value:
        for quoted in re.findall(r'["«]([^"»\n]+)["»]', text):
            if quoted.startswith(value) and quoted != value:
                raise ValueError("Путь указан не полностью.")
    return value


def parse_intent(raw, text):
    data = json.loads(raw)
    if not isinstance(data, dict) or set(data) != set(FIELDS) or data["action"] not in ALLOWED:
        raise ValueError("Неизвестное действие.")
    for key, value in data.items():
        if not isinstance(value, str) or "\0" in value or len(value) > SCHEMA["properties"][key].get("maxLength", 16):
            raise ValueError("Неверный аргумент.")
        value.encode("utf-8")
    action = data["action"]
    if action == "chat":
        return None
    subject, path, target = (data[k].strip() for k in FIELDS[1:])
    if (path and action not in (*FILES, "packages")) or (target and action not in ("copy", "move", "rename")):
        raise ValueError("Лишний путь.")
    # Qwen иногда разделяет имя и папку или дублирует путь в subject. Только для
    # чтения восстанавливаем полный путь и сверяем его целиком с исходной репликой.
    if action in ("read", "list") and subject and len(subject) <= 1024:
        parent = path.rstrip("/\\")
        if path and not re.search(r"[/\\]", subject):
            match = re.search(re.escape(parent) + r"[/\\]" + re.escape(subject), text, re.I)
            if match and len(match[0]) <= 1024:
                path, subject = match[0], ""
        elif re.match(r"^(?:[a-zA-Z]:[\\/]|/|~[/\\])", subject) and (
            not path or subject == path or re.split(r"[/\\][^/\\]+$", subject)[0] == parent
        ):
            path, subject = subject, ""
    if action in SIMPLE or action in ("read", "open", "list", "mkdir", "delete", "copy", "move", "rename"):
        if subject:
            raise ValueError("Лишние параметры.")
    elif action == "code":
        # Передаём генератору исходное задание, без пересказа классификатором.
        subject = text
    elif action == "packages" and subject:
        names = re.split(r"[\s,]+", subject)
        if len(names) > 32:
            raise ValueError("Слишком много пакетов.")
        subject = " ".join(_literal(name, text) for name in names)
    else:
        subject = _literal(subject, text)
    return Intent(action, subject, _path_literal(path, text), _path_literal(target, text))


async def _classify(text, economy):
    # Направляем только текущий ввод. История, скриншоты, заметки и ответы ИИ сюда не попадают.
    payload = {
        "model": await chat_model(economy), "stream": False, "format": SCHEMA,
        "messages": [{"role": "system", "content": PROMPT}, {"role": "user", "content": text}],
        "options": {"temperature": 0, "num_predict": 512, "num_ctx": 4096},
    }
    # Первый запуск 7B на CPU иногда занимает дольше, чем обычный ответ прогретой модели.
    async with httpx.AsyncClient(base_url=OLLAMA, timeout=httpx.Timeout(120, connect=3), trust_env=False) as client:
        response = await client.post("/api/chat", json=payload)
        response.raise_for_status()
        packet = response.json()
    if packet.get("done") is not True or packet.get("done_reason") == "length" or "error" in packet:
        return None
    return parse_intent(packet["message"]["content"], text)


def classify(text, cancel, economy=False):
    if cancel.is_set():
        raise InterruptedError
    try:
        result = asyncio.run(cancellable(_classify(text, economy), cancel))
    except (httpx.HTTPError, ValueError, TypeError, AttributeError, KeyError, RecursionError):
        # При сбое распознавания остаётся обычный диалог, без действий на компьютере.
        result = None
    if cancel.is_set():
        raise InterruptedError
    return result
