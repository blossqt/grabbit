"""A GIF of a long video is made from its start, fetched by itself (media.py), and is the GIF
the whole video would have made - byte for byte - whether the video is one file, HLS or DASH.
Where the start cannot be had, the whole video is downloaded, as before. Real videos, made
here with FFmpeg and served by a web server of the test's own on 127.0.0.1.
    <Grabbit's venv python> tests\\test_gif_start.py"""
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))

from PySide6.QtCore import QCoreApplication  # noqa: E402

app = QCoreApplication.instance() or QCoreApplication([])

import winsim  # noqa: E402
from grabbit import media, paths, util  # noqa: E402
from grabbit.tasks import State  # noqa: E402

FFMPEG = paths.find_tool('ffmpeg')
LIMIT = 4
# The videos' length, frame size and bit rate.
SECONDS, SIZE, RATE = 60, '320x180', '600k'
BLOCK = 16 * 1024


def make_videos(folder):
    def ffmpeg(*args):
        subprocess.run([FFMPEG, '-y', '-v', 'error', '-nostdin', *args], cwd=folder, check=True)

    ffmpeg('-f', 'lavfi', '-i', f'testsrc2=size={SIZE}:rate=30:duration={SECONDS}',
           '-vf', 'noise=alls=12:allf=t', '-c:v', 'libx264', '-preset', 'ultrafast', '-pix_fmt', 'yuv420p',
           '-b:v', RATE, '-minrate', RATE, '-maxrate', RATE, '-bufsize', RATE, '-g', '60',
           '-movflags', '+faststart', 'quick.mp4')
    ffmpeg('-i', 'quick.mp4', '-c', 'copy', 'slow.mp4')          # its index at the end
    ffmpeg('-i', 'quick.mp4', '-c', 'copy', '-f', 'hls', '-hls_time', '2', '-hls_playlist_type', 'vod',
           'hls.m3u8')
    ffmpeg('-i', 'quick.mp4', '-c', 'copy', '-f', 'dash', '-seg_duration', '2', '-use_template', '1',
           '-use_timeline', '1', 'dash.mpd')


class Server(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, folder):
        super().__init__(('127.0.0.1', 0), Handler)
        self.folder = Path(folder)
        self.sent = 0               # bytes of video handed out
        self.delay = 0.0            # seconds between blocks
        self.refuse = ''            # an address that is not to be had

    def handle_error(self, request, client_address):
        pass


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_HEAD(self):
        self.do_GET(body=False)

    def do_GET(self, body=True):
        name = self.path.split('?')[0].lstrip('/')
        path = self.server.folder / name
        if not path.is_file() or (self.server.refuse and self.server.refuse in name):
            self.send_response(404)
            self.send_header('Content-Length', '0')
            self.end_headers()
            return
        data = path.read_bytes()
        start, end = 0, len(data)
        ranged = self.headers.get('Range')
        if ranged:
            first, last = ranged.split('=')[1].split('-')
            start, end = int(first), min(end, int(last) + 1) if last else end
        self.send_response(206 if ranged else 200)
        kinds = {'.mp4': 'video/mp4', '.m3u8': 'application/vnd.apple.mpegurl', '.mpd': 'application/dash+xml'}
        self.send_header('Content-Type', kinds.get(path.suffix, 'video/mp2t'))
        self.send_header('Content-Length', str(end - start))
        if ranged:
            self.send_header('Content-Range', f'bytes {start}-{end - 1}/{len(data)}')
        self.end_headers()
        if not body:
            return
        for at in range(start, end, BLOCK):
            block = data[at:min(end, at + BLOCK)]
            self.wfile.write(block)
            if path.suffix not in ('.m3u8', '.mpd'):
                self.server.sent += len(block)
                time.sleep(self.server.delay)


def wait(condition, seconds=90):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        app.processEvents()
        if condition():
            return True
        time.sleep(0.01)
    return False


