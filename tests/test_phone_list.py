"""The phone's download list: drawn once for a frame's news, only where something changed, with rows made
only near the screen - and picking, filters, scroll position and the states of an empty or troubled list.

    %LOCALAPPDATA%\\GrabbitBuild\\venv\\Scripts\\python.exe tests\\test_phone_list.py
    ... tests\\test_phone_list.py --bench              time the list with 5, 200 and 1000 downloads
    ... tests\\test_phone_list.py --bench --before REV  the same with the code of a git revision

Kivy runs for real, in a hidden window. The downloader is a stand-in.
"""

import io
import os
import shutil
import statistics
import subprocess
import sys
import tarfile
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve()
TREE = Path(os.environ.get('GRABBIT_TREE') or HERE.parents[1])
sys.path[:0] = [str(TREE / 'android'), str(TREE / 'app')]
os.environ.setdefault('ANDROID_PRIVATE', tempfile.mkdtemp(prefix='grabbit-list-'))
for name, value in (('KIVY_NO_ARGS', '1'), ('KIVY_NO_CONSOLELOG', '1'), ('KIVY_NO_FILELOG', '1'),
                    ('KIVY_METRICS_DENSITY', '1'), ('KCFG_GRAPHICS_WINDOW_STATE', 'hidden')):
    os.environ.setdefault(name, value)

from kivy.config import Config  # noqa: E402

Config.set('graphics', 'width', '412')
Config.set('graphics', 'height', '892')

from kivy.base import EventLoop  # noqa: E402
from kivy.clock import Clock  # noqa: E402
from kivy.core.window import Window  # noqa: E402
from kivy.input.motionevent import MotionEvent  # noqa: E402
from kivy.uix.modalview import ModalView  # noqa: E402

EventLoop.ensure_window()

import main as phone  # noqa: E402
from grabbit import updates  # noqa: E402
from grabbit.tasks import KIND_MEDIA, State, Task, TaskStore  # noqa: E402

NOW = 1_800_000_000.0


def task(number: int, state=None) -> Task:
    """Downloads as a long history has them: most of them done, a few under way. A higher number is newer."""
    if state is None:
        state = {3: State.DOWNLOADING, 7: State.PAUSED, 11: State.ERROR}.get(number % 40, State.COMPLETED)
    running = state == State.DOWNLOADING
    return Task(id=f't{number:05d}', kind=KIND_MEDIA, source=f'https://example.com/{number}',
                name=f'A clip with a fairly long name, number {number}.mp4', state=state,
                total=5_000_000, done=5_000_000 if state == State.COMPLETED else 2_000_000,
                down_speed=900_000 if running else 0, added_at=NOW + number,
                error='403 Forbidden' if state == State.ERROR else '', media={'quality': 'best'})


class Engine:
    count = 0

    def __init__(self, settings, on_change=None, **_):
        self.store = TaskStore()
        for number in range(Engine.count):
            self.store.add(task(number))
        self.on_change = on_change or (lambda: None)
        self.connected = self.running = True
        self.version, self.held, self.failing = '1.37.0', False, ''
        self.stats = {'download_speed': 900_000, 'upload_speed': 0}
        self.controls = self.context = None
        self.launched = 0
        self.analyzed = []

    def launch(self):
        self.launched += 1

    def analyze_link(self, url, on_done):
        self.analyzed.append((url, on_done))

    def pause(self, ids):
        self.on_change()

    resume = pause

    def remove(self, ids, delete_files=False):
        for task_id in ids:
            self.store.remove(task_id)
        self.on_change()

    def set_active(self, active):
        pass

    def settings_changed(self):
        pass

    def expect(self, title):
        pass

    def shutdown(self):
        pass


def frames(count=3, seconds=0.0):
    began = time.perf_counter()
    done = 0
    while done < count or time.perf_counter() - began < seconds:
        EventLoop.idle()
        done += 1
        if seconds:
            time.sleep(0.005)


def until(condition, seconds=5.0):
    """Frames until something is so - however long each takes on a busy machine - or the time is up."""
    began = time.perf_counter()
    while not condition() and time.perf_counter() - began < seconds:
        EventLoop.idle()
        time.sleep(0.005)


