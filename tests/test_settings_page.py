"""Settings, as a page of the main window rather than a window of its own.
    <Grabbit's venv python> tests\\test_settings_page.py"""
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
# test_blossom sets up the app, a data folder, and a stand-in engine and tray.
from test_blossom import WORK, _Engine, _Tray, app, run

from PySide6.QtCore import QByteArray, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QDialogButtonBox, QPushButton, QToolBar

from grabbit.settings import Settings
from grabbit.ui import main_window
from grabbit.ui.settings_dialog import SettingsDialog


class SettingsPageTest(unittest.TestCase):
    def setUp(self):
        self.checks = []
        for owner, name, stand_in in ((main_window, 'SuiteTray', _Tray),
                                      (main_window.MainWindow, 'check_for_updates',
                                       lambda window, manual=True, force=False: self.checks.append(manual))):
            self.addCleanup(setattr, owner, name, getattr(owner, name))
            setattr(owner, name, stand_in)
        self.settings = Settings(download_dir=str(WORK), check_for_updates=False, watch_clipboard=False,
                                 confirm_remove=False)
        self.engine = _Engine(5)
        self.applied, self.removed = [], []
        self.engine.apply_settings = lambda: self.applied.append(True)
        self.engine.remove = lambda ids, files: self.removed.append((ids, files))
        self.window = main_window.MainWindow(self.engine, self.settings)
        self.addCleanup(self.window.deleteLater)
        self.addCleanup(self.window.hide)
        self.window.resize(1180, 720)
        self.window.show()
        self.window.activateWindow()                # for the shortcuts
        run(100)

    def open(self) -> SettingsDialog:
        self.window.open_settings()
        run(50)
        return self.window.settings_page

    def press(self, key, modifiers=Qt.NoModifier):
        QTest.keyClick(app.focusWidget() or self.window, key, modifiers)
        run(20)

    def assert_closed(self):
        self.assertIsNone(self.window.settings_page)
        self.assertIs(self.window.body.currentWidget(), self.window.splitter)
        self.assertEqual(self.window.body.count(), 1)
        self.assertTrue(self.window.view.isVisible())
        self.assertTrue(self.window.toolbar.isVisible())
        run(20)
        self.assertEqual([bar.windowTitle() for bar in self.window.findChildren(QToolBar)], ['Main'])

    def test_it_opens_inside_the_window(self):
        windows = {w for w in app.topLevelWidgets() if w.isVisible()}
        height, top = self.window.toolbar.height(), self.window.body.y()
        page = self.open()
        self.assertEqual({w for w in app.topLevelWidgets() if w.isVisible()}, windows)
        self.assertIs(page.window(), self.window)
        self.assertIs(self.window.body.currentWidget(), page)
        self.assertTrue(page.isVisible())
        self.assertFalse(self.window.toolbar.isVisible())
        self.assertEqual(self.window.back_bar.height(), height)
        self.assertEqual(self.window.body.y(), top, 'no jump')
        self.assertIs(app.focusWidget(), page.nav)
        self.assertEqual(self.window.size().toTuple(), (1180, 720))

    def test_back_cancel_and_escape_discard(self):
        def back():
            self.window.back_bar.actions()[0].trigger()

        def cancel():
            page.findChild(QDialogButtonBox).button(QDialogButtonBox.Cancel).click()

        def escape():
            self.press(Qt.Key_Escape)

        def escape_in_a_box():
            page.trackers.setFocus()
            self.press(Qt.Key_Escape)

        for leave in (back, cancel, escape, escape_in_a_box):
            with self.subTest(leave.__name__):
                page = self.open()
                page.max_active.setValue(11)
                leave()
                self.assert_closed()
                self.assertEqual(self.settings.max_active_downloads, 5)
                self.assertEqual(self.applied, [])
                self.assertIs(app.focusWidget(), self.window.view)

    def test_ok_and_enter_save_and_apply(self):
        def ok():
            page.findChild(QDialogButtonBox).button(QDialogButtonBox.Ok).click()

        def enter():
            page.download_dir.setFocus()
            self.press(Qt.Key_Return)

        for value, leave in ((11, ok), (12, enter)):
            with self.subTest(leave.__name__):
                page = self.open()
                page.max_active.setValue(value)
                leave()
                self.assert_closed()
                self.assertEqual(self.settings.max_active_downloads, value)
        self.assertEqual(len(self.applied), 2)

    def test_enter_after_ok_had_the_keyboard(self):
        page = self.open()
        buttons = page.findChild(QDialogButtonBox)
        page.max_active.setValue(7)
        buttons.button(QDialogButtonBox.Ok).setFocus()
        page.max_active.setFocus()
        self.press(Qt.Key_Return)
        self.assert_closed()
        self.assertEqual(self.settings.max_active_downloads, 7)
        page = self.open()
        page.max_active.setValue(9)
        page.findChild(QDialogButtonBox).button(QDialogButtonBox.Cancel).setFocus()
        self.press(Qt.Key_Return)
        self.assert_closed()
        self.assertEqual(self.settings.max_active_downloads, 7, 'Enter on Cancel cancels')

    def test_the_speed_graph_has_no_gap(self):
        pushed = []
        self.window.graph.push_tasks = pushed.append
        self.window.show_graph(True)
        self.open()
        pushed.clear()
        self.window._tick()
        self.assertEqual(len(pushed), 1)
        self.assertFalse(self.window.action_check_updates.isEnabled(), 'an update would restart Grabbit')

    def test_nothing_acts_on_the_hidden_list(self):
        view = self.window.view
        view.setCurrentIndex(view.model().index(0, 0))
        view.setFocus()
        self.assertTrue(self.window.action_remove.isEnabled())
        page = self.open()
        # as a tick of the engine's would
        self.engine.tasks_updated.emit(['t0'])
        for action in (self.window.action_resume, self.window.action_pause, self.window.action_remove,
                       self.window.action_open_folder, self.window.action_settings, self.window.action_graph):
            self.assertFalse(action.isEnabled(), action.text())
        self.assertIsNone(self.window.createPopupMenu())
        page.enable_dht.setFocus()
        view.clearSelection()
        for key, modifiers in ((Qt.Key_Delete, Qt.NoModifier), (Qt.Key_Delete, Qt.ShiftModifier),
                               (Qt.Key_A, Qt.ControlModifier)):
            self.press(key, modifiers)
        self.assertEqual(self.removed, [])
        self.assertEqual(view.selectionModel().selectedRows(), [])
        page.reject()
        run(20)
        self.press(Qt.Key_A, Qt.ControlModifier)
        self.assertEqual(len(view.selectionModel().selectedRows()), 5)
        self.press(Qt.Key_Delete)
        self.assertEqual(len(self.removed), 1)

    def test_quitting_with_it_open_saves_the_layout_as_without_it(self):
        self.window.tray.stop = lambda: None
        state = self.window.saveState()
        self.open()
        with mock.patch.object(main_window.QApplication, 'quit'):
            self.window.quit_app()
        self.assertIsNone(self.window.settings_page)
        self.assertFalse(self.window.toolbar.isHidden())
        saved = QByteArray.fromBase64(self.settings.window_state.encode())
        self.assertEqual(saved, state)
        self.window.toolbar.hide()
        self.assertTrue(self.window.restoreState(saved))
        self.assertFalse(self.window.toolbar.isHidden())

    def test_a_small_window_gets_its_size_back(self):
        self.window.resize(100, 100)
        run(50)
        size = self.window.size()
        page = self.open()
        self.assertGreaterEqual(page.height(), page.minimumSizeHint().height(), 'nothing squashed')
        page.reject()
        run(50)
        self.assertEqual(self.window.size(), size)

    def test_what_changed_elsewhere_is_kept_unless_changed_here(self):
        page = self.open()
        page.up_limit.setValue(50)
        self.settings.download_limit_kib = 300          # the status bar's speed limit
        self.settings.upload_limit_kib = 400
        self.settings.proxy = 'http://elsewhere:1'      # applies after a restart, but not this page's doing
        self.settings.recent_dirs = [str(WORK)]
        with mock.patch.object(main_window.QMessageBox, 'information') as told:
            page._save()
        self.assertEqual((self.settings.download_limit_kib, self.settings.upload_limit_kib), (300, 50))
        self.assertEqual(self.settings.proxy, 'http://elsewhere:1')
        self.assertEqual(self.settings.recent_dirs, [str(WORK)])
        told.assert_not_called()

    def test_opening_again_keeps_what_was_typed(self):
        page = self.open()
        page.max_active.setValue(11)
        self.window.open_settings()
        self.assertIs(self.window.settings_page, page)
        self.assertEqual(page.max_active.value(), 11)
        self.assertEqual(self.window.body.count(), 2)

    def test_check_now_saves_closes_and_checks(self):
        page = self.open()
        page.max_active.setValue(9)
        self.checks.clear()
        next(b for b in page.findChildren(QPushButton) if b.text() == 'Check now').click()
        self.assert_closed()
        self.assertEqual(self.settings.max_active_downloads, 9)
        self.assertEqual(self.checks, [True])


if __name__ == '__main__':
    unittest.main(verbosity=2)
