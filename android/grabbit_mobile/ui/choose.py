"""What to make of a link, asked once it is known what the link is.

The desktop shows a card for every pasted link, holding the choices that link
allows; this is that card, full screen. A video can be kept as a video at a
chosen quality, as its sound, as a GIF, or as one picture - chosen by
scrubbing through it, with the frame under the slider read straight from the
stream (grabbit.frames), so nothing is downloaded to find it. A post of several
photos and videos, or a playlist, shows them all in a grid, to untick the ones
not wanted.
"""

import http.client
import logging
import threading
import time
import urllib.error
import urllib.request
from collections import deque
from io import BytesIO

from kivy.animation import Animation
from kivy.clock import Clock
from kivy.core.image import Image as CoreImage, ImageData
from kivy.core.window import Window
from kivy.graphics import Color, Ellipse, InstructionGroup, Line, RoundedRectangle, Triangle
from kivy.graphics.texture import Texture
from kivy.metrics import dp
from kivy.properties import NumericProperty
from kivy.uix.behaviors import ButtonBehavior
from kivy.uix.boxlayout import BoxLayout
from kivy.uix.floatlayout import FloatLayout
from kivy.uix.gridlayout import GridLayout
from kivy.uix.image import Image
from kivy.uix.label import Label
from kivy.uix.modalview import ModalView
from kivy.uix.widget import Widget

from grabbit import analyze as analyze_mod
from grabbit import choices, frames
from grabbit.tasks import State
from grabbit.util import human_duration, human_size, site_name

from . import theme
from .motion import CHANGE, Entrance, blend, fade_in, ripple
from .scrolling import TouchScroll
from .widgets import Card, ChipWrap, FlatButton, IconButton, SegmentedRow, top_bar

log = logging.getLogger(__name__)

# Kivy's JPEG and PNG reader, used on its own so that a picture can be decoded
# off the interface thread: only the texture has to be made on it.
try:
    from kivy.core.image import _img_sdl2
except ImportError:
    _img_sdl2 = None

READING = 'Reading link…'
SLOW_AFTER = 10                 # seconds before the page says it is still reading
TIMEOUT = 10                    # to connect, or to wait for more of a picture
DEADLINE = 30                   # for the whole picture, however slowly it comes
RETRY_AFTER = 0.5
MOST_BYTES = 8 << 20
LARGEST = 2048                  # a side; some phones draw nothing larger as one texture
GRID_GAP = dp(6)

TYPES = [('video', 'Video'), ('audio', 'Audio'), ('gif', 'GIF'), ('image', 'Image')]
CONTAINERS = [('mp4', 'MP4'), ('mkv', 'MKV'), ('any', 'Original')]
# The desktop's audio formats (grabbit.choices), from MP3 to FLAC, WAV and the
# site's own sound, not converted.
AUDIO = [(f'audio_{value}', label.split(' (')[0] if value != 'best' else 'Original')
         for value, label in choices.AUDIO_FORMATS]

# A browser's name, for sites that turn away anything else asking for a picture.
_AGENT = ('Mozilla/5.0 (Linux; Android 14) AppleWebKit/537.36 '
          '(KHTML, like Gecko) Chrome/141.0.0.0 Mobile Safari/537.36')


def media_items(analysis) -> list:
    """The videos and sounds behind a link - what the type choice applies to."""
    probe = getattr(analysis, 'probe', None)
    if probe is None or analysis.kind not in (analyze_mod.KIND_MEDIA, analyze_mod.KIND_GALLERY,
                                              analyze_mod.KIND_PLAYLIST):
        return []
    return [item for item in probe.items
            if not item.optional and not (item.kind == 'image' and item.direct_url)]


def post_items(analysis) -> list:
    """(place, item) for each photo or video in a post or playlist - what is
    ticked or not in its grid. A slideshow's soundtrack is left to the PC."""
    probe = getattr(analysis, 'probe', None)
    if probe is None or analysis.kind not in (analyze_mod.KIND_GALLERY,
                                              analyze_mod.KIND_PLAYLIST):
        return []
    return [(place, item) for place, item in enumerate(probe.items) if not item.optional]


def summary(analysis) -> tuple:
    """(title, one line about it) for any kind of link."""
    kind = analysis.kind
    probe = getattr(analysis, 'probe', None)
    if kind == analyze_mod.KIND_ERROR:
        return analysis.url, analysis.error or 'That link could not be read'
    if kind == analyze_mod.KIND_MAGNET:
        info = analysis.magnet or {}
        return (info.get('name') or 'Magnet link',
                'BitTorrent · fetching the file list')
    if kind == analyze_mod.KIND_TORRENT and analysis.torrent_info is not None:
        meta = analysis.torrent_info
        count = len(meta.files)
        return meta.name or 'Torrent', (f'BitTorrent · {count} file{"s" if count != 1 else ""}'
                                        f' · {human_size(meta.total_size)}')
    if kind == analyze_mod.KIND_METALINK:
        files = analysis.metalink_files
        total = sum(f.size for f in files)
        return (files[0].name if len(files) == 1 else f'{len(files)} files',
                ' · '.join(b for b in ('Metalink', human_size(total)) if b))
    if kind == analyze_mod.KIND_FILE:
        bits = [analysis.content_type or 'File', human_size(analysis.filesize),
                site_name(analysis.url)]
        return analysis.filename or analysis.url, ' · '.join(b for b in bits if b)
    if probe is None:
        return analysis.title or analysis.url, ''
    bits = [probe.site or site_name(analysis.url), probe.uploader]
    if kind == analyze_mod.KIND_MEDIA:
        item = probe.items[0]
        bits.append(human_duration(item.duration))
        if probe.is_live:
            bits.append('LIVE')
    else:
        photos = sum(1 for i in probe.items if i.kind == 'image')
        videos = sum(1 for i in probe.items if i.kind == 'video')
        sounds = sum(1 for i in probe.items if i.kind == 'audio' and not i.optional)
        for count, word in ((photos, 'photo'), (videos, 'video'), (sounds, 'sound')):
            if count:
                bits.append(f'{count} {word}{"s" if count != 1 else ""}')
    return probe.title or analysis.url, ' · '.join(b for b in bits if b)


