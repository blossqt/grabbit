"""The transfer list's sorting.
    <Grabbit's venv python> tests\\test_transfer_list.py"""
import os
import sys
import tempfile
import unittest
from pathlib import Path

WORK = Path(tempfile.mkdtemp(prefix='grabbit-list-'))
os.environ.update(QT_QPA_PLATFORM='offscreen', SUITE_MOTION='0')
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))

from PySide6.QtCore import QObject, Qt, Signal  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

app = QApplication.instance() or QApplication([])

from grabbit import paths  # noqa: E402

paths.set_data_dir(str(WORK))

from grabbit.tasks import State, Task, TaskStore  # noqa: E402
from grabbit.ui import transfer_model as tm  # noqa: E402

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


class _Engine(QObject):
    task_added = Signal(str)
    task_removed = Signal(str)
    tasks_updated = Signal(list)
    task_finished = Signal(str)
    magnet_ready = Signal(str)
    global_stats = Signal(dict)
    engine_message = Signal(str, str)
    running = True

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


if __name__ == '__main__':
    unittest.main()
