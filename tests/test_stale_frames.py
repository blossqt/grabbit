"""No old frame on screen between one view and the next: the clipboard banner, link and all, is gone
from the screen before the add window opens over it (so it neither lingers while that window is
made nor shows again for a moment as it closes), and the add window opens already looking at the
link it was given, rather than as a big box that jumps half a second later.
    <Grabbit's venv python> tests\\test_stale_frames.py"""
import os
import shutil
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))

from PySide6.QtCore import QEvent, QObject, QTimer  # noqa: E402
from PySide6.QtGui import QGuiApplication  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

app = QApplication.instance() or QApplication([])

from grabbit import paths  # noqa: E402
from grabbit.ui import add_dialog, suitetheme, theme  # noqa: E402

theme.install(app)
suitetheme.motion_on = lambda: False     # the flower sways between two pictures that are compared
LINK = 'https://example.com/video/12345'


def settle(seconds: float = 0.6) -> None:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        app.processEvents()
        time.sleep(0.01)


class _OnShow(QObject):
    """Calls back as an add window shows, then closes it."""

    def __init__(self, callback):
        super().__init__()
        self.callback = callback

    def eventFilter(self, obj, event):
        if isinstance(obj, add_dialog.AddDialog) and event.type() == QEvent.Show:
            self.callback(obj)
            QTimer.singleShot(30, obj.reject)
        return False


class StaleFrameTests(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.root, True)
        paths.set_data_dir(os.path.join(self.root, 'data'))
        from grabbit.engine import Engine
        from grabbit.settings import Settings
        from grabbit.ui.main_window import MainWindow
        settings = Settings(download_dir=os.path.join(self.root, 'saves'))
        settings.watch_clipboard = True
        settings.close_to_tray = False
        with mock.patch.object(MainWindow, 'check_for_updates'):
            self.window = MainWindow(Engine(settings), settings)
            self.window.show()
            settle()                                # its opening animation done
        self.addCleanup(self.window.hide)
        self.addCleanup(QGuiApplication.clipboard().setText, '')

    def screen(self):
        w = self.window
        return w.screen().grabWindow(0, w.x(), w.y(), w.width(), w.height()).toImage()

    def banner_spot(self, image):
        """Where the banner sits, short of the filter box (its caret blinks)."""
        return image.copy(200, 60, 900, 50)

    def run_flow(self, flow):
        QGuiApplication.clipboard().setText(LINK)
        settle(0.1)
        self.assertTrue(self.window.banner.isVisible(), 'a copied link offers itself')
        shots = {}
        spy = _OnShow(lambda dialog: shots.__setitem__('as it opens', self.screen()))
        app.installEventFilter(spy)
        real_exec = add_dialog.AddDialog.exec

        def exec_(dialog):
            result = real_exec(dialog)
            shots['as it closes'] = self.screen()
            return result
        try:
            with mock.patch.object(add_dialog.AddDialog, 'exec', exec_):
                flow()
        finally:
            app.removeEventFilter(spy)
        settle(0.3)
        self.window.repaint()
        after = self.banner_spot(self.screen())
        self.assertFalse(self.window.banner.isVisible())
        for moment, shot in shots.items():
            self.assertEqual(self.banner_spot(shot), after, f'the banner is still on screen {moment}')

    def test_banner_download_button(self):
        self.run_flow(self.window._banner_accept)

    def test_add_link_with_a_link_copied(self):
        self.run_flow(self.window.open_add_dialog)

    def test_opens_looking_at_its_link(self):
        seen = {}

        def opened(dialog):
            seen['cards'] = list(dialog._cards)
            seen['cards shown'] = dialog.scroll.isVisibleTo(dialog)
        spy = _OnShow(opened)
        app.installEventFilter(spy)
        try:
            self.window.open_add_dialog(LINK)
        finally:
            app.removeEventFilter(spy)
        self.assertEqual(seen, {'cards': [LINK], 'cards shown': True})

    def test_a_pasted_link_is_looked_at_at_once(self):
        dialog = add_dialog.AddDialog(self.window.settings, self.window)
        self.addCleanup(dialog.reject)
        dialog.show()
        dialog.input.insertPlainText(LINK)          # as a paste does: all at once
        settle(0.05)
        self.assertEqual(list(dialog._cards), [LINK])
        dialog.input.clear()
        settle(0.05)
        dialog.input.insertPlainText('h')           # typing waits for a pause
        settle(0.05)
        self.assertTrue(dialog._timer.isActive())

    def test_a_finished_card_takes_its_place_and_the_loading_one_goes_at_once(self):
        dialog = add_dialog.AddDialog(self.window.settings, self.window)
        self.addCleanup(dialog.reject)
        dialog.show()
        first, second = add_dialog.LoadingCard('https://a.example/1'), add_dialog.LoadingCard('https://a.example/2')
        dialog._add_card(first.url, first)
        dialog._add_card(second.url, second)
        settle(0.05)
        done = add_dialog.ErrorCard(first.url, 'nothing here')
        dialog._add_card(first.url, done)
        self.assertFalse(first.isVisible(), 'the old card leaves the screen with its link')
        self.assertEqual(dialog.card_layout.indexOf(done), 0, 'the finished card keeps its place')


if __name__ == '__main__':
    unittest.main()
