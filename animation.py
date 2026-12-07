import hashlib
import math
import random
from functools import lru_cache
from pathlib import Path

import numpy as np
from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QImage, QImageReader, QPainter, QPixmap

from gesture import Gesture, arm_patch
from emotions import Emotion, FILES
from movement import State
from settings import ROOT

# Координаты век и рта измерены только для этих трёх рисунков из Talk Update.
REGISTERED = {
    "15f20ebed9923dc2597a226ceada803326edec9abf03468fff3033337d9db995",
    "3dd15a0b6c579de0146bdfaf581a12522c96426d44dda7f39b331194d34a0cc6",
    "89c75737c224959dee35c3309e5fcd550ff8cd402ef323334b8318c1de2f1c3b",
}


TALK_EYES = [(267, 190, 23, 15, -0.14), (346, 182, 24, 15, -0.10)]
LANDMARKS = {
    "monika": (
        "7186c36dc330ab86ee8fbfb9b0a4ca5e4ccaf3920d2c8f75270f1f5e615c6ed0",
        (260, 242, 34, 12),
        [(215, 191, 19, 14, -0.12), (294, 183, 20, 14, -0.1)],
    ),
    "annoyed": (
        "decd4b33eed79a05eb9898b2b8fcadc357677fe18e205df54a9b933e7b9bef0b",
        (179, 304, 27, 13),
        [(136, 246, 23, 10, -0.06), (225, 238, 24, 10, -0.08)],
    ),
    "bored": (
        "f4c9c97ae0f35fd664aba5043df375a881feb7edcf2e4558fd055085dc4f3875",
        (181, 294, 33, 34),
        [(139, 234, 23, 12, -0.1), (222, 227, 23, 11, -0.07)],
    ),
    "crying": (
        "451970d7bcf6f7855ecf17670509b6ee3f9bbe7e079e67c5bf3d4359e3d8f48a",
        (178, 294, 59, 29),
        [],
    ),
    "happy": (
        "27140e74ff3f8076d391c0f43801589746a1f3366abf7ddaaee73c8a605e221a",
        (269, 245, 37, 24),
        [],
    ),
    "laughing": (
        "92fae7844c536c5252ded904c13301b8c15ec2e2ee9b47bd79c54001a130eaee",
        (170, 280, 43, 35),
        [],
    ),
    "regret": (
        "29ac5825a01b792a30f054a8fa327df8f8618913f4625d8d068d95fb7da04121",
        (171, 308, 27, 13),
        [(123, 245, 21, 9, -0.1), (208, 237, 22, 10, -0.08)],
    ),
    "sad": (
        "31b852f81422f4cecbf7b396fd49c61c26e1b855ab98e6fcc468e533db500963",
        (171, 300, 28, 14),
        [(123, 240, 22, 12, -0.14), (212, 235, 23, 11, -0.09)],
    ),
    "sarcastic": (
        "843406040d84bfc46dfc7f165ddff845040eb103568e7c718e21d1ceb4bfd14e",
        (193, 283, 40, 18),
        [(145, 234, 20, 10, -0.12), (225, 221, 22, 10, -0.1)],
    ),
    "surprised": (
        "74587f2303c85a580bbe167a9b3e01df38bd2195d29148fe022a433639a50479",
        (262, 247, 30, 28),
        [(215, 190, 19, 16, -0.12), (295, 181, 20, 16, -0.1)],
    ),
    "suspicious": (
        "e99363c75c779c58d95fe3889d731505c8d9f16412810f0bf31896ad34d55a49",
        (173, 294, 25, 14),
        [(127, 241, 21, 9, -0.1), (217, 233, 22, 10, -0.08)],
    ),
    "thinking": (
        "c7e443e2b158ac35acd128afacbe1955b4fef2373a06380e9b440e25faf61760",
        (269, 253, 26, 15),
        [(218, 211, 21, 13, -0.14), (295, 191, 22, 13, -0.13)],
    ),
}


