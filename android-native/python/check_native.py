"""Checks the native app's downloader on a Linux desktop, as the app drives it.

    python3 check_native.py

It lays out <files>/python/app as the APK does, gives native_main.py a lib
folder of lib*.so stand-ins, and talks to it down the pipes and the socket
while a web server of its own hands out files. Needs aria2, and yt-dlp,
mutagen, certifi and websockets for this Python; ffmpeg and gallery-dl are
checked too where they are installed. Nothing outside 127.0.0.1 is touched.
"""

import importlib.util
import json
import os
import shutil
import signal
import site
import socket
import subprocess
import sys
import tempfile
import threading
import time
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
ROOT = Path(tempfile.mkdtemp(prefix='grabbit-native-'))

SMALL = os.urandom(300_000)
BIG = bytes(24 * 1024 * 1024)

PASSED = []


def check(what: str, ok, detail='') -> None:
    if not ok:
        raise AssertionError(f'{what}: {detail}' if detail != '' else what)
    PASSED.append(what)
    print('  ok  ', what, flush=True)


def wait(what, found, seconds=30.0):
    """The first truthy answer of found(), or a failure naming what was awaited."""
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        value = found()
        if value:
            return value
        time.sleep(0.1)
    raise AssertionError(f'timed out waiting for {what}')


# ---------------------------------------------------------------- the web
class Web(BaseHTTPRequestHandler):
    """/small.bin at once, /big.bin a trickle, /slow.bin answering late, else 404."""

    protocol_version = 'HTTP/1.1'

    def log_message(self, *_):
        pass

    def do_HEAD(self):
        self._serve(body=False)

    def do_GET(self):
        self._serve(body=True)

    def _serve(self, body: bool):
        name = self.path.split('?')[0]
        data = {'/small.bin': SMALL, '/big.bin': BIG, '/slow.bin': SMALL}.get(name)
        if data is None:
            page = b'<html><title>Not found</title></html>'
            self.send_response(404)
            self.send_header('Content-Type', 'text/html')
            self.send_header('Content-Length', str(len(page)))
            self.end_headers()
            if body:
                self.wfile.write(page)
            return
        if name == '/slow.bin':
            time.sleep(4)
        start, end = 0, len(data) - 1
        asked = self.headers.get('Range', '')
        if asked.startswith('bytes='):
            first, _, last = asked[6:].partition('-')
            start, end = int(first or 0), min(int(last), end) if last else end
            self.send_response(206)
            self.send_header('Content-Range', f'bytes {start}-{end}/{len(data)}')
        else:
            self.send_response(200)
        self.send_header('Content-Type', 'application/octet-stream')
        self.send_header('Accept-Ranges', 'bytes')
        self.send_header('Content-Length', str(end - start + 1))
        self.end_headers()
        if not body:
            return
        step = 16384
        try:
            for at in range(start, end + 1, step):
                self.wfile.write(data[at:min(at + step, end + 1)])
                if name == '/big.bin':
                    time.sleep(0.15)
        except OSError:
            self.close_connection = True


# ------------------------------------------------------------ the APK's layout
def lay_out() -> tuple:
    """(<files>/python/app, nativeLibraryDir) as the app would have them."""
    app = ROOT / 'app'
    (app / 'packages').mkdir(parents=True)
    for name in ('native_main.py', 'native_host.py', 'native_folder.py', 'native_details.py',
                 'native_youtube.py'):
        shutil.copy(HERE / name, app / name)
    (app / 'grabbit').symlink_to(REPO / 'app' / 'grabbit')
    (app / 'grabbit_mobile').symlink_to(REPO / 'android' / 'grabbit_mobile')
    gallery = importlib.util.find_spec('gallery_dl')
    if gallery:
        (app / 'gallery-dl').mkdir()
        (app / 'gallery-dl' / 'gallery_dl').symlink_to(Path(gallery.origin).parent)

    lib = ROOT / 'lib'
    lib.mkdir()
    # A real copy, so that its realpath is libpython*.so, as on a phone.
    shutil.copy(os.path.realpath(sys.executable), lib / 'libpythonbin.so')
    for tool, name in (('aria2c', 'libaria2c.so'), ('ffmpeg', 'libffmpeg.so'),
                       ('ffprobe', 'libffprobe.so'), ('qjs', 'libquickjs.so')):
        found = shutil.which(tool)
        if found:
            (lib / name).symlink_to(found)
    return app, lib