def start(count: int):
    """The app with this many downloads, on screen and laid out."""
    Engine.count = count
    with mock.patch.object(phone, 'RemoteEngine', Engine), \
            mock.patch.object(updates, 'check', lambda *a, **k: updates.Check('1.0')):
        app = phone.GrabbitApp()
        app._start_engine = lambda: None
        app.check_for_updates = lambda *a, **k: None
        root = app.build()
    Window.add_widget(root)
    app.shell = root
    return app


def stop(app):
    blossom = getattr(app, 'blossom', None)
    if blossom is not None:
        blossom.stop()
    for child in list(Window.children):
        Window.remove_widget(child)
        if isinstance(child, ModalView):
            child._is_open = False
    tick = getattr(app, '_tick', None)
    if tick is not None:
        Clock.unschedule(tick)
    Window.unbind(on_keyboard=app._on_key)
    Window.funbind('children', app._after_closing)
    frames(2)


class Tap(MotionEvent):
    """A touch, made the way the mouse provider makes one."""

    def depack(self, args):
        self.is_touch = True
        self.sx, self.sy = args[0], args[1]
        self.profile = ['pos']
        super().depack(args)


def finger(widget, held=0.0, slide=0.0):
    """A finger on a widget: a tap, a long press with held, a drag upwards with slide."""
    x, y = widget.to_window(*widget.center)
    touch = Tap('test', 1, [x / Window.width, y / Window.height], is_touch=True, type_id='touch')
    EventLoop.post_dispatch_input('begin', touch)
    EventLoop.idle()
    for step in range(1, 9 if slide else 1):
        touch.move([x / Window.width, (y + slide * step / 8) / Window.height])
        EventLoop.post_dispatch_input('update', touch)
        EventLoop.idle()
    if held:
        frames(1, held)
    touch.update_time_end()
    EventLoop.post_dispatch_input('end', touch)
    frames(3)


def press(widget):
    """A finger coming down on a widget, and staying there."""
    x, y = widget.to_window(*widget.center)
    touch = Tap('test', 1, [x / Window.width, y / Window.height], is_touch=True, type_id='touch')
    EventLoop.post_dispatch_input('begin', touch)
    EventLoop.idle()
    return touch


def lift(touch):
    touch.update_time_end()
    EventLoop.post_dispatch_input('end', touch)
    frames(3, 0.1)


class App(unittest.TestCase):
    count = 200

    def setUp(self):
        self.app = start(self.count)
        self.addCleanup(stop, self.app)
        frames(4)

    def seen(self):
        """(id, height up the window of its top edge) for the rows on screen, top first."""
        app = self.app
        bottom = app.scroll.to_window(app.scroll.x, app.scroll.y)[1]
        top = bottom + app.scroll.height
        found = []
        for task_id, row in app._rows.items():
            y = row.to_window(row.x, row.y)[1]
            if y + row.height > bottom + 1 and y < top - 1:
                found.append((task_id, round(y + row.height)))
        return sorted(found, key=lambda pair: -pair[1])

    def scroll_to(self, scroll_y):
        self.app.scroll.scroll_y = scroll_y
        frames(3)


