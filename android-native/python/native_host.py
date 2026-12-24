"""The downloader as the native (Kotlin) app talks to it - PROTOCOL.md.

It is the Kivy app's downloader (grabbit_mobile.host.Host) with two changes. A
read link stays on this side of the socket, described in words and keys the
app can draw, since the app cannot work one out for itself; and what
DownloadService's static methods did through pyjnius goes down a pipe instead
(Bridge), since Python here is a program of its own and not part of the app.
"""

import base64
import json
import math
import logging
import os
import queue
import secrets
import threading
import time
from collections import OrderedDict, deque

from grabbit import analyze as analyze_mod
from grabbit import choices
from grabbit.settings import VIDEO_QUALITIES
from grabbit.tasks import KIND_IMAGE, KIND_MEDIA, State
from grabbit.util import human_duration, human_size, site_name

import native_details
import native_folder
import native_youtube
from grabbit_mobile import host as host_mod
from grabbit_mobile import wire
from grabbit_mobile.background import RETRY
from grabbit_mobile.files import finished, finished_files

log = logging.getLogger(__name__)

# How many read links are kept while the app has not chosen or forgotten them.
READS_KEPT = 8
TOKENS_KEPT = 50          # "choose" requests remembered, so a resent one adds nothing
HELLO_WAIT = 5.0          # seconds, and bytes, a stranger gets to give the secret
HELLO_LONGEST = 4096
# Events waiting for an app that has stopped reading; past this they are dropped.
EVENTS_KEPT = 1000

TYPES = [('video', 'Video'), ('audio', 'Audio'), ('gif', 'GIF')]
CONTAINERS = [('mp4', 'MP4'), ('mkv', 'MKV'), ('any', 'Original')]
AUDIO = [(f'audio_{value}', label.split(' (')[0] if value != 'best' else 'Original')
         for value, label in choices.AUDIO_FORMATS]

# A browser's name, for sites that turn away anything else asking for a picture.
_AGENT = ('Mozilla/5.0 (Linux; Android 14) AppleWebKit/537.36 '
          '(KHTML, like Gecko) Chrome/141.0.0.0 Mobile Safari/537.36')

_PIECE_KINDS = {'image': 'photo', 'video': 'video'}

# The settings the app shows: (field of Settings, group, title, note, options; no
# options is a switch). The words are the Kivy app's (grabbit_mobile/ui/settings.py,
# which brings Kivy). Its theme and updates are the app's own business, and its
# folder needs Android's picker.
_SHARE_BACK = [('0.5', 'Half'), ('1.0', '1×'), ('2.0', '2×'), ('0.0', 'Always')]
PREFERENCES = [
    ('android_downloads_at_once', 'Downloads', 'Downloads at once', '',
     [(str(n), str(n)) for n in range(1, 6)]),
    ('wifi_only', 'Downloads', 'Wi-Fi only',
     'On mobile data, downloads and seeding pause until the phone is on Wi-Fi.', None),
    ('seed_after_download', 'Torrents', 'Seed after downloading',
     'Upload to other peers after the download finishes.', None),
    ('seed_ratio', 'Torrents', 'Stop seeding at ratio', '', _SHARE_BACK),
    # The link page remembers the last choice in these two, so say so.
    ('video_quality', 'Links', 'Quality',
     'Where a new link starts. Your last download changes it.', VIDEO_QUALITIES),
    ('video_container', 'Links', 'File type',
     'For videos. Your last download changes it.', CONTAINERS),
]


