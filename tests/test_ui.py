import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from PySide6.QtWidgets import QApplication, QMenu
from brain import ConnectionLost, Reply
from dialogs import Preferences, Journal
from emotions import Emotion
from main import Assistant
from memory import Memory
from movement import State
from settings import Settings, ROOT
from interface import ONLINE, LOST


class NativeInterface(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.app.setStyle("Fusion")
        cls.app.setStyleSheet((ROOT / "styles.qss").read_text("utf-8"))

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.ctl = Assistant(
            self.app,
            Settings(tts=False, motion=False),
            Memory(Path(self.tmp.name) / "db.sqlite"),
        )
        self.addCleanup(self.close)

    def close(self):
        self.ctl.shutdown()
        self.ctl.app.removeEventFilter(self.ctl)
        self.ctl.pet.hide()
        self.ctl.panel.hide()
        self.ctl.panel.deleteLater()
        self.ctl.pet.deleteLater()
        self.ctl.deleteLater()
        self.pump(0.02)

    def pump(self, duration=0.12):
        deadline = time.monotonic() + duration
        while time.monotonic() < deadline:
            self.app.processEvents()
            time.sleep(0.002)

    def until(self, condition):
        deadline = time.monotonic() + 3
        while not condition() and time.monotonic() < deadline:
            self.pump(0.02)
        self.assertTrue(condition())

    def test_assets_and_every_pose(self):
        art = self.ctl.art
        self.assertEqual(art.missing + art.issues, [])
        self.assertEqual(len(art.gif), 4)
        for emotion in Emotion:
            self.ctl.pet.anim.emotion(emotion)
            for state in State:
                for closed in (True, False):
                    pic = art.select(emotion, state, 0.32, 0.61, closed)
                    self.assertFalse(pic.isNull(), (emotion, state))
                    self.assertTrue(pic.hasAlphaChannel())
        for state in State:
            self.ctl.pet.moves.state = state
            self.assertFalse(self.ctl.pet.grab().isNull())
        for e in Emotion:
            frame = art.select(e, State.TALK, 0.25, 0, False).toImage()
            loud = art.select(e, State.TALK, 0.25, 0.8, False).toImage()
            self.assertNotEqual(frame, loud, e)
        self.assertNotEqual(
            art.select(Emotion.CALM, State.IDLE, 0, 0, True).toImage(),
            art.select(Emotion.CALM, State.IDLE, 0, 0, False).toImage(),
        )

    def test_command_history_and_copy(self):
        self.ctl.panel.entry.setText("Запомни Разобрать физику")
        self.ctl.panel.send_button.click()
        self.until(lambda: bool(self.ctl.panel.full))
        self.ctl.panel.copy.click()
        self.assertEqual(self.app.clipboard().text(), self.ctl.panel.full)
        self.assertEqual(self.ctl.memory.notes()[0][1], "Разобрать физику")
        self.assertEqual(self.ctl.state, ONLINE)
        self.assertFalse(self.ctl.pet.geometry().intersects(self.ctl.panel.geometry()))
        journal = Journal(self.ctl.memory, self.ctl.panel)
        self.assertIn("Разобрать физику", journal.text.toPlainText())
        journal.deleteLater()

    def test_countdown_survives_a_new_message(self):
        with patch.object(self.ctl.tray, "showMessage") as notify, patch.object(self.app, "beep"):
            self.ctl.send("Поставь таймер на 1 секунду")
            self.until(lambda: "Поставила таймер" in self.ctl.panel.full)
            self.ctl.send("Который час?")
            self.until(lambda: "Сейчас" in self.ctl.panel.full)
            self.until(lambda: notify.called)
            notify.assert_called_once_with("Моника · Таймер", "Время вышло!")

    def test_real_widget_recovers_from_connection_failure(self):
        with patch("main.ask", side_effect=ConnectionLost("Нет связи с Ollama")):
            self.ctl.send("Привет")
            self.until(lambda: self.ctl.state == LOST)
        self.assertEqual(self.ctl.panel.entry.text(), "Привет")
        with patch("main.ask", return_value=Reply("Привет!", Emotion.HAPPY)):
            self.ctl.panel.send_button.click()
            self.until(lambda: self.ctl.panel.full == "Привет!")
        self.assertEqual(self.ctl.state, ONLINE)
        self.assertEqual(self.ctl.pet.anim.mood, Emotion.HAPPY)

    def test_code_command_creates_file_and_opens_pycharm_from_chat(self):
        from file_editor import CreatedCode
        from project_packages import ProjectEnvironment

        path = Path(self.tmp.name) / "calculator.py"

        def create(task, cancel, generating):
            self.assertFalse(cancel.is_set())
            generating()
            content = "def add(a, b):\n    return a + b\n"
            path.write_text(content, encoding="utf-8")
            return CreatedCode(path, content)

        self.ctl.set_watching(True)
        with patch("actions.create_python_file", side_effect=create), patch(
            "actions.open_pycharm"
        ) as open_ide, patch("actions.prepare_project", return_value=ProjectEnvironment(
            path.parent, path.parent / ".venv" / "Scripts" / "python.exe"
        )), patch("main.ask", side_effect=AssertionError("Это локальная команда")), patch.object(
            self.ctl, "screen_image", side_effect=AssertionError("Снимок не нужен для создания кода")
        ):
            self.ctl.panel.entry.setText("Напиши код для калькулятора")
            self.ctl.panel.send_button.click()
            self.until(lambda: str(path) in self.ctl.panel.full)
        self.assertEqual(self.ctl.state, ONLINE)
        self.assertTrue(path.is_file())
        open_ide.assert_called_once_with(path)
        self.assertIn(str(path), self.ctl.memory.recent()[0][3])

    @patch("system_apps.open_editor")
    def test_file_command_writes_from_chat_without_screen_capture_or_confirmation(self, editor):
        path = Path(self.tmp.name) / "Папка" / "текст.txt"
        self.ctl.set_watching(True)
        with patch.object(self.ctl, "screen_image", side_effect=AssertionError("Снимок не нужен")), patch(
            "file_editor.review", side_effect=AssertionError("Подтверждение не требуется")
        ):
            self.ctl.send(f'Запиши в файл "{path}": Новый текст')
            self.until(lambda: str(path) in self.ctl.panel.full)
        self.assertEqual(path.read_text("utf-8"), "Новый текст")
        editor.assert_called_once_with(path.resolve())
        self.assertEqual(self.ctl.state, ONLINE)

    def test_package_command_reports_progress_without_capturing_screen(self):
        from project_packages import ProjectEnvironment

        root = Path(self.tmp.name)

        def setup(target, cancel, progress, confirm):
            self.assertTrue(callable(confirm))
            self.assertEqual(target, root)
            self.assertFalse(cancel.is_set())
            progress("Устанавливаю pygame…")
            return ProjectEnvironment(root, root / ".venv" / "Scripts" / "python.exe", ("pygame",))

        self.ctl.set_watching(True)
        with patch("actions.prepare_project", side_effect=setup), patch.object(
            self.ctl, "screen_image", side_effect=AssertionError("Снимок не нужен")
        ):
            self.ctl.send(f'Установи зависимости для проекта "{root}"')
            self.until(lambda: "Пакеты готовы: pygame" in self.ctl.panel.full)
        self.assertEqual(self.ctl.state, ONLINE)
        self.assertFalse(self.ctl.panel.notice.isVisible())

    def test_package_dialog_decline_and_cancel_do_not_start_uv(self):
        ctl = self.ctl
        root = Path(self.tmp.name)
        command = f'Установи пакеты requests pillow в "{root}"'
        with patch("project_packages.find_uv") as uv:
            ctl.send(command)
            self.until(lambda: ctl.package_dialog is not None)
            summary = ctl.package_dialog.summary.toPlainText()
            self.assertIn(str(root.resolve() / ".venv"), summary)
            self.assertIn("pillow, requests", summary)
            ctl.package_dialog.reject()
            self.until(lambda: "Установка отменена" in ctl.panel.full)
            self.assertFalse(ctl.busy)
            ctl.send(command)
            self.until(lambda: ctl.package_dialog is not None)
            ctl.send("Который час?")
            self.until(lambda: "Сейчас" in ctl.panel.full)
            self.assertIsNone(ctl.package_dialog)
            uv.assert_not_called()
        self.assertFalse((root / ".venv").exists())

    def test_package_install_starts_only_after_accept(self):
        root = Path(self.tmp.name).resolve()
        python = root / ".venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
        python.parent.mkdir(parents=True)
        python.touch()
        with patch("project_packages._run") as run, patch("project_packages.DATA", root):
            self.ctl.send(f'Установи пакет colorama в "{root}"')
            self.until(lambda: self.ctl.package_dialog is not None)
            run.assert_not_called()
            self.ctl.package_dialog.accept()
            self.until(lambda: not self.ctl.busy)
            run.assert_called_once()
            self.assertEqual(run.call_args.args[0][-1], "colorama")
            self.assertIn("Пакеты готовы: colorama", self.ctl.panel.full)

    def test_reviewed_python_edits_offer_dependencies_and_speak_locally(self):
        ctl = self.ctl
        ctl.cfg.tts = True
        path = Path(self.tmp.name) / "main.py"
        path.write_text("print(1)", encoding="utf-8")
        with patch("main.QFileDialog.getOpenFileName", return_value=(str(path), "")), patch(
            "main.QInputDialog.getMultiLineText", return_value=("примени Pillow", True)
        ), patch("main.generate_file", return_value="from PIL import Image\n"), patch(
            "main.review", return_value=True
        ), patch("actions.open_pycharm") as ide, patch("main.synthesize") as speak, patch.object(
            ctl.player, "play", side_effect=lambda *args: ctl._spoken()
        ):
            speak.return_value.notice = ""
            ctl.edit_in_ide()
            self.until(lambda: ctl.package_dialog is not None)
            self.assertIn("pillow", ctl.package_dialog.summary.toPlainText())
            ctl.package_dialog.reject()
            self.until(lambda: not ctl.busy)
            self.assertIn("Сохранила изменения", ctl.panel.full)
            self.assertIn("Установка отменена", ctl.panel.full)
            self.assertEqual(path.read_text("utf-8"), "from PIL import Image\n")
            ide.assert_called_once()
            self.assertTrue(speak.call_args.kwargs["local_only"])

    def test_screen_replies_spoken_locally_only(self):
        ctl = self.ctl
        ctl.cfg.tts = True
        with patch.object(ctl, "screen_image", return_value="fake"), patch(
            "main.ask", return_value=Reply("Привет")
        ), patch("main.synthesize") as speak, patch.object(ctl.player, "play") as play:
            speak.return_value.notice = "Локальный голос"
            ctl.set_watching(True)
            ctl.observe(time.monotonic())
            self.until(lambda: play.called)
            self.assertTrue(speak.call_args.kwargs["local_only"])
            self.assertEqual(ctl.panel.notice.text(), "Локальный голос")
            self.assertFalse(ctl.memory.recent())

    def test_conversational_followup_fills_only_missing_path(self):
        ctl = self.ctl
        root = Path(self.tmp.name).resolve()
        ctl.set_watching(True)
        with patch.object(ctl, "screen_image", side_effect=AssertionError("Без снимка")), patch(
            "main.ask", side_effect=AssertionError("Проект выбран в диалоге")
        ), patch("conversation.classify", side_effect=AssertionError("Уточнение локальное")):
            ctl.send("Поставь, пожалуйста, Pillow в мой проект")
            self.until(lambda: ctl.pending is not None)
            self.assertIn("папку проекта", ctl.panel.full)
            ctl.send(str(root))
            self.until(lambda: ctl.package_dialog is not None)
            self.assertIn("Pillow", ctl.package_dialog.summary.toPlainText())
            ctl.package_dialog.reject()
            self.until(lambda: not ctl.busy)
            self.assertFalse(ctl.pending)
            self.assertIn("отменена", ctl.panel.full)

    def test_expired_and_superseded_confirmations_are_not_applied(self):
        ctl = self.ctl
        path = Path(self.tmp.name) / "data.txt"
        path.write_text("data", encoding="utf-8")
        with patch("conversation.classify", return_value=None), patch("main.ask", return_value=Reply("Хорошо.")):
            for expire in (True, False):
                ctl.send(f'Удали файл "{path}"')
                self.until(lambda: ctl.pending is not None and not ctl.busy)
                if expire:
                    ctl.context_until = 0
                else:
                    ctl.send("Сколько сейчас времени?")
                    self.until(lambda: "Сейчас" in ctl.panel.full)
                ctl.send("да")
                self.until(lambda: not ctl.busy)
                self.assertTrue(path.exists())

    def test_semantic_action_from_whisper_uses_same_dispatch_without_capture(self):
        from intents import Intent

        ctl = self.ctl
        ctl.set_watching(True)
        with patch("conversation.classify", return_value=Intent("calc")) as classify, patch(
            "actions.open_calculator"
        ) as calculator, patch.object(ctl, "screen_image") as capture:
            ctl._event(ctl.generation, "whisper", ("Моника, пора посчитать расходы.", time.monotonic(), 1.5))
            self.until(lambda: "Открыла калькулятор" in ctl.panel.full)
            calculator.assert_called_once()
            capture.assert_not_called()
            classify.assert_called_once()

    def test_voice_followup_needs_permission_and_cannot_approve_file_changes(self):
        from intents import Intent, Pending
        from interface import LISTEN

        ctl = self.ctl
        ctl.voice_turn = True
        ctl.pending = Pending(Intent("packages", "pillow"), "path")
        ctl._spoken()
        self.assertFalse(ctl.wake_deadline)
        ctl.cfg.wake_enabled = True
        ctl.pending = Pending(Intent("delete", path="file"), "confirm")
        ctl._spoken()
        self.assertFalse(ctl.wake_deadline)
        ctl.pending = Pending(Intent("note"), "subject")
        ctl._spoken()
        self.assertEqual(ctl.state, LISTEN)
        self.assertGreater(ctl.wake_deadline, time.monotonic())
        ctl.cfg.wake_enabled = False

    def test_talk_preview_reaches_player_even_when_tts_disabled(self):
        ctl = self.ctl
        with patch("main.synthesize") as synth, patch.object(ctl.player, "play") as play:
            synth.return_value.notice = ""
            ctl.demonstrate(State.TALK)
            self.until(lambda: play.called)
            ctl.player.finished.emit()
            self.assertFalse(ctl.busy)

    def test_failed_middle_phrase_keeps_playback_and_queue(self):
        ctl = self.ctl
        ctl.cfg.tts = True
        with patch("main.synthesize") as synth, patch.object(ctl.player, "play") as play:
            speech = synth.return_value
            speech.notice = ""
            synth.side_effect = [speech, RuntimeError("error"), speech]
            ctl._read_answer(ctl.generation, "Раз. Два! Три.")
            self.until(lambda: ctl.voice_ready is not None)
            self.assertTrue(ctl.voice_playing)
            self.assertEqual(play.call_count, 1)
            ctl.player.finished.emit()
            self.assertEqual(play.call_count, 2)
            ctl.player.finished.emit()
            self.assertFalse(ctl.busy)

    def test_speech_prefetch_is_bounded_and_cancelled(self):
        ctl = self.ctl
        ctl.cfg.tts = True
        ctl.private_reply = True
        with patch("main.synthesize") as synth, patch.object(ctl.player, "play") as play:
            synth.return_value.notice = ""
            ctl._read_answer(ctl.generation, "Раз. Два! Три. Четыре.")
            self.until(lambda: ctl.voice_ready is not None)
            self.assertEqual(play.call_count, 1)
            self.assertEqual([c.args[0] for c in synth.call_args_list], ["Раз.", "Два!"])
            ctl.player.finished.emit()
            self.until(lambda: ctl.voice_ready is not None)
            self.assertEqual(play.call_count, 2)
            self.assertEqual(synth.call_count, 3)
            self.assertTrue(all(c.kwargs["local_only"] for c in synth.call_args_list))
            old = ctl.generation
            ctl.interrupt()
            ctl._event(old, "voice", synth.return_value)
            self.assertFalse(ctl.voice_parts)
            self.assertIsNone(ctl.voice_ready)
            self.assertEqual(play.call_count, 2)

    def test_draft_is_replaced_and_never_saved_or_spoken(self):
        ctl = self.ctl
        with patch("main.synthesize") as speak:
            ctl._event(ctl.generation, "draft", "Первый")
            ctl._event(ctl.generation, "draft", "Первый ответ")
            self.assertEqual(ctl.panel.reply.toPlainText(), "Первый ответ")
            self.assertFalse(ctl.memory.recent())
            speak.assert_not_called()
            ctl._event(ctl.generation, "brain", Reply("Готово"))
            self.assertEqual(ctl.panel.reply.toPlainText(), "Готово")
            self.assertEqual(len(ctl.memory.recent()), 1)
            ctl._event(ctl.generation, "draft", "Новый")
            ctl.interrupt()
            self.assertFalse(ctl.panel.full)

    def test_old_worker_cannot_overwrite_new_turn(self):
        started, release = threading.Event(), threading.Event()

        def wait(*args, **kwargs):
            started.set()
            release.wait(2)
            return Reply("Устаревший ответ")

        with patch("conversation.classify", return_value=None), patch("main.ask", side_effect=wait):
            self.ctl.send("Запрос")
            self.until(started.is_set)
            self.ctl.send("Который час?")
            release.set()
            self.until(lambda: self.ctl.panel.full.startswith("Сейчас"))
        self.assertEqual(len(self.ctl.memory.recent()), 1)

    def test_vscode_visible_review_interruption_and_acceptance(self):
        from project_packages import ProjectEnvironment
        from PySide6.QtWidgets import QPlainTextEdit

        ctl = self.ctl
        ctl.cfg.code_directory = self.tmp.name
        path = Path(self.tmp.name) / "app.py"
        with patch("file_editor._generate_python", return_value=("app.py", "print(42)", ())), patch(
            "actions.open_vscode"
        ) as launch, patch("actions.prepare_project", return_value=ProjectEnvironment(path.parent, None)):
            ctl.send("Напиши в VS Code код для расчёта")
            self.until(lambda: ctl.review_dialog is not None)
            self.assertEqual(ctl.review_dialog.findChild(QPlainTextEdit).toPlainText(), "print(42)")
            self.assertFalse(path.exists())
            ctl.interrupt()
            self.assertIsNone(ctl.review_dialog)
            self.assertFalse(path.exists())
            launch.assert_not_called()
            ctl.send("Напиши программу расчёта в VS Code")
            self.until(lambda: ctl.review_dialog is not None)
            ctl.review_dialog.accept()
            self.until(lambda: not ctl.busy)
            self.assertEqual(path.read_text("utf-8"), "print(42)")
            self.assertEqual(ctl.resource_editor, "vscode")
            launch.assert_called_once_with(path)

    def test_hold_to_speak_works_without_wake_and_preserves_a_draft(self):
        from PySide6.QtTest import QTest
        from PySide6.QtCore import Qt
        from interface import LISTEN
        import numpy as np

        ctl = self.ctl
        panel = ctl.panel
        self.enterContext(patch.object(ctl, "microphone_allowed", return_value=True))
        with patch.object(ctl.recorder, "start") as start, patch.object(
            ctl.recorder, "stop", return_value=np.ones(10000)
        ), patch.object(ctl.whisper, "manual", return_value=("Который час", "")) as recognize:
            ctl.listen(time.monotonic())
            start.assert_not_called()
            QTest.mousePress(panel.mic, Qt.MouseButton.LeftButton)
            start.assert_called_once_with(True, "", streaming=False)
            self.assertEqual(ctl.state, LISTEN)
            self.assertTrue(ctl.holding)
            QTest.mouseRelease(panel.mic, Qt.MouseButton.LeftButton)
            self.until(lambda: "Сейчас" in panel.full)
            self.assertFalse(ctl.cfg.wake_enabled)
            self.assertFalse(ctl.holding)
            panel.entry.setText("Черновик")
            QTest.keyPress(panel.entry, Qt.Key.Key_Space, Qt.KeyboardModifier.ControlModifier)
            QTest.keyRelease(panel.entry, Qt.Key.Key_Space, Qt.KeyboardModifier.ControlModifier)
            self.until(lambda: panel.entry.text() == "Черновик Который час")
            self.assertEqual(len(ctl.memory.recent()), 1)
            QTest.mousePress(panel.mic, Qt.MouseButton.LeftButton)
            QTest.keyClick(panel.entry, Qt.Key.Key_Escape)
            QTest.mouseRelease(panel.mic, Qt.MouseButton.LeftButton)
            self.assertEqual(recognize.call_count, 2)
            self.assertFalse(ctl.busy)
            self.assertIsNone(panel.hold_source)

    def test_muted_microphone_blocks_manual_and_background_recording(self):
        ctl = self.ctl
        ctl.cfg.microphone_muted = ctl.cfg.wake_enabled = True
        with patch.object(ctl.recorder, "start") as start:
            ctl.begin_hold()
            ctl.listen(time.monotonic())
            start.assert_not_called()

    def test_timers_chat_management_and_noninterrupting_alert(self):
        ctl = self.ctl
        ctl.send("Напомни через минуту проверить сборку")
        self.until(lambda: bool(ctl.alarms.items))
        self.assertIn("проверить сборку", ctl.panel.full)
        self.assertTrue(ctl.alarm_tick.isActive())
        dialog = Journal(ctl.memory, ctl.panel, ctl.alarms, ctl.alarm_action, 2)
        self.addCleanup(dialog.deleteLater)
        page = dialog.timers
        page.pause.click()
        self.assertIsNone(ctl.alarms.next_due)
        self.assertFalse(ctl.alarm_tick.isActive())
        page.extend.click()
        self.assertGreater(ctl.alarms.items[0].paused, 350)
        page.pause.click()
        previous = ctl.panel.full
        ctl.busy = True
        with patch("time.time", return_value=ctl.alarms.next_due + 1), patch.object(
            ctl.tray, "showMessage"
        ) as balloon, patch.object(ctl, "_read_answer") as speak, patch.object(ctl.app, "beep"):
            ctl.check_alarms()
            balloon.assert_called_once()
            speak.assert_not_called()
        self.assertTrue(ctl.busy)
        self.assertFalse(ctl.alarms.items)
        self.assertEqual(ctl.panel.full, previous)

    def test_temporary_chat_uses_only_session_context_and_no_database(self):
        from dataclasses import replace
        ctl = self.ctl
        ctl.memory.turn("Прошлый диалог", "Из истории")
        with patch.object(Settings, "save"), patch("main.respond", return_value=None), patch(
            "main.ask", return_value=Reply("Тестовый ответ")
        ) as ask:
            ctl.apply_settings(replace(ctl.cfg, temporary=True))
            ctl.send("Первый вопрос")
            self.until(lambda: len(ctl.temporary_turns) == 1)
            self.assertEqual(ask.call_args.args[1], [])
            ctl.send("Продолжи")
            self.until(lambda: len(ctl.temporary_turns) == 2)
            self.assertEqual(ask.call_args.args[1][0]["content"], "Первый вопрос")
            self.assertEqual(len(ctl.memory.recent()), 1)
            ctl.apply_settings(replace(ctl.cfg, temporary=False))
            self.assertFalse(ctl.temporary_turns)
            self.assertFalse(ctl.panel.full)

    def test_confirmation_buttons_expire_and_code_copy_preserves_whitespace(self):
        ctl = self.ctl
        target = Path(self.tmp.name) / "existing.txt"
        target.write_text("before", encoding="utf-8")
        ctl.send(f'Запиши в файл "{target}": after')
        self.until(lambda: ctl.pending is not None)
        self.assertTrue(ctl.panel.approve.isVisible())
        ctl.context_until = 0
        ctl.panel.approve.click()
        self.assertEqual(target.read_text("utf-8"), "before")
        ctl.send(f'Запиши в файл "{target}": after')
        self.until(lambda: ctl.pending is not None)
        ctl.panel.approve.click()
        self.until(lambda: not ctl.busy)
        self.assertEqual(target.read_text("utf-8"), "after")
        ctl.panel.show_answer("Пример\n~~~python\nif True:\n    print(1)\n~~~")
        ctl.panel.copy_code.click()
        self.assertEqual(ctl.app.clipboard().text(), "if True:\n    print(1)\n")

    def test_permission_gate_settings_and_menu(self):
        with self.assertRaises(PermissionError):
            self.ctl.recorder.start(False)
        self.assertIsNone(self.ctl.recorder.source)
        dialog = Preferences(self.ctl.cfg, self.ctl.panel, 1)
        dialog.widgets["volume"].setValue(32)
        self.assertEqual(dialog.result_settings().volume, 32)
        dialog.deleteLater()
        menu = QMenu()
        self.ctl.fill_menu(menu)
        self.assertEqual(
            len(
                next(
                    a.menu() for a in menu.actions() if a.text() == "Проверить эмоции"
                ).actions()
            ),
            11,
        )
        self.assertEqual(
            len(
                next(
                    a.menu() for a in menu.actions() if a.text() == "Проверить анимации"
                ).actions()
            ),
            13,
        )
        menu.deleteLater()

    def test_panel_fits_small_and_negative_origin_displays(self):
        from PySide6.QtCore import QRect
        from unittest.mock import Mock

        for screen_rect, actor in (
            (QRect(-1280, 0, 1280, 720), QRect(-1230, 340, 280, 280)),
            (QRect(0, 0, 800, 600), QRect(268, 165, 265, 265)),
            (QRect(0, 0, 620, 620), QRect(175, 330, 270, 270)),
            (QRect(0, 0, 640, 480), QRect(12, 115, 285, 285)),
        ):
            monitor = Mock()
            monitor.availableGeometry.return_value = screen_rect
            self.ctl.panel.follow(actor, monitor)
            self.assertTrue(screen_rect.contains(self.ctl.panel.geometry()))
            self.assertFalse(actor.intersects(self.ctl.panel.geometry()))

    def test_panel_anchor_and_long_draft(self):
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        panel = self.ctl.panel
        initial = panel.geometry()
        self.ctl.pet.body.x += 100
        self.ctl.tick()
        self.assertEqual(panel.geometry(), initial)
        panel.entry.setText("строка " * 150)
        self.assertGreater(panel.height(), initial.height())
        panel.entry.clear()
        self.assertEqual(panel.geometry(), initial)
        QTest.keyClicks(panel.entry, "/")
        self.assertEqual(panel.entry.text(), "/")
        QTest.keyClick(panel.entry, Qt.Key.Key_Return, Qt.KeyboardModifier.ShiftModifier)
        self.assertIn("\n", panel.entry.text())

    def test_reconnect_only_selected_microphone(self):
        from unittest.mock import Mock
        ctl = self.ctl
        device = Mock()
        device.id.return_value = b"headset"
        ctl.cfg.microphone_id = b"camera".hex()
        ctl.cfg.wake_enabled = True
        ctl.mic_fault = True
        with patch.object(ctl.recorder, "devices") as devices:
            devices.audioInputs.return_value = [device]
            ctl._inputs_changed()
            self.assertTrue(ctl.mic_fault)
            device.id.return_value = b"camera"
            ctl._inputs_changed()
            self.assertFalse(ctl.mic_fault)
        ctl.cfg.wake_enabled = False

    def test_vosk_wake_survives_whisper_omitting_name(self):
        ctl = self.ctl
        ctl.cfg.wake_enabled = True
        stream = ctl.recorder.stream = object()
        with patch.object(ctl.recorder, "start"), patch.object(ctl, "send") as send, patch.object(
            ctl.whisper, "decode", return_value=("Открой YouTube", "")
        ):
            now = time.monotonic()
            ctl.stream_event(stream, "partial", None, now)
            ctl.stream_event(stream, "clip", (bytes(16000), "моника открой ютуб", True), now)
            self.until(lambda: send.called)
            send.assert_called_once_with("Открой YouTube", voice=True)
            send.reset_mock()
            ctl.stream_event(stream, "clip", (bytes(16000), "открой ютуб", True), now)
            self.until(lambda: not ctl.decoding)
            send.assert_not_called()
        ctl.cfg.wake_enabled = False

    def test_name_then_quiet_request_keeps_listening_after_empty_result(self):
        ctl = self.ctl
        now = time.monotonic()
        stream = ctl.recorder.stream = object()
        with patch.object(ctl, "send") as send:
            ctl.stream_event(stream, "name", None, now)
            ctl._event(ctl.generation, "whisper", ("", now + 1, 0.6))
            self.assertIn("Повтори", ctl.panel.notice.text())
            ctl._event(ctl.generation, "whisper", ("Который час?", now + 2, 1.0))
            send.assert_called_once_with("Который час?", voice=True)

    def test_wake_requires_name_and_handles_pause(self):
        ctl = self.ctl
        with patch.object(ctl, "send") as send:
            def heard(words):
                ctl._event(ctl.generation, "whisper", (words, time.monotonic(), 1.0))
            heard("Который час?")
            heard("Мониками")
            send.assert_not_called()
            heard("Моника, который час?")
            send.assert_called_once_with("который час?", voice=True)
            send.reset_mock()
            heard("Моника!")
            heard("Расскажи о музыке")
            send.assert_called_once_with("Расскажи о музыке", voice=True)

    def test_modules_and_scoped_capture_consent(self):
        ctl = self.ctl
        menu = QMenu()
        ctl.fill_menu(menu)
        games = next(a.menu() for a in menu.actions() if a.text() == "Игры")
        self.assertEqual(len(games.actions()), 6)
        with patch.object(ctl, "screen_image", return_value="frame") as grab, patch(
            "main.ask", return_value=Reply("Только локальный кадр")
        ) as ask:
            ctl.set_watching(True, "region", ("mock", None))
            ctl.observe(time.monotonic() + 100)
            grab.assert_not_called()
            ctl.send("Какая ошибка на экране?")
            self.until(lambda: "кадр" in ctl.panel.full and not ctl.busy)
            self.assertEqual(ask.call_count, 1)
            self.assertEqual(ask.call_args.args[1], [])
            self.assertFalse(ctl.memory.recent())
            source = ctl.vision_source
            ctl.panel.capture_stop.click()
            self.assertFalse(ctl.panel.watching)
            self.assertTrue(source.closed)
            self.assertIsNone(source.reply)
            dialog = Preferences(ctl.cfg, ctl.panel, 4)
            for key in ("vision", "games", "objects", "developer", "smart_memory", "contextual", "expressive"):
                dialog.widgets[key].setChecked(False)
            with patch.object(Settings, "save"):
                ctl.apply_settings(dialog.result_settings())
            ctl.set_watching(True)
            self.assertFalse(ctl.panel.watching)
            ctl.fill_menu(menu)
            self.assertFalse(set(a.text() for a in menu.actions()) &
                             {"Игры", "Память Моники…", "Предметы", "Анализ экрана"})
            dialog.deleteLater()
        menu.deleteLater()

    def test_memory_editor_updates_and_deletes_selected_task(self):
        from memory_view import MemoryEditor
        w = MemoryEditor(self.ctl.panel, self.ctl.memory)
        self.addCleanup(w.deleteLater)
        self.until(lambda: not w.jobs.active)
        w.kind.setCurrentIndex(w.kind.findData("task"))
        w.title.setText("Проверить сборку")
        w.project.setText("Атлас")
        w.save.click()
        self.until(lambda: len(w.rows) == 1 and not w.jobs.active)
        w.list.setCurrentRow(0)
        self.assertEqual(w.title.text(), "Проверить сборку")
        w.completed.setChecked(True)
        w.save.click()
        self.until(lambda: not w.jobs.active)
        self.assertTrue(self.ctl.memory.records()[0].done)
        w.list.setCurrentRow(0)
        w.delete.click()
        self.assertTrue(self.ctl.memory.records())
        w.delete.click()
        self.until(lambda: not w.jobs.active)
        self.assertFalse(self.ctl.memory.records())
        w.reject()

    def test_watch_is_optional_and_discards_cancelled_frame(self):
        ctl = self.ctl
        with patch.object(ctl, "screen_image", return_value="fake") as capture, patch(
            "main.ask", return_value=Reply("В цикле пропущено двоеточие.")
        ):
            ctl.observe(time.monotonic())
            capture.assert_not_called()
            ctl.set_watching(True)
            ctl.observe(time.monotonic())
            self.until(lambda: "двоеточие" in ctl.panel.full)
            capture.assert_called_once()
            self.assertFalse(ctl.memory.recent())
            ctl._panel_hidden()
            self.assertFalse(ctl.panel.watching)

    def test_capture_accepts_success_from_current_qt_audio_enum(self):
        from enum import Enum
        from PySide6.QtCore import QByteArray

        # Qt 6.10 вернул другой тип enum с тем же численным NoError.
        success = Enum("NativeError", {"OK": 0}).OK
        with (
            patch("listener.QMediaDevices") as devices,
            patch("listener.QAudioSource") as make,
        ):
            mic = devices.defaultAudioInput.return_value
            mic.isNull.return_value = False
            mic.isFormatSupported.return_value = True
            source = make.return_value
            source.error.return_value = success
            io = source.start.return_value
            io.readAll.return_value = QByteArray(b"\x00\x08" * 1600)
            self.ctl.recorder.start(True)
            samples = self.ctl.recorder.stop()
            self.assertEqual(len(samples), 1600)
            self.assertGreater(samples.max(), 0.01)
            source.stop.assert_called_once()

    def test_local_gif_only_pack_keeps_its_own_frames(self):
        from animation import Artwork
        import shutil

        directory = Path(self.tmp.name) / "sprites"
        directory.mkdir()
        shutil.copyfile(ROOT / "assets" / "talk.gif", directory / "talk.gif")
        art = Artwork(directory)
        self.assertEqual(art.talk, [])
        self.assertEqual(len(art.gif), 4)
        self.assertFalse(
            art.select(Emotion.CALM, State.TALK, 0.24, 0.8, False).isNull()
        )
