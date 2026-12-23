"""One download in the list.

The desktop shows eleven columns. A phone cannot, so the same facts are
arranged as a name, a bar and a line of detail underneath - and the things
you actually do to a download are buttons: pause or carry on, share, details,
remove. Holding one picks
it out, as holding an item does in Android's own lists, and from then on a
tap picks or drops a download rather than acting on it (main.py).

The list itself (TaskList) makes rows only for what is on screen and a few
either side, so a long history costs no more to draw than a short one.
"""

import time

from kivy.animation import Animation
from kivy.clock import Clock
from kivy.core.window import Window
from kivy.metrics import dp
from kivy.uix.boxlayout import BoxLayout
from kivy.uix.button import Button
from kivy.uix.label import Label
from kivy.uix.widget import Widget

from grabbit.tasks import State
from grabbit.util import human_eta, human_size, human_speed

from ..files import finished
from . import theme
from .motion import Ripple, blend, fade_in, CHANGE
from .widgets import Card, FlatButton, IconButton, KindGlyph, ProgressTrack

ROW_HEIGHT = dp(96)
ROW_SPACING = dp(8)
# From the top of one row to the top of the next.
STEP = ROW_HEIGHT + ROW_SPACING
# Rows kept made above and below the screen, so a fling finds them there.
NEARBY = 4
# Rows no longer needed that are kept to be given another download.
SPARES = 6

# A long press, as Android times one: how long a finger rests, and how far it
# may wander meanwhile.
HOLD = 0.5
WANDER = dp(12)

# A card on the list; the graph's download, and a picked-out one, in the
# colour Material gives what is chosen.
FILL = theme.SURFACE_CONTAINER
CHOSEN_FILL = theme.SECONDARY_CONTAINER


def toggle_kind(task) -> str:
    """The symbol on a download's own button: carry on with a paused one, try
    a failed one again, pause anything else under way - seeding too. A
    completed download has none; it has share instead."""
    if task.state == State.PAUSED:
        return 'play'
    if task.state == State.ERROR:
        return 'retry'
    return 'pause'


def detail_line(task) -> str:
    """Everything the desktop's columns say, in one sentence."""
    if task.state == State.ERROR:
        # What went wrong can run long; the details sheet has all of it.
        return '   ·   '.join(b for b in ('Failed', task.error) if b)
    bits = [task.status_text]
    if task.total:
        bits.append(f'{human_size(task.done)} / {human_size(task.total)}')
    elif task.done:
        bits.append(human_size(task.done))
    if task.down_speed:
        bits.append(f'↓ {human_speed(task.down_speed)}')
    if task.up_speed:
        bits.append(f'↑ {human_speed(task.up_speed)}')
    if task.eta:
        bits.append(human_eta(task.eta))
    if task.is_torrent and task.connections:
        bits.append(f'{task.seeds} seed(s), {max(0, task.connections - task.seeds)} peer(s)')
    return '   ·   '.join(b for b in bits if b)


