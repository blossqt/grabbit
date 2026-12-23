"""Grabbit for Android.

The desktop window, folded into one column: the same filters, the same
download list, the same speed graph and the same details, arranged for a thumb
instead of a mouse.
"""

import os
import re
import sys
import threading
import time

# When this file began running, for the start-up report (see _first_frame).
LAUNCHED = time.monotonic()

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), 'shared'))

if 'ANDROID_ARGUMENT' in os.environ:
    # Kivy's clock asks ctypes where the C library is as it loads, and on a
    # phone python-for-android answers that by asking Java for the app's
    # library folder - four Java classes read through pyjnius, a quarter of a
    # second before the window can open - to find a library every Android
    # process has already loaded. Name it straight away instead.
    import ctypes.util
    _find_library = ctypes.util.find_library
    ctypes.util.find_library = lambda name: 'libc.so' if name == 'c' else _find_library(name)

    # Each frame waits for the screen's next refresh as it is shown, so the
    # screen, not Kivy's clock, paces anything that moves (ui/motion.py).
    from kivy.config import Config
    Config.set('graphics', 'vsync', '1')

from kivy.app import App                                    # noqa: E402
from kivy.base import EventLoop                             # noqa: E402
from kivy.clock import Clock                                # noqa: E402
from kivy.core.window import Window                         # noqa: E402
from kivy.graphics import Color, Rectangle                  # noqa: E402
from kivy.logger import Logger                              # noqa: E402
from kivy.metrics import dp                                 # noqa: E402
from kivy.uix.boxlayout import BoxLayout                    # noqa: E402
from kivy.uix.floatlayout import FloatLayout                # noqa: E402
from kivy.uix.label import Label                            # noqa: E402
from kivy.uix.modalview import ModalView                    # noqa: E402
from kivy.uix.widget import Widget                          # noqa: E402
from kivy.utils import platform                             # noqa: E402

from grabbit import APP_VERSION, updates                    # noqa: E402
from grabbit.settings import Settings                       # noqa: E402
from grabbit.tasks import (KIND_IMAGE, KIND_MEDIA, RUNNING_STATES,  # noqa: E402
                           State)
from grabbit.util import human_speed                        # noqa: E402
from grabbit_mobile import paths                            # noqa: E402
from grabbit_mobile.files import finished, finished_files   # noqa: E402
from grabbit_mobile.remote import RemoteEngine              # noqa: E402
from grabbit_mobile.ui import motion, theme                 # noqa: E402
from grabbit_mobile.ui.blossom import Blossom               # noqa: E402
from grabbit_mobile.ui.choose import ChoosePage             # noqa: E402
from grabbit_mobile.ui.details import DetailsSheet          # noqa: E402
from grabbit_mobile.ui.graph import Histories, SpeedGraph   # noqa: E402
from grabbit_mobile.ui.linkbox import LinkBox               # noqa: E402
from grabbit_mobile.ui.rows import (ListNotice, TaskList, TaskRow,  # noqa: E402
                                    TroubleBanner)
from grabbit_mobile.ui.scrolling import TouchScroll         # noqa: E402
from grabbit_mobile.ui.widgets import (HAIRLINE, Card, Chip, Dialog, FlatButton,  # noqa: E402
                                       Handle, IconButton, TapLabel)

IMPORTED = time.monotonic()

# Shared text is rarely just a link - "look at this <url> 😂" is the normal
# shape of it, so pick the link out rather than refusing the message.
LINK_IN_TEXT = re.compile(r'(?:https?://|magnet:\?)\S+')

# The desktop sidebar, as two groups of chips.
STATUS_FILTERS = [('all', 'All'), ('downloading', 'Downloading'), ('seeding', 'Seeding'),
                  ('completed', 'Completed'), ('paused', 'Paused'), ('error', 'Errored')]
KIND_FILTERS = [('all', 'Everything'), ('torrent', 'Torrents'), ('video', 'Videos'),
                ('image', 'Photos'), ('file', 'Files')]

DOWNLOADING_STATES = (State.DOWNLOADING, State.QUEUED, State.METADATA,
                      State.EXTRACTING, State.PROCESSING)

# The status filter a download in each state shows under, besides All.
STATUS_OF = {State.SEEDING: 'seeding', State.COMPLETED: 'completed', State.PAUSED: 'paused',
             State.ERROR: 'error', **dict.fromkeys(DOWNLOADING_STATES, 'downloading')}

# The once-a-second tick redraws the list only when nothing has for this long:
# while the downloader is answering, its news has done that already.
STALE = 1.5
# The blossom rests this long after the last movement of a list.
SETTLE = 0.3

# Coming back to the app asks for updates again once this many seconds have
# passed since the last check (on_resume).
UPDATE_RECHECK = 60


def matches(task, status: str, kind: str) -> bool:
    """The sidebar's filters, in the same order the desktop applies them."""
    if status == 'downloading' and task.state not in DOWNLOADING_STATES:
        return False
    if status == 'seeding' and task.state != State.SEEDING:
        return False
    if status == 'completed' and task.state != State.COMPLETED:
        return False
    if status == 'paused' and task.state != State.PAUSED:
        return False
    if status == 'error' and task.state != State.ERROR:
        return False
    if kind == 'torrent' and not task.is_torrent:
        return False
    if kind == 'video' and task.kind != KIND_MEDIA:
        return False
    if kind == 'image' and task.kind != KIND_IMAGE:
        return False
    if kind == 'file' and (task.is_torrent or task.kind in (KIND_MEDIA, KIND_IMAGE)):
        return False
    return True


def process_age() -> float | None:
    """Seconds since this process began - on a phone, the moment Android
    started the app, a few milliseconds after the icon was touched - or None
    where that cannot be read.

    The kernel keeps it, in clock ticks since boot, in /proc: asking Android
    instead would have pyjnius read a Java class, which is itself a
    noticeable part of starting up.
    """
    try:
        with open('/proc/self/stat') as stat:
            fields = stat.read().rsplit(')', 1)[1].split()
        started = int(fields[19]) / os.sysconf('SC_CLK_TCK')
        return time.clock_gettime(time.CLOCK_BOOTTIME) - started
    except (OSError, ValueError, IndexError, AttributeError):
        return None


class DragHandle(Handle):
    """The splitter from the desktop, as Material's drag handle on glass."""

    def __init__(self, on_drag=None, **kwargs):
        # Tall enough to find with a thumb.
        super().__init__(size_hint_y=None, height=dp(24), **kwargs)
        self._on_drag = on_drag
        self._last = None

    def on_touch_down(self, touch):
        if self.collide_point(*touch.pos):
            self._last = touch.y
            touch.grab(self)
            return True
        return super().on_touch_down(touch)

    def on_touch_move(self, touch):
        if touch.grab_current is self and self._last is not None:
            if self._on_drag:
                self._on_drag(self._last - touch.y)
            self._last = touch.y
            return True
        return super().on_touch_move(touch)

    def on_touch_up(self, touch):
        if touch.grab_current is self:
            touch.ungrab(self)
            self._last = None
            return True
        return super().on_touch_up(touch)


