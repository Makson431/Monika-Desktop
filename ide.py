import os
import shutil
import subprocess
from pathlib import Path


def find_pycharm():
    for name in ("pycharm64.exe", "pycharm.exe", "pycharm"):
        launcher = shutil.which(name)
        if launcher:
            return Path(launcher)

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
