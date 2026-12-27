import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import asyncio
import base64
import threading
import unittest
from unittest.mock import Mock, AsyncMock, patch
from PySide6.QtCore import QRect
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QApplication
from screen_capture import VisionSession, capture_region, jpeg
from brain import Reply, _ocr_answer
from vision_ui import WindowFrame


class Vision(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_scoped_region_and_scaling(self):
        monitor = Mock()
        monitor.name.return_value = "Left"
        monitor.geometry.return_value = QRect(-1280, -30, 1280, 900)
        monitor.grabWindow.return_value.toImage.return_value = QImage(64, 32, QImage.Format.Format_RGB32)
        capture_region([monitor], ("Left", QRect(-1200, 40, 64, 32)))
        monitor.grabWindow.assert_called_once_with(0, 80, 70, 64, 32)
        with self.assertRaises(OSError):
            capture_region([monitor], ("Left", QRect(-20, 40, 64, 32)))
        self.assertEqual(monitor.grabWindow.call_count, 1)
        frame = QImage(3840, 2160, QImage.Format.Format_RGB32)
        frame.fill(0)
        decoded = QImage.fromData(base64.b64decode(jpeg(frame)))
        self.assertEqual((decoded.width(), decoded.height()), (1920, 1080))

    def test_cached_answer_is_question_specific_and_can_be_revoked(self):
        v = VisionSession()
        token = threading.Event()
        ask = Mock(return_value=Reply("Да"))
        def run(question="Что?", data="AAA", quiet=False):
            return v.analyze(data, question, ask, token, None, quiet)
        self.assertEqual(run(), run())
        self.assertIsNone(run(quiet=True))
        self.assertEqual(ask.call_count, 1)
        run("Почему?")
        run("Почему?", "BBB")
        self.assertEqual(ask.call_count, 3)
        v.close()
        self.assertIsNone(v.reply)
        with self.assertRaises(InterruptedError):
            run()

    def test_ocr_cached_within_one_session(self):
        source = VisionSession()
        with patch("brain.screen_text", AsyncMock(return_value="SyntaxError")) as ocr, \
                patch("brain._request", AsyncMock(return_value=Reply("Ошибка"))):
            for question in ("Что это?", "Что исправить?"):
                asyncio.run(_ocr_answer(question, [], None, "", "fake", True, None, source))
            ocr.assert_awaited_once()
        source.close()
        self.assertIsNone(source.ocr)

    def test_invalid_window_fails_closed(self):
        source = WindowFrame(None)
        errors = []
        source.failed.connect(errors.append)
        source.start(None)
        self.assertTrue(errors)
        self.assertFalse(source.active)

    def test_old_ocr_never_overwrites_current_frame(self):
        source = VisionSession()
        source.fingerprint = b"old"

        async def late(image):
            source.fingerprint = b"new"
            return "устаревший текст"
        with patch("brain.screen_text", late), patch("brain._request", AsyncMock()) as next_call:
            with self.assertRaises(InterruptedError):
                asyncio.run(_ocr_answer("Что?", [], None, "", "fake", True, None, source))
        self.assertIsNone(source.ocr)
        next_call.assert_not_called()
