"""Discover desktop launchers, macOS bundles and portable applications."""
import configparser
import os
import plistlib
import re
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

from app_names import normalized, query_variants, score
from brain import Reply
from ide import find_pycharm
from system_apps import open_default

INSTALLERS = {".deb", ".rpm", ".dmg", ".pkg", ".mpkg", ".snap", ".flatpakref", ".flatpak"}
INSTALL_NAME = re.compile(r"(?:^|[\W_])(install(?:er)?|uninstall(?:er)?|setup)(?:$|[\W_])", re.I)
_cache_lock = threading.Lock()
_cache = None


def check(cancel):
    if cancel is not None and cancel.is_set():
        raise InterruptedError


def desktop_dirs():
    home = Path.home()
    roots = [Path(os.getenv("XDG_DATA_HOME") or home / ".local/share")]
    roots += [Path(d) for d in (os.getenv("XDG_DATA_DIRS") or "/usr/local/share:/usr/share").split(":") if d]
    roots += [home / ".local/share/flatpak/exports/share", Path("/var/lib/flatpak/exports/share"),
              Path("/var/lib/snapd/desktop")]
    return list(dict.fromkeys(p / "applications" for p in roots))


def descriptor(path, desktop=False):
    ext = path.suffix.lower()
    if ext in INSTALLERS or INSTALL_NAME.search(path.stem):
        return path.stem, "Установщик", None
    if ext == ".app":
        try:
            with (path / "Contents/Info.plist").open("rb") as stream:
                info = plistlib.load(stream)
            executable = info.get("CFBundleExecutable", "")
            if executable and (path / "Contents/MacOS" / executable).is_file():
                return info.get("CFBundleDisplayName") or info.get("CFBundleName") or path.stem, "Приложение", "bundle"
        except (OSError, ValueError, plistlib.InvalidFileException):
            pass
    elif ext == ".desktop" and desktop:
        parser = configparser.ConfigParser(interpolation=None, strict=False)
        try:
            parser.read(path, encoding="utf8")
            entry = parser["Desktop Entry"]
            if (entry.get("Type") == "Application" and entry.get("Hidden", "").lower() != "true"
                    and entry.get("NoDisplay", "").lower() != "true" and (entry.get("Exec") or entry.get("DBusActivatable") == "true")):
                return entry.get("Name[ru]") or entry.get("Name") or path.stem, "Приложение", "desktop"
        except (KeyError, configparser.Error, UnicodeError):
            pass
    elif ext == ".appimage" and path.is_file() and os.access(path, os.X_OK):
        return path.stem, "AppImage", "binary"
    return None


def catalog(cancel, progress):
    global _cache
    with _cache_lock:
        if _cache and time.monotonic() < _cache[0]:
            return _cache[1]
    found = {}
    mac = sys.platform == "darwin"
    if not mac:
        seen_ids = set()
        for directory in desktop_dirs():
            for path in directory.rglob("*.desktop"):
                check(cancel)
                app_id = "-".join(path.relative_to(directory).parts)
                if app_id not in seen_ids:
                    seen_ids.add(app_id)
                    if item := descriptor(path, desktop=True):
                        found[path] = item
    if progress:
        progress("Проверяю приложения на подключённых дисках…")
    ignored = {"/proc", "/sys", "/dev", "/run", "/System/Volumes/Data", "/System/Volumes/Preboot",
               "/System/Volumes/VM", "/System/Volumes/Update"}
    roots = [Path("/")]
    if not mac and Path("/run/media").is_dir():
        roots.append(Path("/run/media"))
    for root in roots:
        for folder, dirs, files in os.walk(root):
            check(cancel)
            base = Path(folder)
            keep = []
            for name in dirs:
                path = base / name
                if str(path) in ignored:
                    continue
                if mac and name.lower().endswith(".app"):
                    if item := descriptor(path):
                        found[path] = item
                else:
                    keep.append(name)  # os.walk never follows directory symlinks by default.
            dirs[:] = keep
            for name in files:
                check(cancel)
                ext = os.path.splitext(name)[1].lower()
                if ext in INSTALLERS or (not mac and ext == ".appimage"):
                    path = base / name
                    if item := descriptor(path):
                        found[path] = item
    check(cancel)
    with _cache_lock:
        _cache = (time.monotonic() + 300, found)
    return found


def launch(path, kind):
    if kind == "bundle":
        open_default(path)
    elif kind == "desktop":
        if not shutil.which("gio"):
            raise OSError("Для запуска приложений из меню установи утилиту gio (GLib).")
        if subprocess.run(["gio", "launch", str(path)], capture_output=True).returncode:
            raise OSError(f"Не удалось запустить {path.stem} через меню приложений.")
    else:
        subprocess.Popen([str(path)])


def application(query, search_only=False, cancel=None, progress=None):
    check(cancel)
    raw = query.strip(' "«»')
    path = Path(raw).expanduser()
    if path.is_absolute():
        if not path.exists():
            return Reply(f"Путь не найден: {path}")
        trusted = path.suffix == ".desktop" and any(path.is_relative_to(d) and ".." not in path.parts for d in desktop_dirs())
        item = descriptor(path, desktop=trusted)
        if not item:
            return Reply(f"Не удалось определить приложение: {path}")
        name, label, kind = item
        if search_only or not kind:
            return Reply(f"{label} — {path}")
        launch(path, kind)
        return Reply(f"Открыла {name}.")
    q = normalized(raw)
    if not q:
        return Reply("Укажи название приложения.")
    variants = query_variants(q)
    if "pycharm" in variants and not search_only:
        try:
            launcher = find_pycharm()
        except OSError:
            pass
        else:
            check(cancel)
            launch(launcher, "binary")
            return Reply("Открыла PyCharm.")
    matches = []
    for path, (name, label, kind) in catalog(cancel, progress).items():
        check(cancel)
        rank = max(score(v, normalized(n)) for v in variants for n in (name, path.stem))
        if rank >= 0.72:
            matches.append((rank, path, name, label, kind))
    matches.sort(key=lambda m: (not m[4], -m[0], str(m[1])))
    if not matches:
        return Reply("Не нашла похожее приложение на доступных дисках.")
    rank, path, name, label, kind = matches[0]
    if (not search_only and kind and rank >= 0.80 and
            not any(m[4] and rank - m[0] < 0.055 for m in matches[1:])):
        check(cancel)
        launch(path, kind)
        return Reply(f"Открыла {name}.")
    return Reply("\n".join(f"{m[3]} — {m[1]}" for m in matches[:12]) +
                 "\nДля запуска укажи «Открой приложение» и полный путь.")
