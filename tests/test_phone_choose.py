"""The page for a pasted link on a phone, through its whole life: reading (slowly, or not at all),
its pictures (slow, dropped once, always failing, broken), and Download. Pictures come from a web
server of the test's own on 127.0.0.1.

    %LOCALAPPDATA%\\GrabbitBuild\\venv\\Scripts\\python.exe tests\\test_phone_choose.py
"""

import io
import os
import sys
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'android'), str(ROOT / 'app')]
for name, value in (('KIVY_NO_ARGS', '1'), ('KIVY_NO_CONSOLELOG', '1'), ('KIVY_NO_FILELOG', '1'),
                    ('KIVY_METRICS_DENSITY', '1'), ('KCFG_GRAPHICS_WINDOW_STATE', 'hidden')):
    os.environ.setdefault(name, value)

from kivy.base import EventLoop  # noqa: E402
from kivy.clock import Clock  # noqa: E402
from kivy.core.window import Window  # noqa: E402
from kivy.input.motionevent import MotionEvent  # noqa: E402
from kivy.uix.modalview import ModalView  # noqa: E402

EventLoop.ensure_window()

from PIL import Image  # noqa: E402

from grabbit import analyze as analyze_mod  # noqa: E402
from grabbit.mediaitems import MediaItem  # noqa: E402
from grabbit_mobile.ui import choose  # noqa: E402


def picture(width=320, height=180):
    out = io.BytesIO()
    Image.new('RGB', (width, height), (200, 40, 90)).save(out, 'JPEG')
    return out.getvalue()