def environment(data: Path, lib: Path, **extra) -> dict:
    for name in ('files', 'cache', 'external', 'home', 'tmp'):
        (data / name).mkdir(parents=True, exist_ok=True)
    env = {key: value for key, value in os.environ.items()
           if not key.lower().endswith('_proxy') and not key.startswith('ANDROID_')}
    env.update({
        'GRABBIT_FILES': str(data / 'files'), 'GRABBIT_CACHE': str(data / 'cache'),
        'GRABBIT_LIB': str(lib), 'GRABBIT_EXTERNAL': str(data / 'external'),
        'PYTHONHOME': sys.base_prefix,
        'PYTHONPATH': os.pathsep.join(site.getsitepackages()),
        'HOME': str(data / 'home'), 'TMPDIR': str(data / 'tmp'),
        'LD_LIBRARY_PATH': os.pathsep.join([str(lib), os.path.join(sys.base_prefix, 'lib')]),
        **extra})
    return env


class Phone:
    """The Kotlin side: starts the downloader, answers it, and asks it things."""

    def __init__(self, app, lib, data, online=True, unmetered=True, **extra):
        self.data = data
        self.events = []
        self.refuse = False             # whether "show" is turned down
        self.garbage = []
        self.log = open(ROOT / f'{data.name}.log', 'ab')
        self.process = subprocess.Popen(
            [str(lib / 'libpythonbin.so'), str(app / 'native_main.py')],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=self.log,
            env=environment(data, lib, **extra), cwd=str(ROOT))
        self._lock = threading.Lock()
        self.tell({'net': {'online': online, 'unmetered': unmetered}})
        self._reader = threading.Thread(target=self._read, daemon=True)
        self._reader.start()

    def tell(self, message):
        with self._lock:
            try:
                self.process.stdin.write(json.dumps(message).encode() + b'\n')
                self.process.stdin.flush()
            except (OSError, ValueError):
                pass

    def _read(self):
        try:
            for line in self.process.stdout:
                try:
                    event = json.loads(line)
                    name = event['event']
                except (ValueError, KeyError, TypeError):
                    self.garbage.append(line)
                    continue
                self.events.append(event)
                if name in ('show', 'hide'):
                    self.tell({'foreground': name == 'show' and not self.refuse})
        except (OSError, ValueError):
            pass

    def seen(self, name, after=0):
        return [e for e in self.events[after:] if e['event'] == name]

    def ready(self):
        event = wait('ready', lambda: self.seen('ready'), 40)[0]
        self.port, self.secret = event['port'], event['secret']
        self.line = self.connect()
        return self

    def connect(self):
        return Line(self.port, self.secret)

    def ask(self, op, **fields):
        return self.line.ask(op, **fields)

    def task(self, task_id):
        return next((t for t in self.ask('snapshot')['tasks'] if t['id'] == task_id), None)

    def add(self, url, **choice):
        """Read a link and download it; the new download's id."""
        before = {t['id'] for t in self.ask('snapshot')['tasks']}
        read = self.ask('read', url=url)
        self.ask('choose', read=read['id'], choice=choice)
        self.ask('forget', read=read['id'])
        return wait('the download to be listed', lambda: [
            t['id'] for t in self.ask('snapshot')['tasks'] if t['id'] not in before])[0]

    def close(self) -> float:
        """End of input; how long the downloader then took to go."""
        started = time.monotonic()
        try:
            self.process.stdin.close()
        except OSError:
            pass
        self.process.wait(20)
        self._reader.join(5)
        return time.monotonic() - started

    def kill(self):
        if self.process.poll() is None:
            self.process.kill()
        self.log.close()


