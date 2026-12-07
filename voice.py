import asyncio
import os
import re
import shutil
import subprocess
import sys
import tempfile
import io
import threading
import time
import wave
from urllib.request import getproxies
from dataclasses import dataclass
from pathlib import Path

import numpy as np
from PySide6.QtCore import QByteArray, QBuffer, QIODevice, QObject, QUrl, Signal
from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer, QMediaDevices

from jobs import cancellable
from settings import EDGE_VOICE


@dataclass
class Speech:
    wave: bytes
    levels: np.ndarray
    interval: float = 0.020


def pack_speech(pcm, sample_rate):
    samples = np.asarray(pcm, dtype="<i2").reshape(-1)
    if not len(samples):
        raise ValueError("Сервис вернул пустой звук.")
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

    return await cancellable(asyncio.wait_for(collect(), timeout=max(6, min(30, len(text) / 50))), cancel)


def windows_audio(text, rate, cancel):
    import pythoncom
    from win32com.client import Dispatch

    pythoncom.CoInitialize()
    try:
        voice = Dispatch("SAPI.SpVoice")
        voices = voice.GetVoices("Language=419")
        if voices.Count:
            voice.Voice = voices.Item(0)
        stream = Dispatch("SAPI.SpMemoryStream")
        fmt = Dispatch("SAPI.SpAudioFormat")
        fmt.Type = 22  # SAFT22kHz16BitMono
        stream.Format = fmt
        voice.AudioOutputStream = stream
        voice.Rate = round(rate / 10)
        voice.Speak(text, 17)  # asynchronous, literal text
        while not voice.WaitUntilDone(80):
            if cancel.is_set():
                voice.Speak("", 3)
                raise InterruptedError
        pcm = np.frombuffer(bytes(stream.GetData()), dtype="<i2")
        return pack_speech(pcm, 22050)
    finally:
        pythoncom.CoUninitialize()


def system_audio(text, rate, cancel):
    if os.name == "nt":
        return windows_audio(text, rate, cancel)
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
        with subprocess.Popen(args) as process:
            try:
                while process.poll() is None:
                    if cancel.wait(0.08):
                        raise InterruptedError
                if process.returncode:
                    raise OSError("Системный синтезатор не смог озвучить ответ.")
            finally:
                if process.poll() is None:
                    process.kill()
        return decode_mp3(output.read_bytes())


def synthesize(text, rate, model_path, cancel: threading.Event):
    if cancel.is_set():
        raise InterruptedError
    if model_path:
        try:
            from piper import PiperVoice, SynthesisConfig
        except ImportError as exc:
            raise ValueError(
                "Установи дополнение Piper по инструкции README или очисти поле локального голоса."
            ) from exc

        path = Path(model_path)
        if (
            path.suffix.lower() != ".onnx"
            or not path.is_file()
            or not Path(str(path) + ".json").is_file()
        ):
            raise ValueError("Для Piper выбери файл .onnx с соседним .onnx.json.")
        voice = PiperVoice.load(path)
        chunks = []
        config = SynthesisConfig(length_scale=1 / (1 + rate / 100))
        for chunk in voice.synthesize(text, syn_config=config):
            if cancel.is_set():
                raise InterruptedError
            chunks.append(chunk.audio_int16_array)
        if not chunks:
            raise ValueError("Локальный голос вернул пустой звук.")
        return pack_speech(np.concatenate(chunks), voice.config.sample_rate)
    from reference_voice import installation, generate
    files = installation()
    if files:
        raw = generate(text, rate, files, cancel)
        with wave.open(io.BytesIO(raw)) as wav:
            return pack_speech(np.frombuffer(wav.readframes(wav.getnframes()), dtype="<i2"), wav.getframerate())
    global _edge_retry_at
    if time.monotonic() < _edge_retry_at:
        return system_audio(text, rate, cancel)
    try:
        raw = asyncio.run(edge_audio(text, rate, cancel))
        if cancel.is_set():
            raise InterruptedError
        return decode_mp3(raw)
    except InterruptedError:
        raise
    except Exception:
        if cancel.is_set():
            raise InterruptedError
        _edge_retry_at = time.monotonic() + 300
        return system_audio(text, rate, cancel)


class Player(QObject):
    finished = Signal()
    failed = Signal(str)
    started = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.output = self.player = self.buffer = self.speech = None

    def _init_device(self):
        self.output = QAudioOutput(self)
        self.player = QMediaPlayer(self)
        self.player.setAudioOutput(self.output)
        self.player.mediaStatusChanged.connect(self._status)
        self.player.playbackStateChanged.connect(self._playback)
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
        self.buffer.open(QIODevice.OpenModeFlag.ReadOnly)
        self.player.setSourceDevice(self.buffer, QUrl("voice.wav"))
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
        self.speech = None
        if self.player is None:
            return
        self.player.stop()
        self.player.setSource(QUrl())
        if self.buffer:
            self.buffer.close()
            self.buffer.deleteLater()
            self.buffer = None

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
