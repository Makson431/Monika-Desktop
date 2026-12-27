from collections import deque
import queue
import sqlite3
import sys
import threading
import time
from dataclasses import replace

from PySide6.QtCore import QMicrophonePermission, QObject, Qt, QTimer
from screen_capture import capture_screens, capture_wayland, uses_portal
from PySide6.QtWidgets import QApplication, QDialog, QFileDialog, QInputDialog, QMenu, QSystemTrayIcon

from file_editor import Document, generate_file, review, validate_python
from animation import Animator, Artwork
from brain import ConnectionLost, ask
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
from memory import Memory
from movement import State
from project_packages import stop_installers
from settings import DATA, ROOT, Settings
from voice import Player, synthesize, speech_parts


class Assistant(QObject):
    def __init__(self, app, cfg=None, memory=None):
        super().__init__(app)
        self.app = app
        self.cfg = cfg or Settings.load()
        self.memory = memory or Memory(DATA / "memory.sqlite3")
        self.art = Artwork(self.cfg.assets_path)
        self.pet = Character(self.cfg, self.art, app.primaryScreen())
        self.panel = ReplyPanel(self.cfg)
        self.player = Player(self)
        self.voice_parts = deque()
        self.voice_ready = None
        self.voice_playing = self.voice_pending = False
        self.drafting = False
        self.recorder = Recorder(self)
        self.recorder.devices.audioInputsChanged.connect(self._inputs_changed)
        self.whisper = Transcriber()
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
        self.screen_job = False
        self.private_reply = False
        self.pending = None
        self.resource = ""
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
        self.panel.contentChanged.connect(self.layout_panel)
        self.panel.settings.connect(self.preferences)
        self.panel.history.connect(self.journal)
        self.panel.stopAudio.connect(self.interrupt)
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
        self.pet.chat_visible = False
        self.pending = None
        self.resource = ""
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

    def interrupt(self):
        if self.drafting:
            self.panel.show_answer("")
            self.drafting = False
        self.cancel.set()
        self.pending = None
        self.resource = ""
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

    def _package_options(self, job, token):
        def confirm(environment, packages, manifests):
            answer = queue.Queue(maxsize=1)
            self.workers.event.emit(job, "confirm_packages", (environment, packages, manifests, answer))
            while not token.is_set():
                try:
                    return answer.get(timeout=0.1)
                except queue.Empty:
                    continue
            raise InterruptedError

        return dict(confirm=confirm, progress=lambda text: self.workers.event.emit(job, "progress", text))

    def _confirm_packages(self, environment, packages, manifests, answer):
        dialog = PackageDialog(self.panel, environment, packages, manifests)
        self.package_dialog = dialog

        def finished(code):
            self.package_dialog = None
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
        pending, resource = None, ""
        if time.monotonic() < self.context_until:
            pending, resource = self.pending, self.resource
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
        self.workers.submit("brain", job, token, lambda: respond(
            text, cfg, memory, token,
            generating=lambda: self.workers.event.emit(job, "generating", None),
            pending=pending, resource=resource, **self._package_options(job, token),
        ))

    def _chat(self, job):
        # Захватываем экран только для разговора и только в потоке Qt.
        text, memory, token = self.question, self.memory, self.cancel
        economy = self.cfg.economy
        picture = None
        portal = False
        if self.panel.watching and not text.startswith("/"):
            try:
                portal = uses_portal()
                if not portal:
                    picture = self.screen_image()
            except OSError as exc:
                self.busy = False
                self.status(ONLINE)
                self.panel.notice_text(str(exc))
                return
        self.screen_job = portal or bool(picture)

        def generate():
            frame = capture_wayland(token) if portal else picture
            return ask(
                text,
                memory.context(2800 if economy else 5000),
                lambda: self.workers.event.emit(job, "generating", None),
                token,
                image=frame, economy=economy,
                preview=None if frame else lambda draft: self.workers.event.emit(job, "draft", draft),
            )

        self.workers.submit("brain", job, token, generate)

    def _event(self, job, kind, result):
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
        elif kind == "confirm_packages":
            self._confirm_packages(*result)
        elif kind == "brain":
            if result is None:
                self._chat(job)
                return
            if isinstance(result, Result):
                if result.timer_seconds:
                    self.start_countdown(result.timer_seconds)
                self.private_reply = result.private
                self.pending, self.resource = result.pending, result.resource
                self.context_until = time.monotonic() + 120
                result = result.reply
            self.reply = result
            self.pet.set_mood(result.emotion)
            self.pet.moves.seated = result.pose == "sit"
            if self.drafting:
                self.panel.stream_text(result.text)
                self.panel.copy.show()
                self.drafting = False
            else:
                self.panel.show_answer(result.text)
            if not self.screen_job:
                try:
                    self.memory.turn(self.question, result.text)
                except sqlite3.Error:
                    self.panel.notice_text("Не удалось сохранить ответ в истории.")
            self._read_answer(job, result.text)
        elif kind == "editor":
            doc, content = result
            try:
                if review(self.panel, doc, content) and job == self.generation:
                    doc.save(content)
                    from actions import open_code
                    token = self.cancel
                    self.workers.submit("brain", job, token, lambda: open_code(
                        doc.path, token, **self._package_options(job, token), edited=True
                    ))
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
            if self.panel.watching and not self.panel.entry.text().strip():
                self.panel.question = ""
                self.panel.show_answer(result.text)
                self._read_answer(job, result.text)
            else:
                self._spoken()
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

    def start_countdown(self, seconds):
        timer = QTimer(self)
        timer.setSingleShot(True)
        timer.setTimerType(Qt.TimerType.PreciseTimer)

        def finished():
            timer.deleteLater()
            if self.closing:
                return
            message = "Время вышло!"
            self.app.beep()
            self.tray.showMessage("Моника · Таймер", message)
            self.panel.notice_text(message)
            if not self.busy and not self.concealed and self.panel.isVisible():
                self._read_answer(self.generation, message)

        timer.timeout.connect(finished)
        timer.start(seconds * 1000)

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
        private = self.screen_job or self.private_reply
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
                and not self.mic_fault and self.panel.isVisible()):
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

    def microphone_error(self, message):
        self.interrupt()
        self.mic_fault = True
        self.panel.notice_text("Микрофон: " + message[:240])
        self.update_tray()

    def _inputs_changed(self):
        if self.closing or not self.cfg.wake_enabled:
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
        if self.busy or self.concealed or not self.cfg.wake_enabled or self.mic_fault:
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
        if not self.cfg.wake_enabled or self.mic_fault:
            return
        if sys.platform == "darwin" and not self.recorder.source:
            permission = QMicrophonePermission()
            status = self.app.checkPermission(permission)
            if status == Qt.PermissionStatus.Undetermined:
                if not self.mic_permission_pending:
                    self.mic_permission_pending = True
                    self.app.requestPermission(permission, self, self.microphone_permission_result)
                return
            if status == Qt.PermissionStatus.Denied:
                self.microphone_error("Разреши доступ к микрофону в настройках конфиденциальности macOS.")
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
        mic = "ошибка микрофона" if self.mic_fault else (
            "жду «Моника»" if self.cfg.wake_enabled else "микрофон выключен"
        )
        self.tray.setToolTip("Моника · " + mic + (" · Слежка" if self.panel.watching else ""))

    def set_watching(self, enabled):
        if self.screen_job:
            self.interrupt()
        self.panel.watching = enabled
        self.panel.set_status(self.state)
        self.update_tray()
        if enabled:
            self.open_chat()
            self.next_screen = 0

    def screen_image(self):
        if sys.platform == "darwin":
            import Quartz
            if not Quartz.CGPreflightScreenCaptureAccess() and not Quartz.CGRequestScreenCaptureAccess():
                raise OSError("Разреши запись экрана в настройках конфиденциальности macOS.")
        return capture_screens(self.app.screens())

    def observe(self, now):
        if (not self.panel.watching or now < self.next_screen or self.busy
            or (self.pending and now < self.context_until)
            or self.menu_open or self.app.activeModalWidget() or self.decoding
            or self.wake_deadline or self.panel.entry.text().strip()):
            return
        self.next_screen = now + 60
        portal = uses_portal()
        try:
            picture = None if portal else self.screen_image()
        except OSError as exc:
            self.set_watching(False)
            self.panel.notice_text(str(exc))
            return
        self.interrupt()
        self.screen_job = self.busy = True
        self.status(PROCESS)
        token = self.cancel
        prompt = ("Коротко прокомментируй происходящее на рабочем столе. "
                  "Если видна конкретная ошибка в коде, укажи фрагмент и предложи исправление. "
                  "Если текст неразборчив, скажи об этом. Не повторяй личные данные.")
        self.workers.submit("screen", self.generation, token,
                            lambda: ask(prompt, [], lambda: None, token,
                                        image=capture_wayland(token) if portal else picture))

    def tick(self):
        now = time.monotonic()
        dt = min(now - self.last, 0.25)
        self.last = now
        self.listen(now)
        if self.concealed:
            return
        self.pet.freeze = (
            self.menu_open
            or self.app.activeModalWidget() is not None
            or self.panel.isVisible()
        )
        level = self.player.level()
        self.pet.tick(dt, min(1.0, level * 4.2))
        if not self.busy and self.state in (ONLINE, SLEEP):
            idle = SLEEP if self.pet.moves.state == State.SLEEP else ONLINE
            if self.state != idle:
                self.status(idle)
        if self.panel.isVisible():
            self.observe(now)
            if now - self.ui_last >= 0.033:
                self.panel.update_ui(level)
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
            or self.cfg.speech_model != cfg.speech_model
            or self.cfg.wake_enabled != cfg.wake_enabled or self.cfg.tts and not cfg.tts and self.busy):
            self.interrupt()
        cfg.save()
        if self.cfg.device != cfg.device:
            self.whisper.cuda_failed = False
        self.pet.cfg = self.panel.cfg = self.cfg = cfg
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

    def journal(self):
        if self.recorder.source:
            self.interrupt()
        d = Journal(self.memory, self.panel if self.panel.isVisible() else self.pet)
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
        menu.addAction("Редактировать файл в PyCharm…", self.edit_in_ide)
        menu.addAction("Написать код в PyCharm…", self.start_code)
        menu.addAction("Команды для файлов", lambda: self.send("Команды для файлов"))
        menu.addAction("История разговоров", self.journal)
        menu.addSeparator()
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
        toggle("Слежка · комментировать экран", self.panel.watching, self.set_watching)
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

    def edit_in_ide(self):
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
            return doc, content

        self.workers.submit("editor", self.generation, token, edit)

    def start_code(self):
        self.open_chat(True)
        self.panel.entry.setText("Напиши код для ")

    def hide_pet(self):
        self.interrupt()
        if not QSystemTrayIcon.isSystemTrayAvailable():
            self.open_chat()
            self.panel.notice_text("Системный трей недоступен.")
            return
        self.set_watching(False)
        self.concealed = True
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
        self.timer.stop()
        self.workers.closed.set()
        self.cancel.set()
        if self.package_dialog is not None:
            self.package_dialog.reject()
        self.recorder.stop(discard=True)
        stop_installers()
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