class Windowed(App):
    count = 1000

    def test_only_rows_near_the_screen_are_made_and_the_height_is_all_of_them(self):
        app = self.app
        self.assertEqual(len(app.list.order), 1000)
        self.assertLess(len(app._rows), 30)
        self.assertEqual(app.list.height, 1000 * 104 - 8)
        self.assertEqual(self.seen()[0][0], 't00999', 'newest at the top')

    def test_scrolled_anywhere_the_rows_are_the_right_ones_in_the_right_places(self):
        app = self.app
        for place in (0.5, 0.0, 0.73, 1.0):
            self.scroll_to(place)
            shown = self.seen()
            first = app.list.order.index(shown[0][0])
            self.assertEqual([i for i, _ in shown], app.list.order[first:first + len(shown)])
            self.assertLessEqual({a[1] - b[1] for a, b in zip(shown, shown[1:])}, {103, 104, 105})
            for task_id, _ in shown:
                self.assertEqual(app._rows[task_id].title.text, app.engine.store.get(task_id).name)
            self.assertLess(len(app.list.children), 30)
        self.assertEqual(self.seen()[0][0], 't00999')

    def test_a_finger_scrolls_it_and_the_rows_follow(self):
        before = self.seen()[0][0]
        finger(self.app.scroll, slide=300)
        # Checked once the fling is over: a hard one stretches past an end before it settles.
        effect = self.app.scroll.effect_y
        until(lambda: not effect.velocity and not effect.overscroll, 20)
        frames()
        self.assertTrue(self.seen(), 'there are rows where the list came to rest')
        self.assertNotEqual(self.seen()[0][0], before, (self.app.scroll.scroll_y, self.app.list._at, effect.value))
        self.assertTrue(all(self.app._rows[i].title.text for i, _ in self.seen()))

    def test_select_all_takes_every_match_made_into_a_row_or_not(self):
        app = self.app
        app.start_choosing('t00999')
        app.choose_all()
        self.assertEqual(len(app.chosen), 1000)
        self.assertEqual(app.chosen_label.text, '1000 selected')
        self.assertEqual(app.choose_all_button.text, 'Deselect')
        self.scroll_to(0.0)
        self.assertEqual(app._rows['t00000'].glyph._kind, 'chosen')
        app.choose_all()
        self.assertFalse(app.choosing)

    def test_select_all_under_a_filter_is_the_filters_matches(self):
        app = self.app
        app._choose_status('completed')
        frames()
        app.start_choosing(app.list.order[0])
        app.choose_all()
        wanted = {t.id for t in app.engine.store if t.state == State.COMPLETED}
        self.assertEqual(app.chosen, wanted)
        self.assertGreater(len(wanted), len(app._rows))

    def test_a_filter_lists_its_matches_from_the_top_and_counts_them(self):
        app = self.app
        self.scroll_to(0.3)
        app._choose_status('error')
        frames()
        errored = sorted((t.id for t in app.engine.store if t.state == State.ERROR), reverse=True)
        self.assertEqual(app.list.order, errored)
        self.assertEqual(app.scroll.scroll_y, 1.0)
        self.assertEqual(app._status_chips['error'].text, f'Errored  {len(errored)}')
        self.assertEqual(app._status_chips['all'].text, 'All  1000')
        app._choose_status('all')
        app._choose_kind('torrent')
        self.assertEqual(app.list.order, [])

    def test_a_filter_that_hides_the_picked_stops_picking(self):
        app = self.app
        app.start_choosing('t00999')
        app._choose_status('paused')
        self.assertFalse(app.choosing)


class Position(App):
    def test_a_row_added_above_leaves_what_is_on_screen_where_it_is(self):
        self.scroll_to(0.5)
        before = self.seen()
        self.app.engine.store.add(task(5000, State.QUEUED))
        self.app.refresh()
        frames()
        self.assertEqual(self.seen()[:3], before[:3])

    def test_a_row_removed_above_leaves_what_is_on_screen_where_it_is(self):
        self.scroll_to(0.5)
        before = self.seen()
        self.app.engine.store.remove('t00199')
        self.app.refresh()
        frames()
        self.assertEqual(self.seen()[:3], before[:3])

    def test_the_top_row_on_screen_removed_leaves_the_ones_after_it_where_they_were(self):
        self.scroll_to(0.5)
        before = self.seen()
        self.app.engine.store.remove(before[0][0])
        self.app.refresh()
        frames()
        self.assertIn(before[1], self.seen())

    def test_at_the_top_a_new_download_comes_into_view(self):
        self.app.engine.store.add(task(5000, State.QUEUED))
        self.app.refresh()
        until(lambda: self.app._rows['t05000'].opacity == 1)
        self.assertEqual(self.seen()[0][0], 't05000')
        self.assertEqual(self.app._rows['t05000'].opacity, 1, 'faded in')


