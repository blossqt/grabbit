"""Pause and speed limits reach what yt-dlp downloads itself (real downloads from a server on
this machine), though aria2 is on. A paused video waits where it is, so what it saves is byte for
byte what an unpaused download saves; one that cannot be had any more fails rather than finishing
short; and one started again after quitting or a failure is fetched afresh.
    <Grabbit's venv python> tests\\test_media_pause.py"""
import functools
import hashlib
import os
import shutil
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time
import types
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))

from PySide6.QtCore import QCoreApplication  # noqa: E402

app = QCoreApplication.instance() or QCoreApplication([])

from yt_dlp.aes import aes_cbc_encrypt_bytes  # noqa: E402
from yt_dlp.dependencies import Cryptodome  # noqa: E402
from yt_dlp.downloader import ism  # noqa: E402

AES = Cryptodome.AES if Cryptodome else None

import winsim  # noqa: E402
from grabbit import media, paths  # noqa: E402
from grabbit.tasks import CANT_PAUSE_NOTE, KIND_MEDIA, State, Task  # noqa: E402

# An .ism file records when it was made: held still, so two downloads can be compared.
ism.time = types.SimpleNamespace(time=lambda: 0)

COUNT, SIZE = 32, 256 * 1024
KEY = b'0123456789abcdef'
STREAMS = ('plain', 'aes', 'range', 'ism')


def fragment(i, size=SIZE):
    return bytes([i + 1]) * size


@functools.lru_cache(maxsize=None)
def encrypted(i, size):
    data = fragment(i, size)
    pad = 16 - len(data) % 16
    data += bytes([pad]) * pad
    sequence = struct.pack('>QQ', 0, i)
    if AES is None:                 # yt-dlp's own, slow: hence the cache
        return aes_cbc_encrypt_bytes(data, KEY, sequence)
    return AES.new(KEY, AES.MODE_CBC, sequence).encrypt(data)


def box(kind, payload):
    return struct.pack('>I', 8 + len(payload)) + kind + payload