class Line:
    def __init__(self, port, secret):
        self.sock = socket.create_connection(('127.0.0.1', port), timeout=60)
        self.stream = self.sock.makefile('rb')
        self.number = 0
        self.send({'secret': secret})
        self.hello = json.loads(self.stream.readline() or b'null')

    def send(self, message):
        self.sock.sendall(json.dumps(message).encode() + b'\n')

    def reply(self, op, **fields) -> dict:
        self.number += 1
        self.send({'id': self.number, 'op': op, **fields})
        reply = json.loads(self.stream.readline() or b'null')
        if not reply or reply.get('id') != self.number:
            raise AssertionError(f'no reply to {op}: {reply}')
        return reply

    def ask(self, op, **fields):
        reply = self.reply(op, **fields)
        if not reply['ok']:
            raise AssertionError(f'{op} failed: {reply["error"]}')
        return reply['result']


# ------------------------------------------------------------------ checks
ROW = {'id', 'name', 'kind', 'state', 'status', 'progress', 'done', 'total', 'down_speed',
       'up_speed', 'eta', 'seeds', 'connections', 'finished', 'error', 'thumbnail', 'added_at'}


def check_tools(app, lib):
    print('tools')
    code = (
        'import json, subprocess, sys; sys.path.insert(0, sys.argv[1]); import native_main;'
        'native_main.set_environment(); from grabbit_mobile import bootstrap;'
        'own = bootstrap.native_library_dir(); native_main.unpack_tools();'
        'from grabbit import gallerydl, paths; c = gallerydl.command();'
        'v = c and subprocess.run(c + ["--version"], env=gallerydl.ENVIRONMENT,'
        ' capture_output=True, text=True).stdout.strip();'
        'print(json.dumps({"own": own, "command": c, "version": v,'
        ' "tools": {n: paths.find_tool(n) for n in ("aria2c", "ffmpeg", "ffprobe")}}))')
    data = ROOT / 'tools-data'
    env = environment(data, lib)
    env.update({'ANDROID_PRIVATE': env['GRABBIT_FILES']})
    found = json.loads(subprocess.run([str(lib / 'libpythonbin.so'), '-c', code, str(app)],
                                      env=env, capture_output=True, text=True, check=True,
                                      timeout=60).stdout.splitlines()[-1])
    check('bootstrap finds the lib folder from libpythonbin.so by itself',
          found['own'] == str(lib), found['own'])
    for name in ('aria2c', 'ffmpeg', 'ffprobe'):
        if (lib / f'lib{name}.so').exists():
            path = found['tools'][name]
            check(f'{name} is found through the lib folder',
                  path and os.path.realpath(path) == os.path.realpath(lib / f'lib{name}.so'), path)
    if (app / 'gallery-dl').exists():
        check('gallery-dl runs as a separate program with this Python',
              found['command'][0] == str(lib / 'libpythonbin.so') and found['version'], found)
    else:
        print('  --   gallery-dl is not installed: not checked')


