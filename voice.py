import asyncio
import ctypes
import io
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import wave
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from urllib.request import getproxies

import numpy as np
from PySide6.QtCore import QByteArray, QBuffer, QIODevice, QObject, QTimer, QUrl, Signal
from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer, QMediaDevices

from jobs import cancellable
from settings import EDGE_VOICE
from voice_pack import VoiceLoading, voice_directory


@dataclass
class Speech:
    wave: bytes
    levels: np.ndarray
    interval: float = 0.020
    notice: str = ""


def pack_speech(pcm, sample_rate):
    samples = np.asarray(pcm, dtype="<i2").reshape(-1)
    if not len(samples):
        raise ValueError("Сервис вернул пустой звук.")
    if not np.any(samples):
        raise ValueError("Синтезатор вернул тишину.")
    width = max(1, round(sample_rate * 0.020))
    padded = np.pad(samples.astype(np.float32) / 32768, (0, (-len(samples)) % width))
    rms = np.sqrt(np.mean(padded.reshape(-1, width) ** 2, axis=1))
    # RMS относительно полной шкалы PCM. Усиление визуализации применяется при отрисовке.
    levels = rms
    out = io.BytesIO()
    with wave.open(out, "wb") as wav:
        wav.setparams((1, 2, sample_rate, 0, "NONE", ""))
        wav.writeframes(samples.tobytes())
    return Speech(out.getvalue(), levels, width / sample_rate)


def decode_mp3(raw):
    import av

    resample = av.AudioResampler(format="s16", layout="mono", rate=24000)
    parts = []
    with av.open(io.BytesIO(raw)) as container:
        for frame in container.decode(audio=0):
            parts.extend(
                chunk.to_ndarray().reshape(-1) for chunk in resample.resample(frame)
            )
        parts.extend(
            chunk.to_ndarray().reshape(-1) for chunk in resample.resample(None)
        )
    if not parts:
        raise ValueError("В ответе синтезатора отсутствует аудиодорожка.")
    return pack_speech(np.concatenate(parts), 24000)


_edge_retry_at = 0.0


async def edge_audio(text, rate, cancel):
    import edge_tts

    async def collect():
        stream = edge_tts.Communicate(
            text,
            EDGE_VOICE,
            rate=f"{rate:+d}%",
            connect_timeout=8,
            receive_timeout=35,
            proxy=getproxies().get("https"),
        )
        raw = bytearray()
        async for item in stream.stream():
            if item["type"] == "audio":
                raw.extend(item["data"])
        return bytes(raw)

    timeout = max(8, min(45, len(text) / 50))
    return await cancellable(asyncio.wait_for(collect(), timeout=timeout), cancel)


def system_audio(text, rate, cancel):
    if os.name == "nt":
        raise OSError("Запасной русский голос доступен через eSpeak NG.")
    with tempfile.TemporaryDirectory(prefix="monika-speech-") as folder:
        source = Path(folder) / "reply.txt"
        source.write_text(text, encoding="utf-8")
        speed = str(round(165 * (1 + rate / 100)))
        if sys.platform == "darwin":
            voices = subprocess.run(["/usr/bin/say", "-v", "?"], capture_output=True,
                                    encoding="utf-8", errors="replace", timeout=8, check=True)
            match = re.search(r"^(.+?)\s+ru[_-]RU\s", voices.stdout, re.MULTILINE)
            if not match:
                raise OSError("Добавь русский голос в настройках речи macOS.")
            output = Path(folder) / "reply.aiff"
            args = ["/usr/bin/say", "-v", match[1].strip(), "-r", speed, "-o", str(output), "-f", str(source)]
        else:
            engine = shutil.which("espeak-ng") or shutil.which("espeak")
            if not engine:
                raise OSError("Для автономной озвучки установи espeak-ng или выбери голос Piper.")
            output = Path(folder) / "reply.wav"
            args = [engine, "-v", "ru", "-s", speed, "-w", str(output), "-f", str(source)]
        deadline = time.monotonic() + 15 + len(text) / 80
        with subprocess.Popen(args) as process:
            try:
                while process.poll() is None:
                    if cancel.wait(0.08):
                        raise InterruptedError
                    if time.monotonic() > deadline:
                        raise TimeoutError("Системный синтезатор не ответил.")
                if process.returncode:
                    raise OSError("Системный синтезатор не смог озвучить ответ.")
            finally:
                if process.poll() is None:
                    process.kill()
        return decode_mp3(output.read_bytes())