class Server(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self):
        super().__init__(('127.0.0.1', 0), Handler)
        self.delay = 0.0          # seconds between each eighth of a fragment
        self.size = SIZE
        self.expired = False      # fragments' addresses no longer answer
        self.gone = None          # one fragment the site has lost
        self.requests = 0
        self.open = set()

    def drop(self):
        """Hang up on everyone, as a server or router does to a connection left idle."""
        for connection in list(self.open):
            try:
                connection.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass

    def handle_error(self, request, client_address):
        pass


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_HEAD(self):
        self.do_GET(body=False)

    def refuse(self, status, headers=()):
        self.send_response(status)
        for name, value in headers:
            self.send_header(name, value)
        self.send_header('Content-Length', '0')
        self.end_headers()

    def content(self):
        """(bytes, type, whether it is a fragment)"""
        server, path = self.server, self.path
        stream = path.split('/')[1]
        name = path.rsplit('/', 1)[1]
        if name.endswith('.m3u8'):
            lines = ['#EXTM3U', '#EXT-X-VERSION:4', '#EXT-X-TARGETDURATION:4', '#EXT-X-MEDIA-SEQUENCE:0']
            if stream == 'aes':
                lines.append('#EXT-X-KEY:METHOD=AES-128,URI="k.key"')      # no IV: by sequence number
            if stream == 'live':
                lines[-1] = '#EXT-X-MEDIA-SEQUENCE:0'
            for i in range(COUNT):
                lines.append('#EXTINF:4.0,')
                if stream == 'range':                                       # offsets after the first implied
                    lines += [f'#EXT-X-BYTERANGE:{server.size}' + ('@0' if not i else ''), 'all.ts']
                else:
                    lines.append(f'f{i}.ts')
            return '\n'.join(lines + ['#EXT-X-ENDLIST', '']).encode(), 'application/vnd.apple.mpegurl', False
        if name == 'Manifest':
            chunks = ''.join(f'<c t="{i * 40000000}" d="40000000"/>' for i in range(COUNT))
            return ('<?xml version="1.0"?><SmoothStreamingMedia MajorVersion="2" MinorVersion="0" '
                    f'TimeScale="10000000" Duration="{COUNT * 40000000}"><StreamIndex Type="audio" '
                    f'Chunks="{COUNT}" Url="QualityLevels({{bitrate}})/F({{start time}})"><QualityLevel '
                    'Index="0" Bitrate="128000" FourCC="AACL" SamplingRate="44100" Channels="2" '
                    'BitsPerSample="16" PacketSize="4" AudioTag="255" CodecPrivateData="1210"/>'
                    f'{chunks}</StreamIndex></SmoothStreamingMedia>').encode(), 'text/xml', False
        if name == 'k.key':
            return KEY, 'application/octet-stream', False
        if name == 'all.ts':
            return b''.join(fragment(i, server.size) for i in range(COUNT)), 'video/mp2t', True
        if name.endswith('.mp4'):
            return b''.join(fragment(i, server.size) for i in range(COUNT)), 'video/mp4', False
        if stream == 'ism':
            i = int(name[2:-1]) // 40000000
            tfhd = box(b'tfhd', b'\0' * 4 + struct.pack('>I', 1))
            return box(b'moof', box(b'traf', tfhd)) + box(b'mdat', fragment(i, server.size)), 'video/mp4', True
        i = int(name[1:].split('.')[0])
        data = fragment(i, server.size)
        if stream == 'aes':
            data = encrypted(i, server.size)
        return data, 'video/mp2t', True

    def do_GET(self, body=True):
        data, kind, is_fragment = self.content()
        if is_fragment:
            self.server.requests += 1
            if self.server.expired or self.path.endswith(f'/f{self.server.gone}.ts'):
                return self.refuse(403)
        start, end, total = 0, len(data), len(data)
        ranged = self.headers.get('Range')
        if ranged:
            first, last = ranged.split('=')[1].split('-')
            start, end = int(first), int(last) + 1 if last else total
            if start >= total:
                return self.refuse(416, [('Content-Range', f'bytes */{total}')])
        self.send_response(206 if ranged else 200)
        self.send_header('Content-Type', kind)
        self.send_header('Content-Length', str(end - start))
        if ranged:
            self.send_header('Content-Range', f'bytes {start}-{end - 1}/{total}')
        self.end_headers()
        if not body:
            return
        self.server.open.add(self.connection)
        try:
            step = self.server.size // 8
            for at in range(start, end, step):
                self.wfile.write(data[at:min(end, at + step)])
                if is_fragment or kind == 'video/mp4':
                    time.sleep(self.server.delay)
        finally:
            self.server.open.discard(self.connection)


def wait(condition, seconds=40):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        app.processEvents()
        if condition():
            return True
        time.sleep(0.01)
    return False


def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def make_engine(root, conc=8, **settings):
    paths.set_data_dir(os.path.join(root, 'data'))
    from grabbit import engine
    from grabbit.settings import Settings
    values = dict(download_dir=os.path.join(root, 'saves'), embed_metadata=False, embed_thumbnail=False,
                  download_subtitles=False, site_subfolders=False, max_media_jobs=1)
    values.update(settings)
    real = getattr(media, '_real_params', media.download_params)
    media._real_params = real
    # The fragments are not real video: nothing for FFmpeg to put right afterwards.
    media.download_params = lambda *a, **k: {**real(*a, **k), 'fixup': 'never',
                                             'concurrent_fragment_downloads': conc}
    return engine.Engine(Settings(**values))


def url_of(base, stream):
    return f'{base}/{stream}/' + {'ism': 'clip.ism/Manifest', 'file': 'clip.mp4'}.get(stream, 'clip.m3u8')


def add(e, base, stream):
    probe = media.probe(url_of(base, stream), e.settings)
    assert not probe.error, probe.error
    container = 'original' if stream == 'ism' else 'mp4'          # no FFmpeg over made-up video
    return e.add_media(probe.items[0], probe, quality='best', container=container)


class Base(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.root, True)
        self.engines = []
        self.engine = self.make()

    def make(self, conc=8, **settings):
        root = tempfile.mkdtemp(dir=self.root)
        e = make_engine(root, conc, **settings)
        self.engines.append(e)
        self.addCleanup(e.release_jobs)
        return e