def check_downloads(app, lib, web):
    print('downloads')
    data = ROOT / 'main'
    phone = Phone(app, lib, data)
    try:
        phone.ready()
        check('ready, and the secret opens the socket', phone.line.hello.get('ok'))
        wrong = Line(phone.port, 'not-the-secret')
        check('a wrong secret is hung up on', wrong.hello is None, wrong.hello)
        check('ping answers the boot', phone.ask('ping') == phone.line.hello['boot'])

        shot = phone.ask('snapshot', after=0)
        check('snapshot has what the protocol lists, and aria2 runs',
              set(shot) == {'boot', 'running', 'held', 'stats', 'messages', 'tasks'}
              and shot['running'] and shot['tasks'] == [], shot)
        refused = phone.line.reply('nonsense')
        check('an unknown op is refused', not refused['ok'] and refused['error'])

        check_preferences(phone, data)

        slow = phone.connect()
        answered = {}
        reading = threading.Thread(
            target=lambda: answered.update(read=slow.ask('read', url=web + '/slow.bin')))
        reading.start()
        time.sleep(0.5)
        started = time.monotonic()
        for _ in range(3):
            phone.ask('snapshot')
        check('a slow read on one connection does not hold up snapshots',
              time.monotonic() - started < 1 and reading.is_alive())
        reading.join(40)
        check('the slow read is answered', answered.get('read', {}).get('title') == 'slow.bin',
              answered)
        abandoned = phone.connect()
        abandoned.send({'id': 1, 'op': 'read', 'url': web + '/slow.bin'})
        abandoned.stream.close()
        abandoned.sock.close()

        read = phone.ask('read', url=web + '/small.bin')
        check('a file link is read', not read['failed'] and read['title'] == 'small.bin'
              and read['types'] == [] and read['type'] == '' and read['pieces'] == []
              and read['picture'] is None and read['url'] == web + '/small.bin', read)
        check('choose', phone.ask('choose', read=read['id'], choice={}) is True)
        check('forget', phone.ask('forget', read=read['id']) is True)
        gone = phone.line.reply('choose', read=read['id'], choice={})
        check('a forgotten read cannot be chosen', not gone['ok'], gone)

        done = wait('the file to finish', lambda: [
            t for t in phone.ask('snapshot')['tasks'] if t['state'] == 'completed'])[0]
        check('the download completes, with every field and no nulls',
              set(done) == ROW and None not in done.values() and done['finished']
              and done['kind'] == 'file' and done['progress'] == 1.0
              and done['done'] == done['total'] == len(SMALL), done)
        files = phone.ask('files', task=done['id'])
        check('files lists it', len(files) == 1 and Path(files[0]).read_bytes() == SMALL, files)
        check('files of no such download is empty', phone.ask('files', task='nope') == [])
        check('the media index is told of it',
              wait('index', lambda: phone.seen('index'))[0]['paths'] == files)
        messages = phone.ask('snapshot')['messages']
        check('messages say it was added, at a level the app knows',
              messages and all(m[1] in ('info', 'error') for m in messages), messages)
        check('messages already had are not sent again',
              phone.ask('snapshot', after=messages[-1][0])['messages'] == [])

        mark = len(phone.events)
        task_id = phone.add(web + '/big.bin')
        shown = wait('show', lambda: phone.seen('show', mark))[0]
        check('show carries the notification',
              set(shown) == {'event', 'title', 'text', 'percent', 'seeding'}
              and not shown['seeding'], shown)
        wait('progress', lambda: phone.task(task_id)['done'] > 0)
        check('pause', phone.ask('pause', ids=[task_id]) is True)
        wait('paused', lambda: phone.task(task_id)['state'] == 'paused')
        wait('hide', lambda: phone.seen('hide', mark))
        check('pausing leaves the foreground', True)
        mark = len(phone.events)
        check('resume', phone.ask('resume', ids=[task_id]) is True)
        wait('downloading', lambda: phone.task(task_id)['state'] == 'downloading')
        wait('show again', lambda: phone.seen('show', mark))
        check('resuming downloads and shows again', True)
        partial = Path(data / 'home' / 'Downloads' / 'Grabbit' / 'big.bin')
        check('the part is on disk', partial.exists())
        mark = len(phone.events)
        check('remove', phone.ask('remove', ids=[task_id], delete_files=True) is True)
        check('it is gone from the list and the disk',
              phone.task(task_id) is None
              and wait('the file to go', lambda: not partial.exists()))
        wait('hide', lambda: phone.seen('hide', mark))

        phone.refuse = True
        mark = len(phone.events)
        task_id = phone.add(web + '/big.bin')
        time.sleep(5)
        check('a refused foreground is not asked for every second',
              len(phone.seen('show', mark)) == 1, len(phone.seen('show', mark)))
        phone.refuse = False

        read = phone.ask('read', url=web + '/missing')
        check('a page that is not there reads as failed, and can be saved as a file',
              read['failed'] and read['can_save_as_file'] and read['about'], read)
        no = phone.line.reply('choose', read=read['id'], choice={})
        check('a failed read is not downloaded unasked', not no['ok'], no)
        read = phone.ask('read', url='nonsense')
        check('a non-link cannot be saved as a file',
              read['failed'] and not read['can_save_as_file'], read)

        read = phone.ask('read', url='magnet:?xt=urn:btih:' + 'a' * 40 + '&dn=Some+thing')
        check('a magnet is read', read['title'] == 'Some thing' and read['types'] == [], read)

        took = phone.close()
        check('end of input saves, says bye and ends promptly',
              phone.process.returncode == 0 and took < 10 and phone.seen('bye'),
              (phone.process.returncode, took))
        check('nothing but protocol lines on stdout', not phone.garbage, phone.garbage)
        saved = json.loads((data / 'files' / 'grabbit' / 'tasks.json').read_text())['tasks']
        check('the list was saved', {t['id'] for t in saved} == {done['id'], task_id}, saved)
        check('no address file is left for anyone to find',
              not (data / 'files' / 'grabbit' / 'engine.json').exists())
    finally:
        phone.kill()


