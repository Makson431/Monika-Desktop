import base64
import os
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from PySide6.QtCore import QRect
from PySide6.QtGui import QColor, QImage
from filesystem import parse_file_command, run_file_command
from screen_capture import capture_screens


class DesktopCapture(unittest.TestCase):
    def test_monitors_on_both_sides_at_different_scales(self):
        screens = []
        for x, color, scale in ((-100, "red", 1), (0, "blue", 2)):
            screen = Mock()
            screen.geometry.return_value = QRect(x, 0, 100, 80)
            screen.devicePixelRatio.return_value = scale
            image = QImage(100 * scale, 80 * scale, QImage.Format.Format_RGB32)
            image.fill(QColor(color))
            screen.grabWindow.return_value.toImage.return_value = image
            screens.append(screen)
        frame = QImage.fromData(base64.b64decode(capture_screens(screens)))
        self.assertEqual((frame.width(), frame.height()), (400, 160))
        self.assertGreater(frame.pixelColor(40, 60).red(), 245)
        self.assertGreater(frame.pixelColor(300, 60).blue(), 245)


@unittest.skipUnless(sys.platform.startswith("linux"), "Linux filesystem semantics")
class LinuxFiles(unittest.TestCase):
    def test_uri_case_and_special_files(self):
        def command(text):
            return run_file_command(parse_file_command(text), threading.Event()).text
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            path = directory / ".Тест с пробелом.txt"
            with patch("system_apps.open_editor") as editor:
                command(f'Создай файл "{path.as_uri()}": Привет')
                editor.assert_called_once_with(path.resolve())
            self.assertIn("Привет", command(f"Прочитай файл {path.as_uri()}"))
            (directory / path.name.upper()).touch()
            listed = command(f'Найди файл "*.txt" в "{tmp}"')
            self.assertIn(path.name, listed)
            self.assertIn(path.name.upper(), listed)
            self.assertEqual(path.read_text("utf8"), "Привет")
            fifo = directory / "fifo"
            os.mkfifo(fifo)
            with self.assertRaises(ValueError):
                command(f'Прочитай файл "{fifo}"')
