# -*- mode: python ; coding: utf-8 -*-
import sys
from pathlib import Path
from importlib.util import find_spec
from PyInstaller.utils.hooks import collect_all, copy_metadata
from uv import find_uv_bin

project = Path(SPECPATH)
datas = [(str(project / "reference_worker.py"), "."),
         (str(project / "models"), "models"),
         (str(project / "assets"), "assets"),
         (str(project / "licenses"), "licenses"),
         (str(project / "styles.qss"), "."),
         (str(project / "screen_text.ps1"), "."),
         (str(project / "README.md"), ".")]
binaries = [(str(find_uv_bin()), "tools")]
hidden = ["win32com.client", "pythoncom", "win32api", "win32gui", "win32process", "pywintypes", "win32timezone", "win32con",
          "truststore", "av", "edge_tts", "huggingface_hub", "tokenizers"]
packages = ["vosk", "faster_whisper", "ctranslate2", "onnxruntime", "edge_tts"]
if find_spec("piper"):
    packages.append("piper")
    datas += copy_metadata("piper-tts")
for package in packages:
    data, libs, modules = collect_all(package)
    datas += data
    binaries += libs
    hidden += modules
# В переносимом выпуске остаются METADATA и лицензии фактических зависимостей.
distributions = ["faster-whisper", "edge-tts", "httpx", "PySide6", "Pillow", "truststore",
                 "PyInstaller", "uv"]
if sys.platform == "win32":
    distributions.append("pywin32")
    python_license = Path(sys.base_prefix) / "LICENSE.txt"
    if python_license.is_file():
        datas.append((str(python_license), "licenses/CPython"))
if find_spec("piper"):
    distributions.append("piper-tts")
for distribution in distributions:
    datas += copy_metadata(distribution, recursive=True)
datas = list(dict.fromkeys(datas))
analysis = Analysis([str(project / "main.py")], pathex=[str(project)], binaries=binaries,
                    datas=datas, hiddenimports=hidden, excludes=["tkinter","matplotlib","torch"])
archive = PYZ(analysis.pure)
exe = EXE(archive, analysis.scripts, [], exclude_binaries=True, name="MonikaDesktop",
          console=False, upx=False, icon=str(project / "assets" / "app.ico"))
collection = COLLECT(exe, analysis.binaries, analysis.datas, strip=False, upx=False,
                     name="MonikaDesktop")