class GrabbitApp(App):
    title = 'Grabbit'

    def build(self):
        # Extraction is pure Python and CPU-bound, and it runs on a worker
        # thread while the interface draws on this one. With the default switch
        # interval the worker keeps the interpreter long enough for taps to
        # arrive seconds late; asking for finer slicing costs a little
        # throughput and keeps the interface answering.
        sys.setswitchinterval(0.002)
        # The phone's own font, with Android's fallbacks behind it (ui/fonts.py).
        from grabbit_mobile.ui.fonts import use_system_font
        use_system_font(paths.data_dir() / 'fonts.json')
        Window.clearcolor = theme.SURFACE
        self.settings = Settings.load()
        # However much news arrives in a frame, the list is drawn once for it.
        self._refresh_trigger = Clock.create_trigger(lambda *_: self.refresh())
        # The downloads run in a process of their own, which outlives this
        # window - closing it, swiping Grabbit away, leaves them running
        # (grabbit_mobile/host.py). This asks it for everything (remote.py).
        self.engine = RemoteEngine(self.settings,
                                   on_change=self._schedule_refresh,
                                   on_message=self._schedule_message,
                                   schedule=lambda fn: Clock.schedule_once(lambda *_: fn(), 0))
        self._insets = (0, 0)
        self._refreshed = 0.0       # when the list was last drawn
        self._refresh_owed = False
        self._known = None          # the downloads there were then, by id
        self._matching = []         # those the filters show, top first
        self.history = Histories()  # the graph's, kept whether it is shown or not
        self.page = None            # the one asking what to make of a link
        self.selected_id = ''
        self.status_filter = 'all'
        self.kind_filter = 'all'
        # Holding a download picks it out, and a tap then picks or drops
        # others: the downloads picked, while that goes on (start_choosing).
        self.choosing = False
        self.chosen = set()
        self.hands = None           # FileShare and Touch (java/), on a phone

        root = BoxLayout(orientation='vertical', padding=dp(12), spacing=dp(8))
        self.root_box = root
        # While downloads are being picked out, the title bar says how many
        # and the footer becomes what to do with them. Neither is made until
        # then, nor the update banner or the graph until there is one to show.
        self.top_bar = self._build_top_bar()
        self.choose_bar = self.choose_actions = None
        self.top_slot = BoxLayout(size_hint_y=None, height=self.top_bar.height)
        self.top_slot.add_widget(self.top_bar)
        root.add_widget(self.top_slot)
        # A newer Grabbit, when a check finds one. Like the graph below, it
        # lives in a slot that is emptied rather than shrunk to nothing: a
        # zero-height layout still lays out its children, and they go on
        # taking touches meant for whatever is drawn where they are.
        self._update_answer = None
        self._update_declined = set()       # "Later", until Grabbit next starts
        self._update_checking = False
        self._updating = False              # one is being downloaded and handed on
        self._last_update_check = 0.0
        self.update_banner = None
        self.update_slot = BoxLayout(size_hint_y=None, height=0)
        root.add_widget(self.update_slot)
        root.add_widget(self._build_add_row())

        # The pane lives in a slot that is emptied when the graph is off.
        # Leaving it in place at zero height does not work: its children keep
        # their own heights, so they stay laid out over whatever is above
        # them, invisible and still taking every touch meant for the chips.
        self.graph = self.graph_pane = None
        self.graph_slot = BoxLayout(size_hint_y=None, height=0)
        self.graph_slot.bind(height=self._graph_follows)
        self._graph_moving = None
        root.add_widget(self.graph_slot)

        root.add_widget(self._build_filters())

        # One line, ellipsised: a shared TikTok title is long enough to wrap
        # twice and push itself out of its own row.
        self.message = Label(text='Starting…', color=theme.ON_SURFACE_VARIANT,
                             font_size=theme.BODY_SMALL,
                             size_hint_y=None, height=dp(18), halign='left',
                             valign='middle', shorten=True, shorten_from='right')
        self.message.bind(size=lambda widget, value: setattr(widget, 'text_size', value))
        root.add_widget(self.message)

        # The list, with what there is to say about it in its place when it
        # has nothing in it, and above it when the downloader is in trouble.
        self.list_slot = BoxLayout(orientation='vertical', spacing=dp(8))
        self.scroll = TouchScroll()
        self.list = TaskList(self.scroll, self._make_row, self._show_row)
        self._rows = self.list.rows         # the rows there are, by download
        self.scroll.add_widget(self.list)
        self.list_slot.add_widget(self.scroll)
        self.notice = self.trouble = None
        root.add_widget(self.list_slot)

        # It carries this copy's version, and touching it asks whether there
        # is a newer one - the phone's Help › Check for updates.
        self.footer = TapLabel(text='', color=theme.ON_SURFACE_VARIANT, font_size=theme.LABEL_SMALL,
                               size_hint_y=None, height=dp(20), shorten=True,
                               halign='center', valign='middle')
        self.footer.bind(size=lambda widget, value: setattr(widget, 'text_size', value))
        self.footer.bind(on_release=lambda *_: self.check_for_updates(manual=True))
        self.bottom_slot = BoxLayout(size_hint_y=None, height=self.footer.height)
        self.bottom_slot.add_widget(self.footer)
        root.add_widget(self.bottom_slot)

        # The blossom lies behind everything, and holds still while a list
        # moves or a page is over it.
        shell = FloatLayout()
        self.blossom = Blossom(size_hint=(1, 1), pos_hint={'x': 0, 'y': 0})
        root.size_hint, root.pos_hint = (1, 1), {'x': 0, 'y': 0}
        shell.add_widget(self.blossom)
        shell.add_widget(root)
        self._scrolling = self._resting_blossom = False
        self._scroll_over = Clock.create_trigger(self._scroll_ended, SETTLE)
        self.scroll.bind(scroll_y=self._scrolled)
        self.filter_strip.bind(scroll_x=self._scrolled)

        self.details = None         # made the first time one is opened
        self.settings_page = None   # while Settings is open
        self.show_graph(bool(getattr(self.settings, 'show_graph', False)))

        # Clear of the cutout from the first frame - and asked again once the
        # window has settled, and whenever the space Android gives the app may
        # have changed: the keyboard coming or going moves the system bars,
        # and on some phones the app's surface with them.
        self._apply_insets()
        Clock.schedule_once(lambda *_: self._apply_insets(), 0.3)
        Clock.schedule_once(lambda *_: self._apply_insets(), 1.5)
        # At once, so the layout moves with the surface rather than after it,
        # and once more when things have settled.
        self._insets_later = Clock.create_trigger(lambda *_: self._apply_insets(), 0.35)

        def surface_changed(*_):
            self._apply_insets()
            self._insets_later()
        Window.bind(on_resize=surface_changed, keyboard_height=surface_changed)
        # Back leaves picking downloads before it leaves the app.
        Window.bind(on_keyboard=self._on_key)
        Clock.schedule_interval(self._tick, 1.0)
        Window.fbind('children', self._after_closing)
        # The first check comes as soon as the app is on screen (_on_screen);
        # after that twice a day while open, and each time it is opened again
        # (on_resume).
        Clock.schedule_interval(lambda *_: self.check_for_updates(), updates.CHECK_INTERVAL)
        # Kivy takes the splash screen down as its first frame begins, before
        # that frame is on screen, which leaves a moment of black between the
        # two. The app takes it down itself, once the frame is there.
        EventLoop.remove_android_splash = lambda *_: None
        # The list as it was left is on the phone already: in the first frame.
        self.refresh()
        self._built = time.monotonic()
        Window.bind(on_flip=self._first_frame)
        return shell

    def _first_frame(self, *_):
        """The first frame is drawn; it is on screen by the next."""
        Window.unbind(on_flip=self._first_frame)
        self._drawn = time.monotonic()
        Clock.schedule_once(lambda *_: self._on_screen(), 0)

    def _on_screen(self):
        """Take the splash screen down, then do what could wait for it.

        Android takes the splash down on its UI thread, one thing after
        another, so it goes first: work queued there ahead of it would keep
        it up. The engine starts before the link box is made, so that a page
        opened for a shared link is already there to make it wait (LinkBox).
        """
        if platform == 'android':
            try:
                from android import remove_presplash
                remove_presplash()
            except Exception:
                # python-for-android takes it down itself five seconds in.
                Logger.exception('Start-up: could not take the splash screen down')
        self._report_start()
        self._start_engine()
        self.check_for_updates()            # every launch asks, straight away
        self.input.ready()
        self.blossom.start()
        # Whatever part of the window the app does not draw - behind a
        # keyboard as it slides in, around a surface Android has moved - is
        # the app's own colour rather than black.
        from grabbit_mobile.bootstrap import paint_window
        paint_window(theme.hex_of(theme.SURFACE), light=not theme.DARK)
        # As many frames a second as the screen can show - 90 or 120 on many
        # phones, which leave an app at 60 unless it asks.
        from grabbit_mobile.bootstrap import fastest_screen
        rate = fastest_screen()
        motion.pace(rate or 60)
        Logger.info(f'Frames: up to {rate or 60:.0f} a second')

    def _report_start(self):
        """Say in the log how long opening took.

        build/android/startup_time.ps1 reads this line back from the phone.
        """
        age = process_age()
        marks = [('imported', IMPORTED), ('built', self._built), ('first frame', self._drawn)]
        if age is None:
            zero, since = LAUNCHED, 'main.py began'
        else:
            zero, since = time.monotonic() - age, 'the process started'
            marks.insert(0, ('main.py', LAUNCHED))
        Logger.info('Start-up: ' + ', '.join(f'{name} {moment - zero:.2f}s' for name, moment in marks)
                    + f' (since {since})')

    # ----------------------------------------------------------------- parts
    def _build_top_bar(self):
        # The title starts where the text in the link box does, clear of the
        # screen's rounded corner rather than hard against it.
        bar = BoxLayout(size_hint_y=None, height=dp(56), spacing=dp(4),
                        padding=[dp(4), 0, 0, 0])
        # The name is always as wide as it is - on a narrower phone the speeds
        # beside it give way, rather than the name wrapping onto two lines.
        name = Label(text='Grabbit', color=theme.ON_SURFACE, font_size=theme.PAGE_TITLE,
                     font_name=theme.SERIF, size_hint_x=None)
        name.bind(texture_size=lambda widget, value: setattr(widget, 'width', value[0]))
        name.texture_update()
        self.speed_label = Label(text='↓ 0 B/s   ↑ 0 B/s', color=theme.ON_SURFACE_VARIANT,
                                 font_size=theme.BODY_SMALL,
                                 halign='right', valign='middle', shorten=True,
                                 shorten_from='right')
        self.speed_label.bind(size=lambda widget, value: setattr(widget, 'text_size', value))
        self.graph_chip = IconButton('graph', toggle=True, width=dp(48))
        self.graph_chip.bind(on_release=lambda *_: self.show_graph(not self.graph_shown))
        self.settings_button = IconButton('settings', width=dp(48))
        self.settings_button.bind(on_release=lambda *_: self.open_settings())
        bar.add_widget(name)
        bar.add_widget(self.speed_label)
        bar.add_widget(self.graph_chip)
        bar.add_widget(self.settings_button)
        return bar

    def _build_update_banner(self):
        """The desktop's update banner, in one row: what is out on one line and
        what this copy is under it, so neither is cut short on a narrow phone."""
        banner = Card(size_hint_y=None, height=dp(64), spacing=dp(4), radius=theme.MEDIUM,
                      fill=theme.SECONDARY_CONTAINER, padding=[dp(16), dp(10), dp(8), dp(10)])
        words = BoxLayout(orientation='vertical')
        self.update_label = Label(text='', color=theme.ON_SECONDARY_CONTAINER,
                                  font_size=theme.TITLE_SMALL, halign='left',
                                  valign='bottom', shorten=True, shorten_from='right')
        self.update_note = Label(text='', color=theme.ON_SECONDARY_CONTAINER,
                                 font_size=theme.BODY_SMALL, halign='left',
                                 valign='top', shorten=True, shorten_from='right')
        for label in (self.update_label, self.update_note):
            label.bind(size=lambda widget, value: setattr(widget, 'text_size', value))
            words.add_widget(label)
        get = FlatButton(text='Get it', style='filled', size_hint_x=None)
        get.bind(on_release=lambda *_: self._get_update())
        self.update_later = FlatButton(text='Later', style='text', size_hint_x=None)
        self.update_later.bind(on_release=lambda *_: self._decline_update())
        for widget in (words, get, self.update_later):
            banner.add_widget(widget)
        return banner

    def _build_choose_bar(self):
        """The title bar while downloads are being picked out: leave, how
        many, and all of them."""
        bar = BoxLayout(size_hint_y=None, height=dp(56), spacing=dp(4), padding=[-dp(4), 0, 0, 0])
        leave = IconButton('close', color=theme.ON_SURFACE, width=dp(48))
        leave.bind(on_release=lambda *_: self.stop_choosing())
        self.chosen_label = Label(text='', color=theme.ON_SURFACE, font_size=theme.PAGE_TITLE,
                                  font_name=theme.SERIF, halign='left', valign='middle', shorten=True,
                                  shorten_from='right')
        self.chosen_label.bind(size=lambda widget, value: setattr(widget, 'text_size', value))
        self.choose_all_button = FlatButton(text='Select all', style='text', size_hint_x=None,
                                            width=dp(96))
        self.choose_all_button.bind(on_release=lambda *_: self.choose_all())
        for widget in (leave, self.chosen_label, self.choose_all_button):
            bar.add_widget(widget)
        return bar

    def _build_choose_actions(self):
        """The footer while downloads are being picked out: what to do with them."""
        row = BoxLayout(size_hint_y=None, height=dp(56), spacing=dp(8))
        self.share_chosen_button = FlatButton(text='Share', style='tonal')
        self.share_chosen_button.bind(on_release=lambda *_: self.share_chosen())
        self.remove_chosen_button = FlatButton(text='Remove', style='danger-tonal')
        self.remove_chosen_button.bind(on_release=lambda *_: self.remove_chosen())
        row.add_widget(self.share_chosen_button)
        row.add_widget(self.remove_chosen_button)
        return row

    def _build_add_row(self):
        row = BoxLayout(size_hint_y=None, height=dp(56), spacing=dp(8))
        # Android's own text field on a phone, so holding it gives Android's
        # own copy and paste menu (ui/linkbox.py).
        self.input = LinkBox(hint='Paste a link')
        self.input.bind(on_submit=lambda *_: self.download())
        button = FlatButton(text='Download', style='filled', size_hint_x=None, height=dp(56))
        self.download_button = button
        button.bind(on_release=lambda *_: self.download())
        row.add_widget(self.input)
        row.add_widget(button)
        return row

    def _build_filters(self):
        strip = self.filter_strip = TouchScroll(size_hint_y=None, height=dp(40),
                                                do_scroll_y=False, bar_width=0)
        row = BoxLayout(size_hint_x=None, spacing=dp(8), height=dp(40))
        row.bind(minimum_width=row.setter('width'))
        self._status_chips = {}
        self._kind_chips = {}

        for key, label in STATUS_FILTERS:
            chip = Chip(text=label, selected=(key == 'all'))
            chip.bind(on_release=lambda widget, k=key: self._choose_status(k))
            self._status_chips[key] = chip
            row.add_widget(chip)

        # A hairline between the two groups, as tall as a chip.
        divider = Widget(size_hint_x=None, width=dp(9))
        with divider.canvas:
            Color(*theme.OUTLINE_VARIANT)
            rule = Rectangle()
        divider.bind(pos=lambda widget, _: setattr(rule, 'pos', (widget.center_x - HAIRLINE,
                                                                 widget.center_y - dp(12))))
        rule.size = (2 * HAIRLINE, dp(24))
        row.add_widget(divider)

        for key, label in KIND_FILTERS:
            chip = Chip(text=label, selected=(key == 'all'))
            chip.bind(on_release=lambda widget, k=key: self._choose_kind(k))
            self._kind_chips[key] = chip
            row.add_widget(chip)

        strip.add_widget(row)
        return strip

    def _apply_insets(self):
        """Keep the interface clear of the camera cutout and the gesture bar.

        The app draws edge to edge, so without this the title sits under the
        punch-hole and the footer under the bar at the bottom.
        """
        from grabbit_mobile.bootstrap import safe_insets
        top, bottom = safe_insets(Window.height)
        self._insets = (top, bottom)
        self.root_box.padding = [dp(12), dp(8) + top, dp(12), dp(8) + bottom]

    # ------------------------------------------------------------- plumbing
    def _start_engine(self):
        from grabbit_mobile.bootstrap import prepare_environment, window_controls
        prepare_environment()       # temp and cache folders, before any link is read
        self._request_permissions()
        reading = self._watch_for_shared_links()
        # Start the downloader - or find it still running, downloads and all,
        # from before this window opened.
        self.engine.controls, self.engine.context = window_controls()
        from grabbit_mobile.bootstrap import hands
        self.hands = hands()
        if self.engine.controls is None:
            self._run_downloader_here()
        self.engine.start()
        threading.Thread(target=self._prepare_tools, daemon=True).start()
        if not reading:
            # A link shared to open the app loads yt-dlp as it is read, and
            # is better off with the phone to itself than sharing it with this.
            threading.Thread(target=self._load_ytdlp, name='grabbit-load-ytdlp', daemon=True).start()

    @staticmethod
    def _load_ytdlp():
        """Load yt-dlp now that the window is up, so reading a link does not wait for it.

        It is the largest thing the app loads, and nothing needs it until a
        link is read or a video resumes, so the app opens without it and it
        comes in here, behind the first frame. Its sites are matched once too:
        that compiles every one of their address patterns, which the first
        link would otherwise sit through.
        """
        started = time.monotonic()
        try:
            from grabbit import analyze as analyze_mod
            from grabbit import media                   # noqa: F401 - loading is the point
            analyze_mod.matching_extractor('https://grabbit.invalid/')
        except Exception:
            return        # the first link loads it instead, and reports what is wrong
        Logger.info(f'Warm-up: yt-dlp loaded in {time.monotonic() - started:.2f}s')

    def _run_downloader_here(self):
        """Off a phone there is no service to start, so the downloader runs on
        a thread of this process instead - the same code, reached the same
        way, which is enough to try the window on a desktop."""
        from grabbit_mobile.host import Host

        def run():
            host = Host(Settings.load())
            host.start()
            host.run()

        threading.Thread(target=run, name='grabbit-downloader', daemon=True).start()

    def _prepare_tools(self):
        """FFmpeg and QuickJS, which reading a link here uses - the frames of a
        video, YouTube's challenges. The downloader has its own copies."""
        from grabbit_mobile.bootstrap import unpack_tools
        try:
            unpack_tools()
        except Exception as exc:
            self._schedule_message('error', f'Could not unpack the tools: {exc}')
            return
        folder = paths.chosen_downloads_dir(getattr(self.settings, 'android_download_dir', ''))
        self._schedule_message('info', f'Saving to {folder}')
        Clock.schedule_once(lambda *_: self._maybe_ask_for_storage(), 0.5)

    @staticmethod
    def _request_permissions():
        """Ask for storage where the ordinary permission still reaches Downloads.

        That is Android 10 and older; later ones hide the folder behind the
        all-files screen instead (_maybe_ask_for_storage). Asking is not free
        even when the answer is already known: Android opens an invisible
        screen of its own over the app, which pauses and resumes it while it
        is still starting - so ask only where it matters, and only while the
        permission is missing.
        """
        try:
            from android.permissions import Permission, check_permission, request_permissions
            from jnius import autoclass
            if autoclass('android.os.Build$VERSION').SDK_INT >= 30:
                return
            missing = [permission for permission in (Permission.WRITE_EXTERNAL_STORAGE,
                                                     Permission.READ_EXTERNAL_STORAGE)
                       if not check_permission(permission)]
            if missing:
                request_permissions(missing)
        except Exception:
            pass          # not on a phone

    # ------------------------------------------------ links from other apps
    def _watch_for_shared_links(self) -> bool:
        """Grabbit sits in the share sheet and owns magnet links, so most links
        arrive from another app rather than through the text box.

        True when a link shared to open the app is being read.
        """
        reading = self._handle_intent(self._current_intent())
        try:
            from android import activity as android_activity
            android_activity.bind(on_new_intent=self._on_new_intent)
        except Exception:
            pass          # off-device: nothing shares anything with us
        return reading

    @staticmethod
    def _current_intent():
        try:
            from jnius import autoclass
            return autoclass('org.kivy.android.PythonActivity').mActivity.getIntent()
        except Exception:
            return None

    def _on_new_intent(self, intent):
        Clock.schedule_once(lambda *_: self._handle_intent(intent), 0)

    def _handle_intent(self, intent) -> bool:
        """Act on what another app sent; True when it was a link to read."""
        # Android's installer answers an update through an intent too.
        from grabbit_mobile.bootstrap import install_status
        installing = install_status(intent)
        if installing is not None:
            if installing[0] == 'failed':
                self._update_failed(installing[1])
            return False
        link = self._link_from_intent(intent)
        if link:
            self.inspect(link)
        return bool(link)

    @staticmethod
    def _link_from_intent(intent) -> str:
        if intent is None:
            return ''
        try:
            from jnius import autoclass
            from grabbit_mobile.bootstrap import received_torrent
            Intent = autoclass('android.content.Intent')
            action = intent.getAction()
            # A torrent file tapped in Files or shared from another app: a
            # copy of it, which is read as a torrent on disk is.
            torrent = received_torrent(intent)
            if torrent:
                text = ''
            elif action == Intent.ACTION_SEND:
                text = intent.getStringExtra(Intent.EXTRA_TEXT) or ''
            elif action == Intent.ACTION_VIEW:
                text = intent.getDataString() or ''
            else:
                return ''
            # The activity keeps its intent, so without clearing it every return
            # to the app would add the same link again.
            intent.setAction(Intent.ACTION_MAIN)
            intent.removeExtra(Intent.EXTRA_TEXT)
            intent.removeExtra(Intent.EXTRA_STREAM)
            intent.setData(None)
        except Exception:
            return ''
        if torrent:
            return torrent
        found = LINK_IN_TEXT.search(text)
        return found.group(0) if found else text.strip()

    # ------------------------------------------------------------- storage
    def _maybe_ask_for_storage(self):
        """Android 11 and later hide the real Downloads folder behind a
        permission only the user can grant, on a screen only they can reach."""
        from grabbit_mobile.bootstrap import has_all_files_access
        marker = paths.data_dir() / '.asked-for-storage'
        if has_all_files_access() is not False or marker.exists():
            return
        marker.write_text('asked')
        self.ask_for_storage()

    def ask_for_storage(self):
        from grabbit_mobile.bootstrap import open_all_files_settings
        Dialog('Where downloads go',
               'Grabbit does not have access to the Downloads folder.\n\n'
               'Without file access, downloads are saved in the app\'s own folder, which is '
               'readable over USB but not shown in the Downloads app.',
               [('Not now', 'plain', None),
                ('Open settings', 'primary', open_all_files_settings)]).open()

    def _schedule_refresh(self):
        self._refresh_trigger()

    def _tick(self, *_):
        """Once a second: the graph's next sample, and a redraw of the list if
        nothing else has drawn it lately."""
        stats = self.engine.stats
        self.history.push(stats.get('download_speed') or 0, stats.get('upload_speed') or 0)
        self.history.push_tasks(self.engine.store)
        if time.monotonic() - self._refreshed >= STALE:
            self.refresh()
        if self.graph_shown and not self._closing() and not self._entering():
            self.graph.refresh()

    def _scrolled(self, *_):
        self._scrolling = True
        self._scroll_over.cancel()
        self._scroll_over()
        self._rest_blossom()

    def _scroll_ended(self, *_):
        self._scrolling = False
        self._rest_blossom()

    def _rest_blossom(self):
        busy = self._scrolling or any(isinstance(child, ModalView) for child in Window.children)
        if busy != self._resting_blossom:
            self._resting_blossom = busy
            self.blossom.set_busy(busy)

    def _schedule_message(self, level, text):
        def show(*_):
            self.message.text = text
            self.message.color = theme.ERROR if level == 'error' else theme.ON_SURFACE_VARIANT
        Clock.schedule_once(show, 0)

    # -------------------------------------------------------------- actions
    def download(self):
        url = self.input.text.strip()
        if not url:
            return
        found = LINK_IN_TEXT.search(url)
        self.input.unfocus()
        self.inspect(found.group(0) if found else url)

    def inspect(self, url: str):
        """Read a link, and ask what to make of it before fetching anything.

        The page opens at once, saying it is reading the link, and fills in
        when the answer comes: a video's qualities and types, a torrent's size,
        a file's name.
        """
        if self.page is not None:
            self.page.dismiss()

        def read(page):
            self.engine.analyze_link(
                url, lambda result: Clock.schedule_once(lambda *_: page.show(result)))

        page = ChoosePage(url, self.settings, on_choose=self._chosen, insets=self._insets,
                          on_retry=read)            # its Retry: the same link again
        page.bind(on_dismiss=lambda *_: self._page_closed(page))
        self.page = page
        page.open()
        # Reading a link is Python on a thread of this process, and it takes the
        # interpreter from the interface. Left to run from the start it takes
        # the frames of the page sliding in - nearly all of them, on a phone.
        page.when_settled(lambda: read(page))

    def _page_closed(self, page):
        if self.page is page:
            self.page = None

    def _chosen(self, analysis, choice: dict):
        """The page's Download: queue it, now or once the engine is up."""
        from grabbit import analyze as analyze_mod
        if analysis.kind == analyze_mod.KIND_ERROR:
            choice['as_file'] = True          # the page offers that only for web links
        if self.input.text.strip() and analysis.url in self.input.text:
            self.input.set_text('')
        self.settings.save()
        # Into the foreground straight away, while the app is certainly on
        # screen: Android allows a foreground service to start only then.
        self.engine.expect(analysis.title or analysis.url)
        self._ask_for_notifications()
        # Sent as soon as the downloader answers, if it has not yet.
        self.engine.add_analysis(analysis, choice)
        if not self.engine.connected:
            self._schedule_message('info', 'It starts as soon as the engine is ready')

    def _ask_for_notifications(self):
        """Ask, once, to show a download's progress - at the first download,
        when the question makes sense. Android 13 and later need leave for
        the notification; the downloads carry on without it all the same."""
        marker = paths.data_dir() / '.asked-for-notifications'
        if marker.exists():
            return
        try:
            from android.permissions import Permission, check_permission, request_permissions
            from jnius import autoclass
            if autoclass('android.os.Build$VERSION').SDK_INT < 33:
                return
            marker.write_text('asked')
            if not check_permission(Permission.POST_NOTIFICATIONS):
                request_permissions([Permission.POST_NOTIFICATIONS])
        except Exception:
            pass          # not on a phone

    def _choose_status(self, key: str):
        self.status_filter = key
        for option, chip in self._status_chips.items():
            chip.set_selected(option == key)
        self._filtered()

    def _choose_kind(self, key: str):
        self.kind_filter = key
        for option, chip in self._kind_chips.items():
            chip.set_selected(option == key)
        self._filtered()

    def _filtered(self):
        """A filter was chosen: what it shows, from the top."""
        self.list.to_top()
        self.refresh()
        motion.fade_in(self.list, motion.CHANGE)

    def _clear_filter(self):
        self._choose_status('all')
        self._choose_kind('all')

    def _build_graph(self):
        self.graph = SpeedGraph(store=self.engine.store, history=self.history, size_hint_y=None,
                                height=dp(200))
        self.graph.task_id = self.selected_id
        self.graph_handle = DragHandle(on_drag=self._resize_graph)
        self.graph_pane = BoxLayout(orientation='vertical', spacing=dp(2))
        self.graph_pane.add_widget(self.graph)
        self.graph_pane.add_widget(self.graph_handle)

    def show_graph(self, visible: bool):
        """The sidebar's Speed graph entry, as a chip."""
        self.graph_shown = bool(visible)
        self.graph_chip.set_selected(self.graph_shown)
        height = getattr(self, '_graph_height', 0) or int(Window.height * 0.42)
        self._graph_height = height
        slot = self.graph_slot
        self._stop_graph()
        target = height + dp(26) if self.graph_shown else 0
        if self.graph_shown:
            if self.graph is None:
                self._build_graph()
            if self.graph_pane.parent is None:
                slot.add_widget(self.graph_pane)
        if slot.get_root_window() is None:
            slot.height = target
            self._graph_gone()
        else:
            self._graph_moving = motion.glide(slot, 'height', target, curve=motion.STANDARD,
                                              then=self._graph_gone)
        self.settings.show_graph = self.graph_shown
        if self.graph_shown:
            self.graph.refresh()

    def _graph_follows(self, _, height):
        """The graph as tall as its slot allows, seen as far as it has opened."""
        if self.graph is None:
            return
        self.graph.height = max(0, height - dp(26))
        self.graph_pane.opacity = min(1.0, height / max(1, self._graph_height + dp(26)))

    def _stop_graph(self):
        if self._graph_moving is not None:
            self._graph_moving.cancel()
            self._graph_moving = None

    def _graph_gone(self):
        self._graph_moving = None
        if not self.graph_shown:
            self.graph_slot.clear_widgets()

    # -------------------------------------------------------------- updates
    def show_update(self, answer):
        """Show the banner for a check that found a newer Grabbit, or clear it."""
        # A check can answer while that update is already on its way, when the
        # banner's Get it would do nothing.
        if self._updating and answer is not None:
            return
        self._update_answer = answer if answer is not None and answer.available else None
        self.update_slot.clear_widgets()
        if self._update_answer is None:
            self.update_slot.height = 0
            return
        if self.update_banner is None:
            self.update_banner = self._build_update_banner()
        self.update_label.text = f'Grabbit {answer.latest} is out'
        self.update_note.text = f'You have {APP_VERSION}'
        if self.update_banner.parent is None:
            motion.fade_in(self.update_banner)
        self.update_slot.add_widget(self.update_banner)
        self.update_slot.height = self.update_banner.height

    def check_for_updates(self, manual: bool = False, reply=None):
        """Ask GitHub whether a newer Grabbit is out, off the interface thread.

        Unprompted checks respect the setting and say nothing unless there is
        something to offer; one asked for - from the footer, or Settings -
        always answers, and reply(answer) hears it too.
        """
        if not manual and not getattr(self.settings, 'check_for_updates', True):
            return
        if self._update_checking:
            if reply is not None:
                self._update_replies.append(reply)
            return
        self._update_checking = True
        self._update_replies = [reply] if reply is not None else []
        self._last_update_check = time.monotonic()
        if manual:
            self._schedule_message('info', 'Checking for updates…')

        def ask():
            answer = updates.check('android')
            Clock.schedule_once(lambda *_: self._on_update_checked(answer, manual), 0)

        threading.Thread(target=ask, name='grabbit-update-check', daemon=True).start()

    def _decline_update(self):
        """Later: not this version again until Grabbit next starts - as on
        Windows. Asking from the footer still shows it."""
        if self._update_answer is not None:
            self._update_declined.add(self._update_answer.latest)
        self.show_update(None)

    def _on_update_checked(self, answer, manual: bool):
        self._update_checking = False
        replies, self._update_replies = getattr(self, '_update_replies', []), []
        for reply in replies:
            reply(answer)
        manual = manual or bool(replies)
        if answer.available:
            if manual or answer.latest not in self._update_declined:
                self.show_update(answer)
            if manual:
                self._schedule_message('info', f'Grabbit {answer.latest} is out.')
        elif manual:
            self._schedule_message('error' if answer.error else 'info',
                                   answer.error or f'This is the newest version: Grabbit {APP_VERSION}.')

    def take_update(self, answer):
        """Settings' Get it: the same as the banner's."""
        self._update_answer = answer
        self._get_update()

    def _get_update(self):
        """Download the APK here, held to the signed manifest's size and hash,
        and hand it to Android's installer - which asks to confirm, as it must.
        If that cannot be done, the browser fetches it instead."""
        answer = self._update_answer
        if answer is None or answer.asset is None or self._updating:
            return
        self._updating, self._installing_answer = True, answer
        self.show_update(None)
        shown = [-1]

        def progress(done, total):
            megabytes = done // 1_000_000
            if megabytes != shown[0]:
                shown[0] = megabytes
                self._schedule_message('info', f'Downloading Grabbit {answer.latest}… '
                                       f'{megabytes} of {total // 1_000_000} MB')

        def work():
            try:
                apk = updates.download(answer.asset, paths.data_dir() / 'updates', progress)
            except updates.UpdateError as error:
                message = str(error)
                Clock.schedule_once(lambda *_: self._update_failed(message), 0)
                return
            Clock.schedule_once(lambda *_: self._hand_to_installer(apk, answer), 0)

        threading.Thread(target=work, name='grabbit-update-download', daemon=True).start()

    def _hand_to_installer(self, apk, answer):
        from grabbit_mobile.bootstrap import install_apk, open_url
        try:
            install_apk(str(apk))
            self._schedule_message('info', 'Android will ask you to confirm the update.')
        except Exception:
            # Not on a phone, or the installer turned the session down: the
            # browser fetches the same APK, and Android installs it the same way.
            if open_url(answer.asset.url):
                self._schedule_message('info', f'Downloading {answer.asset.name} in the browser. '
                                       'Open it when it finishes to install.')
        self._updating = False

    def _update_failed(self, message):
        self._updating = False
        self._schedule_message('error', message)
        self.show_update(getattr(self, '_installing_answer', None))

    def on_pause(self):
        self.blossom.stop()
        # Off screen, the window stops asking the downloader how things are,
        # which lets it end itself once there is nothing left to do.
        self.engine.set_active(False)
        return True

    def on_resume(self):
        self.blossom.start()
        self.engine.set_active(True)
        # Opening Grabbit again counts as launching it, since a phone keeps an
        # app in memory for days: ask again - unless it asked a moment ago, as
        # Android also resumes it on the way back from its own screens, the
        # installer's and the permission questions.
        if time.monotonic() - self._last_update_check > UPDATE_RECHECK:
            self.check_for_updates()
        if self.settings_page is not None:
            self.settings_page.on_resume()
        return True

    def _resize_graph(self, delta):
        """Drag the handle under the graph to give it more or less room."""
        if not self.graph_shown:
            return
        smallest, largest = dp(120), Window.height * 0.7
        self._graph_height = max(smallest, min(largest, self._graph_height + delta))
        self._stop_graph()
        self.graph_slot.height = self._graph_height + dp(26)

    def select_task(self, task_id: str):
        self.selected_id = '' if task_id == self.selected_id else task_id
        if self.graph is not None:
            self.graph.select(self.selected_id)
        self.refresh()

    def open_settings(self):
        from grabbit_mobile.ui.settings import SettingsPage
        if self.settings_page is not None:
            return
        page = SettingsPage(self, insets=self._insets)
        page.bind(on_dismiss=lambda *_: setattr(self, 'settings_page', None))
        self.settings_page = page
        page.open()

    def battery_unrestricted(self):
        """Whether Android lets Grabbit run without battery limits; None off a phone."""
        controls = self.engine.controls
        if controls is None:
            return None
        try:
            return bool(controls.unrestricted(self.engine.context))
        except Exception:
            return None

    def ask_for_battery(self):
        """Android's own question; the answer is the person's."""
        controls = self.engine.controls
        if controls is not None:
            try:
                controls.askForUnrestricted(self.engine.context)
            except Exception:
                Logger.exception('Settings: could not ask about battery use')

    def open_details(self, task_id: str, tab: str = 'General'):
        if self.details is None:
            self.details = DetailsSheet(self.engine, on_open_file=self.open_file,
                                        insets=self._insets)
        self.details.open_task(task_id, tab)

    def toggle_task(self, task_id: str):
        """A download's own button: carry on with a paused one, try a failed
        one again, pause anything else under way, open a finished one."""
        task = self.engine.store.get(task_id)
        if task is None:
            return
        if task.state == State.COMPLETED:
            self.open_task(task_id)
        elif task.state in (State.PAUSED, State.ERROR):
            self.engine.expect(task.name or task.source)
            self.engine.resume([task_id])
        else:
            self.engine.pause([task_id])
        self._schedule_refresh()

    def confirm_remove(self, task_id: str):
        """Stop a download, and ask before throwing away what it has."""
        self._confirm_removing([task_id])

    def _confirm_removing(self, ids, then=None):
        """One question for any number of downloads; then() once they are gone."""
        tasks = [task for task in map(self.engine.store.get, ids) if task is not None]
        if not tasks:
            return

        def finish(delete_files):
            gone = [task.id for task in tasks]
            self.engine.remove(gone, delete_files=delete_files)
            if self.selected_id in gone:
                self.selected_id = ''
                if self.graph is not None:
                    self.graph.select('')
            if then is not None:
                then()
            self._schedule_refresh()

        names = [task.name or task.source for task in tasks]
        if len(tasks) == 1:
            title, keep, delete = 'Remove this download?', 'Keep the file', 'Delete it too'
            about = names[0]
        else:
            title, keep, delete = f'Remove {len(tasks)} downloads?', 'Keep the files', 'Delete them too'
            about = '\n'.join(names[:3]) + (f'\nand {len(names) - 3} more' if len(names) > 3 else '')
        Dialog(title, about, [
            ('Cancel', 'plain', None),
            (keep, 'plain', lambda: finish(False)),
            (delete, 'danger', lambda: finish(True))]).open()

    # ----------------------------------------------------- finished downloads
    def open_task(self, task_id: str):
        """Open what a finished download made: its file, in whatever the phone
        opens that kind with - or, for a torrent of several, the list of
        them, to open one from."""
        task = self.engine.store.get(task_id)
        if task is None:
            return
        found = finished_files(task)
        if len(found) == 1:
            self.open_file(found[0])
        elif found:
            self.open_details(task_id, 'Files')
        else:
            self._say_handed('gone', task.name or task.source)

    def open_file(self, path: str):
        if self.hands is not None:
            answer = self.hands.open(path)
        else:
            # Off a phone, the preview opens it the desktop's way.
            from grabbit.util import open_path
            answer = '' if open_path(path) else 'gone'
        self._say_handed(answer, os.path.basename(path))

    def share_tasks(self, ids):
        """Android's share sheet, with every file the finished ones of these made."""
        tasks = [task for task in map(self.engine.store.get, ids) if task is not None]
        found = [path for task in tasks if finished(task) for path in finished_files(task)]
        if not found:
            if tasks:
                self._say_handed('gone', tasks[0].name if len(tasks) == 1 else 'They')
            return
        answer = self.hands.share(found) if self.hands is not None else 'no-phone'
        self._say_handed(answer, os.path.basename(found[0]))

    def _say_handed(self, answer: str, name: str):
        """Say why Android could not take a file, if it could not."""
        if not answer:
            return
        kind = os.path.splitext(name)[1].lstrip('.').upper()
        self._schedule_message('error', {
            'gone': f'{name} has been moved or deleted',
            'no-app': (f'Nothing on this phone opens {kind} files' if kind
                       else 'Nothing on this phone opens this kind of file'),
            'no-phone': 'Sharing needs the phone',
        }.get(answer, 'Android did not accept it'))

    # ------------------------------------------------ picking out downloads
    def start_choosing(self, task_id: str):
        """A long press: pick this download out, and the ones tapped next."""
        if self.engine.store.get(task_id) is None:
            return
        if self.choosing:
            self.toggle_chosen(task_id)
            return
        if self.hands is not None:
            self.hands.held()
        self.choosing = True
        self.chosen = {task_id}
        if self.choose_bar is None:
            self.choose_bar = self._build_choose_bar()
            self.choose_actions = self._build_choose_actions()
        self.top_slot.clear_widgets()
        self.top_slot.add_widget(self.choose_bar)
        self.bottom_slot.clear_widgets()
        self.bottom_slot.add_widget(self.choose_actions)
        self.bottom_slot.height = self.choose_actions.height
        motion.fade_in(self.choose_bar)
        motion.fade_in(self.choose_actions)
        self.refresh()

    def toggle_chosen(self, task_id: str):
        self.chosen ^= {task_id}
        if not self.chosen:
            self.stop_choosing()
            return
        self.refresh()

    def choose_all(self):
        """Every download the filters show - or, when they all are already, none."""
        shown = set(self._matching)
        if shown and not shown <= self.chosen:
            self.chosen = shown
            self.refresh()
        else:
            self.stop_choosing()

    def stop_choosing(self):
        self.choosing = False
        self.chosen = set()
        self.top_slot.clear_widgets()
        self.top_slot.add_widget(self.top_bar)
        self.bottom_slot.clear_widgets()
        self.bottom_slot.add_widget(self.footer)
        self.bottom_slot.height = self.footer.height
        motion.fade_in(self.top_bar)
        motion.fade_in(self.footer)
        self.refresh()

    def share_chosen(self):
        ids = list(self.chosen)
        if not any(finished(task) for task in map(self.engine.store.get, ids) if task is not None):
            self._schedule_message('info', 'Only a finished download can be shared')
            return
        self.stop_choosing()
        self.share_tasks(ids)

    def remove_chosen(self):
        self._confirm_removing(list(self.chosen), then=self.stop_choosing)

    def _on_key(self, _window, key, *_):
        if key == 27 and self.choosing:
            self.stop_choosing()
            return True
        return False

    def _show_choosing(self):
        """The count, and what the buttons would do to what is picked."""
        tasks = [task for task in map(self.engine.store.get, self.chosen) if task is not None]
        self.chosen_label.text = f'{len(tasks)} selected'
        everything = bool(self._matching) and self.chosen.issuperset(self._matching)
        self.choose_all_button.text = 'Deselect' if everything else 'Select all'
        self.share_chosen_button.color = (theme.ON_SECONDARY_CONTAINER
                                          if any(finished(t) for t in tasks)
                                          else theme.DISABLED_TEXT)

    # --------------------------------------------------------------- drawing
    @staticmethod
    def _closing() -> bool:
        return any(isinstance(child, motion.Entrance) and child._leaving
                   for child in Window.children)

    @staticmethod
    def _entering() -> bool:
        return any(isinstance(child, motion.Entrance) and child._glide is not None
                   for child in Window.children)

    def _after_closing(self, *_):
        self._rest_blossom()
        if self._refresh_owed and not self._closing():
            self._refresh_owed = False
            self.refresh()

    def _make_row(self) -> TaskRow:
        return TaskRow(on_select=self.select_task, on_details=self.open_details,
                       on_toggle=self.toggle_task, on_remove=self.confirm_remove,
                       on_open=self.open_task, on_share=lambda i: self.share_tasks([i]),
                       on_hold=self.start_choosing, on_choose=self.toggle_chosen)

    def _show_row(self, row, task_id: str) -> bool:
        task = self.engine.store.get(task_id)
        if task is None:
            return False
        row.show(task, selected=(task_id == self.selected_id),
                 choosing=(task_id in self.chosen) if self.choosing else None)
        return True

    def refresh(self):
        # A new row is the most a refresh ever builds, and a download just asked
        # for makes one as its page leaves: it waits until the page has gone.
        if self._closing():
            self._refresh_owed = True
            return
        # And behind one coming in, nothing is worth a frame of it: the next
        # second's tick, a moment away, draws whatever this one would have.
        if self._entering():
            self._refreshed = 0.0
            return
        self._refreshed = time.monotonic()
        self._refresh_trigger.cancel()          # this is what it was going to do

        # One pass over the list for what shows and for every filter's count.
        store = self.engine.store
        status, kind = self.status_filter, self.kind_filter
        counts = dict.fromkeys((key for key, _ in STATUS_FILTERS), 0)
        ids, shown, active = set(), [], 0
        for task in store:
            ids.add(task.id)
            if task.state in RUNNING_STATES:
                active += 1
            if not matches(task, 'all', kind):
                continue
            counts['all'] += 1
            under = STATUS_OF.get(task.state)
            if under is not None:
                counts[under] += 1
            if status == 'all' or status == under:
                shown.append(task)
        # Newest first, as on the desktop, so a download just asked for is
        # in view.
        shown.sort(key=lambda task: task.added_at)
        self._matching = [task.id for task in reversed(shown)]
        if self.choosing:
            # Only what is on show stays picked: a button never acts on a
            # download a filter, or its removal, has taken out of sight.
            self.chosen &= set(self._matching)
            if not self.chosen:
                self.stop_choosing()
                return
        new = ids - self._known if self._known is not None else ()
        self._known = ids
        self.list.set_order(self._matching, new)
        self._show_notice(len(ids))
        self._show_trouble()
        if self.choosing:
            self._show_choosing()

        # The desktop puts a count beside each filter; so does this.
        for key, label in STATUS_FILTERS:
            self._status_chips[key].text = f'{label}  {counts[key]}' if counts[key] else label

        stats = self.engine.stats
        down = human_speed(stats.get('download_speed')) or '0 B/s'
        up = human_speed(stats.get('upload_speed')) or '0 B/s'
        self.speed_label.text = f'↓ {down}   ↑ {up}'
        total = len(ids)
        shown_count = '' if len(shown) == total else f'{len(shown)} shown  ·  '
        if self.engine.running:
            engine = f'aria2 {self.engine.version}' if self.engine.version else 'engine running'
            if self.engine.held:
                engine += '  ·  waiting for Wi-Fi'
        else:
            engine = 'engine stopped' if self.engine.connected else 'engine starting'
        # The version comes first: touching this line checks for a newer one.
        self.footer.text = (f'Grabbit {APP_VERSION}  ·  {engine}  ·  '
                            f'{shown_count}{total} download(s), {active} active')

    def _show_notice(self, total: int):
        """Say why there is nothing in the list, where it would be."""
        if self._matching:
            instead = self.scroll
        else:
            if self.notice is None:
                self.notice = ListNotice()
            instead = self.notice
            if total:
                self.notice.say('No downloads match this filter', button='Clear filter',
                                action=self._clear_filter)
            elif not self.engine.connected and not self.engine.failing:
                self.notice.say('Starting the downloader…')
            else:
                self.notice.say('No downloads', 'Paste a link above, or share one to Grabbit '
                                'from another app.')
        if instead.parent is None:
            other = self.notice if instead is self.scroll else self.scroll
            if other is not None and other.parent is not None:
                self.list_slot.remove_widget(other)
            self.list_slot.add_widget(instead)

    def _show_trouble(self):
        """The list is not being kept up to date: why, above it, and Retry."""
        text = self.engine.failing
        if not text:
            if self.trouble is not None and self.trouble.parent is not None:
                self.list_slot.remove_widget(self.trouble)
            return
        if self.trouble is None:
            self.trouble = TroubleBanner(on_retry=lambda: self.engine.launch())
        self.trouble.label.text = text
        if self.trouble.parent is None:
            # The last child of a column is the one at its top.
            self.list_slot.add_widget(self.trouble, index=len(self.list_slot.children))

    def on_stop(self):
        # The window is going; the downloads are not (host.py).
        self.settings.save()
        self.engine.shutdown()


if __name__ == '__main__':
    GrabbitApp().run()
