from dataclasses import dataclass
from math import cos, exp, radians, sin

STEP = 1 / 120
GRAVITY = 1540.0


def clamp(value, low, high):
    return max(low, min(value, high))


@dataclass(frozen=True)
class Bounds:
    left: float
    top: float
    right: float
    bottom: float


@dataclass(frozen=True)
class Ledge:
    key: int
    left: float
    right: float
    y: float
    origin: float


def rotated_size(w, h, angle):
    a = radians(angle)
    return abs(w * cos(a)) + abs(h * sin(a)), abs(w * sin(a)) + abs(h * cos(a))


class Body:
    """x — центр, feet — низ охватывающего повёрнутый спрайт прямоугольника."""

    def __init__(self, area, x, feet):
        self.area = area
        self.x, self.feet = x, feet
        self.width, self.height = 170.0, 260.0
        self.vx = self.vy = self.angle = self.goal_angle = self.target = 0.0
        self.spin = self.bank = 0.0
        self.floor = Ledge(0, area.left, area.right, area.bottom, area.left)
        self.ledges = [self.floor]
        self.support = None
        self.dragging = False
        self.hit = 0.0
        self.facing = 1

    def world(self, area, ledges):
        self.area = area
        self.floor = Ledge(0, area.left, area.right, area.bottom, area.left)
        _, height = rotated_size(self.width, self.height, self.angle)
        self.ledges = [
            p
            for p in ledges
            if p.y - area.top >= height and p.y <= area.bottom
        ] + [self.floor]
        if self.support is not None:
            old = self.support
            self.support = None
            for p in self.ledges:
                x = self.x + p.origin - old.origin if p.key else self.x
                if p.key == old.key and p.left <= x <= p.right:
                    self.x, self.feet, self.support = x, p.y, p
                    break
        self.confine()

    def confine(self, size=None):
        w, h = size or rotated_size(self.width, self.height, self.angle)
        a = self.area
        left, right = a.left + w / 2, a.right - w / 2
        if self.x < left or self.x > right:
            self.vx *= -0.42
            self.facing = 1 if self.x < left else -1
            self.target = abs(self.target) * self.facing
        self.x = clamp(self.x, left, right)
        if self.feet < a.top + h and self.vy < 0:
            self.vy *= -0.24
        self.feet = clamp(self.feet, a.top + h, a.bottom)

    def jump(self, vy, vx=None):
        if self.support is None or self.dragging:
            return False
        self.support = None
        self.vy = -abs(vy)
        if vx is not None:
            self.vx = vx
        return True

    def release(self, vx, vy):
        self.dragging = False
        self.support = None
        self.vx, self.vy = clamp(vx, -1450, 1450), clamp(vy, -1250, 1250)
        self.spin = clamp(vx * 0.28, -320, 320)
        self.target = 0

    def advance(self, elapsed):
        self.bank += clamp(elapsed, 0.0, 0.25)
        while self.bank + 1e-10 >= STEP:
            self._step()
            self.bank -= STEP

    def _step(self):
        dt = STEP
        self.angle += (self.goal_angle - self.angle) * (1 - exp(-7 * dt))
        if self.dragging:
            self.confine()
            return
        if self.support is None:
            self.angle += self.spin * dt
            self.spin *= exp(-1.7 * dt)
        else:
            self.vx += (self.target - self.vx) * (1 - exp(-8 * dt))
        self.x += self.vx * dt
        size = rotated_size(self.width, self.height, self.angle)
        highest_feet = self.area.top + size[1]
        if self.support and (
            not self.support.left <= self.x <= self.support.right
            or self.support.y < highest_feet
        ):
            self.support = None
        if self.support is None:
            before = self.feet
            self.vy += GRAVITY * dt
            self.feet += self.vy * dt
            if self.vy >= 0:
                contacts = [
                    p
                    for p in self.ledges
                    if p.y >= highest_feet
                    and p.left <= self.x <= p.right
                    and before - 0.01 <= p.y <= self.feet + 0.01
                ]
                if contacts or self.feet >= self.area.bottom:
                    self.support = (
                        min(contacts, key=lambda p: p.y) if contacts else self.floor
                    )
                    self.feet = self.support.y
                    self.hit, self.vy, self.spin = self.vy, 0, 0
        self.confine(size)
