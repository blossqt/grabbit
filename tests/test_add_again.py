"""Deleting an unfinished download with its file, then adding a link at once: the clean-up must not
take the new download's file. With the real aria2c (tools\\, vendor\\ or PATH) and a slow web server
of the test's own on 127.0.0.1.
    <Grabbit's venv python> tests\\test_add_again.py"""
import hashlib
import os
import shutil
import sys
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))

from PySide6.QtWidgets import QApplication  # noqa: E402

APP = QApplication.instance() or QApplication([])

from grabbit import engine, paths  # noqa: E402
from grabbit.settings import Settings  # noqa: E402
from grabbit.tasks import State  # noqa: E402

DATA = {'/a/file.bin': bytes(range(256)) * 16384, '/b/file.bin': bytes(range(255, -1, -1)) * 16384}   # 4 MB each


class Slow(BaseHTTPRequestHandler):
    protocol_version = 'HTTP/1.1'

    def do_GET(self):
        data = DATA[self.path]
        first, last = 0, len(data) - 1
        asked = self.headers.get('Range')
        if asked:
            start, _, end = asked.partition('=')[2].partition('-')
            first, last = int(start or 0), int(end or last)
        self.send_response(206 if asked else 200)
        if asked:
            self.send_header('Content-Range', f'bytes {first}-{last}/{len(data)}')
        self.send_header('Accept-Ranges', 'bytes')
        self.send_header('Content-Length', str(last + 1 - first))
        self.end_headers()
        try:
            for at in range(first, last + 1, 65536):
                self.wfile.write(data[at:min(at + 65536, last + 1)])
                time.sleep(0.03)
        except OSError:
            pass

    def log_message(self, *args):
        pass


def wait(condition, seconds=20):
    end = time.monotonic() + seconds
    while not condition():
        if time.monotonic() > end:
            return False
        APP.processEvents()
        time.sleep(0.01)
    return True


def delete(names):              # rather than fill the Recycle Bin
    for name in filter(os.path.exists, names):
        os.remove(name)


