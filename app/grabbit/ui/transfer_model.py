"""Table model, filtering and painting for the transfer list."""

from datetime import date, datetime

from PySide6.QtCore import QAbstractTableModel, QModelIndex, QRectF, QSize, QSortFilterProxyModel, Qt
from PySide6.QtGui import QColor, QFontMetricsF, QPainter, QPen
from PySide6.QtWidgets import QApplication, QStyle, QStyledItemDelegate

from ..tasks import (KIND_IMAGE, KIND_MAGNET, KIND_MEDIA, KIND_TORRENT, RUNNING_STATES,
                     State)
from ..util import human_eta, human_size, human_speed
from . import icons, theme

SORT_ROLE = Qt.UserRole + 1
TASK_ID_ROLE = Qt.UserRole + 2
_CELL_ROLES = frozenset((Qt.DisplayRole, Qt.DecorationRole, Qt.ToolTipRole, Qt.TextAlignmentRole,
                         SORT_ROLE, TASK_ID_ROLE))
_RIGHT = int(Qt.AlignRight | Qt.AlignVCenter)

COL_NAME, COL_SIZE, COL_PROGRESS, COL_STATUS, COL_PEERS, COL_DOWN, COL_UP, COL_ETA, \
    COL_RATIO, COL_ADDED, COL_PATH = range(11)

HEADERS = ['Name', 'Size', 'Progress', 'Status', 'Peers', 'Down', 'Up', 'ETA', 'Ratio', 'Added', 'Save path']

# English whatever Windows is set to, as the rest of the app is (strftime would follow the locale).
_DAYS = ('Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday', 'Sunday')
_MONTHS = ('January', 'February', 'March', 'April', 'May', 'June', 'July', 'August', 'September', 'October',
           'November', 'December')


def plain_date(ts: float | None, today: date | None = None) -> str:
    """When something was added, as one would say it: "Today 14:02", "Yesterday 09:10", "14 Nov 2023".
    Worked out each time it is asked for, so it is right after midnight."""
    if not ts:
        return ''
    when = datetime.fromtimestamp(ts)
    ago = ((today or date.today()) - when.date()).days
    if ago in (0, 1):
        return f"{('Today', 'Yesterday')[ago]} {when:%H:%M}"
    return f'{when.day} {_MONTHS[when.month - 1][:3]} {when.year}'


def full_date(ts: float) -> str:
    when = datetime.fromtimestamp(ts)
    return f'{_DAYS[when.weekday()]} {when.day} {_MONTHS[when.month - 1]} {when.year}, {when:%H:%M}'


def row_height(metrics) -> int:
    """38 px with Windows' usual text at 100%, and taller with larger text."""
    return round(metrics.height() * 38 / 16)

STATE_COLORS = {
    State.DOWNLOADING: '#e64980',
    State.EXTRACTING: '#e64980',
    State.METADATA: '#8a7cff',
    State.PROCESSING: '#8a7cff',
    State.SEEDING: '#1faa59',
    State.COMPLETED: '#1faa59',
    State.PAUSED: '#8d9299',
    State.QUEUED: '#8d9299',
    State.CHECKING: '#e8a33d',
    State.ERROR: '#e5484d',
}


def task_icon(task, color: str | None = None):
    """color: another than the state's, for a chosen row."""
    color = color or STATE_COLORS.get(task.state, '#8d9299')
    if task.state == State.ERROR:
        return icons.icon('error', color, 18)
    if task.kind in (KIND_TORRENT, KIND_MAGNET):
        return icons.icon('seed' if task.state == State.SEEDING else 'magnet', color, 18)
    if task.kind == KIND_IMAGE:
        return icons.icon('image', color, 18)
    if task.kind == KIND_MEDIA:
        quality = str((task.media or {}).get('quality', ''))
        if quality == 'frame':                  # one picture out of a video
            return icons.icon('image', color, 18)
        return icons.icon('music' if quality.startswith('audio') else 'video', color, 18)
    return icons.icon('file', color, 18)


