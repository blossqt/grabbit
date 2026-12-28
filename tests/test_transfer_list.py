"""The transfer list's sorting and what each cell answers, and the once-a-second refresh, which rests while
nobody can see the window.
    <Grabbit's venv python> tests\\test_transfer_list.py"""
import os
import sys
import tempfile
import unittest
from datetime import date, datetime
from pathlib import Path
from unittest.mock import MagicMock, patch

WORK = Path(tempfile.mkdtemp(prefix='grabbit-list-'))
os.environ.update(QT_QPA_PLATFORM='offscreen', SUITE_MOTION='0')
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))

from PySide6.QtCore import QItemSelectionModel, QObject, QPoint, QRect, Qt, Signal  # noqa: E402
from PySide6.QtGui import QColor, QCursor, QImage, QRegion  # noqa: E402
from PySide6.QtWidgets import QAbstractItemView, QApplication, QWidget  # noqa: E402

app = QApplication.instance() or QApplication([])

from grabbit import paths  # noqa: E402

paths.set_data_dir(str(WORK))

from grabbit.settings import Settings  # noqa: E402
from grabbit.tasks import State, Task, TaskStore  # noqa: E402
from grabbit.ui import main_window, suitesettings, suitetheme, theme  # noqa: E402
from grabbit.ui import transfer_model as tm  # noqa: E402
from grabbit.ui import transfer_view  # noqa: E402

theme.install(app)
GIB = 1 << 30           # sizes past 32 bits sort as numbers too


def tasks():
    """Five, no two alike in any column."""
    def one(name, state, total, done, seeds, connections, down, up, eta, uploaded, added, folder, **more):
        task = Task(id=(name or 'none').lower(), kind='torrent', name=name, state=state, total=total, done=done,
                    uploaded=uploaded, added_at=added, save_dir=folder, source='https://example.com/x', **more)
        task.seeds, task.connections, task.down_speed, task.up_speed, task.eta = seeds, connections, down, up, eta
        return task

    return [one('Cherry', State.DOWNLOADING, 5 * GIB, GIB, 2, 9, 900, 5, 60, 15 * GIB, 1_700_000_003.5, 'C:\\b'),
            one('apple', State.PAUSED, 300, 270, 0, 0, 0, 0, None, 0, 1_700_000_003.0, 'c:\\A'),
            one('Banana', State.COMPLETED, 9 * GIB, 9 * GIB, 1, 40, 5 * GIB, 7, 0, 9 * GIB, 1_700_000_001, 'D:\\'),
            one('date', State.SEEDING, 1000, 500, 10, 10, 3, 6 * GIB, 7200.5, 100, 1_700_000_004, 'E:\\'),
            one(None, State.ERROR, 40, 0, 0, 3, 1, 1, 59.5, 80, 1_700_000_002, None, error='it broke')]


ORDER = {                                                                       # ascending
    tm.COL_NAME: ['none', 'apple', 'banana', 'cherry', 'date'],                 # capitals or not
    tm.COL_SIZE: ['none', 'apple', 'date', 'cherry', 'banana'],
    tm.COL_PROGRESS: ['none', 'cherry', 'date', 'apple', 'banana'],
    tm.COL_STATUS: ['banana', 'cherry', 'none', 'apple', 'date'],
    tm.COL_PEERS: ['apple', 'none', 'banana', 'cherry', 'date'],                # seeds first
    tm.COL_DOWN: ['apple', 'none', 'date', 'cherry', 'banana'],
    tm.COL_UP: ['apple', 'none', 'cherry', 'banana', 'date'],
    tm.COL_ETA: ['banana', 'none', 'cherry', 'date', 'apple'],                  # not known: the longest
    tm.COL_RATIO: ['apple', 'date', 'banana', 'none', 'cherry'],
    tm.COL_ADDED: ['banana', 'none', 'apple', 'cherry', 'date'],
    tm.COL_PATH: ['none', 'apple', 'cherry', 'banana', 'date'],
}


class _Tray(QObject):
    clicked = Signal(str)

    def __init__(self, *args):
        super().__init__()

    def __getattr__(self, name):
        if name.startswith('__'):
            raise AttributeError(name)
        return lambda *a, **k: None


