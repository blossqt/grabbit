"""The flower in the main window's corner: under everything, never in the way, dimmed under the list's rows.
And the list's percentage on a chosen row.
    <Grabbit's venv python> tests\\test_blossom.py"""
import os
import sys
import tempfile
import unittest
from pathlib import Path

WORK = Path(tempfile.mkdtemp(prefix='grabbit-blossom-'))
os.environ.update(QT_QPA_PLATFORM='offscreen', SUITE_MOTION='1')
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))

from PySide6.QtCore import QEvent, QEventLoop, QObject, QPoint, QRect, Qt, QTimer, Signal  # noqa: E402
from PySide6.QtGui import QColor, QImage, QPainter, QPalette, QRegion  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication, QStyle, QStyleOptionViewItem, QWidget  # noqa: E402

app = QApplication.instance() or QApplication([])

from grabbit import paths  # noqa: E402

paths.set_data_dir(str(WORK))

from grabbit.settings import Settings  # noqa: E402
from grabbit.tasks import State, Task, TaskStore  # noqa: E402
from grabbit.ui import main_window, suitebloom, suitetheme, theme  # noqa: E402
from grabbit.ui.transfer_model import COL_PROGRESS, TASK_ID_ROLE, ProgressDelegate  # noqa: E402

theme.install(app)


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

    def __init__(self, count):
        super().__init__()
        self.store = TaskStore()
        for n in range(count):
            self.store.add(Task(id=f't{n}', kind='http', name=f'file {n:02d}.zip', state=State.COMPLETED,
                                total=1000 + n, done=1000 + n, save_dir=str(WORK), added_at=1_700_000_000 + n,
                                source=f'https://example.com/{n}'))

    def limits(self):
        return (0, 0)

    def aria2_version(self):
        return '1.37.0'

    def __getattr__(self, name):
        if name.startswith('__'):
            raise AttributeError(name)
        return lambda *a, **k: None


def run(ms):
    loop = QEventLoop()
    QTimer.singleShot(ms, loop.quit)
    loop.exec()


