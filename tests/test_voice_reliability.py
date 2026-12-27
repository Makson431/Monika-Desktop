import asyncio
import io
import os
import threading
import time
import unittest
import wave
from unittest.mock import Mock, patch

import numpy as np

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtWidgets import QApplication

import voice


class SynthesisTests(unittest.TestCase):
    def setUp(self):
        self.cancel = threading.Event()
        self.sample = voice.pack_speech([0, 500, -500, 0], 22050)
        self.enterContext(patch.object(voice, "_edge_retry_at", 0.0))
        self.pack = self.enterContext(patch("voice.voice_directory", return_value=None))
        self.local = self.enterContext(patch("reference_voice.installation", return_value=None))
        self.edge = self.enterContext(patch("voice.edge_audio"))
        self.system = self.enterContext(patch("voice.system_audio", return_value=self.sample))
        self.real_bundled = voice.bundled_audio
        self.reserve = self.enterContext(patch("voice.bundled_audio", return_value=self.sample))

    def test_bundled_russian_voice_ten_offline_requests(self):
        self.system.side_effect = OSError("Системных голосов нет")
        self.reserve.side_effect = self.real_bundled
        for number, rate in enumerate(range(-45, 76, 13), 1):
            with self.subTest(number=number, rate=rate):
                speech = voice.synthesize(
                    f"Проверка русского голоса номер {number}.", rate, "", self.cancel,
                    local_only=True,
                )
                self.assertIn("eSpeak NG", speech.notice)
                with wave.open(io.BytesIO(speech.wave)) as wav:
                    self.assertEqual((wav.getnchannels(), wav.getsampwidth()), (1, 2))
                    self.assertGreater(wav.getnframes(), wav.getframerate() * 0.25)
                    duration = wav.getnframes() / wav.getframerate()
                self.assertAlmostEqual(duration, len(speech.levels) * speech.interval,
                                       delta=speech.interval)
                self.assertTrue(np.isfinite(speech.levels).all())
                self.assertGreater(float(max(speech.levels)), 0.01)
        self.edge.assert_not_called()

    def test_portable_voice_is_local_and_preferred(self):
        self.pack.return_value = "profile"
        with patch("portable_voice.load_voice") as load:
            load.return_value.speak.return_value = np.array([3, -3000, 1000], dtype=np.int16)
            speech = voice.synthesize("Привет", 0, "", self.cancel, local_only=True)
            self.assertTrue(speech.wave.startswith(b"RIFF"))
            load.assert_called_once_with("profile")
        self.system.assert_not_called()
        self.reserve.assert_not_called()
        self.edge.assert_not_called()

    def test_speech_parts_preserve_words_and_limit_long_sentences(self):
        text = "Привет! " + "слово " * 85 + "конец."
        parts = list(voice.speech_parts(text))
        self.assertEqual(parts[0], "Привет!")
        self.assertEqual(" ".join(parts), text)
        self.assertTrue(all(0 < len(s) <= 145 for s in parts))
        sentence = "Для начала давай посмотрим, какие приложения уже установлены на компьютере."
        self.assertEqual(next(voice.speech_parts(sentence)), "Для начала давай посмотрим,")

    def test_cold_start_uses_local_reserve_and_skips_markdown_code(self):
        from voice_pack import VoiceLoading
        self.pack.side_effect = VoiceLoading()
        speech = voice.synthesize("Пробная фраза", 0, "", self.cancel)
        self.assertIn("Загружаю", speech.notice)
        self.assertEqual(speech.wave, self.sample.wave)
        self.edge.assert_not_called()
        text = "Пример.\n~~~python\nprint('private')\n~~~\nГотово."
        parts = " ".join(voice.speech_parts(text))
        self.assertNotIn("private", parts)
        self.assertIn("Готово", parts)

    def test_missing_piper_stays_offline(self):
        speech = voice.synthesize("Личный ответ", 0, "no-such-model.onnx", self.cancel)
        self.assertIn("Piper", speech.notice)
        self.assertEqual(speech.wave, self.sample.wave)
        self.edge.assert_not_called()

    def test_missing_piper_prefers_installed_profile_without_download(self):
        self.pack.return_value = "profile"
        with patch("portable_voice.load_voice") as load:
            load.return_value.speak.return_value = np.array([3, -3000, 1000], dtype=np.int16)
            speech = voice.synthesize("Привет", 0, "missing.onnx", self.cancel)
            self.pack.assert_called_once_with(self.cancel, download=False)
            self.assertIn("Моника", speech.notice)
        self.reserve.assert_not_called()
        self.edge.assert_not_called()

    def test_damaged_voice_pack_uses_local_reserve(self):
        from zipfile import BadZipFile
        self.pack.side_effect = BadZipFile()
        speech = voice.synthesize("Привет", 0, "", self.cancel)
        self.assertIn("пакет голоса", speech.notice)
        self.assertEqual(speech.wave, self.sample.wave)
        self.edge.assert_not_called()

    def test_invalid_reference_audio_stays_offline(self):
        self.local.return_value = ("python", "model")
        with patch("reference_voice.generate", return_value=b"not audio"):
            speech = voice.synthesize("Привет", 0, "", self.cancel)
        self.assertIn("локальный голос", speech.notice)
        (self.reserve if os.name == "nt" else self.system).assert_called_once()
        self.edge.assert_not_called()

    def test_transient_failure_retries_edge(self):
        self.edge.side_effect = [ConnectionResetError(), b"ok"]
        with patch("voice.decode_mp3", return_value=self.sample) as decode:
            speech = voice.synthesize("Привет", 0, "", self.cancel)
        self.assertEqual(self.edge.await_count, 2)
        decode.assert_called_once_with(b"ok")
        self.assertFalse(speech.notice)
        self.system.assert_not_called()

    def test_timeout_uses_local_reserve_without_another_long_wait(self):
        self.edge.side_effect = TimeoutError()
        first = voice.synthesize("Первая фраза", 0, "", self.cancel)
        self.assertIn("Edge TTS", first.notice)
        voice.synthesize("Вторая фраза", 0, "", self.cancel)
        self.edge.assert_awaited_once()
        self.assertEqual((self.reserve if os.name == "nt" else self.system).call_count, 2)

    def test_network_recovery_when_both_reserves_fail_during_cooldown(self):
        voice._edge_retry_at = time.monotonic() + 10
        self.system.side_effect = OSError()
        self.edge.return_value = b"ok"
        with patch("voice.bundled_audio", side_effect=OSError()), \
             patch("voice.decode_mp3", return_value=self.sample):
            speech = voice.synthesize("Привет", 0, "", self.cancel)
        self.assertEqual(speech.wave, self.sample.wave)
        self.assertEqual(voice._edge_retry_at, 0.0)
        self.edge.assert_awaited_once()

    def test_cancel_before_request(self):
        self.cancel.set()
        with self.assertRaises(InterruptedError):
            voice.synthesize("Привет", 0, "", self.cancel)
        self.local.assert_not_called()
        self.system.assert_not_called()
        self.edge.assert_not_called()

    def test_cancel_during_network_failure_skips_retry_and_reserves(self):
        async def disconnect(*_):
            self.cancel.set()
            await asyncio.sleep(0)
            raise OSError()

        self.edge.side_effect = disconnect
        with self.assertRaises(InterruptedError):
            voice.synthesize("Привет", 0, "", self.cancel)
        self.edge.assert_awaited_once()
        self.system.assert_not_called()

    def test_all_offline_engines_failed(self):
        self.system.side_effect = OSError()
        with patch("voice.bundled_audio", side_effect=RuntimeError()), \
             self.assertRaisesRegex(RuntimeError, "eSpeak NG"):
            voice.synthesize("Личный ответ", 0, "", self.cancel, local_only=True)
        self.edge.assert_not_called()

    def test_empty_and_silent_audio_rejected(self):
        for data in ([], [0] * 2000):
            with self.assertRaises(ValueError):
                voice.pack_speech(data, 22050)


class PlaybackTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_stalled_player_emits_one_failure_and_releases_buffer(self):
        player = voice.Player()
        errors = []
        player.failed.connect(errors.append)
        player.player = Mock()
        player.output = Mock()
        with patch("voice.QMediaDevices") as devices:
            devices.defaultAudioOutput.return_value.isNull.return_value = False
            player.play(voice.pack_speech([0, 500, 0], 22050), 75)
        self.assertTrue(player.watchdog.isActive())
        player.watchdog.timeout.emit()
        player.watchdog.timeout.emit()
        self.assertEqual(len(errors), 1)
        self.assertFalse(player.watchdog.isActive())
        self.assertIsNone(player.speech)
        self.assertIsNone(player.buffer)

    def test_no_output_device_does_not_block_ui(self):
        player = voice.Player()
        errors = []
        player.failed.connect(errors.append)
        with patch("voice.QMediaDevices") as devices:
            devices.defaultAudioOutput.return_value.isNull.return_value = True
            player.play(voice.pack_speech([0, 500, 0], 22050), 75)
        self.assertEqual(len(errors), 1)
        self.assertFalse(player.watchdog.isActive())
        self.assertIsNone(player.speech)
