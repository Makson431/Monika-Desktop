"""Декорации приложения. Сохраняются только имена и позиции внутри SQLite."""
import math
import sqlite3
import time
from contextlib import closing

from PySide6.QtCore import QPoint, QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QGuiApplication, QPainter, QPainterPath, QPen, QPolygonF
from PySide6.QtWidgets import QApplication, QWidget

from emotions import Emotion
from interface import TOP

ITEMS = {"book": "Книга", "cup": "Чашка", "phone": "Телефон", "laptop": "Ноутбук",
         "headphones": "Наушники", "pillow": "Подушка"}


def bounded(point, size):
    screen = QGuiApplication.screenAt(point) or QGuiApplication.primaryScreen()
    rect = screen.availableGeometry()
    return QPoint(max(rect.x(), min(point.x(), rect.right() - size + 1)),
                  max(rect.y(), min(point.y(), rect.bottom() - size + 1)))


def draw_item(p, key, phase=0.0, active=False):
    """Все контуры рисуются в логических координатах для HiDPI."""
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor(0, 0, 0, 80))
    p.drawEllipse(QRectF(9, 62, 62, 9))

    def ink(fill, line="#92E9BB", width=1.6):
        p.setBrush(QColor(fill))
        p.setPen(QPen(QColor(line), width, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))

    def box(x, y, w, h, r=4):
        p.drawRoundedRect(QRectF(x, y, w, h), r, r)

    def edge(*points):
        p.drawPolygon(QPolygonF([QPointF(x, y) for x, y in points]))

    pulse = math.sin(phase * 4) if active else 0
    accent = "#39FF76" if active else "#7BD79E"
    ink("#10241E", accent)
    if key == "book":
        edge((5, 23), (38, 30), (74, 22), (74, 59), (40, 67), (5, 59))
        ink("#FFF2D7", "#B6A883")
        for sign in (-1, 1):
            p.save()
            p.translate(40, 0)
            p.scale(sign, 1)
            edge((0, 27), (10, 22), (30, 18), (30, 54), (12, 57), (0, 62))
            for y in range(31, 55, 5):
                p.drawLine(5, y, 24, y - 5)
            if sign == 1 and active:
                edge((0, 26), (14 + pulse * 10, 15), (14 + pulse * 10, 50), (0, 61))
            p.restore()
        ink("#DE7397", "#C06388")
        edge((27, 24), (31, 23), (31, 44), (29, 41), (27, 45))
    elif key == "cup":
        box(47, 31, 21, 21, 10)
        p.drawEllipse(QRectF(10, 55, 56, 10))
        ink("#C2F6DE", "#76CA9F")
        box(17, 26, 39, 34, 11)
        ink("#70402D", "#E1FFF1", 2)
        p.drawEllipse(QRectF(17, 23, 39, 12))
        ink("#296246", "#296246")
        p.drawEllipse(QRectF(31, 40, 10, 9))
        ink("transparent", "#ABF2D2", 1.7)
        for x in (28, 37, 46):
            path = QPainterPath(QPointF(x, 19))
            path.cubicTo(x - 6, 14, x + pulse * 6 + 4, 10, x, 5)
            p.drawPath(path)
    elif key == "phone":
        p.translate(40, 40)
        p.rotate(9 + pulse * 4)
        box(-17, -31, 34, 62, 7)
        ink("#23503F", "#23503F")
        box(-13, -23, 26, 43)
        ink("#A4FAC9", accent)
        p.drawLine(-4, -27, 4, -27)
        p.drawLine(-5, 25, 5, 25)
        for i in range(3):
            y = -17 + 12 * i - pulse * 2
            box(-10 + 5 * (i % 2), y, 14, 6, 2)
    elif key == "laptop":
        box(12, 13, 56, 41)
        ink("#06100E", "#42796C")
        box(16, 17, 48, 33, 2)
        ink("#245B4A", "#8FE8BE")
        edge((12, 54), (68, 54), (76, 63), (71, 66), (8, 66), (4, 63))
        p.drawLine(33, 62, 46, 62)
        for i in range(5):
            ink(accent, "#D7A5D4" if i % 2 else accent, 2)
            p.drawLine(21 + i % 3 * 4, 22 + i * 5, 51 - i % 2 * 8, 22 + i * 5)
        if pulse > 0:
            p.drawLine(54, 41, 54, 44)
    elif key == "headphones":
        ink("transparent", "#243F36", 8)
        p.drawArc(QRectF(14, 13, 52, 62), 0, 180 * 16)
        ink("transparent", accent, 2)
        p.drawArc(QRectF(11, 10, 58, 68), 0, 180 * 16)
        for x in (9, 55):
            ink("#10241E", accent)
            box(x, 38 + pulse, 16, 25, 7)
            ink("#39614E", "#ACCAB6")
            box(x + 4, 43 + pulse, 8, 15, 3)
        ink(accent, accent)
        p.drawLine(42, 34, 42, 48)
        p.drawLine(42, 34, 48, 36)
        p.drawEllipse(QRectF(35, 45, 7, 5))
    else:
        ink("#C6EADD", "#438669")
        path = QPainterPath(QPointF(8, 20))
        path.cubicTo(26, 26, 47, 21, 70, 18)
        path.cubicTo(62, 39, 75, 43, 73, 62)
        path.cubicTo(43, 55, 35, 66, 6, 60)
        path.cubicTo(15, 43, 5, 38, 8, 20)
        p.drawPath(path)
        ink("#387359", "#387359")
        p.drawEllipse(QRectF(28, 30, 20, 20))
        ink("#C6EADD", "#C6EADD")
        p.drawEllipse(QRectF(35, 26, 18, 19))
        ink("#387359", "#387359")
        p.drawLine(51, 34, 51, 40)
        p.drawLine(48, 37, 54, 37)


