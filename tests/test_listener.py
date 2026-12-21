import threading
import unittest
from unittest.mock import Mock, patch

import numpy as np

from listener import FRAME, SpeechDetector, SpeechGate, Transcriber, WAKE, convert_samples, normalize_clip


class SpeechInput(unittest.TestCase):
    def test_quiet_stereo_and_inverse_channels(self):
        x = np.arange(600, dtype=np.int16)
        for right in (-x, np.zeros_like(x)):
            stereo = np.column_stack((x, right))
            mono = convert_samples(stereo.tobytes(), 48000, 2, "<i2")
            np.testing.assert_allclose(mono, x.reshape(-1, 3).mean(axis=1) / 32768)

    def test_streaming_detector_ignores_silence_and_stationary_noise(self):
        gate = SpeechGate(SpeechDetector())
        rng = np.random.default_rng(42)
        for level in (0, 0.003):
            for _ in range(45):
                block = rng.normal(0, level, FRAME).astype("float32")
                self.assertIsNone(gate.step(block))
        self.assertFalse(gate.frames)

    def test_pre_roll_hesitation_and_quiet_tail(self):
        gate = SpeechGate(lambda block: 0.95 if block.any() else 0.0)
        silent = np.zeros(FRAME, "float32")
        soft = np.sin(np.arange(FRAME) * 0.1).astype("float32") * 0.0005
        for _ in range(18):
            gate.step(silent)
        self.assertIsNotNone(gate.step(soft))
        self.assertEqual(len(gate.frames), 14)
        for _ in range(29):
            gate.step(silent)
        self.assertLess(gate.quiet, gate.pause_frames)
        gate.step(soft)
        self.assertEqual(gate.quiet, 0)
        clip = gate.take()
        np.testing.assert_equal(clip[-FRAME:], soft)
        self.assertFalse(gate.frames)
        self.assertGreater(abs(normalize_clip(clip)).max(), 0.02)

    def test_whisper_receives_quiet_words_without_a_second_vad_cut(self):
        tr = Transcriber()
        tr.device = ("cpu", "medium")
        tr.model = Mock()
        tr.model.transcribe.return_value = ([Mock(text=" Открой YouTube. ")], None)
        cancel = threading.Event()
        samples = np.zeros(16000, "float32")
        self.assertEqual(tr.recognize(samples, "cpu", cancel, "medium"), "")
        tr.model.transcribe.assert_not_called()
        samples[2000:8000] = 0.0007
        self.assertEqual(tr.recognize(samples, "cpu", cancel, "medium"), "Открой YouTube.")
        args, kwargs = tr.model.transcribe.call_args
        self.assertFalse(kwargs["vad_filter"])
        self.assertEqual(kwargs["language"], "ru")
        self.assertGreater(np.max(args[0]), 0.02)
        self.assertEqual(len(args[0]), len(samples))

    def test_name_must_be_a_separate_word_at_the_start(self):
        for name in ("Monica", "Monika", "Моника"):
            self.assertTrue(WAKE.match(name + ", открой сайт"))
        for text in ("Мониками", "Просто Моника", "Открой браузер"):
            self.assertIsNone(WAKE.match(text))

    def test_missing_whisper_does_not_block_command_or_disable_microphone(self):
        tr = Transcriber()
        samples = np.sin(np.arange(16000) * 0.1).astype("float32")
        with patch("faster_whisper.utils.download_model", side_effect=FileNotFoundError), patch.object(
            tr, "_fetch"
        ) as fetch:
            text, notice = tr.decode(samples, "cpu", threading.Event(), "small", "который час")
            tr.loading.join(2)
            fetch.assert_called_once_with("small")
        self.assertEqual(text, "который час")
        self.assertIn("Vosk", notice)
        with patch.object(tr, "recognize", side_effect=InterruptedError):
            with self.assertRaises(InterruptedError):
                tr.decode(samples, "cpu", threading.Event(), "small", "который час")

    def test_bad_cuda_retries_same_audio_on_cpu(self):
        tr = Transcriber()
        with patch.object(tr, "recognize", side_effect=[RuntimeError(), "Привет", "Как дела"]) as worker:
            args = (np.ones(3000), "cuda", threading.Event(), "small", "")
            self.assertEqual(tr.decode(*args)[0], "Привет")
            self.assertEqual(tr.decode(*args)[0], "Как дела")
            self.assertEqual([call.args[1] for call in worker.call_args_list], ["cuda", "cpu", "cpu"])
