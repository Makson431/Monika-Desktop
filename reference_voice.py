"""Run the installed speaker-conditioned synthesizer outside the desktop process."""
import atexit
import json
import os
import queue
import subprocess
import tempfile
import threading
import time
from pathlib import Path

from settings import DATA, ROOT

_lock = threading.Lock()
_child = None
_responses = None


def installation():
    python = Path.home() / "MonikaVoice" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    russian_model = DATA / "voices" / "v5_6_ru.pt"
    if not python.is_file():
        return None
    reference = DATA / "voices" / "sati-akura-your-reality-ru.wav"
    if not reference.is_file():
        reference = DATA / "voices" / "your-reality-vocal.wav"
    if not reference.is_file():
        reference = DATA / "voices" / "club-dialogue.wav"
    if not reference.is_file() and russian_model.is_file():
        return python, russian_model
    hub = Path(os.environ.get("HF_HUB_CACHE", Path(os.environ.get("HF_HOME", Path.home()/".cache/huggingface"))/"hub"))
    for repo in ("models--tts-hub--XTTS-v2", "models--coqui--XTTS-v2"):
        for snapshot in sorted((hub/repo/"snapshots").glob("*")):
            if python.is_file() and all((snapshot/name).is_file() for name in ("config.json","model.pth","vocab.json","speakers_xtts.pth")):
                if reference.is_file():
                    return python, snapshot, reference
                return python, snapshot
    return (python, russian_model) if russian_model.is_file() else None


def _stop():
    global _child
    child, _child = _child, None
    if child is None:
        return
    if child.poll() is None:
        if os.name == "nt":
            subprocess.run(["taskkill", "/PID", str(child.pid), "/T", "/F"], capture_output=True,
                           creationflags=subprocess.CREATE_NO_WINDOW, check=False)
        else:
            child.terminate()
        try:
            child.wait(timeout=10)
        except subprocess.TimeoutExpired:
            child.kill()
            child.wait()
    child.stdin.close()
    child.stdout.close()


atexit.register(_stop)


def _start(files):
    global _child, _responses
    python, *model_args = files
    DATA.mkdir(parents=True, exist_ok=True)
    with (DATA/"reference-voice.log").open("w", encoding="utf-8") as log:
        _child = subprocess.Popen([str(python), "-I", "-u", str(ROOT/"reference_worker.py"), *map(str, model_args)],
                                  stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=log, encoding="utf-8",
                                  env={**os.environ, "PYTHONIOENCODING":"utf-8", "PYTHONUTF8":"1"},
                                  creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    _responses = queue.Queue()
    def listen(pipe, replies):
        try:
            for line in pipe:
                replies.put(line)
        finally:
            replies.put(None)
    threading.Thread(target=listen, args=(_child.stdout, _responses), daemon=True).start()


def generate(text, rate, files, cancel):
    with _lock, tempfile.TemporaryDirectory(prefix="monika-voice-") as tmp:
        if cancel.is_set():
            raise InterruptedError
        if _child is None or _child.poll() is not None:
            _stop()
            _start(files)
        path = Path(tmp)/"speech.wav"
        try:
            _child.stdin.write(json.dumps({"text":text, "speed":1 + rate/100, "output":str(path)})+"\n")
            _child.stdin.flush()
            deadline = time.monotonic() + 120 + len(text)*0.6
            while not cancel.is_set():
                if time.monotonic() > deadline:
                    raise TimeoutError("Истекло время синтеза речи.")
                try:
                    line = _responses.get(timeout=0.1)
                except queue.Empty:
                    continue
                if line is None:
                    raise RuntimeError(f"Голосовой движок завершился. Подробности в {DATA/'reference-voice.log'}")
                result = json.loads(line)
                if result.get("ok"):
                    return path.read_bytes()
                raise RuntimeError("Ошибка синтеза речи: " + str(result.get("error", "")))
            raise InterruptedError
        except BaseException:
            _stop()
            raise
