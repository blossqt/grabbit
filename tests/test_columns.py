"""The transfer list's columns: they fit the list at any width, and the wanted widths survive being squeezed.
    <Grabbit's venv python> tests\\test_columns.py"""
import os
import sys
import unittest
from pathlib import Path

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))

from PySide6.QtCore import QPoint, Qt  # noqa: E402
from PySide6.QtGui import QMouseEvent, QStandardItemModel  # noqa: E402
from PySide6.QtCore import QEvent, QPointF  # noqa: E402
from PySide6.QtWidgets import QApplication, QHeaderView, QTreeView, QWidget  # noqa: E402

app = QApplication.instance() or QApplication([])

from grabbit.ui import suitesettings, suitetheme, theme  # noqa: E402
from grabbit.ui.columns import FittingHeader  # noqa: E402
from grabbit.ui.transfer_model import (COL_ADDED, COL_PATH, COL_PEERS, COL_RATIO, COL_SIZE, COL_UP,  # noqa: E402
                                       HEADERS)

theme.install(app)
LABELS = ['Name', 'Size', 'Progress', 'Status', 'Added', 'Save path']
WANTED = {0: 320, 1: 80, 2: 100, 3: 150, 4: 120, 5: 200}
LEAST = {0: 140, 1: 66, 3: 90}


def make(width=1200):
    model = QStandardItemModel(0, len(LABELS))
    model.setHorizontalHeaderLabels(LABELS)
    view = QTreeView()
    header = FittingHeader(view, 0, LEAST)
    view.setHeader(header)
    view.setModel(model)
    view.setSortingEnabled(True)
    header.setSectionHidden(5, True)
    view.sortByColumn(4, Qt.DescendingOrder)
    header.set_widths(WANTED)
    view.resize(width, 300)
    view.show()
    app.processEvents()
    return view, header, model


def total(header):
    return sum(header.sectionSize(c) for c in range(header.count()) if not header.isSectionHidden(c))


def click(header, section):
    point = QPointF(header.sectionViewportPosition(section) + 20, 8)
    for kind in (QEvent.MouseButtonPress, QEvent.MouseButtonRelease):
        event = QMouseEvent(kind, point, header.mapToGlobal(point), Qt.LeftButton,
                            Qt.LeftButton if kind == QEvent.MouseButtonPress else Qt.NoButton, Qt.NoModifier)
        app.sendEvent(header.viewport(), event)
    app.processEvents()


class Fit(unittest.TestCase):
    def setUp(self):
        self.view, self.header, self.model = make()
        self.addCleanup(self.view.close)

    def room(self):
        return self.view.viewport().width()

    def test_wide_the_name_takes_what_is_spare(self):
        self.view.resize(1600, 300)
        app.processEvents()
        self.assertEqual(total(self.header), self.room())
        self.assertEqual(self.header.sectionSize(1), 80)
        self.assertEqual(self.header.sectionSize(0), self.room() - 80 - 100 - 150 - 120)

    def test_narrower_every_column_gives_way_and_there_is_no_scrolling(self):
        least = sum(self.header._tight(c) for c in range(5))     # font widths differ from run to run here
        self.view.resize(least + 40, 300)
        app.processEvents()
        self.assertEqual(total(self.header), self.room())
        self.assertLess(self.header.sectionSize(0), 320)
        self.assertLess(self.header.sectionSize(3), 150)
        self.assertEqual(self.view.horizontalScrollBar().maximum(), 0)

    def test_past_the_least_it_scrolls_and_never_cuts_below_it(self):
        self.view.resize(250, 300)
        app.processEvents()
        self.assertEqual(self.header.sectionSize(0), self.header._tight(0))
        self.assertEqual(self.header.sectionSize(1), self.header._tight(1))
        self.assertGreater(self.view.horizontalScrollBar().maximum(), 0)

    def test_widening_again_brings_the_wanted_widths_back(self):
        self.view.resize(500, 300)
        app.processEvents()
        self.view.resize(1500, 300)
        app.processEvents()
        for column in (1, 2, 3, 4):
            self.assertEqual(self.header.sectionSize(column), WANTED[column])

    def test_a_saved_state_has_the_wanted_widths(self):
        self.view.resize(500, 300)
        app.processEvents()
        state = self.header.remembered()
        self.assertEqual(total(self.header), max(self.room(), total(self.header)))      # fitted again
        other, header, _ = make(1500)
        self.addCleanup(other.close)
        header.restore(state)
        self.assertEqual(header.sectionSize(3), 150)
        self.assertEqual(total(header), other.viewport().width())

    def test_a_saved_state_cant_turn_the_fit_off(self):
        self.header.setSectionResizeMode(0, self.header.ResizeMode.Interactive)
        self.header.setStretchLastSection(True)
        self.header.setSortIndicatorShown(True)
        state = self.header.saveState()
        self.header.restore(state)
        self.assertEqual(self.header.sectionResizeMode(0), self.header.ResizeMode.Fixed)
        self.assertFalse(self.header.stretchLastSection())
        self.assertFalse(self.header.isSortIndicatorShown())

    def test_showing_a_hidden_column_keeps_the_fit(self):
        self.header.setSectionHidden(5, False)
        app.processEvents()
        self.assertEqual(total(self.header), self.room())
        self.header.setSectionHidden(5, True)
        app.processEvents()
        self.assertEqual(total(self.header), self.room())

    def test_a_click_still_sorts_with_qts_arrow_off(self):
        self.assertEqual(self.header.sortIndicatorSection(), 4)
        click(self.header, 1)
        self.assertEqual(self.header.sortIndicatorSection(), 1)
        first = self.header.sortIndicatorOrder()
        click(self.header, 1)
        self.assertNotEqual(self.header.sortIndicatorOrder(), first)

    def test_a_dragged_column_keeps_its_width_and_the_rest_make_room(self):
        self.header._held = True
        self.header.resizeSection(3, 220)
        event = QMouseEvent(QEvent.MouseButtonRelease, QPointF(5, 5), self.header.mapToGlobal(QPoint(5, 5)),
                            Qt.LeftButton, Qt.NoButton, Qt.NoModifier)
        self.header.mouseReleaseEvent(event)
        self.assertEqual(self.header.sectionSize(3), 220)
        self.assertEqual(total(self.header), self.room())

    def test_the_sorted_column_has_room_for_its_arrow(self):
        tight_sorted = self.header._tight(4)
        click(self.header, 2)
        self.assertLess(self.header._tight(4), tight_sorted + 1)
        self.assertGreater(self.header._tight(2), self.header.fontMetrics().horizontalAdvance('Progress') + 12)