class Bridge:
    """DownloadService's static methods, over JSON lines to the app.

    Nothing here waits for an answer: the callers are the engine's poll thread
    and the main loop, and neither may stall because the app is busy. So show
    is taken to have worked until the app says otherwise, and lines are written
    by a thread of their own, which gives up quietly once the app is gone.
    """

    def __init__(self, fd: int, clock=time.monotonic):
        self._fd = fd
        self._clock = clock
        self._lock = threading.Lock()
        self._foreground = False
        self._wanted = False            # the last of show and hide asked for
        self._hiding = False            # a hide the app has not answered yet
        self._refused_at = None
        # Unknown until the app says (native_main waits for that). Taken as
        # costing by the byte meanwhile, so "Wi-Fi only" cannot leak.
        self._online, self._unmetered = True, False
        self.net_known = threading.Event()
        self._lines = queue.Queue(EVENTS_KEPT)
        self._dead = False
        self._writer = threading.Thread(target=self._write, name='grabbit-events', daemon=True)
        self._writer.start()

    # ------------------------------------------------------------- writing
    def event(self, name: str, **fields) -> None:
        line = json.dumps({'event': name, **fields}, separators=(',', ':')).encode('ascii') + b'\n'
        try:
            self._lines.put_nowait(line)
        except queue.Full:
            log.warning('the app is not reading; dropped %s', name)

    def _write(self):
        while True:
            line = self._lines.get()
            if line is None:
                return
            while line and not self._dead:
                try:
                    line = line[os.write(self._fd, line):]
                except OSError as exc:
                    self._dead = True           # the app is gone; end of input follows
                    log.info('the app stopped listening: %s', exc)

    def close(self, timeout: float = 2.0) -> None:
        """Get the last lines out, without waiting long on an app that is not reading."""
        try:
            self._lines.put(None, timeout=timeout)
        except queue.Full:
            return
        self._writer.join(timeout)

    # ------------------------------------------------- what the app says
    def net(self, state: dict) -> None:
        self._online = bool(state.get('online'))
        self._unmetered = bool(state.get('unmetered'))
        self.net_known.set()

    def foreground(self, on: bool) -> None:
        """What became of show or hide. Answers come in the order asked, so a
        "no" with a hide outstanding answers the hide, and is no refusal."""
        with self._lock:
            self._foreground = bool(on)
            if on:
                return
            if self._hiding:
                self._hiding = False
            elif self._wanted:
                self._refused_at = self._clock()

    # ------------------------------------------------ DownloadService's part
    def show(self, title: str, text: str, percent: int, seeding: bool) -> bool:
        with self._lock:
            # Android refused a moment ago: say so, and Background waits before
            # asking again, rather than asking every second.
            if (not self._foreground and self._refused_at is not None
                    and self._clock() - self._refused_at < RETRY):
                return False
            self._wanted = True
            self._foreground = True
            self.event('show', title=str(title), text=str(text), percent=int(percent),
                       seeding=bool(seeding))
        return True

    def hide(self) -> bool:
        """True once the app has said it is out of the foreground; until then
        asked again (Background calls this after every poll)."""
        with self._lock:
            self._wanted = False
            if not self._foreground:
                return True
            self._hiding = True
            self.event('hide')
        return False

    def isForeground(self) -> bool:
        return self._foreground

    def online(self) -> bool:
        return self._online

    def unmetered(self) -> bool:
        return self._unmetered

    def index(self, paths) -> None:
        self.event('index', paths=[str(path) for path in paths])

    def finish(self) -> None:
        self.event('bye')


_loading = threading.Lock()
_hurried = []       # grabbit.media, once native_youtube has had it


def load_media():
    """yt-dlp, by one thread at a time. Its parts import each other in a circle, and two threads
    starting at different ends of it (loading ahead, and the first link) fail with a deadlock."""
    with _loading:
        import yt_dlp    # noqa: F401
        from grabbit import media
        if media not in _hurried:
            native_youtube.install(media)
            _hurried.append(media)
        return media


