"""The phone app's cherry blossom: it costs no touches, asks for no frames while it is meant to hold still,
and stays faint enough to read over.

    %LOCALAPPDATA%\\GrabbitBuild\\venv\\Scripts\\python.exe tests\\test_phone_blossom.py

Kivy runs for real, in a hidden window.
"""

import importlib
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'android'), str(ROOT / 'app')]
for name, value in (('KIVY_NO_ARGS', '1'), ('KIVY_NO_CONSOLELOG', '1'), ('KIVY_NO_FILELOG', '1'),
                    ('KIVY_METRICS_DENSITY', '1'), ('KCFG_GRAPHICS_WINDOW_STATE', 'hidden')):
    os.environ.setdefault(name, value)
os.environ.setdefault('ANDROID_PRIVATE', tempfile.mkdtemp(prefix='grabbit-bloom-test-'))

from kivy.base import EventLoop  # noqa: E402
from kivy.core.image import Image as CoreImage  # noqa: E402
from kivy.core.window import Window  # noqa: E402
from kivy.graphics.context import get_context  # noqa: E402
from kivy.uix.button import Button  # noqa: E402

EventLoop.ensure_window()

from grabbit_mobile.ui import blossom, theme  # noqa: E402

HERE = ROOT / 'android' / 'grabbit_mobile' / 'ui'


def run(seconds: float):
    until = time.perf_counter() + seconds
    while time.perf_counter() < until:
        EventLoop.idle()
        time.sleep(0.002)


def positions(flower):
    return list(flower._mesh.vertices)


class Touch:
    """Enough of a touch for a widget to be asked whether it takes it."""

    def __init__(self, x, y):
        self.x, self.y, self.pos = x, y, (x, y)


