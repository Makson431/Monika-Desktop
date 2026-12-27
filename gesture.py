from functools import lru_cache
from math import cos, exp, pi, sin

from PIL import Image
from PySide6.QtCore import Qt
from PySide6.QtGui import QImage, QPixmap


@lru_cache(maxsize=128)
def gesture_mesh(width, height, phase, raised, head=None):
    """Обратная деформация: плавный жест руки и кивок на непрерывной сетке."""
    wave = sin(phase * pi / 12) if phase >= 0 else 0
    nod = sin(phase * pi / 12 + 0.6) if phase >= 0 else 0

    def source(x, y):
        u, v = x / width, y / height
        # Нулевая деформация по контуру удерживает всю исходную иллюстрацию в кадре.
        edge = min(1, max(0, min(u, 1 - u, v, 1 - v) * 16))
        if head:
            # Единое вращение лица вокруг шеи. Переход к неподвижным плечам ниже подбородка.
            cx, cy, tilt = head
            anchor_x, anchor_y = width * cx, height * cy
            angle = tilt * pi / 180 * edge * min(1., max(0., (cy + .10 - v) / .20))
            dx, dy = x - anchor_x, y - anchor_y
            x = anchor_x + dx * cos(angle) - dy * sin(angle)
            y = anchor_y + dx * sin(angle) + dy * cos(angle)
        upper = exp(-(((u - 0.58) / 0.39) ** 2) - ((v - 0.32) / 0.29) ** 2)
        hand_x = 0.20 if raised else 0.43
        hand_y = 0.65 if raised else 0.77
        hand = exp(-(((u - hand_x) / 0.22) ** 2) - ((v - hand_y) / 0.25) ** 2)
        return (
            x - edge * (nod * width * 0.006 * upper + wave * width * 0.008 * hand),
            y - edge * (nod * height * 0.004 * upper - wave * height * 0.018 * hand),
        )

    mesh = []
    for j in range(8):
        top, bottom = round(j * height / 8), round((j + 1) * height / 8)
        for i in range(8):
            left, right = round(i * width / 8), round((i + 1) * width / 8)
            corners = [
                source(left, top),
                source(left, bottom),
                source(right, bottom),
                source(right, top),
            ]
            mesh.append(
                (
                    (left, top, right, bottom),
                    tuple(v for point in corners for v in point),
                )
            )
    return mesh


class Gesture:
    def __init__(self):
        self.inputs = {}
        self.previous = None
        self.out = None

    def render(self, pix, age, height, raised, head=None, moving=True):
        # Кэш ограничен даже при произвольной последовательности кадров и эмоций.
        scale = min(720, max(240, int(height) // 16 * 16))
        key = (pix.cacheKey(), scale)
        img = self.inputs.get(key)
        if img is None:
            q = (
                pix.toImage()
                .scaledToHeight(scale, Qt.TransformationMode.SmoothTransformation)
                .convertToFormat(QImage.Format.Format_RGBA8888)
            )
            img = Image.frombytes(
                "RGBA",
                (q.width(), q.height()),
                bytes(q.constBits()),
                "raw",
                "RGBA",
                q.bytesPerLine(),
            )
            if len(self.inputs) >= 12:
                self.inputs.pop(next(iter(self.inputs)))
            self.inputs[key] = img
        phase = int(age * 14) % 24 if moving else -1
        frame = (key, phase, raised, head)
        if self.previous != frame:
            out = img.transform(
                img.size,
                Image.Transform.MESH,
                gesture_mesh(*img.size, phase, raised, head),
                Image.Resampling.BILINEAR,
            )
            data = out.tobytes()
            self.out = QPixmap.fromImage(
                QImage(
                    data,
                    out.width,
                    out.height,
                    out.width * 4,
                    QImage.Format.Format_RGBA8888,
                )
            )
            self.previous = frame
        return self.out


# Кончики пальцев, ладонь, манжета и локоть на трёх различных кадрах Talk Update.
ARM_POINTS = (
    ((27, 329), (85, 310), (88, 359), (120, 388), (118, 405), (182, 499)),
    ((76, 317), (115, 314), (122, 370), (148, 407), (146, 431), (192, 501)),
    ((77, 276), (121, 268), (125, 334), (146, 367), (141, 389), (188, 494)),
    ((76, 317), (115, 314), (122, 370), (148, 407), (146, 431), (192, 501)),
)


def arm_patch(first, second, source_id, target_id, fraction):
    """Интерполирует ладонь и рукав. Голова и рот берутся из отдельных слоёв."""
    import numpy as np

    origin_y = 250
    width, height = 240, 262
    anchors = np.array(
        [
            (0, 250),
            (120, 250),
            (240, 250),
            (240, 360),
            (240, 512),
            (100, 512),
            (0, 512),
            (0, 397),
            (197, 316),
            (204, 356),
        ],
        dtype=float,
    )

    def points(index):
        return np.vstack([ARM_POINTS[index], anchors]) - [0, origin_y]

    a, b = points(source_id), points(target_id)
    mid = a + (b - a) * fraction
    xx, yy = np.meshgrid(
        np.linspace(0, width, 13).round(), np.linspace(0, height, 14).round()
    )
    grid = np.stack([xx, yy], axis=-1)
    dist = np.sum((grid[:, :, None, :] - mid) ** 2, axis=-1)
    weights = 1 / np.maximum(dist, 0.01) ** 1.7
    weights /= weights.sum(axis=2, keepdims=True)

    def warp(pix, landmarks):
        mapping = grid + np.einsum("ijk,kl->ijl", weights, landmarks - mid)
        mesh = []
        for j in range(len(yy) - 1):
            for i in range(len(xx[0]) - 1):
                box = (
                    int(xx[j, i]),
                    int(yy[j, i]),
                    int(xx[j, i + 1]),
                    int(yy[j + 1, i]),
                )
                quad = (
                    mapping[[j, j + 1, j + 1, j], [i, i, i + 1, i + 1]]
                    .flatten()
                    .tolist()
                )
                mesh.append((box, tuple(quad)))
        q = (
            pix.toImage()
            .copy(0, origin_y, width, height)
            .convertToFormat(QImage.Format.Format_RGBA8888)
        )
        img = Image.frombytes(
            "RGBA",
            (width, height),
            bytes(q.constBits()),
            "raw",
            "RGBA",
            q.bytesPerLine(),
        )
        return img.transform(
            img.size, Image.Transform.MESH, mesh, Image.Resampling.BILINEAR
        ).convert("RGBa")

    tween = Image.blend(warp(first, a), warp(second, b), fraction).convert("RGBA")
    return QImage(
        tween.tobytes(), width, height, width * 4, QImage.Format.Format_RGBA8888
    ).copy()