class NativeHost(host_mod.Host):
    """Host, with read links kept here and the app told "ready" down the pipe."""

    def __init__(self, settings, service: Bridge, clock=time.monotonic):
        super().__init__(settings, service, clock=clock)
        self.wake = threading.Event()           # set to end the main loop now
        self._reads = OrderedDict()             # id -> Analysis, oldest first
        self._reading = 0
        self.warmup = None
        self._reads_lock = threading.Lock()
        self._preview_lock = threading.Lock()
        self._preview_stream = (None, None)
        self._preview_number = 0
        self._chosen = deque(maxlen=TOKENS_KEPT)      # tokens of the "choose"s done
        self._choosing = threading.Lock()
        self.aria2 = None                       # its process, once told to stop
        pump = self.engine._pump_media

        def pump_media():
            if self.engine._media_queue:
                load_media()
            pump()
        self.engine._pump_media = pump_media

    # ------------------------------------------------------------ running
    def start(self) -> bool:
        """As Host.start, but the port and secret go to the app down the pipe
        rather than into a file for a window to find."""
        try:
            started = self.engine.start()
        except Exception as exc:
            log.exception('the engine did not start')
            self._message('error', f'Could not start the download engine: {exc}')
            started = False
        if not started:
            for task in self.engine.store:
                task.gid = ''           # no aria2 holds anything: nothing to ask it about
        self._follow_network()
        self.server = host_mod._Server(('127.0.0.1', 0), self)
        self.server.RequestHandlerClass = _Conversation
        threading.Thread(target=self.server.serve_forever, name='grabbit-host',
                         daemon=True).start()
        self.service.event('ready', port=self.server.server_address[1], secret=self.secret)
        log.info('the downloader is up (port %s)', self.server.server_address[1])
        return started

    def run(self):
        """Host.run, ending at once when asked to."""
        while not self.wake.wait(host_mod.TICK) and not self.stopping:
            try:
                self.tick()
            except Exception:
                log.exception('the downloader could not look round')
            if self.stopping:
                return

    def tick(self):
        if self._reading or self._preview_lock.locked():
            self.asked = self.clock()           # a slow link is still somebody asking
        super().tick()
        if self.stopping:
            self.wake.set()

    def stop(self):
        # Shutting down lets go of aria2's process; main waits for it to save.
        self.aria2 = getattr(self.engine.process, 'process', None) or self.aria2
        super().stop()

    # ------------------------------------------------------ what is asked
    def answer(self, request: dict):
        self.asked = self.clock()
        op = request.get('op')
        if op == 'read':
            load_media()
            return self.read(str(request.get('url') or ''))
        if op == 'preview':
            return self.preview(str(request.get('read')), request.get('at'))
        if op == 'choose':
            return self.choose(str(request.get('read')), request.get('choice') or {},
                               str(request.get('token') or ''))
        if op == 'forget':
            with self._reads_lock:
                read_id = str(request.get('read'))
                self._reads.pop(read_id, None)
                if self._preview_stream[0] == read_id:
                    self._preview_stream = (None, None)
            return True
        if op == 'files':
            task = self.engine.store.get(str(request.get('task')))
            return finished_files(task) if task and finished(task) else []
        if op == 'preferences':
            return preferences(self.settings)
        if op == 'set_preference':
            return self.set_preference(request.get('key'), request.get('value'))
        if op in native_folder.OPS:
            return native_folder.answer(self, op, request)
        if op in native_details.OPS:
            return native_details.answer(self, op, request)
        if op == 'resume' and not self.engine.running:
            raise ValueError('The download engine is not running')
        return super().answer(request)

    def set_preference(self, key, value) -> list:
        """One setting changed: saved, taken up by the engine, and all of them answered.

        Not host's 'settings' op, which only reads again what another process saved.
        """
        # The lock "choose" holds while it saves what was chosen: two saves at
        # once would trip over each other's temporary file.
        with self._choosing:
            found = next((p for p in preferences(self.settings) if p['key'] == key), None)
            if found is None:
                raise ValueError(f'There is no setting {key!r}')
            allowed = [k for k, _ in found['options']] or ['true', 'false']
            if value not in allowed:
                raise ValueError(f'{found["title"]} cannot be {value!r}')
            old = getattr(self.settings, key)
            if not found['options']:
                new = value == 'true'
            else:
                new = type(old)(value)
            setattr(self.settings, key, new)
            try:
                self.settings.save()
            except OSError as exc:
                setattr(self.settings, key, old)
                raise ValueError('The setting could not be saved') from exc
            # Held so the poll loop does not look round half way through.
            with self.engine._lock:
                self.engine.apply_settings(self.settings)
            self._follow_network()
            return preferences(self.settings)

    def snapshot(self, after: int = 0) -> dict:
        whole = super().snapshot(after)
        return {
            'boot': whole['boot'],
            'running': whole['running'],
            'held': whole['held'],
            'stats': {key: int(whole['stats'].get(key) or 0)
                      for key in ('download_speed', 'upload_speed')},
            # The app knows two levels; a warning ("already in the list") is news, not a failure.
            'messages': [[number, 'error' if level == 'error' else 'info', text]
                         for number, level, text in whole['messages']],
            'tasks': [row(task) for task in self.engine.store],
        }

    def preview(self, read_id, at):
        # Keep the stream URL and site headers in Python. Scrubbing does not
        # occupy the control connection that carries pause, resume or remove.
        from grabbit import frames
        with self._reads_lock:
            self._preview_number += 1
            number = self._preview_number
        with self._preview_lock:
            with self._reads_lock:
                if number != self._preview_number:
                    return None
                analysis = self._reads.get(read_id)
            if analysis is None:
                raise ValueError('Read the link again to preview it.')
            offered = _offered(analysis, self.settings)
            seconds = frame_time(offered, at)
            last, stream = self._preview_stream
            if last != read_id:
                item = media_items(analysis)[0]
                stream = frames.find_stream(item.url or analysis.url, self.settings)
                with self._reads_lock:
                    if read_id not in self._reads:
                        return None
                    self._preview_stream = (read_id, stream)
                    if number != self._preview_number:
                        return None
            try:
                return base64.b64encode(frames.preview(stream, seconds)).decode('ascii')
            except frames.FrameError:
                self._preview_stream = (None, None)
                raise

    def read(self, url: str) -> dict:
        done = threading.Event()
        found = []

        def keep(analysis):
            found.append(analysis)
            done.set()

        with self._reads_lock:
            self._reading += 1
        try:
            # Importing yt_dlp.extractor during yt_dlp package initialization
            # can deadlock the module loaders and cache an empty extractor list.
            # Only this link reader waits. Other requests and the UI stay live.
            if self.warmup is not None:
                self.warmup.join()
            # The engine's own reading, which needs no aria2 and never raises.
            self.engine.analyze_link(url, keep)
            done.wait()
        finally:
            with self._reads_lock:
                self._reading -= 1
            self.asked = self.clock()
        analysis = found[0]
        read_id = secrets.token_hex(8)
        described = describe(analysis, self.settings)
        with self._reads_lock:
            self._reads[read_id] = analysis
            while len(self._reads) > READS_KEPT:
                self._reads.popitem(last=False)
        return {'id': read_id, **described}

    def choose(self, read_id: str, choice: dict, token: str = '') -> bool:
        # Held throughout: the same request can come again on another connection.
        with self._choosing:
            if token and token in self._chosen:
                return True
            self._add(read_id, choice)
            if token:
                self._chosen.append(token)
        return True

    def _add(self, read_id: str, choice: dict) -> None:
        with self._reads_lock:
            analysis = self._reads.get(read_id)
        if analysis is None:
            raise ValueError('That link has to be read again')
        chosen = how(analysis, self.settings, choice)
        if not self.engine.running:
            raise ValueError('The download engine is not running')
        remember(self.settings, chosen)
        self.engine.add_analysis(analysis, chosen)
        with self._reads_lock:
            self._reads.pop(read_id, None)
            if self._preview_stream[0] == read_id:
                self._preview_stream = (None, None)


