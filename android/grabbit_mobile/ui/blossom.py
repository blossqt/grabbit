"""The suite's cherry blossom on the phone: Grabbit's weeping cherry, still, in the top right corner,
and a few petals falling past it.

It lies under the app's contents and never takes a touch. Its pictures are plain PNGs beside this file
(build/blossoms/phone.py makes them), faint enough that the dim text reads over them at 4.5:1 or better:
blossom_light/dark.png is the flower, and petals_light/dark.png three petals side by side, tips up.

The motion, for a native app to repeat:

- A pixel of the art is 1.25 dp (whole screen pixels); the flower is 250 x 290 of them, its top right
  corner on the screen's. Smaller where that would pass 80% of the width or 60% of the height.
- 8 petals, moved at most 30 times a second; each square is 13 art pixels, times 0.8 to 1.15.
- Each falls 16 to 30 dp/s and drifts left 4 to 10 dp/s, swaying 5 to 12 dp to each side over 3.2 to
  6.4 s and leaning up to 35 degrees with the sway.
- It turns end over end once in 2.6 to 5 s: its width is the cosine of that turn, never under a quarter.
- Below the foot it comes in again over the top, anywhere across; past the left edge, in at the right.
- With Android's animations removed, everything is still.
"""

import logging
import math
import os
import random

from kivy.clock import Clock
from kivy.core.image import Image as CoreImage
from kivy.graphics import Color, Mesh, Rectangle
from kivy.metrics import dp
from kivy.uix.widget import Widget

from grabbit_mobile.ui import theme

log = logging.getLogger(__name__)

COUNT = 8
RATE = 30                   # the most updates a second
ART = (250, 290)            # art px: the flower's picture
PETAL = 13                  # art px: a petal's square
KINDS = 3                   # petals side by side in their picture
CELL = 1.25                 # dp: an art pixel
_SWAY = 12                  # dp: the widest sway
_HERE = os.path.dirname(os.path.abspath(__file__))

_motion = None              # whether anything may move, once asked
_drew = False               # the petals moved since the last frame


def _animator_scale() -> float:
    """Android's Settings.Global.ANIMATOR_DURATION_SCALE: 0 with 'Remove animations' on. 1 off a phone."""
    try:
        from jnius import JavaClass, JavaStaticMethod, MetaJavaClass, autoclass
    except ImportError:
        return 1.0
    try:
        # Declared, not looked up: pyjnius would read all of Settings.Global first.
        class Global(JavaClass, metaclass=MetaJavaClass):
            __javaclass__ = 'android/provider/Settings$Global'
            getFloat = JavaStaticMethod('(Landroid/content/ContentResolver;Ljava/lang/String;F)F')

        activity = autoclass('org.kivy.android.PythonActivity').mActivity
        return Global.getFloat(activity.getContentResolver(), 'animator_duration_scale', 1.0)
    except Exception:
        log.exception('could not read whether animations are removed')
        return 1.0


def motion_on() -> bool:
    global _motion
    if _motion is None:
        _motion = _animator_scale() != 0
    return _motion


def frame_was_mine() -> bool:
    """True once after the petals moved: for motion's frame pace, which need not speed up for them."""
    global _drew
    mine, _drew = _drew, False
    return mine


class _Petal:
    def __init__(self, index: int, chance: random.Random):
        self.kind = index % KINDS
        self.size = chance.uniform(0.8, 1.15)
        self.x = chance.random()                        # across, as a share of the width and its room
        self.y = (index + chance.random()) / COUNT      # down, likewise: spread over it from the start
        self.fall = chance.uniform(16, 30)              # dp/s
        self.drift = chance.uniform(4, 10)              # dp/s to the left
        self.sway = chance.uniform(5, _SWAY)            # dp
        self.swing = chance.uniform(0, math.tau)
        self.swings = math.tau / chance.uniform(3.2, 6.4)     # radians/s
        self.turn = chance.uniform(0, math.tau)
        self.turns = math.tau / chance.uniform(2.6, 5) * chance.choice((-1, 1))
        self.lean = chance.uniform(0, math.tau)