def check_preferences(phone, data):
    kept = data / 'files' / 'grabbit' / 'settings.json'
    listed = phone.ask('preferences')
    by_key = {p['key']: p for p in listed}
    check('preferences: these, in their groups',
          [(p['group'], p['key']) for p in listed] == [
              ('Downloads', 'android_downloads_at_once'), ('Downloads', 'wifi_only'),
              ('Torrents', 'seed_after_download'), ('Torrents', 'seed_ratio'),
              ('Links', 'video_quality'), ('Links', 'video_container')], listed)
    check('preferences: every field, and every value on offer',
          all(set(p) == {'key', 'group', 'title', 'note', 'options', 'value'}
              and isinstance(p['value'], str)
              and p['value'] in ([k for k, _ in p['options']] or ['true', 'false'])
              for p in listed), listed)
    check('preferences: the defaults',
          [p['value'] for p in listed] == ['3', 'false', 'true', '1.0', 'best', 'mp4'], listed)

    changes = {'android_downloads_at_once': '5', 'wifi_only': 'true',
               'seed_after_download': 'false', 'seed_ratio': '0.0',
               'video_quality': 'audio_m4a', 'video_container': 'mkv'}
    for key, value in changes.items():
        after = phone.ask('set_preference', key=key, value=value)
        check(f'set {key}', {p['key']: p['value'] for p in after}[key] == value, after)
    saved = json.loads(kept.read_text())
    check('they are saved, each as its own type',
          [saved[key] for key in changes] == [5, True, False, 0.0, 'audio_m4a', 'mkv'], saved)
    check('and asking again agrees',
          {p['key']: p['value'] for p in phone.ask('preferences')} == changes)
    check('the engine still answers after them', phone.ask('snapshot')['running'])

    before = kept.read_text()
    for what, fields in (('an unknown key', {'key': 'proxy', 'value': 'x'}),
                         ('a value not on offer', {'key': 'seed_ratio', 'value': '7'}),
                         ('a switch that is neither', {'key': 'wifi_only', 'value': 'yes'}),
                         ('a value that is no string', {'key': 'wifi_only', 'value': True}),
                         ('nothing at all', {})):
        reply = phone.line.reply('set_preference', **fields)
        check(f'{what} is refused', not reply['ok'] and reply['error'], reply)
    check('and changes nothing', kept.read_text() == before)

    phone.tell({'net': {'online': True, 'unmetered': False}})
    wait('held', lambda: phone.ask('snapshot')['held'])
    phone.ask('set_preference', key='wifi_only', value='false')
    check('turning Wi-Fi only off lets go at once', not phone.ask('snapshot')['held'])
    phone.ask('set_preference', key='wifi_only', value='true')
    check('and on holds at once', phone.ask('snapshot')['held'])
    phone.tell({'net': {'online': True, 'unmetered': True}})
    for key, value in (('wifi_only', 'false'), ('android_downloads_at_once', '3'),
                       ('seed_after_download', 'true'), ('seed_ratio', '1.0'),
                       ('video_quality', 'best'), ('video_container', 'mp4')):
        phone.ask('set_preference', key=key, value=value)
    wait('release', lambda: not phone.ask('snapshot')['held'])


