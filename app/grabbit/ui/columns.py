"""The transfer list's header: the columns always fit the list, and the sort arrow can be seen.

With room to spare, the name column takes it. As the list narrows, every column gives way together,
from the width it would like (roomy) to the least that still reads (tight), and only past that does
the list scroll sideways.

A column of figures (values) is wide enough for the longest it ordinarily says, and is not squeezed
below that: only a width the person chose is narrower.

Some columns only say anything about a torrent, and are shown only while there is one (set_torrents).
What a person chose from the header's menu (choose) wins over that, and is saved with the header."""

import json
from math import ceil

from PySide6.QtCore import QByteArray, QEvent, QRectF, Qt, QTimer
from PySide6.QtGui import QFontMetricsF, QPainter
from PySide6.QtWidgets import QHeaderView, QTreeView

from . import icons, theme

PAD = 6             # a section's padding, as theme.py's style sheet has it
MOST_SQUEEZED = 36  # below the tightest column, so Qt's own floor never decides
ARROW = 16          # the sort arrow's size
ARROW_GAP = 2       # between a label and its arrow
ARROW_STROKE = 2.6  # in the icon's 24 units: thicker than the suite's line, at this size
TORRENT_ONLY = ('Peers', 'Up', 'Ratio')     # by their labels
HIDDEN_BEFORE = ('Save path',)              # what was hidden before choices were saved
# After Qt's state, which an older Grabbit reads and stops at. The choices last: 1.6.3 reads them to the end.
WIDTHS = b'\nGRABBIT-WIDTHS:'                # which columns of figures have a width of the person's
CHOICES = b'\nGRABBIT-COLUMNS:'             # which columns are shown
BEFORE = {'Size': 80, 'Down': 95, 'Up': 85, 'ETA': 70, 'Ratio': 55, 'Added': 120}     # how they used to come
CELL_PAD = 17       # beside a value: a row's end and a cell's side (transfer_view.py), and one to spare


