"""Background loading of preview images, each kept only as large as it is shown.

A picture is asked for with the box it goes into, in device pixels (box()), and
a copy that size is what is kept: the full one is dropped as soon as the copy is
made, and the copies are bounded in all. The bytes as fetched are kept too, a
bounded number, so a picture wanted again - scrolled back to, or on a screen of
another scale - is not fetched twice.
"""

import logging
import math
import os
import tempfile
import threading
import urllib.request
from collections import OrderedDict

from PySide6.QtCore import QObject, QRunnable, QSize, QThreadPool, Qt, Signal
from PySide6.QtGui import QImage, QImageReader, QPixmap

log = logging.getLogger(__name__)

_UA = ('Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 '
       '(KHTML, like Gecko) Chrome/141.0.0.0 Safari/537.36')
MAX_BYTES = 12 * 1024 * 1024
CHUNK = 64 * 1024
THREADS = 6
PICTURE_BYTES = 48 * 1024 * 1024        # the scaled copies, in all
SOURCE_BYTES = 24 * 1024 * 1024         # as fetched
PREVIEWS = 2                            # big previews kept

# How a picture goes into its box: filling it and cut evenly at both sides, filling
# it and cut from the top left, whole inside it, or whole as a big preview.
TILE, CARD, FIT, PREVIEW = 'tile', 'card', 'fit', 'preview'

# Large pictures are decoded one at a time: six at once would each need its full size.
_large = threading.Lock()
LARGE_PIXELS = 4_000_000


def box(width: float, height: float, mode: str, ratio: float = 1.0) -> tuple:
    """A place a picture is shown, in device pixels."""
    return max(1, math.ceil(width * ratio)), max(1, math.ceil(height * ratio)), mode


def _scaled(size: QSize, place: tuple) -> QSize:
    """`size` made as small as `place` allows - never larger than it came."""
    width, height, mode = place
    across, down = width / size.width(), height / size.height()
    by = min(1.0, max(across, down) if mode in (TILE, CARD) else min(across, down))
    return QSize(max(1, round(size.width() * by)), max(1, round(size.height() * by)))


