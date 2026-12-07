"""Native launchers for local desktop commands."""
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path


def open_default(path):
    path = str(Path(path).resolve())
    if os.name == "nt":
        os.startfile(path)
    else:
        subprocess.Popen(["open" if sys.platform == "darwin" else "xdg-open", path])


def open_editor(path=None):
    args = [str(path)] if path else []
    if os.name == "nt":
        program = Path(os.environ["SystemRoot"]) / "System32/notepad.exe"
        subprocess.Popen([str(program), *args])
    elif sys.platform == "darwin":
        subprocess.Popen(["open", "-a", "TextEdit", *args])
    else:
        for name in ("gnome-text-editor", "gedit", "kate", "mousepad", "xed", "kwrite"):
            if program := shutil.which(name):
                subprocess.Popen([program, *args])
                return
        if path is None:
            with tempfile.NamedTemporaryFile(prefix="Monika-", suffix=".txt", delete=False) as draft:
                path = draft.name
        open_default(path)


def open_calculator():
    if os.name == "nt":
        subprocess.Popen([str(Path(os.environ["SystemRoot"]) / "System32/calc.exe")])
    elif sys.platform == "darwin":
        subprocess.Popen(["open", "-a", "Calculator"])
    else:
        for name in ("gnome-calculator", "kcalc", "mate-calc", "galculator", "xcalc"):
            if program := shutil.which(name):
                subprocess.Popen([program])
                return
        raise OSError("Калькулятор не найден. Установи калькулятор своего рабочего стола.")