class Changes(App):
    count = 30

    def watch(self):
        """Count what is done to the rows there are."""
        self.touched = []
        for task_id, row in self.app._rows.items():
            for widget, name in ((row.glyph, 'show'), (row.bar, 'show'), (row, '_arrange'), (row, 'set_fill')):
                real = getattr(widget, name)
                setattr(widget, name, lambda *a, real=real, i=task_id, **k: (self.touched.append(i), real(*a, **k)))
        self.moved = []
        for name in ('add_widget', 'remove_widget', 'clear_widgets'):
            real = getattr(self.app.list, name)
            setattr(self.app.list, name,
                    lambda *a, real=real, n=name, **k: (self.moved.append(n), real(*a, **k)))

    def test_nothing_changed_nothing_touched(self):
        self.watch()
        for _ in range(3):
            self.app.refresh()
        self.assertEqual((self.touched, self.moved), ([], []))

    def test_one_download_moving_on_touches_its_row_only(self):
        self.watch()
        self.app.engine.store.get('t00027').done += 1_000_000
        self.app.engine.store.get('t00027').state = State.DOWNLOADING
        self.app.refresh()
        self.assertEqual(set(self.touched), {'t00027'})
        self.assertEqual(self.moved, [])

    def test_an_arrival_and_a_removal_touch_only_their_own_rows(self):
        self.watch()
        self.app.engine.store.add(task(5000, State.QUEUED))
        self.app.engine.store.remove('t00028')
        self.app.refresh()
        # The row of the one that went is given to the one that came; no other is touched.
        self.assertLessEqual(set(self.touched), {'t00028'})
        self.assertNotIn('clear_widgets', self.moved)
        self.assertLessEqual(len(self.moved), 2)

    def test_many_notices_in_one_frame_draw_it_once(self):
        with mock.patch.object(self.app, 'refresh') as refresh:
            for _ in range(50):
                self.app.engine.on_change()
                self.app._schedule_refresh()
            frames(2)
            self.assertEqual(refresh.call_count, 1)

    def test_a_tap_that_also_brings_news_draws_it_once(self):
        frames(2)
        with mock.patch.object(self.app.list, 'set_order', wraps=self.app.list.set_order) as drawn:
            self.app.engine.on_change()
            self.app.refresh()
            frames(3)
            self.assertEqual(drawn.call_count, 1)

    def test_the_tick_leaves_alone_what_news_has_just_drawn(self):
        self.app.refresh()
        with mock.patch.object(self.app, 'refresh') as refresh:
            self.app._tick()
            refresh.assert_not_called()
            self.app._refreshed -= phone.STALE
            self.app._tick()
            refresh.assert_called_once()

    def test_the_graph_takes_one_sample_a_tick_and_none_for_a_redraw(self):
        with mock.patch.object(self.app.history, 'push', wraps=self.app.history.push) as push:
            for _ in range(5):
                self.app.refresh()
            push.assert_not_called()
            self.app._tick()
            push.assert_called_once_with(900_000, 0)


class Built(App):
    count = 6

    def test_what_is_hidden_is_not_made_until_needed(self):
        app = self.app
        self.assertIsNone(app.graph)
        self.assertIsNone(app.choose_bar)
        self.assertIsNone(app.choose_actions)
        self.assertIsNone(app.update_banner)
        app._tick()
        app.show_graph(True)
        frames(2, 0.5)
        self.assertEqual(app.graph.history.of('').latest, (900_000, 0), 'it has what went before')
        self.assertEqual(app.graph.history.of('t00003').latest, (900_000, 0))
        self.assertEqual(app.graph.history.of('t00001').peak, 0)
        app.show_graph(False)

    def test_the_list_is_there_before_the_first_frame(self):
        app = start(4)
        self.addCleanup(stop, app)
        self.assertEqual(len(app._rows), 4)