_espeak_lock = threading.Lock()
_AudioCallback = ctypes.CFUNCTYPE(ctypes.c_int, ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p)


@lru_cache(maxsize=1)
def _espeak():
    import espeakng_loader

    lib = ctypes.CDLL(espeakng_loader.get_library_path())
    lib.espeak_Initialize.argtypes = [ctypes.c_int, ctypes.c_int, ctypes.c_char_p, ctypes.c_int]
    lib.espeak_SetVoiceByName.argtypes = [ctypes.c_char_p]
    lib.espeak_SetParameter.argtypes = [ctypes.c_int, ctypes.c_int, ctypes.c_int]
    lib.espeak_SetSynthCallback.argtypes = [_AudioCallback]
    lib.espeak_SetSynthCallback.restype = None
    lib.espeak_Synth.argtypes = [
        ctypes.c_char_p, ctypes.c_size_t, ctypes.c_uint, ctypes.c_int,
        ctypes.c_uint, ctypes.c_uint, ctypes.c_void_p, ctypes.c_void_p,
    ]
    root = str(Path(espeakng_loader.get_data_path()).parent)
    if os.name == "nt":
        # eSpeak на Windows открывает словари через узкий файловый API C.
        # Короткий путь помогает в каталогах с нелатинским именем пользователя.
        import pywintypes
        import win32api

        try:
            root = win32api.GetShortPathName(root)
        except pywintypes.error:
            pass
        data_path = root.encode("mbcs")
    else:
        data_path = os.fsencode(root)
    # AUDIO_OUTPUT_SYNCHRONOUS и espeakINITIALIZE_DONT_EXIT. Ошибка данных
    # должна вернуть управление приложению, а не завершить весь процесс.
    hz = lib.espeak_Initialize(2, 100, data_path, 0x8000)
    if hz <= 0 or lib.espeak_SetVoiceByName(b"ru"):
        raise OSError("Не удалось загрузить русский голос eSpeak NG.")
    return lib, hz


def bundled_audio(text, rate, cancel):
    """Резервный синтез без сети, системных голосов и загрузки моделей."""
    chunks = []

    @_AudioCallback
    def collect(samples, count, _events):
        if cancel.is_set():
            return 1
        if samples and count > 0:
            chunks.append(ctypes.string_at(samples, 2 * count))
        return 0

    # У eSpeak один глобальный обработчик. Он нужен только во время синхронного вызова.
    with _espeak_lock:
        if cancel.is_set():
            raise InterruptedError
        lib, hz = _espeak()
        if lib.espeak_SetParameter(1, round(165 * (1 + rate / 100)), 0):
            raise OSError("Не удалось задать скорость eSpeak NG.")
        data = text.encode("utf-8")
        lib.espeak_SetSynthCallback(collect)
        try:
            # espeakCHARS_UTF8 | espeakENDPAUSE. Текст передаётся без разбора SSML.
            result = lib.espeak_Synth(data, len(data) + 1, 0, 1, 0, 0x1001, None, None)
        finally:
            lib.espeak_SetSynthCallback(_AudioCallback())
        if cancel.is_set():
            raise InterruptedError
        if result:
            raise OSError("Ошибка синтеза eSpeak NG.")
    return pack_speech(np.frombuffer(b"".join(chunks), dtype="<i2"), hz)


@lru_cache(maxsize=1)
def _load_piper(path, modified, config_modified):
    from piper import PiperVoice
    return PiperVoice.load(path)