class Choices(unittest.TestCase):
    """Peers, Up and Ratio only while there is a torrent, unless the person chose otherwise."""

    def make(self):
        model = QStandardItemModel(0, len(HEADERS))
        model.setHorizontalHeaderLabels(HEADERS)
        view = QTreeView()
        header = FittingHeader(view, 0, LEAST)
        view.setHeader(header)
        view.setModel(model)
        header.setSectionHidden(COL_PATH, True)         # as the main window has it
        header.set_widths({column: 90 for column in range(len(HEADERS))})
        view.resize(1400, 300)
        view.show()
        app.processEvents()
        self.addCleanup(view.close)
        return header

    def shown(self, header):
        return [label for column, label in enumerate(HEADERS) if not header.isSectionHidden(column)]

    USUAL = ['Name', 'Size', 'Progress', 'Status', 'Down', 'ETA', 'Added']
    TORRENT = ['Name', 'Size', 'Progress', 'Status', 'Peers', 'Down', 'Up', 'ETA', 'Ratio', 'Added']

    def test_torrent_columns_come_and_go_with_torrents(self):
        header = self.make()
        self.assertEqual(self.shown(header), self.USUAL)
        header.set_torrents(True)
        self.assertEqual(self.shown(header), self.TORRENT)
        self.assertEqual(total(header), header.parentWidget().viewport().width())
        header.set_torrents(False)
        self.assertEqual(self.shown(header), self.USUAL)

    def test_a_choice_wins_and_is_remembered(self):
        header = self.make()
        header.choose(COL_UP, True)
        header.choose(COL_PEERS, False)
        header.choose(COL_SIZE, False)
        header.set_torrents(True)
        wanted = ['Name', 'Progress', 'Status', 'Down', 'Up', 'ETA', 'Ratio', 'Added']
        self.assertEqual(self.shown(header), wanted)
        state = header.remembered()
        self.assertEqual(self.shown(header), wanted, 'saving changes nothing shown')
        other = self.make()
        other.restore(state)
        other.set_torrents(True)
        self.assertEqual(self.shown(other), wanted)
        other.set_torrents(False)
        self.assertEqual(self.shown(other), ['Name', 'Progress', 'Status', 'Down', 'Up', 'ETA', 'Added'])

    def test_an_older_grabbit_reads_it_and_sees_its_usual_columns(self):
        header = self.make()
        state = header.remembered()
        self.assertEqual(self.shown(header), self.USUAL)
        old = QHeaderView(Qt.Horizontal)
        old.setModel(header.model())
        self.assertTrue(old.restoreState(state))
        self.assertEqual([c for c in range(old.count()) if old.isSectionHidden(c)], [COL_PATH])

    def test_an_older_state_counts_only_what_differs_from_the_old_way(self):
        old = self.make()
        for column in (COL_PEERS, COL_UP, COL_RATIO):       # an older Grabbit showed them
            old.setSectionHidden(column, False)
        old.setSectionHidden(COL_ADDED, True)
        old.setSectionHidden(COL_PATH, False)
        state = old.saveState()
        header = self.make()
        header.restore(state)
        self.assertEqual(header._chosen, {COL_ADDED: False, COL_PATH: True})
        self.assertEqual(self.shown(header), ['Name', 'Size', 'Progress', 'Status', 'Down', 'ETA', 'Save path'])
        header.set_torrents(True)
        self.assertIn('Ratio', self.shown(header))