@unittest.skipUnless(paths.find_tool('aria2c'), 'needs aria2c')
class AddAgain(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.root, True)
        server = ThreadingHTTPServer(('127.0.0.1', 0), Slow)
        server.daemon_threads = True
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        self.base = f'http://127.0.0.1:{server.server_address[1]}'
        real, engine.send_to_recycle_bin = engine.send_to_recycle_bin, delete
        self.addCleanup(setattr, engine, 'send_to_recycle_bin', real)
        paths.set_data_dir(os.path.join(self.root, 'data'))
        self.folder = os.path.join(self.root, 'saves')
        os.makedirs(self.folder)
        self.engine = engine.Engine(Settings(download_dir=self.folder, site_subfolders=False, enable_dht=False,
                                             enable_lpd=False, connections_per_server=1))
        self.assertTrue(self.engine.start())
        self.addCleanup(self.engine.shutdown, True)

    def begin(self, path='/a/file.bin'):
        task = self.engine.add_direct(self.base + path)
        self.assertTrue(wait(lambda: os.listdir(self.folder)))
        time.sleep(0.4)
        self.assertNotEqual(task.state, State.COMPLETED)
        return task

    def check(self, task, path):
        self.assertTrue(wait(lambda: task.state in (State.COMPLETED, State.ERROR)), task.state)
        wait(lambda: False, 1.5)            # past any late clean-up
        self.assertEqual(task.state, State.COMPLETED, task.error)
        with open(task.file_path, 'rb') as f:
            self.assertEqual(hashlib.sha256(f.read()).digest(), hashlib.sha256(DATA[path]).digest())
        self.assertEqual(os.listdir(self.folder), [os.path.basename(task.file_path)])

    def test_restart_before_first_poll_keeps_the_renamed_file(self):
        folder = Path(self.folder)
        older = folder / 'file.bin'
        older.write_bytes(b'keep this file')
        self.engine._poll_timer.stop()
        task = self.engine.add_direct(self.base + '/a/file.bin')
        self.assertTrue(wait(lambda: (folder / 'file.1.bin.aria2').exists()))
        self.engine.shutdown(wait_for_aria2=True)
        restarted = engine.Engine(self.engine.settings)
        self.addCleanup(restarted.shutdown, True)
        self.assertTrue(restarted.start())
        resumed = restarted.store.get(task.id)
        self.assertTrue(wait(lambda: resumed.state in (State.COMPLETED, State.ERROR)))
        self.assertEqual(resumed.state, State.COMPLETED, resumed.error)
        self.assertEqual(older.read_bytes(), b'keep this file')
        self.assertEqual((folder / 'file.1.bin').read_bytes(), DATA['/a/file.bin'])
        self.assertCountEqual(os.listdir(folder), ['file.bin', 'file.1.bin'])

    def test_the_same_link(self):
        for pause in (0, 0.3, 0.6, 1.5):
            with self.subTest(pause=pause):
                self.engine.remove([self.begin().id], delete_files=True)
                time.sleep(pause)
                again = self.engine.add_direct(self.base + '/a/file.bin')
                self.check(again, '/a/file.bin')
                self.engine.remove([again.id], delete_files=True)
                self.assertTrue(wait(lambda: not os.listdir(self.folder), 5), os.listdir(self.folder))

    def test_another_link_with_the_same_file_name(self):
        for pause in (0, 0.3):
            with self.subTest(pause=pause):
                self.engine.remove([self.begin().id], delete_files=True)
                time.sleep(pause)
                other = self.engine.add_direct(self.base + '/b/file.bin')
                self.check(other, '/b/file.bin')
                self.engine.remove([other.id], delete_files=True)
                self.assertTrue(wait(lambda: not os.listdir(self.folder), 5), os.listdir(self.folder))

    def test_paused_and_resumed_while_it_waits(self):
        e = self.engine
        e.remove([self.begin().id], delete_files=True)
        again = e.add_direct(self.base + '/a/file.bin')
        e.pause([again.id])
        self.assertEqual(again.state, State.PAUSED)
        wait(lambda: False, 2)
        self.assertEqual((again.state, os.listdir(self.folder)), (State.PAUSED, []))
        e.resume([again.id])
        self.check(again, '/a/file.bin')
        e.remove([again.id], delete_files=True)
        again = e.add_direct(self.base + '/a/file.bin')
        e.pause([again.id])
        e.resume([again.id])
        self.check(again, '/a/file.bin')

    def test_removed_while_it_waits(self):
        e = self.engine
        e.remove([self.begin().id], delete_files=True)
        e.remove([e.add_direct(self.base + '/a/file.bin').id], delete_files=True)
        wait(lambda: False, 2)
        self.assertEqual((os.listdir(self.folder), e._held, e._clearing), ([], set(), []))

    def test_one_that_already_waited_with_the_same_file_name(self):
        e = self.engine
        e.settings.max_active_downloads = 1
        e.apply_settings()
        for start in (True, False):             # waiting for its turn, or paused and resumed at once
            with self.subTest(start=start):
                first = self.begin()
                other = e.add_direct(self.base + '/b/file.bin', start=start)
                wait(lambda: False, 1.2)
                e.remove([first.id], delete_files=True)
                if not start:
                    e.resume([other.id])
                self.check(other, '/b/file.bin')
                e.remove([other.id], delete_files=True)
                self.assertTrue(wait(lambda: not os.listdir(self.folder), 5), os.listdir(self.folder))

    def test_folders_that_overlap(self):
        for one, two, same in (('a/Pack', 'a', True), ('a', 'a/Pack', True), ('a', 'a', True), ('a', 'ab', False)):
            self.assertEqual(engine._overlap(os.path.abspath(one), os.path.abspath(two)), same)

    def test_nothing_added(self):
        self.engine.remove([self.begin().id], delete_files=True)
        self.assertTrue(wait(lambda: not os.listdir(self.folder), 5), os.listdir(self.folder))


if __name__ == '__main__':
    unittest.main()