class TransferModel(QAbstractTableModel):
    def __init__(self, engine, parent=None):
        super().__init__(parent)
        self.engine = engine
        self._ids: list = [t.id for t in engine.store]

    # ------------------------------------------------------------ Qt plumbing
    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self._ids)

    def columnCount(self, parent=QModelIndex()):
        return len(HEADERS)

    def headerData(self, section, orientation, role=Qt.DisplayRole):
        if orientation == Qt.Horizontal and role == Qt.DisplayRole:
            return HEADERS[section]
        return None

    def task_at(self, row: int):
        if 0 <= row < len(self._ids):
            return self.engine.store.get(self._ids[row])
        return None

    def row_of(self, task_id: str) -> int:
        try:
            return self._ids.index(task_id)
        except ValueError:
            return -1

    def data(self, index, role=Qt.DisplayRole):
        # The view also asks for font, colours and other roles that use Qt's defaults.
        if role not in _CELL_ROLES or not index.isValid():
            return None
        task = self.task_at(index.row())
        if task is None:
            return None
        column = index.column()

        if role == TASK_ID_ROLE:
            return task.id
        if role == SORT_ROLE:
            return self.sort_value(task, column)
        if role == Qt.DisplayRole:
            return self.words(task, column)
        if role == Qt.DecorationRole and column == COL_NAME:
            return task_icon(task)
        if role == Qt.ToolTipRole:
            lines = [task.name or task.source]
            if column == COL_ADDED and task.added_at:
                lines.append(f'Added {full_date(task.added_at)}')
            if task.error:
                lines.append(f'Error: {task.error}')
            if task.save_dir:
                lines.append(task.save_dir)
            return '\n'.join(lines)
        if role == Qt.TextAlignmentRole and column not in (COL_NAME, COL_STATUS, COL_PATH):
            return _RIGHT
        return None

    @staticmethod
    def sort_value(task, column: int):
        """The proxy requests both rows' sort values for every comparison. Every number goes as a float: Qt
        compares two as the first one's type, which for a small int on Windows is 32 bits, so 3 GB against
        300 MB came out below zero, and seconds were rounded."""
        if column == COL_ADDED:
            return float(task.added_at)
        if column == COL_NAME:
            return (task.name or '').lower()
        if column == COL_SIZE:
            return float(task.total)
        if column == COL_PROGRESS:
            return task.progress
        if column == COL_STATUS:
            return task.state
        if column == COL_PEERS:
            return float(task.seeds * 1000 + task.connections)
        if column == COL_DOWN:
            return float(task.down_speed)
        if column == COL_UP:
            return float(task.up_speed)
        if column == COL_ETA:
            return float(task.eta) if task.eta is not None else float('inf')
        if column == COL_RATIO:
            return task.ratio
        if column == COL_PATH:
            return (task.save_dir or '').lower()
        return ''

    @staticmethod
    def words(task, column: int):
        """What a cell shows."""
        if column == COL_NAME:
            return task.name or task.source
        if column == COL_SIZE:
            return human_size(task.total) if task.total else ''
        if column == COL_PROGRESS:
            return task.progress          # painted by ProgressDelegate
        if column == COL_STATUS:
            return task.status_text
        if column == COL_PEERS:
            if task.is_torrent:
                return f'{task.seeds} / {max(0, task.connections - task.seeds)}'
            return str(task.connections) if task.connections else ''
        if column == COL_DOWN:
            return human_speed(task.down_speed)
        if column == COL_UP:
            return human_speed(task.up_speed) if task.is_torrent else ''
        if column == COL_ETA:
            return human_eta(task.eta) if task.state in RUNNING_STATES and task.eta else ''
        if column == COL_RATIO:
            return f'{task.ratio:.2f}' if task.is_torrent else ''
        if column == COL_ADDED:
            return plain_date(task.added_at)
        if column == COL_PATH:
            return task.save_dir
        return None

    # ------------------------------------------------------------- mutations
    def add_task(self, task_id: str):
        if task_id in self._ids:
            return
        row = len(self._ids)
        self.beginInsertRows(QModelIndex(), row, row)
        self._ids.append(task_id)
        self.endInsertRows()

    def remove_task(self, task_id: str):
        row = self.row_of(task_id)
        if row < 0:
            return
        self.beginRemoveRows(QModelIndex(), row, row)
        self._ids.pop(row)
        self.endRemoveRows()

    def update_tasks(self, task_ids):
        rows = sorted(r for r in (self.row_of(i) for i in task_ids) if r >= 0)
        if not rows:
            return
        # One dataChanged per contiguous run of rows.
        start = previous = rows[0]
        for row in rows[1:]:
            if row == previous + 1:
                previous = row
                continue
            self.dataChanged.emit(self.index(start, 0), self.index(previous, len(HEADERS) - 1))
            start = previous = row
        self.dataChanged.emit(self.index(start, 0), self.index(previous, len(HEADERS) - 1))

    def reload(self):
        self.beginResetModel()
        self._ids = [t.id for t in self.engine.store]
        self.endResetModel()


