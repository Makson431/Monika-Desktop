import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np
from actions import run_command
from brain import InvalidReply, parse_reply
from desktop import exposed_segments
from emotions import Emotion
from listener import convert_samples
from memory import Memory
from movement import Movement, State
from physics import Body, Bounds, Ledge, rotated_size
from settings import Settings
from voice import pack_speech


class StorageAndBrain(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name)
        self.db = Memory(self.path / "history.sqlite3")

    def test_structured_reply(self):
        data = {
            "text": "Привет!",
            "emotion": "happy",
            "pose": "sit",
            "animation": "WAVE",
        }
        self.assertEqual(parse_reply(json.dumps(data)).emotion, Emotion.HAPPY)
        for name, value in (
            ("text", 42),
            ("emotion", "evil"),
            ("pose", "hover"),
            ("animation", []),
            ("command", "calc.exe"),
            ("text", " "),
        ):
            with self.subTest(name=name), self.assertRaises(InvalidReply):
                parse_reply(json.dumps({**data, name: value}))

    def test_bounded_context_keeps_complete_pairs(self):
        self.db.turn("Раз", "Один")
        self.db.turn("Два", "Два")
        self.assertEqual([m["content"] for m in self.db.context(6)], ["Два", "Два"])
        self.assertEqual(self.db.recent()[0][2:], ("Два", "Два"))

    def test_allowlist_uses_literal_user_commands(self):
        with patch("system_apps.subprocess.Popen") as process:
            self.assertIsNone(run_command("/блокнот & echo test", Settings(), self.db))
            self.assertIsNone(run_command('{"action":"calc"}', Settings(), self.db))
            process.assert_not_called()
        run_command("/заметка Подготовить проект", Settings(), self.db)
        self.assertEqual(self.db.notes()[0][1], "Подготовить проект")
        self.assertIn("Сейчас", run_command("Который час?", Settings(), self.db).text)

    def test_settings_persist_and_validate(self):
        Settings(volume=27, wake_enabled=True).save(self.path)
        self.assertEqual(Settings.load(self.path).volume, 27)
        (self.path / "settings.json").write_text(
            '{"size":9999,"device":"bad","mic":true}'
        )
        cfg = Settings.load(self.path)
        self.assertEqual((cfg.size, cfg.device, cfg.wake_enabled), (520, "cpu", False))
        (self.path / "settings.json").write_text("invalid")
        self.assertEqual(Settings.load(self.path), Settings())


