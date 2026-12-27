"""Индекс только выбранной папки. В памяти остаются имена, позиции и контрольные суммы."""
import ast
import hashlib
import os
import re
import stat
from dataclasses import dataclass
from pathlib import Path

from file_editor import Document, check_cancelled
from memory import source_sensitive, terms

LANGUAGES = {".py", ".pyw", ".js", ".jsx", ".ts", ".tsx", ".java", ".cs", ".cpp",
             ".c", ".hpp", ".h", ".rs", ".go", ".kt", ".swift", ".html", ".css"}
IGNORE = {"__pycache__", "build", "dist", "venv", "env", "node_modules", "vendor", "target",
          "site-packages", "coverage", "out", "models", "assets", "bin", "obj", "packages"}
PRIVATE = re.compile(r"(^|[._-])(creds?|credentials?|tokens?|secrets?|passwords?|private|keys?|auth|id_rsa)([._-]|$)", re.I)
OTHER = re.compile(r"^\s*(?:(?:export|default|public|private|static|abstract|async|pub)\s+)*"
                   r"(?:(class|interface|struct|enum|function|func|fn|fun)\s+([A-Za-z_$][\w$]*)"
                   r"|(?:let|const|var)\s+([\w$]+)\s*=\s*(?:async\s*)?(?:function|\([^)]*\)\s*=>)"
                   r"|(?:[A-Za-z_][\w<>:*&?]*\s+)+(\w+)\s*\([^;]*\)\s*(?:\{|$))")
TRACE = re.compile(r'File\s+["\x27]([^"\x27\r\n]+)["\x27],\s+line\s+(\d{1,8})', re.I)


def excluded(name):
    return name.startswith(".") or name.casefold() in IGNORE or PRIVATE.search(name)


def linked(path):
    return path.is_symlink() or bool(getattr(path.lstat(), "st_file_attributes", 0)
                                     & stat.FILE_ATTRIBUTE_REPARSE_POINT)


def safe_path(root, relative, new=False):
    rel = Path(relative)
    if (rel.is_absolute() or rel.drive or not rel.parts or rel.suffix.lower() not in LANGUAGES
            or any(excluded(p) or ":" in p or "\n" in p or "\r" in p for p in rel.parts)):
        raise ValueError("Недопустимый путь к исходнику.")
    path = root / rel
    if root.resolve(strict=True) != root or path.resolve(strict=False) != path:
        raise ValueError("Корень или файл проекта заменён ссылкой.")
    if new and not path.exists():
        if not path.parent.is_dir() or path.is_symlink():
            raise ValueError("Папка нового файла недоступна.")
    elif linked(path) or not path.is_file() or path.stat().st_nlink != 1:
        raise ValueError("Выбери обычный файл без ссылок.")
    return path


@dataclass(frozen=True)
class Symbol:
    name: str
    kind: str
    start: int
    end: int


@dataclass(frozen=True)
class Source:
    name: str
    digest: bytes
    symbols: tuple
    lines: int
    problem: str = ""


