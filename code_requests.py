"""Явный выбор IDE голосом или текстом. Не принимаем от модели путь к редактору."""
import re

from intents import Intent
from natural_phrases import CODE, MULTIPLE, PREFIX, TAIL

NAME = (r"(?:(?:vs\s*cod[eеr]|visual\s+studio\s+code|(?:ви\s*эс|вс|вэ\s*эс)\s*код"
        r"|ви[жз]уал\s+студи[оа]\s+код)|(?:py\s*charm|пай\s*чарм))")
OPEN = r"(?:открой|откроешь|открыть|запусти|запустить)(?:\s+мне)?"
WRITE = r"(?:напиши|написать|создай|создать|сгенерируй|сделай|сделать)"
EDIT = r"(?:измени|изменить|исправь|поправь|отредактируй|доработай|добавь|убери)"
LAST = re.compile(r"(?:его|её|ее|это|(?:(?:мой|этот|последний|созданный)\s+)?(?:код|скрипт|файл|проект))", re.I)


def editor_request(text, resource=""):
    line = TAIL.sub("", text.strip().rstrip(".!?"))
    for _ in range(3):
        line = PREFIX.sub("", line)
    if not line or "\n" in line or "~~~" in line or "\x60\x60\x60" in line:
        return None
    # Whisper может склеить «в ви эс код» с названием будущей программы.
    line = re.sub(rf"^({WRITE})(?:\s+мне)?\s+вис[- ]код(?:[- ]+|$)", r"\1 в VS Code ", line, flags=re.I)
    masked = re.sub(r'"[^"]*"|«[^»]*»', lambda match: " " * len(match[0]), line)
    matches = list(re.finditer(rf"\b{NAME}\b", masked, re.I))
    if len(matches) != 1:
        return None
    match = matches[0]
    editor = "pycharm" if match[0].casefold().startswith(("py", "пай")) else "vscode"
    left, right = line[:match.start()].strip(), line[match.end():].strip(" ,:")
    if re.fullmatch(OPEN, left, re.I):
        if not right:
            return Intent("ide", editor=editor)
        if re.match(rf"и\s+{WRITE}\b", right, re.I):
            body = re.sub(r"^и\s+", "", right, flags=re.I)
        elif re.match(r"^(?:с\s+)?(?:проект|папк|файл)", right, re.I):
            body = "открой " + re.sub(r"^с\s+", "", right, flags=re.I)
        else:
            return None
    else:
        location = re.search(r"(?:^|\s+(?:и\s+открой\s+)?)(?:в|через|с помощью)(?:\s+редактора?)?$", left, re.I)
        if not location:
            return None
        body = (left[:location.start()].rstrip(" ,") + " " + right).strip()
    body = re.sub(r"^(?:а\s+)?теперь\s+", "", body, flags=re.I)
    body = re.sub(r"^(\w+)[,\s]+(?:(?:пожалуйста|мне)[,\s]+){1,2}", r"\1 ", body, flags=re.I)
    if MULTIPLE.search(body) or re.search(r"\b(?:не надо|нельзя|никогда|вместо)\b", body, re.I):
        return None
    if opened := re.fullmatch(rf"{OPEN}(?:\s+(.+))?", body, re.I):
        target = (opened[1] or "").strip()
        if LAST.fullmatch(target):
            target = resource
        else:
            target = re.sub(r"^(?:проект(?:ом)?|папку|папкой|файл(?:ом)?)\s+", "", target, flags=re.I)
        return Intent("ide_file", path=target, editor=editor)
    if edit := re.fullmatch(rf'{EDIT}\s+(?:файл\s+)?("[^"]+"|«[^»]+»)\s*[:,—-]?\s*(.*)', body, re.I):
        return Intent("edit", edit[2], edit[1], editor=editor)
    if re.match(rf"{EDIT}\b", body, re.I):
        return Intent("edit", body, resource, editor=editor)
    if request := CODE.fullmatch(body):
        return Intent("code", request[1].strip(), editor=editor)
    if request := re.fullmatch(rf"{WRITE}(?:\s+(.+))?", body, re.I):
        task = (request[1] or "").strip()
        if re.fullmatch(r"(?:(?:python|питон)[- ])?(?:код|программу|скрипт)", task, re.I):
            task = ""
        return Intent("code", task, editor=editor)
    return None


def explain_traceback(trace):
    """Короткая локальная диагностика остаётся доступной при отключённой Ollama."""
    from project_index import TRACE
    hints = {
        "SyntaxError": "Проверь скобки, кавычки и двоеточия на отмеченной и предыдущей строках.",
        "IndentationError": "Выровняй отступ блока и проверь смешение табуляции с пробелами.",
        "NameError": "Убедись, что имя определено или импортировано до обращения.",
        "ModuleNotFoundError": "Проверь имя модуля и интерпретатор выбранного окружения.",
        "ImportError": "Проверь экспортируемое имя и циклические импорты.",
        "AttributeError": "Проверь тип объекта и случай, когда вместо него получено None.",
        "TypeError": "Сопоставь типы аргументов и сигнатуру вызываемой функции.",
        "ValueError": "Проверь формат входных данных и допустимый диапазон значения.",
        "KeyError": "Проверь наличие ключа в словаре перед чтением.",
        "IndexError": "Сравни индекс с длиной последовательности.",
        "FileNotFoundError": "Проверь рабочую папку и путь к файлу.",
        "ZeroDivisionError": "Обработай нулевое значение делителя.",
    }
    frames = TRACE.findall(trace)
    errors = re.findall(r"(?m)^\s*([\w.]+(?:Error|Exception))\s*:(.*)$", trace)
    if not errors:
        return ""
    name, message = errors[-1]
    result = [name + " · " + message.strip()[:360]]
    if frames:
        path, line = frames[-1]
        result.append(f"{path} · строка {line}")
    result.append(hints.get(name.split(".")[-1], "Начни с последнего вызова в трассировке и проверь его входные данные."))
    return "\n".join(result)