def piper_audio(text, rate, model_path, cancel):
    path = Path(model_path)
    if (
        path.suffix.lower() != ".onnx"
        or not path.is_file()
        or not Path(str(path) + ".json").is_file()
    ):
        raise ValueError("Для Piper выбери файл .onnx с соседним .onnx.json.")
    from piper import SynthesisConfig

    voice = _load_piper(path, path.stat().st_mtime_ns, Path(str(path) + ".json").stat().st_mtime_ns)
    chunks = []
    config = SynthesisConfig(length_scale=1 / (1 + rate / 100))
    for chunk in voice.synthesize(text, syn_config=config):
        if cancel.is_set():
            raise InterruptedError
        chunks.append(chunk.audio_int16_array)
    if not chunks:
        raise ValueError("Локальный голос вернул пустой звук.")
    return pack_speech(np.concatenate(chunks), voice.config.sample_rate)


def reference_audio(text, rate, files, cancel):
    from reference_voice import generate

    raw = generate(text, rate, files, cancel)
    with wave.open(io.BytesIO(raw)) as wav:
        if wav.getsampwidth() != 2 or wav.getnchannels() != 1:
            raise ValueError("Ожидался монофонический WAV PCM16.")
        samples = np.frombuffer(wav.readframes(wav.getnframes()), dtype="<i2")
        return pack_speech(samples, wav.getframerate())


def online_audio(text, rate, cancel):
    global _edge_retry_at
    for attempt in range(2):
        try:
            raw = asyncio.run(edge_audio(text, rate, cancel))
            if cancel.is_set():
                raise InterruptedError
            speech = decode_mp3(raw)
            _edge_retry_at = 0.0
            return speech
        except InterruptedError:
            raise
        except Exception as exc:
            if cancel.is_set():
                raise InterruptedError from exc
            if attempt or isinstance(exc, TimeoutError):
                _edge_retry_at = time.monotonic() + 60
                raise
            if cancel.wait(0.2):
                raise InterruptedError from exc


def speech_parts(text):
    """Start long replies at a natural pause, then buffer one sentence at a time."""
    from snippets import for_voice
    text = for_voice(text)
    first = True
    for line in re.split(r"(?<=[.!?…])\s+|[\r\n]+", text.strip()):
        if not re.search(r"\w", line):
            continue
        if first and len(line) > 65:
            pause = re.search(r"^.{20,60}?[,:;—]\s+", line)
            if pause and len(line) - pause.end() >= 15:
                yield line[:pause.end()].rstrip()
                line = line[pause.end():]
        first = False
        while len(line) > 145:
            cut = line.rfind(" ", 0, 146)
            if cut < 1:
                cut = 145
            yield line[:cut]
            line = line[cut:].lstrip()
        if line:
            yield line