class DownloadBase(Base):
    def setUp(self):
        self.server = Server()
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        super().setUp()
        self.base = f'http://127.0.0.1:{self.server.server_address[1]}'

    def finish(self, task):
        self.assertTrue(wait(lambda: task.state in (State.COMPLETED, State.ERROR)), task.state)
        self.assertEqual(task.state, State.COMPLETED, task.error)
        return digest(task.file_path)

    def reference(self, stream, conc=8, **settings):
        delay, self.server.delay = self.server.delay, 0
        e = self.make(conc, **settings)
        sha = self.finish(add(e, self.base, stream))
        self.server.delay = delay
        return sha

    def pause(self, e, task, past):
        """Pause once past `past` bytes, and wait until nothing more is being fetched."""
        self.assertTrue(wait(lambda: task.done > past), (task.state, task.error))
        e.pause([task.id])
        self.assertEqual(task.state, State.PAUSED)
        job = e._media_jobs[task.id]
        seen = [None]

        def quiet():
            now = (self.server.requests, sum(p['done'] for p in job.parts.values()))
            same, seen[0] = now == seen[0], now
            if not same:
                time.sleep(0.4)
            return same
        self.assertTrue(wait(quiet), 'every thread is waiting')
        self.assertEqual((task.state, task.error), (State.PAUSED, ''))
        self.assertTrue(job.is_alive(), 'where it is, not unwound')


