import asyncio
import codecs
import difflib
import json
from dataclasses import dataclass
from pathlib import Path

import httpx
from PySide6.QtCore import QIODevice, QSaveFile
from PySide6.QtWidgets import QDialogButtonBox, QPlainTextEdit, QLabel

from dialogs import Window
from jobs import cancellable
from settings import MODEL, OLLAMA


@dataclass
class Document:
    path: Path
    before: bytes | None
    encoding: str
    text: str

    @classmethod
    def load(cls, name):
        path = Path(name).resolve()
        if not path.exists():
            return cls(path, None, "utf-8", "")
        with path.open("rb") as stream:
            raw = stream.read(128001)
        if len(raw) > 128000:
            raise ValueError("Выбери текстовый файл до 128 КБ.")
        encoding = "utf-8-sig" if raw.startswith(codecs.BOM_UTF8) else "utf-8"
        if raw.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
            encoding = "utf-16-le" if raw.startswith(codecs.BOM_UTF16_LE) else "utf-16-be"
            text = raw[2:].decode(encoding)
        else:
            text = raw.decode(encoding)
        if "\0" in text:
            raise ValueError("Выбран двоичный файл.")
        return cls(path, raw, encoding, text)

    def save(self, content):
        if self.before == b"" or self.before is None or "\r\n" in self.text:
            content = content.replace("\r\n", "\n").replace("\n", "\r\n")
        raw = content.encode(self.encoding)
        if self.encoding.startswith("utf-16"):
            raw = self.before[:2] + raw
        if self.before is None:
            with self.path.open("xb") as stream:
                stream.write(raw)
            return
        if self.path.read_bytes() != self.before:
            raise ValueError("Файл изменился после открытия. Открой свежую версию.")
        target = QSaveFile(str(self.path))
        if not target.open(QIODevice.OpenModeFlag.WriteOnly) or target.write(raw) != len(raw) or not target.commit():
            raise OSError(target.errorString())


async def _generate(doc, task):
    if len(doc.text) + len(task) > 20000:
        raise ValueError("Для генерации выбери файл и запрос общей длиной до 20 000 символов.")
    async with httpx.AsyncClient(base_url=OLLAMA, timeout=180, trust_env=False) as client:
        res = await client.post("/api/chat", json={
            "model": MODEL, "stream": False, "format": {
                "type": "object", "required": ["content"],
                "properties": {"content": {"type": "string"}}},
            "messages": [{"role": "system", "content":
                "Редактируй один файл по запросу пользователя. Верни весь новый файл в JSON-поле content. "
                "Сохрани остальные части файла. Без Markdown-обёрток и многоточий вместо кода."},
                {"role": "user", "content": json.dumps({"file": doc.path.name, "original": doc.text,
                  "request": task}, ensure_ascii=False)}],
            "options": {"num_ctx": 16384, "num_predict": 8192, "temperature": 0.1}})
        res.raise_for_status()
        reply = res.json()
        if reply.get("done_reason") == "length":
            raise ValueError("Модель не закончила файл. Попробуй меньший файл.")
        result = json.loads(reply["message"]["content"])["content"]
        if not isinstance(result, str):
            raise ValueError("Модель вернула неверный формат файла.")
        return result


def generate_file(doc, task, cancel):
    return asyncio.run(cancellable(_generate(doc, task), cancel))


def review(parent, doc, content):
    dialog = Window("Изменения файла", parent)
    dialog.page.addWidget(QLabel(str(doc.path)))
    changes = QPlainTextEdit()
    changes.setReadOnly(True)
    changes.setPlainText("\n".join(difflib.unified_diff(
        doc.text.splitlines(), content.splitlines(), "До", "После", lineterm="")) or
        "Изменились только окончания строк.")
    dialog.page.addWidget(changes)
    buttons = QDialogButtonBox()
    buttons.addButton("Сохранить", QDialogButtonBox.ButtonRole.AcceptRole)
    buttons.addButton("Отмена", QDialogButtonBox.ButtonRole.RejectRole)
    buttons.accepted.connect(dialog.accept)
    buttons.rejected.connect(dialog.reject)
    dialog.page.addWidget(buttons)
    dialog.resize(740, 540)
    accepted = bool(dialog.exec())
    dialog.deleteLater()
    return accepted