class DeskItem(QWidget):
    def __init__(self, owner, key, home):
        super().__init__(owner.pet, TOP | Qt.WindowType.WindowDoesNotAcceptFocus)
        self.owner, self.key = owner, key
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setAccessibleName(ITEMS[key])
        self.setToolTip(ITEMS[key] + " · щелчок для взаимодействия, ПКМ чтобы убрать")
        self.setCursor(Qt.CursorShape.OpenHandCursor)
        self.setFixedSize(80, 80)
        self.home = bounded(home, 80)
        self.start = None
        self.dragged = False
        self.blend = 0.
        self.move(self.home)

    def mousePressEvent(self, e):
        if e.button() == Qt.MouseButton.RightButton:
            self.owner.toggle(self.key, False)
        elif e.button() == Qt.MouseButton.LeftButton:
            self.start = e.globalPosition().toPoint()
            self.offset = self.start - self.pos()
            self.dragged = False

    def mouseMoveEvent(self, e):
        if self.start is not None:
            pos = e.globalPosition().toPoint()
            if self.dragged or (pos - self.start).manhattanLength() >= QApplication.startDragDistance():
                self.dragged = True
                self.blend = 0
                self.move(bounded(pos - self.offset, self.width()))

    def mouseReleaseEvent(self, e):
        if self.start is None or e.button() != Qt.MouseButton.LeftButton:
            return
        self.start = None
        if self.dragged:
            self.home = self.pos()
            self.owner.rest[self.key] = time.monotonic() + 15
            self.owner.save(self.key)
        else:
            self.owner.interact(self.key)

    def animate(self, dt, active):
        if self.start is not None or not (active or self.blend):
            return
        self.blend = max(0., min(1., self.blend + dt * (2 if active else -2)))
        t = self.blend ** 2 * (3 - 2 * self.blend)
        actor = self.owner.pet.geometry()
        x = actor.center().x() + int(actor.width() * .28) - 40
        y = actor.bottom() - 70
        if self.key == "headphones":
            x = actor.left() - 14
            y = actor.center().y() - 40
        target = bounded(QPoint(x, y), 80)
        self.move(self.home * (1 - t) + target * t)
        self.update()

    def paintEvent(self, event):
        p = QPainter(self)
        draw_item(p, self.key, time.monotonic(), self.blend > 0)
        p.end()


class Objects:
    def __init__(self, pet, path, notice):
        self.pet, self.path, self.notice = pet, path, notice
        self.items, self.rest = {}, {}
        self.visible = True
        with closing(sqlite3.connect(path)) as db, db:
            db.execute("CREATE TABLE IF NOT EXISTS objects(name TEXT PRIMARY KEY, x INTEGER, y INTEGER)")
            for key, x, y in db.execute("SELECT name,x,y FROM objects"):
                if key in ITEMS and all(isinstance(v, int) and abs(v) < 100000 for v in (x, y)):
                    self.items[key] = DeskItem(self, key, QPoint(x, y))
        self.sync()

    def toggle(self, key, show):
        if show and key not in self.items:
            rect = self.pet.screen_ref.availableGeometry()
            start = QPoint(rect.x() + 20 + list(ITEMS).index(key) * 86, rect.bottom() - 88)
            self.items[key] = DeskItem(self, key, start)
            self.sync()
        elif not show and key in self.items:
            obj = self.items.pop(key)
            obj.hide()
            obj.deleteLater()
            if self.pet.moves.manual == key:
                self.pet.moves.use_until = 0
        self.save(key)

    def interact(self, key):
        self.rest.pop(key, None)
        self.pet.moves.use(key)
        self.pet.set_mood(Emotion.CALM if key in ("pillow", "book") else Emotion.HAPPY, 3)

    def save(self, key):
        try:
            with closing(sqlite3.connect(self.path, timeout=.08)) as db, db:
                if key in self.items:
                    pos = self.items[key].home
                    db.execute("INSERT OR REPLACE INTO objects VALUES (?,?,?)", (key, pos.x(), pos.y()))
                else:
                    db.execute("DELETE FROM objects WHERE name=?", (key,))
        except sqlite3.Error:
            self.notice("Не удалось сохранить позицию предмета.")

    def sync(self):
        for obj in self.items.values():
            obj.setVisible(self.visible and self.pet.cfg.objects)

    def tick(self, dt, now):
        if self.visible and self.items and self.pet.cfg.objects:
            for key, obj in self.items.items():
                obj.animate(dt, key == self.pet.moves.task and self.rest.get(key, 0) <= now)

    def menu(self, menu):
        for key, title in ITEMS.items():
            action = menu.addAction(title)
            action.setCheckable(True)
            action.setChecked(key in self.items)
            action.triggered.connect(lambda on, k=key: self.toggle(k, on))