class Picking(App):
    count = 40

    def test_holding_a_row_picks_it_and_a_tap_picks_another(self):
        app = self.app
        first, second = app.list.order[1], app.list.order[2]
        finger(app._rows[first].title, held=0.8)
        self.assertTrue(app.choosing)
        self.assertEqual(app.chosen, {first})
        finger(app._rows[second].title)
        self.assertEqual(app.chosen, {first, second})
        finger(app._rows[second].detail)
        self.assertEqual(app.chosen, {first})

    def test_a_row_given_to_another_download_keeps_nothing_of_the_last(self):
        app = self.app
        plain = app._rows['t00038']._fill
        app.select_task('t00039')
        chosen = app._rows['t00039']._fill
        self.assertNotEqual(chosen, plain)
        self.scroll_to(0.0)
        self.assertNotIn('t00039', app._rows)
        for row in app._rows.values():
            self.assertEqual((row._fill, tuple(row._fill_color.rgba), row.opacity), (plain, plain, 1))
        self.scroll_to(1.0)
        self.assertEqual(app._rows['t00039']._fill, chosen)


class States(App):
    count = 0

    def said(self):
        app = self.app
        self.assertIs(app.notice.parent, app.list_slot)
        return app.notice.title.text

    def test_empty_and_starting(self):
        app = self.app
        self.assertEqual(self.said(), 'No downloads')
        app.engine.connected = app.engine.running = False
        app.refresh()
        self.assertEqual(self.said(), 'Starting the downloader…')
        app.engine.connected = app.engine.running = True
        app.engine.store.add(task(1))
        app.refresh()
        frames()
        self.assertIsNone(app.notice.parent)
        self.assertIs(app.scroll.parent, app.list_slot)
        self.assertEqual(len(app._rows), 1)

    def test_a_filter_with_nothing_in_it_offers_to_clear_it(self):
        app = self.app
        app.engine.store.add(task(1, State.COMPLETED))
        app._choose_status('paused')
        frames(3, 0.3)
        self.assertEqual(self.said(), 'No downloads match this filter')
        self.assertEqual(app.notice.button.text, 'Clear filter')
        self.assertGreaterEqual(app.notice.button.height, 48)
        finger(app.notice.button)
        self.assertEqual((app.status_filter, app.kind_filter), ('all', 'all'))
        self.assertIs(app.scroll.parent, app.list_slot)

    def test_trouble_is_said_above_the_list_with_retry(self):
        app = self.app
        app.engine.store.add(task(1))
        app.engine.failing = 'The downloader is not responding. Grabbit is trying again.'
        app.engine.on_change()
        frames(3, 0.3)
        self.assertIs(app.trouble.parent, app.list_slot)
        self.assertEqual(app.trouble.label.text, app.engine.failing)
        self.assertGreater(app.trouble.y, app.scroll.y)
        self.assertGreaterEqual(app.trouble.retry.height, 48)
        finger(app.trouble.retry)
        self.assertEqual(app.engine.launched, 1)
        app.engine.failing = ''
        app.refresh()
        self.assertIsNone(app.trouble.parent)


