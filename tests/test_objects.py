import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock

from PySide6.QtCore import QPoint, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QWidget
from movement import Movement, State
from objects import Objects, ITEMS
from physics import Body, Bounds
from settings import Settings


class ObjectsTest(unittest.TestCase):
    def setUp(self):
        self.app = QApplication.instance() or QApplication([])
        self.pet = QWidget()
        self.pet.cfg = Settings()
        self.pet.set_mood = Mock()
        self.pet.screen_ref = self.app.primaryScreen()
        body = Body(Bounds(0, 0, 800, 600), 400, 600)
        body.support = body.floor
        self.pet.moves = Movement(body)
        self.pet.setGeometry(300, 240, 230, 250)
        self.pet.show()
        self.addCleanup(self.pet.deleteLater)
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "db"
        self.objects = Objects(self.pet, self.path, self.fail)

    def test_interact_return_and_persistence(self):
        for key in ITEMS:
            self.objects.toggle(key, True)
            item = self.objects.items[key]
            self.assertFalse(item.grab().isNull())
            QTest.mouseClick(item, Qt.MouseButton.LeftButton)
            self.pet.moves.update(.02, 400)
            self.assertEqual(self.pet.moves.task, key)
            self.objects.tick(.6, 10000000)
            self.assertNotEqual(item.pos(), item.home)
            self.assertEqual(self.pet.moves.state, State.SLEEP if key == "pillow" else State.SIT)
            self.pet.moves.use_until = 0
            self.pet.moves.update(.02, 400)
            self.objects.tick(.6, 10000000)
            self.assertEqual(item.pos(), item.home)
        item = self.objects.items["cup"]
        old = item.pos()
        QTest.mousePress(item, Qt.MouseButton.LeftButton, pos=QPoint(15, 45))
        QTest.mouseMove(item, QPoint(55, 10))
        QTest.mouseRelease(item, Qt.MouseButton.LeftButton, pos=QPoint(55, 10))
        self.assertNotEqual(old, item.home)
        self.objects.toggle("book", False)
        restored = Objects(self.pet, self.path, self.fail)
        self.assertNotIn("book", restored.items)
        self.assertEqual(restored.items["cup"].home, item.home)
        self.pet.cfg.objects = False
        restored.sync()
        self.assertTrue(all(not w.isVisible() for w in restored.items.values()))