class Blossom(Widget):
    """start() lets the petals fall and stop() ends that, for an app that is paused; set_busy(True) holds
    them where they are while a list is scrolled or a page lies over them."""

    def __init__(self, **kwargs):
        kwargs.setdefault('size_hint', (1, 1))
        super().__init__(**kwargs)
        self._chance = random.Random(12)
        self._petals = [_Petal(i, self._chance) for i in range(COUNT)]
        self._vertices = [0.0] * (16 * COUNT)           # x, y, u, v of four corners each
        self._uv = [(0.0, 0.0, 1.0, 1.0)] * KINDS
        self._cell = 1.0
        self._event = None
        self._running = self._busy = False
        with self.canvas:
            Color(1, 1, 1, 1)
            self._flower = Rectangle(size=(0, 0))
            self._mesh = Mesh(mode='triangles',
                              indices=[4 * i + k for i in range(COUNT) for k in (0, 1, 2, 2, 3, 0)])
        self.set_dark()
        self.fbind('pos', self._place)
        self.fbind('size', self._place)
        self._place()

    # ---------------------------------------------------------------- when they move
    def start(self):
        self._running = True
        self._schedule()

    def stop(self):
        self._running = False
        self._schedule()

    def set_busy(self, busy: bool):
        self._busy = bool(busy)
        self._schedule()

    def _schedule(self):
        wanted = self._running and not self._busy and motion_on()
        if wanted and self._event is None:
            # A new event's first step is only the time since now: no jump after a rest.
            self._event = Clock.schedule_interval(self._tick, 1 / RATE)
        elif not wanted and self._event is not None:
            self._event.cancel()
            self._event = None

    def _tick(self, dt):
        global _drew
        dt = min(dt, 0.1)                               # after a long frame: no leap
        room = self._room()
        across, down = self.width + 2 * room, self.height + 2 * room
        for petal in self._petals:
            petal.y += dp(petal.fall) * dt / down
            petal.x = (petal.x - dp(petal.drift) * dt / across) % 1.0
            petal.swing += petal.swings * dt
            petal.turn += petal.turns * dt
            if petal.y >= 1.0:
                petal.y %= 1.0
                petal.x = self._chance.random()
        self._move()
        _drew = True

    # ---------------------------------------------------------------- where they are
    def set_dark(self, dark=None):
        """The pictures for a dark page or a light one; with nothing said, as the app is (theme.DARK)."""
        self.dark = theme.DARK if dark is None else bool(dark)
        name = 'dark' if self.dark else 'light'
        flower = self._texture(f'blossom_{name}.png')
        petals = self._texture(f'petals_{name}.png')
        self._flower.texture = flower
        self._mesh.texture = petals
        # A picture's own coordinates run from its foot or its head, as it was loaded.
        u0, v0, u1, _, _, v1 = petals.tex_coords[:6]
        self._uv = [(u0 + (u1 - u0) * i / KINDS, v0, u0 + (u1 - u0) * (i + 1) / KINDS, v1) for i in range(KINDS)]
        self._move()

    def _texture(self, name: str):
        """Kivy reads it again by itself if Android drops the GL context."""
        texture = CoreImage(os.path.join(_HERE, name)).texture
        self._sharpen(texture)
        texture.add_reload_observer(self._sharpen)
        return texture

    def _sharpen(self, texture):
        texture.mag_filter = texture.min_filter = 'nearest'     # pixel art

    def _room(self) -> float:
        """How far past an edge a petal is out of sight, however it sways."""
        return PETAL * self._cell * 1.15 + dp(_SWAY)

    def _place(self, *_):
        cell = min(dp(CELL), 0.8 * self.width / ART[0], 0.6 * self.height / ART[1])
        self._cell = float(int(cell)) if cell >= 2 else max(0.0, cell)
        width, height = ART[0] * self._cell, ART[1] * self._cell
        self._flower.pos = round(self.right - width), round(self.top - height)
        self._flower.size = width, height
        self._move()

    def _move(self):
        """Each petal's four corners, written into the one list the mesh is made from."""
        room = self._room()
        across, down = self.width + 2 * room, self.height + 2 * room
        left, top = self.x - room, self.top + room
        vertices, at = self._vertices, 0
        for petal in self._petals:
            swing = math.sin(petal.swing)
            x = left + petal.x * across + dp(petal.sway) * swing
            y = top - petal.y * down
            face = math.cos(petal.turn)
            half = PETAL * self._cell * petal.size / 2
            wide = half * (math.copysign(0.25, face) if abs(face) < 0.25 else face)
            angle = petal.lean + 0.6 * swing            # 35 degrees
            cos, sin = math.cos(angle), math.sin(angle)
            ax, ay, bx, by = wide * cos, wide * sin, -half * sin, half * cos
            u0, v0, u1, v1 = self._uv[petal.kind]
            vertices[at] = x - ax - bx
            vertices[at + 1] = y - ay - by
            vertices[at + 2] = u0
            vertices[at + 3] = v0
            vertices[at + 4] = x + ax - bx
            vertices[at + 5] = y + ay - by
            vertices[at + 6] = u1
            vertices[at + 7] = v0
            vertices[at + 8] = x + ax + bx
            vertices[at + 9] = y + ay + by
            vertices[at + 10] = u1
            vertices[at + 11] = v1
            vertices[at + 12] = x - ax + bx
            vertices[at + 13] = y - ay + by
            vertices[at + 14] = u0
            vertices[at + 15] = v1
            at += 16
        self._mesh.vertices = vertices

    # ---------------------------------------------------------------- never a touch
    def on_touch_down(self, touch):
        return False

    def on_touch_move(self, touch):
        return False

    def on_touch_up(self, touch):
        return False
