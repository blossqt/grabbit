"""The list of transfers. The flower behind it (suitebloom.py) moves ten times a second, and all that lies
over it has to be painted again each time: the rows were four fifths of what that cost. So while it moves,
a row's words and icons are painted once and kept, as long as they say and look the same.

The rows are drawn here, not by QTreeView: a rounded highlight across the chosen row (and a faint one
under the pointer), no stripes, and one line for the letters of every cell to stand on."""

from __future__ import annotations

from collections import OrderedDict
from datetime import date
from math import ceil, floor

from PySide6.QtCore import QPointF, QRect, QRectF, Qt
from PySide6.QtGui import QColor, QCursor, QFont, QFontMetricsF, QPainter, QPalette, QPen, QPixmap
from PySide6.QtWidgets import QStyle, QStyleOptionViewItem, QTreeView

from . import suitetheme, theme
from .suitetheme import draw_text
from .transfer_model import COL_NAME, COL_PATH, COL_PROGRESS, COL_STATUS, RowDelegate, task_icon

_MOST = 80                  # rows kept: a tall window's, in the two or three widths the flower asks for
_PAD = 6                    # beside a cell's words, as the header's sections have it
_EDGE = 10                  # and at the two ends of a row, inside its highlight
_ICON = 18
_GAP = 8                    # between the icon and the name
_ROUND = 9                  # the highlight's corners, as in Keytap's list
_LEFT = int(Qt.AlignLeft | Qt.AlignVCenter)
_MOVES = (Qt.Key_Up, Qt.Key_Down, Qt.Key_Home, Qt.Key_End, Qt.Key_PageUp, Qt.Key_PageDown, Qt.Key_Space)
_RIGHT = int(Qt.AlignRight | Qt.AlignVCenter)


def _hover() -> QColor:
    """A row under the pointer: grey, as the pink means chosen (Keytap's colours)."""
    dark = theme.is_dark()
    if theme.glass_on():
        return QColor(255, 255, 255, 24) if dark else QColor(0, 0, 0, 14)
    return QColor('#2c2d35' if dark else '#f1f2f6')