def check_endings(app, lib, web):
    print('endings')
    data = ROOT / 'endings'
    phone = Phone(app, lib, data, GRABBIT_IDLE='3').ready()
    try:
        phone.line.sock.close()
        wait('bye', lambda: phone.seen('bye'), 30)
        check('idle: says bye and ends by itself', phone.process.wait(15) == 0)
    finally:
        phone.kill()

    phone = Phone(app, lib, data).ready()
    try:
        phone.process.send_signal(signal.SIGTERM)
        check('SIGTERM ends it cleanly',
              phone.process.wait(15) == 0 and wait('bye', lambda: phone.seen('bye'), 5))
    finally:
        phone.kill()

    old = Phone(app, lib, data).ready()
    new = None
    try:
        old.add(web + '/big.bin')
        new = Phone(app, lib, data)          # the old one's pipes still open
        new.ready()
        check('a newer downloader ends a leftover one first',
              old.process.wait(5) == 0 and old.seen('bye'))
        check('and takes over its list', len(new.ask('snapshot')['tasks']) == 1)
        new.process.stdout.close()           # the app stops reading, then asks on
        task_id = new.ask('snapshot')['tasks'][0]['id']
        new.ask('pause', ids=[task_id])
        time.sleep(2)
        check('a dead pipe does not stop it answering', new.task(task_id)['state'] == 'paused')
        new.process.stdin.close()
        check('and it still ends at end of input', new.process.wait(15) == 0)
    finally:
        old.kill()
        if new:
            new.kill()

    data = ROOT / 'wifi'
    (data / 'files' / 'grabbit').mkdir(parents=True)
    (data / 'files' / 'grabbit' / 'settings.json').write_text('{"wifi_only": true}')
    phone = Phone(app, lib, data, unmetered=False).ready()
    try:
        check('Wi-Fi only holds on a metered network', phone.ask('snapshot')['held'])
        phone.tell({'net': {'online': True, 'unmetered': True}})
        check('and lets go on Wi-Fi', wait('release', lambda: not phone.ask('snapshot')['held']))
        phone.close()
    finally:
        phone.kill()