class _Engine(QObject):
    task_added = Signal(str)
    task_removed = Signal(str)
    tasks_updated = Signal(list)
    task_finished = Signal(str)
    magnet_ready = Signal(str)
    global_stats = Signal(dict)
    engine_message = Signal(str, str)
    running = True
    _media_jobs, _clearing, _deleting = {}, [], set()         # what closing the window looks at

    def __init__(self):
        super().__init__()
        self.store = TaskStore()
        for task in tasks():
            self.store.add(task)

    def limits(self):
        return (0, 0)

    def aria2_version(self):
        return '1.37.0'

    def __getattr__(self, name):
        if name.startswith('__'):
            raise AttributeError(name)
        return lambda *a, **k: None


def ids(model):
    return [model.index(row, 0).data(tm.TASK_ID_ROLE) for row in range(model.rowCount())]


class ModelTest(unittest.TestCase):
    def setUp(self):
        self.engine = _Engine()
        self.model = tm.TransferModel(self.engine)
        self.proxy = tm.TransferFilter()
        self.proxy.setSourceModel(self.model)

    def test_every_column_sorts_both_ways(self):
        self.assertEqual(sorted(ORDER), list(range(self.model.columnCount())))
        for column, wanted in ORDER.items():
            for way, order in ((Qt.AscendingOrder, wanted), (Qt.DescendingOrder, wanted[::-1])):
                with self.subTest(tm.HEADERS[column], way=way.name):
                    self.proxy.sort(column, way)
                    self.assertEqual(ids(self.proxy), order)

    def test_a_columns_values_are_all_one_type(self):
        """Qt compares two as the first one's type: a small int before 6 GiB made 32 bits of it on Windows."""
        for column in ORDER:
            kinds = {type(self.model.index(row, column).data(tm.SORT_ROLE)) for row in range(self.model.rowCount())}
            with self.subTest(tm.HEADERS[column]):
                self.assertEqual(len(kinds), 1)
                self.assertNotIn(int, kinds)

    def test_a_row_moves_when_what_it_is_sorted_by_changes(self):
        task = self.engine.store.get('apple')
        for way in (Qt.AscendingOrder, Qt.DescendingOrder):
            task.down_speed = 0
            self.model.update_tasks(['apple'])
            self.proxy.sort(tm.COL_DOWN, way)
            for speed, among in ((2, ['none', 'apple', 'date', 'cherry', 'banana']),
                                 (6 * GIB, ['none', 'date', 'cherry', 'banana', 'apple'])):
                task.down_speed = speed
                self.model.update_tasks(['apple'])
                self.assertEqual(ids(self.proxy), among if way == Qt.AscendingOrder else among[::-1])

    def test_equal_rows_keep_the_order_they_came_in(self):
        for task in self.engine.store:
            task.name, task.added_at = 'the same', 1_700_000_000
        for column in (tm.COL_NAME, tm.COL_ADDED):
            for way in (Qt.AscendingOrder, Qt.DescendingOrder):
                self.proxy.sort(column, way)
                self.assertEqual(ids(self.proxy), ids(self.model))

    def test_each_role_answers_and_the_rest_are_left_to_qt(self):
        """Asked with the role as a number too, as the list itself does."""
        right = int(Qt.AlignRight | Qt.AlignVCenter)
        words = (tm.COL_NAME, tm.COL_STATUS, tm.COL_PATH)
        for row, task in enumerate(self.engine.store):
            for column in range(self.model.columnCount()):
                index = self.model.index(row, column)
                told = {role: self.model.data(index, role) for role in range(int(Qt.UserRole) + 11)}
                self.assertEqual(told.pop(int(Qt.DisplayRole)), self.model.words(task, column))
                self.assertEqual(told.pop(int(tm.SORT_ROLE)), self.model.sort_value(task, column))
                self.assertEqual(told.pop(int(tm.TASK_ID_ROLE)), task.id)
                self.assertEqual(told.pop(int(Qt.TextAlignmentRole)), None if column in words else right)
                self.assertIn(task.name or task.source, told.pop(int(Qt.ToolTipRole)))
                icon = told.pop(int(Qt.DecorationRole))
                self.assertEqual(icon is not None and not icon.isNull(), column == tm.COL_NAME)
                self.assertEqual(set(told.values()), {None})
                for role in (Qt.DisplayRole, Qt.TextAlignmentRole, Qt.ToolTipRole):
                    self.assertEqual(self.model.data(index, role), self.model.data(index, int(role)))
        broken = self.model.index(self.model.row_of('none'), 0)
        self.assertEqual(broken.data(Qt.ToolTipRole), 'https://example.com/x\nError: it broke')

    def test_no_row_no_answer(self):
        index = self.model.index(0, 0)
        for role in (Qt.DisplayRole, Qt.DecorationRole, tm.SORT_ROLE, tm.TASK_ID_ROLE):
            self.assertIsNone(self.model.data(self.model.index(-1, -1), role))
        self.assertEqual(self.model.sort_value(self.engine.store.get('apple'), 99), '')
        self.engine.store.remove(index.data(tm.TASK_ID_ROLE))       # gone, and the list not told yet
        self.assertIsNone(self.model.data(index, tm.SORT_ROLE))


