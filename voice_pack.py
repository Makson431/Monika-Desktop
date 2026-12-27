"""Install the versioned voice for source launches and release builds."""
import hashlib
import shutil
import tempfile
import threading
import time
from pathlib import Path
from urllib.request import urlopen
from zipfile import ZipFile

from settings import DATA, ROOT

NAME = "monika-ru-v1"
URL = f"https://github.com/Makson431/Monika-Desktop/releases/download/voice-ru-1/{NAME}.zip"
SHA256 = "76dec0d76afc150a19a6305142276843fa78bd56ec218f06704e36bba5cc0707"
FILES = ("voice.onnx", "decoder.onnx", "embeddings.npz", "vocab.json", "LICENSE.txt")
_retry_at = 0.0


def installed(folder):
    return all((folder / name).is_file() for name in FILES)


def install(parent, cancel, archive=None):
    target = parent / NAME
    if installed(target):
        return target
    parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=parent, prefix=".voice-") as work:
        staging = Path(work) / NAME
        staging.mkdir()
        if archive is None:
            archive = Path(work) / "voice.zip"
            with urlopen(URL, timeout=30) as source, archive.open("wb") as stream:
                while chunk := source.read(1024 * 1024):
                    if cancel.is_set():
                        raise InterruptedError
                    stream.write(chunk)
        with archive.open("rb") as stream:
            if hashlib.file_digest(stream, "sha256").hexdigest() != SHA256:
                raise ValueError("Архив голоса загрузился с ошибкой.")
        with ZipFile(archive) as pack:
            for name in FILES:
                if cancel.is_set():
                    raise InterruptedError
                with pack.open(name) as source, (staging / name).open("wb") as output:
                    shutil.copyfileobj(source, output, 1024 * 1024)
        try:
            staging.rename(target)
        except OSError:
            # Another launch may have finished the same installation.
            if not installed(target):
                raise
    return target


def voice_directory(cancel, *, download=True):
    global _retry_at
    for parent in (ROOT / "models", DATA / "voices"):
        if installed(parent / NAME):
            return parent / NAME
    if not download or time.monotonic() < _retry_at:
        return None
    try:
        return install(DATA / "voices", cancel)
    except InterruptedError:
        raise
    except (OSError, ValueError):
        _retry_at = time.monotonic() + 60
        return None


if __name__ == "__main__":
    print(install(ROOT / "models", threading.Event()))