class SameBytesTests(DownloadBase):
    def paused_twice(self, stream, conc, **settings):
        self.server.delay = 0.02
        sha = self.reference(stream, conc, **settings)
        e = self.make(conc, **settings)
        task = add(e, self.base, stream)
        for k in (1, 2):
            self.pause(e, task, k * 6 * SIZE)
            e.resume([task.id])
        self.server.delay = 0
        self.assertEqual(self.finish(task), sha)

    def test_a_single_file_with_aria2_off(self):
        self.paused_twice('file', 1, media_via_aria2=False)

    def test_connections_dropped_during_the_pause(self):
        self.server.size = 2 * 1024 * 1024
        for stream, conc in (('plain', 8), ('range', 1), ('ism', 1), ('aes', 8)):
            with self.subTest(stream=stream, conc=conc):
                self.server.delay = 0
                sha = self.reference(stream, conc)
                self.server.delay = 0.05
                e = self.make(conc)
                task = add(e, self.base, stream)
                self.pause(e, task, 2 * self.server.size)
                self.server.drop()
                self.server.delay = 0
                e.resume([task.id])
                self.assertEqual(self.finish(task), sha)

    def test_addresses_expired_during_the_pause_fail_and_retry_starts_over(self):
        for stream in STREAMS:
            for conc in (1, 8):
                with self.subTest(stream=stream, conc=conc):
                    self.server.expired = False
                    sha = self.reference(stream, conc)
                    self.server.delay = 0.08        # most fragments not yet asked for
                    e = self.make(conc)
                    task = add(e, self.base, stream)
                    self.pause(e, task, 3 * SIZE)
                    self.server.expired = True
                    self.server.drop()
                    self.server.delay = 0
                    e.resume([task.id])
                    self.assertTrue(wait(lambda: task.state in (State.COMPLETED, State.ERROR)))
                    self.assertEqual(task.state, State.ERROR, 'not finished short')
                    self.assertIn('Could not carry on after the pause', task.error)
                    self.server.expired = False
                    e.resume([task.id])
                    self.assertEqual(self.finish(task), sha)
                    self.assertEqual(os.listdir(e.settings.download_dir), [os.path.basename(task.file_path)])

    def test_one_fragment_gone_is_a_gap_unless_it_was_paused(self):
        self.server.gone = COUNT - 2
        e = self.make(1)
        self.finish(add(e, self.base, 'plain'))
        self.server.delay = 0.02
        e = self.make(1)
        task = add(e, self.base, 'plain')
        self.pause(e, task, 3 * SIZE)
        e.resume([task.id])
        self.assertTrue(wait(lambda: task.state in (State.COMPLETED, State.ERROR)))
        self.assertEqual(task.state, State.ERROR)
        self.assertIn('no longer be fetched', task.error)

    def test_a_second_download_of_one_name_leaves_the_first_alone(self):
        sha = self.reference('plain')
        self.server.delay = 0.02
        e = self.make(8, max_media_jobs=2)
        first = add(e, self.base, 'plain')
        self.pause(e, first, 3 * SIZE)
        second = add(e, self.base, 'plain')
        self.assertTrue(wait(lambda: second.state in (State.COMPLETED, State.ERROR)))
        self.assertIn('already being downloaded', second.error)
        e.resume([first.id])
        self.assertEqual(self.finish(first), sha)
        self.assertEqual(media._being_written, {})

    def test_removed_while_paused_and_added_again_at_once(self):
        sha = self.reference('plain')
        self.server.delay = 0.02
        e = self.make(8)
        task = add(e, self.base, 'plain')
        self.pause(e, task, 3 * SIZE)
        e.remove([task.id], delete_files=False)
        self.assertEqual(self.finish(add(e, self.base, 'plain')), sha)

    def test_deleting_one_leaves_nothing_behind(self):
        self.server.delay = 0.02
        from grabbit import engine

        def delete(paths):              # rather than fill the Recycle Bin
            for path in filter(os.path.exists, paths):
                os.remove(path)
        real, engine.send_to_recycle_bin = engine.send_to_recycle_bin, delete
        self.addCleanup(setattr, engine, 'send_to_recycle_bin', real)
        e = self.make(8)                # added again while the first is still ending
        first = add(e, self.base, 'plain')
        self.pause(e, first, 3 * SIZE)
        ending = threading.Event()
        old = e._media_jobs[first.id]
        old.join = lambda timeout=None: ending.wait(timeout)
        e.remove([first.id], delete_files=True)
        again = add(e, self.base, 'plain')
        self.finish(again)
        ending.set()
        time.sleep(1)
        self.assertTrue(os.path.exists(again.file_path))
        for paused in (True, False):
            for _ in range(4):
                e = self.make(8)
                task = add(e, self.base, 'plain')
                self.pause(e, task, 3 * SIZE)
                if not paused:
                    e.resume([task.id])
                    time.sleep(0.15)
                folder = e.settings.download_dir
                e.remove([task.id], delete_files=True)
                self.assertTrue(wait(lambda: not e._media_jobs and not os.listdir(folder), 10),
                                f'paused={paused}: {os.listdir(folder)}')

    def test_deleted_and_added_again_under_another_name_leaves_no_part(self):
        """The engine deletes nothing once the link is back in the list: at another quality
        it is another file, and the old .part has to go with its own job - with the files
        it has open locked, as Windows has them. In fragments, and in one piece."""
        from grabbit import engine

        def delete(paths):              # rather than fill the Recycle Bin
            for path in filter(os.path.exists, paths):
                os.remove(path)
        real, engine.send_to_recycle_bin = engine.send_to_recycle_bin, delete
        self.addCleanup(setattr, engine, 'send_to_recycle_bin', real)
        for stream, settings in (('plain', {}), ('file', {'media_via_aria2': False})):
            for paused in (True, False):
                with self.subTest(stream=stream, paused=paused), winsim.locked():
                    self.server.delay = 0.05
                    e = self.make(8, **settings)
                    first = add(e, self.base, stream)
                    self.pause(e, first, 3 * SIZE)
                    if not paused:
                        e.resume([first.id])
                    old = e._media_jobs[first.id]
                    e.remove([first.id], delete_files=True)
                    self.server.delay = 0
                    e.settings.filename_template = 'again %(title)s.%(ext)s'
                    again = add(e, self.base, stream)
                    self.finish(again)
                    folder = e.settings.download_dir
                    self.assertTrue(wait(lambda: not old.is_alive() and not e._media_jobs and os.listdir(folder)
                                         == [os.path.basename(again.file_path)], 10), os.listdir(folder))

    def test_cancel_while_paused(self):
        self.server.delay = 0.02
        for conc in (1, 8):
            e = self.make(conc)
            task = add(e, self.base, 'plain')
            self.pause(e, task, 4 * SIZE)
            job = e._media_jobs[task.id]
            began = time.monotonic()
            e.remove([task.id], delete_files=False)
            self.assertTrue(wait(lambda: not e._media_jobs and not job.is_alive(), 5))
            self.assertLess(time.monotonic() - began, 3)
            if os.path.isdir('/proc/self/fd'):
                held = [os.path.realpath(f'/proc/self/fd/{f}') for f in os.listdir('/proc/self/fd')]
                self.assertEqual([p for p in held if p.startswith(e.settings.download_dir)], [])


