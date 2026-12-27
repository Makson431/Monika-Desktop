from enum import StrEnum
from math import exp, sqrt, sin
from random import Random

from activity import Activity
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
        self.context = Activity()
        self.contextual = True
        self.stationary = False
        self.clock = self.music_until = self.use_until = 0.0
        self.task = self.manual = ""
        self.last_choice = None
        self.ready = {}
        self.variant = 0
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

    def use(self, name, duration=12):
        self.touch()
        self.manual = name
        self.use_until = self.clock + duration
        self.preview = None

    def _occupation(self):
        if self.contextual and self.context.fullscreen:
            return "quiet"
        if self.clock < self.use_until:
            return self.manual
        if not self.contextual:
            return ""
        c = self.context
        idle = self.inactive if c.idle is None else min(self.inactive, c.idle)
        night = c.hour < 7 or c.hour >= 23
        if idle >= (100 if night else 150):
            return "pillow"
        if c.music or self.clock < self.music_until or c.category == "music":
            return "headphones"
        if idle >= (35 if night else 60):
            return "book"
        if c.category == "ide":
            return "laptop"
        if c.category == "study":
            return "book"
        if c.category == "video":
            return "quiet"
        return ""

    def _choose(self):
        b = self.body
        # Сначала учитываем опору, близость края и активное окно. Случайность
        # влияет только на разрешение близких по приоритету вариантов.
        edge = min(b.x - b.support.left, b.support.right - b.x)
        on_window = bool(b.support.key)
        if self.contextual:
            scores = {State.IDLE: 3, State.SIT: 6 if on_window else 3,
                      State.WALK: 5 if not on_window else 2, State.RUN: 2 if edge > 220 else 0,
                      State.JUMP: 4 if len(b.ledges) > 1 else 1,
                      State.WAVE: 4 if self.inactive < 4 else 0, State.TRIP: 0.3}
            if self.context.hour < 7 or self.context.hour >= 23:
                scores.update({State.SIT: 8, State.RUN: 0, State.TRIP: 0})
            for state in list(scores):
                if self.ready.get(state, 0) > self.clock or state == self.last_choice:
                    scores[state] = 0
            choice = self.rng.choices(list(scores), list(scores.values()))[0] if any(scores.values()) else State.IDLE
            self.last_choice = choice
            self.ready[choice] = self.clock + {
                State.TRIP: 150, State.WAVE: 40, State.RUN: 24, State.JUMP: 15
            }.get(choice, 4)
        else:
            choice = self.rng.choices(
                [State.IDLE, State.SIT, State.WALK, State.RUN, State.JUMP, State.WAVE, State.TRIP],
                weights=[21, 19, 29, 11, 13, 5, 2])[0]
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
                dest = min(targets, key=lambda p: (
                    p.key != self.context.window, abs(b.x - clamp(b.x, p.left, p.right)), abs(b.feet - p.y)
                )) if self.contextual else self.rng.choice(targets)
                dx = clamp(b.x, dest.left + 5, dest.right - 5) - b.x
                lift = max(420.0, sqrt(2 * GRAVITY * max(0, b.feet - dest.y + 18)))
                flight = (
                    lift + sqrt(max(0, lift * lift + 2 * GRAVITY * (dest.y - b.feet)))
                ) / GRAVITY
                b.jump(lift, dx / flight)
            else:
                b.jump(460, b.facing * 90)
        if choice in (State.WALK, State.RUN):
            b.facing = (1 if b.x < (b.support.left + b.support.right) / 2 else -1
                        ) if edge < 200 else self.rng.choice([-1, 1])
        self.enter(choice, self.rng.uniform(1.4, 4.8) if choice != State.TRIP else 0.87)
        self.age = 0.0

    def update(self, dt, cursor_x):
        b = self.body
        self.clock += dt
        self.inactive += dt
        previous_task = self.task
        self.task = ""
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
        elif not self.autonomous and self.clock >= self.use_until:
            self.enter(State.SIT if self.seated else State.IDLE)
        elif occupation := self._occupation():
            self.task = occupation
            if previous_task != occupation:
                self.age = 0
                self.variant = (self.variant + 1) % 3
            elif occupation != "pillow" and self.age >= 28:
                self.variant = (self.variant + 1) % 3
                self.age = 0.
            self.enter(State.SLEEP if occupation == "pillow" else State.SIT)
        elif previous_task or self.stationary:
            self.enter(State.SIT if self.seated else State.IDLE, 3)
        elif not self.contextual and self.inactive > 150:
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
            State.SIT: (-3, 1, -1.5)[self.variant] + (
                3.2 * sin(self.clock * 4.7) if self.task == "headphones" else 0),
            State.WAVE: -3.8 + sin(self.age * 5) * 2.5,
        }.get(s, 0.0)
        b.goal_angle = lean + self.look * (
            1.4 if s in (State.IDLE, State.THINK, State.TALK) else 0
        )
        b.advance(dt)
