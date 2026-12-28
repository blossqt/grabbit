"""Settings, as a page of the main window rather than a window of its own.
    <Grabbit's venv python> tests\\test_settings_page.py"""
import json
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
# test_blossom sets up the app, a data folder, and a stand-in engine and tray.
from test_blossom import WORK, _Engine, _Tray, app, run

from PySide6.QtCore import QByteArray, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QDialogButtonBox, QLabel, QPushButton, QToolBar

from grabbit import APP_NAME, APP_VERSION, paths
from grabbit.engine import Engine
from grabbit.settings import Settings
from grabbit.ui import main_window, settings_dialog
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

    def saved(self) -> dict:
        return json.loads((Path(paths.data_dir()) / 'settings.json').read_text(encoding='utf-8'))

    def test_there_is_no_ok_or_cancel_and_the_version_stays(self):
        page = self.open()
        self.assertIsNone(page.findChild(QDialogButtonBox))
        self.assertTrue([w for w in page.findChildren(QLabel) if w.text() == f'{APP_NAME} {APP_VERSION}'])

    def test_switches_and_choices_save_and_apply_at_once(self):
        page = self.open()
        page.notify.setChecked(False)
        self.assertFalse(self.saved()['notify_on_complete'])
        page.quality.setCurrentIndex(page.quality.findData('720'))
        self.assertEqual(self.saved()['video_quality'], '720')
        self.assertEqual(self.applied, [], 'nothing of the engine was touched')
        with mock.patch.object(main_window.theme, 'apply_theme') as themed:
            page.theme.setCurrentIndex(page.theme.findData('dark'))
        themed.assert_called_once_with(app, 'dark')
        self.assertEqual(self.applied, [])
        self.assertIs(self.window.settings_page, page)

    def test_a_box_saves_on_enter_and_enter_stays(self):
        page = self.open()
        page.max_active.setFocus()
        page.max_active.lineEdit().selectAll()
        QTest.keyClicks(page.max_active, '11')
        self.assertEqual(self.settings.max_active_downloads, 5, 'not while typing')
        self.press(Qt.Key_Return)
        self.assertEqual(self.saved()['max_active_downloads'], 11)
        self.assertEqual(len(self.applied), 1)
        self.press(Qt.Key_Return)
        self.assertEqual(len(self.applied), 1)
        self.assertIs(self.window.settings_page, page)

    def test_a_box_saves_on_leaving_it(self):
        page = self.open()
        page.pages.setCurrentIndex(4)
        run(50)
        page.proxy.setFocus()
        QTest.keyClicks(page.proxy, ' http://h:1 ')
        self.assertEqual(self.settings.proxy, '')
        page.user_agent.setFocus()
        run(20)
        self.assertEqual(self.saved()['proxy'], 'http://h:1')
        page.extra_options.setFocus()
        QTest.keyClicks(page.extra_options, 'a=b')
        page.user_agent.setFocus()
        run(20)
        self.assertEqual(self.saved()['aria2_extra_options'], 'a=b')

    def test_every_way_of_leaving_keeps_what_was_typed(self):
        def back():
            self.window.back_bar.actions()[0].trigger()

        def escape():
            self.press(Qt.Key_Escape)

        for value, leave in (('a', back), ('b', escape)):
            with self.subTest(leave.__name__):
                page = self.open()
                page.pages.setCurrentIndex(1)
                run(50)
                page.trackers.setFocus()
                page.trackers.setPlainText(value)
                leave()
                self.assert_closed()
                self.assertEqual(self.saved()['extra_trackers'], value)
                self.assertIs(app.focusWidget(), self.window.view)

    def test_engine_settings_wait_for_the_next_start_and_the_line_stands_out(self):
        page = self.open()
        peers = self.settings.max_peers
        lines = (page.torrent_line, page.advanced_line)
        self.assertEqual({line.text() for line in lines}, {'Changes here apply the next time Grabbit starts.'})

        def marked():
            return [bool(line.property('waiting')) for line in (page.torrent_line, page.advanced_line)]

        self.assertEqual(marked(), [False, False])
        page.max_peers.setValue(peers + 1)
        page.commit('max_peers')
        self.assertEqual(marked(), [True, False])
        page.max_peers.setValue(peers)
        page.commit('max_peers')
        self.assertEqual(marked(), [False, False])
        page.proxy.setText('http://h:1')
        page.commit('proxy')
        self.assertEqual(marked(), [False, True])
        self.assertEqual(self.applied, [])
        with mock.patch.object(main_window.QMessageBox, 'information') as told, \
                mock.patch.object(main_window.QMessageBox, 'warning') as warned:
            page.reject()
        told.assert_not_called()
        warned.assert_not_called()
        page = self.open()
        self.assertEqual([bool(page.torrent_line.property('waiting')),
                          bool(page.advanced_line.property('waiting'))], [False, True], 'still not in force')

    def test_the_running_engine_is_given_none_of_them(self):
        calls = []
        engine = Engine(self.settings)
        self.addCleanup(engine._executor.shutdown)
        engine.client = mock.Mock(call=lambda *args: calls.append(args))
        engine._submit = lambda work: work()
        self.settings.proxy, self.settings.max_peers, self.settings.bt_port = 'http://h:1', 7, 23456
        self.settings.user_agent, self.settings.aria2_extra_options = 'x', 'a=b'
        engine.apply_settings()
        (method, options), = calls
        self.assertEqual(method, 'aria2.changeGlobalOption')
        self.assertEqual(set(options), {'max-concurrent-downloads', 'max-overall-download-limit',
                                        'max-overall-upload-limit', 'max-connection-per-server', 'split',
                                        'min-split-size', 'dir'})

    def test_quitting_with_it_open_loses_nothing(self):
        self.window.tray.stop = lambda: None
        page = self.open()
        page.enable_pex.setChecked(False)
        page.proxy.setText('http://h:2')
        with mock.patch.object(main_window.QApplication, 'quit'):
            self.window.quit_app()
        self.assertEqual((self.saved()['proxy'], self.saved()['enable_pex']), ('http://h:2', False))

    def test_a_folder_that_cannot_be_made_is_not_saved(self):
        blocker = WORK / 'a file'
        blocker.write_text('x')
        for typed in (str(blocker / 'inside'), str(blocker), 'relative', ''):
            with self.subTest(typed):
                page = self.open()
                page.download_dir.setText(typed)
                page.commit('download_dir')
                self.assertTrue(page.folder_problem.isVisibleTo(page))
                self.assertEqual(self.settings.download_dir, str(WORK))
                page.reject()
                self.assertEqual(self.settings.download_dir, str(WORK))
        self.assertEqual(self.applied, [])
        page = self.open()
        self.assertEqual(page.download_dir.text(), str(WORK))
        new = WORK / 'new' / 'deeper'
        page.download_dir.setText(str(new))
        page.commit('download_dir')
        self.assertTrue(new.is_dir())
        self.assertFalse(page.folder_problem.isVisibleTo(page))
        self.assertEqual(self.saved()['download_dir'], str(new))
        self.assertEqual(len(self.applied), 1)

    def test_a_save_that_fails_is_said_and_undone(self):
        page = self.open()
        with mock.patch.object(Settings, 'save', side_effect=OSError(28, 'No space left')):
            page.notify.setChecked(False)
        self.assertTrue(page.notify.isChecked())
        self.assertTrue(self.settings.notify_on_complete)
        self.assertIn('No space left', page.save_problem.text())
        self.assertTrue(page.save_problem.isVisibleTo(page))
        page.notify.setChecked(False)
        self.assertFalse(page.save_problem.isVisibleTo(page))

    def test_a_save_that_fails_on_leaving_keeps_the_page(self):
        def back():
            self.window.back_bar.actions()[0].trigger()

        for leave in (back, lambda: self.press(Qt.Key_Escape)):
            page = self.open()
            page.proxy.setText('http://h:9')
            with mock.patch.object(Settings, 'save', side_effect=OSError(28, 'No space left')):
                leave()
            self.assertIs(self.window.settings_page, page)
            self.assertIn('No space left', page.save_problem.text())
            self.assertEqual((page.proxy.text(), self.settings.proxy), ('', ''))
            leave()
            self.assert_closed()

    def test_magnet_links_at_once(self):
        with mock.patch.object(settings_dialog.associations, 'is_magnet_handler', return_value=False), \
                mock.patch.object(settings_dialog.associations, 'set_magnet_handler', return_value=True) as set_, \
                mock.patch.object(settings_dialog.associations, 'register_torrent_type') as register:
            page = self.open()
            page.magnet_handler.setChecked(True)
        set_.assert_called_once_with(True)
        register.assert_called_once_with()
        self.assertTrue(self.saved()['magnet_handler'])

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
        self.settings.download_limit_kib = 300          # the status bar's speed limit
        self.settings.upload_limit_kib = 400
        page.up_limit.setValue(50)
        page.reject()
        self.assertEqual((self.settings.download_limit_kib, self.settings.upload_limit_kib), (300, 50))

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
