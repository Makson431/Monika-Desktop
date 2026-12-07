import os
import sys
import shutil
import subprocess
from pathlib import Path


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
