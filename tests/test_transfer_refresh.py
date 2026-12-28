"""Transfer sorting and status refresh with the offscreen window's fake engine and tray."""

import unittest
from unittest import mock

from test_blossom import WORK, Settings, State, Task, _Engine, _Tray, app, main_window

from PySide6.QtCore import Qt

from grabbit.ui import suitesettings
from grabbit.ui.transfer_model import COL_ADDED, COL_ETA, SORT_ROLE, TASK_ID_ROLE, TransferModel


class TransferSortTest(unittest.TestCase):
    def test_every_sort_value_preserves_the_original_ordering_key(self):
        engine = _Engine(0)
        task = Task(id='one', kind='torrent', name='Demo.ZIP', save_dir='Folder', state=State.DOWNLOADING,
                    total=100, done=37, uploaded=150, connections=6, seeds=2, down_speed=45, up_speed=8,
                    added_at=1234, eta=0)
        engine.store.add(task)
        model = TransferModel(engine)
        expected = ['demo.zip', 100, 0.37, State.DOWNLOADING, 2006, 45, 8, 0, 1.5, 1234, 'folder']
        self.assertEqual([model.index(0, i).data(SORT_ROLE) for i in range(model.columnCount())], expected)
        task.eta = None
        self.assertEqual(model.index(0, COL_ETA).data(SORT_ROLE), float('inf'))
        self.assertEqual(model.index(0, 0).data(), 'Demo.ZIP')
        self.assertEqual(model.index(0, COL_ADDED).data(TASK_ID_ROLE), 'one')

    def test_unused_roles_skip_the_store_and_sort_reads_only_the_requested_field(self):
        engine = _Engine(1)
        model = TransferModel(engine)
        with mock.patch.object(engine.store, 'get') as get:
            self.assertIsNone(model.index(0, 0).data(Qt.BackgroundRole))
            get.assert_not_called()
        task = mock.Mock(spec=['added_at'], added_at=98)
        self.assertEqual(model.sort_value(task, COL_ADDED), 98)


