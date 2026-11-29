import math
import random
import time
from collections import deque

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QWidget


class SignalStrip(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedHeight(36)
        self.samples = deque([0.0] * 72, maxlen=72)
        self.level = 0.0

    def sample(self, value):
        self.level = value
        self.samples.append(value)
        live = any(self.samples)
        if live or getattr(self, "was_live", False):
            self.update()
        self.was_live = live

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        mid = self.height() / 2
        p.setFont(QFont("Consolas", 8))
        p.setPen(QColor("#89A491"))
        p.drawText(
            QRectF(0, 0, 55, self.height()), Qt.AlignmentFlag.AlignVCenter, "АУДИО"
        )
        x0, x1 = 56, self.width() - 42
        p.setPen(QPen(QColor("#25422F"), 1, Qt.PenStyle.DotLine))
        p.drawLine(QPointF(x0, mid), QPointF(x1, mid))
        for i, level in enumerate(self.samples):
            x = x0 + (x1 - x0) * i / (len(self.samples) - 1)
            height = max(0.65, min(1.0, level * 4.2) * 15)
            p.setPen(
                QPen(QColor("#00FF66") if level > 0.01 else QColor("#376647"), 1.8)
            )
            p.drawLine(QPointF(x, mid - height), QPointF(x, mid + height))
        p.setPen(QColor("#8BB396"))
        label = (
            f"{20 * math.log10(max(self.level, 0.001)):.0f} dB"
            if self.level > 0.001
            else "−∞ dB"
        )
        p.drawText(
            QRectF(x1, 0, 42, self.height()),
            Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
            label,
        )


def emblem(p, rect):
    """Перо и раскрытая тетрадь. Знак вычерчивается в координатах собственного окна."""
    p.save()
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.translate(rect.x(), rect.y())
    p.scale(rect.width() / 40, rect.height() / 40)
    p.setPen(QPen(QColor("#467654"), 1))
    p.setBrush(QColor("#112C1B"))
    p.drawRoundedRect(QRectF(0.6, 0.6, 38.8, 38.8), 9, 9)
    p.setPen(QPen(QColor("#60FF95"), 1.45))
    pen = QPainterPath(QPointF(9, 28))
    pen.cubicTo(13, 25, 17, 26, 20, 29)
    pen.cubicTo(23, 26, 27, 25, 32, 26)
    p.drawPath(pen)
    feather = QPainterPath(QPointF(15, 24))
    feather.cubicTo(14, 18, 19, 10, 29, 7)
    feather.cubicTo(27, 15, 24, 21, 16, 24)
    p.setBrush(QColor("#61FF96"))
    p.drawPath(feather)
    p.setPen(QPen(QColor("#12371F"), 1.4))
    p.drawLine(QPointF(15, 25), QPointF(25, 13))
    p.restore()


class Welcome(QWidget):
    def paintEvent(self, event):
        # Иллюстрация открытой книги на координатной сетке терминала.
        if self.width() < 345:
            return
        from PySide6.QtGui import QLinearGradient

        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.translate(self.width() - 113, self.height() / 2 - 52)
        for x in range(3, 109, 8):
            for y in range(5, 103, 8):
                p.setPen(QColor(88, 182, 116, 32))
                p.drawPoint(x, y)
        for x, y in ((13, 24), (90, 12), (81, 83)):
            p.setPen(QPen(QColor("#47805A"), 1))
            p.drawLine(x - 2, y, x + 2, y)
            p.drawLine(x, y - 2, x, y + 2)
        p.translate(55, 54)
        p.rotate(-13)
        p.translate(-55, -54)
        for layer in (4, 2, 0):
            p.save()
            p.translate(0, layer)
            book = QPainterPath(QPointF(13, 39))
            book.cubicTo(30, 31, 43, 32, 54, 41)
            book.cubicTo(67, 32, 81, 31, 97, 35)
            book.lineTo(92, 69)
            book.cubicTo(78, 65, 64, 68, 53, 78)
            book.cubicTo(40, 68, 26, 66, 10, 73)
            book.closeSubpath()
            grad = QLinearGradient(10, 31, 88, 85)
            grad.setColorAt(0, QColor("#204731"))
            grad.setColorAt(0.52, QColor("#0D2115"))
            grad.setColorAt(1, QColor("#265338"))
            p.setBrush(grad)
            p.setPen(QPen(QColor("#78DA92" if layer == 0 else "#3A754B"), 1))
            p.drawPath(book)
            p.restore()
        p.setPen(QPen(QColor("#70B982"), 1))
        p.drawLine(54, 41, 53, 75)
        for n in range(4):
            yy = 44 + n * 5
            for x, dy in ((21, 0), (62, -2)):
                curve = QPainterPath(QPointF(x, yy + dy))
                curve.quadTo(
                    x + 11, yy - 4 + dy, x + 24, yy + dy + (2 if x == 21 else -4)
                )
                p.drawPath(curve)
        p.setPen(QPen(QColor("#87EDA3"), 2.5))
        p.drawLine(69, 39, 91, 18)
        p.setPen(QPen(QColor("#D5FFE1"), 1))
        p.drawLine(69, 39, 65, 43)
        p.end()


class HeaderIcon(QWidget):
    def __init__(self):
        super().__init__()
        self.setFixedSize(42, 42)

    def paintEvent(self, event):
        p = QPainter(self)
        emblem(p, QRectF(self.rect()))


class Interference:
    def __init__(self):
        self.strength = 0.28
        self.next = time.monotonic() + 6
        self.until = 0.0
        self.noise = []

    def paint(self, p, r, now):
        if not self.strength:
            return
        amount = self.strength
        if now >= self.next:
            self.next = now + random.uniform(5, 12) / (0.55 + amount)
            self.until = now + 0.11
            self.noise = [
                (
                    random.uniform(0.42, 0.9),
                    random.randrange(8, 61),
                    random.randrange(6, 28),
                )
                for _ in range(3 + int(amount * 5))
            ]
        p.save()
        p.setPen(QColor(88, 255, 144, round(8 + 8 * amount)))
        for y in range(6, 66, 4):
            p.drawLine(8, y, int(r.width()) - 9, y)
        if now < self.until:
            p.setPen(QColor(60, 255, 108, round(58 + 90 * amount)))
            for frac, y, w in self.noise:
                x = int(r.width() * frac)
                p.drawLine(x, y, x + w, y)
        p.restore()

    def title(self, p, rect, text, font):
        p.save()
        p.setFont(font)
        p.setPen(QColor("#DFFFEB"))
        align = Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft
        p.drawText(rect, align, text)
        if self.strength and time.monotonic() < self.until:
            p.setClipRect(QRectF(0, rect.height() * 0.50, rect.width(), 3))
            p.fillRect(rect, QColor("#0D170F"))
            p.setPen(QColor("#39FF14"))
            p.drawText(rect.translated(3, 0), align, text[:-1] + "Ξ")
        p.restore()
