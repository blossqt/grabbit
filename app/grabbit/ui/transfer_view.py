"""The list of transfers. The flower behind it (suitebloom.py) moves ten times a second, and all that lies
over it has to be painted again each time: the rows were four fifths of what that cost. So while it moves,
a row is painted once and kept, as long as it says and looks the same."""

from __future__ import annotations

from collections import OrderedDict
from math import ceil, floor

from PySide6.QtCore import QEvent, QPersistentModelIndex, QPointF, QRect, Qt
from PySide6.QtGui import QCursor, QIcon, QPainter, QPalette, QPixmap
from PySide6.QtWidgets import QStyle, QStyleOptionViewItem, QTreeView

from . import theme
from .transfer_model import COL_NAME, COL_PATH, COL_PROGRESS, COL_STATUS, TASK_ID_ROLE, task_icon

_MOST = 80                  # rows kept: a tall window's, in the two or three widths the flower asks for
_LEFT = Qt.AlignLeft | Qt.AlignVCenter
_RIGHT = Qt.AlignRight | Qt.AlignVCenter
_NONE = QStyleOptionViewItem.ViewItemFeature(0)
_Place = QStyleOptionViewItem.ViewItemPosition


class TransferView(QTreeView):
    def __init__(self, store, parent=None):
        super().__init__(parent)
        self._store = store
        self.flower = None                      # the Blossom behind it
        self._kept: OrderedDict = OrderedDict()
        self._look = None                       # what all rows' looks hang on; None: paint them as ever
        self._columns, self._span = [], (0, 0)
        self._near = None                       # what is being painted
        self._cells: list = []                  # each column's number, place, width and position in the row
        self._under = -1                        # the row the pointer is on
        self._hover = QPersistentModelIndex()

    def viewportEvent(self, event) -> bool:
        done = super().viewportEvent(event)
        if event.type() in (QEvent.HoverEnter, QEvent.HoverMove):
            self._hover = QPersistentModelIndex(self.indexAt(event.position().toPoint()))
        elif event.type() == QEvent.HoverLeave:
            self._hover = QPersistentModelIndex()
        return done

    def hideEvent(self, event) -> None:
        self._kept.clear()
        super().hideEvent(event)

    def paintEvent(self, event) -> None:
        self._look = None
        self._near = event.region()
        self._cells = self._all_cells(event.rect())
        # On a window that isn't glass, words are smoothed otherwise than on a kept picture.
        if self.flower is not None and self.flower.moving() and event.region().rectCount() == 1 \
                and self.window().testAttribute(Qt.WA_TranslucentBackground):
            self._look = self._looks(event.rect())
        elif self._kept and not (self.flower and self.flower.moving()):
            self._kept.clear()
        self._under = self.indexAt(self.viewport().mapFromGlobal(QCursor.pos())).row()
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
        """The columns in that part, as they are shown from left to right: which, where, how wide, and the
        place in the row that QTreeView gives each (the names are its tree, wherever they were moved)."""
        header = self.header()
        shown = [column for column in map(header.logicalIndex, range(header.count()))
                 if not header.isSectionHidden(column)]
        cells = []
        for before, column, after in zip([None, *shown], shown, [*shown[1:], None]):
            left, width = header.sectionViewportPosition(column), header.sectionSize(column)
            if left > rect.right() + 1 or left + width < rect.left() - 1:
                continue
            if after is None and (before is None or column == COL_NAME):
                place = _Place.OnlyOne
            elif column == COL_NAME or before is None and after != COL_NAME:
                place = _Place.Beginning
            else:
                place = _Place.End if after in (None, COL_NAME) else _Place.Middle
            cells.append((column, left, width, place))
        return cells

    def _draw_cells(self, painter, option, index, task, chosen: bool = False, keep: bool = False) -> None:
        """A row the pointer is not on, as QTreeView.drawRow draws it (tests/test_transfer_list.py has them
        compared), but only its cells within what is painted: the flower moves in small squares, and QTreeView
        draws the whole of every row that one of them touches, and has each cell ask the model for seven
        things, all of it in Python. keep: for a kept picture, all the cells it holds."""
        style, near = self.style(), self._near
        words = self.model().sourceModel().words
        shaded = index.row() & 1
        shade = QStyleOptionViewItem(option)
        palette = shade.palette
        palette.setCurrentColorGroup(QPalette.Active if shade.state & QStyle.State_Active else QPalette.Inactive)
        shade.palette = palette
        shade.features = QStyleOptionViewItem.Alternate if shaded else _NONE
        plain = QStyleOptionViewItem(shade)
        focus = -1
        if chosen:                      # (the shade of every other row never says so)
            plain.state |= QStyle.State_Selected
            now = self.currentIndex()
            if now.row() == index.row() and self.hasFocus():
                focus = now.column()
        worded = QStyleOptionViewItem(plain)
        worded.features = shade.features | QStyleOptionViewItem.HasDisplay
        top, height = option.rect.top(), option.rect.height()
        for column, left, width, place in self._cells:
            # (a pixel more each way: at 125% cells share the one their edge falls in)
            if column not in self._columns if keep else \
                    not near.intersects(QRect(left - 1, top - 1, width + 2, height + 2)):
                continue
            rect = QRect(left, top, width, height)
            if shaded:
                shade.rect, shade.viewItemPosition = rect, place
                shade.state = option.state | QStyle.State_HasFocus if column == focus else option.state
                style.drawPrimitive(QStyle.PE_PanelItemViewRow, shade, painter, self)
            says = words(task, column)
            if says in (None, '') and column != COL_NAME and not chosen:
                continue                # an empty cell
            cell = plain if column == COL_PROGRESS else worded
            if column == COL_NAME:
                cell = QStyleOptionViewItem(worded)
                cell.icon, room = task_icon(task), cell.decorationSize
                cell.decorationSize = cell.icon.actualSize(room, QIcon.Selected if chosen else QIcon.Normal).boundedTo(room)
                cell.features |= QStyleOptionViewItem.HasDecoration
            elif column == focus:
                cell = QStyleOptionViewItem(cell)
            if column == focus:
                cell.state |= QStyle.State_HasFocus
            cell.rect, cell.viewItemPosition = rect, place
            if column == COL_PROGRESS:
                self.itemDelegateForColumn(column).draw(painter, cell, says, task.state)
                continue
            cell.index = index.siblingAtColumn(column)
            cell.displayAlignment = _LEFT if column in (COL_NAME, COL_STATUS, COL_PATH) else _RIGHT
            cell.text = (says or '').replace('\n', '\u2028')         # as QStyledItemDelegate has it
            style.drawControl(QStyle.CE_ItemViewItem, cell, painter, self)

    def drawRow(self, painter, option, index) -> None:
        if self._near is not None and not self._near.intersects(option.rect.adjusted(-1, -1, 1, 1)):
            return
        row = index.row()
        task = self._store.get(index.data(TASK_ID_ROLE))
        if task is None or self._near is None or row == self._under or row == self._hover.row():
            super().drawRow(painter, option, index)
            return
        chosen = self.selectionModel()
        picked = chosen.isRowSelected(row, index.parent())
        if not picked and chosen.currentIndex().row() == row:       # its cell may show the focus
            super().drawRow(painter, option, index)
            return
        if self._look is None or not self._columns or picked:
            self._draw_cells(painter, option, index, task, picked)
            return
        says = self.model().sourceModel().words
        key = (self._look, option.rect.height(), row & 1, task.state, task.kind,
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
            self._draw_cells(inner, option, index, task, keep=True)
            inner.end()
            self._kept[key] = picture
            if len(self._kept) > _MOST:
                self._kept.popitem(last=False)
        else:
            self._kept.move_to_end(key)
        painter.drawPixmap(QPointF((floor(x) - on.dx()) / ratio, (floor(y) - on.dy()) / ratio), picture)