class TaskRow(Card):
    """A card per download: glyph, name, progress, detail - and its buttons:
    pause or carry on until it is finished, share once it is, details and
    remove.

    on_select picks it for the graph and on_open opens what it made - a tap
    on the name or the detail does whichever fits; on_toggle is the pause
    button's; on_hold is a long press, and on_choose a tap while downloads
    are being picked out. Each is called with the download's id.
    """

    def __init__(self, on_select=None, on_details=None, on_toggle=None, on_remove=None,
                 on_open=None, on_share=None, on_hold=None, on_choose=None, **kwargs):
        super().__init__(orientation='vertical', size_hint_y=None, height=ROW_HEIGHT,
                         padding=[dp(16), dp(8), dp(6), dp(12)], spacing=dp(6),
                         radius=theme.MEDIUM, fill=FILL, **kwargs)
        self.task_id = ''
        self.finished = False
        self.complete = False       # done with: share in place of pause
        # None as usual; while downloads are being picked out, whether this one is.
        self.choosing = None
        self._fill = FILL
        self._on_hold, self._on_choose = on_hold, on_choose
        self._hold = None           # (touch, timer) while a long press is waited for
        self._shown = None          # what show() last drew, so as to draw only changes
        # The whole card ripples under a finger, as a row of Android's own
        # lists does - but for its buttons, which ripple by themselves.
        self.ripple = Ripple(self, radius=dp(theme.MEDIUM), color=theme.ON_SURFACE)
        self._pressing = None

        self.heading = BoxLayout(size_hint_y=None, height=dp(40), spacing=dp(12))
        self.glyph = KindGlyph()
        self.title = Button(text='', color=theme.ON_SURFACE, font_size=theme.BODY_LARGE,
                            halign='left',
                            valign='middle', shorten=True, shorten_from='right',
                            background_normal='', background_down='',
                            background_color=theme.TRANSPARENT)
        self.title.bind(size=lambda widget, value: setattr(widget, 'text_size', value))
        # The name opens what a finished download made, and otherwise picks
        # the download the graph is drawing.
        self.title.bind(on_release=lambda button: self._tap(
            button, on_open if self.finished else on_select))

        def icon(kind, action):
            button = IconButton(kind)
            button.bind(on_release=lambda pressed: self._tap(pressed, action))
            return button

        self.toggle_button = icon('pause', on_toggle)
        self.share_button = icon('share', on_share)
        self.details_button = icon('info', on_details)
        self.remove_button = icon('close', on_remove)
        self.heading.add_widget(self.glyph)
        self.heading.add_widget(self.title)

        self.bar = ProgressTrack()
        # The detail line is a button too, as the name is - so it behaves
        # inside a scrolling list - and does what a tap on the name does.
        self.detail = Button(text='', color=theme.ON_SURFACE_VARIANT, font_size=theme.BODY_SMALL,
                             halign='left',
                             valign='middle', size_hint_y=None, height=dp(20),
                             shorten=True, shorten_from='right',
                             background_normal='', background_down='',
                             background_color=theme.TRANSPARENT)
        self.detail.bind(size=lambda widget, value: setattr(widget, 'text_size', value))
        self.detail.bind(on_release=lambda pressed: self._tap(
            pressed, on_open if self.finished else on_select))

        self.add_widget(self.heading)
        self.add_widget(self.bar)
        self.add_widget(self.detail)
        self._arrange()

    def show(self, task, selected: bool = False, choosing=None):
        """selected: the graph's download. choosing: None as usual, or - while
        downloads are being picked out - whether this one is."""
        whole = finished(task)
        line = detail_line(task)
        kind = toggle_kind(task)
        name = task.name or task.source
        # Asked every second for every row on screen: nothing is touched
        # unless something it shows has changed.
        shown = (task.id, name, task.state, task.progress, line, kind, whole, task.kind,
                 str((task.media or {}).get('quality', '')), selected, choosing)
        if shown == self._shown:
            return
        self._shown = shown
        same = task.id == self.task_id
        self.task_id = task.id
        self.finished = whole
        self.complete = task.state == State.COMPLETED
        self.choosing = choosing
        if choosing is None:
            self.glyph.show(task)
        else:
            self.glyph.show_choice(choosing)
        self.title.text = name
        self.bar.show(task.progress, theme.state_color(task.state), glide=same)
        self.detail.text = line
        if kind != self.toggle_button.kind:
            self.toggle_button.kind = kind
            self.toggle_button._redraw()
        self.detail.color = theme.state_color(task.state) if task.state in (
            State.ERROR, State.COMPLETED, State.SEEDING) else theme.ON_SURFACE_VARIANT
        fill = CHOSEN_FILL if (selected if choosing is None else choosing) else FILL
        if fill != self._fill:
            self._fill = fill
            self.set_fill(fill)
        self._arrange()

    def _buttons(self):
        """The icon buttons, those on the row just now or not."""
        return self.toggle_button, self.share_button, self.details_button, self.remove_button

    def in_use(self) -> bool:
        """A finger is on it, so it cannot be given to another download yet."""
        if self._pressing is not None and self._pressing.time_end == -1:
            return True
        return any(button.state == 'down' for button in (self.title, self.detail, *self._buttons()))

    def landing(self):
        """What a finger coming down on the row means to act on: the download, and
        what its pause button did then."""
        return self.task_id, self.toggle_button.kind

    def _moved_on(self, touch, button=None) -> bool:
        """Whether the row is no longer what the finger came down on: its download
        gone from the list or another in its place, or - for the pause button -
        the button now does something else."""
        if not self.task_id:
            return True
        landed = touch.ud.get('grabbit.landed') if touch is not None else None
        if landed is None:
            return False
        task_id, kind = landed
        return task_id != self.task_id or (button is self.toggle_button and kind != button.kind)

    def reset(self):
        """Forget the download it showed, once off the list, ready for another."""
        if self._hold is not None:
            self._hold[1].cancel()
            self._hold = None
        self._pressing = None
        for effect in (self.ripple, *(button.ripple for button in self._buttons())):
            effect.release()            # which only starts it fading
            Animation.cancel_all(effect)
            effect.glow = 0
        Animation.cancel_all(self, 'opacity')
        self.opacity = 1
        self.task_id, self._shown = '', None
        self._fill = FILL
        blend(self._fill_color, FILL, widget=self)      # off screen: at once

    def _arrange(self):
        """The buttons this download has now: none while picking; pause or
        carry on until it is complete - a seeding torrent can be paused - and
        share once it is. Taken out rather than hidden - a hidden button is
        still there to be touched."""
        if self.choosing is not None:
            wanted = []
        else:
            wanted = [self.share_button if self.complete else self.toggle_button,
                      self.details_button, self.remove_button]
        buttons = self._buttons()
        if [w for w in reversed(self.heading.children) if w in buttons] == wanted:
            return
        for button in buttons:
            if button.parent is not None:
                self.heading.remove_widget(button)
        for button in wanted:
            self.heading.add_widget(button)

    def _tap(self, button, action):
        # The finger that held a download down, lifted, is not also a tap.
        touch = button.last_touch
        if touch is not None and touch.ud.get('grabbit.held'):
            return
        if action is not None and not self._moved_on(touch, button):
            action(self.task_id)

    # ------------------------------------------------------------- touches
    def on_touch_down(self, touch):
        if not self.collide_point(*touch.pos) or touch.is_mouse_scrolling:
            return super().on_touch_down(touch)
        # The list has noted this as the finger landed (TaskList._landed); a
        # touch that came straight here lands now.
        touch.ud.setdefault('grabbit.landed', self.landing())
        if not any(b.parent is not None and b.collide_point(*touch.pos) for b in self._buttons()):
            self._pressing = touch
            self.ripple.press(touch.pos)
        if self.choosing is not None:
            # While picking, the whole card is one thing to tap.
            touch.grab(self)
            return True
        handled = super().on_touch_down(touch)
        self._wait_for_hold(touch)
        return handled

    def on_touch_up(self, touch):
        if touch is self._pressing:
            self._pressing = None
            self.ripple.release()
        if self._hold is not None and self._hold[0] is touch:
            self._hold[1].cancel()
            self._hold = None
        if touch.grab_current is self:
            touch.ungrab(self)
            if (self.choosing is not None and self.collide_point(*touch.pos) and self._on_choose
                    and not self._moved_on(touch)):
                self._on_choose(self.task_id)
            return True
        return super().on_touch_up(touch)

    def _wait_for_hold(self, touch):
        """Count a finger resting here as a long press - from when it landed,
        since the list keeps a touch a moment before handing it on."""
        if self._hold is not None:
            self._hold[1].cancel()
        start = touch.spos

        def held(_):
            self._hold = None
            if touch.time_end != -1 or self.choosing is not None or self.parent is None:
                return                  # lifted, or already picking
            moved = ((touch.sx - start[0]) * Window.width) ** 2 + (
                (touch.sy - start[1]) * Window.height) ** 2
            if moved > WANDER ** 2 or self._moved_on(touch):
                return                  # a scroll, not a press - or another download now
            touch.ud['grabbit.held'] = True
            if self._on_hold is not None:
                self._on_hold(self.task_id)

        self._hold = (touch, Clock.schedule_once(
            held, max(0.0, HOLD - (time.time() - touch.time_start))))