class TransferRefreshTest(unittest.TestCase):
    def setUp(self):
        self.enterContext(mock.patch.object(main_window, 'SuiteTray', _Tray))
        self.checked = self.enterContext(mock.patch.object(main_window.MainWindow, 'check_for_updates'))
        self.engine = _Engine(0)
        settings = Settings(download_dir=str(WORK), watch_clipboard=False, show_torrent_dialog=False)
        self.window = main_window.MainWindow(self.engine, settings)
        self.addCleanup(self.window.deleteLater)
        self.addCleanup(self.window.hide)
        app.processEvents()

    def add(self, name, state, **values):
        task = Task(id=name, name=name, state=state, **values)
        self.engine.store.add(task)
        self.engine.task_added.emit(task.id)
        return task

    def counts(self):
        sidebar = self.window.sidebar
        counts = {}
        for row in range(sidebar.count()):
            item = sidebar.item(row)
            data = item.data(Qt.UserRole)
            if data and data[0] == 'status':
                counts[data[1]] = item.data(suitesettings.COUNT) or 0
        return counts

    def test_tray_start_keeps_update_checks_and_shows_current_counts_immediately(self):
        w = self.window
        self.assertFalse(w._ui_timer.isActive())
        self.assertTrue(w._update_timer.isActive())
        self.checked.assert_called_once_with(False)
        self.add('queued', State.QUEUED)
        self.add('magnet', State.METADATA, kind='magnet')
        self.add('extracting', State.EXTRACTING)
        self.add('processing', State.PROCESSING)
        self.add('fetching', State.DOWNLOADING, down_speed=300, up_speed=100)
        self.add('sharing', State.SEEDING, up_speed=5)
        self.add('paused', State.PAUSED)
        self.add('done', State.COMPLETED)
        self.add('error', State.ERROR)
        w.tray.clicked.emit('show')
        self.assertTrue(w._ui_timer.isActive())
        self.assertEqual(self.counts(), dict(all=9, downloading=5, seeding=1, completed=1,
                                            paused=1, active=2, inactive=7, error=1))
        self.assertIn('9 download(s), 5 active', w.count_label.text())
        w.hide()
        self.assertFalse(w._ui_timer.isActive())
        w._update_timer.timeout.emit()
        self.assertEqual(self.checked.call_count, 2)

    def test_hidden_transfer_changes_refresh_on_restore_and_when_visible(self):
        w = self.window
        task = self.add('fetching', State.METADATA, kind='magnet')
        w.show()
        w.details.set_task(task.id)
        status = w.details._fields['Status']
        self.assertEqual(status.text(), task.status_text)
        w.hide()
        task.state = State.DOWNLOADING
        task.down_speed = 55
        self.engine.tasks_updated.emit([task.id])
        self.assertNotEqual(status.text(), task.status_text)
        w.show()
        self.assertEqual(status.text(), task.status_text)
        self.assertEqual(self.counts()['active'], 1)
        task.state, task.down_speed = State.COMPLETED, 0
        self.engine.tasks_updated.emit([task.id])
        self.assertEqual(status.text(), task.status_text)
        w._ui_timer.timeout.emit()
        self.assertEqual(self.counts()['completed'], 1)
        self.assertEqual(self.counts()['active'], 0)

    def test_hidden_metadata_and_tray_stats_continue(self):
        task = self.add('magnet', State.METADATA, kind='magnet', torrent_file='sample.torrent')
        self.engine.start_torrent_from_metadata = mock.Mock()
        self.engine.magnet_ready.emit(task.id)
        self.engine.start_torrent_from_metadata.assert_called_once_with(task, None, task.save_dir)
        self.window.tray.set_menu = mock.Mock()
        self.engine.global_stats.emit(dict(download_speed=25, upload_speed=0))
        self.window.tray.set_menu.assert_called_once()
        self.assertFalse(self.window._ui_timer.isActive())

    def test_minimised_timer_resumes_without_losing_sort_or_new_rows(self):
        w = self.window
        self.add('later', State.DOWNLOADING, eta=40)
        task = self.add('unknown', State.DOWNLOADING, eta=None)
        w.show()
        app.processEvents()
        w.view.sortByColumn(COL_ETA, Qt.AscendingOrder)
        self.assertEqual(w.proxy.index(0, 0).data(TASK_ID_ROLE), 'later')
        w.showMinimized()
        app.processEvents()
        self.assertFalse(w._ui_timer.isActive())
        task.eta = 0
        self.engine.tasks_updated.emit([task.id])
        self.add('next', State.QUEUED)
        w.showNormal()
        app.processEvents()
        self.assertTrue(w._ui_timer.isActive())
        self.assertEqual(self.counts()['all'], 3)
        self.assertEqual(w.proxy.index(0, 0).data(TASK_ID_ROLE), 'unknown')

    def test_enabled_graph_samples_once_per_tick_in_tray_without_status_work(self):
        w = self.window
        task = self.add('file', State.DOWNLOADING, down_speed=101)
        w.show()
        app.processEvents()
        w.details.set_task(task.id)
        w.show_graph(True)
        w.show_graph(True)
        history = w.graph._history[task.id]
        self.assertEqual(list(history.down)[-2:], [0, 101])
        self.assertEqual(w._ui_timer.interval(), 1000)
        timer_id = w._ui_timer.timerId()
        w.hide()
        self.assertTrue(w._ui_timer.isActive())
        task.down_speed, task.up_speed = 202, 33
        self.add('queued', State.QUEUED)
        with mock.patch.object(w, '_refresh_status') as status, mock.patch.object(w.details, 'refresh') as details:
            self.engine.tasks_updated.emit([task.id])
            self.engine.global_stats.emit(dict(download_speed=900, upload_speed=300))
            self.assertEqual(history.latest, (101, 0))
            self.assertEqual(w.graph._history[''].latest, (900, 300))
            w._ui_timer.timeout.emit()
            self.assertEqual(history.latest, (202, 33))
            status.assert_not_called()
            details.assert_not_called()
        self.assertEqual(self.counts()['all'], 1)
        w.show()
        self.assertEqual(self.counts()['all'], 2)
        self.assertEqual(w._ui_timer.timerId(), timer_id)
        self.assertEqual(list(history.down)[-3:], [0, 101, 202])

    def test_minimised_graph_keeps_sampling_until_turned_off(self):
        w = self.window
        task = self.add('file', State.DOWNLOADING, down_speed=7)
        w.show()
        app.processEvents()
        w.action_graph.setChecked(True)
        history = w.graph._history[task.id]
        w.showMinimized()
        app.processEvents()
        self.assertTrue(w._ui_timer.isActive())
        task.down_speed = 11
        with mock.patch.object(w, '_refresh_status') as status:
            w._ui_timer.timeout.emit()
            status.assert_not_called()
        w.showNormal()
        app.processEvents()
        self.assertEqual(list(history.down)[-3:], [0, 7, 11])
        w.show_graph(False)
        self.assertTrue(w._ui_timer.isActive())  # visible counts still refresh
        task.down_speed = 14
        w._ui_timer.timeout.emit()
        self.assertEqual(history.latest, (11, 0))
        w.showMinimized()
        app.processEvents()
        self.assertFalse(w._ui_timer.isActive())
        w.showNormal()
        app.processEvents()
        self.assertTrue(w._ui_timer.isActive())
        self.assertEqual(history.latest, (11, 0))

    def test_enabled_graph_starts_in_tray_and_stops_when_disabled_there(self):
        task = self.add('file', State.DOWNLOADING, down_speed=9)
        settings = Settings(download_dir=str(WORK), watch_clipboard=False, show_graph=True)
        w = main_window.MainWindow(self.engine, settings)
        self.addCleanup(w.deleteLater)
        self.assertFalse(w.isVisible())
        self.assertTrue(w._ui_timer.isActive())
        self.assertTrue(w.action_graph.isChecked())
        history = w.graph._history[task.id]
        self.assertEqual(list(history.down)[-2:], [0, 9])
        task.down_speed = 15
        w._ui_timer.timeout.emit()
        self.assertEqual(history.latest, (15, 0))
        w.show_graph(False)
        self.assertFalse(w._ui_timer.isActive())
        self.assertTrue(w._update_timer.isActive())
        self.assertTrue(self.engine.running)
        w.show_graph(True)
        self.assertTrue(w._ui_timer.isActive())
        self.assertEqual(list(history.down)[-4:], [0, 9, 15, 15])
        w.show_graph(False)


if __name__ == '__main__':
    unittest.main()