def blink_image(image, eyes):
    """Сжимаем исходное изображение глаз и продолжаем цвет век до линии ресниц."""
    img = image.convertToFormat(QImage.Format.Format_RGBA8888)
    arr = (
        np.frombuffer(img.constBits(), np.uint8)
        .reshape(img.height(), img.bytesPerLine() // 4, 4)[:, : img.width()]
        .copy()
    )
    for x, y, rx, ry, slope in eyes:
        ys, xs = np.mgrid[y - ry : y + ry + 1, x - rx : x + rx + 1]
        u = (xs - x) / rx
        # Нижний край верхнего века берётся из настоящих тёмных ресниц.
        line = y + (xs - x) * slope + 4.5 * (1 - u * u)
        top = (y - ry + (xs - x) * slope).astype(int).clip(0, 511)
        bottom = (y + ry + (xs - x) * slope).astype(int).clip(0, 511)
        skin = np.where((ys < line)[..., None], arr[top, xs], arr[bottom, xs]).astype(
            float
        )
        lash_y = np.round(y - ry * 0.70 + (xs - x) * slope).astype(int)
        dark = arr[lash_y, xs].astype(float)
        weight = np.exp(-(((ys - line) / 1.45) ** 2))[..., None]
        closed = skin * (1 - weight) + np.minimum(dark, [92, 55, 52, 255]) * weight
        edge = np.clip((1 - u * u - ((ys - y - (xs - x) * slope) / ry) ** 2) * 5, 0, 1)[
            ..., None
        ]
        arr[ys, xs] = arr[ys, xs] * (1 - edge) + closed * edge
    return QImage(
        arr.data,
        img.width(),
        img.height(),
        arr.strides[0],
        QImage.Format.Format_RGBA8888,
    ).copy()


class Artwork:
    def __init__(self, folder):
        self.folder = Path(folder)
        self.images = {}
        self.known = set()
        self.rigged = set()
        self.clips = {}
        self.issues = []
        self.gif = []
        self.gif_timing = []
        base = ROOT / "assets"
        available = {p.name.lower() for p in self.folder.glob("*.png")}
        own_speech = any(
            (self.folder / name).is_file()
            for name in (
                "talk.gif",
                "talk.png",
                "talk_1.png",
                "talk_2.png",
                "talk_3.png",
                "talk_4.png",
            )
        )
        for name in (
            *[Path(v).stem for v in FILES.values()],
            "blink",
            "neutral",
            "remorseful",
            "thinking",
            "talk",
            *(f"talk_{i}" for i in range(1, 5)),
        ):
            p = self.folder / (name + ".png")
            if not p.is_file() and name.startswith("talk") and not own_speech:
                p = base / (name + ".png")
            if p.is_file():
                self.load_image(name, p)
        for state in State:
            key = state.value.lower()
            if state == State.TALK:
                continue
            keys = []
            for name in (key, *(f"{key}_{i}" for i in range(1, 33))):
                path = self.folder / (name + ".png")
                if path.name.lower() in available and self.load_image(name, path):
                    keys.append(name)
            if state == State.THINK and not keys and "thinking" in self.images:
                keys = ["thinking"]
            if keys:
                self.clips[state] = keys
        for e in Emotion:
            for suffix in ("blink", "talk_1", "talk_2", "talk_3", "talk_4"):
                name = f"{e.value}_{suffix}"
                path = self.folder / (name + ".png")
                if path.name.lower() in available:
                    self.load_image(name, path)
        gifpath = self.folder / "talk.gif"
        if not gifpath.is_file() and not own_speech:
            gifpath = base / "talk.gif"
        reader = QImageReader(str(gifpath))
        total = 0.0
        while len(self.gif) < 120 and reader.canRead():
            image = reader.read()
            if image.isNull():
                break
            key = "gif" + str(len(self.gif))
            self.images[key] = QPixmap.fromImage(image)
            self.gif.append(key)
            total += max(20, reader.nextImageDelay()) / 1000
            self.gif_timing.append(total)
        self.talk = [
            k for k in ("talk_1", "talk_2", "talk_3", "talk_4") if k in self.images
        ]
        self.rest = next(
            (
                k
                for k in ("monika", "neutral", "talk", "talk_1", *self.images)
                if k in self.images
            ),
            None,
        )
        if not self.rest:
            raise ValueError("В папке ресурсов нет читаемых спрайтов.")
        self.missing = [f for f in FILES.values() if Path(f).stem not in self.images]

    def load_image(self, key, path):
        if key in self.images:
            return True
        reader = QImageReader(str(path))
        size = reader.size()
        if not size.isValid() or max(size.width(), size.height()) > 5000:
            self.issues.append(path.name)
            return False
        img = reader.read()
        if img.isNull():
            self.issues.append(path.name)
            return False
        self.images[key] = QPixmap.fromImage(img)
        if (
            key in LANDMARKS
            and hashlib.sha256(path.read_bytes()).hexdigest() == LANDMARKS[key][0]
        ):
            self.rigged.add(key)
        if (
            key.startswith("talk")
            and img.width() == img.height() == 512
            and hashlib.sha256(path.read_bytes()).hexdigest() in REGISTERED
        ):
            self.known.add(key)
        return True

    @lru_cache(maxsize=48)
    def calibrated(self, key, mouth, blink):
        pic = self.images[key].toImage()
        if mouth is not None:
            source = self.images["talk_2" if mouth else "talk_1"]
            p = QPainter(pic)
            area = QRectF(292, 222, 39, 32)
            p.drawPixmap(area, source, area)
            p.end()
        if blink:
            pic = blink_image(pic, TALK_EYES)
        return QPixmap.fromImage(pic)

    @lru_cache(maxsize=64)
    def expressive(self, key, opening, blink):
        # Слои совпадают по ориентирам в исходных файлах. Пользовательские замены
        # используют собственные кадры и не наследуют чужую геометрию лица.
        pic = (
            self.images[key]
            .toImage()
            .scaledToHeight(512, Qt.TransformationMode.SmoothTransformation)
        )
        _, (x, y, w, h), eyes = LANDMARKS[key]
        if blink and eyes:
            pic = blink_image(pic, eyes)
        if opening >= 0 and {"talk_1", "talk_2"} <= self.known:
            # Рот из пользовательских кадров. Растушёванный край оставляет родную тень кожи.
            p = QPainter(pic)
            p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
            destination = QRectF(x - w * 0.65, y - h * 0.69, w * 1.3, h * 1.38)
            fill = pic.pixelColor(max(0, round(x - w * 0.55)), y)
            p.setPen(Qt.PenStyle.NoPen)
            from PySide6.QtGui import QRadialGradient

            p.save()
            p.translate(x, y)
            p.scale(destination.width() / 2, destination.height() / 2)
            grad = QRadialGradient(0, 0, 1)
            grad.setColorAt(0, fill)
            grad.setColorAt(0.79, fill)
            grad.setColorAt(1, QColor(fill.red(), fill.green(), fill.blue(), 0))
            p.setBrush(grad)
            p.drawEllipse(QRectF(-1, -1, 2, 2))
            p.restore()
            opened = opening > 0
            source = self.images["talk_2" if opened else "talk_1"]
            mouth_rect = QRectF(298, 229 if opened else 231, 29, 21 if opened else 11)
            mw = min(44, w * 0.89)
            mh = (5 + opening * 3.3) if opened else 7
            p.drawPixmap(QRectF(x - mw / 2, y - mh / 2, mw, mh), source, mouth_rect)
            p.end()
        return QPixmap.fromImage(pic)

    @lru_cache(maxsize=28)
    def tween_arm(self, index, step):
        following = (index + 1) % 4
        return arm_patch(
            self.images[self.talk[index]],
            self.images[self.talk[following]],
            index,
            following,
            step / 6,
        )

    @lru_cache(maxsize=32)
    def talk_picture(self, index, step, opened, blink):
        base = self.calibrated(self.talk[index], opened, blink)
        if not step:
            return base
        frame = base.copy()
        painter = QPainter(frame)
        painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_Source)
        painter.drawImage(0, 250, self.tween_arm(index, step))
        painter.end()
        return frame

    def mood_key(self, mood):
        key = Path(FILES[mood]).stem
        if (
            mood == Emotion.REGRET
            and key not in self.images
            and "remorseful" in self.images
        ):
            return "remorseful"
        return key if key in self.images else self.rest

    def select(self, mood, state, age, level, blinking):
        key = self.mood_key(mood)
        mouth = None
        if state == State.TALK:
            custom = [f"{mood.value}_talk_{i}" for i in range(1, 5)]
            custom = [k for k in custom if k in self.images]
            if custom:
                key = custom[min(len(custom) - 1, int(level * len(custom)))]
            elif mood != Emotion.CALM and key in self.rigged:
                return self.expressive(key, min(4, int(level * 6)), blinking)
            elif (
                self.talk
                and set(("talk_1", "talk_2", "talk_3", "talk_4")) <= self.known
            ):
                times = (
                    self.gif_timing
                    if len(self.gif_timing) == 4
                    else (0.14, 0.26, 0.40, 0.52)
                )
                phase = (age * 0.45) % times[-1]
                index = next(i for i, end in enumerate(times) if phase < end)
                start = times[index - 1] if index else 0
                step = min(5, int(6 * (phase - start) / (times[index] - start)))
                return self.talk_picture(index, step, level > 0.13, blinking)
            elif self.talk:
                key = self.talk[min(len(self.talk) - 1, int(level * len(self.talk)))]
            elif self.gif:
                t = age % self.gif_timing[-1]
                key = (
                    self.gif[next(i for i, v in enumerate(self.gif_timing) if t < v)]
                    if level > 0.13
                    else self.gif[0]
                )
        elif state in self.clips:
            seq = self.clips[state]
            key = seq[int(age * (12 if state == State.RUN else 7)) % len(seq)]
        elif state == State.WAVE and self.gif:
            t = age % self.gif_timing[-1]
            key = self.gif[next(i for i, v in enumerate(self.gif_timing) if t < v)]
        closed = blinking or state == State.SLEEP
        if key in self.known:
            return self.calibrated(key, mouth, closed)
        for candidate in (f"{mood.value}_blink", "blink"):
            if closed and candidate in self.images:
                return self.images[candidate]
        if closed and key in self.rigged:
            return self.expressive(key, -1, True)
        return self.images[key]


