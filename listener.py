import json
import queue
import re
import threading
import time
from collections import deque
from functools import lru_cache
from pathlib import Path
from settings import ROOT

import numpy as np
from PySide6.QtCore import QObject, Signal
from PySide6.QtMultimedia import QAudio, QAudioFormat, QAudioSource, QMediaDevices


def convert_samples(raw, rate, channels, dtype):
    values = np.frombuffer(raw, dtype=dtype)
    values = values[: len(values) // channels * channels].reshape(-1, channels)
    kind = np.dtype(dtype)
    values = values.astype(np.float32)
    if kind == np.dtype("uint8"):
        values = (values - 128) / 128
    elif kind.kind == "i":
        values /= float(2 ** (8 * kind.itemsize - 1))
    mono = values.mean(axis=1)
    if channels > 1 and len(mono):
        power = np.mean(values * values, axis=0)
        strongest = int(power.argmax())
        if np.mean(mono * mono) < 0.3 * power[strongest]:
            mono = values[:, strongest]
    if rate == 48000 and len(mono) % 3 == 0:
        return mono.reshape(-1, 3).mean(axis=1)
    if rate != 16000 and len(mono):
        mono = np.interp(
            np.arange(0, len(mono), rate / 16000), np.arange(len(mono)), mono
        ).astype(np.float32)
    return np.ascontiguousarray(mono, dtype=np.float32)


WAKE = re.compile(r"^\W*(?:моника|monika|monica)\b[\W_]*", re.IGNORECASE)


FRAME = 512  # 32 ms at 16 kHz, the native window of the bundled Silero VAD.


class SpeechDetector:
    """Keep Silero state across buffers, but never across microphone sessions."""

    def __init__(self):
        from faster_whisper.vad import get_vad_model

        self.session = get_vad_model().session
        self.h = np.zeros((1, 1, 128), dtype=np.float32)
        self.c = np.zeros_like(self.h)
        self.window = np.zeros((1, FRAME + 64), dtype=np.float32)

    def __call__(self, frame):
        self.window[0, :64] = self.window[0, -64:]
        self.window[0, 64:] = frame
        score, self.h, self.c = self.session.run(
            None, {"input": self.window, "h": self.h, "c": self.c}
        )
        return float(score.item())


def normalize_clip(samples):
    """Use one gain for the utterance so pauses are not amplified separately."""
    samples = np.asarray(samples, dtype=np.float32)
    samples = samples - samples.mean()
    peak = float(np.percentile(np.abs(samples), 99.9))
    return np.clip(samples * min(64.0, 0.8 / max(peak, 0.001)), -1, 1)


class SpeechGate:
    def __init__(self, detector, pause_frames=34):
        self.detector = detector
        self.pause_frames = pause_frames
        self.lead = deque(maxlen=13)
        self.frames = []
        self.quiet = 0
        self.peak = 0.0
        self.noise = 0.0004

    def step(self, frame):
        # A peak follower with fast attack and slow release avoids boosting
        # background noise between syllables. Whisper gets the original PCM.
        self.peak = max(float(np.max(np.abs(frame))), self.peak * 0.94)
        scaled = frame * min(64.0, 0.8 / max(0.001, self.peak))
        rms = float(np.sqrt(np.mean(frame * frame)))
        if self.detector is not None:
            prob = self.detector(scaled)
            voiced = prob >= (0.18 if self.frames else 0.36)
        else:
            voiced = rms > max(0.0003, self.noise * 2.7)
            if not voiced:
                self.noise = self.noise * 0.96 + rms * 0.04
        if not self.frames:
            if not voiced:
                self.lead.append(frame.copy())
                return None
            self.frames.extend(self.lead)
            self.lead.clear()
            # Keep all pre-roll for Whisper. Align Vosk to the acoustic onset
            # instead of making it decode the preceding silence.
            block = normalize_clip(np.concatenate([*self.frames, frame]))
            onset = int(np.argmax(np.abs(block) >= 0.02))
            block = block[onset:]
        else:
            block = scaled
        self.frames.append(frame.copy())
        self.quiet = 0 if voiced else self.quiet + 1
        return block

    def take(self):
        clip = np.concatenate(self.frames)
        self.frames.clear()
        self.quiet = 0
        return clip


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
            # Never execute a command spliced together across lost audio.
            self.closed.set()
            self.notify(self, "error", "Поток микрофона перегружен. Проверь устройство ввода.", time.monotonic())

    def run(self):
        try:
            self._listen()
        except Exception as exc:
            if not self.closed.is_set():
                self.notify(self, "error", str(exc), time.monotonic())

    def _listen(self):
        try:
            from vosk import KaldiRecognizer
            recognizer = KaldiRecognizer(wake_model(), 16000)
        except Exception:
            recognizer = None
        try:
            detector = SpeechDetector()
        except (ImportError, OSError, RuntimeError, AttributeError):
            detector = None
        gate = SpeechGate(detector)
        prefix = ""
        early_checked = announced = False
        tail = np.empty(0, dtype=np.float32)
        while not self.closed.is_set():
            try:
                samples, ended = self.blocks.get(timeout=0.2)
            except queue.Empty:
                continue
            samples = np.concatenate((tail, samples))
            end = len(samples) // FRAME * FRAME
            tail = samples[end:].copy()
            for start in range(0, end, FRAME):
                if self.closed.is_set():
                    return
                block = gate.step(samples[start:start + FRAME])
                self.speaking = bool(gate.frames)
                if block is None:
                    continue
                stamp = ended - (len(samples) - start - FRAME) / 16000
                if recognizer is not None:
                    pcm = (np.clip(block, -1, 1) * 32767).astype("<i2").tobytes()
                    recognizer.AcceptWaveform(pcm)
                    if not announced and not early_checked:
                        partial = json.loads(recognizer.PartialResult()).get("partial", "")
                        if WAKE.match(partial):
                            announced = True
                            self.notify(self, "partial", None, stamp)
                    if gate.quiet == 10 and not early_checked:
                        early_checked = True
                        prefix = json.loads(recognizer.FinalResult()).get("text", "")
                        recognizer.Reset()
                        if WAKE.fullmatch(prefix):
                            gate.take()
                            prefix = ""
                            self.speaking = False
                            self.notify(self, "name", None, stamp)
                            announced = early_checked = False
                            continue
                if gate.quiet >= gate.pause_frames or len(gate.frames) * FRAME >= 45 * 16000:
                    if recognizer is not None:
                        suffix = json.loads(recognizer.FinalResult()).get("text", "")
                        prefix = (prefix + " " + suffix).strip()
                        recognizer.Reset()
                    clip = gate.take()
                    self.speaking = False
                    self.notify(self, "clip", (clip, prefix, announced), stamp)
                    prefix = ""
                    announced = early_checked = False


class Recorder(QObject):
    speechEvent = Signal(object, str, object, float)
    limit = Signal()
    failed = Signal(str)
    MAX_SECONDS = 45

    def __init__(self, parent=None):
        super().__init__(parent)
        self.source = self.io = self.fmt = None
        self.stream = None
        self.input_id = ""
        self.devices = QMediaDevices(self)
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
        self.input_id = bytes(dev.id()).hex()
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
            size = self.fmt.bytesPerFrame() * (3 if self.fmt.sampleRate() == 48000 else 1)
            end = len(self.raw) // size * size
            if not end:
                return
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

    def input_level(self):
        if not self.source or self.stream is not None or not self.raw:
            return 0.0
        # Один короткий отрезок для индикатора, без копирования всей записи.
        window = self.fmt.bytesForDuration(40000)
        frame = self.samples(self.raw[-window:])
        return min(1.0, float(np.sqrt(np.mean(frame ** 2))) * 6) if frame.size else 0.0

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
        self.loading = None
        self.retry_after = 0.0
        self.notice = ""
        self.cuda_failed = False

    def _fetch(self, model_size):
        from faster_whisper.utils import download_model
        try:
            download_model(model_size)
        except Exception:
            self.retry_after = time.monotonic() + 60

    def _local_model(self, model_size):
        from faster_whisper.utils import download_model
        try:
            path = Path(download_model(model_size, local_files_only=True))
            if all((path / name).is_file() for name in ("model.bin", "config.json", "tokenizer.json")):
                return str(path)
        except OSError:
            pass
        if time.monotonic() < self.retry_after:
            self.notice = "Whisper не загрузился. Пока использую встроенное распознавание Vosk."
        else:
            if not self.loading or not self.loading.is_alive():
                self.loading = threading.Thread(target=self._fetch, args=(model_size,), daemon=True)
                self.loading.start()
            self.notice = "Загружаю Whisper. Пока распознаю речь через Vosk."
        return None

    def decode(self, samples, device, cancel, model_size, fallback):
        self.notice = ""
        devices = ("cuda", "cpu") if device == "cuda" and not self.cuda_failed else ("cpu",)
        text = ""
        for backend in devices:
            try:
                text = self.recognize(samples, backend, cancel, model_size)
                break
            except InterruptedError:
                raise
            except Exception:
                if backend == "cuda":
                    self.cuda_failed = True
                    self.notice = "CUDA недоступна. Распознаю на процессоре."
                else:
                    self.notice = "Whisper недоступен. Использую Vosk. Проверь модель в настройках голоса."
        if cancel.is_set():
            raise InterruptedError
        return text or fallback, self.notice

    def manual(self, samples, device, cancel, model_size):
        if len(samples) < 4000 or not np.isfinite(samples).all() or np.std(samples) < 0.00015:
            return "", "Не расслышала. Удерживай микрофон, пока говоришь."
        text, notice = self.decode(samples, device, cancel, model_size, "")
        if text:
            return text, notice
        # При первой загрузке Whisper кнопка тоже должна работать без сети.
        try:
            from vosk import KaldiRecognizer
            recognizer = KaldiRecognizer(wake_model(), 16000)
            pcm = (normalize_clip(samples) * 32767).astype("<i2")
            words = []
            for start in range(0, len(pcm), 8000):
                if cancel.is_set():
                    raise InterruptedError
                if recognizer.AcceptWaveform(pcm[start:start + 8000].tobytes()):
                    words.append(json.loads(recognizer.Result()).get("text", ""))
            words.append(json.loads(recognizer.FinalResult()).get("text", ""))
            text = " ".join(words).strip()
            return text, notice if text else "Не расслышала. Попробуй ещё раз."
        except InterruptedError:
            raise
        except Exception as exc:
            raise RuntimeError("Не удалось распознать речь. Проверь модели Whisper и Vosk.") from exc

    def recognize(self, samples, device, cancel, model_size="small"):
        if len(samples) < 2400 or not np.isfinite(samples).all():
            return ""
        samples = normalize_clip(samples)
        if np.max(np.abs(samples)) < 0.005:
            return ""
        with self.lock:
            if cancel.is_set():
                raise InterruptedError
            if self.device != (device, model_size) or self.model is None:
                from faster_whisper import WhisperModel

                path = self._local_model(model_size)
                if not path:
                    return ""
                self.model = None
                self.model = WhisperModel(
                    path,
                    device=device,
                    compute_type="int8" if device == "cpu" else "int8_float16",
                    cpu_threads=4,
                )
                self.device = (device, model_size)
            segments, _ = self.model.transcribe(
                samples,
                language="ru",
                beam_size=5,
                temperature=0.0,
                # The streaming gate already validated speech and retained its edges.
                vad_filter=False,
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
