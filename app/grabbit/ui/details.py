"""Bottom panel: everything about the selected download."""

import html
import os

from PySide6.QtCore import QEvent, Qt
from PySide6.QtGui import QFontMetricsF, QKeySequence, QPainter, QPalette, QPixmap
from PySide6.QtWidgets import (QAbstractScrollArea, QApplication, QFormLayout, QHBoxLayout, QLabel, QLineEdit, QPlainTextEdit, QStackedWidget, QTabWidget,
                               QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget)

from ..tasks import KIND_MEDIA, State
from ..torrentmeta import peer_client
from ..util import human_eta, human_size, human_speed
from . import suitesettings, theme, thumbs
from .transfer_model import plain_date


def _count(number: int, what: str) -> str:
    return f'{number} {what}' if number == 1 else f'{number} {what}s'


class _DetailValue(QLineEdit):
    """Keep long paths and URLs selectable without resizing the details pane."""

    def __init__(self):
        super().__init__()
        self.setReadOnly(True)
        self.setFrame(False)
        self.setObjectName('DetailValue')
        self.setTextMargins(-2, 0, -2, 0)       # Qt's own two pixels, so it starts where the labels do
        self.setText('—')

    def setText(self, text):
        if self.text() != text:
            super().setText(text)
            self.setCursorPosition(0)
            self.setToolTip('' if text == '—' else html.escape(text) if '<' in text else text)

    def shortened(self) -> str:
        """What is drawn while nobody is in the box: cut in the middle, so both ends say which it is."""
        return QFontMetricsF(self.font()).elidedText(self.text(), Qt.ElideMiddle, self.width())

    def paintEvent(self, event):
        # In the box (to select or scroll), or with room for all of it: as any line edit.
        if self.hasFocus() or self.hasSelectedText() or self.shortened() == self.text():
            super().paintEvent(event)
            return
        painter = QPainter(self)
        painter.setPen(self.palette().color(QPalette.Text))
        painter.drawText(self.rect(), Qt.AlignLeft | Qt.AlignVCenter, self.shortened())