def picture_url(analysis) -> tuple:
    """(url, headers) of the picture that best stands for a link, if any."""
    probe = getattr(analysis, 'probe', None)
    if probe is None or not probe.items:
        return '', {}
    item = probe.items[0]
    return (item.preview or item.thumbnail or probe.thumbnail), (item.headers or {})


def preview_urls(analysis) -> tuple:
    """(urls to try in turn, headers) for the picture that stands for a link."""
    url, headers = picture_url(analysis)
    if not url:
        return [], {}
    probe = analysis.probe
    item = probe.items[0]
    urls = [url, item.preview, item.thumbnail, probe.thumbnail]
    return list(dict.fromkeys(u for u in urls if u)), headers


class Stopped(Exception):
    """The page closed while its picture was still coming."""


class TooSlow(Exception):
    """The picture did not arrive in DEADLINE seconds."""


def fetch_picture(url: str, headers: dict, cancelled=lambda: False) -> bytes:
    """A picture's bytes, asked for a second time if the connection let it down."""
    for again in (False, True):
        try:
            return _fetch(url, headers, cancelled)
        except Exception as exc:
            if again or cancelled() or not _passing(exc):
                raise
            time.sleep(RETRY_AFTER)


def _passing(exc) -> bool:
    """Whether asking again may well work."""
    if isinstance(exc, urllib.error.HTTPError):
        return exc.code in (408, 429, 500, 502, 503, 504)
    return isinstance(exc, (OSError, http.client.HTTPException))


def _fetch(url: str, headers: dict, cancelled) -> bytes:
    """One attempt, with the certificate bundle Android does not supply."""
    from grabbit import updates
    request = urllib.request.Request(url, headers={'User-Agent': _AGENT, **(headers or {})})
    until = time.monotonic() + DEADLINE
    data = bytearray()
    with urllib.request.urlopen(request, timeout=TIMEOUT,
                                context=updates.ssl_context()) as response:
        while len(data) < MOST_BYTES:
            if cancelled():
                raise Stopped()
            if time.monotonic() > until:
                raise TooSlow()
            piece = response.read1(1 << 16)     # what has come, not a full block
            if not piece:
                # read1 ends quietly when the line drops part way.
                if response.length:
                    raise http.client.IncompleteRead(bytes(data), response.length)
                break
            data += piece
    return bytes(data)


PNG = b'\x89PNG\r\n\x1a\n'
JPEG = b'\xff\xd8\xff'


def texture_from(data: bytes):
    """A texture for a JPEG or PNG; made on the interface thread, as Kivy needs."""
    return CoreImage(BytesIO(data), ext='png' if data.startswith(PNG) else 'jpg').texture


def drawable(data: bytes) -> bytes:
    """A picture in a form Kivy reads everywhere.

    That is JPEG and PNG. Anything else - WebP, which YouTube likes for
    thumbnails, or AVIF - goes through the FFmpeg the app carries anyway and
    comes out a JPEG. Slow enough to belong on a worker thread.
    """
    return data if data.startswith((PNG, JPEG)) else _to_jpeg(data)


def decode(data: bytes):
    """A picture's pixels, ready for upload(). Safe off the interface thread;
    where Kivy has no such reader, the bytes are passed on as they are."""
    if _img_sdl2 is None:
        return data
    pixels = _img_sdl2.load_from_memory(data)
    if not pixels:
        raise ValueError('not a picture that can be shown')
    return pixels


def upload(decoded):
    """The texture for what decode() gave: the interface thread's share."""
    if isinstance(decoded, bytes):
        return texture_from(decoded)
    width, height, fmt, pixels, rowlength = decoded
    texture = Texture.create_from_data(ImageData(width, height, fmt, pixels,
                                                 rowlength=rowlength))
    texture.flip_vertical()
    return texture