class TransferView(QTreeView):
    def __init__(self, store, parent=None):       # store: the tasks, which the model's rows are
        super().__init__(parent)
        self.flower = None                      # the Blossom behind it
        self._kept: OrderedDict = OrderedDict()
        self._look = None                       # what all rows' looks hang on; None: paint them as ever
        self._columns, self._span = [], (0, 0)
        self._near = None                       # what is being painted
        self._cells: list = []                  # each column's number, place, width and whether it ends the row
        self._under = -1                        # the row the pointer is on
        self._day = None                        # the day the dates were last written for
        self._keys = -1                         # the row the keys are on, while the list has them
        self._by_keys = False                   # the keys were what last moved through the list
        self._chosen = self._source = None      # the selection and the filter, while painting
        self._font = None                       # the cells' font, and the view's it was made from
        self.setItemDelegate(RowDelegate(self))

    def setAlternatingRowColors(self, on: bool) -> None:
        super().setAlternatingRowColors(False)          # no stripes, under the rows or below them

    def new_day(self) -> None:
        """Paint the dates again if midnight has passed. For a timer that runs anyway: any paint of the
        list sees to it too."""
        if self._day not in (None, date.today()):
            self.viewport().update()

    def currentChanged(self, current, previous) -> None:
        super().currentChanged(current, previous)
        self.viewport().update()                        # its outline goes round the whole row

    def keyPressEvent(self, event) -> None:
        if event.key() in _MOVES:
            self._by_keys = True
        super().keyPressEvent(event)

    def mousePressEvent(self, event) -> None:
        self._by_keys = False
        super().mousePressEvent(event)

    def focusInEvent(self, event) -> None:
        # Qt makes the first row the current one here: an outline on it only for someone using the keys.
        if event.reason() in (Qt.TabFocusReason, Qt.BacktabFocusReason):
            self._by_keys = True
        super().focusInEvent(event)
        self.viewport().update()

    def scrollContentsBy(self, dx: int, dy: int) -> None:
        super().scrollContentsBy(dx, dy)
        if self.viewport().underMouse():                # another row is under the pointer now
            self.viewport().update()

    def hideEvent(self, event) -> None:
        self._kept.clear()
        super().hideEvent(event)

    def paintEvent(self, event) -> None:
        today = date.today()
        if today != self._day:
            # "Today" is "Yesterday" now: all of it, not only the squares the flower moved in.
            if self._day is not None and not event.rect().contains(self.viewport().rect()):
                self.viewport().update()
            self._day = today
        self._look = None
        self._near = event.region()
        self._cells = self._all_cells(event.rect())
        # On a window that isn't glass, words are smoothed otherwise than on a kept picture.
        if self.flower is not None and self.flower.moving() \
                and self.window().testAttribute(Qt.WA_TranslucentBackground):
            self._look = self._looks(event.rect())
        elif self._kept and not (self.flower and self.flower.moving()):
            self._kept.clear()
        port = self.viewport()
        self._under = self.indexAt(port.mapFromGlobal(QCursor.pos())).row() if port.underMouse() else -1
        self._keys = self.currentIndex().row() if self.hasFocus() and self._by_keys else -1
        self._chosen, self._source = self.selectionModel(), self.model()     # asked once, not of every row
        super().paintEvent(event)
        self._look = self._near = None

    def _looks(self, rect: QRect) -> tuple | None:
        """What the columns in that part look like, and where they are."""
        header = self.header()
        first, last = header.visualIndexAt(rect.left()), header.visualIndexAt(rect.right())
        if first < 0:           # only the room beside the columns, which a header being dragged leaves
            self._columns = []
            return None
        if last < 0:
            last = header.count() - 1
        columns = [header.logicalIndex(at) for at in range(max(0, first), last + 1)]
        columns = [column for column in columns if not header.isSectionHidden(column)]
        places = tuple((column, header.sectionViewportPosition(column), header.sectionSize(column)) for column in columns)
        self._columns = columns
        self._span = (places[0][1], places[-1][1] + places[-1][2]) if places else (0, 0)
        return (places, theme.is_dark(), self.palette().cacheKey(), self.font().key(), self.devicePixelRatioF(),
                self.isActiveWindow(), hash(self.window().styleSheet()))

    def _all_cells(self, rect: QRect) -> list:
        """The columns in that part, as they are shown from left to right: which, where, how wide, and
        whether each is the first or the last."""
        header = self.header()
        shown = [column for column in map(header.logicalIndex, range(header.count()))
                 if not header.isSectionHidden(column)]
        cells = []
        for at, column in enumerate(shown):
            left, width = header.sectionViewportPosition(column), header.sectionSize(column)
            if left > rect.right() + 1 or left + width < rect.left() - 1:
                continue
            cells.append((column, left, width, at == 0, at == len(shown) - 1))
        return cells

    def _cell_font(self) -> QFont:
        """The suite's, whose figures are all one width, at the list's size."""
        own = self.font()
        if self._font is None or self._font[0] != own.key():
            size = own.pointSizeF()
            self._font = own.key(), theme.font(size if size > 0 else 9)
        return self._font[1]

    def _draw_cells(self, painter, option, index, task, chosen: bool = False, keep: bool = False) -> None:
        """The words, icon and ring of a row, but only of the cells within what is painted: the flower
        moves in small squares. keep: for a kept picture, all the cells it holds."""
        near, words = self._near, self.model().sourceModel().words
        top, height = option.rect.top(), option.rect.height()
        font = self._cell_font()
        metrics = QFontMetricsF(font)
        color = option.palette.color(QPalette.HighlightedText if chosen else QPalette.Text)
        painter.save()
        painter.setFont(font)
        for column, left, width, first, last in self._cells:
            # (a pixel more each way: at 125% cells share the one their edge falls in)
            if column not in self._columns if keep else \
                    not near.intersects(QRect(left - 1, top - 1, width + 2, height + 2)):
                continue
            says = words(task, column)
            if column == COL_PROGRESS:
                cell = QStyleOptionViewItem(option)
                cell.rect, cell.font = QRect(left, top, width, height), font
                cell.state = option.state | QStyle.State_Selected if chosen else option.state & ~QStyle.State_Selected
                self.itemDelegateForColumn(column).draw(painter, cell, says, task.state)
                continue
            start, end = left + (_EDGE if first else _PAD), left + width - (_EDGE if last else _PAD)
            if column == COL_NAME:
                spot = QRect(start, top + (height - _ICON) // 2, _ICON, _ICON)
                if spot.right() < left + width:
                    task_icon(task, theme.ON_ACCENT if chosen else None).paint(painter, spot)
                start += _ICON + _GAP
            if not says or end <= start:
                continue
            text = says.replace('\n', ' ')
            if metrics.horizontalAdvance(text) > end - start:
                text = metrics.elidedText(text, Qt.ElideRight, end - start)
            # Placed by a capital's height whatever the words, so that a row's letters stand on one line.
            box, flags = theme.line_rect(metrics, QRectF(start, top, end - start, height),
                                         _LEFT if column in (COL_NAME, COL_STATUS, COL_PATH) else _RIGHT, 'H')
            painter.setPen(color)
            draw_text(painter, box, flags, text)
        painter.restore()

    def _draw_ground(self, painter, rect: QRect, row: int, picked: bool, current: bool) -> None:
        """The highlight of the chosen row, or of the one under the pointer, and the outline of the
        one the keys are on."""
        outline = current and not picked
        if not (picked or outline or row == self._under):
            return
        header = self.header()
        place = QRectF(-header.offset(), rect.top(), header.length(), rect.height()).adjusted(3, 2, -3, -2)
        painter.save()
        painter.setRenderHint(QPainter.Antialiasing)
        if picked or row == self._under:
            painter.setPen(Qt.NoPen)
            painter.setBrush(suitetheme.colors().selected if picked else _hover())
            painter.drawRoundedRect(place, _ROUND, _ROUND)
        if outline:
            painter.setPen(QPen(QColor(theme.ink()), 1))
            painter.setBrush(Qt.NoBrush)
            painter.drawRoundedRect(place.adjusted(0.5, 0.5, -0.5, -0.5), _ROUND, _ROUND)
        painter.restore()

    def drawRow(self, painter, option, index) -> None:
        if self._near is not None and not self._near.intersects(option.rect.adjusted(-1, -1, 1, 1)):
            return
        row = index.row()
        if self._near is None:
            return
        proxy = self._source                    # the task by its row: cheaper than asking for its id
        task = proxy.sourceModel().task_at(proxy.mapToSource(index).row())
        if task is None:
            return
        picked = self._chosen.isRowSelected(row, index.parent())
        # A chosen row's highlight is solid, and is kept with its words: words kept without it would round a
        # shade otherwise over it. The pointer's is see-through, so that row is painted afresh.
        afresh = self._look is None or not self._columns or row == self._under and not picked
        if afresh or not picked:
            self._draw_ground(painter, option.rect, row, picked, row == self._keys)
        if afresh:
            self._draw_cells(painter, option, index, task, picked)
            return
        says = proxy.sourceModel().words
        key = (self._look, option.rect.height(), picked, task.state, task.kind,
               str((task.media or {}).get('quality', '')), tuple(says(task, column) for column in self._columns))
        left, right = self._span
        # Kept in whole pixels of the screen: at 125% a row's edges fall between them, here and there differently.
        ratio, on = self.devicePixelRatioF(), painter.deviceTransform()
        x, y = left * ratio + on.dx(), option.rect.top() * ratio + on.dy()
        key += (round(x % 1, 3), round(y % 1, 3))
        picture = self._kept.get(key)
        if picture is None:
            picture = QPixmap(ceil((right - left) * ratio) + 1, ceil(option.rect.height() * ratio) + 1)
            picture.setDevicePixelRatio(ratio)
            picture.fill(Qt.transparent)
            inner = QPainter(picture)
            inner.translate((on.dx() - floor(x)) / ratio, (on.dy() - floor(y)) / ratio)
            if picked:
                self._draw_ground(inner, option.rect, row, True, False)
            self._draw_cells(inner, option, index, task, picked, keep=True)
            inner.end()
            self._kept[key] = picture
            if len(self._kept) > _MOST:
                self._kept.popitem(last=False)
        else:
            self._kept.move_to_end(key)
        painter.drawPixmap(QPointF((floor(x) - on.dx()) / ratio, (floor(y) - on.dy()) / ratio), picture)