class DetailsPanel(QTabWidget):
    def __init__(self, engine, parent=None):
        super().__init__(parent)
        self.engine = engine
        self.task_id = ''
        self._fields = {}
        self._thumb_url = ''
        thumbs.loader().ready.connect(self._on_thumb)

        self.addTab(self._build_general(), 'General')
        self.none = suitesettings.Empty('info', 'No download chosen', parent=self)    # over the tabs, until one is chosen
        self.files_tree = QTreeWidget()
        self.files_tree.setHeaderLabels(['File', 'Size', 'Done', 'Progress'])
        self.files_tree.setColumnWidth(0, 420)
        self.files_tree.setAlternatingRowColors(True)
        self.addTab(self.files_tree, 'Files')

        self.peers_tree = QTreeWidget()
        self.peers_tree.setHeaderLabels(['Address', 'Client', 'Progress', 'Down', 'Up', 'Flags'])
        self.peers_tree.setColumnWidth(0, 200)
        self.peers_tree.setAlternatingRowColors(True)
        self.addTab(self.peers_tree, 'Peers')

        self.trackers_tree = QTreeWidget()
        self.trackers_tree.setHeaderLabels(['Tracker'])
        self.addTab(self.trackers_tree, 'Trackers')

        self.log_view = QPlainTextEdit()
        self.log_view.setReadOnly(True)
        self.log_view.setMaximumBlockCount(600)
        self.addTab(self.log_view, 'Log')

        self.currentChanged.connect(lambda _: self.refresh(force=True))
        self._show_none(True)

    # ------------------------------------------------------------- general
    def _build_general(self) -> QWidget:
        page = QWidget()
        layout = QHBoxLayout(page)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.setSpacing(16)

        self.thumb = theme.Label()
        self.thumb.setFixedSize(192, 108)
        self.thumb.setAlignment(Qt.AlignCenter)
        self.thumb.hide()
        layout.addWidget(self.thumb, 0, Qt.AlignTop)

        columns = QHBoxLayout()
        columns.setSpacing(32)
        for keys in (('Name', 'Status', 'Size', 'Downloaded', 'Speed', 'Time left'),
                     ('Save path', 'Source', 'Added', 'Completed', 'Uploaded / ratio', 'Peers')):
            form = QFormLayout()
            form.setFieldGrowthPolicy(QFormLayout.AllNonFixedFieldsGrow)
            form.setContentsMargins(0, 0, 0, 0)
            form.setLabelAlignment(Qt.AlignRight)
            form.setHorizontalSpacing(12)
            form.setVerticalSpacing(4)
            for key in keys:
                label = theme.Label(f'{key}:')
                label.setObjectName('DetailLabel')
                if key in ('Name', 'Source', 'Save path'):
                    value = _DetailValue()
                    value.setAccessibleName(key)
                else:
                    value = theme.Label('—')
                    value.setTextFormat(Qt.PlainText)
                    value.setTextInteractionFlags(Qt.TextSelectableByMouse)
                self._fields[key] = value
                form.addRow(label, value)
            wrapper = QWidget()
            wrapper.setLayout(form)
            columns.addWidget(wrapper, 1, Qt.AlignTop)
        layout.addLayout(columns, 1)

        outer = QWidget()
        outer_layout = QVBoxLayout(outer)
        outer_layout.setContentsMargins(0, 0, 0, 0)
        outer_layout.addWidget(page)
        outer_layout.addStretch(1)
        return outer

    # --------------------------------------------------------------- update
    def _show_none(self, none: bool) -> None:
        self.none.setVisible(none)
        if none:
            self.none.setGeometry(self.rect())
            self.none.raise_()
        self.tabBar().setVisible(not none)
        self.findChild(QStackedWidget).setVisible(not none)      # the pages, dashes and all

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.none.setGeometry(self.rect())

    def set_task(self, task_id: str):
        if task_id != self.task_id:
            self.task_id = task_id
            self.files_tree.clear()
            self.peers_tree.clear()
            self.trackers_tree.clear()
            self.log_view.clear()
            self.thumb.hide()
            self._thumb_url = ''
            thumbs.loader().cancel(id(self))
        self.refresh(force=True)

    def refresh(self, force: bool = False):
        task = self.engine.store.get(self.task_id) if self.task_id else None
        self._show_none(task is None)
        if task is None:
            for value in self._fields.values():
                value.setText('—')
            return

        self._fields['Name'].setText(task.name or task.source)
        self._fields['Status'].setText(task.status_text)
        self._fields['Size'].setText(human_size(task.total) or 'unknown')
        percent = f'{task.progress * 100:.1f}%'
        self._fields['Downloaded'].setText(f'{human_size(task.done)}  ({percent})')
        speed = human_speed(task.down_speed)
        if task.up_speed:
            speed = f'{speed or "0 B/s"}  ↑ {human_speed(task.up_speed)}'
        self._fields['Speed'].setText(speed or '—')
        self._fields['Time left'].setText(human_eta(task.eta) if task.eta else '—')
        self._fields['Save path'].setText(task.file_path or task.save_dir)
        self._fields['Source'].setText(task.source)
        self._show_dates(task)
        if task.is_torrent:
            self._fields['Uploaded / ratio'].setText(f'{human_size(task.uploaded)}  ({task.ratio:.2f})')
            self._fields['Peers'].setText(f'{_count(task.seeds, "seed")}, '
                                          f'{_count(max(0, task.connections - task.seeds), "peer")}')
        else:
            self._fields['Uploaded / ratio'].setText('—')
            self._fields['Peers'].setText(_count(task.connections, 'connection') if task.connections else '—')

        if task.thumbnail:
            self._thumb_url = task.thumbnail
            self._load_thumbnail()

        tab = self.tabText(self.currentIndex())
        if tab == 'Files':
            self._refresh_files(task)
        elif tab == 'Peers':
            self._refresh_peers(task)
        elif tab == 'Trackers':
            self._refresh_trackers(task)
        elif tab == 'Log':
            self._refresh_log(task)

    def _show_dates(self, task) -> None:
        """In the list's own words."""
        self._fields['Added'].setText(plain_date(task.added_at) or '—')
        self._fields['Completed'].setText(plain_date(task.completed_at) or '—')

    def new_day(self) -> None:
        """"Today" is "Yesterday" after midnight. Nothing is painted unless the words change."""
        task = self.engine.store.get(self.task_id) if self.task_id else None
        if task is not None:
            self._show_dates(task)

    def _thumb_box(self) -> tuple:
        return thumbs.box(192, 108, thumbs.FIT, self.devicePixelRatioF())

    def _load_thumbnail(self):
        place = self._thumb_box()
        pixmap = thumbs.loader().request(self._thumb_url, None, place, owner=id(self))
        if pixmap is not None:
            self._on_thumb(self._thumb_url, place, pixmap)

    def _on_thumb(self, url: str, place: tuple, pixmap: QPixmap):
        if url == self._thumb_url and place == self._thumb_box() and not pixmap.isNull():
            self.thumb.setPixmap(thumbs.sized(pixmap, 192, 108, self.devicePixelRatioF()))
            self.thumb.show()

    def event(self, event):
        # In a text box or list here, the keys that act on the downloads (Delete, Ctrl+A) are the box's own.
        if event.type() == QEvent.ShortcutOverride \
                and isinstance(QApplication.focusWidget(), (QLineEdit, QAbstractScrollArea)) \
                and (event.key() == Qt.Key_Delete or event.matches(QKeySequence.SelectAll)):
            event.accept()
            return True
        handled = super().event(event)
        if event.type() == QEvent.DevicePixelRatioChange and self._thumb_url:
            self._load_thumbnail()
        return handled

    def _refresh_files(self, task):
        def show(files):
            if self.engine.store.get(self.task_id) is not task:
                return
            self.files_tree.clear()
            for entry in files or []:
                length = int(entry.get('length') or 0)
                done = int(entry.get('completedLength') or 0)
                item = QTreeWidgetItem(self.files_tree)
                item.setText(0, os.path.basename(entry.get('path') or '') or entry.get('path', ''))
                item.setToolTip(0, entry.get('path', ''))
                item.setText(1, human_size(length))
                item.setText(2, human_size(done))
                item.setText(3, f'{(done / length * 100) if length else 0:.1f}%')
                if entry.get('selected') == 'false':
                    item.setForeground(0, Qt.gray)
                    item.setText(3, 'skipped')
                for column in (1, 2, 3):
                    item.setTextAlignment(column, int(Qt.AlignRight | Qt.AlignVCenter))
            if not files and task.file_path:
                item = QTreeWidgetItem(self.files_tree)
                item.setText(0, os.path.basename(task.file_path))
                item.setText(1, human_size(task.total))
                item.setText(2, human_size(task.done))
                item.setText(3, '100%' if task.state == State.COMPLETED else '')

        if task.gid:
            self.engine.fetch_files(task, show)
        else:
            show([])

    def _refresh_peers(self, task):
        if not task.is_torrent:
            self.peers_tree.clear()
            return

        def show(peers):
            if self.engine.store.get(self.task_id) is not task:
                return
            self.peers_tree.clear()
            for peer in peers or []:
                bitfield = peer.get('bitfield') or ''
                bits = bin(int(bitfield, 16)).count('1') if bitfield else 0
                total_bits = len(bitfield) * 4 or 1
                item = QTreeWidgetItem(self.peers_tree)
                item.setText(0, f'{peer.get("ip", "")}:{peer.get("port", "")}')
                item.setText(1, peer_client(peer.get('peerId', '')))
                item.setText(2, '100%' if peer.get('seeder') == 'true'
                             else f'{bits / total_bits * 100:.0f}%')
                item.setText(3, human_speed(int(peer.get('downloadSpeed') or 0)))
                item.setText(4, human_speed(int(peer.get('uploadSpeed') or 0)))
                flags = []
                if peer.get('seeder') == 'true':
                    flags.append('seed')
                if peer.get('amChoking') == 'true':
                    flags.append('choking')
                if peer.get('peerChoking') == 'true':
                    flags.append('choked')
                item.setText(5, ', '.join(flags))

        self.engine.fetch_peers(task, show)

    def _refresh_trackers(self, task):
        if not task.is_torrent:
            self.trackers_tree.clear()
            return

        def show(status):
            if self.engine.store.get(self.task_id) is not task:
                return
            self.trackers_tree.clear()
            announce = (status.get('bittorrent') or {}).get('announceList') or []
            for tier in announce:
                for url in (tier if isinstance(tier, list) else [tier]):
                    QTreeWidgetItem(self.trackers_tree, [url])
            if not announce:
                QTreeWidgetItem(self.trackers_tree, ['No trackers (DHT / peer exchange only)'])

        self.engine.fetch_status(task, ['bittorrent'], show)

    def _refresh_log(self, task):
        text = '\n'.join(task.log[-300:])
        if not text and task.kind != KIND_MEDIA:
            text = 'No messages for this download.'
        if self.log_view.toPlainText() != text:
            scrollbar = self.log_view.verticalScrollBar()
            at_end = scrollbar.value() >= scrollbar.maximum() - 4
            self.log_view.setPlainText(text)
            if at_end:
                scrollbar.setValue(scrollbar.maximum())
