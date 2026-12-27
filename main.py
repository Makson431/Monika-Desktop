from collections import deque
import queue
import sqlite3
import sys
import threading
import time
from dataclasses import replace

from PySide6.QtCore import QMicrophonePermission, QObject, Qt, QTimer
from screen_capture import (VisionSession, capture_region, capture_screens, capture_wayland,
                            capture_x11_window, uses_portal)
from PySide6.QtWidgets import QApplication, QDialog, QFileDialog, QInputDialog, QMenu, QSystemTrayIcon

from ide import EDITORS
from file_editor import CodeReview, Document, generate_file, review, validate_python
from activity import Activity, sample
from animation import Animator, Artwork
from brain import ConnectionLost, Reply, ask
from character import Character
from conversation import Result, respond
from dialogs import Journal, PackageDialog, Preferences
from emotions import Emotion, NAMES
from interface import (
    GENERATE,
    LISTEN,
    LOST,
    ONLINE,
    PROCESS,
    SLEEP,
    SPEAK,
    ReplyPanel,
    app_icon,
)
from jobs import Workers
from listener import Recorder, Transcriber, WAKE
from memory import Memory, sensitive
from reminders import AlarmBook, clock
from movement import State
from objects import Objects
from project_packages import stop_installers
from settings import DATA, ROOT, Settings
from voice import Player, synthesize, speech_parts
from voice_pack import stop_voice_download