class _Conversation(host_mod._Conversation):
    """host's, but anything on the phone can reach the port: until the secret is
    given, a connection gets little room and little time."""

    def handle(self):
        host = self.server.host
        host.connections.add(self.request)
        reader = wire.Reader(self.request)
        try:
            if not self._hello(reader, host.secret):
                return
            wire.send(self.request, {'ok': True, 'boot': host.boot})
            while True:
                request = reader.read()
                if request is None:
                    return
                reply = {'id': request.get('id')}
                try:
                    reply['result'] = host.answer(request)
                    reply['ok'] = True
                except Exception as exc:
                    log.exception('could not do %r for the app', request.get('op'))
                    reply['ok'] = False
                    reply['error'] = str(exc) or exc.__class__.__name__
                wire.send(self.request, reply)
        except (OSError, ValueError) as exc:
            log.info('a connection went away: %s', exc)
        finally:
            host.connections.discard(self.request)

    def _hello(self, reader, secret: str) -> bool:
        deadline = time.monotonic() + HELLO_WAIT       # for the whole line, however it trickles
        while b'\n' not in reader.buffer:
            left = deadline - time.monotonic()
            room = HELLO_LONGEST - len(reader.buffer)
            if left <= 0 or room <= 0:
                return False
            self.request.settimeout(left)
            chunk = self.request.recv(room)
            if not chunk:
                return False
            reader.buffer += chunk
        self.request.settimeout(None)
        hello = reader.read()
        return (isinstance(hello, dict)
                and secrets.compare_digest(str(hello.get('secret', '')).encode(), secret.encode()))


