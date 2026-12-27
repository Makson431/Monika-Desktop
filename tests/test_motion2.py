import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import unittest
from unittest.mock import Mock
from PySide6.QtWidgets import QApplication
from PySide6.QtGui import QPixmap, QColor, QPainter
from animation import Animator
from movement import State
from gesture import gesture_mesh
from physics import Body, Bounds


class MotionDetails(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_envelope_and_relaxation(self):
        def simulate(hz):
            a = Animator(Mock())
            for _ in range(hz):
                a.step(1/hz, State.TALK, .5, 1)
            self.assertGreater(a.lean, 1.4)
            self.assertAlmostEqual(a.lips, .5)
            for _ in range(hz // 2):
                a.step(1/hz, State.SLEEP)
            self.assertLess(a.lips, .01)
            self.assertGreater(a.sleep, .8)
            return a.sleep
        self.assertAlmostEqual(simulate(30), simulate(120))

    def test_rig_keeps_canvas_edges(self):
        for _, points in gesture_mesh(512, 512, -1, False, (.5, .61, 3)):
            self.assertTrue(all(0 <= n <= 512 for n in points))

    def test_pose_selection_and_visibility_during_sleep(self):
        art = Mock()
        art.rigged = art.clips = {}
        art.activities = {"book": ["book"]}
        pix = QPixmap(100, 150)
        pix.fill(QColor("green"))
        art.select.return_value = pix
        a = Animator(art)
        b = Body(Bounds(0, 0, 1200, 900), 300, 900)
        for state in (State.SIT, State.SLEEP, State.IDLE):
            for i in range(16):
                a.step(.05, state, task="book" if state == State.SIT else "")
                frame = QPixmap(300, 300)
                frame.fill(QColor("transparent"))
                p = QPainter(frame)
                p.translate(150, 150)
                a.paint(p, b, state, i*.05, 0)
                p.end()
                self.assertGreater(frame.toImage().pixelColor(150, 150).alpha(), 150)
                self.assertEqual(a.pose(state, 1), "book" if state == State.SIT else "")

    def test_generated_frame_budget_and_release(self):
        from collections import OrderedDict
        from weakref import ref
        from animation import cached_frame

        class Pack:
            def __init__(self):
                self.frames = OrderedDict()
                self.frame_bytes = 0
                self.cache_budget = 2 * 10 * 10 * 4

            @cached_frame
            def draw(self, number):
                return QPixmap(10, 10)
        pack = Pack()
        frame = pack.draw(1)
        self.assertIs(frame, pack.draw(1))
        pack.draw(2)
        pack.draw(3)
        self.assertLessEqual(pack.frame_bytes, pack.cache_budget)
        self.assertIsNot(frame, pack.draw(1))
        art = ref(pack)
        del pack
        self.assertIsNone(art())
