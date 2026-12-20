import ast
import ctypes
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import tomllib
import uuid
from dataclasses import dataclass
from pathlib import Path

from settings import DATA, ROOT


ALIASES = {
    "pil": "pillow", "cv2": "opencv-python", "sklearn": "scikit-learn",
    "yaml": "PyYAML", "bs4": "beautifulsoup4", "dotenv": "python-dotenv",
    "dateutil": "python-dateutil", "docx": "python-docx", "fitz": "PyMuPDF",
    "crypto": "pycryptodome", "serial": "pyserial", "discord": "discord.py",
    "wx": "wxPython", "skimage": "scikit-image", "psycopg2": "psycopg2-binary",
    "win32api": "pywin32", "win32gui": "pywin32", "win32con": "pywin32",
    "win32com": "pywin32", "pythoncom": "pywin32", "pywintypes": "pywin32",
    "google.genai": "google-genai", "google.generativeai": "google-generativeai",
    "google.cloud.vision": "google-cloud-vision",
    "google.cloud.storage": "google-cloud-storage",
}
STDLIB = {name.casefold() for name in sys.stdlib_module_names} | {"__future__"}
SKIP_FOLDERS = {".venv", "venv", ".git", ".idea", "__pycache__", "node_modules", "build", "dist"}
MANAGED_REQUIREMENTS = "requirements-monika.txt"
_ACTIVE_PROCESSES = set()
_PROCESS_LOCK = threading.Lock()


class PackageSetupError(OSError):
    pass


@dataclass(frozen=True)
class ProjectEnvironment:
    root: Path
    python: Path | None
    packages: tuple[str, ...] = ()
    log: Path | None = None
    declined: bool = False

    def describe(self):
        if self.declined:
            return "Установка отменена. Окружение и зависимости не менялись."
        if self.python is None:
            return "Сторонние пакеты не требуются."
        packages = "\nПакеты готовы: " + ", ".join(self.packages) if self.packages else ""
        return f"Окружение проекта готово:\n{self.python}{packages}"


def check_cancelled(cancel):
    if cancel.is_set():
        raise InterruptedError


def normalize_packages(packages):
    result = {}
    for name in packages:
        if (not isinstance(name, str)
                or not re.fullmatch(r"[A-Za-z0-9](?:[A-Za-z0-9._-]{0,98}[A-Za-z0-9])?", name)
                or name.lower().endswith((".whl", ".zip", ".tar.gz", ".txt"))):
            raise ValueError("Укажи обычное имя пакета PyPI, например pygame или pillow.")
        if name.casefold() in STDLIB:
            continue
        name = ALIASES.get(name.casefold(), name)
        result[re.sub(r"[-_.]+", "-", name).casefold()] = name
    return tuple(result[key] for key in sorted(result))


def project_root(target):
    target = Path(target).expanduser().resolve()
    if target.is_dir():
        return target
    if not target.is_file():
        raise FileNotFoundError(str(target))
    boundaries = {Path.home().resolve(), Path(tempfile.gettempdir()).resolve()}
    for folder in (target.parent, *target.parent.parents):
        if folder in boundaries or folder.parent == folder:
            break
        if any((folder / name).exists() for name in
               ("pyproject.toml", "requirements.txt", MANAGED_REQUIREMENTS, ".venv", ".git")):
            return folder
    return target.parent


def _python_files(target, cancel):
    if target.is_file():
        if target.suffix.casefold() in {".py", ".pyw"}:
            yield target
        return
    for folder, directories, files in os.walk(target, followlinks=False):
        check_cancelled(cancel)
        visible = []
        for name in directories:
            try:
                item = Path(folder) / name
                if name not in SKIP_FOLDERS and not item.is_symlink() and not (
                    getattr(item.lstat(), "st_file_attributes", 0) & 0x400
                ):
                    visible.append(name)
            except OSError:
                continue
        directories[:] = visible
        for name in files:
            if name.lower().endswith((".py", ".pyw")) and not (Path(folder) / name).is_symlink():
                yield Path(folder) / name


