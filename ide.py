import os
import sys
import shutil
import subprocess
from pathlib import Path


EDITORS = {"pycharm": "PyCharm", "vscode": "VS Code"}


def _windows_code():
    # Не запускаем code.cmd через cmd.exe. В имени проекта допустимы & и скобки.
    for key in ("LOCALAPPDATA", "ProgramFiles", "ProgramFiles(x86)"):
        if folder := os.environ.get(key):
            root = Path(folder) / "Programs" if key == "LOCALAPPDATA" else Path(folder)
            yield root / "Microsoft VS Code" / "Code.exe"
            yield root / "Microsoft VS Code Insiders" / "Code - Insiders.exe"
    import winreg
    for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        try:
            with winreg.OpenKey(hive, r"Software\Microsoft\Windows\CurrentVersion\App Paths\Code.exe") as key:
                exe = Path(os.path.expandvars(winreg.QueryValue(key, "")).strip('"'))
                if exe.name.lower() == "code.exe":
                    yield exe
        except OSError:
            pass
    for entry in os.get_exec_path():
        base = Path(entry)
        if base.is_absolute():
            yield base / "Code.exe"
            if base.name.lower() == "bin":
                yield base.parent / "Code.exe"
                yield base.parent / "Code - Insiders.exe"


def find_vscode():
    if os.name == "nt":
        for launcher in _windows_code():
            if launcher.is_absolute() and launcher.is_file():
                return launcher
    else:
        for command in ("code", "code-insiders"):
            if launcher := shutil.which(command):
                return Path(launcher)
        if sys.platform == "darwin":
            for root in (Path("/Applications"), Path.home() / "Applications"):
                launcher = root / "Visual Studio Code.app/Contents/Resources/app/bin/code"
                if launcher.is_file():
                    return launcher
    raise OSError("Не нашла VS Code. Установи Visual Studio Code или добавь его папку bin в PATH.")


def open_vscode(path=None):
    arguments = [str(find_vscode()), "--reuse-window"]
    if path is not None:
        target = Path(path).resolve(strict=True)
        if not (target.is_file() or target.is_dir()):
            raise ValueError("Выбери обычный файл или папку проекта.")
        if target.is_dir():
            # Не заменяем текущий проект с несохранёнными вкладками.
            arguments[1] = "--new-window"
        arguments.append(str(target))
    subprocess.Popen(arguments, shell=False)


def find_pycharm():
    names = ("pycharm64.exe", "pycharm.exe", "pycharm") if os.name == "nt" else ("pycharm", "pycharm.sh", "pycharm-professional", "pycharm-community")
    for name in names:
        launcher = shutil.which(name)
        if launcher:
            return Path(launcher)

    if sys.platform == "darwin":
        roots = [Path("/Applications"), Path.home() / "Applications",
                 Path.home() / "Library/Application Support/JetBrains/Toolbox/apps"]
        candidates = [p for root in roots for p in root.glob("**/PyCharm*.app/Contents/MacOS/pycharm")
                      if p.is_file() and os.access(p, os.X_OK)]
    elif os.name != "nt":
        roots = [Path("/opt"), Path.home() / ".local/share/JetBrains/Toolbox/apps"]
        candidates = [p for root in roots for name in ("pycharm", "pycharm.sh")
                      for p in root.glob("**/bin/" + name) if p.is_file() and os.access(p, os.X_OK)]
    else:
        roots = [
            Path(value) / suffix
            for variable, suffix in (
                ("ProgramFiles", "JetBrains"),
                ("ProgramFiles(x86)", "JetBrains"),
                ("LOCALAPPDATA", "Programs"),
            )
            if (value := os.environ.get(variable))
        ]
        candidates = [
            path
            for root in roots
            for pattern in ("*[Cc]harm*/bin/pycharm64.exe", "*[Cc]harm*/bin/pycharm.exe")
            for path in root.glob(pattern)
            if path.is_file()
        ]
        local = os.environ.get("LOCALAPPDATA")
        if local:
            toolbox = Path(local) / "JetBrains" / "Toolbox" / "apps"
            candidates.extend(toolbox.glob("**/bin/pycharm64.exe"))
    if not candidates:
        raise OSError("Не найден PyCharm. Установи его или добавь папку bin в PATH.")
    return max(candidates, key=lambda path: path.stat().st_mtime)


def open_pycharm(path=None):
    launcher = find_pycharm()
    arguments = [str(launcher)]
    if path is not None:
        from project_packages import project_root

        target = Path(path)
        root = project_root(target) if target.exists() else target.parent
        if (root / ".venv").is_dir():
            arguments.append(str(root))
        if Path(path) != root:
            arguments.append(str(path))
        elif not (root / ".venv").is_dir():
            arguments.append(str(root))
    subprocess.Popen(arguments, shell=False)


def open_symbol(path, line=1):
    """Только явный выбор пользователя в индексе, без оболочки."""
    path = Path(path).resolve(strict=True)
    if not path.is_file() or not isinstance(line, int) or line < 1:
        raise ValueError("Укажи существующий файл и номер строки.")
    subprocess.Popen([str(find_vscode()), "--reuse-window", "--goto", f"{path}:{line}"], shell=False)


def git_status(folder):
    """Фиксированная операция чтения. Не обрабатываем команды или аргументы от модели."""
    root = Path(folder).resolve(strict=True)
    git_dir = root / ".git"
    if not git_dir.is_dir() or git_dir.resolve() != git_dir:
        raise ValueError("Выбери корень обычного локального репозитория Git.")
    # Исключаем поиск исполняемого файла в рабочем каталоге проекта.
    paths = os.pathsep.join(value for value in os.get_exec_path() if Path(value).is_absolute()
                            and not Path(value).resolve().is_relative_to(root))
    git = shutil.which("git.exe" if os.name == "nt" else "git", path=paths)
    if not git or Path(git).resolve().is_relative_to(root):
        raise OSError("Git не найден в PATH.")
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.update(GIT_OPTIONAL_LOCKS="0", GIT_TERMINAL_PROMPT="0", GIT_CONFIG_GLOBAL=os.devnull,
               GIT_CONFIG_NOSYSTEM="1", GIT_PAGER="cat", GIT_LITERAL_PATHSPECS="1")
    flags = [git, "--no-pager", "-c", "core.fsmonitor=false", "-c", "core.untrackedCache=false",
             "-c", "core.hooksPath=" + os.devnull, "-c", "core.quotePath=false",
             "-c", "submodule.recurse=false", "-C", str(root)]
    # Пропускаем репозитории с локальными фильтрами, которые Git может запускать при status.
    config = (git_dir / "config").read_text(encoding="utf-8", errors="replace")
    import re
    if re.search(r"(?im)^\s*\[\s*(?:filter|include|includeif|diff|extensions)\b", config):
        raise ValueError("В проекте заданы дополнительные обработчики Git. Проверь статус в своей IDE.")
    finished = subprocess.run([*flags, "status", "--short", "--branch", "--no-renames",
                               "--untracked-files=normal", "--ignore-submodules=all"],
                              stdin=subprocess.DEVNULL, capture_output=True, timeout=12, env=env,
                              creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0), shell=False)
    if finished.returncode:
        raise OSError("Не удалось прочитать статус Git. Проверь права на репозиторий.")
    return finished.stdout[:32000].decode("utf-8", errors="replace")