# ------------------------------------------------------------------ settings
def _current(settings, key, options):
    """A setting's value as the string the app sends back."""
    value = getattr(settings, key)
    if options is None:
        return 'true' if value else 'false'
    if key == 'android_downloads_at_once':
        return str(max(1, min(10, int(value or 3))))        # as engine.at_once
    if key == 'seed_ratio':
        return str(float(value))
    return str(value or options[0][0])


def _unlisted(key: str, value: str) -> str:
    """The words for a value the list lacks: a height the link page remembered,
    or something set by hand."""
    if key == 'seed_ratio':
        return f'{float(value):g}×'
    if key == 'video_quality' and value.isdigit():
        return f'{value}p'
    return value


def preferences(settings) -> list:
    """The answer to 'preferences'."""
    found = []
    for key, group, title, note, options in PREFERENCES:
        value = _current(settings, key, options)
        offered = list(options or ())
        if options is not None and value not in dict(offered):
            offered.append((value, _unlisted(key, value)))
        found.append({'key': key, 'group': group, 'title': title, 'note': note,
                      'options': [[k, label] for k, label in offered], 'value': value})
    return found


# ------------------------------------------------------------ downloads, drawn
def row(task) -> dict:
    """A download as the app draws it: no number is ever null."""
    if task.is_torrent:
        kind = 'torrent'
    elif task.kind == KIND_IMAGE or (task.kind == KIND_MEDIA
                                     and task.media.get('quality') == 'frame'):
        kind = 'photo'
    elif task.kind == KIND_MEDIA:
        kind = 'video'
    else:
        kind = 'file'
    return {
        'id': task.id,
        'name': task.name or '',
        'kind': kind,
        'state': task.state,
        'status': task.status_text,
        'progress': float(task.progress),
        'done': int(task.done or 0),
        'total': int(task.total or 0),
        'down_speed': int(task.down_speed or 0),
        'up_speed': int(task.up_speed or 0),
        'eta': max(0, int(task.eta or 0)),
        'seeds': int(task.seeds or 0),
        'connections': int(task.connections or 0),
        'finished': finished(task),
        'error': (task.error or '') if task.state == State.ERROR else '',
        'thumbnail': task.thumbnail or '',
        'added_at': float(task.added_at or 0),
    }


# ------------------------------------------- what a link offers (ui/choose.py)
def media_items(analysis) -> list:
    """The videos and sounds behind a link - what the type choice applies to."""
    probe = getattr(analysis, 'probe', None)
    if probe is None or analysis.kind not in (analyze_mod.KIND_MEDIA, analyze_mod.KIND_GALLERY,
                                              analyze_mod.KIND_PLAYLIST):
        return []
    return [item for item in probe.items
            if not item.optional and not (item.kind == 'image' and item.direct_url)]


