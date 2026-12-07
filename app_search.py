"""Resolve spoken application names against installed Windows shortcuts."""
import ctypes
import os
import stat
import threading
import re
import time
from app_names import normalized, query_variants, score
from functools import lru_cache
from pathlib import Path

from brain import Reply
from app_identity import (PACKAGES, INSTALLED, SHORTCUT, INSTALLER, REMOVER, UNRESOLVED,
                          inspect, registered_apps, role)


@lru_cache(maxsize=1)
def shortcuts(period):
    items = {}
    roots = [Path(os.environ[key]) / "Microsoft/Windows/Start Menu/Programs"
             for key in ("APPDATA", "ProgramData") if os.environ.get(key)]
    for root in roots:
        for path in root.rglob("*.lnk"):
            items.setdefault(normalized(path.stem), path)
    for root in [Path.home(), *(Path(os.environ[k]) for k in ("OneDrive", "PUBLIC") if k in os.environ)]:
        for path in (root / "Desktop").glob("*.lnk"):
            items.setdefault(normalized(path.stem), path)
    return items


APP_EXTENSIONS = {".exe", ".lnk", ".appref-ms"} | PACKAGES
_index = {}
_index_lock = threading.Lock()


def drive_roots():
    if os.name != "nt":
        return [Path("/")]
    mask = ctypes.windll.kernel32.GetLogicalDrives()
    roots = {Path(f"{chr(65 + i)}:/") for i in range(26) if mask & (1 << i)}
    if hasattr(os, "listvolumes"):
        try:
            volumes = os.listvolumes()
        except OSError:
            volumes = []
        for volume in volumes:
            try:
                roots.update(map(Path, os.listmounts(volume)))
            except OSError:
                continue
    return sorted(roots)


def check_cancelled(cancel):
    if cancel is not None and cancel.is_set():
        raise InterruptedError


def disk_apps(root, cancel, progress):
    now = time.monotonic()
    with _index_lock:
        cached = _index.get(root)
    if cached and now < cached[0]:
        return cached[1]
    if progress:
        progress(f"Ищу приложения на {root}")
    found = []
    pending = [root]
    while pending:
        check_cancelled(cancel)
        directory = pending.pop()
        try:
            with os.scandir(directory) as entries:
                for entry in entries:
                    check_cancelled(cancel)
                    try:
                        if entry.is_dir(follow_symlinks=False):
                            # Volume mount points are scheduled separately. Other
                            # directory links can lead back to an ancestor.
                            attrs = getattr(entry.stat(follow_symlinks=False), "st_file_attributes", 0)
                            if not attrs & stat.FILE_ATTRIBUTE_REPARSE_POINT:
                                pending.append(entry.path)
                        elif os.path.splitext(entry.name)[1].lower() in APP_EXTENSIONS and entry.is_file():
                            found.append(Path(entry.path))
                    except OSError:
                        continue
        except InterruptedError:
            raise
        except OSError:
            if directory == root:
                return []
    check_cancelled(cancel)
    with _index_lock:
        _index[root] = (time.monotonic() + 300, found)
    return found


