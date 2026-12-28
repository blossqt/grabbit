"""The add window goes once it has been answered, but not while a link is still being read for it -
destroying it then would hold the whole app until that was done.
    <Grabbit's venv python> tests\\test_dialogs_freed.py"""
import os
import shutil
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))

from PySide6.QtCore import QEvent  # noqa: E402
from PySide6.QtWidgets import QApplication, QWidget  # noqa: E402

app = QApplication.instance() or QApplication([])

from grabbit import analyze, paths  # noqa: E402
from grabbit.settings import Settings  # noqa: E402
from grabbit.ui.add_dialog import AddDialog  # noqa: E402
from grabbit.ui.main_window import _freed  # noqa: E402


def settle(seconds=0.0):
    end = time.monotonic() + seconds
    while True:
        app.processEvents()
        app.sendPostedEvents(None, QEvent.DeferredDelete)
        if time.monotonic() >= end:
            return
        time.sleep(0.02)


class FreedTests(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.root, True)
        paths.set_data_dir(os.path.join(self.root, 'data'))
        self.window = QWidget()
        self.settings = Settings(download_dir=self.root)

    def test_editing_the_link_box_keeps_local_torrents_until_removed(self):
        path = Path(self.root) / 'sample.torrent'
        path.write_bytes(b'd4:infod6:lengthi5e4:name5:a.txt12:piece lengthi16e6:pieces20:01234567890123456789ee')
        with _freed(AddDialog(self.settings, self.window)) as dialog:
            dialog.add_torrent_file(str(path))
            dialog.input.setPlainText('unrelated draft')
            dialog._analyze_now()
            card = dialog._cards[str(path)]
            self.assertEqual(card.requests()[0]['data'], path.read_bytes())
            self.assertTrue(dialog.download_button.isEnabled())
            card.removed.emit(card)
            dialog._analyze_now()
            self.assertNotIn(str(path), dialog._cards)
            self.assertFalse(dialog.download_button.isEnabled())
            dialog.done(0)
        settle()

    def test_gone_once_read_even_after_an_error(self):
        with self.assertRaises(KeyError):
            with _freed(AddDialog(self.settings, self.window)) as dialog:
                dialog.done(0)
                raise KeyError('adding one failed')
        settle()
        self.assertEqual(self.window.findChildren(AddDialog), [])

    def test_waits_for_a_link_being_read(self):
        release = threading.Event()
        real = analyze.analyze

        def slow(url, settings):
            release.wait(20)
            return analyze.Analysis(url=url, kind=analyze.KIND_ERROR, error='no')

        analyze.analyze = slow
        self.addCleanup(setattr, analyze, 'analyze', real)
        with _freed(AddDialog(self.settings, self.window, 'https://example.com/a')) as dialog:
            dialog.done(0)
        began = time.monotonic()
        settle(0.7)
        self.assertLess(time.monotonic() - began, 5, 'the window is not held up')
        self.assertEqual(len(self.window.findChildren(AddDialog)), 1)
        release.set()
        settle(1.5)
        self.assertEqual(self.window.findChildren(AddDialog), [])


if __name__ == '__main__':
    unittest.main()