class Pressed(App):
    """A finger is on a row when the list changes under it: nothing is done to the download that
    has its place now."""

    count = 40
    ACTIONS = ('select_task', 'open_task', 'toggle_task', 'confirm_remove', 'share_tasks',
               'open_details', 'start_choosing', 'toggle_chosen')

    def setUp(self):
        self.calls, self.arrivals = [], 0
        for name in self.ACTIONS:
            def noted(app, *args, name=name):
                self.calls.append((name, args))

            patch = mock.patch.object(phone.GrabbitApp, name, noted)
            patch.start()
            self.addCleanup(patch.stop)
        super().setUp()

    def top(self, state):
        """The download at the top of the list, in this state."""
        task_id = self.app.list.order[0]
        self.app.engine.store.get(task_id).state = state
        self.app.refresh()
        frames()
        return task_id, self.app._rows[task_id]

    def replace(self, task_id, new=True):
        """The download leaves the list - and, with new, another arrives in its place."""
        self.app.engine.store.remove(task_id)
        if new:
            self.arrivals += 1          # never the id of one that went before
            self.app.engine.store.add(task(4999 + self.arrivals, State.PAUSED))
        self.app.refresh()

    def test_lifting_from_a_row_whose_download_has_gone_does_nothing(self):
        for name, state in (('title', State.PAUSED), ('detail', State.PAUSED), ('title', State.COMPLETED),
                            ('toggle_button', State.PAUSED), ('share_button', State.COMPLETED),
                            ('details_button', State.PAUSED), ('remove_button', State.PAUSED)):
            for held in (0.4, 0.0):     # handed on to the row, and still with the list
                for new in (True, False):
                    with self.subTest(button=name, state=state, held=held, new=new):
                        stop(self.app)
                        self.app = start(self.count)
                        self.addCleanup(stop, self.app)
                        frames(4)
                        task_id, row = self.top(state)
                        self.calls.clear()
                        touch = press(getattr(row, name))
                        if held:
                            frames(1, held)
                        self.replace(task_id, new)
                        frames(2)
                        lift(touch)
                        self.assertEqual(self.calls, [])

    def test_a_row_taken_from_under_a_finger_is_not_given_to_another_download(self):
        task_id, row = self.top(State.PAUSED)
        touch = press(row.toggle_button)
        frames(1, 0.4)
        self.replace(task_id)
        frames()
        self.assertIsNot(self.app._rows['t05000'], row)
        self.assertNotIn(row, self.app.list._spare)
        lift(touch)

    def test_a_rest_on_a_row_whose_download_has_gone_picks_nothing(self):
        for held in (0.3, 0.0):
            with self.subTest(held=held):
                task_id = self.app.list.order[0]
                self.calls.clear()
                touch = press(self.app._rows[task_id].title)
                if held:
                    frames(1, held)
                self.app.engine.store.remove(task_id)
                self.app.refresh()
                frames(1, 0.8)
                lift(touch)
                self.assertEqual(self.calls, [])

    def test_picking_a_tap_on_a_row_whose_download_has_gone_picks_nothing(self):
        app = self.app
        app.choose_bar, app.choose_actions = app._build_choose_bar(), app._build_choose_actions()
        app.choosing, app.chosen = True, {app.list.order[3]}
        app.refresh()
        frames()
        for held in (0.3, 0.0):
            with self.subTest(held=held):
                task_id = app.list.order[0]
                self.calls.clear()
                touch = press(app._rows[task_id].title)
                if held:
                    frames(1, held)
                self.replace(task_id)
                frames(2)
                lift(touch)
                self.assertEqual(self.calls, [])

    def test_a_pause_button_that_became_something_else_under_the_finger_does_nothing(self):
        for held in (0.4, 0.0):
            with self.subTest(held=held):
                task_id, row = self.top(State.DOWNLOADING)
                self.calls.clear()
                touch = press(row.toggle_button)
                if held:
                    frames(1, held)
                self.app.engine.store.get(task_id).state = State.PAUSED      # pause is now play
                self.app.refresh()
                lift(touch)
                self.assertEqual(self.calls, [])

    def test_a_tap_on_a_row_that_stayed_still_acts(self):
        task_id, row = self.top(State.PAUSED)
        self.calls.clear()
        finger(row.toggle_button)
        finger(row.remove_button, held=0.3)
        self.assertEqual(self.calls, [('toggle_task', (task_id,)), ('confirm_remove', (task_id,))])

    def test_a_row_given_another_download_shows_no_glow_of_the_last(self):
        task_id, row = self.top(State.PAUSED)
        ripples = [row.ripple] + [button.ripple for button in (row.toggle_button, row.share_button,
                                                              row.details_button, row.remove_button)]
        for effect in ripples:
            effect.press(row.center)
        until(lambda: all(effect.glow == 1 for effect in ripples))
        ripples[1].release()            # one already fading, the others still lit
        self.replace(task_id)
        self.assertIs(self.app._rows['t05000'], row, 'the row is used again')
        self.assertEqual([effect.glow for effect in ripples], [0] * len(ripples))
        frames(3, 0.2)
        self.assertEqual([effect.glow for effect in ripples], [0] * len(ripples))