def bits(image) -> bytes:
    """(Of an image passed in, which so lives while its bytes are read.)"""
    return bytes(image.constBits())


class RowTest(unittest.TestCase):
    """TransferView draws its rows itself, and keeps them as pictures while the flower moves."""

    def setUp(self):
        self.engine = _Engine()
        self.engine.store.get('date').name = 'two\nlines'
        self.model = tm.TransferModel(self.engine)
        self.proxy = tm.TransferFilter()
        self.proxy.setSourceModel(self.model)
        self.view = view = transfer_view.TransferView(self.engine.store)
        view.setModel(self.proxy)
        view.setRootIsDecorated(False)
        view.setUniformRowHeights(True)
        view.setAlternatingRowColors(True)
        view.setSelectionBehavior(QAbstractItemView.SelectRows)
        view.setSelectionMode(QAbstractItemView.ExtendedSelection)
        view.setItemDelegateForColumn(tm.COL_PROGRESS, tm.ProgressDelegate(view))
        view.header().setSectionsMovable(True)
        view.setAttribute(Qt.WA_TranslucentBackground)
        # No ground, as on glass: Qt smooths words on a solid one otherwise.
        view.viewport().setAutoFillBackground(False)
        view.viewport().setAttribute(Qt.WA_NoSystemBackground)
        view.resize(1100, 300)
        view.show()
        app.processEvents()
        self.addCleanup(view.deleteLater)

    def picture(self, kept, region=None):
        """The list as painted, its rows kept (as under a moving flower) or painted afresh."""
        view = self.view
        flower = MagicMock()
        flower.moving.return_value = True
        view.flower = flower if kept else None
        image = QImage(view.viewport().size(), QImage.Format_ARGB32_Premultiplied)
        image.fill(0)
        view.viewport().render(image, sourceRegion=region or QRegion(view.viewport().rect()))
        return image

    def test_kept_rows_are_painted_as_ever(self):
        view, header = self.view, self.view.header()
        squares = QRegion(600, 0, 40, 9) + QRegion(300, 40, 9, 40) + QRegion(20, 80, 30, 30)

        def hide():
            header.setSectionHidden(tm.COL_PATH, True)

        def move():
            header.moveSection(0, 3)
            header.moveSection(9, 0)

        def choose():
            view.setFocus()
            view.setCurrentIndex(self.proxy.index(1, 4))
            view.selectionModel().select(self.proxy.index(3, 0),
                                         QItemSelectionModel.Select | QItemSelectionModel.Rows)

        def leave():                                # the current row, no longer chosen
            view.selectionModel().clearSelection()

        def point():                                # the pointer on a row
            view.viewport().setAttribute(Qt.WA_UnderMouse)
            QCursor.setPos(view.viewport().mapToGlobal(view.visualRect(self.proxy.index(2, 0)).center()))

        for change in (lambda: None, hide, move, choose, leave, point):
            change()
            app.processEvents()
            for region in (None, squares):
                with self.subTest(change.__name__, whole=region is None):
                    wanted = self.picture(False, region)
                    self.picture(True, region)
                    self.assertTrue(view._kept)
                    self.assertEqual(bits(self.picture(True, region)), bits(wanted))

    def test_rows_are_roomy_with_no_stripes(self):
        view = self.view
        self.assertEqual(view.rowHeight(self.proxy.index(0, 0)), tm.row_height(view.fontMetrics()))
        self.assertGreater(tm.row_height(view.fontMetrics()), 2 * view.fontMetrics().height())
        self.assertFalse(view.alternatingRowColors())

    def test_the_chosen_row_is_one_rounded_pink_shape(self):
        view = self.view
        view.selectionModel().select(self.proxy.index(1, 0), QItemSelectionModel.Select | QItemSelectionModel.Rows)
        image = self.picture(False)
        row = view.visualRect(self.proxy.index(1, 0))
        pink = QColor(suitetheme.colors().selected).rgb()
        for x in (20, 400, 700):
            self.assertEqual(image.pixelColor(x, row.top() + 4).rgb(), pink)
        self.assertNotEqual(image.pixelColor(4, row.top() + 2).rgb(), pink, 'the corner is rounded')
        other = view.visualRect(self.proxy.index(2, 0))
        self.assertNotEqual(image.pixelColor(400, other.top() + 4).rgb(), pink)

    def test_dates_are_painted_again_after_midnight(self):
        view = self.view
        self.picture(False)
        view.new_day()                              # the same day: nothing to do
        view._day = date(2000, 1, 1)
        with patch.object(view.viewport(), 'update') as update:
            view.new_day()
            update.assert_called_once_with()
            update.reset_mock()
            self.picture(False, QRegion(0, 0, 9, 9))
            update.assert_called_once_with()        # a small square found it out: all of it, then

    def test_a_repaint_beside_the_columns_keeps_no_empty_rows(self):
        """With the header's edge held, narrowed, the flower moves in the room it leaves."""
        view = self.view
        view.header().setStretchLastSection(False)
        for column in range(view.header().count()):
            view.setColumnWidth(column, 60)
        beside = QRect(view.header().length() + 20, 0, 200, 200)
        self.assertLess(beside.right(), view.viewport().width())
        wanted = bits(self.picture(True))
        view._kept.clear()
        self.picture(True, QRegion(beside))
        self.assertFalse(view._kept)
        self.assertEqual(bits(self.picture(True)), wanted)
        self.assertTrue(view._kept)


