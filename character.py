import math
import time
from collections import deque

from PySide6.QtCore import QPoint, Qt, Signal
from PySide6.QtGui import QCursor, QPainter
from PySide6.QtWidgets import QWidget

from animation import Animator
from desktop import screen_at, window_ledges, work_area
from emotions import Emotion
from interface import TOP
from movement import Movement, State
from physics import Body, clamp, rotated_size


class Character(QWidget):
    clicked = Signal()
    menuRequested = Signal(QPoint)

    def __init__(self, cfg, art, screen):
        super().__init__(None, TOP | Qt.WindowType.WindowDoesNotAcceptFocus)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setWindowTitle("Monika Desktop")
        self.setAccessibleName("Моника. Правая кнопка открывает меню.")
        self.setCursor(Qt.CursorShape.OpenHandCursor)
        self.cfg = cfg
        self.screen_ref = screen
        self.anim = Animator(art)
        a = work_area(screen)
        self.body = Body(a, a.left + (a.right - a.left) * 0.73, a.bottom)
        self.moves = Movement(self.body)
        self.track = deque(maxlen=20)
        self.grab_offset = (0, 0)
        self.last_cursor = QCursor.pos()
        self.last_world = 0
        self.level = 0.0
        self.event_mood_until = 0.0
        self.conversation_mood = Emotion.CALM
        self.freeze = False
        self.chat_visible = False
        self.refresh_world()
        self.body.support = self.body.floor
        self.moves.enter(State.IDLE)
        self.render_geometry()

    def refresh_world(self):
        screen = screen_at(self.body.x, self.body.feet - self.body.height / 2)
        if self.body.dragging:
            screen = screen_at(QCursor.pos().x(), QCursor.pos().y())
        self.screen_ref = screen
        a = work_area(screen)
        base = self.anim.art.images[self.anim.art.rest]
        # Все исходные холсты вписываются без индивидуального растяжения.
        ratio = max(1.0, base.width() / base.height())
        side = min(
            self.cfg.size,
            (a.right - a.left - 8) / math.hypot(1, ratio),
            (a.bottom - a.top - 8) / math.hypot(1, ratio),
        )
        if self.chat_visible:
            side = min(side, max(40, (a.right - a.left - 246) / math.hypot(1, ratio)))
        self.body.width, self.body.height = side * ratio, side
        self.body.world(a, window_ledges(screen))
        self.last_world = time.monotonic()

    def set_mood(self, mood, seconds=0):
        if seconds:
            self.event_mood_until = time.monotonic() + seconds
        else:
            self.conversation_mood = mood
            self.event_mood_until = 0
        self.anim.emotion(mood)

    def tick(self, dt, level):
        now = time.monotonic()
        if now - self.last_world > 0.4:
            self.refresh_world()
        pos = QCursor.pos()
        if (pos - self.last_cursor).manhattanLength() > 2:
            self.moves.touch()
            self.last_cursor = pos
        old = self.moves.state
        self.moves.contextual = self.cfg.contextual
        self.moves.stationary = self.freeze
        self.moves.autonomous = self.cfg.motion and (not self.freeze or self.cfg.contextual)
        self.moves.update(dt, pos.x())
        if self.moves.task != getattr(self, "occupation", ""):
            self.occupation = self.moves.task
            self.setToolTip({"book": "Читаю", "cup": "Перерыв", "phone": "Проверяю телефон",
                             "laptop": "Работаю рядом", "headphones": "Слушаю музыку",
                             "pillow": "Сплю"}.get(self.occupation, ""))
        if self.moves.state != old and not self.moves.social:
            if self.moves.state == State.TRIP:
                self.set_mood(Emotion.SURPRISED, 1.3)
            elif self.moves.state == State.SLEEP:
                self.set_mood(Emotion.BORED, 4)
        if self.body.hit:
            if self.body.hit > 900 and self.cfg.motion and not self.moves.social:
                self.moves.trip()
                self.set_mood(Emotion.SURPRISED, 1.3)
            self.body.hit = 0
        if self.event_mood_until and now >= self.event_mood_until:
            self.event_mood_until = 0
            self.anim.emotion(self.conversation_mood)
        self.level = level
        self.anim.step(dt, self.moves.state, level, self.moves.look,
                       self.moves.task, self.moves.variant, self.cfg.expressive)
        self.render_geometry()

    def render_geometry(self):
        b = self.body
        w, h = rotated_size(b.width, b.height, b.angle)
        w, h = math.ceil(w), math.ceil(h)
        x = int(clamp(round(b.x - w / 2), b.area.left, b.area.right - w))
        y = int(clamp(round(b.feet - h), b.area.top, b.area.bottom - h))
        self.setGeometry(x, y, w, h)
        self.update()

    def make_panel_space(self):
        # На небольшом мониторе оставляем место для ввода даже при максимальном размере персонажа.
        r = self.geometry()
        a = self.screen_ref.availableGeometry()
        left, right = r.left() - a.left(), a.right() - r.right()
        above, below = r.top() - a.top(), a.bottom() - r.bottom()
        if max(left, right) < 236 and max(above, below) < 188:
            self.body.x += (236 - left) if left >= right else -(236 - right)
            self.body.confine()
            self.render_geometry()

    def paintEvent(self, event):
        p = QPainter(self)
        p.translate(self.width() / 2, self.height() / 2)
        self.anim.paint(p, self.body, self.moves.state, self.moves.age, self.level)
        p.end()

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            point = event.globalPosition()
            self.press_point = point
            self.grab_offset = self.body.x - point.x(), self.body.feet - point.y()
            self.track.clear()
            self.track.append((time.monotonic(), point.x(), point.y()))
            self.moves.touch()
            self.body.dragging = True
            self.body.support = None
            self.body.vx = self.body.vy = 0.0
            self.setCursor(Qt.CursorShape.ClosedHandCursor)
            event.accept()

    def mouseMoveEvent(self, event):
        if self.body.dragging:
            pt = event.globalPosition()
            self.body.x = pt.x() + self.grab_offset[0]
            self.body.feet = pt.y() + self.grab_offset[1]
            target = screen_at(pt.x(), pt.y())
            if target != self.screen_ref:
                self.refresh_world()
            self.body.confine()
            self.render_geometry()
            now = time.monotonic()
            if self.track:
                last, x, _ = self.track[-1]
                self.body.vx = clamp((pt.x() - x) / max(0.012, now - last), -1450, 1450)
            self.track.append((now, pt.x(), pt.y()))
            event.accept()

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self.body.dragging:
            now = time.monotonic()
            pt = event.globalPosition()
            vx = vy = 0.0
            if self.track:
                recent = [s for s in self.track if now - s[0] <= 0.14]
                if recent:
                    t, x, y = recent[0]
                    vx = (pt.x() - x) / max(0.016, now - t)
                    vy = (pt.y() - y) / max(0.016, now - t)
            self.body.release(vx, vy)
            self.setCursor(Qt.CursorShape.OpenHandCursor)
            if (pt - self.press_point).manhattanLength() < 5:
                self.set_mood(Emotion.HAPPY, 1.4)
                self.clicked.emit()
            else:
                self.set_mood(Emotion.SURPRISED, 1.1)
            event.accept()

    def contextMenuEvent(self, event):
        self.moves.touch()
        self.menuRequested.emit(event.globalPos())