class BlossomTest(unittest.TestCase):
    def setUp(self):
        blossom._motion = None
        blossom.frame_was_mine()
        self.flower = blossom.Blossom(size_hint=(None, None), size=(412, 892))
        Window.add_widget(self.flower)
        self.flips = 0
        self.ticks = 0
        tick = self.flower._tick

        def counted(dt):
            self.ticks += 1
            tick(dt)

        self.flower._tick = counted
        run(0.3)

    def tearDown(self):
        self.flower.stop()
        Window.unbind(on_flip=self._flip)
        for child in list(Window.children):
            Window.remove_widget(child)
        run(0.05)

    def _flip(self, *_):
        self.flips += 1

    def count_frames(self, seconds):
        Window.bind(on_flip=self._flip)
        self.flips = self.ticks = 0
        run(seconds)
        Window.unbind(on_flip=self._flip)
        return self.flips

    def test_it_takes_no_touch_even_disabled(self):
        for disabled in (False, True):
            self.flower.disabled = disabled
            touch = Touch(200, 400)
            for handler in (self.flower.on_touch_down, self.flower.on_touch_move, self.flower.on_touch_up):
                self.assertFalse(handler(touch))

    def test_a_button_under_it_in_the_stack_is_still_asked(self):
        Window.remove_widget(self.flower)
        button = Button(size_hint=(None, None), size=(412, 892))
        asked = []
        button.on_touch_down = lambda touch: asked.append(touch) or True
        Window.add_widget(button)
        Window.add_widget(self.flower)          # on top of it
        touch = Touch(200, 400)
        self.assertTrue(any(child.on_touch_down(touch) for child in Window.children))
        self.assertEqual(asked, [touch])

    def test_nothing_runs_before_start(self):
        self.assertIsNone(self.flower._event)
        self.count_frames(0.4)
        self.assertEqual((self.ticks, self.flips), (0, 0))

    def test_falling_draws_at_most_thirty_times_a_second(self):
        self.flower.start()
        self.count_frames(1.0)
        self.assertGreater(self.ticks, 10)
        self.assertLessEqual(self.ticks, 31)
        self.assertGreater(self.flips, 10)

    def test_stop_ends_the_clock_event_and_the_frames(self):
        self.flower.start()
        run(0.2)
        self.flower.stop()
        self.assertIsNone(self.flower._event)
        run(0.2)                                # what was already owed
        self.count_frames(0.5)
        self.assertEqual((self.ticks, self.flips), (0, 0))

    def test_busy_holds_still_and_goes_on_without_a_jump(self):
        self.flower.start()
        run(0.2)
        self.flower.set_busy(True)
        self.assertIsNone(self.flower._event)
        held = positions(self.flower)
        run(0.2)
        self.count_frames(0.8)
        self.assertEqual((self.ticks, self.flips), (0, 0))
        self.assertEqual(positions(self.flower), held)
        self.flower.set_busy(False)
        run(0.05)                               # at most two steps
        after = positions(self.flower)
        # The middle of each petal, not its corners: those turn.
        for i in range(blossom.COUNT):
            moved = sum(after[16 * i + 1 + 4 * k] - held[16 * i + 1 + 4 * k] for k in range(4)) / 4
            if abs(moved) < 500:                # not one that came in again over the top
                self.assertLess(abs(moved), 5)

    def test_a_long_frame_is_not_leapt_over(self):
        before = [petal.y for petal in self.flower._petals]
        self.flower._tick(5.0)
        for old, petal in zip(before, self.flower._petals):
            if petal.y > old:
                self.assertLess((petal.y - old) * 892, 4)

    def test_busy_then_stop_then_start_leaves_one_event(self):
        self.flower.start()
        self.flower.start()
        self.flower.set_busy(True)
        self.flower.stop()
        self.flower.set_busy(False)
        self.assertIsNone(self.flower._event)   # still stopped
        self.flower.start()
        self.assertIsNotNone(self.flower._event)

    def test_with_animations_removed_everything_is_still_and_drawn(self):
        with mock.patch.object(blossom, '_animator_scale', return_value=0.0) as asked:
            blossom._motion = None
            self.flower.start()
            self.flower.set_busy(True)
            self.flower.set_busy(False)
            self.assertEqual(asked.call_count, 1)       # read once
        self.assertIsNone(self.flower._event)
        self.count_frames(0.4)
        self.assertEqual((self.ticks, self.flips), (0, 0))
        self.assertIsNotNone(self.flower._flower.texture)
        self.assertEqual(len(positions(self.flower)), 16 * blossom.COUNT)

    def test_off_a_phone_things_move(self):
        self.assertTrue(blossom.motion_on())

    def test_the_petals_frames_are_told_apart_once(self):
        self.assertFalse(blossom.frame_was_mine())
        self.flower._tick(1 / 30)
        self.assertTrue(blossom.frame_was_mine())
        self.assertFalse(blossom.frame_was_mine())

    def assert_within(self, width, height):
        v = positions(self.flower)
        # The room past an edge, the sway, and a petal turned corner outward.
        room = self.flower._room() + blossom._SWAY + blossom.PETAL * self.flower._cell
        xs, ys = v[0::4], v[1::4]
        self.assertGreaterEqual(min(xs), -room)
        self.assertLessEqual(max(xs), width + room)
        self.assertGreaterEqual(min(ys), -room)
        self.assertLessEqual(max(ys), height + room)

    def quads(self):
        v = positions(self.flower)
        return [(v[16 * i:16 * i + 16:4], v[16 * i + 1:16 * i + 17:4]) for i in range(blossom.COUNT)]

    def test_petals_stay_within_bounds_and_come_in_again_out_of_sight(self):
        def unseen(quad):
            xs, ys = quad
            return max(xs) <= 0 or min(xs) >= 412 or max(ys) <= 0 or min(ys) >= 892

        over = across = 0
        for _ in range(9000):                   # five minutes of falling
            before = self.quads()
            self.flower._tick(1 / 30)
            self.assert_within(412, 892)
            for old, new in zip(before, self.quads()):
                down = sum(new[1]) / 4 - sum(old[1]) / 4
                aside = sum(new[0]) / 4 - sum(old[0]) / 4
                if down > 100 or abs(aside) > 100:  # it came in again
                    over += down > 100
                    across += abs(aside) > 100 and down <= 100
                    self.assertTrue(unseen(old) and unseen(new), (old, new))
        self.assertGreater(over, blossom.COUNT)
        self.assertGreater(across, 0)

    def test_the_flower_keeps_its_corner_through_resizing_and_rotation(self):
        for width, height in ((412, 892), (892, 412), (320, 640), (412, 500)):
            self.flower.size = width, height
            w, h = self.flower._flower.size
            x, y = self.flower._flower.pos
            self.assertAlmostEqual(x + w, width, delta=1)
            self.assertAlmostEqual(y + h, height, delta=1)
            self.assertLessEqual(w, 0.8 * width + 1)
            self.assertLessEqual(h, 0.6 * height + 1)
            self.assertAlmostEqual(w / h, 250 / 290)
            self.flower._tick(0.1)
            self.assert_within(width, height)
        self.flower.size = 0, 0                 # before it is laid out

    def test_a_pixel_of_the_art_is_whole_screen_pixels(self):
        with mock.patch.object(blossom, 'dp', lambda value: value * 2.625):
            self.flower.size = 1080, 2340
            self.assertEqual(self.flower._cell, 3.0)

    def test_dark_and_light_have_their_own_pictures(self):
        self.assertEqual(self.flower.dark, theme.DARK)
        self.flower.set_dark(True)
        dark = self.flower._flower.texture.pixels
        self.flower.set_dark(False)
        self.assertNotEqual(self.flower._flower.texture.pixels, dark)
        self.flower.set_dark()
        self.assertEqual(self.flower.dark, theme.DARK)

    def test_the_pictures_come_back_after_the_gl_context_is_lost(self):
        flower, petals = self.flower._flower.texture, self.flower._mesh.texture
        before = flower.pixels, petals.pixels
        get_context().reload()
        run(0.1)
        self.assertEqual((flower.pixels, petals.pixels), before)
        self.assertEqual((flower.mag_filter, petals.mag_filter), ('nearest', 'nearest'))

    def test_the_assets_are_small(self):
        files = [HERE / f'{what}_{mode}.png' for what in ('blossom', 'petals') for mode in ('light', 'dark')]
        total = sum(path.stat().st_size for path in files)
        self.assertLess(total, 40_000)
        flower, petals = self.flower._flower.texture, self.flower._mesh.texture
        self.assertEqual(tuple(flower.size), blossom.ART)
        self.assertEqual(tuple(petals.size), (blossom.PETAL * blossom.KINDS, blossom.PETAL))
        memory = sum(t.width * t.height * 4 for t in (flower, petals))
        print(f'\n  files {total} bytes; textures in use {memory / 1024:.0f} KB')
        self.assertLess(memory, 300 * 1024)

    def test_the_cost_of_one_step(self):
        self.flower.start()
        self.flower.stop()
        step = blossom.Blossom._tick
        times = []
        for _ in range(2000):
            began = time.perf_counter()
            step(self.flower, 1 / 30)
            times.append(time.perf_counter() - began)
        times.sort()
        median, high = times[len(times) // 2] * 1e6, times[int(len(times) * 0.99)] * 1e6
        print(f'\n  one step on this PC: median {median:.0f} us, 99th {high:.0f} us')
        self.assertLess(median, 1000)


def _lum(rgb):
    return sum(w * theme._linear(c) for w, c in zip((0.2126, 0.7152, 0.0722), rgb))


def _contrast(a, b):
    low, high = sorted((_lum(a), _lum(b)))
    return (high + 0.05) / (low + 0.05)


class ContrastTest(unittest.TestCase):
    """Every colour of the pictures is opaque or nothing, and dim and body text read on each at 4.5:1
    or better - so they do however the petals lie over the flower."""

    def tearDown(self):
        os.environ.pop('GRABBIT_THEME', None)
        importlib.reload(theme)

    def test_text_reads_over_every_colour(self):
        for mode in ('light', 'dark'):
            os.environ['GRABBIT_THEME'] = mode
            importlib.reload(theme)
            self.assertEqual(theme.DARK, mode == 'dark')
            colours = set()
            for what in ('blossom', 'petals'):
                data = CoreImage(str(HERE / f'{what}_{mode}.png'), keep_data=True, nocache=True)
                pixels = data.texture.pixels
                for i in range(0, len(pixels), 4):
                    r, g, b, a = pixels[i:i + 4]
                    self.assertIn(a, (0, 255))
                    if a:
                        colours.add((r / 255, g / 255, b / 255))
            body = min(_contrast(theme.ON_SURFACE, c) for c in colours)
            dim = min(_contrast(theme.ON_SURFACE_VARIANT, c) for c in colours)
            print(f'\n  {mode}: body text {body:.2f}:1, dim text {dim:.2f}:1 at the strongest '
                  f'(plain page: {_contrast(theme.ON_SURFACE, theme.SURFACE):.2f}:1, '
                  f'{_contrast(theme.ON_SURFACE_VARIANT, theme.SURFACE):.2f}:1)')
            self.assertGreaterEqual(body, 4.5)
            self.assertGreaterEqual(dim, 4.5)


if __name__ == '__main__':
    unittest.main()
