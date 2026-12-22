"""The pictures shown while adding downloads are kept only as large as they are shown, loaded
only for what is on screen, and sharp where they are large or the screen's scale changes
(ui\\thumbs.py, ui\\gallery.py). Served by a web server of the test's own on 127.0.0.1.
    <Grabbit's venv python> tests\\test_thumbs.py"""
import io
import os
import sys
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))

from PIL import Image  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

APP = QApplication.instance() or QApplication([])

from grabbit.mediaitems import MediaItem  # noqa: E402
from grabbit.ui import gallery, thumbs  # noqa: E402

COUNT = 100


def picture(width, height, kind='JPEG'):
    out = io.BytesIO()
    Image.new('RGB', (width, height), (40, 90, 160)).save(out, kind)
    return out.getvalue()


class Site(BaseHTTPRequestHandler):
    files: dict = {}
    asked: list = []
    delay = 0.0

    def do_GET(self):
        Site.asked.append(self.path)
        time.sleep(Site.delay)
        data = Site.files.get(self.path.split('?')[0])
        self.send_response(200 if data else 404)
        self.send_header('Content-Length', str(len(data or b'')))
        self.end_headers()
        if data:
            self.wfile.write(data)

    def log_message(self, *args):
        pass


class Server(ThreadingHTTPServer):
    daemon_threads = True

    def handle_error(self, request, client_address):
        pass


def wait(condition, seconds=30):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        APP.processEvents()
        if condition():
            return True
        time.sleep(0.01)
    return False


def settle(loader):
    for _ in range(20):
        APP.processEvents()
        time.sleep(0.01)
    assert wait(lambda: not loader.waiting())


class ThumbTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = Server(('127.0.0.1', 0), Site)
        cls.base = f'http://127.0.0.1:{cls.server.server_port}'
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        Site.files = {'/wide.jpg': picture(4000, 1000), '/big.jpg': picture(3000, 2000),
                      '/big.png': picture(1000, 1500, 'PNG'), '/small.jpg': picture(60, 40)}

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def setUp(self):
        Site.asked, Site.delay = [], 0.0
        thumbs._loader = self.loader = thumbs.ThumbnailLoader()
        self.addCleanup(settle, self.loader)

    def get(self, name, place):
        url = self.base + name
        self.loader.request(url, None, place)
        self.assertTrue(wait(lambda: self.loader.cached(url, place) is not None))
        return self.loader.cached(url, place)

    def size(self, name, *place):
        pixmap = self.get(name, thumbs.box(*place))
        return pixmap.width(), pixmap.height()

    def test_copies_are_the_size_shown(self):
        self.assertEqual(self.size('/big.jpg', 140, 140, thumbs.TILE), (140, 140))
        self.assertEqual(self.size('/wide.jpg', 140, 140, thumbs.TILE, 2.0), (280, 280))
        self.assertEqual(self.size('/big.png', 128, 72, thumbs.CARD), (128, 72))
        self.assertEqual(self.size('/big.jpg', 192, 108, thumbs.FIT), (162, 108))
        self.assertEqual(self.size('/small.jpg', 140, 140, thumbs.TILE), (40, 40))     # never enlarged
        self.assertEqual(self.size('/big.jpg', 900, 600, thumbs.PREVIEW, 2.0), (1800, 1200))

    def test_one_fetch_serves_every_size(self):
        self.get('/big.jpg', thumbs.box(140, 140, thumbs.TILE))
        self.get('/big.jpg', thumbs.box(140, 140, thumbs.TILE, 1.5))
        self.assertEqual(Site.asked, ['/big.jpg'])

    def test_the_copies_are_bounded(self):
        self.loader.budget = 10 * 140 * 140 * 4
        place = thumbs.box(140, 140, thumbs.TILE)
        for n in range(30):
            self.get(f'/big.jpg?{n}', place)
        self.assertLessEqual(self.loader.used, self.loader.budget)
        self.assertEqual(len(self.loader._cache), 10)

    def items(self, count=COUNT):
        return [MediaItem(key=str(n), kind='image', title=str(n), thumbnail=f'{self.base}/big.jpg?{n}',
                          preview=f'{self.base}/big.jpg?{n}') for n in range(count)]

    def grid(self):
        grid = gallery.GalleryGrid()
        self.addCleanup(grid.deleteLater)
        grid.resize(700, 300)
        grid.set_items(self.items())
        grid.resize(700, grid.height())
        grid.show()
        return grid

    def loaded(self):
        return {int(url.rsplit('?', 1)[1]) for url, _ in self.loader._cache}

    def test_only_what_is_on_screen_and_near_it_is_loaded(self):
        grid = self.grid()
        self.assertTrue(wait(lambda: 0 in self.loaded()))
        settle(self.loader)
        first = self.loaded()
        self.assertLess(len(first), 30)
        self.assertEqual(first, set(range(len(first))))
        grid.scrollToBottom()
        self.assertTrue(wait(lambda: COUNT - 1 in self.loaded()))
        settle(self.loader)
        self.assertLess(len(self.loaded()), 60)
        self.assertNotIn(COUNT // 2, self.loaded())

    def test_another_screen_scale_gets_pictures_of_its_own_size(self):
        grid = self.grid()
        self.assertTrue(wait(lambda: 0 in self.loaded()))
        settle(self.loader)
        grid.devicePixelRatioF = lambda: 2.0
        real = gallery._place
        gallery._place = lambda widget: thumbs.box(140, 140, thumbs.TILE, 2.0)
        self.addCleanup(setattr, gallery, '_place', real)
        grid.viewport().update()
        url = f'{self.base}/big.jpg?0'
        self.assertTrue(wait(lambda: self.loader.cached(url, (280, 280, thumbs.TILE)) is not None))
        self.assertEqual(self.loader.cached(url, (280, 280, thumbs.TILE)).width(), 280)

    def test_shutting_down_stops_what_is_loading(self):
        Site.delay = 0.5
        grid = self.grid()
        self.assertTrue(wait(lambda: self.loader.waiting() > thumbs.THREADS))
        grid.shutdown()
        self.assertEqual(len(self.loader._queue), 0)
        settle(self.loader)
        self.assertEqual(len(self.loader._cache), 0)
        self.assertLessEqual(len(Site.asked), thumbs.THREADS)

    def test_the_big_preview_is_sharp(self):
        dialog = gallery.PreviewDialog(self.items(3), 0, [True] * 3)
        self.addCleanup(dialog.deleteLater)
        dialog.show()
        self.assertTrue(wait(lambda: not dialog.image.pixmap().isNull()))
        settle(self.loader)
        shown, area = dialog.image.pixmap(), dialog.image.size()
        self.assertTrue(shown.width() >= area.width() - 2 or shown.height() >= area.height() - 2)
        self.assertGreaterEqual(dialog._picture.height(), shown.height())
        dialog.resize(1400, 1000)
        self.assertTrue(wait(lambda: dialog.image.pixmap().height() > shown.height() + 100))
        dialog.step(1)
        dialog.step(1)
        self.assertTrue(wait(lambda: dialog._picture is not None))
        self.assertLessEqual(len(self.loader._previews), thumbs.PREVIEWS)
        dialog.accept()
        self.assertEqual(len(self.loader._previews), 0)


if __name__ == '__main__':
    unittest.main()
