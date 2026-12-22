"""The list of transfers. The flower behind it (suitebloom.py) moves ten times a second, and all that lies
over it has to be painted again each time: the rows were four fifths of what that cost. So while it moves,
a row is painted once and kept, as long as it says and looks the same."""

from __future__ import annotations

from collections import OrderedDict
from math import ceil, floor

from PySide6.QtCore import QEvent, QPersistentModelIndex, QPointF, QRect, Qt
from PySide6.QtGui import QCursor, QPainter, QPixmap
from PySide6.QtWidgets import QTreeView

from . import theme
from .transfer_model import TASK_ID_ROLE

_MOST = 80                  # rows kept: a tall window's, in the two or three widths the flower asks for


class TransferView(QTreeView):
    def __init__(self, store, parent=None):
        super().__init__(parent)
        self._store = store
        self.flower = None                      # the Blossom behind it
        self._kept: OrderedDict = OrderedDict()
        self._look = None                       # what all rows' looks hang on; None: paint them as ever
        self._columns, self._span = [], (0, 0)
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
        # On a window that isn't glass, words are smoothed otherwise than on a kept picture.
        if self.flower is not None and self.flower.moving() and event.region().rectCount() == 1 \
                and self.window().testAttribute(Qt.WA_TranslucentBackground):
            self._look = self._looks(event.rect())
        elif self._kept and not (self.flower and self.flower.moving()):
            self._kept.clear()
        self._under = self.indexAt(self.viewport().mapFromGlobal(QCursor.pos())).row()
        super().paintEvent(event)
        self._look = None

    def _looks(self, rect: QRect) -> tuple:
        """What the columns in that part look like, and where they are."""
        header = self.header()
        first, last = header.visualIndexAt(rect.left()), header.visualIndexAt(rect.right())
        if last < 0:
            last = header.count() - 1
        columns = [header.logicalIndex(at) for at in range(max(0, first), last + 1)]
        columns = [column for column in columns if not header.isSectionHidden(column)]
        places = tuple((column, header.sectionViewportPosition(column), header.sectionSize(column)) for column in columns)
        self._columns = columns
        self._span = (places[0][1], places[-1][1] + places[-1][2]) if places else (0, 0)
        return (places, theme.is_dark(), self.palette().cacheKey(), self.font().key(), self.devicePixelRatioF(),
                self.isActiveWindow(), hash(self.window().styleSheet()))

    def drawRow(self, painter, option, index) -> None:
        row = index.row()
        chosen = self.selectionModel()
        if self._look is None or row == self._under or row == self._hover.row() or not self._columns \
                or chosen.isRowSelected(row, index.parent()) or chosen.currentIndex().row() == row:
            super().drawRow(painter, option, index)
            return
        task = self._store.get(index.data(TASK_ID_ROLE))
        if task is None:
            super().drawRow(painter, option, index)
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
            super().drawRow(inner, option, index)
            inner.end()
            self._kept[key] = picture
            if len(self._kept) > _MOST:
                self._kept.popitem(last=False)
        else:
            self._kept.move_to_end(key)
        painter.drawPixmap(QPointF((floor(x) - on.dx()) / ratio, (floor(y) - on.dy()) / ratio), picture)
