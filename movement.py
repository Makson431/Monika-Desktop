from enum import StrEnum
from math import exp, sqrt, sin
from random import Random

from physics import GRAVITY, clamp


class State(StrEnum):
    IDLE = "IDLE"
    WALK = "WALK"
    RUN = "RUN"
    JUMP = "JUMP"
    FALL = "FALL"
    TRIP = "TRIP"
    GET_UP = "GET_UP"
    SIT = "SIT"
    SLEEP = "SLEEP"
    DRAG = "DRAG"
    THINK = "THINK"
    TALK = "TALK"
    WAVE = "WAVE"


class Movement:
    def __init__(self, body, seed=None):
        self.body = body
        self.rng = Random(seed)
        self.state = State.FALL
        self.age = self.inactive = self.look = 0.0
        self.duration = 3.0
        self.social = None
        self.seated = False
        self.autonomous = True
        self.preview = None

    def enter(self, state, duration=3.0):
        if self.state != state:
            self.age = 0.0
        self.state = state
        self.duration = duration

    def touch(self):
        self.inactive = 0.0
        if self.state == State.SLEEP:
            self.enter(State.IDLE)

    def trip(self):
        self.preview = None
        self.body.target = 0
        self.enter(State.TRIP, 0.87)
        self.age = 0.0

    def demonstrate(self, state):
        self.touch()
        self.preview = None
        b = self.body
        if state == State.TRIP:
            self.trip()
        elif state in (State.JUMP, State.FALL):
            b.support = None
            if state == State.JUMP:
                b.vy = -580
            else:
                b.feet -= 90
                b.vy = 0
            self.enter(state)
        else:
            if state == State.GET_UP:
                b.angle = b.facing * 77.0
            self.preview = state
            self.enter(state, 2.3)
            self.age = 0.0

    def _choose(self):
        b = self.body
        choice = self.rng.choices(
            [
                State.IDLE,
                State.SIT,
                State.WALK,
                State.RUN,
                State.JUMP,
                State.WAVE,
                State.TRIP,
            ],
            weights=[21, 19, 29, 11, 13, 5, 2],
        )[0]
        if choice == State.JUMP:
            # Выбираем видимую площадку и решаем уравнение баллистической дуги.
            targets = [
                p
                for p in b.ledges
                if p != b.support
                and -330 < p.y - b.feet < 400
                and p.left - 290 < b.x < p.right + 290
            ]
            if targets:
                dest = self.rng.choice(targets)
                dx = clamp(b.x, dest.left + 5, dest.right - 5) - b.x
                lift = max(420.0, sqrt(2 * GRAVITY * max(0, b.feet - dest.y + 18)))
                flight = (
                    lift + sqrt(max(0, lift * lift + 2 * GRAVITY * (dest.y - b.feet)))
                ) / GRAVITY
                b.jump(lift, dx / flight)
            else:
                b.jump(460, b.facing * 90)
        if choice in (State.WALK, State.RUN):
            b.facing = self.rng.choice([-1, 1])
        self.enter(choice, self.rng.uniform(1.4, 4.8) if choice != State.TRIP else 0.87)
        self.age = 0.0

    def update(self, dt, cursor_x):
        b = self.body
        self.inactive += dt
        self.age += dt
        self.look += (clamp((cursor_x - b.x) / 260, -1, 1) - self.look) * (
            1 - exp(-4 * dt)
        )
        if self.preview and self.age >= self.duration:
            self.preview = None
        if b.dragging:
            self.enter(State.DRAG)
        elif self.preview and self.age < self.duration:
            pass
        elif self.state == State.TRIP and self.age < self.duration:
            pass
        elif self.state == State.TRIP:
            self.enter(State.GET_UP, 0.95)
        elif self.state == State.GET_UP and self.age < self.duration:
            pass
        elif b.support is None:
            self.enter(State.JUMP if b.vy < 0 else State.FALL)
        elif self.social:
            self.enter(self.social)
        elif not self.autonomous:
            self.enter(State.SIT if self.seated else State.IDLE)
        elif self.inactive > 150:
            self.enter(State.SLEEP)
        elif self.state in (
            State.JUMP,
            State.FALL,
            State.DRAG,
            State.THINK,
            State.TALK,
            State.GET_UP,
        ):
            self.enter(State.SIT if b.support.key or self.seated else State.IDLE, 2.5)
        elif self.age >= self.duration:
            self._choose()
        s = self.state
        b.target = b.facing * {State.WALK: 68, State.RUN: 183}.get(s, 0)
        lean = {
            State.TRIP: 77 * b.facing,
            State.SLEEP: -9,
            State.THINK: -3,
            State.DRAG: clamp(b.vx * 0.015, -15, 15) + sin(self.age * 3) * 2,
            State.RUN: b.facing * 6,
            State.SIT: -3,
            State.WAVE: -3.8 + sin(self.age * 5) * 2.5,
        }.get(s, 0.0)
        b.goal_angle = lean + self.look * (
            1.4 if s in (State.IDLE, State.THINK, State.TALK) else 0
        )
        b.advance(dt)