def synthesize(text, rate, model_path, cancel: threading.Event, *, local_only=False):
    if cancel.is_set():
        raise InterruptedError
    text = text.replace("\x00", " ").strip()
    if not text:
        raise ValueError("Нет текста для озвучки.")

    from portable_voice import load_voice
    from reference_voice import installation

    choices = []
    failed = []
    loading = False
    if model_path:
        choices.append(("Piper", lambda: piper_audio(text, rate, model_path, cancel)))
    try:
        directory = voice_directory(cancel, download=not model_path)
    except VoiceLoading:
        directory = None
        loading = True
    except InterruptedError:
        raise
    except Exception:
        directory = None
        failed.append("пакет голоса")
    if directory:
        choices.append(("Моника", lambda: pack_speech(load_voice(directory).speak(text, rate, cancel), 24000)))
    try:
        files = installation() if not directory and not model_path else None
    except OSError:
        failed.append("локальный голос")
        files = None
    if files:
        choices.append(("локальный голос", lambda: reference_audio(text, rate, files, cancel)))
    offline = bool(choices or local_only or failed or loading)
    edge = ("Edge TTS", lambda: online_audio(text, rate, cancel))
    retry_later = time.monotonic() < _edge_retry_at
    if not offline and not retry_later:
        choices.append(edge)
    if os.name != "nt":
        choices.append(("системный голос", lambda: system_audio(text, rate, cancel)))
    choices.append(("eSpeak NG", lambda: bundled_audio(text, rate, cancel)))
    if not offline and retry_later:
        choices.append(edge)

    for name, generate in choices:
        if cancel.is_set():
            raise InterruptedError
        try:
            speech = generate()
        except InterruptedError:
            raise
        except Exception as exc:
            if cancel.is_set():
                raise InterruptedError from exc
            failed.append(name)
            continue
        if cancel.is_set():
            raise InterruptedError
        if loading:
            speech.notice = f"Загружаю основной голос. Пока использую {name}."
        elif not failed and name == "eSpeak NG":
            speech.notice = "Голос Моники недоступен. Используется eSpeak NG."
        if failed:
            speech.notice = f"Недоступен {failed[0]}. Для ответа используется {name}."
        return speech
    raise RuntimeError("Не удалось синтезировать речь. Проверены " + ", ".join(failed) + ".")


class Player(QObject):
    finished = Signal()
    failed = Signal(str)
    started = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.output = self.player = self.buffer = self.speech = None
        self.watchdog = QTimer(self)
        self.watchdog.setSingleShot(True)
        self.watchdog.setInterval(10000)
        self.watchdog.timeout.connect(self._stalled)

    def _init_device(self):
        self.output = QAudioOutput(self)
        self.player = QMediaPlayer(self)
        self.player.setAudioOutput(self.output)
        self.player.mediaStatusChanged.connect(self._status)
        self.player.playbackStateChanged.connect(self._playback)
        self.player.positionChanged.connect(self._progress)
        self.player.errorOccurred.connect(self._error)
        self.buffer = self.speech = None

    def play(self, speech, volume):
        self.stop()
        if QMediaDevices.defaultAudioOutput().isNull():
            self.failed.emit("Устройство вывода звука не найдено.")
            return
        if self.player is None:
            self._init_device()
        self.speech = speech
        self.output.setVolume(volume / 100)
        self.buffer = QBuffer(self)
        self.buffer.setData(QByteArray(speech.wave))
        if not self.buffer.open(QIODevice.OpenModeFlag.ReadOnly):
            self.stop()
            self.failed.emit("Не удалось открыть аудиобуфер.")
            return
        self.watchdog.start()
        self.player.setSourceDevice(self.buffer, QUrl("voice.wav"))
        if self.speech is speech:
            self.player.play()

    def level(self):
        if (
            self.speech is None
            or self.player.playbackState() != QMediaPlayer.PlaybackState.PlayingState
        ):
            return 0.0
        index = int(self.player.position() / 1000 / self.speech.interval)
        if index >= len(self.speech.levels):
            return 0.0
        return float(self.speech.levels[index]) * self.output.volume()

    def stop(self):
        self.watchdog.stop()
        self.speech = None
        if self.player is None:
            return
        self.player.stop()
        self.player.setSource(QUrl())
        if self.buffer:
            self.buffer.close()
            self.buffer.deleteLater()
            self.buffer = None

    def _progress(self, position):
        if self.speech:
            self.watchdog.start()

    def _stalled(self):
        if self.speech:
            self.stop()
            self.failed.emit("Воспроизведение не отвечает. Проверь устройство вывода звука.")

    def _playback(self, state):
        if self.speech and state == QMediaPlayer.PlaybackState.PlayingState:
            self.started.emit()

    def _status(self, status):
        if self.speech and status == QMediaPlayer.MediaStatus.EndOfMedia:
            self.stop()
            self.finished.emit()

    def _error(self, error, message):
        if self.speech and error != QMediaPlayer.Error.NoError:
            self.stop()
            self.failed.emit(message or "Устройство воспроизведения недоступно.")
