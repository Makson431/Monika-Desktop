import unittest
from activity import Activity, category
from movement import Movement, State
from physics import Body, Bounds


class Behavior(unittest.TestCase):
    def setUp(self):
        body = Body(Bounds(0, 0, 1400, 900), 300, 900)
        body.support = body.floor
        self.m = Movement(body, seed=3)

    def test_priority_and_no_motion(self):
        m = self.m
        m.context = Activity("ide", 14)
        m.update(.1, 200)
        self.assertEqual((m.state, m.task, m.body.target), (State.SIT, "laptop", 0))
        m.context = Activity("ide", music=True)
        m.update(.1, 210)
        self.assertEqual(m.task, "headphones")
        m.context = Activity("ide", music=True, fullscreen=True)
        m.update(.1, 210)
        self.assertEqual(m.task, "quiet")
        m.social = State.TALK
        m.update(.1, 210)
        self.assertEqual((m.state, m.task), (State.TALK, ""))

    def test_night_and_keyboard_idle(self):
        m = self.m
        m.context = Activity(hour=1)
        m.inactive = 45
        m.update(.1, 100)
        self.assertEqual(m.task, "book")
        m.inactive = 102
        m.update(.1, 100)
        self.assertEqual(m.state, State.SLEEP)
        m.context = Activity(hour=1, idle=0)
        m.update(.1, 100)
        self.assertEqual(m.state, State.IDLE)
        self.assertEqual(category("PyCharm64.exe"), "ide")
        self.assertEqual(category("Spotify"), "music")

    def test_variation_and_cooldowns(self):
        previous = None
        for _ in range(50):
            self.m.body.support = self.m.body.floor
            self.m.clock += 5
            old = self.m.ready.copy()
            self.m._choose()
            self.assertNotEqual(previous, self.m.state)
            self.assertLessEqual(old.get(self.m.state, 0), self.m.clock)
            previous = self.m.state