def paused_twice_case(stream, conc):
    def test(self):
        self.paused_twice(stream, conc)
    return test


for _stream in STREAMS:
    for _conc in (1, 8):
        setattr(SameBytesTests, f'test_paused_twice_{_stream}_{_conc}', paused_twice_case(_stream, _conc))


class QuitTests(DownloadBase):
    def child(self, mode, stream, conc, root):
        return subprocess.run([sys.executable, __file__, mode, self.base, stream, str(conc), root],
                              capture_output=True, text=True, timeout=60)

    def again(self, root, conc):
        """What is on the list, taken up as Grabbit does on opening."""
        e = make_engine(root, conc)
        self.addCleanup(e.release_jobs)
        e._restore_tasks()
        return e, next(iter(e.store))

    def test_quit_mid_download_starts_the_file_over(self):
        for stream in STREAMS:
            for conc in (1, 8):
                with self.subTest(stream=stream, conc=conc):
                    self.server.delay = 0
                    sha = self.reference(stream, conc)
                    self.server.delay = 0.02
                    root = tempfile.mkdtemp(dir=self.root)
                    done = self.child('--kill', stream, conc, root)
                    self.assertEqual(done.returncode, 7, done.stderr)
                    self.assertTrue(any('.part' in n for n in os.listdir(os.path.join(root, 'saves'))))
                    self.server.delay = 0
                    _, task = self.again(root, conc)
                    self.assertEqual(self.finish(task), sha)
                    self.assertEqual(os.listdir(os.path.join(root, 'saves')), [os.path.basename(task.file_path)])

    def test_quit_while_paused_ends_at_once_and_stays_paused(self):
        self.server.delay = 0.02
        for conc in (1, 8):
            root = tempfile.mkdtemp(dir=self.root)
            began = time.monotonic()
            done = self.child('--quit-paused', 'plain', conc, root)
            self.assertEqual(done.returncode, 0, done.stderr)
            self.assertLess(time.monotonic() - began, 20)
            _, task = self.again(root, conc)
            self.assertEqual(task.state, State.PAUSED)

    def test_quit_during_a_game_goes_on_next_time(self):
        self.server.delay = 0.02
        root = tempfile.mkdtemp(dir=self.root)
        done = self.child('--quit-in-game', 'plain', 8, root)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.server.delay = 0
        _, task = self.again(root, 8)
        self.finish(task)
        self.assertFalse(task.game_paused)


class LimitTests(DownloadBase):
    def test_a_game_pauses_and_goes_on_after(self):
        self.server.delay = 0.02
        sha = self.reference('plain')
        task = add(self.engine, self.base, 'plain')
        self.assertTrue(wait(lambda: task.done > 4 * SIZE))
        self.engine.game(True, 'pause')
        self.assertEqual((task.state, task.game_paused), (State.PAUSED, True))
        self.server.delay = 0
        self.engine.game(False, 'pause')
        self.assertEqual(self.finish(task), sha)

    def test_the_speed_limit_holds_all_threads_together(self):
        self.engine.settings.download_limit_kib = 2048          # 8 MiB: about 4 s
        began = time.monotonic()
        self.finish(add(self.engine, self.base, 'plain'))
        self.assertGreater(time.monotonic() - began, 2.5)

    def test_a_limit_changed_while_downloading(self):
        self.engine.settings.download_limit_kib = 128           # 8 MiB would take a minute
        task = add(self.engine, self.base, 'plain')
        self.assertTrue(wait(lambda: task.done > 0))
        wait(lambda: False, 1.0)
        self.assertLess(task.done, 16 * SIZE)
        self.engine.settings.download_limit_kib = 0
        began = time.monotonic()
        self.finish(task)
        self.assertLess(time.monotonic() - began, 15)