class Animator:
    def __init__(self, art):
        self.art = art
        self.mood = self.old = Emotion.CALM
        self.fade = 1.0
        self.until_blink = 3.0
        self.prev_state = None
        self.last_picture = self.outgoing = None
        self.pose_fade = 1.0
        self.gesture = Gesture()

    def emotion(self, value):
        if self.mood != value:
            self.old, self.mood, self.fade = self.mood, value, 0.0

    def step(self, dt):
        self.fade = min(1.0, self.fade + dt * 5)
        self.pose_fade = min(1.0, self.pose_fade + dt * 6)
        self.until_blink -= dt
        if self.until_blink < -0.13:
            self.until_blink = random.uniform(2.8, 5.9)

    @staticmethod
    def draw_frame(p, pic, w, h, state, age):
        # Общая регистрация всех кадров. Независимое изменение размера по осям исключено.
        scale = min(w / pic.width(), h / pic.height())
        ww, hh = pic.width() * scale, pic.height() * scale
        x, y = -ww / 2, h / 2 - hh
        p.drawPixmap(QRectF(x, y, ww, hh), pic, QRectF(pic.rect()))

    def paint(self, p, body, state, age, level):
        art = self.art
        # Запас входит в физический прямоугольник и покрывает все вторичные движения.
        w, h = body.width * 0.955, body.height * 0.955
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        p.rotate(body.angle)
        if body.facing < 0:
            p.scale(-1, 1)
        bob = (
            abs(math.sin(age * (9 if state == State.WALK else 14)))
            if state in (State.WALK, State.RUN)
            else 0
        )
        p.translate(0, (body.height - h) / 2 - bob * h * 0.018)
        pic = art.select(self.mood, state, age, level, self.until_blink < 0)
        if state in (State.TALK, State.WAVE):
            pic = self.gesture.render(
                pic,
                age,
                h * p.device().devicePixelRatioF(),
                self.mood == Emotion.CALM or state == State.WAVE,
            )
        if self.prev_state != state:
            self.outgoing = self.last_picture
            self.pose_fade = 0.0 if self.outgoing else 1.0
            self.prev_state = state
        if self.pose_fade < 1 and self.outgoing:
            self.draw_frame(p, self.outgoing, w, h, state, age)
        p.setOpacity(self.pose_fade)
        if self.fade < 1:
            old = art.select(self.old, state, age, level, self.until_blink < 0)
            self.draw_frame(p, old, w, h, state, age)
            p.setOpacity(self.pose_fade * self.fade)
        self.draw_frame(p, pic, w, h, state, age)
        p.setOpacity(1)
        self.last_picture = pic