class Figures(unittest.TestCase):
    """A column of figures is wide enough for them, unless the person chose it narrower."""

    VALUES = {COL_SIZE: ('1023.9 MiB',), COL_ADDED: ('Yesterday 23:59',)}

    def make(self, width=1400, widths=None):
        model = QStandardItemModel(0, len(HEADERS))
        model.setHorizontalHeaderLabels(HEADERS)
        view = QTreeView()
        header = FittingHeader(view, 0, {**LEAST, 0: 180}, self.VALUES)
        view.setHeader(header)
        view.setModel(model)
        header.setSectionHidden(COL_PATH, True)
        header.set_widths({0: 320, 2: 100, 3: 150, **(widths or {})})
        view.resize(width, 300)
        view.show()
        app.processEvents()
        self.addCleanup(view.close)
        return view, header

    def fits(self, header):
        for column in self.VALUES:
            self.assertGreaterEqual(header.sectionSize(column), header._need(column))

    def test_not_squeezed_below_them_and_the_name_keeps_room(self):
        view, header = self.make(400)
        self.fits(header)
        self.assertEqual(header.sectionSize(0), 180)
        self.assertGreater(header.length(), view.viewport().width(), 'sideways instead')

    def test_a_width_the_person_chose_stays(self):
        view, header = self.make()
        header.resizeSection(COL_SIZE, 66)          # as the handle double-clicked
        app.processEvents()
        self.assertEqual(header.sectionSize(COL_SIZE), 66)
        state = header.remembered()
        _, other = self.make()
        other.restore(state)
        self.assertEqual(other.sectionSize(COL_SIZE), 66)
        self.assertEqual(other.sectionSize(COL_ADDED), other._need(COL_ADDED))

    def test_the_old_usual_widths_are_not_taken_for_a_choice(self):
        _, old = self.make()
        old.resizeSection(COL_ADDED, 120)
        old.resizeSection(COL_SIZE, 70)             # this one the person's
        app.processEvents()
        _, header = self.make()
        header.restore(old.saveState())             # as saved before widths of choice were noted
        self.assertEqual(header.sectionSize(COL_SIZE), 70)
        self.assertEqual(header.sectionSize(COL_ADDED), header._need(COL_ADDED))


class EmptyPlace(unittest.TestCase):
    def make(self, height):
        room = QWidget()                # as the apps use it: a child, placed by its parent
        room.resize(500, 300)
        place = suitesettings.Empty('filter', 'Nothing matches', 'A line about it', room)
        place.setGeometry(0, 0, 500, height)
        room.show()
        app.processEvents()
        self.addCleanup(room.close)
        return place

    def bottoms_inside(self, place):
        for part in (place.chip, place.title, place.text):
            if part.isVisible():
                self.assertGreaterEqual(part.y(), 0)
                self.assertLessEqual(part.geometry().bottom(), place.height())

    def test_with_room_all_of_it_shows(self):
        place = self.make(300)
        self.assertTrue(place.chip.isVisible() and place.text.isVisible())

    def test_shorter_the_icon_goes_first_then_the_line(self):
        heights = {}
        for height in (120, 70, 28):
            place = self.make(height)
            heights[height] = (place.chip.isVisible(), place.text.isVisible(), place.title.isVisible())
            self.bottoms_inside(place)
        self.assertEqual(heights[70], (False, True, True))
        self.assertEqual(heights[28], (False, False, True))

    def test_nothing_overlaps_at_any_height(self):
        for height in range(24, 200, 6):
            place = self.make(height)
            shown = [p for p in (place.chip, place.title, place.text) if p.isVisible()]
            for upper, lower in zip(shown, shown[1:]):
                self.assertLessEqual(upper.geometry().bottom(), lower.y(), height)


class Timing(unittest.TestCase):
    def test_nothing_in_a_settings_window_takes_long(self):
        self.assertLessEqual(theme.GENTLE, 240)
        self.assertLessEqual(theme.STEADY, 180)
        self.assertLessEqual(theme.QUICK + suitetheme._STAGGER_GAP * suitetheme._STAGGER_MOST, 200)


class ProgressColumn(unittest.TestCase):
    def test_the_percentage_stays_in_its_own_column(self):
        """In a narrow window the Progress column's "100.0%" ran on into the Status column's words."""
        from PySide6.QtGui import QColor, QStandardItem
        from grabbit.ui.transfer_model import ProgressDelegate
        model = QStandardItemModel(0, 2)
        row = [QStandardItem(), QStandardItem()]
        row[0].setData(1.0, Qt.DisplayRole)
        model.appendRow(row)
        view = QTreeView()
        view.setModel(model)
        view.setItemDelegateForColumn(0, ProgressDelegate(view))
        view.setStyleSheet('QTreeView { background: white; }')
        view.resize(300, 120)
        view.show()
        for width in (44, 60, 120):
            view.setColumnWidth(0, width)
            app.processEvents()
            picture = view.viewport().grab().toImage()
            rect = view.visualRect(model.index(0, 1))           # the next column, empty
            inked = [(x, y) for x in range(rect.left(), rect.left() + 30) for y in range(rect.top(), rect.bottom())
                     if QColor(picture.pixel(x, y)).lightness() < 200]
            self.assertEqual(inked, [], f'nothing drawn past the column at {width} px')
        view.close()


if __name__ == '__main__':
    unittest.main()