class FittingHeader(QHeaderView):
    """A horizontal header for a QTreeView. Set it on the view before the model."""

    def __init__(self, view: QTreeView, stretch: int, least: dict[int, int],
                 values: dict[int, tuple[str, ...]] | None = None):
        super().__init__(Qt.Horizontal, view)
        self.setObjectName('TransferHeader')
        self.setAutoFillBackground(False)
        self.viewport().setAutoFillBackground(False)
        self.setDefaultAlignment(Qt.AlignLeft | Qt.AlignVCenter)        # as QTreeView's own header
        self.setStretchLastSection(False)   # from the start: turned off after hiding a last column, Qt miscounts the length
        self._view = view
        self._stretch = stretch             # the column that takes what is spare
        self._least = least                 # column: the least its contents read in
        self._values = values or {}         # column: the longest things it ordinarily says
        self._needs: dict = {}              # (column, font): the width those take
        self._own: set[int] = set()         # columns of figures whose width the person chose
        self._roomy: dict[int, int] = {}    # column: the width it would like
        self._share = 1.0                   # how far from tight to roomy the last fit went
        self._fitting = False
        self._held = False                  # the mouse is down on the header
        self._dragged: int | None = None
        self._kept: int | None = None
        self._torrents = False              # whether a torrent is in the list
        self._chosen: dict[int, bool] = {}  # column: shown or not, as the person chose
        self._soon = QTimer(self, singleShot=True, interval=0)
        self._soon.timeout.connect(lambda: self.fit(self._kept))
        self.sectionResized.connect(self._resized)
        self.sortIndicatorChanged.connect(lambda *_: self.fit())
        view.viewport().installEventFilter(self)

    # ---------------------------------------------------------------- set up and remembered
    def set_widths(self, widths: dict[int, int]) -> None:
        self._roomy.update(widths)
        self.settle()

    def settle(self) -> None:
        """What a saved state would overwrite, put back, then fitted. Qt's own arrow stays off:
        this class draws the arrow, and clicking a column still sorts."""
        self.setStretchLastSection(False)
        self.setMinimumSectionSize(MOST_SQUEEZED)
        self.setSectionResizeMode(QHeaderView.Interactive)
        self.setSectionResizeMode(self._stretch, QHeaderView.Fixed)     # its width is whatever is left
        self.setSortIndicatorShown(False)
        self._show_columns()
        self.fit()

    # ---------------------------------------------------------------- which columns
    def set_torrents(self, on: bool) -> None:
        """A torrent is in the list, or none is."""
        self._torrents = bool(on)
        self._show_columns()
        self.fit()

    def choose(self, column: int, shown: bool) -> None:
        """The person's own choice, from the header's menu: it stays, torrent or none."""
        self._chosen[column] = bool(shown)
        self._show_columns()
        self.fit()

    def _label(self, column: int) -> str:
        return str(self.model().headerData(column, Qt.Horizontal, Qt.DisplayRole) or '')

    def _show_columns(self) -> None:
        if self.model() is None:
            return
        fitting, self._fitting = self._fitting, True
        try:
            for column in range(self.count()):
                shown = self._chosen.get(column)
                if shown is None and self._label(column) in TORRENT_ONLY:
                    shown = self._torrents
                if shown is not None and shown == self.isSectionHidden(column):
                    self.setSectionHidden(column, not shown)
        finally:
            self._fitting = fitting

    def restore(self, state: QByteArray) -> None:
        qt, marked, tail = bytes(state).partition(CHOICES)
        qt, told, own = qt.partition(WIDTHS)
        self._fitting = True
        try:
            if self.restoreState(QByteArray(qt)):
                self._chosen = self._choices(tail) if marked else self._choices_before()
                self._own = self._widths(own)
            for column in range(self.count()):
                size = self.sectionSize(column)
                if column == self._stretch or size <= 0:
                    continue
                if column in self._values and column not in self._own:
                    # Not chosen: saved by us, or (before that was noted) just as it used to come.
                    if told or size == BEFORE.get(self._label(column)):
                        self._roomy.pop(column, None)
                        continue
                    self._own.add(column)
                self._roomy[column] = size
        finally:
            self._fitting = False
        self.settle()

    def _choices(self, tail: bytes) -> dict[int, bool]:
        try:
            return {int(column): bool(shown) for column, shown in json.loads(tail).items()}
        except (ValueError, AttributeError):
            return {}

    def _widths(self, tail: bytes) -> set[int]:
        try:
            return {int(column) for column in json.loads(tail or b'[]')}
        except (ValueError, TypeError):
            return set()

    def _choices_before(self) -> dict[int, bool]:
        """A state saved before choices were: a column not as it used to come was the person's doing."""
        chosen = {}
        for column in range(self.count()):
            hidden = self.isSectionHidden(column)
            if hidden != (self._label(column) in HIDDEN_BEFORE):
                chosen[column] = not hidden
        return chosen

    def remembered(self) -> QByteArray:
        """The state to save: the widths wanted, not those a narrow window squeezed them to."""
        self._view.setUpdatesEnabled(False)
        self._fitting = True
        try:
            # Those hidden only for want of a torrent are saved as shown: an older Grabbit has no such
            # rule, and must not be left without them.
            for column in range(self.count()):
                if column not in self._chosen and self._label(column) in TORRENT_ONLY:
                    self.setSectionHidden(column, False)
            for column, width in self._roomy.items():
                if column < self.count() and not self.isSectionHidden(column):
                    self.resizeSection(column, width)
            return QByteArray(bytes(self.saveState()) + WIDTHS + json.dumps(sorted(self._own)).encode()
                              + CHOICES + json.dumps(self._chosen).encode())
        finally:
            self._show_columns()
            self._fitting = False
            self.fit()
            self._view.setUpdatesEnabled(True)

    # ---------------------------------------------------------------- fitting
    def _tight(self, column: int) -> int:
        """The least a column is squeezed to."""
        least, need = self._floor(column), self._need(column)
        if need is None:
            return least
        return max(least, min(need, self._roomy.get(column, need)))

    def _need(self, column: int) -> int | None:
        """The width a column of figures takes for the longest it says, in the cells' own font."""
        if column not in self._values:
            return None
        cell_font = getattr(self._view, '_cell_font', None)
        font = cell_font() if cell_font else self._view.font()
        key = column, font.key()
        if key not in self._needs:
            metrics = QFontMetricsF(font)
            self._needs[key] = ceil(max(map(metrics.horizontalAdvance, self._values[column]))) + CELL_PAD
        return self._needs[key]

    def _floor(self, column: int) -> int:
        """The least anyone can make it."""
        text = self.model().headerData(column, Qt.Horizontal, Qt.DisplayRole) or ''
        width = self.fontMetrics().horizontalAdvance(str(text)) + 2 * PAD
        if column == self.sortIndicatorSection():
            width += ARROW_GAP + ARROW
        return max(width, self._least.get(column, 0))

    def fit(self, keep: int | None = None) -> None:
        """Every column's width for the room there is. keep: a column just dragged stays as dragged."""
        if self._fitting or self._held or self.model() is None or not self.count():
            return
        for _ in range(3):                  # changing widths can bring a scroll bar, and with it less room
            room = self._view.viewport().width()
            self._fit_to(room, keep)
            if self._view.viewport().width() == room:
                break

    def _fit_to(self, room: int, keep: int | None) -> None:
        columns = [c for c in range(self.count()) if not self.isSectionHidden(c)]
        tight = {c: self._tight(c) for c in columns}
        roomy = {c: max(tight[c], self._roomy.get(c, tight[c])) for c in columns}
        if keep in tight:
            tight[keep] = roomy[keep] = self.sectionSize(keep)
        most, least = sum(roomy.values()), sum(tight.values())
        share = 1.0 if room >= most or most == least else max(0.0, (room - least) / (most - least))
        self._share = share
        sizes = {c: tight[c] + int((roomy[c] - tight[c]) * share) for c in columns}
        if self._stretch in sizes:
            sizes[self._stretch] += max(0, room - sum(sizes.values()))
        self._fitting = True
        try:
            for column, width in sizes.items():
                if self.sectionSize(column) != width:
                    self.resizeSection(column, width)
        finally:
            self._fitting = False

    def _resized(self, column: int, old: int, new: int) -> None:
        if self._fitting:
            return
        if self._held:
            if new:
                self._dragged = column
            return
        self._kept = None
        if old and new:                     # the handle double-clicked: fitted to its contents
            self._take(column, new)
            self._kept = column
        self._soon.start()                  # or a column hidden or shown. Not from inside Qt's own
                                            # resize: widths changed there leave its length wrong

    def _take(self, column: int, width: int) -> None:
        """The roomy width that a width chosen now stands for."""
        tight, need = self._floor(column), self._need(column)
        if need is not None:
            self._own.add(column)
            if width <= max(tight, need):       # narrower than its figures: just so
                self._roomy[column] = max(tight, width)
                return
            tight = max(tight, need)
        if 0 < self._share < 1:
            width = tight + round((width - tight) / self._share)
        self._roomy[column] = max(tight, width)

    def mousePressEvent(self, event):
        self._held = True
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event):
        super().mouseReleaseEvent(event)
        self._held = False
        dragged, self._dragged = self._dragged, None
        if dragged is None:
            self.fit()
        else:
            self._take(dragged, self.sectionSize(dragged))
            self.fit(dragged)

    def eventFilter(self, watched, event):
        if event.type() == QEvent.Resize:
            self.fit()
        return super().eventFilter(watched, event)

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.FontChange and hasattr(self, '_soon'):
            self._soon.start()

    # ---------------------------------------------------------------- the arrow
    def paintSection(self, painter: QPainter, rect, logical: int) -> None:
        super().paintSection(painter, rect, logical)
        if logical != self.sortIndicatorSection():
            return
        text = self.model().headerData(logical, Qt.Horizontal, Qt.DisplayRole) or ''
        after = rect.left() + PAD + self.fontMetrics().horizontalAdvance(str(text)) + ARROW_GAP
        x = min(after, rect.right() - ARROW)
        y = rect.top() + (rect.height() - ARROW) / 2
        name = 'up' if self.sortIndicatorOrder() == Qt.AscendingOrder else 'down'
        arrow = icons.icon(name, theme.ink(), ARROW, ARROW_STROKE)
        arrow.paint(painter, QRectF(x, y, ARROW, ARROW).toRect())