class Assistant(QObject):
    def __init__(self, app, cfg=None, memory=None):
        super().__init__(app)
        self.app = app
        self.cfg = cfg or Settings.load()
        self.memory = memory or Memory(DATA / "memory.sqlite3")
        self.temporary_turns = deque(maxlen=12)
        self.project_undo = deque(maxlen=5)
        self.scores = None
        self.alarms = AlarmBook(self.memory.path)
        self.alarm_tick = QTimer(self)
        self.alarm_tick.setInterval(1000)
        self.alarm_tick.setTimerType(Qt.TimerType.PreciseTimer)
        self.alarm_tick.timeout.connect(self.check_alarms)
        self.art = Artwork(self.cfg.assets_path)
        self.pet = Character(self.cfg, self.art, app.primaryScreen())
        self.panel = ReplyPanel(self.cfg)
        self.objects = Objects(self.pet, self.memory.path, self.panel.notice_text)
        self.player = Player(self)
        self.voice_parts = deque()
        self.voice_ready = None
        self.voice_playing = self.voice_pending = False
        self.drafting = False
        self.recorder = Recorder(self)
        self.recorder.devices.audioInputsChanged.connect(self._inputs_changed)
        self.whisper = Transcriber()
        self.next_activity = 0
        self.workers = Workers()
        self.workers.event.connect(self._event, Qt.ConnectionType.QueuedConnection)
        self.cancel = threading.Event()
        self.generation = 0
        self.question = ""
        self.reply = None
        self.busy = False
        self.concealed = False
        self.menu_open = False
        self.wake_since = self.wake_deadline = 0
        self.decoding = False
        self.pending_voice = deque(maxlen=2)
        self.mic_fault = False
        self.mic_permission_pending = False
        self.holding = self.dictating = self.dictation_draft = False
        self.screen_job = False
        self.vision_source = self.grabber = None
        self.private_reply = False
        self.pending = None
        self.resource = self.resource_editor = ""
        self.review_dialog = None
        self.context_until = 0
        self.voice_turn = False
        self.package_dialog = None
        self.next_screen = 0
        self.anchor = None
        self.closing = False
        self.state = ONLINE
        self.pet.clicked.connect(lambda: self.open_chat(True))
        self.pet.menuRequested.connect(self.menu)
        self.panel.submit.connect(self.send)
        self.panel.replayRequested.connect(self.replay)
        self.panel.chooseRequested.connect(self.answer_prompt)
        self.panel.holdStarted.connect(self.begin_hold)
        self.panel.holdFinished.connect(self.finish_hold)
        self.panel.mic.setEnabled(not self.cfg.microphone_muted)
        self.recorder.limit.connect(self._hold_limit, Qt.ConnectionType.QueuedConnection)
        self.panel.contentChanged.connect(self.layout_panel)
        self.panel.settings.connect(self.preferences)
        self.panel.history.connect(self.journal)
        self.panel.stopAudio.connect(self.stop_request)
        self.panel.stopCapture.connect(lambda: self.set_watching(False))
        self.panel.hidden.connect(self._panel_hidden)
        self.player.started.connect(self._speaking)
        self.player.finished.connect(self._next_speech)
        self.player.failed.connect(lambda msg: self.audio_failed(msg))
        self.recorder.speechEvent.connect(self.stream_event, Qt.ConnectionType.QueuedConnection)
        self.recorder.failed.connect(
            self.microphone_error, Qt.ConnectionType.QueuedConnection
        )
        self.tray = QSystemTrayIcon(app_icon(), self)
        self.tray.setToolTip("Моника · настольный помощник")
        self.tray.activated.connect(self.tray_activated)
        self.traymenu = QMenu()
        self.traymenu.aboutToShow.connect(lambda: self.fill_menu(self.traymenu))
        self.tray.setContextMenu(self.traymenu)
        self.tray.show()
        self.timer = QTimer(self)
        self.timer.setTimerType(Qt.TimerType.PreciseTimer)
        self.timer.timeout.connect(self.tick)
        self.last = self.ui_last = time.monotonic()
        self.pet.show()
        self.open_chat()
        self.status(ONLINE)
        self.report_assets()
        self.timer.start(34 if self.cfg.economy else 17)
        self.update_tray()
        if self.alarms.next_due is not None:
            self.alarm_tick.start()
        self.app.aboutToQuit.connect(self.shutdown)

    def report_assets(self):
        if self.art.missing or self.art.issues:
            names = list(dict.fromkeys(self.art.missing + self.art.issues))
            self.panel.notice_text(
                "Проверь файлы в папке спрайтов: " + ", ".join(names)
            )

    def open_chat(self, focus=False):
        self.concealed = False
        self.pet.show()
        self.objects.visible = True
        self.objects.sync()
        if not self.pet.chat_visible:
            self.pet.chat_visible = True
            self.pet.refresh_world()
            self.pet.render_geometry()
        if not self.panel.isVisible() or self.anchor is None:
            self.pet.make_panel_space()
            self.anchor = self.pet.geometry()
            self.layout_panel()
        self.panel.reveal(focus)
        self.pet.moves.touch()

    def layout_panel(self):
        if self.anchor is not None:
            self.panel.follow(self.anchor, self.panel.screen() if self.panel.isVisible()
                              else self.pet.screen_ref)

    def _panel_hidden(self):
        if self.dictating:
            self.interrupt()
        self.pet.chat_visible = False
        self.pending = None
        self.panel.request_buttons()
        self.resource = self.resource_editor = ""
        self.set_watching(False)

    def status(self, value):
        self.state = value
        self.panel.set_status(value)
        self.pet.moves.social = {
            PROCESS: State.THINK,
            GENERATE: State.THINK,
            SPEAK: State.TALK,
            LISTEN: State.IDLE,
        }.get(value)

    def interrupt(self, *, keep_context=False):
        if self.grabber is not None:
            self.grabber.stop()
            self.grabber = None
        if self.holding or self.dictating:
            self.holding = self.dictating = False
            self.panel.end_hold(True)
            self.update_tray()
        if self.drafting:
            self.panel.show_answer("")
            self.drafting = False
        self.cancel.set()
        if not keep_context:
            self.pending = None
            self.resource = self.resource_editor = ""
            self.panel.request_buttons()
        if self.review_dialog is not None:
            self.review_dialog.reject()
        if self.package_dialog is not None:
            self.package_dialog.reject()
        self.cancel = threading.Event()
        self.generation += 1
        self.busy = False
        self.wake_since = self.wake_deadline = 0
        self.decoding = self.screen_job = self.private_reply = False
        self.pending_voice.clear()
        self.voice_parts.clear()
        self.voice_ready = None
        self.voice_playing = self.voice_pending = False
        self.recorder.stop(discard=True)
        self.player.stop()
        self.pet.moves.preview = None
        self.pet.moves.touch()
        self.panel.notice_text("")
        self.status(ONLINE)

    def replay(self):
        if self.drafting or not self.panel.full:
            return
        self.interrupt(keep_context=True)
        self.private_reply = True
        self._read_answer(self.generation, self.panel.full)

    def answer_prompt(self, action):
        pending = self.pending
        if not pending or time.monotonic() >= self.context_until:
            self.panel.request_buttons()
            self.panel.notice_text("Подтверждение устарело. Повтори просьбу.")
            return
        if action == "cancel":
            answer = "Отмена"
        elif action == "confirm" and pending.field == "confirm":
            answer = "Да"
        elif pending.field == "path" and action in {"file", "folder"}:
            self.interrupt(keep_context=True)
            folder = action == "folder"
            dialog = QFileDialog(self.panel, "Выбери папку" if folder else "Выбери файл")
            dialog.setOption(QFileDialog.Option.DontUseNativeDialog, True)
            dialog.setFileMode(QFileDialog.FileMode.Directory if folder else QFileDialog.FileMode.ExistingFile)
            accepted = dialog.exec()
            names = dialog.selectedFiles()
            dialog.deleteLater()
            if not accepted or not names or pending is not self.pending:
                return
            if time.monotonic() >= self.context_until:
                self.panel.notice_text("Подтверждение устарело. Повтори просьбу.")
                return
            answer = '"' + names[0] + '"'
        else:
            return
        draft = self.panel.entry.text()
        self.send(answer)
        if draft:
            self.panel.entry.setText(draft)

    def _choice(self, job, token, kind, *args):
        answer = queue.Queue(maxsize=1)
        self.workers.event.emit(job, kind, (*args, answer))
        while not token.is_set():
            try:
                return answer.get(timeout=0.1)
            except queue.Empty:
                continue
        raise InterruptedError

    def _package_options(self, job, token):
        return dict(confirm=lambda *args: self._choice(job, token, "confirm_packages", *args),
                    progress=lambda text: self.workers.event.emit(job, "progress", text))

    def _confirm(self, kind, result):
        *args, answer = result
        if kind == "review_code":
            dialog = self.review_dialog = CodeReview(self.panel, *args)
        else:
            dialog = self.package_dialog = PackageDialog(self.panel, *args)

        def finished(code):
            self.review_dialog = self.package_dialog = None
            answer.put_nowait(code == QDialog.DialogCode.Accepted)
            dialog.deleteLater()

        dialog.finished.connect(finished)
        dialog.open()

    def send(self, text, voice=False):
        text = text.strip()
        if len(text) > 5000:
            self.panel.notice_text("В одном сообщении помещается до 5000 символов.")
            return
        if not text:
            return
        pending, resource, resource_editor = None, "", ""
        if time.monotonic() < self.context_until:
            pending, resource, resource_editor = self.pending, self.resource, self.resource_editor
        self.interrupt()
        self.open_chat()
        self.panel.question = text
        if not voice:
            self.panel.entry.clear()
        self.layout_panel()
        self.panel.notice_text("")
        self.question = text
        self.voice_turn = voice
        self.reply = None
        self.busy = True
        self.status(PROCESS)
        cfg, memory = self.cfg, self.memory
        job, token = self.generation, self.cancel

        self.next_screen = time.monotonic() + 60
        if self.vision_source and (self.vision_source.mode != "desktop" or "на снимке" in text.lower()):
            self.vision_request(text)
            return
        self.workers.submit("brain", job, token, lambda: respond(
            text, cfg, memory, token,
            generating=lambda: self.workers.event.emit(job, "generating", None),
            pending=pending, resource=resource, resource_editor=resource_editor,
            preview=lambda *args: self._choice(job, token, "review_code", *args),
            **self._package_options(job, token),
        ))

    def _chat(self, job):
        # Захватываем экран только для разговора и только в потоке Qt.
        text, memory, token = self.question, self.memory, self.cancel
        economy = self.cfg.economy
        smart = self.cfg.smart_memory
        temporary = tuple(self.temporary_turns) if self.cfg.temporary else None
        if self.panel.watching and not text.startswith("/"):
            self.vision_request(text)
            return

        def generate():
            budget = 2800 if economy else 5000
            context = (memory.context(budget, text, smart) if temporary is None else
                       Memory.messages(reversed(temporary), budget))
            return ask(
                text,
                context,
                lambda: self.workers.event.emit(job, "generating", None),
                token,
                economy=economy,
                preview=lambda draft: self.workers.event.emit(job, "draft", draft),
            )

        self.workers.submit("brain", job, token, generate)

    def _event(self, job, kind, result):
        if job == -1:
            if not self.closing and kind == "activity" and self.cfg.contextual:
                self.pet.moves.context = result
            return
        if self.closing or job != self.generation:
            return
        if kind == "generating":
            self.status(GENERATE)
        elif kind == "draft":
            if not self.drafting:
                self.panel.show_answer("")
                self.panel.copy.hide()
                self.drafting = True
            self.panel.stream_text(result)
        elif kind == "progress":
            self.status(GENERATE)
            self.panel.notice_text(str(result))
        elif kind in ("confirm_packages", "review_code"):
            self._confirm(kind, result)
        elif kind == "brain":
            if result is None:
                self._chat(job)
                return
            remember_turn = True
            if isinstance(result, Result):
                remember_turn = result.record_history
                if result.music_started:
                    self.pet.moves.music_until = self.pet.moves.clock + 45
                if result.alarm:
                    try:
                        result = replace(result, reply=Reply(self.alarm_action(result.alarm)))
                    except sqlite3.Error:
                        result = replace(result, reply=Reply("Таймеры недоступны. Проверь доступ к базе Моники."))
                self.private_reply = result.private
                self.pending, self.resource = result.pending, result.resource
                self.resource_editor = result.editor
                self.context_until = time.monotonic() + 120
                result = result.reply
            self.reply = result
            self.pet.set_mood(result.emotion)
            self.pet.moves.seated = result.pose == "sit"
            if self.drafting:
                self.panel.stream_text(result.text)
                self.panel.finish_answer()
                self.drafting = False
            else:
                self.panel.show_answer(result.text)
            self.panel.request_buttons(self.pending)
            if sensitive(self.question, result.text):
                self.private_reply = True
                remember_turn = False
            if remember_turn and self.cfg.temporary and not self.screen_job:
                self.temporary_turns.append((self.question, result.text))
            elif remember_turn and not self.screen_job:
                try:
                    self.memory.turn(self.question, result.text)
                except sqlite3.Error:
                    self.panel.notice_text("Не удалось сохранить ответ в истории.")
            self._read_answer(job, result.text)
        elif kind == "editor":
            doc, content, editor = result
            try:
                if review(self.panel, doc, content) and job == self.generation:
                    doc.save(content)
                    from actions import open_code
                    token = self.cancel
                    self.workers.submit("brain", job, token, lambda: Result(open_code(
                        doc.path, token, **self._package_options(job, token), edited=True, editor=editor
                    ), resource=str(doc.path), editor=editor))
                    return
            except (ValueError, OSError) as exc:
                self.panel.notice_text(str(exc))
            if job == self.generation:
                self.busy = False
                self.status(ONLINE)
        elif kind == "voice":
            if not self.voice_pending:
                return
            self.voice_pending = False
            self.voice_ready = result
            if not self.voice_playing:
                self._next_speech()
        elif kind == "screen":
            self.reply = None
            if result is None:
                self._spoken()
                return
            if self.panel.watching and not self.panel.entry.text().strip():
                self.panel.question = ""
                self.panel.show_answer(result.text)
                self._read_answer(job, result.text)
            else:
                self._spoken()
        elif kind == "dictation":
            self.busy = self.dictating = False
            self.status(ONLINE)
            text, notice = result
            text = WAKE.sub("", text, count=1).strip()
            self.panel.notice_text("")
            if not text:
                self.panel.notice_text(notice or "Не расслышала. Повтори просьбу.")
            elif self.dictation_draft or self.panel.entry.text().strip() or (
                self.pending and self.pending.field == "confirm"
            ):
                self.panel.entry.setText((self.panel.entry.text().rstrip() + " " + text).lstrip())
                self.panel.entry.setFocus()
                self.panel.notice_text("Проверь текст и нажми Enter для отправки.")
            else:
                self.send(text, voice=True)
                if notice:
                    self.panel.notice_text(notice)
        elif kind == "whisper":
            self.decoding = False
            transcript, ended, duration, *metadata = result
            addressed, announced, notice = metadata or (False, False, "")
            match = WAKE.match(transcript)
            waiting = self.wake_deadline and ended >= self.wake_since and ended - duration <= self.wake_deadline
            if match:
                query = transcript[match.end():].strip()
                if not query:
                    self._await_command(ended)
            elif addressed or waiting:
                query = transcript
                if not query:
                    self._await_command(ended, "Не расслышала. Повтори команду без имени.")
            else:
                query = ""
                if announced:
                    self.panel.notice_text("Не разобрала обращение. Повтори с именем «Моника».")
            if not query and not self.wake_deadline and self.state in (LISTEN, PROCESS):
                self.status(ONLINE)
            if query:
                self.send(query, voice=True)
            if notice and (query or match or announced or waiting):
                self.panel.notice_text(notice)
            if not query and self.pending_voice:
                self.heard(*self.pending_voice.popleft())
        elif kind == "error":
            lane, exc = result
            if lane == "brain" and self.drafting:
                self.panel.show_answer("")
                self.drafting = False
            if lane == "voice":
                if not self.voice_pending:
                    return
                self.voice_pending = False
                self.panel.notice_text("Не удалось озвучить фразу. " + str(exc)[:155])
                if self.voice_parts:
                    self._prepare_speech()
                elif not self.voice_playing:
                    self._spoken()
            else:
                if lane == "dictation":
                    self.dictating = False
                if lane == "whisper":
                    self.microphone_error(str(exc))
                    return
                if self.screen_job:
                    self.set_watching(False)
                self.busy = False
                self.status(LOST if isinstance(exc, ConnectionLost) else ONLINE)
                self.pet.set_mood(Emotion.REGRET, 3)
                message = str(exc) or type(exc).__name__
                self.panel.notice_text(message[:330])
                if lane == "brain":
                    self.panel.entry.setText(self.question)
                    self.panel.entry.selectAll()

    def alarm_action(self, request):
        result = self.alarms.perform(request)
        self.sync_alarms()
        return result

    def sync_alarms(self):
        if self.alarms.next_due is None:
            self.alarm_tick.stop()
        elif not self.alarm_tick.isActive():
            self.alarm_tick.start()
        self.update_tray()

    def check_alarms(self):
        if self.closing:
            return
        try:
            expired = self.alarms.collect()
        except sqlite3.Error:
            self.panel.notice_text("Не удалось прочитать таймеры. Повторю через секунду.")
            return
        self.sync_alarms()
        if not expired:
            return
        lines = [("Напоминание · " + item.name if item.reminder else
                  f"Время вышло · {item.name}" if item.name else "Время вышло!") for item in expired]
        message = "\n".join(lines[:3])
        if len(lines) > 3:
            message += f"\nЕщё уведомлений — {len(lines) - 3}."
        self.app.beep()
        title = "Таймеры" if len(expired) > 1 else "Напоминание" if expired[0].reminder else "Таймер"
        self.tray.showMessage("Моника · " + title, message)
        if not self.busy and not self.concealed and not self.app.activeModalWidget():
            self.panel.notice_text(message[:145])
            if self.panel.isVisible() and self.state == ONLINE and not self.pending and self.cfg.tts:
                self.recorder.stop(discard=True)
                self.private_reply = True
                self._read_answer(self.generation, message)

    def _read_answer(self, job, text):
        if not self.cfg.tts:
            self._spoken()
            return
        self.busy = True
        self.voice_parts = deque(speech_parts(text))
        if not self.voice_parts:
            self._spoken()
            return
        self.status(GENERATE)
        self._prepare_speech()

    def _prepare_speech(self):
        if not self.voice_parts:
            return
        text = self.voice_parts.popleft()
        self.voice_pending = True
        rate, model, token = self.cfg.rate, self.cfg.piper_model, self.cancel
        private = self.screen_job or self.private_reply or self.cfg.temporary
        self.workers.submit("voice", self.generation, token, lambda: synthesize(
            text, rate, model, token, local_only=private
        ))

    def _next_speech(self):
        self.voice_playing = False
        if self.voice_ready is None:
            if self.voice_pending:
                self.status(GENERATE)
            else:
                self._spoken()
            return
        speech, self.voice_ready = self.voice_ready, None
        if speech.notice:
            self.panel.notice_text(speech.notice)
        self.voice_playing = True
        self.player.play(speech, self.cfg.volume)
        # At most one extra phrase is buffered, including on slow audio devices.
        if self.voice_playing:
            self._prepare_speech()

    def _speaking(self):
        self.pet.moves.preview = None
        self.status(SPEAK)

    def _spoken(self):
        self.voice_playing = False
        self.busy = self.screen_job = self.private_reply = False
        self.status(ONLINE)
        if (self.pending and self.pending.field != "confirm" and self.voice_turn and self.cfg.wake_enabled
                and not self.mic_fault and not self.cfg.microphone_muted and self.panel.isVisible()):
            self.wake_since = time.monotonic()
            self.wake_deadline = self.wake_since + 8
            self.status(LISTEN)
        if self.reply:
            if self.reply.animation != "IDLE":
                self.pet.moves.demonstrate(State(self.reply.animation))
            else:
                self.pet.moves.enter(
                    State.SIT if self.pet.moves.seated else State.IDLE, 3.0
                )

    def audio_failed(self, message):
        self.voice_parts.clear()
        self.voice_ready = None
        self.voice_playing = self.voice_pending = False
        self.player.stop()
        self._spoken()
        self.panel.notice_text(
            "Ответ доступен в тексте. Ошибка озвучки: " + message[:155]
        )

    def microphone_allowed(self):
        if self.cfg.microphone_muted:
            return False
        if sys.platform != "darwin" or self.recorder.source:
            return True
        permission = QMicrophonePermission()
        status = self.app.checkPermission(permission)
        if status == Qt.PermissionStatus.Undetermined:
            if not self.mic_permission_pending:
                self.mic_permission_pending = True
                self.app.requestPermission(permission, self, self.microphone_permission_result)
            return False
        if status == Qt.PermissionStatus.Denied:
            self.microphone_error("Разреши доступ к микрофону в настройках конфиденциальности macOS.")
            return False
        return True

    def begin_hold(self):
        if self.concealed or self.closing or self.app.activeModalWidget() or not self.microphone_allowed():
            self.panel.end_hold(True)
            return
        self.interrupt(keep_context=True)
        self.dictation_draft = self.cfg.review_dictation or bool(self.panel.entry.text().strip())
        try:
            self.recorder.start(True, self.cfg.microphone_id, streaming=False)
        except (OSError, RuntimeError) as exc:
            self.panel.end_hold(True)
            self.microphone_error(str(exc))
            return
        self.mic_fault = False
        self.busy = self.holding = True
        self.status(LISTEN)
        self.update_tray()
        self.panel.notice_text("Говори. Отпусти для распознавания · Esc для отмены")

    def _hold_limit(self):
        if self.holding:
            self.dictation_draft = True
            self.panel.end_hold()

    def finish_hold(self, discard=False):
        if not self.holding:
            return
        self.holding = False
        self.update_tray()
        samples = self.recorder.stop(discard=discard)
        self.panel.notice_text("")
        if discard or samples is None or len(samples) < 4000:
            self.busy = False
            self.status(ONLINE)
            if not discard:
                self.panel.notice_text("Удерживай микрофон или Ctrl+Пробел, пока говоришь.")
            return
        self.dictating = True
        self.status(PROCESS)
        self.panel.notice_text("Распознаю речь на компьютере…")
        cfg, token = self.cfg, self.cancel
        self.workers.submit("dictation", self.generation, token, lambda: self.whisper.manual(
            samples, cfg.device, token, cfg.speech_model
        ))

    def microphone_error(self, message):
        self.interrupt()
        self.mic_fault = True
        self.panel.notice_text("Микрофон: " + message[:240])
        self.update_tray()

    def _inputs_changed(self):
        if self.closing or not (self.cfg.wake_enabled or self.holding):
            return
        devices = self.recorder.devices
        selected = self.cfg.microphone_id or bytes(devices.defaultAudioInput().id()).hex()
        available = any(bytes(item.id()).hex() == selected for item in devices.audioInputs())
        if self.recorder.source and (not available or self.recorder.input_id != selected):
            self.interrupt()
        if self.mic_fault and available:
            self.mic_fault = False
            self.panel.notice_text("")
            self.update_tray()
        # The next listen() tick opens only the selected device, subject to permissions.

    def _await_command(self, ended, message="Слушаю. Скажи, что сделать."):
        if not self.panel.isVisible():
            self.open_chat()
        self.wake_since = ended
        self.wake_deadline = time.monotonic() + 8
        self.status(LISTEN)
        self.panel.notice_text(message)

    def stream_event(self, stream, event, samples, ended):
        if self.closing or stream is not self.recorder.stream:
            return
        if event == "error":
            self.microphone_error(samples)
            return
        if self.busy or self.concealed or self.menu_open or self.app.activeModalWidget():
            return
        if event == "partial":
            if not self.panel.isVisible():
                self.open_chat()
            self.status(LISTEN)
        elif event == "name":
            self._await_command(ended)
        else:
            clip, fallback, announced = samples
            self.heard(clip, ended, fallback, announced)

    def heard(self, samples, ended, fallback="", announced=False):
        if self.busy or self.concealed or not self.cfg.wake_enabled or self.cfg.microphone_muted or self.mic_fault:
            return
        if self.decoding:
            self.pending_voice.append((samples, ended, fallback, announced))
            return
        self.decoding = True
        device, token, model = self.cfg.device, self.cancel, self.cfg.speech_model
        addressed = bool(WAKE.match(fallback))
        if addressed or announced or self.wake_deadline:
            self.status(PROCESS)
            self.panel.notice_text("Распознаю речь…")

        def decode():
            text, notice = self.whisper.decode(samples, device, token, model, fallback)
            return text, ended, len(samples) / 16000, addressed, announced, notice

        self.workers.submit("whisper", self.generation, token, decode)

    def listen(self, now):
        if self.busy or self.concealed or self.app.activeModalWidget() or self.menu_open:
            return
        if not self.cfg.wake_enabled or self.cfg.microphone_muted or self.mic_fault:
            return
        if not self.microphone_allowed():
            return
        if not self.recorder.source:
            try:
                self.recorder.start(True, self.cfg.microphone_id, streaming=True)
            except (OSError, RuntimeError) as exc:
                self.microphone_error(str(exc))
        if self.wake_deadline and now > self.wake_deadline and not self.decoding and not (
            self.recorder.source and self.recorder.stream.speaking
        ):
            self.wake_deadline = 0
            self.status(ONLINE)
            if not self.pending:
                self.panel.notice_text("Не услышала команду. Скажи «Моника» и повтори просьбу.")

    def microphone_permission_result(self, *_):
        self.mic_permission_pending = False

    def update_tray(self):
        if self.cfg.microphone_muted:
            mic = "микрофон выключен"
        elif self.holding:
            mic = "запись по кнопке"
        elif self.mic_fault:
            mic = "ошибка микрофона"
        else:
            mic = "жду «Моника»" if self.cfg.wake_enabled else "микрофон по кнопке"
        due = self.alarms.next_due
        countdown = " · Таймер " + clock(due - time.time()) if due is not None else ""
        self.tray.setToolTip("Моника · " + mic + (" · Захват экрана" if self.panel.watching else "") + countdown)

    def stop_request(self):
        if self.panel.watching:
            self.set_watching(False)
        self.interrupt()

    def set_watching(self, enabled, mode="desktop", target=None):
        if self.screen_job:
            self.interrupt()
        if self.vision_source:
            self.vision_source.close()
        self.vision_source = None
        enabled = bool(enabled and self.cfg.vision)
        if enabled:
            self.vision_source = VisionSession(mode, target)
        self.panel.set_capture(mode if enabled else "")
        self.update_tray()
        if enabled:
            self.open_chat()
            self.next_screen = 0 if mode == "desktop" else float("inf")
            if mode != "desktop":
                self.panel.notice_text("Задай вопрос о выбранном источнике. Кнопка × отключает захват.")

    def screen_permission(self):
        if sys.platform == "darwin":
            import Quartz
            if not Quartz.CGPreflightScreenCaptureAccess() and not Quartz.CGRequestScreenCaptureAccess():
                raise OSError("Разреши запись экрана в настройках конфиденциальности macOS.")

    def select_source(self, mode):
        from vision_ui import RegionPicker, WindowPicker
        if not self.cfg.vision:
            return
        self.set_watching(False)
        self.open_chat()
        try:
            self.screen_permission()
            if mode == "portal":
                self.set_watching(True, mode)
                return
            if mode == "region":
                picker = RegionPicker(self.pet.screen_ref)
            else:
                picker = WindowPicker(self.panel)
            try:
                if picker.exec() == QDialog.DialogCode.Accepted:
                    target = (picker.result_area() if mode == "region" else
                              picker.windows[picker.list.currentRow()])
                    self.set_watching(True, mode, target)
            finally:
                picker.deleteLater()
        except (OSError, RuntimeError) as exc:
            self.panel.notice_text(str(exc))

    def screen_image(self):
        self.screen_permission()
        if self.vision_source.mode == "region":
            return capture_region(self.app.screens(), self.vision_source.target)
        if self.vision_source.mode != "desktop":
            raise OSError("Выбранный источник недоступен.")
        return capture_screens(self.app.screens(), raw=True)

    def vision_request(self, question, quiet=False):
        source = self.vision_source
        if not (source and self.panel.watching and self.cfg.vision):
            return
        self.screen_job = self.busy = True
        self.status(PROCESS)
        job, token = self.generation, self.cancel
        target = source.target
        lane = "screen" if quiet else "brain"

        def fail(reason):
            self.grabber = None
            if job == self.generation:
                self.set_watching(False)
                self.panel.notice_text(str(reason))

        def submit(picture):
            self.grabber = None
            if token.is_set() or source.closed:
                return

            def analyze():
                if picture is not None:
                    frame = picture
                elif source.mode == "window":
                    frame = capture_x11_window(target, token)
                else:
                    frame = capture_wayland(token, source.mode == "portal")
                return source.analyze(frame, question, ask, token,
                                      lambda: self.workers.event.emit(job, "generating", None), quiet)
            self.workers.submit(lane, job, token, analyze)

        try:
            if source.mode == "window" and self.app.platformName() == "xcb":
                submit(None)
            elif source.mode == "window":
                from vision_ui import WindowFrame
                self.screen_permission()
                self.grabber = WindowFrame(self)
                self.grabber.ready.connect(submit)
                self.grabber.failed.connect(fail)
                self.grabber.start(target)
            elif source.mode == "portal" or (source.mode == "desktop" and uses_portal()):
                submit(None)
            else:
                submit(self.screen_image())
        except (OSError, RuntimeError) as exc:
            fail(exc)

    def observe(self, now):
        if (not self.vision_source or self.vision_source.mode != "desktop"
            or not self.panel.watching or now < self.next_screen or self.busy
            or (self.pending and now < self.context_until)
            or self.menu_open or self.app.activeModalWidget() or self.decoding
            or self.wake_deadline or self.panel.entry.text().strip()):
            return
        self.next_screen = now + 60
        self.interrupt()
        self.vision_request("Коротко прокомментируй происходящее на рабочем столе. "
                            "Если видна ошибка в коде, объясни её и предложи исправление.", quiet=True)

    def vision_menu(self, menu):
        if uses_portal():
            menu.addAction("Выбрать через системный диалог…", lambda: self.select_source("portal"))
        else:
            menu.addAction("Выбрать окно…", lambda: self.select_source("window"))
            menu.addAction("Выделить область…", lambda: self.select_source("region"))
        menu.addAction("Разрешить весь рабочий стол · каждые 60 с", lambda: self.set_watching(True))
        if self.vision_source:
            menu.addSeparator()
            menu.addAction("Объяснить ошибку в IDE", lambda: self.send("Объясни ошибку в IDE на снимке"))
            menu.addAction("Распознать элементы", lambda: self.send("Опиши элементы интерфейса на снимке"))
            menu.addAction("Отключить захват", lambda: self.set_watching(False))

    def tick(self):
        now = time.monotonic()
        dt = min(now - self.last, 0.25)
        self.last = now
        if self.pending and now >= self.context_until:
            self.pending = None
            self.panel.request_buttons()
        self.listen(now)
        if self.concealed:
            return
        if self.cfg.contextual and self.cfg.motion and now >= self.next_activity:
            self.next_activity = now + 2.5
            platform = self.app.platformName()
            self.workers.submit("activity", -1, self.workers.closed, lambda: sample(platform))
        self.pet.freeze = (
            self.menu_open
            or self.app.activeModalWidget() is not None
            or self.panel.isVisible()
        )
        level = self.player.level()
        self.pet.tick(dt, min(1.0, level * 4.2))
        self.objects.tick(dt, now)
        if not self.busy and self.state in (ONLINE, SLEEP):
            idle = SLEEP if self.pet.moves.state == State.SLEEP else ONLINE
            if self.state != idle:
                self.status(idle)
        if self.panel.isVisible():
            self.observe(now)
            if now - self.ui_last >= 0.033:
                self.panel.update_ui(self.recorder.input_level() if self.holding else level)
                self.ui_last = now

    def preferences(self, tab=0):
        if self.recorder.source:
            self.interrupt()
        dialog = Preferences(
            self.cfg, self.panel if self.panel.isVisible() else self.pet, tab
        )
        if dialog.exec() == QDialog.DialogCode.Accepted:
            try:
                self.apply_settings(dialog.result_settings())
            except (OSError, ValueError) as exc:
                self.open_chat()
                self.panel.notice_text(str(exc))
        dialog.deleteLater()

    def apply_settings(self, cfg):
        art = None
        if self.cfg.assets != cfg.assets:
            if not cfg.assets_path.is_dir():
                raise ValueError("Папка спрайтов не найдена.")
            art = Artwork(cfg.assets_path)
        if (self.cfg.microphone_id != cfg.microphone_id or self.cfg.device != cfg.device
            or self.cfg.speech_model != cfg.speech_model or self.cfg.microphone_muted != cfg.microphone_muted
            or self.cfg.wake_enabled != cfg.wake_enabled or self.cfg.tts and not cfg.tts and self.busy):
            self.interrupt()
        cfg.save()
        if self.cfg.device != cfg.device:
            self.whisper.cuda_failed = False
        if self.cfg.temporary != cfg.temporary:
            self.interrupt()
            self.temporary_turns.clear()
            self.reply = None
            self.question = self.panel.question = ""
            self.panel.show_answer("")
            self.panel.stack.setCurrentIndex(0)
            self.panel.notice_text("Временный диалог. Заметки и таймеры сохраняются отдельно."
                                   if cfg.temporary else "История снова включена.")
        if not cfg.vision:
            self.set_watching(False)
        if not cfg.contextual or not cfg.motion:
            self.pet.moves.context = Activity()
        self.pet.cfg = self.panel.cfg = self.cfg = cfg
        self.objects.sync()
        if not cfg.objects:
            self.pet.moves.use_until = 0
        self.panel.entry.setPlaceholderText("Временный диалог…" if cfg.temporary else "Напиши Монике…")
        self.panel.set_status(self.state)
        self.panel.mic.setEnabled(not cfg.microphone_muted)
        self.timer.setInterval(34 if cfg.economy else 17)
        if art:
            self.pet.anim = Animator(art)
            self.art = art
            self.report_assets()
        if self.player.output is not None:
            self.player.output.setVolume(cfg.volume / 100)
        self.pet.refresh_world()
        if not cfg.motion:
            self.pet.body.target = self.pet.body.vx = 0
        self.mic_fault = False
        self.update_tray()

    def game(self, key):
        from games_ui import GameWindow, Scores
        if not self.cfg.games:
            return
        self.set_watching(False)
        self.interrupt()
        if self.scores is None:
            self.scores = Scores(self, self.memory)

        def react(mood, state):
            self.pet.set_mood(mood, 4)
            self.pet.moves.demonstrate(state)
        d = GameWindow(self.panel if self.panel.isVisible() else self.pet, key,
                       self.scores, self.art, react)
        d.exec()
        d.deleteLater()

    def project_window(self):
        from project_ui import ProjectWindow
        self.set_watching(False)
        self.interrupt()
        d = ProjectWindow(self.panel if self.panel.isVisible() else self.pet, self.project_undo)
        d.exec()
        d.deleteLater()

    def memory_editor(self):
        from memory_view import MemoryEditor
        if self.recorder.source:
            self.interrupt()
        d = MemoryEditor(self.panel if self.panel.isVisible() else self.pet, self.memory)
        d.exec()
        d.deleteLater()

    def journal(self, tab=0):
        if self.recorder.source:
            self.interrupt()
        d = Journal(self.memory, self.panel if self.panel.isVisible() else self.pet,
                    self.alarms, self.alarm_action, tab)
        d.exec()
        d.deleteLater()

    def demonstrate(self, state):
        self.concealed = False
        self.pet.show()
        self.interrupt()
        self.pet.moves.demonstrate(state)
        if state == State.TRIP:
            self.pet.set_mood(Emotion.SURPRISED, 1.2)
        elif state == State.TALK:
            # Для проверки рта используется короткая настоящая озвучка.
            self.busy = True
            self.reply = None
            self.status(GENERATE)
            self.voice_parts.append("Проверка голоса. Раз, два, три.")
            self._prepare_speech()

    def menu(self, pos):
        self.menu_open = True
        menu = QMenu(self.pet)
        self.fill_menu(menu)
        try:
            menu.exec(pos)
        finally:
            self.menu_open = False
            menu.deleteLater()

    def fill_menu(self, menu):
        menu.clear()
        menu.action_refs = []
        menu.addAction("Микрофон и голосовой вызов…", lambda: self.preferences(1))
        menu.addAction("Написать сообщение", lambda: self.open_chat(True))
        coding = menu.addMenu("Работа с кодом")
        if self.cfg.developer:
            coding.addAction("Анализ проекта и правки…", self.project_window)
            coding.addSeparator()
        for key in sorted(EDITORS, key=lambda k: k != self.cfg.editor):
            name = EDITORS[key]
            coding.addAction("Написать код в " + name + "…", lambda checked=False, k=key: self.start_code(k))
            coding.addAction("Редактировать файл в " + name + "…", lambda checked=False, k=key: self.edit_in_ide(k))
        coding.addSeparator()
        coding.addAction("Редактор и папка программ…", lambda: self.preferences(3))
        menu.addAction("Команды для файлов", lambda: self.send("Команды для файлов"))
        menu.addAction("История и заметки", lambda: self.journal())
        if self.cfg.smart_memory and not self.cfg.temporary:
            menu.addAction("Память Моники…", self.memory_editor)
        menu.addAction("Таймеры и напоминания…", lambda: self.journal(2))
        menu.addSeparator()
        if self.cfg.objects:
            self.objects.menu(menu.addMenu("Предметы"))
        if self.cfg.games:
            from games import TITLES
            games = menu.addMenu("Игры")
            for key, title in TITLES.items():
                games.addAction(title, lambda checked=False, k=key: self.game(k))
        menu.addAction("Настройки", lambda: self.preferences(0))
        menu.addAction("Размер Моники…", lambda: self.preferences(2))
        menu.addAction("Голос и громкость…", lambda: self.preferences(1))
        menu.addAction("Интенсивность глитчей…", lambda: self.preferences(2))

        def toggle(title, checked, fn):
            act = menu.addAction(title)
            act.setCheckable(True)
            act.setChecked(checked)
            act.triggered.connect(fn)

        toggle(
            "Отключить визуальные эффекты",
            self.cfg.glitches == 0,
            lambda on: self.apply_settings(replace(self.cfg, glitches=0 if on else 28)),
        )
        toggle(
            "Отключить самостоятельное движение",
            not self.cfg.motion,
            lambda on: self.apply_settings(replace(self.cfg, motion=not on)),
        )
        toggle("Временный диалог", self.cfg.temporary,
               lambda on: self.apply_settings(replace(self.cfg, temporary=on)))
        toggle("Отключить микрофон", self.cfg.microphone_muted,
               lambda on: self.apply_settings(replace(self.cfg, microphone_muted=on)))
        if self.cfg.vision:
            self.vision_menu(menu.addMenu("Анализ экрана"))
        menu.addSeparator()
        emotions = menu.addMenu("Проверить эмоции")
        for e in Emotion:
            emotions.addAction(
                NAMES[e], lambda checked=False, m=e: self.pet.set_mood(m, 5)
            )
        animations = menu.addMenu("Проверить анимации")
        for s in State:
            animations.addAction(
                s.value, lambda checked=False, v=s: self.demonstrate(v)
            )
        menu.addAction("Проверить спотыкание", lambda: self.demonstrate(State.TRIP))
        menu.addSeparator()
        if self.concealed:
            menu.addAction("Показать Монику", self.open_chat)
        else:
            menu.addAction("Скрыть Монику", self.hide_pet)
        menu.addAction("Закрыть приложение", self.app.quit)
        menu.action_refs = (
            menu.actions()
        )  # Сохраняем обёртки QAction на время жизни меню.

    def edit_in_ide(self, editor=None):
        editor = editor or self.cfg.editor
        self.interrupt()
        self.open_chat()
        name, _ = QFileDialog.getOpenFileName(self.panel, "Выбери файл проекта")
        if not name:
            return
        task, ok = QInputDialog.getMultiLineText(self.panel, "Редактировать файл", "Что изменить?")
        if not ok or not task.strip():
            return
        try:
            doc = Document.load(name)
            if doc.before is None:
                raise FileNotFoundError(name)
        except (ValueError, OSError) as exc:
            self.panel.notice_text(str(exc))
            return
        self.busy = self.private_reply = True
        self.question = self.panel.question = f"Редактирование файла {doc.path.name}"
        self.status(GENERATE)
        token = self.cancel

        def edit():
            content = generate_file(doc, task, token)
            if doc.path.suffix.casefold() == ".py":
                validate_python(content, doc.path.name)
            return doc, content, editor

        self.workers.submit("editor", self.generation, token, edit)

    def start_code(self, editor=None):
        self.open_chat(True)
        self.panel.suggest("Напиши код в " + EDITORS[editor or self.cfg.editor] + " для ")

    def hide_pet(self):
        self.interrupt()
        if not QSystemTrayIcon.isSystemTrayAvailable():
            self.open_chat()
            self.panel.notice_text("Системный трей недоступен.")
            return
        self.set_watching(False)
        self.concealed = True
        self.objects.visible = False
        self.objects.sync()
        self.pet.chat_visible = False
        self.pet.hide()
        self.panel.hide()

    def tray_activated(self, reason):
        if reason in (
            QSystemTrayIcon.ActivationReason.Trigger,
            QSystemTrayIcon.ActivationReason.DoubleClick,
        ):
            self.open_chat(True)

    def shutdown(self):
        self.closing = True
        self.set_watching(False)
        self.holding = self.dictating = False
        self.panel.end_hold(True)
        self.timer.stop()
        self.alarm_tick.stop()
        self.workers.closed.set()
        self.cancel.set()
        if self.review_dialog is not None:
            self.review_dialog.reject()
        if self.package_dialog is not None:
            self.package_dialog.reject()
        self.recorder.stop(discard=True)
        stop_installers()
        stop_voice_download()
        self.player.stop()
        self.tray.hide()