# ------------------------------------------------- what a link is said to be
def check_descriptions():
    print('descriptions')
    os.environ['ANDROID_PRIVATE'] = str(ROOT / 'units')
    for folder in (REPO / 'app', REPO / 'android', HERE):
        sys.path.insert(0, str(folder))
    import native_host as nh
    from grabbit import analyze as a
    from grabbit.mediaitems import MediaItem, ProbeResult
    from grabbit.settings import Settings

    def analysis(kind, items=(), **probe):
        url = 'https://example.invalid/watch'
        return a.Analysis(url=url, kind=kind,
                          probe=ProbeResult(url=url, items=list(items), **probe))

    def video(height, width, **extra):
        return {'format_id': f'v{height}', 'vcodec': 'avc1', 'acodec': 'none', 'ext': 'mp4',
                'height': height, 'width': width, 'url': 'https://example.invalid/v', **extra}

    sound = {'format_id': '140', 'vcodec': 'none', 'acodec': 'mp4a.40.2', 'abr': 128,
             'asr': 44100, 'ext': 'm4a', 'url': 'https://example.invalid/a'}
    settings = Settings()

    formats = [sound, video(360, 640), video(720, 1280), video(1080, 1920)]
    item = MediaItem(kind='video', title='Clip', thumbnail='https://example.invalid/t.jpg',
                     duration=65, heights=[1080, 720, 360], info={'formats': formats})
    one = analysis(a.KIND_MEDIA, [item], title='Clip', site='Site', uploader='Someone')
    d = nh.describe(one, settings)
    check('video: frame selection', d['duration'] == 65 and nh.how(one, settings, {
        'type': 'image', 'frame_at': 12.5, 'frame_format': 'jpg'
    }) == {'quality': 'frame', 'frame_at': 12.5, 'frame_format': 'jpg'})
    from unittest.mock import patch
    from types import SimpleNamespace
    from grabbit import frames
    host = SimpleNamespace(_reads={'1': one}, settings=settings, _preview_number=0,
                           _preview_lock=threading.Lock(), _reads_lock=threading.Lock(),
                           _preview_stream=(None, None))
    with patch.object(frames, 'find_stream', return_value='stream') as find, \
            patch.object(frames, 'preview', return_value=b'jpeg') as preview:
        nh.NativeHost.preview(host, '1', 1.0)
        check('preview reuses the stream', nh.NativeHost.preview(host, '1', 12.5) == 'anBlZw=='
              and find.call_count == 1)
        preview.assert_called_with('stream', 12.5)
    order = []
    host.warmup = SimpleNamespace(join=lambda: order.append('ready'))
    host.engine = SimpleNamespace(analyze_link=lambda url, callback: (order.append('read'), callback(one)))
    host.clock, host._reading = time.monotonic, 0
    nh.NativeHost.read(host, one.url)
    check('first shared link waits for extractor imports', order == ['ready', 'read'] and host._reading == 0)
    for bad in (-1, 65, float('nan')):
        try:
            nh.how(one, settings, {'type': 'image', 'frame_at': bad})
        except ValueError:
            continue
        raise AssertionError('invalid frame time accepted')
    check('video: types with a frame picture',
          [k for k, _ in d['types']] == ['video', 'audio', 'gif', 'image'] and d['type'] == 'video', d)
    check('video: the source first, not offered twice',
          d['qualities'] == [('best', 'Source (1080p)'), ('720', '720p'), ('360', '360p')]
          and d['quality'] == 'best', d['qualities'])
    check('video: containers, sounds and their notes',
          d['container'] == 'mp4' and len(d['containers']) == 3 and len(d['audio']) == 6
          and d['audio_choice'] == 'audio_mp3'
          and d['audio_notes']['audio_m4a'].startswith('Source: AAC'), d)
    check('video: about, picture, GIF note and no grid',
          d['about'] == 'Site · Someone · 1:05' and d['title'] == 'Clip'
          and d['picture']['url'].endswith('t.jpg') and d['picture']['headers']['User-Agent']
          and d['gif_note'] == 'The first 30 seconds, 480 pixels wide, 15 frames a second.'
          and d['pieces'] == [], d)
    check('video: the choice as the engine takes it',
          nh.how(one, settings, {'type': 'video', 'quality': '720', 'container': 'mkv'})
          == {'quality': '720', 'container': 'mkv'}
          and nh.how(one, settings, {'type': 'audio', 'audio': 'audio_m4a'})
          == {'quality': 'audio_m4a', 'container': 'mp4', 'audio_format': '140'}
          and nh.how(one, settings, {'type': 'gif'})['quality'] == 'gif'
          and nh.how(one, settings, {'type': 'unknown', 'quality': '999'})
          == {'quality': 'best', 'container': 'mp4'})
    saved = Settings()
    nh.remember(saved, {'quality': '720', 'container': 'mkv'})
    d = nh.describe(one, Settings.load())
    check('the last choice is where the next one starts',
          d['quality'] == '720' and d['container'] == 'mkv', d)

    track = analysis(a.KIND_MEDIA, [MediaItem(kind='audio', duration=100,
                                              info={'formats': [sound]})], title='Song')
    d = nh.describe(track, settings)
    check('audio-only track: audio alone',
          d['types'] == [('audio', 'Audio')] and d['type'] == 'audio' and d['qualities'] == []
          and d['containers'] == [] and len(d['audio']) == 6 and d['gif_note'] == '', d)

    clip = video(480, 640, url='https://example.invalid/tweet_video/x.mp4')
    silent = analysis(a.KIND_MEDIA, [MediaItem(kind='video', heights=[480],
                                               info={'formats': [clip]})], title='Loop')
    d = nh.describe(silent, settings)
    try:
        nh.how(silent, settings, {'type': 'image'})
    except ValueError:
        pass
    else:
        raise AssertionError('a missing frame must not download a video')
    check('silent GIF clip: GIF first, no audio',
          [k for k, _ in d['types']] == ['gif', 'video'] and d['type'] == 'gif'
          and d['audio'] == [] and d['audio_choice'] == '' and d['gif_note'], d)

    photos = [MediaItem(kind='image', direct_url=f'https://example.invalid/{n}.jpg',
                        headers={'Referer': 'https://example.invalid/'}) for n in range(3)]
    gallery = analysis(a.KIND_GALLERY, photos, title='Post')
    d = nh.describe(gallery, settings)
    check('gallery of photos: a grid and no types',
          d['types'] == [] and d['about'] == '3 photos'
          and [(p['place'], p['kind'], p['seconds']) for p in d['pieces']]
          == [(0, 'photo', 0.0), (1, 'photo', 0.0), (2, 'photo', 0.0)]
          and d['pieces'][1]['picture']['headers']['Referer'], d)
    check('gallery: the ticked places are what is taken',
          nh.how(gallery, settings, {'pieces': [2, 0, 9]}) == {'items': [0, 2]}
          and nh.how(gallery, settings, {'pieces': None}) == {})
    try:
        nh.how(gallery, settings, {'pieces': []})
    except ValueError:
        check('gallery: nothing ticked is refused', True)
    else:
        check('gallery: nothing ticked is refused', False)

    entries = [MediaItem(kind='video', title=str(n), duration=10, heights=[720, 480])
               for n in range(2)]
    playlist = analysis(a.KIND_PLAYLIST, entries, title='List')
    d = nh.describe(playlist, settings)
    check('playlist: types, heights and a grid',
          [k for k, _ in d['types']] == ['video', 'audio', 'gif']
          and d['qualities'][0] == ('best', 'Best') and d['audio_notes'] == {}
          and len(d['pieces']) == 2 and d['pieces'][0]['kind'] == 'video'
          and d['pieces'][0]['seconds'] == 10.0, d)

    d = nh.describe(a.Analysis(url='magnet:?xt=x', kind=a.KIND_MAGNET, magnet={}), settings)
    check('magnet', d['title'] == 'Magnet link' and d['types'] == [] and not d['failed'], d)
    d = nh.describe(a.Analysis(url='https://example.invalid/x', kind=a.KIND_ERROR,
                               error='No luck'), settings)
    check('error', d['failed'] and d['about'] == 'No luck' and d['can_save_as_file']
          and d['types'] == [] and d['picture'] is None, d)

    odd = Settings(video_quality='576', seed_ratio=1.5, android_downloads_at_once=8)
    listed = {p['key']: p for p in nh.preferences(odd)}
    check('a value the list lacks is offered too',
          ['576', '576p'] in listed['video_quality']['options']
          and ['1.5', '1.5×'] in listed['seed_ratio']['options']
          and ['8', '8'] in listed['android_downloads_at_once']['options'], listed)

    # The bridge, with time of its own.
    now = [0.0]
    read, write = os.pipe()
    bridge = nh.Bridge(write, clock=lambda: now[0])
    check('hide with nothing shown is true at once', bridge.hide() is True)
    check('show is taken to work', bridge.show('t', 'x', 1, False) and bridge.isForeground())
    check('hide waits for the answer', bridge.hide() is False and bridge.hide() is False)
    bridge.foreground(False)
    check('then is true, and no refusal', bridge.hide() is True
          and bridge.show('t', 'x', 2, False))
    bridge.foreground(False)
    check('a refusal makes show false for a while', bridge.show('t', 'x', 3, False) is False)
    now[0] = 31.0
    check('then it asks again', bridge.show('t', 'x', 3, False) is True)
    os.close(read)
    bridge.index(['a'])
    bridge.finish()
    bridge.close()
    check('writing to a gone app raises nothing', True)
    os.close(write)


def main() -> int:
    if not shutil.which('aria2c'):
        print('aria2c is not installed; this check needs it')
        return 2
    print(f'Python {sys.version.split()[0]}, working in {ROOT}')
    server = ThreadingHTTPServer(('127.0.0.1', 0), Web)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    web = f'http://127.0.0.1:{server.server_address[1]}'
    try:
        app, lib = lay_out()
        check_descriptions()
        check_tools(app, lib)
        check_downloads(app, lib, web)
        check_endings(app, lib, web)
    except Exception:
        traceback.print_exc()
        print(f'\nFAILED after {len(PASSED)} checks; logs are in {ROOT}')
        for log in ROOT.glob('*.log'):
            print(f'--- {log.name}', log.read_text(errors='replace')[-4000:], sep='\n')
        return 1
    print(f'\nall {len(PASSED)} checks passed')
    shutil.rmtree(ROOT, ignore_errors=True)
    return 0


if __name__ == '__main__':
    sys.exit(main())