class TaskList(Widget):
    """The list of downloads, however long, with rows made only for those on
    screen and a few either side; the rest are only room in its height. A row
    that scrolls well away is given to the next download that needs one.

    order is every download listed, top first - what picking and Select all act
    on - and rows those that have a row just now, by id. make() makes a row;
    show(row, id) brings one up to date, and answers False for a download that
    has gone.
    """

    def __init__(self, scroll, make, show, **kwargs):
        super().__init__(size_hint_y=None, height=0, **kwargs)
        self.scroll, self._make, self._show = scroll, make, show
        self.order = []
        self.rows = {}
        self._places = {}           # id -> how far down the list
        self._spare = []
        self._built = (0, 0)        # the places rows were last made for
        self._new = set()           # downloads just added, to fade in
        self._changing = False
        # How far down the screen's top is, and the window that was so in: how
        # far below the top of the app's window, and how tall.
        self._at, self._gap, self._tall = 0.0, 0.0, scroll.height
        self._settle = Clock.create_trigger(self._stay, -1)
        self.bind(pos=self._place, size=self._place)
        scroll.bind(scroll_y=self._look, height=self._look, on_touch_down=self._landed)
        scroll.bind(scroll_y=self._scrolled_to, pos=self._settle, size=self._settle)

    def set_order(self, ids, new=()):
        """The list is now these. What was at the top of the screen stays
        there - unless that was the top of the list, where what is new belongs.
        new: the ones that were not downloads a moment ago."""
        ids = list(ids)
        self._new.update(new)
        if ids == self.order:
            self.update()
            return
        offset = self._offset()
        places = {task_id: place for place, task_id in enumerate(ids)}
        if offset >= 1:
            first = int(offset // STEP)
            # The first on screen that is still listed, or else the nearest above.
            for place in [*range(first, len(self.order)), *range(min(first, len(self.order)) - 1, -1, -1)]:
                if self.order[place] in places:
                    offset += (places[self.order[place]] - place) * STEP
                    break
        self.order, self._places = ids, places
        height = max(0, len(ids) * STEP - ROW_SPACING)
        self._changing = True
        self._go(offset, height)
        self._changing = False
        self._sync(force=True)
        self.update()

    def to_top(self):
        effect = self.scroll.effect_y
        if effect is not None:
            effect.velocity = 0         # a fling would carry on from there
            effect.trigger_velocity_update.cancel()
        self._go(0, self.height)

    def update(self):
        """Bring the rows there are up to date."""
        for task_id, row in self.rows.items():
            self._show(row, task_id)

    def _offset(self) -> float:
        """How far the top of the screen is below the top of the list."""
        room = self.height - self.scroll.height
        return room * (1 - min(1.0, max(0.0, self.scroll.scroll_y))) if room > 0 else 0.0

    def _go(self, offset, height):
        """The list this tall, seen from this far down."""
        room = height - self.scroll.height
        scroll_y = 1 - min(max(offset, 0), room) / room if room > 0 else 1.0
        self.scroll.scroll_y = scroll_y
        self.height = height
        # A list still flung keeps its own note of where it is.
        effect = self.scroll.effect_y
        if effect is not None and room > 0:
            effect.value = effect.max * scroll_y
        self._at = min(max(offset, 0), max(room, 0))

    def _scrolled_to(self, *_):
        # Not while the window has just changed size: _stay has yet to see to
        # where that left it.
        if not self._changing and self.scroll.height == self._tall:
            self._at = self._offset()

    def _stay(self, *_):
        """The window onto the list has moved or changed size - for a banner,
        the graph, the buttons for what is picked: the rows stay where they were
        on screen. At the top of the list it stays at the top."""
        gap = Window.height - self.scroll.top
        offset = self._at + gap - self._gap if self._at >= 1 else 0
        self._gap, self._tall = gap, self.scroll.height
        self._changing = True
        self._go(offset, self.height)
        self._changing = False
        self._sync(force=True)

    def _landed(self, scroll, touch):
        """Note which download a finger came down on. The list hands the touch to
        a row a moment later, and by then another may be in that place."""
        if touch.is_mouse_scrolling or not scroll.collide_point(*touch.pos):
            return
        x, y = scroll.to_local(*touch.pos)
        row = next((row for row in self.rows.values() if row.collide_point(x, y)), None)
        touch.ud['grabbit.landed'] = row.landing() if row is not None else ('', '')

    def _look(self, *_):
        if not self._changing:
            self._sync()

    def _sync(self, force=False):
        """Make rows for what is on screen and near it, and let the rest go."""
        count = len(self.order)
        offset = self._offset()
        first = max(0, int(offset // STEP))
        last = min(count, int((offset + self.scroll.height) // STEP) + 1)
        low, high = self._built
        if not force and low <= max(0, first - 1) and min(count, last + 1) <= high:
            return
        low, high = max(0, first - NEARBY), min(count, last + NEARBY)
        self._built = (low, high)
        wanted = self.order[low:high]
        keep = set(wanted)
        for task_id, row in list(self.rows.items()):
            if task_id not in self._places or (task_id not in keep and not row.in_use()):
                self._retire(task_id)
        for task_id in wanted:
            if task_id in self.rows:
                continue
            row = self._spare.pop() if self._spare else self._make()
            # Filled in before it is on screen, so its colour does not fade over.
            if self._show(row, task_id) is False:
                self._spare.append(row)
                continue
            self.rows[task_id] = row
            self.add_widget(row)
            if task_id in self._new:
                fade_in(row, CHANGE)
        self._new.difference_update(wanted)
        self._place()

    def _retire(self, task_id):
        row = self.rows.pop(task_id)
        self.remove_widget(row)
        # One with a finger on it is dropped: given to another download, the
        # finger lifting would act on that one.
        pressed = row.in_use()
        row.reset()
        if not pressed and len(self._spare) < SPARES:
            self._spare.append(row)

    def _place(self, *_):
        for task_id, row in self.rows.items():
            place = self._places.get(task_id)
            if place is not None:
                row.width = self.width
                row.pos = (self.x, self.top - ROW_HEIGHT - place * STEP)


class ListNotice(BoxLayout):
    """What stands where the list would, when there is nothing to list: what
    is so, what to do about it, and a button where one helps."""

    def __init__(self, **kwargs):
        super().__init__(orientation='vertical', spacing=dp(8),
                         padding=[dp(24), dp(32), dp(24), 0], **kwargs)
        self.title = self._line(theme.ON_SURFACE, theme.TITLE_MEDIUM)
        self.note = self._line(theme.ON_SURFACE_VARIANT, theme.BODY_MEDIUM)
        self.button = FlatButton(style='tonal', size_hint_x=None, height=dp(48),
                                 pos_hint={'center_x': 0.5})
        self.button.bind(on_release=lambda *_: self._action and self._action())
        self._action = None
        self._said = None
        self.add_widget(self.title)
        self.add_widget(self.note)
        self.add_widget(Widget())           # keeps them at the top

    @staticmethod
    def _line(color, size):
        label = Label(color=color, font_size=size, halign='center', valign='top',
                      size_hint_y=None, height=0)
        label.bind(width=lambda widget, width: setattr(widget, 'text_size', (width, None)),
                   texture_size=lambda widget, value: setattr(widget, 'height',
                                                              value[1] if widget.text else 0))
        return label

    def say(self, title, note='', button='', action=None):
        if (title, note, button) == self._said:
            return
        self._said = (title, note, button)
        self.title.text, self.note.text = title, note
        self._action = action
        if self.button.parent is not None:
            self.remove_widget(self.button)
        if button:
            self.button.text = button            # as wide as its words
            self.add_widget(self.button, index=1)       # above the filler


class TroubleBanner(Card):
    """The downloader is in trouble: what it says, and Retry."""

    def __init__(self, on_retry, **kwargs):
        super().__init__(size_hint_y=None, height=dp(72), spacing=dp(8), radius=theme.MEDIUM,
                         fill=theme.ERROR_CONTAINER, border=theme.TRANSPARENT,
                         padding=[dp(16), dp(8), dp(8), dp(8)], **kwargs)
        self.label = Label(color=theme.ON_ERROR_CONTAINER, font_size=theme.BODY_MEDIUM,
                           halign='left', valign='middle')
        self.label.bind(size=lambda widget, value: setattr(widget, 'text_size', value))
        self.retry = FlatButton(text='Retry', style='tonal', size_hint_x=None, height=dp(48))
        self.retry.bind(on_release=lambda *_: on_retry())
        self.add_widget(self.label)
        self.add_widget(self.retry)