def load_picture(url: str, headers: dict, side: int = 0, cancelled=lambda: False):
    """A picture fetched and decoded, on a worker thread. `side` cuts it down to
    a tile; without one it is only shrunk if too large to draw."""
    data = fetch_picture(url, headers, cancelled)
    if cancelled():
        raise Stopped()
    data = square(data, side) if side else drawable(data)
    decoded = decode(data)
    if not side and not isinstance(decoded, bytes) and max(decoded[:2]) > LARGEST:
        decoded = decode(small(data, LARGEST // 2))
    return decoded


def small(data: bytes, side: int) -> bytes:
    """A picture no bigger than a tile needs: its shorter side at most `side`
    pixels. Some sites only offer the full photo, and a grid of those, drawn
    whole, would take the memory of a hundred screens."""
    return _to_jpeg(data, side)


def square(data: bytes, side: int) -> bytes:
    """The middle square of a picture, at most `side` pixels across: all a tile
    shows of it, so all that is kept in memory for one."""
    return _to_jpeg(data, side, crop=True)


def _to_jpeg(data: bytes, side: int = 0, crop: bool = False) -> bytes:
    import subprocess
    from grabbit.paths import find_tool
    from grabbit.util import CREATE_NO_WINDOW
    ffmpeg = find_tool('ffmpeg')
    if not ffmpeg:
        return data
    shrink = ['-vf', f"scale=w='if(lt(iw,ih),min({side},iw),-2)':h='if(lt(iw,ih),-2,min({side},ih))'"
              ] if side else []
    if crop:
        shrink = ['-vf', f"crop=w='min(iw,ih)':h='min(iw,ih)':exact=1,"
                         f"scale=w='min({side},iw)':h='min({side},iw)'"]
    result = subprocess.run([ffmpeg, '-v', 'error', '-i', 'pipe:0', '-frames:v', '1', *shrink,
                             '-f', 'image2pipe', '-c:v', 'mjpeg', '-q:v', '3', 'pipe:1'],
                            input=data, capture_output=True, timeout=30,
                            creationflags=CREATE_NO_WINDOW)
    return result.stdout or data


class Tile(ButtonBehavior, FloatLayout):
    """One photo or video of a post, ticked to be saved or not - a touch
    turns it over. Square, its picture cropped to fill it, and dimmed while
    it is not wanted, as the PC's grid does it."""

    def __init__(self, place, item, on_toggle, **kwargs):
        super().__init__(size_hint_y=None, **kwargs)
        self.place = place
        self.item = item
        self.chosen = True
        self._on_toggle = on_toggle
        self.urls = tile_urls(item)
        self.missing = None             # the words shown where a picture failed
        self._retry = None
        self._pressed_retry = False
        radius = [dp(8)]
        with self.canvas.before:
            Color(*theme.SURFACE_CONTAINER_HIGHEST)
            self._ground = RoundedRectangle(radius=radius)
            self._picture_color = Color(1, 1, 1, 0)
            self._picture = RoundedRectangle(radius=radius)
            self._veil_color = Color(0, 0, 0, 0)
            self._veil = RoundedRectangle(radius=radius)
        with self.canvas.after:
            self._edge_color = Color(*theme.PRIMARY)
            self._edge = Line(width=dp(1.2))
            self._mark = InstructionGroup()
        if item.kind in ('video', 'audio'):
            self.badge = Label(text=human_duration(item.duration) if item.duration else '',
                               color=(1, 1, 1, 1), font_size=dp(11), size_hint=(None, None),
                               height=dp(18))
            self.badge.bind(texture_size=lambda label, size: setattr(
                label, 'width', size[0] + dp(22)))
            with self.badge.canvas.before:
                Color(0, 0, 0, 0.6)
                self._pill = RoundedRectangle(radius=[dp(9)])
                Color(1, 1, 1, 1)
                self._play = Triangle()
            self.badge.bind(pos=self._place_badge, size=self._place_badge)
            self.badge.padding = [dp(16), 0, dp(6), 0]
            self.add_widget(self.badge)
        self.bind(width=lambda _, width: setattr(self, 'height', width),
                  pos=self._redraw, size=self._redraw)
        self.ripple = ripple(self, radius=dp(8))

    def _place_badge(self, *_):
        badge = self.badge
        self._pill.pos, self._pill.size = badge.pos, badge.size
        x, middle = badge.x + dp(7), badge.center_y
        self._play.points = [x, middle - dp(4), x, middle + dp(4), x + dp(7), middle]

    def _redraw(self, *_):
        for shape in (self._ground, self._picture, self._veil):
            shape.pos, shape.size = self.pos, self.size
        if hasattr(self, 'badge'):
            self.badge.pos = (self.x + dp(6), self.y + dp(6))
        self._show_choice()

    def show_texture(self, texture):
        """The picture, cropped to the middle square of it."""
        self._clear_missing()
        width, height = texture.size
        side = min(width, height)
        self._picture.texture = texture.get_region((width - side) / 2, (height - side) / 2,
                                                   side, side)
        blend(self._picture_color, (1, 1, 1, 1), widget=self)

    def show_missing(self, retry=None):
        """No picture, said quietly in its place; retry(tile) asks again."""
        self._clear_missing()
        self._retry = retry
        text = 'No preview'
        if retry is not None:
            text += f'\n\n[color={theme.hex_of(theme.PRIMARY)}]Retry[/color]'
        self.missing = Label(text=text, markup=True, color=theme.ON_SURFACE_VARIANT,
                             font_size=dp(12), halign='center', valign='middle',
                             size_hint=(1, 1), pos_hint={'x': 0, 'y': 0})
        self.missing.bind(size=lambda widget, value: setattr(widget, 'text_size', value))
        self.add_widget(self.missing)

    def _clear_missing(self):
        if self.missing is not None:
            self.remove_widget(self.missing)
            self.missing = self._retry = None

    def on_press(self):
        # The middle of a failed tile is its Retry; the rest still ticks it.
        touch = self.last_touch
        self._pressed_retry = (self._retry is not None and touch is not None
                               and abs(touch.x - self.center_x) <= dp(32)
                               and abs(touch.y - self.center_y) <= dp(28))

    def on_release(self):
        if self._pressed_retry and self._retry is not None:
            retry = self._retry
            self._clear_missing()
            retry(self)
            return
        self.set_chosen(not self.chosen)
        self._on_toggle()

    def set_chosen(self, chosen: bool):
        self.chosen = chosen
        self._show_choice()

    def _show_choice(self):
        blend(self._veil_color, (0, 0, 0, 0 if self.chosen else 0.45), widget=self)
        blend(self._edge_color, theme.with_alpha(theme.PRIMARY, 1 if self.chosen else 0),
              widget=self)
        self._edge.rounded_rectangle = (self.x, self.y, self.width, self.height, dp(8))
        # The mark in the corner: a ring, ticked and filled in once chosen.
        # (Not self.right and self.top: mid-layout, they still say the old size.)
        size = dp(22)
        x, y = self.x + self.width - size - dp(6), self.y + self.height - size - dp(6)
        self._mark.clear()
        if self.chosen:
            self._mark.add(Color(*theme.PRIMARY))
            self._mark.add(Ellipse(pos=(x, y), size=(size, size)))
            self._mark.add(Color(*theme.ON_PRIMARY))
            self._mark.add(Line(points=[x + size * 0.28, y + size * 0.50, x + size * 0.44,
                                        y + size * 0.35, x + size * 0.72, y + size * 0.64],
                                width=dp(1.1)))
        else:
            self._mark.add(Color(0, 0, 0, 0.35))
            self._mark.add(Ellipse(pos=(x, y), size=(size, size)))
            self._mark.add(Color(1, 1, 1, 0.9))
            self._mark.add(Line(circle=(x + size / 2, y + size / 2, size / 2 - dp(1)),
                                width=dp(1.1)))


def tile_urls(item) -> list:
    """Where a tile's picture may be had, the smallest first."""
    urls = [item.thumbnail, item.preview, item.direct_url if item.kind == 'image' else '']
    return list(dict.fromkeys(url for url in urls if url))


class TileLoader:
    """Fetches the pictures of the tiles in view, a few at a time and in order,
    off the interface thread; each is shrunk to the tile and decoded there, and
    one is put on screen a frame."""

    WORKERS = 3

    def __init__(self, side: int):
        self.side = side
        self.closed = False
        self._wake = threading.Condition()
        self._wanted = []               # replaced as the grid moves
        self._taken = set()             # being fetched, or fetched
        self._ready = deque()
        self._deliver_later = Clock.create_trigger(self._deliver)
        for number in range(self.WORKERS):
            threading.Thread(target=self._work, name=f'grabbit-tiles-{number}',
                             daemon=True).start()

    def want(self, tiles):
        """These, in this order. What was asked for before and has not been
        started is dropped: it has gone out of view."""
        with self._wake:
            self._wanted = [t for t in tiles if t.urls and t not in self._taken]
            self._wake.notify_all()

    def again(self, tile):
        with self._wake:
            self._taken.discard(tile)
            self._wanted.insert(0, tile)
            self._wake.notify()

    def _next(self):
        with self._wake:
            while not self.closed:
                while self._wanted:
                    tile = self._wanted.pop(0)
                    if tile not in self._taken:
                        self._taken.add(tile)
                        return tile
                self._wake.wait()
        return None

    def _work(self):
        while True:
            tile = self._next()
            if tile is None:
                return
            decoded = None
            for url in tile.urls:
                if self.closed:
                    return
                try:
                    decoded = load_picture(url, tile.item.headers or {}, self.side,
                                           lambda: self.closed)
                    break
                except Exception as exc:
                    log.info('no picture for a tile, %s: %r', url[:80], exc)
            if not self.closed:
                self._ready.append((tile, decoded))
                self._deliver_later()

    def _deliver(self, *_):
        if self.closed or not self._ready:
            return
        tile, decoded = self._ready.popleft()
        if self._ready:
            self._deliver_later()           # the next frame's
        try:
            if decoded is not None:
                tile.show_texture(upload(decoded))
                return
        except Exception as exc:
            log.info('a tile could not be shown: %s', exc)
        tile.show_missing(self.again)

    def close(self):
        with self._wake:
            self.closed = True
            self._wanted = []
            self._wake.notify_all()
        self._ready.clear()
        self._deliver_later.cancel()


class PictureBox(ButtonBehavior, FloatLayout):
    """The page's one picture; a button only while there is something to retry."""

    def __init__(self, can_retry, **kwargs):
        self._can_retry = can_retry
        super().__init__(**kwargs)

    def on_touch_down(self, touch):
        if not self._can_retry():
            return False
        return super().on_touch_down(touch)


class Scrubber(Widget):
    """A slider along a video. Dragging it moves `value` (in seconds); where it
    is let go - or where the finger rests - is where a frame is fetched."""

    value = NumericProperty(0.0)
    duration = NumericProperty(0.0)

    def __init__(self, on_rest=None, **kwargs):
        super().__init__(**kwargs)
        self.size_hint_y = None
        self.height = dp(40)             # a thumb's height, though it draws thinner
        self._on_rest = on_rest
        self._rest = None
        with self.canvas:
            Color(*theme.SECONDARY_CONTAINER)
            self._track = RoundedRectangle(radius=[dp(2)])
            Color(*theme.PRIMARY)
            self._fill = RoundedRectangle(radius=[dp(2)])
            self._knob = Ellipse()
        self.bind(pos=self._redraw, size=self._redraw, value=self._redraw,
                  duration=self._redraw)

    @property
    def _span(self):
        return self.x + dp(12), max(1.0, self.width - dp(24))

    def _redraw(self, *_):
        start, span = self._span
        middle = self.center_y
        fraction = (self.value / self.duration) if self.duration else 0.0
        self._track.pos = (start, middle - dp(2))
        self._track.size = (span, dp(4))
        self._fill.pos = (start, middle - dp(2))
        self._fill.size = (span * fraction, dp(4))
        knob = dp(20)
        self._knob.pos = (start + span * fraction - knob / 2, middle - knob / 2)
        self._knob.size = (knob, knob)

    def _follow(self, x):
        start, span = self._span
        fraction = max(0.0, min(1.0, (x - start) / span))
        self.value = fraction * self.duration
        # Fetch where the finger stops, not everywhere it passes through.
        if self._rest is not None:
            self._rest.cancel()
        self._rest = Clock.schedule_once(lambda _: self._rested(), 0.25)

    def _rested(self):
        self._rest = None
        if self._on_rest:
            self._on_rest(self.value)

    def _hits(self, touch) -> bool:
        """A finger at either end of the track still counts, just past it."""
        return (self.x - dp(12) <= touch.x <= self.right + dp(12)
                and self.y <= touch.y <= self.top)

    def on_touch_down(self, touch):
        if not self._hits(touch) or not self.duration:
            return super().on_touch_down(touch)
        touch.grab(self)
        self._follow(touch.x)
        return True

    def on_touch_move(self, touch):
        if touch.grab_current is self:
            self._follow(touch.x)
            return True
        return super().on_touch_move(touch)

    def on_touch_up(self, touch):
        if touch.grab_current is self:
            touch.ungrab(self)
            self._follow(touch.x)
            return True
        return super().on_touch_up(touch)


def _heading(text):
    label = Label(text=text, color=theme.ON_SURFACE_VARIANT, font_size=theme.TITLE_SMALL,
                  size_hint_y=None, height=dp(28), halign='left', valign='bottom')
    label.bind(size=lambda widget, value: setattr(widget, 'text_size', value))
    return label


def _note(text):
    """A line or two of quieter text, wrapping to the width it is given."""
    note = Label(text=text, color=theme.ON_SURFACE_VARIANT, font_size=theme.BODY_MEDIUM,
                 size_hint_y=None, halign='left', valign='top')
    note.bind(width=lambda widget, width: setattr(widget, 'text_size', (width, None)),
              texture_size=lambda widget, size: setattr(widget, 'height', size[1]))
    return note


# A few choices that share one row (Video, Audio, GIF, Image), and choices as
# wide as their words that wrap (the qualities): Material's segmented button
# and its chips.
OptionRow = SegmentedRow
OptionWrap = ChipWrap


class ChoosePage(Entrance, ModalView):
    """Full screen: the link, what it is, and the choices it allows.

    Opened as soon as Download is touched, reading the link; show() fills it in
    when the answer comes. on_choose gets a dict of the choice - quality,
    container, and for a picture the moment and the file type - or an empty
    one for links that offer no choice.
    """

    def __init__(self, url, settings, on_choose, insets=(0, 0), on_retry=None, **kwargs):
        super().__init__(size_hint=(1, 1), background='', background_color=theme.SURFACE,
                         overlay_color=(0, 0, 0, 0), auto_dismiss=True, **kwargs)
        self.url = url
        self.settings = settings
        self.analysis = None
        self._early = None              # an answer that came before the page had landed
        self._on_choose = on_choose
        self._on_retry = on_retry       # on_retry(page) reads the link again
        self._closed = False
        self._done = False              # Download has been taken up
        self._slow = None
        self._preview = ''              # '', 'loading' or 'failed'
        self._preview_urls = []
        self._preview_headers = {}
        self._frame_error = False
        self._glyph = ''
        self._reader = None
        self._frame_texture = None
        self._picture_texture = None
        self.kind = ''
        self.quality = settings.video_quality or 'best'
        self.container = settings.video_container or 'mp4'
        self.audio = self.quality if self.quality.startswith('audio') else 'audio_mp3'
        self.source = None              # the one video or sound's (grabbit.choices)
        self.frame_format = getattr(settings, 'frame_format', '') or 'png'
        self.frame_at = 0.0
        self.fps = 0.0
        self.tiles = []
        self._tile_loader = None

        top, bottom = insets
        self.column = BoxLayout(orientation='vertical', spacing=dp(10),
                                padding=[dp(18), dp(10) + top, dp(18), dp(14) + bottom])
        self.add_widget(self.column)

        header, self.heading = top_bar('Download', self.dismiss, height=dp(56))
        self.column.add_widget(header)

        # The picture: the link's thumbnail, or the frame being chosen.
        self.picture_card = Card(radius=theme.LARGE, fill=theme.SURFACE_CONTAINER,
                                 size_hint_y=None)
        self.picture_box = PictureBox(self._can_retry_picture)
        self.picture_box.bind(on_release=lambda *_: self.retry_picture())
        self.picture = Image(fit_mode='contain', opacity=0,
                             size_hint=(1, 1), pos_hint={'x': 0, 'y': 0})
        self.picture_note = Label(text='', color=theme.ON_SURFACE_VARIANT,
                                  font_size=theme.BODY_MEDIUM,
                                  size_hint=(1, 1), pos_hint={'x': 0, 'y': 0},
                                  halign='center', valign='middle')
        self.picture_note.bind(size=lambda widget, value: setattr(widget, 'text_size', value))
        self.picture_box.add_widget(self.picture)
        self.picture_box.add_widget(self.picture_note)
        self.picture_card.add_widget(self.picture_box)
        self.column.add_widget(self.picture_card)
        self.column.bind(width=self._size_picture)

        self.title = Label(text=url, color=theme.ON_SURFACE, font_size=theme.TITLE_MEDIUM,
                           size_hint_y=None, halign='left', valign='top',
                           max_lines=2, shorten=True, shorten_from='right')
        self.title.bind(width=lambda widget, width: setattr(widget, 'text_size', (width, None)),
                        texture_size=lambda widget, size: setattr(widget, 'height', size[1]))
        # Kept to a few lines: a long error must not push the buttons off the page.
        self.about = Label(text=READING, color=theme.ON_SURFACE_VARIANT,
                           font_size=theme.BODY_MEDIUM, max_lines=6,
                           size_hint_y=None, halign='left', valign='top')
        self.about.bind(width=lambda widget, width: setattr(widget, 'text_size', (width, None)),
                        texture_size=lambda widget, size: setattr(widget, 'height', size[1]))
        self.column.add_widget(self.title)
        self.column.add_widget(self.about)

        # The choices, rebuilt for each kind of link and each type.
        self.choices = BoxLayout(orientation='vertical', spacing=dp(8), size_hint_y=None)
        self.choices.bind(minimum_height=self.choices.setter('height'))
        self.column.add_widget(self.choices)
        self.filler = Widget()                       # everything else sits at the top
        self.column.add_widget(self.filler)

        buttons = BoxLayout(size_hint_y=None, height=dp(48), spacing=dp(10))
        cancel = FlatButton(text='Cancel', style='outlined')
        cancel.bind(on_release=lambda *_: self.dismiss())
        self.go = FlatButton(text='Download', style='filled')
        self.go.bind(on_release=lambda *_: self.confirm())
        buttons.add_widget(cancel)
        buttons.add_widget(self.go)
        self.buttons = buttons
        self.retry_button = FlatButton(text='Retry', style='tonal')     # only after a failure
        self.retry_button.bind(on_release=lambda *_: self.retry())
        self.column.add_widget(buttons)
        self._enable(False)

    # ------------------------------------------------------------- layout
    def _size_picture(self, *_):
        width = self.column.width - self.column.padding[0] - self.column.padding[2]
        self.picture_card.height = min(width * 9 / 16, Window.height * 0.3)

    def _enable(self, enabled: bool):
        self.go.disabled = not enabled

    # --------------------------------------------------------------- fill
    def show(self, analysis):
        """The link has been read: say what it is, and offer its choices."""
        if self._closed or self.analysis is not None:
            return
        self._stop_waiting()
        if self._anim_alpha < 1:
            self._early = analysis      # filled in once it has stopped moving (on_open)
            return
        self.analysis = analysis
        title, about = summary(analysis)
        self.title.text = title
        self.about.text = about
        failed = analysis.kind == analyze_mod.KIND_ERROR
        self.about.color = theme.ERROR if failed else theme.ON_SURFACE_VARIANT
        pieces = post_items(analysis)
        self._preview_urls, self._preview_headers = preview_urls(analysis)
        self._glyph = self._glyph_for(analysis.kind)
        if len(pieces) > 1:
            self._show_grid(pieces)             # the pictures are in the grid
        elif self._preview_urls:
            self._start_picture()
        else:
            self._sync_note()

        self.items = media_items(analysis)
        self.choices.clear_widgets()
        if self.items:
            single = analysis.kind == analyze_mod.KIND_MEDIA
            item = self.items[0]
            # What the one video or sound is, as it is - its size, its sound.
            self.source = choices.source_of(item) if single else None
            # A track with nothing to see - SoundCloud's - is only ever audio.
            audio_only = single and (item.kind == 'audio' or not self.source.picture)
            offered = [('audio', 'Audio')] if audio_only else [
                t for t in TYPES if t[0] != 'image' or single]
            self.kind = 'audio' if audio_only else self._kind_from(self.quality)
            if single and not audio_only:
                # Nothing to hear: no audio. A GIF kept as a video: a GIF first.
                allowed = [t[0] for t in choices.types(self.source)]
                offered = sorted((t for t in offered if t[0] in allowed),
                                 key=lambda t: allowed.index(t[0]))
                self.kind = choices.first_type(self.source, self.kind)
            self.heights = sorted({h for i in self.items for h in (i.heights or [])},
                                  reverse=True)
            self.choices.add_widget(_heading('Save as'))
            self.type_row = OptionRow(offered, self.kind, self.choose_kind)
            self.choices.add_widget(self.type_row)
            self.detail = BoxLayout(orientation='vertical', spacing=dp(8), size_hint_y=None)
            self.detail.bind(minimum_height=self.detail.setter('height'))
            self.choices.add_widget(self.detail)
            self._show_kind(self.kind)
        elif failed and analysis.url.lower().startswith(('http://', 'https://')):
            self.go.text = 'Save as a file'
        if failed and self._on_retry is not None and self.retry_button.parent is None:
            self.buttons.add_widget(self.retry_button, index=1)    # before Download
        if self.tiles:
            self.choices.add_widget(self.tick_row)
        self._enable(not failed or analysis.url.lower().startswith(('http://', 'https://')))
        if self.tiles:
            self._count_ticked()
        # What the page now says comes up in place, rather than appearing.
        fade_in(self.title, CHANGE)
        fade_in(self.about, CHANGE)
        fade_in(self.choices, CHANGE)

    # ------------------------------------------------------------ reading
    def on_pre_open(self):
        self._closed = False
        self._wait()

    def _wait(self):
        self._stop_waiting()
        self._slow = Clock.schedule_once(self._still_reading, SLOW_AFTER)

    def _stop_waiting(self):
        if self._slow is not None:
            self._slow.cancel()
            self._slow = None

    def _still_reading(self, *_):
        self._slow = None
        if self.analysis is None and not self._closed:
            self.about.text = 'Still reading the link…'

    def retry(self):
        """Back to reading, after a link that could not be read."""
        failed = self.analysis is not None and self.analysis.kind == analyze_mod.KIND_ERROR
        if not failed or self._closed or self._on_retry is None:
            return
        self.analysis = None
        self.buttons.remove_widget(self.retry_button)
        self.title.text = self.url
        self.about.text, self.about.color = READING, theme.ON_SURFACE_VARIANT
        self.go.text = 'Download'
        self._enable(False)
        self._wait()
        self._on_retry(self)

    def on_open(self):
        early, self._early = self._early, None
        if early is not None:
            self.show(early)

    # --------------------------------------------------------------- grid
    def _show_grid(self, pieces):
        """Every photo and video of a post in place of its one picture, three
        across and scrolling, each ticked to begin with."""
        self.column.remove_widget(self.picture_card)
        grid = GridLayout(cols=3, spacing=GRID_GAP, size_hint_y=None)
        grid.bind(minimum_height=grid.setter('height'))
        self.tiles = [Tile(place, item, on_toggle=self._count_ticked) for place, item in pieces]
        for tile in self.tiles:
            grid.add_widget(tile)
        self.grid_scroller = TouchScroll(do_scroll_x=False, bar_width=dp(3),
                                         bar_color=theme.ON_SURFACE_VARIANT,
                                         bar_inactive_color=theme.OUTLINE_VARIANT)
        self.grid = grid
        self.grid_scroller.add_widget(grid)
        place = self.column.children.index(self.filler)
        self.column.remove_widget(self.filler)
        self.column.add_widget(self.grid_scroller, index=place)
        fade_in(self.grid_scroller, CHANGE)

        # How many are ticked, and a way to tick or untick them all at once.
        self.tick_row = BoxLayout(size_hint_y=None, height=dp(36), spacing=dp(8))
        self.ticked_label = Label(text='', color=theme.ON_SURFACE, font_size=theme.BODY_MEDIUM,
                                  halign='left', valign='middle')
        self.ticked_label.bind(size=lambda widget, value: setattr(widget, 'text_size', value))
        self.tick_all_button = FlatButton(text='Deselect', style='text', size_hint_x=None,
                                          width=dp(96))
        self.tick_all_button.bind(on_release=lambda *_: self.tick_all())
        self.tick_row.add_widget(self.ticked_label)
        self.tick_row.add_widget(self.tick_all_button)

        if _img_sdl2 is not None:
            _img_sdl2.init()                    # here, before the workers decode
        # The width a tile will have: the page's, less its sides and the gaps.
        inside = Window.width - self.column.padding[0] - self.column.padding[2]
        self._tile_loader = TileLoader(side=max(1, int((inside - 2 * GRID_GAP) / 3)))
        for tile in self.tiles:
            if not tile.urls:
                tile.show_missing()
        # Asked for once the grid has been laid out, and again as it moves.
        self._look = Clock.create_trigger(self._load_in_view)
        grid.bind(size=self._look)
        self.grid_scroller.bind(size=self._look, scroll_y=self._look)
        self._look()

    def _load_in_view(self, *_):
        """Ask for the pictures on screen, then those just below and above."""
        if self._tile_loader is None:
            return
        view = self.grid_scroller.height
        row = (self.grid.width - 2 * GRID_GAP) / 3 + GRID_GAP
        if view <= 0 or row <= GRID_GAP:
            return
        down = max(0.0, self.grid.height - view) * (1 - min(1.0, max(0.0, self.grid_scroller.scroll_y)))

        def index(offset):
            return 3 * int(max(0.0, offset) // row)
        first, last = index(down), index(down + view) + 3
        near = view / 2
        self._tile_loader.want(self.tiles[first:last] + self.tiles[last:index(down + view + near) + 3]
                               + self.tiles[index(down - near):first])

    def tick_all(self):
        everything = all(tile.chosen for tile in self.tiles)
        for tile in self.tiles:
            tile.set_chosen(not everything)
        self._count_ticked()

    def _count_ticked(self):
        ticked = sum(1 for tile in self.tiles if tile.chosen)
        self.ticked_label.text = f'{ticked} of {len(self.tiles)} selected'
        self.tick_all_button.text = 'Deselect' if ticked == len(self.tiles) else 'Select all'
        self._enable(ticked > 0)

    @staticmethod
    def _glyph_for(kind):
        return {analyze_mod.KIND_MAGNET: 'Magnet link', analyze_mod.KIND_TORRENT: 'Torrent',
                analyze_mod.KIND_METALINK: 'Metalink', analyze_mod.KIND_FILE: 'File',
                analyze_mod.KIND_ERROR: ''}.get(kind, '')

    @staticmethod
    def _kind_from(quality: str) -> str:
        if quality.startswith('audio'):
            return 'audio'
        if quality == 'gif':
            return 'gif'
        return 'video'

    def choose_kind(self, kind: str):
        self._show_kind(kind)
        fade_in(self.detail, CHANGE)

    def _show_kind(self, kind: str):
        self.kind = kind
        self.detail.clear_widgets()
        if kind == 'video':
            # The best is the source as it is: named for what that is, and
            # its size not offered a second time below it.
            top, heights = self.source.size() if self.source else '', self.heights
            if top and heights and heights[0] == self.source.sizes[0][1]:
                heights = heights[1:]
            offered = ([('best', f'Source ({top})' if top else 'Best')]
                       + [(str(h), f'{h}p') for h in heights[:7]])
            if self.quality not in dict(offered):
                self.quality = 'best'
            self.detail.add_widget(_heading('Quality'))
            self.quality_row = OptionWrap(offered, self.quality, self._set('quality'))
            self.detail.add_widget(self.quality_row)
            self.detail.add_widget(_heading('File type'))
            self.container_row = OptionRow(CONTAINERS, self.container, self._set('container'))
            self.detail.add_widget(self.container_row)
        elif kind == 'audio':
            self.detail.add_widget(_heading('File type'))
            # Six of them: chips that wrap, rather than one crowded row.
            self.audio_row = OptionWrap(AUDIO, self.audio, self._choose_audio)
            self.detail.add_widget(self.audio_row)
            self.sound_note = _note('')
            self.detail.add_widget(self.sound_note)
            self._choose_audio(self.audio)
        elif kind == 'gif':
            seconds = int(getattr(self.settings, 'gif_max_seconds', 30) or 0)
            self.detail.add_widget(_note(
                (f'The first {seconds} seconds' if seconds else 'The whole video')
                + f', {getattr(self.settings, "gif_width", 480)} pixels wide, '
                  f'{getattr(self.settings, "gif_fps", 15)} frames a second.'))
        elif kind == 'image':
            self._build_scrubber()
        if kind != 'image':
            self._show_picture()
            self._sync_note()

    def _set(self, name):
        return lambda value: setattr(self, name, value)

    def _sound(self):
        """The source's sound the chosen audio format starts from (Source.sound)."""
        return self.source.sound(self.audio[len('audio_'):]) if self.source else None

    def _choose_audio(self, value):
        self.audio = value
        sound = self._sound()
        self.sound_note.text = f'Source: {sound.describe()}' if sound else ''
        self.sound_note.opacity = 1 if sound else 0

    # ---------------------------------------------------------- one frame
    def _build_scrubber(self):
        item = self.items[0]
        self.detail.add_widget(_heading('Choose the frame'))
        self.scrubber = Scrubber(on_rest=self._want_frame)
        self.scrubber.duration = float(item.duration or 0)
        self.scrubber.value = min(self.frame_at, self.scrubber.duration or self.frame_at)
        self.scrubber.bind(value=lambda *_: self._show_clock())
        self.detail.add_widget(self.scrubber)

        steps = BoxLayout(size_hint_y=None, height=dp(36), spacing=dp(8))
        back = IconButton('previous', color=theme.ON_SURFACE, width=dp(48))
        back.bind(on_release=lambda *_: self._step(-1))
        self.clock = Label(text='', color=theme.ON_SURFACE, font_size=theme.BODY_MEDIUM)
        forward = IconButton('next', color=theme.ON_SURFACE, width=dp(48))
        forward.bind(on_release=lambda *_: self._step(1))
        self.step_back, self.step_forward = back, forward
        for widget in (back, self.clock, forward):
            steps.add_widget(widget)
        self.detail.add_widget(steps)
        self.detail.add_widget(_heading('File type'))
        self.frame_row = OptionRow(frames.IMAGE_TYPES, self.frame_format,
                                   self._set('frame_format'))
        self.detail.add_widget(self.frame_row)
        self._show_clock()
        if self._frame_texture is not None:
            self._show_picture(self._frame_texture)
        self._want_frame(self.scrubber.value)

    def _show_clock(self):
        self.frame_at = self.scrubber.value
        total = self.scrubber.duration
        self.clock.text = (f'{frames.clock(self.frame_at)}  /  {frames.clock(total)}'
                           if total else frames.clock(self.frame_at))

    def _step(self, direction: int):
        """One frame on or back - or a tenth of a second, when the rate is unknown."""
        step = 1.0 / self.fps if self.fps else 0.1
        limit = self.scrubber.duration or (self.frame_at + step)
        self.scrubber.value = max(0.0, min(limit, self.scrubber.value + direction * step))
        self._want_frame(self.scrubber.value)

    def _want_frame(self, seconds: float):
        if self.kind != 'image' or self.analysis is None or self._closed:
            return
        self._frame_error = False
        if self._reader is None:
            item = self.items[0]
            self.picture_note.text = 'Finding the video…'
            self._reader = frames.FrameReader(
                item.url or self.analysis.url, self.settings,
                on_frame=lambda at, data: Clock.schedule_once(lambda _: self._got_frame(at, data)),
                on_error=lambda message: Clock.schedule_once(lambda _: self._frame_failed(message)),
                on_stream=lambda stream: Clock.schedule_once(lambda _: self._got_stream(stream)),
                width=int(max(Window.width, 640)))
        else:
            self.picture_note.text = '' if self._reader.stream is not None else 'Finding the video…'
        self._reader.want(seconds)
        self.picture.color = (1, 1, 1, 0.55)       # dimmed until the new frame arrives

    def _got_stream(self, stream):
        if self._closed:
            return
        self.fps = stream.fps
        if stream.duration and not self.scrubber.duration:
            self.scrubber.duration = stream.duration
            self._show_clock()

    def _got_frame(self, at, data):
        if self._closed:
            return
        try:
            self._frame_texture = texture_from(data)
        except Exception as exc:
            self._frame_failed(f'That frame could not be shown: {exc}')
            return
        if self.kind == 'image':
            self.picture_note.text = ''
            self._show_picture(self._frame_texture)

    def _frame_failed(self, message):
        if self.kind == 'image' and not self._closed:
            self._frame_error = True
            self.picture.color = (1, 1, 1, 1)
            self.picture_note.text = f'{message}\nTap to retry'

    # ------------------------------------------------------------ picture
    def _start_picture(self):
        if _img_sdl2 is not None:
            _img_sdl2.init()
        self._preview = 'loading'
        self._sync_note()
        threading.Thread(target=self._load_picture,
                         args=(self._preview_urls, self._preview_headers),
                         name='grabbit-thumbnail', daemon=True).start()

    def _load_picture(self, urls, headers):
        decoded = None
        for url in urls:
            if self._closed:
                return
            try:
                decoded = load_picture(url, headers, cancelled=lambda: self._closed)
                break
            except Exception as exc:
                log.info('no thumbnail from %s: %r', url[:80], exc)
        if not self._closed:
            Clock.schedule_once(lambda _: self._got_picture(decoded))

    def _got_picture(self, decoded):
        if self._closed:
            return
        self._preview = 'failed'
        if decoded is not None:
            try:
                self._picture_texture = upload(decoded)
                self._preview = ''
            except Exception:
                log.exception('the thumbnail could not be shown')
        if self.kind != 'image':
            self._show_picture()
            self._sync_note()

    def _sync_note(self):
        """What stands where the link's picture should, when not choosing a frame."""
        if self.kind == 'image':
            return
        if not self._preview_urls:
            self.picture_note.text = self._glyph
        else:
            self.picture_note.text = {'loading': 'Loading preview',
                                      'failed': 'Preview unavailable\nTap to retry'}.get(self._preview, '')

    def _can_retry_picture(self) -> bool:
        return self._frame_error if self.kind == 'image' else self._preview == 'failed'

    def retry_picture(self):
        if self._closed or not self._can_retry_picture():
            return
        if self.kind == 'image':
            self._want_frame(self.scrubber.value)
        else:
            self._start_picture()

    def _show_picture(self, texture=None):
        texture = texture or self._picture_texture
        self.picture.color = (1, 1, 1, 1)
        if texture is None:
            Animation.cancel_all(self.picture, 'opacity')
            self.picture.opacity = 0
            return
        self.picture.texture = texture
        if self.picture.opacity == 0:
            fade_in(self.picture, CHANGE)

    # ------------------------------------------------------------- answer
    def choice(self) -> dict:
        """What was chosen, in the terms the engine takes."""
        chosen = self._how()
        if self.tiles:
            chosen['items'] = [tile.place for tile in self.tiles if tile.chosen]
        return chosen

    def _how(self) -> dict:
        if not getattr(self, 'items', None):
            return {}
        if self.kind == 'audio':
            chosen = {'quality': self.audio, 'container': self.container}
            sound = self._sound()
            if sound and sound.id:               # the very one the page named
                chosen['audio_format'] = sound.id
            return chosen
        if self.kind == 'gif':
            return {'quality': 'gif', 'container': self.container}
        if self.kind == 'image':
            return {'quality': 'frame', 'container': self.container,
                    'frame_at': round(self.frame_at, 3), 'frame_format': self.frame_format}
        return {'quality': self.quality, 'container': self.container}

    def confirm(self):
        # A double tap can bring both releases before the page has begun to leave.
        if self._done or self._closed or self.analysis is None or self.go.disabled:
            return
        self._done = True
        chosen = self.choice()
        # Remembered for next time, except a moment in one particular video.
        if chosen.get('quality') and chosen['quality'] != 'frame':
            self.settings.video_quality = chosen['quality']
        if chosen.get('container'):
            self.settings.video_container = chosen['container']
        if chosen.get('frame_format'):
            self.settings.frame_format = chosen['frame_format']
        self.dismiss()
        self._on_choose(self.analysis, chosen)

    def on_dismiss(self):
        self._closed = True
        self._early = None
        self._stop_waiting()
        if self._reader is not None:
            self._reader.close()
            self._reader = None
        if self._tile_loader is not None:
            self._tile_loader.close()
            self._tile_loader = None
