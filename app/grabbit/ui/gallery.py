"""Thumbnail grid for picking carousel slides / playlist items, and a preview window."""

from PySide6.QtCore import QEvent, QPointF, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QIcon, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import (QDialog, QHBoxLayout, QLabel, QListWidget, QListWidgetItem,
                               QPushButton, QSizePolicy, QStyle, QStyledItemDelegate, QVBoxLayout)

from ..util import human_duration, human_size
from . import icons, theme, thumbs

ITEM_ROLE = Qt.UserRole + 1
CHECKED_ROLE = Qt.UserRole + 3

TILE = 148
TILE_H = 148
MARGIN = 4                  # around each tile's picture


class _TileDelegate(QStyledItemDelegate):
    def paint(self, painter: QPainter, option, index):
        item = index.data(ITEM_ROLE)
        url = _url(item)
        pixmap = None
        if url:
            loader = thumbs.loader()
            pixmap = loader.cached(url, _place(option.widget or painter.device()))
            if pixmap is None:
                pixmap = loader.stale(url, thumbs.TILE)
        checked = bool(index.data(CHECKED_ROLE))
        palette = option.palette
        accent = palette.highlight().color()

        rect = QRectF(option.rect).adjusted(MARGIN, MARGIN, -MARGIN, -MARGIN)
        path = QPainterPath()
        path.addRoundedRect(rect, 8, 8)

        painter.save()
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setRenderHint(QPainter.SmoothPixmapTransform)
        backdrop = palette.window().color()
        painter.fillPath(path, backdrop.darker(108) if backdrop.lightness() > 128 else backdrop.lighter(125))

        if isinstance(pixmap, QPixmap) and not pixmap.isNull():
            painter.save()
            painter.setClipPath(path)
            # Over the whole tile, its own pixels onto the screen's.
            by = max(rect.width() / pixmap.width(), rect.height() / pixmap.height())
            drawn = QRectF(0, 0, pixmap.width() * by, pixmap.height() * by)
            drawn.moveCenter(rect.center())
            painter.drawPixmap(drawn, pixmap, QRectF(pixmap.rect()))
            painter.restore()
        else:
            painter.setPen(QPen(palette.color(palette.ColorGroup.Disabled, palette.ColorRole.Text)))
            has_thumbnail = bool(item and (item.thumbnail or item.preview))
            if has_thumbnail:
                painter.drawText(option.rect, Qt.AlignCenter, 'loading…')
            else:
                shown = getattr(item, 'group', '') or getattr(item, 'kind', '')
                glyph = {'audio': 'music', 'video': 'video', 'file': 'file'}.get(shown, 'image')
                icons.suiteicons.draw(painter, QRectF(option.rect), glyph, painter.pen().color(), 32)

        if not checked:  # dim what will not be downloaded
            painter.fillPath(path, QColor(0, 0, 0, 110))

        # badge: duration for video/audio, size for photos
        label = ''
        if item is not None:
            if item.kind in ('video', 'audio') and item.duration:
                label = human_duration(item.duration)
            elif item.kind == 'image' and item.width and item.height:
                label = f'{item.width}×{item.height}'
            elif item.filesize:
                label = human_size(item.filesize)
        if label:
            font = QFont(option.font)
            font.setPointSizeF(max(7.0, font.pointSizeF() - 1.0))
            painter.setFont(font)
            metrics = painter.fontMetrics()
            kind = {'audio': 'music', 'video': 'play'}.get(item.group or item.kind)
            mark = 12 if kind else 0                # the kind's icon before the words
            width = metrics.horizontalAdvance(label) + 10 + (mark + 4 if mark else 0)
            badge = QRectF(rect.left() + 6, rect.bottom() - metrics.height() - 10,
                           width, metrics.height() + 4)
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(0, 0, 0, 165))
            painter.drawRoundedRect(badge, 5, 5)
            if kind:
                icons.suiteicons.draw(painter, QRectF(badge.left() + 5, badge.top(), mark, badge.height()),
                                      kind, '#ffffff', mark)
            painter.setPen(QPen(QColor('#ffffff')))
            painter.drawText(badge.adjusted(mark + 4 if mark else 0, 0, 0, 0), Qt.AlignCenter, label)

        # index pill
        number = str(index.row() + 1)
        font = QFont(option.font)
        font.setPointSizeF(max(7.0, font.pointSizeF() - 1.0))
        painter.setFont(font)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(0, 0, 0, 150))
        painter.drawEllipse(QRectF(rect.left() + 6, rect.top() + 6, 20, 20))
        painter.setPen(QPen(QColor('#ffffff')))
        painter.drawText(QRectF(rect.left() + 6, rect.top() + 6, 20, 20), Qt.AlignCenter, number)

        # check mark
        marker = QRectF(rect.right() - 27, rect.top() + 6, 21, 21)
        painter.setPen(QPen(QColor(255, 255, 255, 220), 1.4))
        painter.setBrush(accent if checked else QColor(0, 0, 0, 120))
        painter.drawEllipse(marker)
        if checked:
            tick = palette.highlightedText().color()
            painter.setPen(QPen(tick, 2.0, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
            left, top, size = marker.left(), marker.top(), marker.width()
            painter.drawPolyline([
                QPointF(left + size * 0.27, top + size * 0.52),
                QPointF(left + size * 0.44, top + size * 0.70),
                QPointF(left + size * 0.74, top + size * 0.32),
            ])

        if checked:
            painter.setBrush(Qt.NoBrush)
            painter.setPen(QPen(palette.link().color(), 2))
            painter.drawPath(path)
        painter.restore()

    def sizeHint(self, option, index):
        return QSize(TILE, TILE_H)


def _url(item) -> str:
    return (item.thumbnail or item.preview or '') if item is not None else ''


def _place(widget) -> tuple:
    """The box a tile's picture goes into, on the screen `widget` is on."""
    return thumbs.box(TILE - 2 * MARGIN, TILE_H - 2 * MARGIN, thumbs.TILE, widget.devicePixelRatioF())


class GalleryGrid(QListWidget):
    """Grid of tiles; click toggles, double-click previews."""

    selection_changed = Signal()
    preview_requested = Signal(int)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setViewMode(QListWidget.IconMode)
        self.setResizeMode(QListWidget.Adjust)
        self.setMovement(QListWidget.Static)
        self.setSelectionMode(QListWidget.NoSelection)
        self.setSpacing(4)
        self.setUniformItemSizes(True)
        self.setItemDelegate(_TileDelegate(self))
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        self._loader = thumbs.loader()
        self._loader.ready.connect(self._on_thumb)
        # Only the pictures on screen are loaded: looked into after it paints, which
        # it does whenever it, or the list of cards it sits in, is scrolled.
        self._look = QTimer(self)
        self._look.setSingleShot(True)
        self._look.timeout.connect(self._load_visible)
        self._closed = False
        self.itemClicked.connect(lambda item: self.toggle(self.row(item)))
        self.itemDoubleClicked.connect(lambda item: self.preview_requested.emit(self.row(item)))

    # ------------------------------------------------------------------ data
    def set_items(self, items):
        self.clear()
        for media_item in items:
            entry = QListWidgetItem()
            entry.setData(ITEM_ROLE, media_item)
            entry.setData(CHECKED_ROLE, not media_item.optional)
            entry.setSizeHint(QSize(TILE, TILE_H))
            entry.setToolTip(media_item.title)
            self.addItem(entry)
        self._resize_to_contents()
        self.selection_changed.emit()

    def _load_visible(self):
        """Ask for what is on screen, then for the row above and below it."""
        if self._closed:
            return
        area = self.viewport().visibleRegion().boundingRect()
        first, then = [], []
        if not area.isEmpty():
            near = area.adjusted(0, -TILE_H, 0, TILE_H)
            place = _place(self)
            for row in range(self.count()):
                entry = self.item(row)
                media_item = entry.data(ITEM_ROLE)
                rect = self.visualItemRect(entry)
                if _url(media_item) and rect.intersects(near):
                    wanted = _url(media_item), media_item.headers, place
                    (first if rect.intersects(area) else then).append(wanted)
        self._loader.want(id(self), first + then)

    def shutdown(self):
        """Nothing more is wanted: what is still loading is stopped."""
        self._closed = True
        self._look.stop()
        self._loader.cancel(id(self))

    def paintEvent(self, event):
        super().paintEvent(event)
        if not self._closed:
            self._look.start(0)

    def _on_thumb(self, url: str, place: tuple, pixmap: QPixmap):
        if place[2] == thumbs.TILE:
            self.viewport().update()

    def _resize_to_contents(self):
        """Show up to three rows of tiles without an outer scrollbar."""
        count = max(1, self.count())
        width = max(self.viewport().width(), 600)
        per_row = max(1, width // (TILE + 4))
        rows = min(3, (count + per_row - 1) // per_row)
        self.setFixedHeight(rows * (TILE_H + 6) + 8)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._resize_to_contents()

    # ------------------------------------------------------------ selection
    def toggle(self, row: int, value: bool | None = None):
        entry = self.item(row)
        if entry is None:
            return
        checked = bool(entry.data(CHECKED_ROLE)) if value is None else value
        entry.setData(CHECKED_ROLE, (not checked) if value is None else value)
        self.update(self.indexFromItem(entry))
        self.selection_changed.emit()

    def set_all(self, checked: bool):
        for row in range(self.count()):
            self.item(row).setData(CHECKED_ROLE, checked)
        self.viewport().update()
        self.selection_changed.emit()

    def items(self) -> list:
        return [self.item(row).data(ITEM_ROLE) for row in range(self.count())]

    def is_checked(self, row: int) -> bool:
        entry = self.item(row)
        return bool(entry and entry.data(CHECKED_ROLE))

    def selected_items(self) -> list:
        return [self.item(row).data(ITEM_ROLE) for row in range(self.count())
                if self.item(row).data(CHECKED_ROLE)]

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key_Space, Qt.Key_Return, Qt.Key_Enter):
            index = self.currentIndex()
            if index.isValid():
                if event.key() == Qt.Key_Space:
                    self.toggle(index.row())
                else:
                    self.preview_requested.emit(index.row())
                return
        super().keyPressEvent(event)


class PreviewDialog(QDialog):
    """Full-size look at one slide, with arrows to step through the post."""

    def __init__(self, items, start: int, checked: list, parent=None):
        super().__init__(parent)
        theme.frost(self)
        self.setWindowTitle('Preview')
        self.resize(900, 720)
        self.items = items
        self.checked = list(checked)
        self.index = start
        self._loader = thumbs.loader()
        self._loader.ready.connect(self._on_thumb)
        self._url = ''
        self._headers: dict = {}
        self._place = None          # the size asked for
        self._picture = None        # the current item's, as large as has come
        self._again = QTimer(self)  # a window being dragged larger asks once
        self._again.setSingleShot(True)
        self._again.setInterval(150)
        self._again.timeout.connect(self._load)

        layout = QVBoxLayout(self)
        self.image = theme.Label(alignment=Qt.AlignCenter)
        self.image.setMinimumHeight(420)
        self.image.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        layout.addWidget(self.image, 1)

        self.caption = theme.Label(alignment=Qt.AlignCenter)
        self.caption.setObjectName('Muted')
        self.caption.setWordWrap(True)
        layout.addWidget(self.caption)

        bar = QHBoxLayout()
        self.previous_button = QPushButton('Previous')
        self.previous_button.setIcon(icons.icon('back', size=16))
        self.next_button = QPushButton('Next')
        self.next_button.setIcon(icons.icon('next', size=16))
        self.next_button.setLayoutDirection(Qt.RightToLeft)     # its arrow after the word
        self.include_button = QPushButton()
        self.include_button.setCheckable(True)
        close_button = QPushButton('Close')
        self.previous_button.clicked.connect(lambda: self.step(-1))
        self.next_button.clicked.connect(lambda: self.step(1))
        self.include_button.toggled.connect(self._set_included)
        close_button.clicked.connect(self.accept)
        bar.addWidget(self.previous_button)
        bar.addWidget(self.next_button)
        bar.addStretch(1)
        bar.addWidget(self.include_button)
        bar.addWidget(close_button)
        layout.addLayout(bar)

        self._show_current()

    def step(self, delta: int):
        if not self.items:
            return
        self.index = (self.index + delta) % len(self.items)
        self._show_current()

    def _set_included(self, value: bool):
        if 0 <= self.index < len(self.checked):
            self.checked[self.index] = value
        self._update_include_label()

    def _update_include_label(self):
        included = self.checked[self.index] if self.index < len(self.checked) else False
        self.include_button.setText('Included' if included else 'Include this item')
        self.include_button.setIcon(icons.icon('check', size=16) if included else QIcon())

    def _show_current(self):
        item = self.items[self.index]
        self.setWindowTitle(f'{item.title}  ({self.index + 1} of {len(self.items)})')
        parts = [f'{self.index + 1} of {len(self.items)}', item.title]
        if item.width and item.height:
            parts.append(f'{item.width}×{item.height}')
        if item.duration:
            parts.append(human_duration(item.duration))
        if item.filesize:
            parts.append(human_size(item.filesize))
        self.caption.setText('   ·   '.join(p for p in parts if p))
        self.previous_button.setEnabled(len(self.items) > 1)
        self.next_button.setEnabled(len(self.items) > 1)
        self.include_button.blockSignals(True)
        self.include_button.setChecked(bool(self.checked[self.index]) if self.index < len(self.checked) else False)
        self.include_button.blockSignals(False)
        self._update_include_label()

        self._loader.cancel(id(self))
        self._url = item.preview or item.thumbnail or ''
        self._headers = item.headers
        self._picture, self._place = None, None
        self.image.setText('Loading preview…')
        self.layout().activate()
        self._load()

    def _box(self) -> tuple:
        """The big picture's box: the space for it, rounded up, on this screen."""
        ratio = self.devicePixelRatioF()
        area = self.image.size()
        return thumbs.box(-(-area.width() // 64) * 64, -(-area.height() // 64) * 64,
                          thumbs.PREVIEW, ratio)

    def _load(self):
        """The full picture, decoded for this one only and as large as it is shown."""
        if not self._url:
            return
        self._place = self._box()
        pixmap = self._loader.request(self._url, self._headers, self._place, owner=id(self))
        if pixmap is not None:
            self._set_pixmap(pixmap)

    def _on_thumb(self, url: str, place: tuple, pixmap: QPixmap):
        if url == self._url and place == self._place:
            self._set_pixmap(pixmap)

    def _set_pixmap(self, pixmap: QPixmap):
        if pixmap.isNull():
            self.image.setText('No preview available')
            return
        self._picture = pixmap
        area = self.image.size()
        self.image.setPixmap(thumbs.sized(pixmap, area.width(), area.height(), self.devicePixelRatioF()))

    def _fit(self):
        """The window or its screen changed: show what there is, and fetch a sharper one."""
        if self._picture is not None:
            self._set_pixmap(self._picture)
        if self._place is not None and self._box() != self._place:
            self._again.start()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._fit()

    def event(self, event):
        handled = super().event(event)
        if event.type() == QEvent.DevicePixelRatioChange:
            self._fit()
        return handled

    def done(self, result):
        self._again.stop()
        self._place = None
        self._loader.cancel(id(self))
        self._loader.drop_previews()
        super().done(result)

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key_Left, Qt.Key_Up):
            self.step(-1)
        elif event.key() in (Qt.Key_Right, Qt.Key_Down):
            self.step(1)
        elif event.key() == Qt.Key_Space:
            self.include_button.toggle()
        else:
            super().keyPressEvent(event)
