"""The phone app's lists: a tap acts as the finger lifts, what a resting finger is on looks pressed,
and a scroll is never a tap.

    %LOCALAPPDATA%\\GrabbitBuild\\venv\\Scripts\\python.exe tests\\test_phone_taps.py

Kivy runs for real, in a hidden window, and the touches go in where the phone's do: through the event
loop, which hands a touch to whatever grabbed it too. Window.dispatch alone would leave that half out.
"""

import os
import sys
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'android'), str(ROOT / 'app')]
for name, value in (('KIVY_NO_ARGS', '1'), ('KIVY_NO_CONSOLELOG', '1'), ('KIVY_NO_FILELOG', '1'),
                    ('KIVY_METRICS_DENSITY', '1'), ('KCFG_GRAPHICS_WINDOW_STATE', 'hidden')):
    os.environ.setdefault(name, value)

from kivy.base import EventLoop  # noqa: E402
from kivy.clock import Clock  # noqa: E402
from kivy.core.window import Window  # noqa: E402
from kivy.input.motionevent import MotionEvent  # noqa: E402
from kivy.uix.behaviors import ButtonBehavior  # noqa: E402
from kivy.uix.boxlayout import BoxLayout  # noqa: E402
from kivy.uix.widget import Widget  # noqa: E402

EventLoop.ensure_window()
if Window not in EventLoop.event_listeners:
    EventLoop.add_event_listener(Window)

from grabbit.tasks import State, Task  # noqa: E402
from grabbit_mobile.ui import motion  # noqa: E402
from grabbit_mobile.ui.blossom import Blossom  # noqa: E402
from grabbit_mobile.ui.motion import ripple  # noqa: E402
from grabbit_mobile.ui.rows import TaskRow  # noqa: E402
from grabbit_mobile.ui.scrolling import TouchScroll  # noqa: E402

# A frame or two on a desktop; far under the fifth of a second Kivy waits.
AT_ONCE = 0.05


def frames(seconds=0.0):
    began = time.perf_counter()
    while True:
        EventLoop.idle()
        if time.perf_counter() - began >= seconds:
            return
        time.sleep(0.005)


def faded(effect, seconds=5.0):
    """Frames until a ripple has gone. A frame can take long enough to show that
    a set wait ends before the fade has been given its time."""
    began = time.perf_counter()
    while effect.glow and time.perf_counter() - began < seconds:
        frames(0.02)


class Finger(MotionEvent):
    count = 0

    def depack(self, args):
        self.is_touch = True
        self.profile = ['pos']
        self.sx, self.sy = args
        super().depack(args)

    @staticmethod
    def _at(x, y):
        return x / (Window.width - 1.0), y / (Window.height - 1.0)

    @classmethod
    def down(cls, pos):
        Finger.count += 1
        touch = cls('test', Finger.count, cls._at(*pos), is_touch=True)
        touch.where = pos
        EventLoop.post_dispatch_input('begin', touch)
        return touch

    def to(self, x, y):
        self.where = (x, y)
        self.move(self._at(x, y))
        EventLoop.post_dispatch_input('update', self)

    def drag(self, dx, dy, steps=8):
        x, y = self.where
        for step in range(1, steps + 1):
            self.to(x + dx * step / steps, y + dy * step / steps)
            frames(0.008)

    def up(self):
        self.update_time_end()
        EventLoop.post_dispatch_input('end', self)


class TapTarget(ButtonBehavior, Widget):
    """Not called Button: Kivy styles widgets by class name."""

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.pressed, self.released = [], []
        self.ripple = ripple(self)

    def on_press(self):
        self.pressed.append(time.perf_counter())

    def on_release(self):
        self.released.append(time.perf_counter())


class Listener(Widget):
    """A download's card as far as touches go: it hears the finger without
    grabbing it, and counts a rest as a long press."""

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.downs, self.ups = [], []

    def on_touch_down(self, touch):
        if self.collide_point(*touch.pos):
            self.downs.append(touch)

    def on_touch_up(self, touch):
        if touch in self.downs:
            self.ups.append(time.perf_counter())


class Dragged(Widget):
    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.moves = 0

    def on_touch_down(self, touch):
        if self.collide_point(*touch.pos):
            touch.grab(self)
            return True

    def on_touch_move(self, touch):
        if touch.grab_current is self:
            self.moves += 1
            return True