class DateTest(unittest.TestCase):
    def test_added_is_said_in_plain_words(self):
        today = date(2026, 3, 1)
        at = lambda *when: datetime(*when).timestamp()
        self.assertEqual(tm.plain_date(at(2026, 3, 1, 14, 2), today), 'Today 14:02')
        self.assertEqual(tm.plain_date(at(2026, 2, 28, 9, 10), today), 'Yesterday 09:10')
        self.assertEqual(tm.plain_date(at(2026, 2, 27, 23, 59), today), '27 Feb 2026')
        self.assertEqual(tm.plain_date(at(2023, 11, 14, 8, 0), today), '14 Nov 2023')
        self.assertEqual(tm.plain_date(None), '')
        self.assertEqual(tm.full_date(at(2023, 11, 14, 8, 5)), 'Tuesday 14 November 2023, 08:05')

    def test_the_tooltip_has_the_full_date(self):
        model = tm.TransferModel(_Engine())
        added = model.index(0, tm.COL_ADDED)
        self.assertIn(f'Added {tm.full_date(1_700_000_003.5)}', added.data(Qt.ToolTipRole))
        self.assertNotIn('Added', model.index(0, 0).data(Qt.ToolTipRole))


class RefreshTest(unittest.TestCase):
    def setUp(self):
        for owner, name, stand_in in ((main_window, 'SuiteTray', _Tray),
                                      (main_window.MainWindow, 'check_for_updates', lambda *a: None)):
            self.addCleanup(setattr, owner, name, getattr(owner, name))
            setattr(owner, name, stand_in)
        settings = Settings(download_dir=str(WORK), check_for_updates=False, watch_clipboard=False, show_graph=False)
        self.engine = _Engine()
        self.window = main_window.MainWindow(self.engine, settings)
        self.addCleanup(self.window.deleteLater)
        self.addCleanup(self.window.hide)
        self.timer = self.window._ui_timer

    def second(self):
        """What a second passing does: nothing, once the timer has stopped."""
        if self.timer.isActive():
            self.timer.timeout.emit()

    def shown(self) -> dict:
        """The sidebar's counts, by filter."""
        bar = self.window.sidebar
        items = [bar.item(row) for row in range(bar.count())]
        return {data[1]: item.data(suitesettings.COUNT) for item in items
                if (data := item.data(Qt.UserRole)) and data[0] == 'status'}

    def add(self, name):
        self.engine.store.add(Task(id=name, name=name, state=State.PAUSED))
        self.engine.task_added.emit(name)

    def choose(self, task_id):
        view = self.window.view
        view.setCurrentIndex(next(view.model().index(row, 0) for row in range(view.model().rowCount())
                                  if view.model().index(row, 0).data(tm.TASK_ID_ROLE) == task_id))

    def test_it_runs_only_while_the_window_is_on_screen(self):
        window, timer = self.window, self.timer
        self.assertFalse(timer.isActive(), 'started with Hanami: in the tray')
        for hide, show in ((window.hide, window.show), (window.close, window._restore_window),
                           (window.showMinimized, window.showNormal), (window.showMinimized, window._restore_window),
                           (window.hide, window.showMaximized)):
            window.show()
            self.assertTrue(timer.isActive())
            hide()
            self.assertFalse(timer.isActive(), hide.__name__)
            show()
            self.assertTrue(timer.isActive(), show.__name__)
        window.showMinimized()
        window.hide()
        self.assertFalse(timer.isActive())
        window._restore_window()
        self.assertTrue(timer.isActive())
        self.assertTrue(window._update_timer.isActive())

    def test_what_it_shows_is_right_the_moment_it_is_shown(self):
        window = self.window
        window.show()
        self.assertEqual(self.shown(), {'all': 5, 'downloading': 1, 'seeding': 1, 'completed': 1, 'paused': 1,
                                        'active': 4, 'inactive': 1, 'error': 1})
        self.assertEqual(window.count_label.text().strip(), '5 downloads, 2 active')
        self.assertEqual(window.engine_label.text(), '', 'nothing to say while the engine runs')
        self.choose('apple')
        task = self.engine.store.get('apple')
        for number, (hide, show) in enumerate(((window.hide, window._restore_window),
                                               (window.showMinimized, window.showNormal))):
            hide()
            self.add(f'new {number}')
            task.name = f'renamed {number}'
            task.down_speed = 10 + number
            self.engine.tasks_updated.emit(['apple'])
            show()
            self.assertEqual(self.shown()['all'], 6 + number)
            self.assertEqual(self.shown()['active'], 5)
            self.assertEqual(window.count_label.text().strip(), f'{6 + number} downloads, 2 active')
            self.assertEqual(window.details._fields['Name'].text(), f'renamed {number}')
            self.assertEqual(window.details._fields['Speed'].text(), f'{10 + number} B/s')
        self.engine.running = False
        self.second()
        self.assertEqual(window.engine_label.text().strip(), 'engine stopped')

    def test_details_follow_the_download_only_while_they_can_be_seen(self):
        window = self.window
        window.show()
        self.choose('apple')
        asked = []
        real = window.details.refresh
        window.details.refresh = lambda *a, **k: (asked.append(1), real(*a, **k))
        window.show_graph(True)                     # which has the timer go on, out of sight
        for hide in (window.showMinimized, window.hide):
            window.showNormal()
            del asked[:]
            self.engine.tasks_updated.emit(['apple'])
            self.assertEqual(len(asked), 1)
            self.engine.tasks_updated.emit(['date'])
            self.assertEqual(len(asked), 1)
            hide()
            del asked[:]
            self.engine.tasks_updated.emit(['apple'])
            self.second()
            self.assertEqual(asked, [], hide.__name__)

    def test_the_speed_graph_has_no_gap_from_being_out_of_sight(self):
        """Its line is one sample a second, so any left out would be shown as if they had not passed."""
        window, task = self.window, self.engine.store.get('apple')
        window.show()
        window.show_graph(True)
        self.assertEqual(window.graph_item.checkState(), Qt.Checked)
        for speed in (1, 2, 3, 4):
            if speed == 2:
                window.showMinimized()
            if speed == 4:
                window.showNormal()
            task.down_speed = speed
            self.second()
        window.hide()                               # nor from being in the tray
        task.down_speed = 5
        self.second()
        window.show()
        self.assertEqual(list(window.graph._history['apple'].down)[-5:], [1, 2, 3, 4, 5])
        for hide in (window.showMinimized, window.hide):
            window.showNormal()
            window.show_graph(False)
            hide()
            self.assertFalse(self.timer.isActive(), 'nothing to keep up')


if __name__ == '__main__':
    unittest.main(verbosity=2)