class TransferFilter(QSortFilterProxyModel):
    """Sidebar status/type filters plus the toolbar search box."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setSortRole(SORT_ROLE)
        self.setDynamicSortFilter(True)
        self.status = 'all'
        self.kind = 'all'
        self.search = ''

    def set_status(self, status: str):
        self.status = status
        self.invalidateFilter()

    def set_kind(self, kind: str):
        self.kind = kind
        self.invalidateFilter()

    def set_search(self, text: str):
        self.search = (text or '').strip().lower()
        self.invalidateFilter()

    def filterAcceptsRow(self, row, parent):
        model = self.sourceModel()
        task = model.task_at(row)
        if task is None:
            return False

        status = self.status
        if status == 'downloading' and task.state not in (
                State.DOWNLOADING, State.QUEUED, State.METADATA, State.EXTRACTING, State.PROCESSING):
            return False
        if status == 'seeding' and task.state != State.SEEDING:
            return False
        if status == 'completed' and task.state != State.COMPLETED:
            return False
        if status == 'paused' and task.state != State.PAUSED:
            return False
        if status == 'active' and not (task.down_speed or task.up_speed):
            return False
        if status == 'inactive' and (task.down_speed or task.up_speed):
            return False
        if status == 'error' and task.state != State.ERROR:
            return False

        if self.kind == 'torrent' and not task.is_torrent:
            return False
        if self.kind == 'video' and task.kind != KIND_MEDIA:
            return False
        if self.kind == 'image' and task.kind != KIND_IMAGE:
            return False
        if self.kind == 'file' and (task.is_torrent or task.kind in (KIND_MEDIA, KIND_IMAGE)):
            return False

        if self.search:
            haystack = f'{task.name} {task.source} {task.site} {task.save_dir}'.lower()
            if self.search not in haystack:
                return False
        return True


class RowDelegate(QStyledItemDelegate):
    """Gives the list its row height. TransferView draws the rows itself."""

    def sizeHint(self, option, index):
        return QSize(super().sizeHint(option, index).width(), row_height(option.fontMetrics))


class ProgressDelegate(RowDelegate):
    """Draws the progress column as a small ring filling round in the state's colour, the
    percentage beside it (the user's choice of six, 2026-11-13: a bar filling the row was chunky)."""

    RING = 14           # px across
    STROKE = 3.0

    def paint(self, painter: QPainter, option, index):
        self.initStyleOption(option, index)
        value = index.data(Qt.DisplayRole)
        task_id = index.data(TASK_ID_ROLE)
        state = None
        model = index.model()
        source = model.sourceModel() if isinstance(model, QSortFilterProxyModel) else model
        if source is not None and task_id:
            task = source.engine.store.get(task_id)
            state = task.state if task else None
        style = QApplication.style()
        style.drawPrimitive(style.PrimitiveElement.PE_PanelItemViewItem, option, painter, option.widget)
        self.draw(painter, option, value, state)

    def draw(self, painter: QPainter, option, value, state):
        """What the cell holds, by what it shows: TransferView knows it without asking the model."""
        chosen = bool(option.state & QStyle.State_Selected)
        try:
            fraction = max(0.0, min(1.0, float(value)))
        except (TypeError, ValueError):
            fraction = 0.0

        cell = QRectF(option.rect)
        ring = QRectF(cell.x() + 6, cell.center().y() - self.RING / 2, self.RING, self.RING)
        ring = ring.adjusted(self.STROKE / 2, self.STROKE / 2, -self.STROKE / 2, -self.STROKE / 2)
        # The app's own track colour: the list's palette is see-through on glass, and a track made
        # from it came out black.
        track = QColor(theme.colors()['bar'])

        color = QColor(STATE_COLORS.get(state, '#e64980'))
        if chosen:                      # the state's colour is lost on the pink
            color = option.palette.highlightedText().color()
            track = QColor(color)
            track.setAlpha(50)

        painter.save()
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setBrush(Qt.NoBrush)
        painter.setPen(QPen(track, self.STROKE))
        painter.drawEllipse(ring)
        if fraction > 0:
            painter.setPen(QPen(color, self.STROKE, Qt.SolidLine, Qt.RoundCap))
            painter.drawArc(ring, 90 * 16, -round(360 * 16 * fraction))     # from the top, clockwise

        # The percentage within its own cell: drawn to the cell's width past its start, it ran into
        # the Status column's words once a narrow window squeezed the column.
        left = ring.right() + self.STROKE / 2 + 8
        room = cell.right() - left - 4
        metrics = QFontMetricsF(option.font)
        text = next((t for t in (f'{fraction * 100:.1f}%', f'{fraction * 100:.0f}%')
                     if metrics.horizontalAdvance(t) <= room), '')
        if text:
            # On a chosen row, the colour the other cells write in there: the window's own text is light
            # on the pink in dark mode.
            painter.setPen(QPen(option.palette.highlightedText().color() if chosen
                                else option.palette.windowText().color()))
            painter.setFont(option.font)
            theme.draw_line(painter, QRectF(left, cell.y(), room, cell.height()), Qt.AlignVCenter | Qt.AlignLeft, text)
        painter.restore()
