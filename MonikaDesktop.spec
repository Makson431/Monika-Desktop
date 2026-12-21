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
hidden = ["truststore", "av", "edge_tts", "huggingface_hub", "tokenizers", "pyflakes.checker"]
if sys.platform == "win32":
    hidden += ["win32com.client", "pythoncom", "win32api", "win32gui", "win32process", "pywintypes", "win32timezone", "win32con"]
if sys.platform == "darwin":
    from PyInstaller.utils.hooks.qt import pyside6_library_info
    binaries += pyside6_library_info.collect_plugins("permissions")
    # Vosk 0.3.44 loads this Mach-O library by its nonstandard suffix.
    binaries.append((str(Path(find_spec("vosk").origin).parent / "libvosk.dyld"), "vosk"))
packages = ["vosk", "faster_whisper", "ctranslate2", "onnxruntime", "edge_tts", "espeakng_loader"]
if find_spec("piper"):
    packages.append("piper")
    datas += copy_metadata("piper-tts")
for package in packages:
    data, libs, modules = collect_all(package)
    datas += [(src, dest) for src, dest in data if Path(src).name != "libvosk.dyld"]
    binaries += libs
    hidden += modules
# В переносимом выпуске остаются METADATA и лицензии фактических зависимостей.
distributions = ["faster-whisper", "edge-tts", "httpx", "PySide6", "Pillow", "truststore",
                 "PyInstaller", "uv", "pyflakes", "espeakng-loader", "num2words"]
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
          console=False, upx=False, icon=str(project / "assets" / "app.ico") if sys.platform == "win32" else None)
collection = COLLECT(exe, analysis.binaries, analysis.datas, strip=False, upx=False,
                     name="MonikaDesktop")


if sys.platform == "darwin":
    app = BUNDLE(collection, name="MonikaDesktop.app", bundle_identifier="org.monikadesktop.assistant",
                 info_plist={"NSMicrophoneUsageDescription": "Распознавание обращения «Моника» и голосовых запросов.",
                             "NSScreenCaptureUsageDescription": "Снимок экрана для включённого режима комментариев."})