def application(query, search_only=False, cancel=None, progress=None):
    check_cancelled(cancel)
    requested = Path(query.strip(' "«»'))
    if requested.is_absolute() and requested.suffix.lower() in APP_EXTENSIONS:
        if not requested.is_file():
            return Reply(f"Файл не найден: {requested}")
        info = inspect(requested, registered_apps(int(time.monotonic() // 60)))
        if search_only or info.kind in {INSTALLER, REMOVER, UNRESOLVED}:
            return Reply(f"{info.kind} — {requested}")
        check_cancelled(cancel)
        os.startfile(str(requested))
        return Reply(f"Открыла {requested.stem}.")
    q = normalized(query)
    if not q:
        return Reply("Укажи название приложения.")
    variants = query_variants(q)

    @lru_cache(maxsize=None)
    def similarity(name):
        return max(score(v, name) for v in variants)

    known = shortcuts(int(time.monotonic() // 60))
    matches = {p: (similarity(name), True) for name, p in known.items()
               if similarity(name) >= 0.72 and p.is_file()}
    for root in drive_roots():
        for path in disk_apps(root, cancel, progress):
            check_cancelled(cancel)
            weight = similarity(normalized(path.stem))
            if weight < 0.72:
                # Match compact distribution names such as ProductSetup64.exe.
                base = re.sub(r"(?:setup|installer|uninstaller|bootstrapper)[-_. 0-9x]*(?:exe)?$", "",
                              path.stem, flags=re.I).strip("-_. ")
                if base != path.stem and base:
                    weight = max(weight, similarity(normalized(base)))
                elif role(path.stem) and not base:
                    weight = max(weight, similarity(normalized(path.parent.name)))
            if weight >= 0.72 and path not in matches and path.is_file():
                matches[path] = (weight, False)

    registry = registered_apps(int(time.monotonic() // 60))
    distinct = {}
    for path, (weight, known_path) in matches.items():
        check_cancelled(cancel)
        info = inspect(path, registry, known_path)
        # Two shortcuts with different arguments may launch distinct applications.
        key = (info.target, info.args, info.kind if info.kind in {INSTALLER, REMOVER, UNRESOLVED} else "")
        priority = (weight, info.kind in {INSTALLED, SHORTCUT}, known_path)
        if key not in distinct or priority > distinct[key][0]:
            distinct[key] = (priority, info)

    check_cancelled(cancel)
    ordered = sorted(distinct.values(), key=lambda pair: (
        pair[1].kind in {INSTALLER, REMOVER, UNRESOLVED}, -pair[0][0], not pair[0][1], pair[1].path))
    if not ordered:
        return Reply("Не нашла похожее приложение на доступных дисках.")
    usable = [(rank, info) for rank, info in ordered if info.kind not in {INSTALLER, REMOVER, UNRESOLVED}]
    if not search_only and "pycharm" in variants:
        launchers = [(rank, info) for rank, info in usable
                     if info.target.name.casefold() in {"pycharm64.exe", "pycharm.exe"}
                     and not info.args.strip() and info.target.parent.name.casefold() == "bin"]
        if launchers:
            def preference(item):
                rank, info = item
                release = re.search(r"\b(20\d{2}(?:\.\d+)+)", info.target.parent.parent.name)
                version = tuple(map(int, release[1].split("."))) if release else ()
                return (info.kind == INSTALLED, rank[2], version,
                        info.target.name.casefold() == "pycharm64.exe")

            _, selected = max(launchers, key=preference)
            check_cancelled(cancel)
            os.startfile(str(selected.target))
            return Reply("Открыла PyCharm.")
    if not search_only and usable:
        best = usable[0][0][0]
        close = [(rank, info) for rank, info in usable if best - rank[0] < 0.055]
        confirmed = [(rank, info) for rank, info in close if info.kind == INSTALLED]
        choices = confirmed or close
        uncertain_copy = (len(usable) < len(ordered) and not choices[0][0][1])
        if len(choices) == 1 and choices[0][0][0] >= 0.80 and not uncertain_copy:
            selected = choices[0][1]
            check_cancelled(cancel)
            os.startfile(str(selected.path))
            return Reply(f"Открыла приложение {selected.path.stem}.\n{selected.target}")
    rows = []
    for _, info in ordered[:12]:
        detail = f" → {info.target}" if info.target != info.path else ""
        rows.append(f"{info.kind} — {info.path}{detail}")
    total = f" (первые 12 из {len(ordered)})" if len(ordered) > 12 else ""
    hint = ("Для запуска укажи «Открой приложение» и полный путь программы."
            if usable else "Подходящая программа для запуска не найдена.")
    return Reply(f"Результаты проверки{total}:\n" + "\n".join(rows) + "\n" + hint)