def post_items(analysis) -> list:
    """(place, item) for each photo or video in a post or playlist. A
    slideshow's soundtrack is left to the PC."""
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
        return info.get('name') or 'Magnet link', 'BitTorrent · fetching the file list'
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
        bits.append(human_duration(probe.items[0].duration))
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


def _picture(url: str, headers) -> dict | None:
    """A picture for the app to fetch, with the headers its site wants."""
    if not url:
        return None
    merged = {'User-Agent': _AGENT, **(headers or {})}
    return {'url': url, 'headers': {str(k): str(v) for k, v in merged.items() if v}}


def picture(analysis) -> dict | None:
    """The picture that best stands for a link, if any."""
    probe = getattr(analysis, 'probe', None)
    if probe is None or not probe.items:
        return None
    item = probe.items[0]
    return _picture(item.preview or item.thumbnail or probe.thumbnail, item.headers)


def _source(analysis, items):
    """What the one video or sound is, as it is; None for a post or a playlist."""
    if items and analysis.kind == analyze_mod.KIND_MEDIA:
        return choices.source_of(items[0])
    return None


def _offered(analysis, settings) -> dict:
    """Every choice a link allows, and where each starts - choose.py's
    show() and _show_kind()."""
    offered = {'types': [], 'type': '', 'qualities': [], 'quality': '', 'containers': [],
               'container': '', 'audio': [], 'audio_choice': '', 'audio_notes': {},
               'gif_note': ''}
    items = media_items(analysis)
    if not items:
        return offered
    single = analysis.kind == analyze_mod.KIND_MEDIA
    source = _source(analysis, items)
    remembered = settings.video_quality or 'best'
    wanted = ('audio' if remembered.startswith('audio')
              else 'gif' if remembered == 'gif' else 'video')
    # A track with nothing to see - SoundCloud's - is only ever audio.
    audio_only = single and (items[0].kind == 'audio' or not source.picture)
    types = [('audio', 'Audio')] if audio_only else list(TYPES)
    kind = 'audio' if audio_only else wanted
    if single and not audio_only:
        # Nothing to hear: no audio. A GIF kept as a video: a GIF first.
        allowed = [t[0] for t in choices.types(source)]
        duration = float(items[0].duration or 0)
        if 'image' in allowed and math.isfinite(duration) and duration > 0:
            offered['duration'] = duration
            types = [*types, ('image', 'Frame')]
        types = sorted((t for t in types if t[0] in allowed), key=lambda t: allowed.index(t[0]))
        kind = choices.first_type(source, kind)
    keys = [t[0] for t in types]
    if kind not in keys:
        kind = keys[0]
    offered['types'], offered['type'] = types, kind

    if 'video' in keys:
        # The best is the source as it is: named for what that is, and its
        # size not offered a second time below it.
        heights = sorted({h for i in items for h in (i.heights or [])}, reverse=True)
        top = source.size() if source else ''
        if top and heights and heights[0] == source.sizes[0][1]:
            heights = heights[1:]
        qualities = ([('best', f'Source ({top})' if top else 'Best')]
                     + [(str(h), f'{h}p') for h in heights[:7]])
        container = settings.video_container or 'mp4'
        offered['qualities'] = qualities
        offered['quality'] = remembered if remembered in dict(qualities) else 'best'
        offered['containers'] = list(CONTAINERS)
        offered['container'] = container if container in dict(CONTAINERS) else 'mp4'
    if 'audio' in keys:
        offered['audio'] = list(AUDIO)
        offered['audio_choice'] = remembered if remembered in dict(AUDIO) else 'audio_mp3'
        if source:
            for key, _ in AUDIO:
                sound = source.sound(key[len('audio_'):])
                if sound:
                    offered['audio_notes'][key] = f'Source: {sound.describe()}'
    if 'gif' in keys:
        seconds = int(getattr(settings, 'gif_max_seconds', 30) or 0)
        offered['gif_note'] = ((f'The first {seconds} seconds' if seconds else 'The whole video')
                               + f', {getattr(settings, "gif_width", 480)} pixels wide, '
                                 f'{getattr(settings, "gif_fps", 15)} frames a second.')
    return offered