class NoteTests(Base):
    def test_a_title_that_mentions_delegating(self):
        job = media.MediaJob.__new__(media.MediaJob)
        job.task_id, job._emit, job.unpausable = 't', lambda *a: None, False
        job._log('[download] Destination: Power delegated to Congress.mp4')
        self.assertFalse(job.unpausable)
        job._log('Warning: Live HLS streams are not supported by the native downloader. If this is a '
                 'livestream, extraction will be delegated to ffmpeg.')
        self.assertTrue(job.unpausable)

    def test_ffmpeg_taking_over_cannot_be_paused_and_keeps_its_slot(self):
        e = self.engine
        task = e.store.add(Task(kind=KIND_MEDIA, state=State.DOWNLOADING))
        job = e._media_jobs[task.id] = Waiting()
        job.unpausable = True
        e.pause([task.id])
        self.assertEqual((task.state, task.progress_note, job.paused), (State.DOWNLOADING, CANT_PAUSE_NOTE, False))
        e.game(True, 'pause')
        self.assertEqual((task.state, task.game_paused), (State.DOWNLOADING, False))
        self.assertTrue(e._media_full())
        e.game(False, 'pause')
        task.state, job.paused = State.PAUSED, True             # clicked just before it took over
        e._on_media_event(task.id, 'unpausable', {})
        self.assertEqual((task.state, job.paused), (State.DOWNLOADING, False))


class Waiting:
    """A job paused where it is: still alive."""
    stopping = paused = unpausable = False

    def pause(self):
        self.paused = True

    def resume(self):
        self.paused = False

    def cancel(self):
        self.paused = False


class SlotTests(Base):
    def put(self, state):
        return self.engine.store.add(Task(kind=KIND_MEDIA, state=state, save_dir=self.root))

    def test_paused_jobs_leave_their_slot_and_wait_to_have_it_back(self):
        e = self.engine
        first = self.put(State.DOWNLOADING)
        job = e._media_jobs[first.id] = Waiting()
        second = self.put(State.QUEUED)
        e._media_queue.append(second.id)
        e.pause([second.id])
        self.assertEqual(e._media_queue, [])
        e.pause([first.id])
        self.assertFalse(e._media_full(), 'a paused job takes no room')
        other = self.put(State.DOWNLOADING)
        e._media_jobs[other.id] = Waiting()
        e.resume([first.id])
        self.assertEqual((first.state, job.paused), (State.QUEUED, True))
        e._on_media_event(first.id, 'progress', {'done': 5})
        self.assertEqual(first.state, State.QUEUED)
        e._on_media_event(other.id, 'finished', {})
        self.assertEqual((first.state, job.paused), (State.DOWNLOADING, False))

    def test_late_events_leave_a_paused_row_paused(self):
        task = self.put(State.PAUSED)
        self.engine._on_media_event(task.id, 'progress', {'done': 5, 'speed': 9})
        self.engine._on_media_event(task.id, 'state', {'state': 'downloading'})
        self.assertEqual((task.state, task.down_speed), (State.PAUSED, 0))

    def test_a_removed_download_frees_its_slot(self):
        task = self.put(State.DOWNLOADING)
        self.engine._media_jobs[task.id] = Waiting()
        self.engine.remove([task.id])
        self.engine._on_media_event(task.id, 'cancelled', {})
        self.assertEqual(self.engine._media_jobs, {})


def child(mode, base, stream, conc, root):
    """One run of Grabbit, ended part way through a download."""
    e = make_engine(root, int(conc))
    task = add(e, base, stream)
    assert wait(lambda: task.done > 6 * SIZE), (task.state, task.error)
    if mode == '--kill':
        e.store.save(force=True)
        os._exit(7)
    if mode == '--quit-paused':
        e.pause([task.id])
        time.sleep(1.0)
    else:
        e.game(True, 'pause')
        time.sleep(1.0)
    e.shutdown()


if __name__ == '__main__':
    if len(sys.argv) > 1 and sys.argv[1] in ('--kill', '--quit-paused', '--quit-in-game'):
        child(*sys.argv[1:])
    else:
        unittest.main()