class Fling(App):
    count = 1000

    def fling(self):
        self.scroll_to(0.6)
        effect = self.app.scroll.effect_y
        finger(self.app.scroll, slide=300)
        self.assertTrue(effect.velocity, 'still moving')
        return effect

    def test_a_filter_chosen_during_a_fling_stays_at_the_top(self):
        effect = self.fling()
        self.app._choose_status('completed')
        frames(5, 0.5)
        self.assertEqual(self.app.scroll.scroll_y, 1.0)
        self.assertEqual(effect.velocity, 0)
        self.assertEqual(self.seen()[0][0], self.app.list.order[0])

    def test_news_during_a_fling_does_not_stop_it(self):
        effect = self.fling()
        self.app.engine.store.add(task(5000, State.QUEUED))
        self.app.refresh()
        self.assertTrue(effect.velocity)


class Moved(App):
    """What appears around the list leaves the rows on screen where they were."""

    count = 100

    def stays(self, change):
        before = dict(self.seen())
        change()
        frames(5, 0.3)
        after = self.seen()
        self.assertGreater(len(after), 2)
        for task_id, y in after:
            if task_id in before:
                self.assertLessEqual(abs(y - before[task_id]), 1, task_id)
        self.assertTrue(set(before) & {task_id for task_id, _ in after})

    def trouble(self, text):
        self.app.engine.failing = text
        self.app.refresh()

    def test_trouble_coming_and_going(self):
        self.scroll_to(0.5)
        self.stays(lambda: self.trouble('The downloader is not responding.'))
        self.stays(lambda: self.trouble(''))

    def test_the_update_banner_coming_and_going(self):
        self.scroll_to(0.5)
        answer = mock.Mock(available=True, latest='99.0')
        self.stays(lambda: self.app.show_update(answer))
        self.stays(lambda: self.app.show_update(None))

    def test_the_buttons_for_what_is_picked(self):
        self.scroll_to(0.5)
        self.stays(lambda: self.app.start_choosing(self.seen()[2][0]))
        self.stays(self.app.stop_choosing)

    def test_at_the_top_it_stays_at_the_top(self):
        self.trouble('The downloader is not responding.')
        frames(5, 0.3)
        self.assertEqual(self.app.scroll.scroll_y, 1.0)
        self.assertEqual(self.seen()[0][0], self.app.list.order[0])


class Updating(App):
    count = 3

    def test_no_banner_while_that_update_is_downloading(self):
        app = self.app
        answer = mock.Mock(available=True, latest='99.0', error='')
        release = threading.Event()
        self.addCleanup(release.set)

        def download(*_):
            release.wait(10)
            raise updates.UpdateError('The download failed. Try again.')

        with mock.patch.object(updates, 'download', download):
            app.show_update(answer)
            app._get_update()
            app._on_update_checked(answer, manual=False)
            self.assertIsNone(app.update_banner.parent)
            app._on_update_checked(answer, manual=True)
            self.assertIsNone(app.update_banner.parent)
            release.set()
            until(lambda: not app._updating)
        self.assertIs(app.update_banner.parent, app.update_slot, 'it failed: offered again')


class Around(App):
    count = 100

    def test_the_blossom_rests_while_a_list_moves_and_under_a_page(self):
        app = self.app
        until(lambda: not app._scrolling)
        with mock.patch.object(app.blossom, 'set_busy') as busy:
            app.scroll.scroll_y = 0.5
            busy.assert_called_once_with(True)
            until(lambda: busy.call_count == 2)
            busy.assert_called_with(False)
            page = ModalView()
            page.open(animation=False)
            until(lambda: busy.call_count == 3)
            busy.assert_called_with(True)
            page.dismiss(animation=False)
            until(lambda: busy.call_count == 4)
            busy.assert_called_with(False)

    def test_the_blossom_starts_on_screen_stops_off_it_and_starts_again(self):
        with mock.patch.object(self.app.blossom, 'stop') as halt, \
                mock.patch.object(self.app.blossom, 'start') as go:
            self.app._on_screen()
            go.assert_called_once()
            self.app.on_pause()
            halt.assert_called_once()
            self.app.on_resume()
            self.assertEqual(go.call_count, 2)

    def test_retry_on_the_link_page_reads_the_same_link_again(self):
        made = {}

        class Page:
            def __init__(self, url, settings, on_retry=None, **kwargs):
                made['retry'], self.shown = on_retry, []

            def bind(self, **kwargs):
                pass

            def open(self):
                pass

            def when_settled(self, then):
                then()

            def show(self, result):
                self.shown.append(result)

        with mock.patch.object(phone, 'ChoosePage', Page):
            self.app.inspect('https://example.com/a.mp4')
        page = self.app.page
        made['retry'](page)
        self.assertEqual([url for url, _ in self.app.engine.analyzed], ['https://example.com/a.mp4'] * 2)
        self.app.engine.analyzed[1][1]('answer')
        frames()
        self.assertEqual(page.shown, ['answer'])
        self.app.page = None