def _grid(analysis) -> list:
    """The photos and videos to tick: only where there is more than one."""
    found = post_items(analysis)
    return found if len(found) > 1 else []


def describe(analysis, settings) -> dict:
    """The answer to 'read', all but its id."""
    title, about = summary(analysis)
    failed = analysis.kind == analyze_mod.KIND_ERROR
    return {
        'url': analysis.url,
        'title': title,
        'about': about,
        'failed': failed,
        'can_save_as_file': failed and analysis.url.lower().startswith(('http://', 'https://')),
        'picture': picture(analysis),
        **_offered(analysis, settings),
        'pieces': [{'place': place,
                    'kind': _PIECE_KINDS.get(item.kind, 'file'),
                    'picture': _picture(item.thumbnail or item.preview
                                        or (item.direct_url if item.kind == 'image' else ''),
                                        item.headers),
                    'seconds': float(item.duration or 0)}
                   for place, item in _grid(analysis)],
    }


def frame_time(offered, at):
    duration = offered.get('duration', 0)
    seconds = float(at or 0)
    if not 0 <= seconds < duration:
        raise ValueError('Choose a time inside the video.')
    return seconds


def how(analysis, settings, choice: dict) -> dict:
    """What the app chose, in the terms engine.add_analysis takes. Anything
    not on offer falls back to where the choice started."""
    if analysis.kind == analyze_mod.KIND_ERROR:
        if choice.get('as_file') and analysis.url.lower().startswith(('http://', 'https://')):
            return {'as_file': True}
        raise ValueError(analysis.error or 'That link could not be read')
    offered = _offered(analysis, settings)
    if choice.get('type') == 'image' and 'duration' not in offered:
        raise ValueError('Frame export is unavailable. Read the video link again.')

    def pick(name, options, start):
        value = choice.get(name)
        return value if value in dict(offered[options]) else offered[start]

    chosen = {}
    if offered['types']:
        kind = pick('type', 'types', 'type')
        container = (pick('container', 'containers', 'container')
                     or settings.video_container or 'mp4')
        if kind == 'video':
            chosen = {'quality': pick('quality', 'qualities', 'quality'), 'container': container}
        elif kind == 'audio':
            audio = pick('audio', 'audio', 'audio_choice')
            chosen = {'quality': audio, 'container': container}
            source = _source(analysis, media_items(analysis))
            sound = source.sound(audio[len('audio_'):]) if source else None
            if sound and sound.id:               # the very one the page named
                chosen['audio_format'] = sound.id
        elif kind == 'image':
            chosen = {'quality': 'frame', 'frame_at': frame_time(offered, choice.get('frame_at')),
                      'frame_format': 'jpg' if choice.get('frame_format') == 'jpg' else 'png'}
        else:
            chosen = {'quality': 'gif', 'container': container}
    places = [place for place, _ in _grid(analysis)]
    if places and choice.get('pieces') is not None:
        ticked = [place for place in places if place in choice['pieces']]
        if not ticked:
            raise ValueError('Nothing is selected')
        chosen['items'] = ticked
    return chosen


def remember(settings, chosen: dict) -> None:
    """For next time, as ChoosePage.confirm does."""
    if chosen.get('quality') and chosen['quality'] != 'frame':
        settings.video_quality = chosen['quality']
    if chosen.get('container'):
        settings.video_container = chosen['container']
    if chosen.get('quality') or chosen.get('container'):
        try:
            settings.save()
        except OSError:
            log.warning('could not remember the choice', exc_info=True)