class Taps(unittest.TestCase):
    def setUp(self):
        self.scroll = TouchScroll(size_hint=(None, None), size=(400, 600), pos=(0, 0))
        self.column = BoxLayout(orientation='vertical', size_hint_y=None, height=2000)
        self.buttons = [TapTarget(size_hint_y=None, height=100) for _ in range(16)]
        for button in self.buttons:
            self.column.add_widget(button)
        self.card = Listener(size_hint_y=None, height=100)
        self.slider = Dragged(size_hint_y=None, height=100)
        self.strip = TouchScroll(size_hint_y=None, height=100, do_scroll_y=False)
        row = BoxLayout(size_hint_x=None, width=1200)
        self.chips = [TapTarget(size_hint_x=None, width=200) for _ in range(6)]
        for chip in self.chips:
            row.add_widget(chip)
        self.strip.add_widget(row)
        # From the top: a card, a slider, a strip, then the buttons.
        for index, widget in enumerate((self.card, self.slider, self.strip)):
            self.column.add_widget(widget, index=len(self.column.children))
        self.column.height = 1900
        self.scroll.add_widget(self.column)
        Window.add_widget(self.scroll)
        frames(0.1)

    def tearDown(self):
        Window.remove_widget(self.scroll)
        frames(0.05)

    def where(self, widget):
        x, y = widget.to_window(*widget.center)
        return min(x, 100), y

    @property
    def button(self):
        return self.buttons[0]

    def presses(self):
        return sum(len(b.pressed) for b in self.buttons + self.chips)

    def releases(self):
        return sum(len(b.released) for b in self.buttons + self.chips)

    def test_a_tap_is_one_press_and_one_release_at_once(self):
        touch = Finger.down(self.where(self.button))
        frames(0.02)
        lifted = time.perf_counter()
        touch.up()
        frames(0.4)
        self.assertEqual((len(self.button.pressed), len(self.button.released)), (1, 1))
        self.assertLess(self.button.released[0] - lifted, AT_ONCE)
        self.assertEqual(self.button.state, 'normal')

    def test_a_card_hears_the_finger_lift_at_once(self):
        touch = Finger.down(self.where(self.card))
        frames(0.02)
        lifted = time.perf_counter()
        touch.up()
        frames(0.4)
        self.assertEqual(len(self.card.ups), 1)
        self.assertLess(self.card.ups[0] - lifted, AT_ONCE)

    def test_a_resting_finger_shows_as_pressed_before_the_list_lets_go(self):
        touch = Finger.down(self.where(self.button))
        frames(0.02)
        self.assertEqual(self.button.ripple.glow, 0)
        frames(0.15)
        self.assertGreater(self.button.ripple.glow, 0)
        self.assertEqual(self.presses(), 0, 'it may still be a scroll')
        frames(0.2)
        self.assertEqual(len(self.button.pressed), 1)
        touch.up()
        faded(self.button.ripple)
        self.assertEqual((len(self.button.released), self.button.ripple.glow), (1, 0))

    def test_a_quick_tap_still_shows(self):
        touch = Finger.down(self.where(self.button))
        touch.up()
        seen = 0
        for _ in range(20):
            frames(0.01)
            seen = max(seen, self.button.ripple.glow)
        self.assertGreater(seen, 0.6)
        faded(self.button.ripple)
        self.assertEqual(self.button.ripple.glow, 0)

    def test_a_scroll_is_not_a_tap(self):
        for rest in (0.0, 0.15):
            self.scroll.scroll_y = 1
            frames(0.05)
            touch = Finger.down((100, 150))
            frames(rest)
            touch.drag(0, 120)
            touch.up()
            frames(0.3)
            self.assertLess(self.scroll.scroll_y, 1)
            self.assertEqual((self.presses(), self.releases()), (0, 0), f"rest {rest}: {self.scroll.effect_y.velocity}")
            self.assertEqual([b.ripple._pressed for b in self.buttons], [False] * 16)
            self.scroll.effect_y.velocity = 0

    def test_the_tap_that_stops_a_flung_list_presses_nothing(self):
        touch = Finger.down((100, 50))
        touch.drag(0, 250, steps=5)
        touch.up()
        frames(0.03)
        self.assertGreater(abs(self.scroll.effect_y.velocity), 100)
        stop = Finger.down((100, 200))
        frames(0.4)
        stop.up()
        frames(0.3)
        self.assertEqual((self.presses(), self.releases()), (0, 0))
        stopped = self.scroll.scroll_y
        frames(0.1)
        self.assertEqual(self.scroll.scroll_y, stopped)
        tap = Finger.down((100, 200))
        tap.up()
        frames(0.1)
        self.assertEqual(self.releases(), 1, 'the next tap is an ordinary one')

    def test_two_quick_taps(self):
        for _ in range(2):
            touch = Finger.down(self.where(self.button))
            frames(0.01)
            touch.up()
            frames(0.01)
        frames(0.4)
        self.assertEqual((len(self.button.pressed), len(self.button.released)), (2, 2))

    def test_two_fingers(self):
        first, second = self.buttons[0], self.buttons[1]
        one = Finger.down(self.where(first))
        frames(0.01)
        two = Finger.down(self.where(second))
        frames(0.01)
        one.up()
        frames(0.01)
        two.up()
        frames(0.4)
        for button in (first, second):
            self.assertEqual((len(button.pressed), len(button.released)), (1, 1))
            self.assertEqual(button.state, 'normal')

    def test_a_long_rest_reaches_the_card_once_with_its_own_start_time(self):
        began = time.time()
        touch = Finger.down(self.where(self.card))
        frames(0.6)
        self.assertEqual(self.card.downs, [touch])
        self.assertLess(abs(touch.time_start - began), 0.05)
        touch.up()
        frames(0.3)
        self.assertEqual(len(self.card.ups), 1)

    def test_a_strip_inside_the_list(self):
        chip = self.chips[0]
        touch = Finger.down(self.where(chip))
        frames(0.15)
        self.assertGreater(chip.ripple.glow, 0)
        lifted = time.perf_counter()
        touch.up()
        frames(0.4)
        self.assertEqual((len(chip.pressed), len(chip.released)), (1, 1))
        self.assertLess(chip.released[0] - lifted, AT_ONCE)
        swipe = Finger.down(self.where(chip))
        swipe.drag(-80, 0)
        swipe.up()
        frames(0.4)
        self.assertGreater(self.strip.scroll_x, 0)
        self.assertEqual((self.presses(), self.releases()), (1, 1))

    def test_a_swipe_up_a_sideways_strip_is_not_a_tap(self):
        touch = Finger.down(self.where(self.chips[0]))
        touch.drag(0, 36, steps=4)         # still on the chip
        touch.up()
        frames(0.4)
        self.assertEqual((self.presses(), self.releases()), (0, 0))

    def test_a_slider_in_the_list_keeps_its_drag(self):
        x, y = self.where(self.slider)
        touch = Finger.down((x, y))
        frames(0.35)                        # past the list's own wait
        touch.drag(100, 0)
        touch.up()
        frames(0.3)
        self.assertGreater(self.slider.moves, 0)
        self.assertEqual(self.scroll.scroll_y, 1)

    def test_a_touch_that_never_ends_leaves_the_next_tap_working(self):
        lost = Finger.down(self.where(self.buttons[1]))
        frames(0.4)                         # the window is paused: no finger-up
        tap = Finger.down(self.where(self.button))
        tap.up()
        frames(0.4)
        self.assertEqual((len(self.button.pressed), len(self.button.released)), (1, 1))
        lost.to(100, -50)                   # Android's cancel, when it does come
        lost.up()
        frames(0.6)
        self.assertEqual(len(self.buttons[1].released), 0)
        self.assertEqual(self.buttons[1].state, 'normal')

    def add_row(self):
        """A download's own card, at the top of the list."""
        row = TaskRow()
        self.column.add_widget(row, index=len(self.column.children))
        self.column.height += row.height
        row.show(Task(id='one', name='A download', state=State.DOWNLOADING))
        frames(0.3)
        return row

    def test_a_rest_on_a_rows_words_shows_on_the_row(self):
        row = self.add_row()
        for words in (row.title, row.detail):
            touch = Finger.down(words.to_window(*words.center))
            frames(0.17)
            self.assertGreater(row.ripple.glow, 0)
            touch.up()
            faded(row.ripple)
            self.assertEqual((row.ripple._pressed, row.ripple.glow), (False, 0))

    def test_a_row_moved_from_under_a_resting_finger_does_not_stay_lit(self):
        row = self.add_row()
        touch = Finger.down(row.glyph.to_window(*row.glyph.center))
        frames(0.13)
        self.assertTrue(row.ripple._pressed)
        # Something comes in above it before the list lets go of the touch.
        gap = Widget(size_hint_y=None, height=row.height + 9)
        self.column.add_widget(gap, index=len(self.column.children))
        self.column.height += gap.height
        frames(0.25)
        self.assertFalse(row.ripple._pressed)
        touch.up()
        faded(row.ripple)
        self.assertEqual(row.ripple.glow, 0)

    def test_a_row_moved_just_before_a_tap_lifts_does_not_stay_lit(self):
        row = self.add_row()
        touch = Finger.down(row.glyph.to_window(*row.glyph.center))
        frames(0.13)
        gap = Widget(size_hint_y=None, height=row.height + 9)
        self.column.add_widget(gap, index=len(self.column.children))
        self.column.height += gap.height
        frames(0.02)
        touch.up()
        faded(row.ripple)
        self.assertEqual((row.ripple._pressed, row.ripple.glow), (False, 0))

    def test_falling_petals_leave_the_frame_rate_at_rest(self):
        motion.pace(120)
        petals = Blossom(size_hint=(None, None), size=(400, 600))
        Window.add_widget(petals)
        self.addCleanup(Window.remove_widget, petals)
        self.addCleanup(petals.stop)
        petals.start()
        frames(1.5)                         # past the list's own first fade and the rest after it
        rates = set()
        for _ in range(30):
            frames(0.01)
            rates.add(Clock._max_fps)
        self.assertEqual(rates, {60.0})
        # A press animating, then a list being dragged, with the petals still falling.
        self.button.ripple.press(self.button.center)
        frames(0.06)
        self.assertEqual(Clock._max_fps, 240)
        self.button.ripple.release()
        frames(1.0)
        self.assertEqual(Clock._max_fps, 60.0)
        touch = Finger.down((100, 100))
        touch.drag(0, 200, steps=12)
        self.assertEqual(Clock._max_fps, 240)
        touch.up()


if __name__ == '__main__':
    unittest.main()