def infer_packages(target, root, cancel):
    local = set()
    for folder in {root, root / "src", target.parent if target.is_file() else target}:
        if folder.is_dir():
            local.update(item.stem if item.is_file() else item.name for item in folder.iterdir()
                         if item.is_dir() or item.suffix in (".py", ".pyi", ".pyd"))
    imports = set()
    for path in _python_files(target, cancel):
        check_cancelled(cancel)
        try:
            tree = ast.parse(path.read_text(encoding="utf-8-sig"), filename=str(path))
        except (OSError, UnicodeError, SyntaxError):
            continue
        file_imports = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                file_imports.update(alias.name for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and not node.level and node.module:
                file_imports.update(f"{node.module}.{alias.name}" for alias in node.names)
        for name in file_imports:
            top = name.split(".")[0]
            if (path.parent / (top + ".py")).is_file() or (path.parent / top).is_dir():
                continue
            imports.add(name)
    packages = []
    for name in imports:
        top = name.split(".")[0]
        if top.casefold() in STDLIB or top in local or top.startswith("_"):
            continue
        parts = name.casefold().split(".")
        package = next((ALIASES[".".join(parts[:length])]
                        for length in range(len(parts), 0, -1)
                        if ".".join(parts[:length]) in ALIASES), top)
        packages.append(package)
    return normalize_packages(packages)


def find_uv():
    bundled = ROOT / "tools" / ("uv.exe" if os.name == "nt" else "uv")
    if bundled.is_file():
        return str(bundled)
    try:
        from uv import find_uv_bin

        return find_uv_bin()
    except (ImportError, FileNotFoundError):
        launcher = shutil.which("uv")
        if launcher:
            return launcher
    raise PackageSetupError("Не найден установщик uv. Переустанови зависимости Моники или обнови сборку EXE.")


def _start_process(arguments, cwd, output):
    environment = os.environ.copy()
    # Не наследуем перенаправление установки из терминала, запустившего Монику.
    for key in ("PYTHONHOME", "PYTHONPATH", "VIRTUAL_ENV", "UV_PROJECT_ENVIRONMENT",
                "UV_TARGET", "UV_PREFIX", "UV_SYSTEM_PYTHON", "UV_VENV_CLEAR", "UV_PYTHON"):
        environment.pop(key, None)
    environment.update(UV_NO_PROGRESS="1", NO_COLOR="1", PYTHONUTF8="1")
    flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
    kernel = None
    if os.name == "nt" and getattr(sys, "frozen", False):
        kernel = ctypes.windll.kernel32
        saved = ctypes.create_unicode_buffer(32768)
        kernel.GetDllDirectoryW(len(saved), saved)
        kernel.SetDllDirectoryW(None)
    try:
        return subprocess.Popen(arguments, cwd=cwd, env=environment, stdout=output,
                                stderr=subprocess.STDOUT, shell=False, creationflags=flags)
    finally:
        if kernel is not None:
            kernel.SetDllDirectoryW(saved.value or None)


def _stop_process(process):
    if process.poll() is not None:
        return
    if os.name == "nt":
        taskkill = Path(os.environ.get("SystemRoot", "C:/Windows")) / "System32" / "taskkill.exe"
        try:
            subprocess.run([str(taskkill), "/PID", str(process.pid), "/T", "/F"],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                           creationflags=subprocess.CREATE_NO_WINDOW, timeout=8)
        except (OSError, subprocess.TimeoutExpired):
            pass
    if process.poll() is None:
        try:
            process.kill()
        except OSError:
            if process.poll() is None:
                raise
    process.wait(timeout=8)


def stop_installers():
    with _PROCESS_LOCK:
        processes = tuple(_ACTIVE_PROCESSES)
    for process in processes:
        _stop_process(process)


def _run(arguments, root, cancel, log):
    check_cancelled(cancel)
    with log.open("ab") as output:
        output.write(("\n" + subprocess.list2cmdline([str(arg) for arg in arguments]) + "\n").encode("utf-8"))
        output.flush()
        with _PROCESS_LOCK:
            check_cancelled(cancel)
            process = _start_process([str(arg) for arg in arguments], root, output)
            _ACTIVE_PROCESSES.add(process)
        deadline = time.monotonic() + 900
        try:
            while True:
                check_cancelled(cancel)
                try:
                    code = process.wait(timeout=0.2)
                    break
                except subprocess.TimeoutExpired:
                    if time.monotonic() > deadline:
                        raise PackageSetupError("Установка заняла больше 15 минут. Журнал: " + str(log))
        finally:
            try:
                _stop_process(process)
            finally:
                with _PROCESS_LOCK:
                    _ACTIVE_PROCESSES.discard(process)
    check_cancelled(cancel)
    if code:
        with log.open("rb") as stream:
            stream.seek(max(0, log.stat().st_size - 1800))
            detail = stream.read().decode("utf-8", errors="replace").strip()
        raise PackageSetupError("Не удалось установить зависимости.\n" + detail[-1000:] + "\nЖурнал: " + str(log))


def _manifests(root):
    paths = [root / name for name in ("requirements.txt", MANAGED_REQUIREMENTS) if (root / name).is_file()]
    pyproject = root / "pyproject.toml"
    if pyproject.is_file():
        data = tomllib.loads(pyproject.read_text(encoding="utf-8-sig"))
        if data.get("project", {}).get("dependencies"):
            paths.append(pyproject)
    return paths


def _remember_packages(root, packages):
    if not packages:
        return
    path = root / MANAGED_REQUIREMENTS
    original = path.read_bytes() if path.exists() else b""
    previous = original.decode("utf-8-sig")
    known = {re.sub(r"[-_.]+", "-", match[1]).casefold()
             for line in previous.splitlines()
             if (match := re.match(r"\s*([A-Za-z0-9][A-Za-z0-9._-]*)", line))}
    additions = [name for name in packages if re.sub(r"[-_.]+", "-", name).casefold() not in known]
    if additions:
        stream = tempfile.NamedTemporaryFile(dir=root, delete=False)
        tmp = Path(stream.name)
        try:
            with stream:
                stream.write(original)
                if original and not original.endswith(b"\n"):
                    stream.write(b"\n")
                stream.write("".join(name + "\n" for name in additions).encode("utf-8"))
            tmp.replace(path)
        finally:
            tmp.unlink(missing_ok=True)


def prepare_project(target, cancel, packages=(), progress=None, always=True, *, confirm=None, scan=True):
    check_cancelled(cancel)
    target = Path(target).expanduser().resolve()
    root = project_root(target)
    inferred = infer_packages(target, root, cancel) if scan else ()
    packages = normalize_packages([*packages, *inferred])
    manifests = _manifests(root)
    if not always and not packages and not manifests:
        return ProjectEnvironment(root, None)
    environment = root / ".venv"
    if environment.is_symlink() or environment.resolve() != environment:
        raise PackageSetupError("Папка .venv ссылается на другое расположение. Проверь путь проекта.")
    if any(path.resolve().parent != root or path.is_symlink() for path in manifests):
        raise PackageSetupError("Файл зависимостей должен находиться в самом проекте.")
    check_cancelled(cancel)
    if confirm is not None and not confirm(environment, packages, tuple(manifests)):
        check_cancelled(cancel)
        return ProjectEnvironment(root, None, declined=True)
    check_cancelled(cancel)
    uv = find_uv()
    log_dir = DATA / "package-logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    log = log_dir / (uuid.uuid4().hex + ".log")
    python = environment / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    if not python.is_file():
        if progress:
            progress("Готовлю окружение Python для проекта…")
        arguments = [uv, "venv", str(environment), "--no-config"]
        pyproject = root / "pyproject.toml"
        declared = (tomllib.loads(pyproject.read_text("utf-8-sig")).get("project", {}).get("requires-python")
                    if pyproject.is_file() else None)
        if not declared and not (root / ".python-version").is_file():
            arguments.extend(["--python", "3.12"])
        _run(arguments, root, cancel, log)
        if not python.is_file():
            raise PackageSetupError("Не удалось создать Python для проекта. Журнал: " + str(log))
    check_cancelled(cancel)
    if packages or manifests:
        if progress:
            progress("Устанавливаю пакеты проекта" + (": " + ", ".join(packages) if packages else "…"))
        arguments = [uv, "pip", "install", "--python", str(python),
                     "--no-config", "--no-sources", "--only-binary", ":all:", "--strict"]
        for manifest in manifests:
            arguments.extend(["--requirement", str(manifest)])
        arguments.extend(packages)
        _run(arguments, root, cancel, log)
        check_cancelled(cancel)
        _remember_packages(root, packages)
    return ProjectEnvironment(root, python, packages, log if log.exists() else None)