# ------------------------------------------------------------------ timing
def timed(work) -> tuple:
    """Milliseconds for the work alone, and with the frame that shows it."""
    began = time.perf_counter()
    work()
    worked = time.perf_counter()
    EventLoop.idle()
    return (worked - began) * 1000, (time.perf_counter() - began) * 1000


def middle(times) -> str:
    alone, framed = (statistics.median(column) for column in zip(*times))
    return f'{alone:8.2f} /{framed:8.1f}'


def bench():
    print('Milliseconds, the work alone / with the frame after it. A desktop, not a phone.')
    print(f'{"downloads":>9}' + ''.join(f'  {name:>18}' for name in
                                        ('open', 'no change', 'progress', 'new one', 'filter')))
    warm = start(5)                             # fonts and first textures are not the list's cost
    warm.refresh()
    frames(5)
    stop(warm)
    for count in (5, 200, 1000):
        made = {}

        def opened():
            made['app'] = app = start(count)
            app.refresh()                       # the old code made its rows at its first tick

        first = [timed(opened)]
        app = made['app']
        frames(10, 0.5)
        quiet = [timed(app.refresh) for _ in range(15)]

        def move_on():
            for one in app.engine.store:
                if one.state == State.DOWNLOADING:
                    one.done += 100_000
                    one.down_speed += 10_000
            app.refresh()

        progress = [timed(move_on) for _ in range(15)]
        arrivals = []
        for number in range(5):
            app.engine.store.add(task(10_000 + number, State.QUEUED))
            arrivals.append(timed(app.refresh))
        filters = []
        for key in ('completed', 'all', 'paused', 'all'):
            filters.append(timed(lambda: app._choose_status(key)))
            frames(3)
        print(f'{count:>9}' + ''.join(f'  {middle(times)}' for times in
                                      (first, quiet, progress, arrivals, filters)), flush=True)
        stop(app)


def bench_revision(revision: str) -> int:
    """The same timing with the phone code as it was at a revision, unpacked into a folder of its own."""
    folder = tempfile.mkdtemp(prefix='grabbit-before-')
    try:
        archive = subprocess.run(['git', '-C', str(HERE.parents[1]), 'archive', revision, 'android', 'app'],
                                 capture_output=True, check=True).stdout
        with tarfile.open(fileobj=io.BytesIO(archive)) as packed:
            packed.extractall(folder, filter='data')
        environment = dict(os.environ, GRABBIT_TREE=folder, ANDROID_PRIVATE=os.path.join(folder, 'data'))
        os.makedirs(environment['ANDROID_PRIVATE'])
        return subprocess.run([sys.executable, str(HERE), '--bench'], env=environment).returncode
    finally:
        shutil.rmtree(folder, ignore_errors=True)


if __name__ == '__main__':
    if '--before' in sys.argv:
        code = bench_revision(sys.argv[sys.argv.index('--before') + 1])
    elif '--bench' in sys.argv:
        bench()
        code = 0
    else:
        result = unittest.main(testRunner=unittest.TextTestRunner(stream=sys.stdout, verbosity=1), exit=False)
        code = 0 if result.result.wasSuccessful() else 1
    sys.stdout.flush()
    os._exit(code)