class Site(BaseHTTPRequestHandler):
    """/ok..., /slow... (waits for Site.go), /once... (drops the first), /down... (503 until
    Site.mended), /gone... (404), /broken... (not a picture), /cut... (stops part way, once)."""

    seen = []
    files = {}
    go = threading.Event()
    mended = False

    def log_message(self, *args):
        pass

    def do_GET(self):
        path = self.path
        Site.seen.append(path)
        first = Site.seen.count(path) == 1
        data = Site.files.get(path) or picture()
        try:
            if path.startswith('/slow'):
                Site.go.wait(5)
            if path.startswith('/once') and first:
                self.close_connection = True
                return
            if path.startswith('/down') and not Site.mended:
                self.send_error(503)
                return
            if path.startswith('/gone') and not Site.mended:
                self.send_error(404)
                return
            if path.startswith('/broken') and not Site.mended:
                data = b'this is no picture at all' * 20
            self.send_response(200)
            self.send_header('Content-Length', str(len(data)))
            self.end_headers()
            if path.startswith('/cut') and first:
                data = data[:len(data) // 2]
                self.close_connection = True
            self.wfile.write(data)
        except OSError:
            pass


server = ThreadingHTTPServer(('127.0.0.1', 0), Site)
server.daemon_threads = True
threading.Thread(target=server.serve_forever, daemon=True).start()
BASE = f'http://127.0.0.1:{server.server_address[1]}'


def settings():
    return SimpleNamespace(video_quality='best', video_container='mp4', frame_format='png')


def frames(until=None, limit=6.0, count=None, pause=0.005):
    began = time.perf_counter()
    done = 0
    while True:
        EventLoop.idle()
        done += 1
        if count is not None and done >= count:
            return
        if until is not None and until():
            return
        if time.perf_counter() - began > limit:
            raise AssertionError('that never happened')
        time.sleep(pause)


def error(url='https://x.test/'):
    return analyze_mod.Analysis(url=url, kind=analyze_mod.KIND_ERROR, error='Could not reach that link')


def post(paths):
    items = [MediaItem(url='', kind='image', thumbnail=BASE + path, key=path) for path in paths]
    probe = SimpleNamespace(items=items, title='A post', site='Sample', uploader='', thumbnail='')
    return analyze_mod.Analysis(url='https://x.test/post', kind=analyze_mod.KIND_GALLERY, probe=probe)


def single(path):
    item = MediaItem(url='https://x.test/v', kind='video', thumbnail=BASE + path, heights=[720])
    probe = SimpleNamespace(items=[item], title='A video', site='Sample', uploader='',
                            thumbnail='', is_live=False)
    return analyze_mod.Analysis(url='https://x.test/v', kind=analyze_mod.KIND_MEDIA, probe=probe)


class Touch(MotionEvent):
    def depack(self, args):
        self.is_touch = True
        self.sx, self.sy = args[0], args[1]
        self.profile = ['pos']
        super().depack(args)


def tap(x, y):
    """A finger at this window position, through Kivy's own event loop."""
    touch = Touch('test', 1, [x / Window.width, y / Window.height], is_touch=True, type_id='touch')
    EventLoop.post_dispatch_input('begin', touch)
    frames(count=2)
    touch.update_time_end()
    EventLoop.post_dispatch_input('end', touch)
    frames(count=4)


class Case(unittest.TestCase):
    def setUp(self):
        Site.seen.clear()
        Site.go.clear()
        Site.mended = False
        patcher = mock.patch.object(choose, 'RETRY_AFTER', 0.02, create=True)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.chosen = []

    def tearDown(self):
        Site.go.set()
        for child in list(Window.children):
            if isinstance(child, ModalView):
                child.dismiss(animation=False)
        frames(count=3)

    def page(self, **kwargs):
        page = choose.ChoosePage('https://x.test/', settings(),
                                 on_choose=lambda *a: self.chosen.append(a), **kwargs)
        page.open()
        frames(until=lambda: page._anim_alpha == 1)
        frames(count=3)
        return page


class Reading(Case):
    def test_it_says_it_is_reading_at_once_and_then_that_it_still_is(self):
        with mock.patch.object(choose, 'SLOW_AFTER', 0.5, create=True):
            page = choose.ChoosePage('https://x.test/', settings(), on_choose=lambda *a: None)
            page.open()
            self.assertEqual(page.about.text, 'Reading link…')
            self.assertTrue(page.go.disabled)
            frames(until=lambda: page.about.text == 'Still reading the link…', limit=3)

    def test_an_answer_stops_the_still_reading_words(self):
        with mock.patch.object(choose, 'SLOW_AFTER', 0.6, create=True):
            page = self.page()
            page.show(error())
            frames(count=200)
            self.assertEqual(page.about.text, 'Could not reach that link')

    def test_a_link_that_failed_offers_retry_and_reads_again(self):
        asked = []
        page = self.page(on_retry=asked.append)
        page.show(error())
        frames(count=3)
        self.assertIs(page.retry_button.parent, page.buttons)
        page.retry_button.dispatch('on_release')
        page.retry_button.dispatch('on_release')
        self.assertEqual(asked, [page], 'once, however often it is pressed')
        self.assertIsNone(page.retry_button.parent)
        self.assertEqual(page.about.text, 'Reading link…')
        self.assertTrue(page.go.disabled)
        page.show(post(['/ok/a', '/ok/b']))
        self.assertEqual(page.go.text, 'Download')
        self.assertFalse(page.go.disabled)

    def test_no_retry_without_a_way_to(self):
        page = self.page()
        page.show(error())
        self.assertIsNone(page.retry_button.parent)

    def test_reading_starts_once_however_the_entrance_goes(self):
        """when_settled, with no frame ever reported as shown, a long stall part way (an app put
        away) and a screen managing ten frames a second."""
        for name, pause, stall in (('no flip', 0.005, 0), ('paused', 0.005, 1.0), ('slow', 0.1, 0)):
            with self.subTest(name), mock.patch.object(Window, 'flip', lambda: None):
                started = []
                page = choose.ChoosePage('https://x.test/', settings(), on_choose=lambda *a: None)
                page.open()
                page.when_settled(lambda: started.append(1))
                if stall:
                    frames(until=lambda: page._anim_alpha > 0, pause=pause)
                    time.sleep(stall)
                frames(until=lambda: page._anim_alpha == 1, pause=pause)
                frames(count=3)
                self.assertEqual(started, [1])
                page.dismiss(animation=False)


class Download(Case):
    def test_a_double_tap_downloads_once(self):
        page = self.page()
        page.show(post(['/ok/a', '/ok/b']))
        page.go.dispatch('on_release')          # both releases in one frame
        page.go.dispatch('on_release')
        self.assertEqual(len(self.chosen), 1)


class Pictures(Case):
    def shown(self, tile):
        return tile._picture_color.a > 0         # (an empty Rectangle still has a texture)

    def grid(self, paths):
        page = self.page()
        page.show(post(paths))
        return page

    def test_one_that_fails_does_not_stop_the_others_and_says_so(self):
        page = self.grid(['/down/a', '/gone/b', '/broken/c'] + [f'/ok/{n}' for n in range(3)])
        bad, good = page.tiles[:3], page.tiles[3:]
        frames(until=lambda: all(map(self.shown, good)) and all(t.missing for t in bad))
        for tile in bad:
            self.assertIn('No preview', tile.missing.text)
            self.assertIn('Retry', tile.missing.text)
        self.assertEqual(Site.seen.count('/down/a'), 2, 'a passing trouble is tried again')
        self.assertEqual(Site.seen.count('/gone/b'), 1, 'a missing picture is not')

    def test_a_tap_on_retry_asks_again_and_leaves_the_tick(self):
        page = self.grid(['/broken/a', '/ok/b'])
        tile = page.tiles[0]
        frames(until=lambda: tile.missing is not None)
        frames(count=20)
        Site.mended = True
        tap(*tile.to_window(tile.center_x, tile.center_y))
        self.assertTrue(tile.chosen)
        frames(until=lambda: self.shown(tile))
        self.assertIsNone(tile.missing)
        tap(*tile.to_window(tile.center_x, tile.center_y))
        frames(until=lambda: not tile.chosen)

    def test_a_dropped_or_cut_connection_is_tried_again(self):
        page = self.grid(['/once/a', '/cut/b'])
        frames(until=lambda: all(map(self.shown, page.tiles)))
        self.assertEqual((Site.seen.count('/once/a'), Site.seen.count('/cut/b')), (2, 2))

    def test_only_what_is_near_the_view_is_fetched(self):
        page = self.grid([f'/ok/{n}' for n in range(90)])
        frames(until=lambda: self.shown(page.tiles[0]))
        frames(count=80)
        self.assertLess(len(Site.seen), 30)
        page.grid_scroller.scroll_y = 0
        frames(until=lambda: self.shown(page.tiles[-1]))
        frames(count=40)
        self.assertLess(len(Site.seen), 60)

    def test_one_picture_a_frame_and_little_of_the_interface_thread(self):
        where, per_frame, spent = [], [], []
        cut = choose.square

        def square(data, side):
            where.append(threading.current_thread() is threading.main_thread())
            return cut(data, side)

        real = choose.upload

        def upload(decoded):
            began = time.perf_counter()
            texture = real(decoded)
            spent.append(time.perf_counter() - began)
            per_frame.append(Clock.frames)
            return texture

        with mock.patch.object(choose, 'square', square), mock.patch.object(choose, 'upload', upload):
            page = self.grid([f'/ok/{n}' for n in range(6)])
            time.sleep(1.0)                 # they all arrive during one long frame
            frames(until=lambda: all(map(self.shown, page.tiles)))
        self.assertEqual(where, [False] * 6)
        self.assertEqual(len(per_frame), len(set(per_frame)), 'two textures in one frame')
        print(f'\n  interface thread per tile: {1000 * sum(spent) / len(spent):.2f} ms, '
              f'worst {1000 * max(spent):.2f} ms', file=sys.stderr)

    def test_a_tile_keeps_no_more_of_a_picture_than_it_shows(self):
        """A square the width of the tile: the middle of the picture, as the tile showed it
        before, and nothing enlarged."""
        def banded(width, height):
            whole = Image.new('RGB', (width, height), (255, 0, 0))
            side, along = min(width, height), 1 if height > width else 0
            middle = [0, 0]
            middle[along] = (max(width, height) - side) // 2
            whole.paste((0, 255, 0), (*middle, middle[0] + side, middle[1] + side))
            out = io.BytesIO()
            whole.save(out, 'JPEG', quality=95)
            return out.getvalue()

        sizes = {'/tall': (1080, 1920), '/wide': (1920, 1080), '/tiny': (60, 40)}
        kept = []
        real = choose.upload

        def upload(decoded):
            kept.append(decoded)
            return real(decoded)

        with mock.patch.object(Site, 'files', {p: banded(*size) for p, size in sizes.items()}), \
                mock.patch.object(choose, 'upload', upload):
            page = self.grid(list(sizes))
            frames(until=lambda: all(map(self.shown, page.tiles)))
        tile_width = page.tiles[0].width
        for tile in page.tiles:
            width, height = tile._picture.texture.size
            self.assertEqual(width, height)
            self.assertLessEqual(width, tile_width + 1, tile.item.key)
            pixels = tile._picture.texture.pixels
            for start in range(0, len(pixels), 4 * max(1, width * height // 40)):
                red, green = pixels[start], pixels[start + 1]
                self.assertTrue(green > 200 and red < 60, f'{tile.item.key}: the edges are showing')
        self.assertEqual(page.tiles[2]._picture.texture.size, (40, 40), 'not enlarged')
        total = sum(width * height * 3 for width, height, *_ in kept)
        print(f'\n  tile {tile_width:.0f} px: textures {[d[:2] for d in kept]}, '
              f'{total / 1e6:.2f} MB', file=sys.stderr)

    def test_decoded_apart_looks_as_it_did(self):
        data = picture(64, 32)
        top = Image.new('RGB', (64, 32), (0, 0, 255))
        top.paste((255, 0, 0), (0, 0, 64, 16))
        out = io.BytesIO()
        top.save(out, 'PNG')
        for data in (out.getvalue(), data):
            old, new = choose.texture_from(data), choose.upload(choose.decode(data))
            self.assertEqual(old.size, new.size)
            self.assertEqual(old.tex_coords, new.tex_coords)

    def test_closing_part_way_stops_the_work(self):
        page = self.grid([f'/slow/{n}' for n in range(9)])
        frames(until=lambda: len(Site.seen) == choose.TileLoader.WORKERS)
        page.dismiss()
        Site.go.set()
        time.sleep(0.4)
        frames(count=10)
        self.assertEqual(len(Site.seen), choose.TileLoader.WORKERS)
        self.assertFalse(any(map(self.shown, page.tiles)))
        self.assertFalse([t for t in threading.enumerate() if t.name.startswith('grabbit-tiles')])

    def test_the_one_picture_failing_says_so_and_a_tap_tries_again(self):
        page = self.page()
        page.show(single('/down/thumb'))
        self.assertEqual(page.picture_note.text, 'Loading preview')
        frames(until=lambda: page.picture_note.text == 'Preview unavailable\nTap to retry')
        self.assertFalse(page.go.disabled, 'the download does not need its picture')
        Site.mended = True
        card = page.picture_card
        tap(card.center_x, card.center_y)
        frames(until=lambda: page.picture.texture is not None and page.picture.opacity == 1)
        self.assertEqual(page.picture_note.text, '')

    def test_closing_while_the_one_picture_comes(self):
        page = self.page()
        page.show(single('/slow/thumb'))
        frames(until=lambda: Site.seen)
        page.dismiss()
        Site.go.set()
        time.sleep(0.3)
        frames(count=10)
        self.assertIsNone(page._picture_texture)


if __name__ == '__main__':
    unittest.main()
