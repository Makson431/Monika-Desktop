import json
import queue
import re
import threading
import time
from collections import deque
from functools import lru_cache
from settings import ROOT

import numpy as np
from PySide6.QtCore import QObject, Signal
from PySide6.QtMultimedia import QAudio, QAudioFormat, QAudioSource, QMediaDevices


def convert_samples(raw, rate, channels, dtype):
    values = np.frombuffer(raw, dtype=dtype)
    values = values[: len(values) // channels * channels].reshape(-1, channels)
    kind = np.dtype(dtype)
    mono = values.astype(np.float32).mean(axis=1)
    if kind == np.dtype("uint8"):
        mono = (mono - 128) / 128
    elif kind.kind == "i":
        mono /= float(2 ** (8 * kind.itemsize - 1))
    if rate != 16000 and len(mono):
        mono = np.interp(
            np.arange(0, len(mono), rate / 16000), np.arange(len(mono)), mono
        ).astype(np.float32)
    return np.ascontiguousarray(mono, dtype=np.float32)


WAKE = re.compile(r"^\W*(?:моника|monika)\b[\W_]*", re.IGNORECASE)


class SpeechGate:
    """Split mono 16 kHz audio at pauses, retaining the start of quiet words."""

    def __init__(self, pause_frames=42):
        self.pause_frames = pause_frames
        self.lead = deque(maxlen=15)
        self.frames = []
        self.tail = np.empty(0, dtype=np.float32)
        self.noise = 0.002
        self.quiet = 0

    def feed(self, samples):
        samples = np.concatenate((self.tail, samples))
        end = len(samples) // 320 * 320
        self.tail = samples[end:].copy()
        for frame in samples[:end].reshape(-1, 320):
            rms = float(np.sqrt(np.mean(frame * frame)))
            voiced = rms > max(0.003, self.noise * 2.7)
            if not self.frames:
                if not voiced:
                    self.noise = 0.97 * self.noise + 0.03 * rms
                    self.lead.append(frame.copy())
                    continue
                self.frames.extend(self.lead)
                self.lead.clear()
            self.frames.append(frame.copy())
            self.quiet = 0 if voiced else self.quiet + 1
            if self.quiet >= self.pause_frames or len(self.frames) >= 2250:
                clip = np.concatenate(self.frames)
                self.frames.clear()
                self.quiet = 0
                yield clip


@lru_cache(maxsize=1)
def wake_model():
    from vosk import Model, SetLogLevel

    SetLogLevel(-1)
    return Model(str(ROOT / "models" / "vosk-model-small-ru-0.22"))


class VoiceStream:
    """Process one microphone session in order, outside the Qt event loop."""

    def __init__(self, notify):
        self.notify = notify
        self.blocks = queue.Queue(maxsize=256)
        self.closed = threading.Event()
        self.speaking = False
        threading.Thread(target=self.run, daemon=True, name="wake-word").start()

    def push(self, samples):
        try:
            self.blocks.put_nowait((samples, time.monotonic()))
        except queue.Full:
            pass

    def run(self):
        try:
            from vosk import KaldiRecognizer
            recognizer = KaldiRecognizer(wake_model(), 16000)
        except Exception:
            recognizer = None
        gate = SpeechGate()
        early_checked = False
        announced = False
        while not self.closed.is_set():
            try:
                samples, ended = self.blocks.get(timeout=0.2)
            except queue.Empty:
                continue
            # Keep the recognizer and pause detector on the same time line.
            for start in range(0, len(samples), 320):
                if self.closed.is_set():
                    return
                block = samples[start:start + 320]
                clips = list(gate.feed(block))
                self.speaking = bool(gate.frames)
                if recognizer and (self.speaking or clips):
                    pcm = (np.clip(block, -1, 1) * 32767).astype("<i2").tobytes()
                    recognizer.AcceptWaveform(pcm)
                    if not announced and not early_checked:
                        partial = json.loads(recognizer.PartialResult()).get("partial", "")
                        if WAKE.match(partial):
                            announced = True
                            self.notify(self, "partial", None, ended)
                # End an isolated name early. Keep the longer pause for dictation,
                # so a hesitation inside the request does not cut off its ending.
                if recognizer and not early_checked and gate.quiet == 14:
                    early_checked = True
                    probe = json.loads(recognizer.FinalResult()).get("text", "")
                    recognizer.Reset()
                    if WAKE.fullmatch(probe):
                        gate.frames.clear()
                        gate.quiet = 0
                        self.speaking = False
                        self.notify(self, "name", None, ended)
                        announced = early_checked = False
                        continue
                    # The recognizer has consumed this prefix. The complete PCM
                    # is still in gate.frames and will go to Whisper.
                for clip in clips:
                    final = ""
                    if recognizer:
                        final = json.loads(recognizer.FinalResult()).get("text", "")
                        recognizer.Reset()
                    self.notify(self, "name" if not early_checked and WAKE.fullmatch(final)
                                else "clip", clip, ended)
                    announced = early_checked = False


class Recorder(QObject):
    speechEvent = Signal(object, str, object, float)
    limit = Signal()
    failed = Signal(str)
    MAX_SECONDS = 45

    def __init__(self, parent=None):
        super().__init__(parent)
        self.source = self.io = self.fmt = None
        self.raw = bytearray()
        self.full = False

    def start(self, permitted, microphone_id="", streaming=False):
        if not permitted:
            raise PermissionError("Включи микрофон в настройках.")
        if self.source:
            return
        dev = QMediaDevices.defaultAudioInput()
        if microphone_id:
            dev = next((item for item in QMediaDevices.audioInputs()
                        if bytes(item.id()).hex() == microphone_id), None)
        if dev is None or dev.isNull():
            raise OSError("Микрофон не найден. Проверь системное устройство ввода.")
        fmt = QAudioFormat()
        fmt.setSampleRate(16000)
        fmt.setChannelCount(1)
        fmt.setSampleFormat(QAudioFormat.SampleFormat.Int16)
        self.fmt = fmt if dev.isFormatSupported(fmt) else dev.preferredFormat()
        self.stream = VoiceStream(self.speechEvent.emit) if streaming else None
        self.raw.clear()
        self.full = False
        self.source = QAudioSource(dev, self.fmt, self)
        self.io = self.source.start()
        if self.io:
            self.io.readyRead.connect(self._read)
        if not self.io or self.source.error().value != QAudio.Error.NoError.value:
            self.stop(discard=True)
            raise OSError("Система не предоставила доступ к микрофону.")
        self.source.stateChanged.connect(self._state)

    def _state(self, state):
        if (
            self.source
            and state.value == QAudio.State.StoppedState.value
            and self.source.error().value != QAudio.Error.NoError.value
        ):
            self.failed.emit("Запись прервана. Проверь устройство ввода.")

    def _read(self):
        if not self.io:
            return
        capacity = self.fmt.bytesForDuration(self.MAX_SECONDS * 1000000)
        data = bytes(self.io.readAll())
        if self.stream is not None:
            self.raw.extend(data)
            size = self.fmt.bytesPerFrame()
            end = len(self.raw) // size * size
            samples = self.samples(self.raw[:end])
            del self.raw[:end]
            self.stream.push(samples)
            return
        self.raw.extend(data[: max(0, capacity - len(self.raw))])
        if len(self.raw) >= capacity and not self.full:
            self.full = True
            self.limit.emit()

    def stop(self, discard=False):
        src, self.source = self.source, None
        if not src:
            return None
        if self.io:
            self.io.readyRead.disconnect(self._read)
            if not discard:
                self._read()
        if self.stream is not None:
            self.stream.closed.set()
            self.stream = None
        src.stop()
        self.io = None
        src.deleteLater()
        raw, self.raw = self.raw, bytearray()
        if discard or not raw:
            return None
        return self.samples(raw)

    def samples(self, raw):
        dtype = {
            QAudioFormat.SampleFormat.Int16: "<i2",
            QAudioFormat.SampleFormat.Int32: "<i4",
            QAudioFormat.SampleFormat.UInt8: "uint8",
            QAudioFormat.SampleFormat.Float: "<f4",
        }[self.fmt.sampleFormat()]
        size = np.dtype(dtype).itemsize
        return convert_samples(
            raw[: len(raw) // size * size],
            self.fmt.sampleRate(),
            self.fmt.channelCount(),
            dtype,
        )


class Transcriber:
    def __init__(self):
        self.model = self.device = None
        self.lock = threading.Lock()

    def recognize(self, samples, device, cancel, model_size="small"):
        if len(samples) < 2400 or np.max(np.abs(samples)) < 0.002:
            return ""
        with self.lock:
            if cancel.is_set():
                raise InterruptedError
            if self.device != (device, model_size) or self.model is None:
                from faster_whisper import WhisperModel

                self.model = None
                self.model = WhisperModel(
                    model_size,
                    device=device,
                    compute_type="int8" if device == "cpu" else "int8_float16",
                    cpu_threads=4,
                )
                self.device = (device, model_size)
            segments, _ = self.model.transcribe(
                samples,
                language="ru",
                beam_size=5,
                vad_filter=True,
                condition_on_previous_text=False,
            )
            words = []
            for segment in segments:
                if cancel.is_set():
                    raise InterruptedError
                words.append(segment.text.strip())
        text = " ".join(words).strip()
        if not text:
            return ""
        return text