def main():
    import truststore

    truststore.inject_into_ssl()
    app = QApplication(sys.argv)
    app.setApplicationName("Monika Desktop")
    app.setQuitOnLastWindowClosed(False)
    app.setWindowIcon(app_icon())
    app.setStyle("Fusion")
    app.setStyleSheet((ROOT / "styles.qss").read_text("utf-8"))
    if "--check-startup" in sys.argv:
        import tempfile
        from pathlib import Path
        from listener import FRAME, SpeechDetector, wake_model
        import numpy as np
        from voice import bundled_audio

        with tempfile.TemporaryDirectory() as directory:
            wake_model()
            if not 0 <= SpeechDetector()(np.zeros(FRAME, np.float32)) <= 1:
                raise RuntimeError("Не удалось проверить модель распознавания речи.")
            if "--check-voice" in sys.argv:
                from portable_voice import load_voice
                from voice_pack import NAME
                samples = load_voice(ROOT / "models" / NAME).speak("Привет! Я Моника.", 0, threading.Event())
                if len(samples) < 4800 or not samples.any():
                    raise RuntimeError("Упакованная модель не озвучила проверочную фразу.")
            validate_python("print('OK')", "smoke.py", check_names=True)
            speech = bundled_audio("Проверка голоса.", 0, threading.Event())
            if not speech.levels.any():
                raise RuntimeError("Встроенный голос вернул тишину.")
            app.assistant = Assistant(app, Settings(wake_enabled=False, tts=False),
                                      Memory(Path(directory) / "smoke.sqlite3"))
            QTimer.singleShot(400, lambda: app.exit(0))
            return app.exec()
    app.assistant = Assistant(app)
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