def _cut(image: QImage, place: tuple) -> QImage:
    """What of a picture that fills its box shows in it."""
    width, height, mode = place
    if mode not in (TILE, CARD):
        return image
    across = min(image.width(), max(1, round(image.height() * width / height)))
    down = min(image.height(), max(1, round(image.width() * height / width)))
    if (across, down) == (image.width(), image.height()):
        return image
    if mode == CARD:
        return image.copy(0, 0, across, down)
    return image.copy((image.width() - across) // 2, (image.height() - down) // 2, across, down)


def decode(data: bytes, places: list) -> dict:
    """The picture in `data` once for each box; null where it cannot be read."""
    if not data:
        return {place: QImage() for place in places}
    # From a file, as in gifs.py: read through a QBuffer on a thread, Qt's image lock
    # and Python's can be left waiting for each other.
    handle, path = tempfile.mkstemp(prefix='grabbit-thumb-')
    try:
        with os.fdopen(handle, 'wb') as out:
            out.write(data)
        return {place: _read(path, place) for place in places}
    finally:
        try:
            os.remove(path)
        except OSError:
            pass


def _read(path: str, place: tuple) -> QImage:
    reader = QImageReader(path)
    reader.setDecideFormatFromContent(True)
    size = reader.size()
    large = not size.isValid() or size.width() * size.height() > LARGE_PIXELS
    if large:
        _large.acquire()
    try:
        if size.isValid() and not size.isEmpty():
            reader.setScaledSize(_scaled(size, place))     # a JPEG is decoded that small
        image = reader.read()
        if not image.isNull():
            wanted = _scaled(image.size(), place)
            if wanted != image.size():
                image = image.scaled(wanted, Qt.IgnoreAspectRatio, Qt.SmoothTransformation)
            image = _cut(image, place)
        return image
    finally:
        del reader              # lets go of the file
        if large:
            _large.release()


class _Signals(QObject):
    done = Signal(str, object, object)      # url, bytes fetched, {box: QImage}


class _Fetch(QRunnable):
    def __init__(self, url: str, headers: dict, places: list, data, signals: _Signals):
        super().__init__()
        self.url = url
        self.headers = headers or {}
        self.places = list(places)
        self.data = data
        self.cancelled = False
        self.signals = signals

    def _download(self) -> bytes:
        request = urllib.request.Request(self.url, headers={'User-Agent': _UA, **self.headers})
        data = bytearray()
        # Kept short: Qt waits for pooled threads when the app exits, so a
        # thumbnail still fetching would hold the close-down open.
        with urllib.request.urlopen(request, timeout=8) as response:
            while len(data) < MAX_BYTES and not self.cancelled:
                chunk = response.read(min(CHUNK, MAX_BYTES - len(data)))
                if not chunk:
                    break
                data += chunk
        return bytes(data)

    def run(self):
        data, images = None, {}
        try:
            data = self.data if self.data is not None else self._download()
            if self.cancelled:          # it may have stopped halfway
                data = None
            else:
                images = decode(data, self.places)
        except Exception as exc:
            log.debug('thumbnail failed %s: %s', self.url[:80], exc)
            images = {place: QImage() for place in self.places}
        self.signals.done.emit(self.url, data, images)


class ThumbnailLoader(QObject):
    """Fetches images off the GUI thread; `ready` fires with a scaled pixmap.

    Each request has an owner, so that what a window asked for can be dropped
    when it closes or scrolls away (cancel, want).
    """

    ready = Signal(str, object, QPixmap)        # url, box, pixmap

    def __init__(self, parent=None, budget: int = PICTURE_BYTES, max_cache: int = 400):
        super().__init__(parent)
        self._pool = QThreadPool(self)
        self._pool.setMaxThreadCount(THREADS)
        self._cache: OrderedDict = OrderedDict()        # (url, box) -> pixmap
        self._previews: OrderedDict = OrderedDict()
        self._sources: OrderedDict = OrderedDict()      # url -> bytes
        self._queue: OrderedDict = OrderedDict()        # url -> (headers, {box: owners})
        self._running: dict = {}                        # url -> (job, {box: owners})
        self._held: dict = {}                           # owner -> the keys on its screen
        self._signals = _Signals(self)
        self._signals.done.connect(self._on_done)
        self.budget = budget
        self.used = 0
        self._max_cache = max_cache

    def cached(self, url: str, place: tuple) -> QPixmap | None:
        cache = self._previews if place[2] == PREVIEW else self._cache
        pixmap = cache.get((url, place))
        if pixmap is not None:
            cache.move_to_end((url, place))
        return pixmap

    def stale(self, url: str, mode: str) -> QPixmap | None:
        """A copy of another size, to show until the right one is made."""
        for (other, place), pixmap in reversed(self._cache.items()):
            if other == url and place[2] == mode and not pixmap.isNull():
                return pixmap
        return None

    def request(self, url: str, headers: dict | None, place: tuple, owner=None) -> QPixmap | None:
        """Returns the pixmap if cached, else starts a fetch and returns None."""
        if not url:
            return None
        pixmap = self.cached(url, place)
        if pixmap is not None:
            return pixmap
        self._ask(url, headers, place, owner)
        self._pump()
        return None

    def want(self, owner, wanted: list) -> None:
        """All that `owner` has on screen, or close to it, as (url, headers, box) with
        the most urgent first. What it asked for before and is not here is let go."""
        self._forget(owner)
        self._held[owner] = {(url, place) for url, _, place in wanted}
        missing = [w for w in wanted if self.cached(w[0], w[2]) is None]
        for url, headers, place in missing:
            self._ask(url, headers, place, owner)
        for url, _, _ in reversed(missing):
            if url in self._queue:
                self._queue.move_to_end(url, last=False)
        self._pump()

    def cancel(self, owner) -> None:
        """Drop what only `owner` was waiting for, stopping what is being fetched."""
        self._forget(owner)
        self._held.pop(owner, None)
        for job, places in self._running.values():
            if not places:
                job.cancelled = True
        self._pump()

    def drop_previews(self) -> None:
        self._previews.clear()

    def waiting(self) -> int:
        return len(self._queue) + len(self._running)

    def _ask(self, url, headers, place, owner):
        running = self._running.get(url)
        if running:
            running[0].cancelled = False
            running[1].setdefault(place, set()).add(owner)
            return
        places = self._queue.setdefault(url, (headers or {}, {}))[1]
        places.setdefault(place, set()).add(owner)

    def _forget(self, owner):
        everything = [(url, places) for url, (_, places) in self._queue.items()]
        everything += [(url, places) for url, (_, places) in self._running.items()]
        for url, places in everything:
            for place, owners in list(places.items()):
                if owner in owners:
                    owners.discard(owner)
                    if not owners:
                        del places[place]
            if not places:
                self._queue.pop(url, None)

    def _pump(self):
        while self._queue and len(self._running) < THREADS:
            url, (headers, places) = self._queue.popitem(last=False)
            job = _Fetch(url, headers, places, self._sources.get(url), self._signals)
            self._running[url] = job, places
            self._pool.start(job)

    def _on_done(self, url: str, data, images: dict):
        job, places = self._running.pop(url)
        if data:
            self._keep_source(url, data)
        for place, image in images.items():
            if places.pop(place, None) is None:
                continue                # nobody wants it any more
            pixmap = QPixmap() if image.isNull() else QPixmap.fromImage(image)
            self._keep(url, place, pixmap)
            self.ready.emit(url, place, pixmap)
        for place, owners in places.items():    # asked for while it was on its way
            for owner in owners:
                self._ask(url, job.headers, place, owner)
        self._pump()

    def _keep_source(self, url: str, data: bytes):
        if len(data) > SOURCE_BYTES // 4:
            return
        self._sources[url] = data
        self._sources.move_to_end(url)
        total = sum(map(len, self._sources.values()))
        while total > SOURCE_BYTES:
            total -= len(self._sources.popitem(last=False)[1])

    def _keep(self, url: str, place: tuple, pixmap: QPixmap):
        if place[2] == PREVIEW:
            self._previews[url, place] = pixmap
            while len(self._previews) > PREVIEWS:
                self._previews.popitem(last=False)
            return
        old = self._cache.pop((url, place), None)
        if old is not None:
            self.used -= old.width() * old.height() * 4
        self._cache[url, place] = pixmap
        self.used += pixmap.width() * pixmap.height() * 4
        if self.used <= self.budget and len(self._cache) <= self._max_cache:
            return
        held = set().union(*self._held.values(), {(url, place)})     # what is on screen stays
        for key in [k for k in self._cache if k not in held]:
            gone = self._cache.pop(key)
            self.used -= gone.width() * gone.height() * 4
            if self.used <= self.budget and len(self._cache) <= self._max_cache:
                break


_loader: ThumbnailLoader | None = None


def loader() -> ThumbnailLoader:
    global _loader
    if _loader is None:
        _loader = ThumbnailLoader()
    return _loader


def sized(pixmap: QPixmap, width: int, height: int, ratio: float, mode=Qt.KeepAspectRatio) -> QPixmap:
    """A cached copy as a label of width x height shows it, one pixel to a screen pixel."""
    target = QSize(math.ceil(width * ratio), math.ceil(height * ratio))
    scaled = pixmap.scaled(target, mode, Qt.SmoothTransformation)
    scaled.setDevicePixelRatio(ratio)
    return scaled