class BlossomTest(unittest.TestCase):
    def setUp(self):
        self.used = True
        for owner, name, stand_in in ((suitebloom, 'on_battery', lambda: False),
                                      (suitebloom, 'in_front', lambda window: True),
                                      (suitetheme, 'motion_on', lambda: True),
                                      (main_window, 'SuiteTray', _Tray),
                                      (main_window.MainWindow, 'check_for_updates', lambda *a: None)):
            self.addCleanup(setattr, owner, name, getattr(owner, name))
            setattr(owner, name, stand_in)
        settings = Settings(download_dir=str(WORK), check_for_updates=False, watch_clipboard=False)
        self.window = main_window.MainWindow(_Engine(60), settings)
        self.window.isActiveWindow = lambda: self.used     # offscreen, that is up to the platform
        self.addCleanup(self.window.deleteLater)
        self.addCleanup(self.window.hide)
        self.window.resize(1180, 720)
        self.window.show()
        self.blossom = self.window.blossom
        run(150)

    def test_it_is_under_everything_and_takes_no_mouse(self):
        bed = self.blossom._bed
        self.assertIs([w for w in self.window.children() if isinstance(w, QWidget)][0], bed)
        self.assertTrue(bed.testAttribute(Qt.WA_TransparentForMouseEvents))
        self.assertEqual(bed.geometry(), self.blossom.rect())
        self.assertTrue(self.window.restoreState(self.window.saveState()))

    def test_it_sways_only_while_the_window_is_in_use(self):
        self.assertTrue(self.blossom.moving())
        self.used = False
        self.blossom._check()
        at = self.blossom.at
        run(300)
        self.assertEqual(self.blossom.at, at)

    def test_a_click_on_a_row_over_it_chooses_the_row(self):
        view = self.window.view
        place = self.blossom.rect()
        spot = next(QPoint(x, y) for y in range(place.top(), place.bottom(), 5)
                    for x in range(place.left(), min(place.right(), self.window.width()), 5)
                    if self.window.childAt(x, y) is view.viewport())
        local = view.viewport().mapFrom(self.window, spot)
        QTest.mouseClick(view.viewport(), Qt.LeftButton, Qt.NoModifier, local)
        self.assertEqual(view.selectionModel().selectedRows()[0].row(), view.indexAt(local).row())

    def test_it_neither_dims_nor_brightens_whole_while_a_column_is_dragged(self):
        """The words' share of it crossed the line and back as the column went, and all of it flickered."""
        from unittest import mock
        blossom, place = self.blossom, self.blossom.rect()
        all_over, none = (place,), ()
        left = lambda: blossom._shade(place).pixelColor(0, 0).alpha()
        blossom._words = none
        self.assertEqual(left(), 255)
        with mock.patch.object(suitebloom.QApplication, 'mouseButtons', return_value=Qt.LeftButton):
            blossom._words = all_over
            blossom._shade(place)
            self.assertFalse(blossom._much, 'as it was, while the button is down')
        with mock.patch.object(suitebloom, 'words_over', return_value=list(all_over)):
            blossom._find_words()                       # the same words, the button up
            blossom._shade(place)
        self.assertTrue(blossom._much, 'and then as the words have it')
        self.assertFalse(blossom._held)

    def check_words_cover_the_rows(self):
        """Every cell in sight that says something, where the flower is, is among the words."""
        view, place = self.window.view, self.blossom.rect()
        self.blossom._find_words()
        port = view.viewport()
        under = 0
        for row in range(view.model().rowCount()):
            for column in range(view.model().columnCount()):
                index = view.model().index(row, column)
                if view.isColumnHidden(column) or index.data() == '':
                    continue
                cell = view.visualRect(index) & port.rect()
                cell = cell.translated(port.mapTo(self.window, QPoint(0, 0))) & place
                if not cell.isEmpty():
                    under += 1
                    self.assertTrue(any(words.contains(cell) for words in self.blossom._words), (row, column, cell))
        self.assertGreater(under, 10)

    def test_it_dims_under_the_rows_however_they_are_shown(self):
        view = self.window.view
        self.check_words_cover_the_rows()
        view.verticalScrollBar().setValue(view.verticalScrollBar().maximum() // 2)
        run(50)
        self.check_words_cover_the_rows()
        view.sortByColumn(0, Qt.AscendingOrder)
        view.header().setSectionHidden(1, True)
        run(50)
        self.check_words_cover_the_rows()

    def rows(self, flower):
        """The list as it paints itself, with its rows kept (flower) or painted afresh."""
        view = self.window.view
        view.flower = flower
        image = QImage(view.viewport().size(), QImage.Format_ARGB32_Premultiplied)
        image.fill(Qt.transparent)
        # No ground, as on glass: Qt smooths words on a solid one otherwise.
        view.viewport().setAutoFillBackground(False)
        view.viewport().setAttribute(Qt.WA_NoSystemBackground)
        view.viewport().render(image, QPoint(0, 0), QRegion(), QWidget.DrawChildren)
        return image

    def assertAlike(self, a, b):
        apart = max(abs(x - y) for x, y in zip(bytes(a.constBits()), bytes(b.constBits())))
        self.assertLessEqual(apart, 6, 'no more than rounding')

    def test_kept_rows_look_as_painted_and_follow_what_changes(self):
        view, flower = self.window.view, self.blossom
        self.window.setAttribute(Qt.WA_TranslucentBackground)
        self.assertAlike(self.rows(flower), self.rows(None))
        self.rows(flower)
        self.assertTrue(view._kept)
        painted = []
        real = view.itemDelegateForColumn(COL_PROGRESS).paint
        view.itemDelegateForColumn(COL_PROGRESS).paint = lambda *args: (painted.append(1), real(*args))
        self.rows(flower)
        self.assertEqual(painted, [], 'nothing is painted twice')
        before = self.rows(flower)
        task = self.window.engine.store.get(view.model().index(2, 0).data(TASK_ID_ROLE))
        for change in (lambda: setattr(task, 'name', 'another name.zip'), lambda: setattr(task, 'state', State.ERROR),
                       lambda: view.setCurrentIndex(view.model().index(3, 0)), lambda: view.header().resizeSection(2, 130),
                       lambda: view.verticalScrollBar().setValue(3)):
            change()
            run(20)
            now = self.rows(flower)
            self.assertNotEqual(bytes(now.constBits()), bytes(before.constBits()))
            self.assertAlike(now, self.rows(None))
            before = now

    def test_kept_rows_keep_their_stripes(self):
        view = self.window.view
        self.window.setAttribute(Qt.WA_TranslucentBackground)
        palette = view.palette()
        palette.setColor(QPalette.AlternateBase, QColor(255, 0, 0, 80))
        view.setPalette(palette)
        for task in self.window.engine.store:
            task.name, task.added_at, task.total, task.done = 'the same.zip', 1_700_000_000, 1, 1
        self.assertAlike(self.rows(self.blossom), self.rows(None))
        self.window.model.remove_task(view.model().index(0, 0).data(TASK_ID_ROLE))
        self.assertAlike(self.rows(self.blossom), self.rows(None))

    def test_no_rows_are_kept_once_the_flower_rests(self):
        self.window.setAttribute(Qt.WA_TranslucentBackground)
        self.rows(self.blossom)
        self.assertTrue(self.window.view._kept)
        self.used = False
        self.blossom._check()
        self.rows(self.blossom)
        self.assertFalse(self.window.view._kept)
        self.used = True
        self.blossom._check()
        self.rows(self.blossom)
        self.window.hide()
        self.assertFalse(self.window.view._kept, 'nor in the tray')

    def test_percentage_on_a_chosen_row_is_in_that_rows_colour(self):
        inks = []
        real = theme.draw_line
        self.addCleanup(setattr, theme, 'draw_line', real)
        theme.draw_line = lambda painter, *args: inks.append(painter.pen().color().name())
        view = self.window.view
        index = view.model().index(0, COL_PROGRESS)
        image = QImage(120, 30, QImage.Format_ARGB32_Premultiplied)
        option = QStyleOptionViewItem()
        option.initFrom(view)
        option.rect = QRect(0, 0, 120, 30)
        for chosen, role in ((False, option.palette.windowText()), (True, option.palette.highlightedText())):
            option.state = QStyle.State_Enabled | (QStyle.State_Selected if chosen else QStyle.State_None)
            painter = QPainter(image)
            ProgressDelegate().paint(painter, option, index)
            painter.end()
            self.assertEqual(inks[-1], role.color().name())


def settings_page(test):
    """Settings, open in a main window as it is used."""
    for owner, name, stand_in in ((suitebloom, 'on_battery', lambda: False),
                                  (suitebloom, 'in_front', lambda window: True),
                                  (suitetheme, 'motion_on', lambda: True),
                                  (main_window, 'SuiteTray', _Tray),
                                  (main_window.MainWindow, 'check_for_updates', lambda *a: None)):
        test.addCleanup(setattr, owner, name, getattr(owner, name))
        setattr(owner, name, stand_in)
    settings = Settings(download_dir=str(WORK), check_for_updates=False, watch_clipboard=False)
    window = main_window.MainWindow(_Engine(0), settings)
    window.isActiveWindow = lambda: True
    test.addCleanup(window.deleteLater)
    test.addCleanup(window.hide)
    window.resize(1180, 720)
    window.show()
    window.open_settings()
    run(150)
    return window, window.settings_page


class SettingsTest(unittest.TestCase):
    def test_settings_has_the_flower_in_place_of_the_photo(self):
        window, page = settings_page(self)
        bed = window.blossom._bed
        self.assertIs([w for w in window.children() if isinstance(w, QWidget)][0], bed)
        self.assertEqual(bed.geometry(), window.blossom.rect())
        self.assertFalse(page.autoFillBackground(), 'the flower shows through')
        window.blossom._find_words()
        self.assertTrue(any(words.intersects(QRect(page.mapTo(window, QPoint(0, 0)), page.size()))
                            for words in window.blossom._words), 'dimmed under its words')
        self.assertEqual(list(Path(theme.__file__).parent.glob('*.jpg')), [])


class LabelTests(unittest.TestCase):
    def test_settings_does_not_repaint_itself_without_end(self):
        """The list of components can be selected, which had its page painting all the time."""
        window, page = settings_page(self)
        label = next(x for x in page.findChildren(suitetheme.Label)
                     if x.textInteractionFlags() & Qt.TextSelectableByMouse)
        page.pages.setCurrentIndex(page.pages.count() - 1)
        run(900)
        paints = []

        class Count(QObject):
            def eventFilter(self, _obj, event):
                if event.type() == QEvent.Paint:
                    paints.append(1)
                return False

        count = Count()
        label.installEventFilter(count)
        run(500)
        label.removeEventFilter(count)
        self.assertTrue(label.isVisible())
        self.assertLess(len(paints), 5)


if __name__ == '__main__':
    unittest.main(verbosity=2)