def symbols(path, text):
    if path.suffix.casefold() in {".py", ".pyw"}:
        try:
            tree = ast.parse(text, path.name)
        except (ValueError, SyntaxError, RecursionError) as exc:
            return (), f"Строка {getattr(exc, 'lineno', '?')} · {getattr(exc, 'msg', str(exc))}"
        items = []

        def walk(node, scope):
            for child in ast.iter_child_nodes(node):
                name = scope
                if isinstance(child, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
                    start = min([child.lineno, *(d.lineno for d in child.decorator_list)])
                    name = scope + child.name + "."
                    kind = "класс" if isinstance(child, ast.ClassDef) else "функция"
                    items.append(Symbol(name[:-1], kind, start, child.end_lineno))
                if len(items) < 400:
                    walk(child, name)
        try:
            walk(tree, "")
        except RecursionError:
            return (), "Слишком большая вложенность"
        return tuple(items[:400]), ""
    items = []
    for number, line in enumerate(text.splitlines(), 1):
        m = OTHER.match(line[:400])
        if m:
            items.append(Symbol(m[2] or m[3] or m[4], m[1] or "функция", number, number))
            if len(items) >= 400:
                break
    return tuple(items), ""


class Project:
    def __init__(self, folder, cancel):
        self.root = Path(folder).resolve(strict=True)
        if not self.root.is_dir() or self.root == self.root.parent:
            raise ValueError("Выбери папку конкретного проекта.")
        self.files = {}
        self.skipped = 0
        self.limited = False
        total, count, indexed = 0, 0, 0
        folders = [self.root]
        while folders:
            check_cancelled(cancel)
            current = folders.pop()
            try:
                stream = os.scandir(current)
            except OSError:
                self.skipped += 1
                continue
            with stream:
                for entry in stream:
                    check_cancelled(cancel)
                    count += 1
                    if count > 25000 or len(self.files) >= 2000 or total >= 24_000_000 or indexed >= 30000:
                        self.limited = True
                        break
                    if excluded(entry.name):
                        continue
                    path = Path(entry.path)
                    try:
                        if linked(path):
                            continue
                        if entry.is_dir(follow_symlinks=False):
                            if len(path.relative_to(self.root).parts) < 20:
                                folders.append(path)
                            continue
                        if path.suffix.lower() not in LANGUAGES or path.name.endswith(".min.js"):
                            continue
                        name = path.relative_to(self.root).as_posix()
                        doc = Document.load(safe_path(self.root, name))
                        if doc.before is None or source_sensitive(doc.text):
                            self.skipped += 1
                            continue
                        total += len(doc.before)
                        definitions, error = symbols(path, doc.text)
                        indexed += len(definitions)
                        self.files[name] = Source(name, hashlib.sha256(doc.before).digest(), definitions,
                                                  len(doc.text.splitlines()), error)
                    except (OSError, ValueError, RuntimeError):
                        self.skipped += 1
            if self.limited:
                break
        self.files = dict(sorted(self.files.items()))

    def summary(self):
        symbols_count = sum(len(file.symbols) for file in self.files.values())
        errors = sum(bool(f.problem) for f in self.files.values())
        return (f"{self.root.name}   ·   Файлы {len(self.files)}   ·   Определения {symbols_count}"
                f"   ·   Ошибки {errors}   ·   Пропуски {self.skipped}"
                + ("   ·   Достигнут лимит" if self.limited else ""))

    def load(self, name):
        if name not in self.files:
            raise ValueError("Файл вне текущего индекса.")
        doc = Document.load(safe_path(self.root, name))
        if doc.before is None or hashlib.sha256(doc.before).digest() != self.files[name].digest:
            raise ValueError(f"{name} изменён. Обнови индекс.")
        return doc

    def search(self, query):
        key = query.casefold().strip()
        for file in self.files.values():
            if key in file.name.casefold():
                yield file.name, None
            if key:
                for sym in file.symbols:
                    if key in sym.name.casefold():
                        yield file.name, sym

    def trace_locations(self, text):
        for raw, number in TRACE.findall(text)[-6:]:
            path = raw.replace("\\", "/")
            matches = [f for f in self.files if path == f or path.endswith("/" + f)]
            if matches:
                yield max(matches, key=len), int(number)

    def excerpts(self, query, selected=(), budget=7500, exclude=""):
        """Строки из traceback и выбранные определения важнее совпадений по словам."""
        words = terms(query)
        candidates = [(100, name, line) for name, line in self.trace_locations(query)]
        chosen = {name: sym for name, sym in selected if name in self.files}
        for name, sym in chosen.items():
            candidates.append((90 if sym else 70, name, sym.start if sym else 1))
        for name, file in self.files.items():
            score = len(words & terms(Path(name).stem.replace("_", " ")))
            if score:
                candidates.append((score, name, 1))
            for definition in file.symbols:
                count = len(words & (terms(definition.name) | terms(definition.name.replace("_", " "))))
                if count:
                    candidates.append(((75 if name in chosen else 0) + min(12, score + count * 4), name, definition.start))
        chunks, used = [], set()
        for _, name, number in sorted(candidates, reverse=True):
            if name == exclude or name in used:
                continue
            lines = self.load(name).text.splitlines()
            start = max(0, min(len(lines), number - 1) - 8)
            chunk = f"{name} · {start+1}\n" + "\n".join(lines[start:start+36])
            chunk = chunk[:min(2200, budget)]
            chunks.append(chunk)
            budget -= len(chunk)
            used.add(name)
            if budget < 150 or len(chunks) == 5:
                break
        return chunks