@unittest.skipUnless(FFMPEG, 'FFmpeg is needed')
class GifStartTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.videos = tempfile.mkdtemp()
        make_videos(cls.videos)
        cls.server = Server(cls.videos)
        cls.server.socket.setsockopt(__import__('socket').SOL_SOCKET, __import__('socket').SO_SNDBUF, 64 * 1024)
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        cls.base = f'http://127.0.0.1:{cls.server.server_address[1]}'

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        shutil.rmtree(cls.videos, True)

    def setUp(self):
        self.root = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.root, True)
        self.server.sent, self.server.delay, self.server.refuse = 0, 0.0, ''
        # A plain link says nothing of the video's length or size, as a video site does.
        real = media.MediaJob._fetch_info

        def fetch_info(job, ydl):
            info = real(job, ydl)
            if job.source.endswith('.mp4'):
                size = os.path.getsize(os.path.join(self.videos, job.source.rsplit('/', 1)[1]))
                info.update(duration=self.duration)
                for found in [info, *(info.get('formats') or [])]:
                    found['filesize'] = size
            return info

        self.duration = SECONDS
        media.MediaJob._fetch_info = fetch_info
        self.addCleanup(setattr, media.MediaJob, '_fetch_info', real)

    def engine(self, **settings):
        from grabbit import engine
        from grabbit.settings import Settings
        root = tempfile.mkdtemp(dir=self.root)
        paths.set_data_dir(os.path.join(root, 'data'))
        values = dict(download_dir=os.path.join(root, 'saves'), site_subfolders=False, max_media_jobs=1,
                      media_via_aria2=False, gif_max_seconds=LIMIT, gif_width=160, gif_fps=10)
        e = engine.Engine(Settings(**{**values, **settings}))
        self.addCleanup(e.release_jobs)
        return e

    def add(self, e, name):
        probe = media.probe(f'{self.base}/{name}', e.settings)
        self.assertFalse(probe.error)
        return e.add_media(probe.items[0], probe, quality='gif', container='mp4')

    def make_gif(self, name, short=True, **settings):
        """(the GIF's bytes, bytes of video fetched, the task)"""
        e = self.engine(**settings)
        real = media.MediaJob._gif_from_the_start
        if not short:
            media.MediaJob._gif_from_the_start = lambda job, ydl, info: ('', info)
        try:
            self.server.sent = 0
            task = self.add(e, name)
            self.assertTrue(wait(lambda: task.state in (State.COMPLETED, State.ERROR)), task.state)
        finally:
            media.MediaJob._gif_from_the_start = real
        self.assertEqual(task.state, State.COMPLETED, (task.error, task.log))
        self.assertEqual(os.listdir(e.settings.download_dir), [os.path.basename(task.file_path)])
        self.assertTrue(task.file_path.endswith('.gif'))
        return Path(task.file_path).read_bytes(), self.server.sent, task

    def same_gif_for_less(self, name, most):
        whole, all_of_it, _ = self.make_gif(name, short=False)
        short, fetched, task = self.make_gif(name)
        self.assertEqual(short, whole, '\n'.join(map(str, task.log)))
        self.assertLess(fetched, all_of_it * most, (fetched, all_of_it))

    def test_one_file(self):
        self.same_gif_for_less('quick.mp4', 0.6)    # what is in flight when it hangs up counts too

    def test_hls(self):
        self.same_gif_for_less('hls.m3u8', 0.25)

    def test_dash(self):
        self.same_gif_for_less('dash.mpd', 0.25)

    def test_a_front_too_small_is_added_to(self):
        self.duration = SECONDS * 4             # so the first guess is a quarter of what is needed
        _, fetched, _ = self.make_gif('quick.mp4')
        self.assertLess(fetched, os.path.getsize(os.path.join(self.videos, 'quick.mp4')) * 0.5)

    def test_an_index_at_the_end_means_the_whole_video(self):
        whole, _, _ = self.make_gif('slow.mp4', short=False)
        short, _, task = self.make_gif('slow.mp4')
        self.assertEqual(short, whole)
        self.assertEqual([n for n in os.listdir(tempfile.gettempdir()) if n.startswith('grabbit-clip-')], [])

    def test_a_short_video_goes_as_it_did(self):
        asked = []
        real = media.GrabbitYDL._start_of_file
        media.GrabbitYDL._start_of_file = lambda *a: asked.append(a)
        self.addCleanup(setattr, media.GrabbitYDL, '_start_of_file', real)
        self.make_gif('quick.mp4', gif_max_seconds=SECONDS)
        self.make_gif('quick.mp4', gif_max_seconds=0)           # 0: the whole video
        self.assertEqual(asked, [])

    def test_a_failure_falls_back_to_the_whole_video(self):
        real = media.GrabbitYDL._start_of_file

        def fails(*a):
            raise OSError('no room')

        whole, _, _ = self.make_gif('quick.mp4', short=False)
        media.GrabbitYDL._start_of_file = fails
        self.addCleanup(setattr, media.GrabbitYDL, '_start_of_file', real)
        short, _, task = self.make_gif('quick.mp4')
        self.assertEqual(short, whole)
        self.assertIn('downloading the whole video', '\n'.join(map(str, task.log)))

    def test_paused_and_cancelled(self):
        whole, _, _ = self.make_gif('quick.mp4', short=False)
        for name in ('quick.mp4', 'hls.m3u8'):
            with self.subTest(name=name):
                expected = whole if name == 'quick.mp4' else self.make_gif(name, short=False)[0]
                self.server.delay, self.server.sent = 0.05, 0
                e = self.engine()
                task = self.add(e, name)
                self.assertTrue(wait(lambda: task.done > BLOCK * 4), (task.state, task.error))
                e.pause([task.id])
                time.sleep(1.0)
                app.processEvents()
                held = task.done
                time.sleep(1.0)
                app.processEvents()
                self.assertEqual((task.state, task.done), (State.PAUSED, held))
                self.server.delay = 0
                e.resume([task.id])
                self.assertTrue(wait(lambda: task.state in (State.COMPLETED, State.ERROR)))
                self.assertEqual(task.state, State.COMPLETED, task.error)
                self.assertEqual(Path(task.file_path).read_bytes(), expected)

                for delete_files in (True, False):
                    with winsim.locked():       # the .part is open while it is being stopped
                        self.server.delay = 0.05
                        e = self.engine()
                        task = self.add(e, name)
                        self.assertTrue(wait(lambda: task.done > BLOCK * 2))
                        job = e._media_jobs[task.id]
                        folder = job.clip_dir
                        self.assertTrue(folder)
                        e.remove([task.id], delete_files=delete_files)
                        self.assertTrue(wait(lambda: not job.is_alive(), 10))
                        self.assertFalse(os.path.exists(folder), folder)
                        saves = e.settings.download_dir
                        self.assertFalse(os.path.exists(saves) and os.listdir(saves))

    def test_two_gifs_of_one_video_get_a_name_each(self):
        e = self.engine(max_media_jobs=2)
        probe = media.probe(f'{self.base}/hls.m3u8', e.settings)
        gate = threading.Barrier(2)
        real = media.unique_path

        def together(*a):
            path = real(*a)
            if path.endswith('.gif'):
                try:
                    gate.wait(5)        # both have looked before either writes
                except threading.BrokenBarrierError:
                    pass
            return path

        media.unique_path = together
        self.addCleanup(setattr, media, 'unique_path', real)
        tasks = [e.add_media(probe.items[0], probe, quality='gif', container='mp4',
                             options={'gif_width': width}) for width in (160, 240)]
        self.assertTrue(wait(lambda: all(t.state in (State.COMPLETED, State.ERROR) for t in tasks)))
        self.assertEqual([t.state for t in tasks], [State.COMPLETED] * 2, [t.error for t in tasks])
        self.assertNotEqual(tasks[0].file_path, tasks[1].file_path)
        self.assertEqual(sorted(os.listdir(e.settings.download_dir)),
                         sorted(os.path.basename(t.file_path) for t in tasks))

    def test_a_gif_that_fails_leaves_no_file(self):
        video = os.path.join(self.root, 'v.mp4')
        shutil.copy(os.path.join(self.videos, 'quick.mp4'), video)
        real = media.subprocess.run

        def second_pass_fails(args, **kwargs):
            result = real(args, **kwargs)
            if '-lavfi' in args:
                result.returncode, result.stderr = 1, 'no room'
            return result

        media.subprocess.run = second_pass_fails
        self.addCleanup(setattr, media.subprocess, 'run', real)
        with self.assertRaises(RuntimeError):
            media.convert_to_gif(video, self.engine().settings)
        self.assertNotIn('v.gif', os.listdir(self.root))

    def test_no_temporary_folder_means_the_whole_video(self):
        real = media.tempfile.mkdtemp

        def refuses(*a, **k):
            if k.get('prefix') == util.CLIP_PREFIX:
                raise OSError('no room')
            return real(*a, **k)

        media.tempfile.mkdtemp = refuses
        self.addCleanup(setattr, media.tempfile, 'mkdtemp', real)
        _, _, task = self.make_gif('quick.mp4')
        self.assertIn('downloading the whole video', '\n'.join(map(str, task.log)))

    def test_old_clip_folders_are_swept(self):
        old, new = (tempfile.mkdtemp(prefix=util.CLIP_PREFIX, dir=self.root) for _ in range(2))
        for folder in (old, new):
            Path(folder, 'clip.part').write_bytes(b'x')
        then = time.time() - 2 * 24 * 3600
        os.utime(os.path.join(old, 'clip.part'), (then, then))
        os.utime(old, (then, then))
        real, tempfile.tempdir = tempfile.tempdir, self.root
        try:
            util.sweep_clips()
        finally:
            tempfile.tempdir = real
        self.assertEqual((os.path.exists(old), os.path.exists(new)), (False, True))

    def test_the_speed_limit_holds(self):
        e = self.engine(download_limit_kib=100)
        began = time.monotonic()
        task = self.add(e, 'quick.mp4')
        self.assertTrue(wait(lambda: task.state in (State.COMPLETED, State.ERROR)))
        took = time.monotonic() - began
        self.assertEqual(task.state, State.COMPLETED, task.error)
        self.assertGreater(took, 4)         # ~600 KiB or more at 100 KiB/s


if __name__ == '__main__':
    unittest.main()