class Simulation(unittest.TestCase):
    area = Bounds(-950, -100, 400, 690)
    ledge = Ledge(11, -750, -300, 420, -750)

    def body(self):
        b = Body(self.area, -560, 250)
        b.world(self.area, [self.ledge])
        return b

    def test_fixed_step_matches_at_five_render_rates(self):
        results = []
        for fps in (24, 30, 60, 120, 144):
            b = self.body()
            b.vx, b.vy, b.spin = 83.0, -20.0, 135.0
            for _ in range(fps * 3):
                b.advance(1 / fps)
            results.append((b.x, b.feet, b.angle))
            self.assertEqual(b.support.key, 11)
        for r in results[1:]:
            np.testing.assert_allclose(r, results[0], atol=1e-8)

    def test_rotated_throw_stays_visible(self):
        b = self.body()
        b.release(-1400, -1000)
        for _ in range(700):
            b.advance(1 / 120)
            w, h = rotated_size(b.width, b.height, b.angle)
            self.assertGreaterEqual(b.x - w / 2, b.area.left - 0.001)
            self.assertLessEqual(b.x + w / 2, b.area.right + 0.001)
            self.assertGreaterEqual(b.feet - h, b.area.top - 0.001)
            self.assertLessEqual(b.feet, b.area.bottom + 0.001)

    def test_contact_tracks_window_and_detaches(self):
        b = self.body()
        for _ in range(120):
            b.advance(1 / 120)
        self.assertEqual(b.support, self.ledge)
        before = b.x
        moved = Ledge(11, -705, -255, 390, -705)
        b.world(self.area, [moved])
        self.assertEqual((b.x, b.feet), (before + 45, 390))
        b.world(self.area, [])
        self.assertIsNone(b.support)
        for _ in range(120):
            b.advance(1 / 120)
        self.assertEqual(b.support.key, 0)

    def test_grounded_portrait_uses_current_headroom_and_releases_when_rotated(self):
        b = Body(Bounds(0, 0, 1000, 800), 430, 202)
        b.width, b.height = 150, 200
        ledge = Ledge(12, 220, 670, 210, 220)
        b.world(b.area, [ledge])
        for _ in range(60):
            b.advance(1 / 120)
        self.assertEqual(b.support, ledge)
        b.goal_angle = 45
        for _ in range(120):
            b.advance(1 / 120)
            _, height = rotated_size(b.width, b.height, b.angle)
            self.assertGreaterEqual(b.feet - height, -0.001)
        self.assertEqual(b.support, b.floor)

    def test_window_occlusion_splits_exposed_edge(self):
        self.assertEqual(
            exposed_segments(0, 300, 200, [(60, 100, 110, 260), (200, 90, 250, 240)]),
            [(0, 60), (110, 200), (250, 300)],
        )

    def test_trip_recovery_sleep_and_interaction(self):
        b = self.body()
        b.feet = b.floor.y
        b.support = b.floor
        m = Movement(b, seed=5)
        m.autonomous = False
        m.trip()
        seen = set()
        for _ in range(240):
            m.update(1 / 120, b.x)
            seen.add(m.state)
        self.assertEqual(seen, {State.TRIP, State.GET_UP, State.IDLE})
        self.assertAlmostEqual(b.angle, 0, delta=0.1)
        start = b.x
        for _ in range(300):
            m.update(0.1, b.x)
        self.assertEqual(b.x, start)
        m.autonomous = True
        m.inactive = 151
        m.update(0.01, b.x)
        self.assertEqual(m.state, State.SLEEP)
        m.touch()
        self.assertEqual(m.state, State.IDLE)

    def test_floor_jump_crosses_ledge_up_then_lands(self):
        b = self.body()
        b.feet = b.floor.y
        b.support = b.floor
        self.assertTrue(b.jump(1000, 0))
        for _ in range(220):
            b.advance(1 / 120)
        self.assertEqual(b.support, self.ledge)


class Audio(unittest.TestCase):
    def test_downmix_and_resample(self):
        stereo = np.tile(np.array([8192, 24576], dtype="<i2"), 4800)
        result = convert_samples(stereo.tobytes(), 48000, 2, "<i2")
        self.assertEqual(len(result), 1600)
        np.testing.assert_allclose(result, 0.5)

    def test_lip_envelope_has_silence_and_real_levels(self):
        src = np.concatenate(
            [np.zeros(480), np.full(480, 3000), np.full(480, 7000)]
        ).astype("<i2")
        speech = pack_speech(src, 24000)
        self.assertEqual(speech.wave[:4], b"RIFF")
        self.assertEqual(speech.levels[0], 0)
        self.assertGreater(speech.levels[2], speech.levels[1])
        self.assertAlmostEqual(speech.interval, 0.02)


class NetworkCancellation(unittest.TestCase):
    def test_cancel_interrupts_server_before_first_token(self):
        import threading
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
        from brain import ask

        accepted = threading.Event()
        cancelled = threading.Event()
        release = threading.Event()
        errors = []

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                accepted.set()
                release.wait(3)

            def log_message(self, *args):
                pass

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()

        def call():
            try:
                ask(
                    "Тест",
                    [],
                    lambda: None,
                    cancelled,
                    f"http://127.0.0.1:{server.server_port}",
                )
            except Exception as e:
                errors.append(e)

        task = threading.Thread(target=call, daemon=True)
        try:
            task.start()
            self.assertTrue(accepted.wait(2))
            cancelled.set()
            task.join(1.5)
            self.assertFalse(task.is_alive())
            self.assertIsInstance(errors[0], InterruptedError)
        finally:
            release.set()
            server.shutdown()
            server.server_close()
