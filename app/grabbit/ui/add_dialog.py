"""The 'paste a link' dialog: analyses links and shows what will be downloaded."""

import os
import urllib.parse

from PySide6.QtCore import QEvent, QObject, QRunnable, Qt, QThreadPool, QTimer, Signal
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFileDialog,
                               QFrame, QHBoxLayout, QLabel, QLineEdit, QPlainTextEdit,
                               QPushButton, QScrollArea, QSizePolicy, QToolButton, QVBoxLayout,
                               QWidget)

from .. import analyze as analyze_mod
from .. import choices, gifs
from ..frames import IMAGE_TYPES
from ..torrentmeta import parse_torrent
from ..util import extract_links, host_of, human_size, site_name
from . import icons, preview, suitesettings, theme, thumbs
from .framepicker import FramePicker
from .gifpicker import GifPicker
from .gallery import GalleryGrid, PreviewDialog

THUMB_W, THUMB_H = 128, 72


def quality_options(heights) -> list:
    """One menu for every item of a playlist or a post at once."""
    options = [('best', 'Best available')]
    for height in sorted({h for h in (heights or []) if h}, reverse=True)[:8]:
        options.append((str(height), f'{height}p'))
    options += [(f'audio_{value}', f'Audio only ({label})')
                for value, label in choices.AUDIO_FORMATS]
    options.append(('gif', 'Animated GIF'))
    return options


class _AnalyzeSignals(QObject):
    done = Signal(str, object)


class _AnalyzeJob(QRunnable):
    def __init__(self, url, settings, signals):
        super().__init__()
        self.url, self.settings, self.signals = url, settings, signals

    def run(self):
        try:
            result = analyze_mod.analyze(self.url, self.settings)
        except Exception as exc:                      # never let a worker die silently
            result = analyze_mod.Analysis(url=self.url, kind=analyze_mod.KIND_ERROR,
                                          error=f'Could not read that link: {exc}')
        self.signals.done.emit(self.url, result)


# --------------------------------------------------------------------------- cards

class LinkCard(QFrame):
    removed = Signal(object)
    changed = Signal()

    def __init__(self, url: str, parent=None):
        super().__init__(parent)
        self.url = url
        self._thumb_url, self._thumb_headers = '', None
        self.setObjectName('Card')
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Maximum)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(12, 12, 12, 12)
        outer.setSpacing(8)

        header = QHBoxLayout()
        header.setSpacing(12)
        self.thumb = theme.Label()
        self.thumb.setFixedSize(THUMB_W, THUMB_H)
        self.thumb.setScaledContents(False)
        self.thumb.setAlignment(Qt.AlignCenter)
        self.thumb.setStyleSheet('border-radius: 6px;')
        header.addWidget(self.thumb, 0, Qt.AlignTop)

        text_column = QVBoxLayout()
        text_column.setSpacing(4)                   # the title and its line: a pair
        self.title = theme.Label(url)
        self.title.setObjectName('CardTitle')
        self.title.setFont(theme.serif(13))
        self.title.setWordWrap(True)
        self.subtitle = theme.Label()
        self.subtitle.setObjectName('Muted')
        self.subtitle.setWordWrap(True)
        text_column.addWidget(self.title)
        text_column.addWidget(self.subtitle)
        header.addLayout(text_column, 1)

        close_button = QToolButton()
        close_button.setIcon(icons.icon('close', icons.theme_color('dim'), 16))
        close_button.setAutoRaise(True)
        close_button.setToolTip('Remove this link')
        close_button.clicked.connect(lambda: self.removed.emit(self))
        header.addWidget(close_button, 0, Qt.AlignTop)

        outer.addLayout(header)
        self.body = QVBoxLayout()
        self.body.setSpacing(8)
        outer.addLayout(self.body)

    def set_thumbnail(self, url: str, headers: dict | None = None):
        if not url:
            self.thumb.setPixmap(QPixmap())
            self.thumb.hide()
            return
        if not self._thumb_url:
            thumbs.loader().ready.connect(self._on_thumb)
        self._thumb_url, self._thumb_headers = url, headers
        self._load_thumbnail()

    def _thumb_box(self) -> tuple:
        return thumbs.box(THUMB_W, THUMB_H, thumbs.CARD, self.devicePixelRatioF())

    def _load_thumbnail(self):
        place = self._thumb_box()
        pixmap = thumbs.loader().request(self._thumb_url, self._thumb_headers, place, owner=id(self))
        if pixmap is not None:
            self._on_thumb(self._thumb_url, place, pixmap)

    def _on_thumb(self, url: str, place: tuple, pixmap: QPixmap):
        if url != self._thumb_url or place != self._thumb_box():
            return
        if pixmap.isNull():
            self.thumb.hide()
            return
        self.thumb.setPixmap(thumbs.sized(pixmap, THUMB_W, THUMB_H, self.devicePixelRatioF(),
                                          Qt.KeepAspectRatioByExpanding))

    def event(self, event):
        handled = super().event(event)
        if event.type() == QEvent.DevicePixelRatioChange and self._thumb_url:
            self._load_thumbnail()
        return handled

    def shutdown(self):
        """The card is going, or the window is: stop what was loading for it."""
        thumbs.loader().cancel(id(self))

    def requests(self) -> list:
        return []

    def count(self) -> int:
        return len(self.requests())


class LoadingCard(LinkCard):
    def __init__(self, url, parent=None):
        super().__init__(url, parent)
        self.title.setText(url)
        self.subtitle.setText('Looking at this link…')
        self.thumb.hide()
        self.body.addWidget(suitesettings.Shimmer(rows=1, row_height=64))     # where its formats will be


class ErrorCard(LinkCard):
    def __init__(self, url, message, allow_direct=False, parent=None):
        super().__init__(url, parent)
        self.title.setText(url)
        self.subtitle.setText(message)
        self.thumb.setPixmap(icons.icon('error', '#e5484d', 40).pixmap(40, 40))
        self._direct = False
        if allow_direct:
            button = QPushButton('Download the file anyway')
            button.clicked.connect(self._enable_direct)
            self.body.addWidget(button, 0, Qt.AlignLeft)
            self._button = button

    def _enable_direct(self):
        self._direct = True
        self._button.setEnabled(False)
        self._button.setText('Downloads as a file')
        self.changed.emit()

    def requests(self):
        if self._direct:
            return [{'type': 'file', 'url': self.url, 'name': analyze_mod.name_from_url(self.url)}]
        return []


class FileCard(LinkCard):
    def __init__(self, analysis, parent=None):
        super().__init__(analysis.url, parent)
        self.analysis = analysis
        self.title.setText(analysis.filename or analysis.url)
        bits = [analysis.content_type or 'file']
        if analysis.filesize:
            bits.append(human_size(analysis.filesize))
        bits.append(site_name(analysis.url) or host_of(analysis.url))
        self.subtitle.setText('   ·   '.join(b for b in bits if b))
        self.thumb.setPixmap(icons.icon('file', icons.theme_color('dim'), 40).pixmap(40, 40))

        row = QHBoxLayout()
        self.name_label = theme.Label('Save as')
        row.addWidget(self.name_label)
        self.name_edit = QLineEdit(analysis.filename or 'download')
        row.addWidget(self.name_edit, 1)
        self.body.addLayout(row)
        if analysis.hint:
            hint = theme.Label(analysis.hint)
            hint.setObjectName('Muted')
            hint.setWordWrap(True)
            self.body.addWidget(hint)

    def requests(self):
        return [{'type': 'file', 'url': self.url, 'name': self.name_edit.text().strip()}]


class GifCard(FileCard):
    """A GIF: saved whole, as the one frame chosen, or as every frame
    (grabbit.gifs). Either a link to the GIF itself, or a page whose one
    picture is a GIF (Tenor's, say): then `item` is that picture, and the
    card stays the page's."""

    SAVES = [('gif', 'The GIF'), ('frame', 'One frame'), ('all', 'Every frame')]

    def __init__(self, analysis, settings, item=None, parent=None):
        self.item = item
        self.gif_url = item.direct_url if item else analysis.url
        self.headers = dict(item.headers or {}) if item else {}
        if item:
            page = analysis
            analysis = analyze_mod.Analysis(
                url=page.url, filename=item.filename or analyze_mod.name_from_url(item.direct_url),
                content_type='image/gif', filesize=item.filesize or 0)
        super().__init__(analysis, parent)
        self.settings = settings
        if item:
            self.probe = page.probe
            self.title.setText(page.probe.title or self.analysis.filename)
            size = f'{item.width}×{item.height}' if item.width and item.height else ''
            self.subtitle.setText('   ·   '.join(b for b in ('GIF', size, page.probe.site
                                                              or site_name(page.url)) if b))
        self.set_thumbnail(item.thumbnail if item and item.thumbnail else self.gif_url, self.headers)
        row = QHBoxLayout()
        self.save = MediaCard._menu(row, 'Save')
        self.format = MediaCard._menu(row, 'Format')
        row.addStretch(1)
        for value, label in self.SAVES:
            self.save.addItem(label, value)
        for value, label in IMAGE_TYPES:
            self.format.addItem(label, value)
        MediaCard._select(self.format, settings.frame_format)
        self.body.insertLayout(0, row)
        self.where = theme.Label()
        self.where.setObjectName('Muted')
        self.where.setWordWrap(True)
        self.body.addWidget(self.where)
        self.picker = None              # made the first time one frame is asked for
        self.save.currentIndexChanged.connect(self._save_changed)
        self.format.currentIndexChanged.connect(lambda _: self.changed.emit())
        self.name_edit.textChanged.connect(self._show_where)
        self._save_changed()

    @property
    def stem(self) -> str:
        return os.path.splitext(self.name_edit.text().strip() or self.analysis.filename)[0]

    def _save_changed(self, *_):
        save = self.save.currentData()
        self.format.setEnabled(save != 'gif')
        self.name_label.setText('Save as' if save == 'gif' else 'Name')
        if save == 'frame' and self.picker is None:
            self.picker = GifPicker(self.gif_url, self.headers)
            self.body.addWidget(self.picker)
        if self.picker is not None:
            self.picker.setVisible(save == 'frame')
            if save == 'frame':
                self.picker.fetch()
        self._show_where()
        self.changed.emit()

    def _show_where(self, *_):
        every = self.save.currentData() == 'all'
        self.where.setText(f'Into a folder named “{gifs.folder_name(self.stem)}”' if every else '')
        self.where.setVisible(every)

    def requests(self):
        save = self.save.currentData()
        if save == 'gif':
            if self.item:                           # as the page's picture always was
                return [{'type': 'image', 'item': self.item, 'probe': self.probe}]
            return super().requests()
        request = {'type': 'gif_frames', 'url': self.gif_url, 'title': self.stem,
                   'which': gifs.ALL if save == 'all' else (self.picker.at if self.picker else 0),
                   'frame_format': self.format.currentData()}
        if self.headers:
            request['headers'] = self.headers
        return [request]


class MagnetCard(LinkCard):
    def __init__(self, analysis, settings, parent=None):
        super().__init__(analysis.url, parent)
        self.analysis = analysis
        info = analysis.magnet or {}
        self.title.setText(info.get('name') or 'Magnet link')
        self.subtitle.setText(f'BitTorrent · {info.get("info_hash", "")[:16]}…')
        self.thumb.setPixmap(icons.icon('magnet', icons.theme_color('accent'), 40).pixmap(40, 40))
        note = theme.Label('Files can be chosen once the file list arrives.' if settings.show_torrent_dialog
                           else 'Every file downloads once the file list arrives.')
        note.setObjectName('Muted')
        note.setWordWrap(True)
        self.body.addWidget(note)

    def requests(self):
        return [{'type': 'magnet', 'url': self.url}]


class TorrentCard(LinkCard):
    def __init__(self, analysis, parent=None):
        super().__init__(analysis.url, parent)
        self.analysis = analysis
        self.meta = analysis.torrent_info
        self.selected = None      # None = every file
        self.title.setText(self.meta.name or 'Torrent')
        self.thumb.setPixmap(icons.icon('magnet', icons.theme_color('accent'), 40).pixmap(40, 40))

        row = QHBoxLayout()
        self.summary = theme.Label()
        self.summary.setObjectName('Muted')
        row.addWidget(self.summary, 1)
        choose = QPushButton('Choose files…')
        choose.clicked.connect(self._choose)
        row.addWidget(choose, 0)
        self.body.addLayout(row)
        self._update_summary()

    def _update_summary(self):
        files = self.meta.files
        if self.selected is None:
            size, count = self.meta.total_size, len(files)
        else:
            chosen = set(self.selected)
            size = sum(f.length for f in files if f.index in chosen)
            count = len(chosen)
        self.summary.setText(f'{count} of {len(files)} file(s) · {human_size(size)}')

    def _choose(self):
        from .torrent_dialog import TorrentFilesDialog
        dialog = TorrentFilesDialog(self.meta, self.selected, parent=self)
        if dialog.exec() == QDialog.Accepted:
            self.selected = dialog.selected_indexes()
            self._update_summary()
            self.changed.emit()
        dialog.deleteLater()

    def requests(self):
        if self.selected is not None and not self.selected:
            return []
        return [{'type': 'torrent', 'data': self.analysis.torrent_data,
                 'selected': self.selected, 'source': self.url}]


class MetalinkCard(LinkCard):
    """A metalink: one or more files, each with mirrors and a checksum."""

    def __init__(self, analysis, parent=None):
        super().__init__(analysis.url, parent)
        self.files = analysis.metalink_files
        total = sum(f.size for f in self.files)
        mirrors = sum(len(f.urls) for f in self.files)
        checked = sum(1 for f in self.files if f.checksum)
        self.title.setText(self.files[0].name if len(self.files) == 1
                           else f'Metalink — {len(self.files)} files')
        bits = [f'{len(self.files)} file' + ('s' if len(self.files) != 1 else ''),
                human_size(total) if total else '',
                f'{mirrors} mirror' + ('s' if mirrors != 1 else '')]
        if checked:
            bits.append(f'{checked} with checksums')
        self.subtitle.setText('   ·   '.join(b for b in bits if b))
        self.thumb.setPixmap(icons.icon('file', icons.theme_color('accent'), 40).pixmap(40, 40))

        names = ', '.join(f.name for f in self.files[:6])
        if len(self.files) > 6:
            names += f', … and {len(self.files) - 6} more'
        listing = theme.Label(names)
        listing.setObjectName('Muted')
        listing.setWordWrap(True)
        self.body.addWidget(listing)

    def requests(self):
        return [{'type': 'file', 'url': entry.urls[0], 'urls': entry.urls,
                 'name': entry.name, 'checksum': entry.checksum} for entry in self.files]


class MediaCard(LinkCard):
    """A single video or sound, and what to save it as: its type, then its
    format, then its quality - each offering only what the one before it
    allows and what the source has (grabbit.choices). A track with nothing
    to see is offered as audio alone."""

    def __init__(self, analysis, settings, parent=None):
        super().__init__(analysis.url, parent)
        self.analysis = analysis
        self.probe = analysis.probe
        self.item = self.probe.items[0]
        self.settings = settings
        self.source = choices.source_of(self.item, live=self.probe.is_live)

        self.title.setText(self.probe.title or analysis.url)
        bits = [self.probe.site or site_name(analysis.url)]
        if self.probe.uploader:
            bits.append(self.probe.uploader)
        if self.item.duration:
            from ..util import human_duration
            bits.append(human_duration(self.item.duration))
        if self.probe.is_live:
            bits.append('LIVE')
        self.subtitle.setText('   ·   '.join(b for b in bits if b))
        self.set_thumbnail(self.item.thumbnail or self.probe.thumbnail, self.item.headers)

        row = QHBoxLayout()
        self.kind = self._menu(row, 'Type')
        self.format = self._menu(row, 'Format')
        self.quality = self._menu(row, 'Quality')
        row.addStretch(1)

        self.preview_button = QPushButton('Watch')
        self.preview_button.setIcon(icons.icon('play', icons.theme_color('accent'), 16))
        self.preview_button.setToolTip('Preview the video in a player')
        self.preview_button.clicked.connect(self._watch)
        row.addWidget(self.preview_button)
        self.body.addLayout(row)
        self.frame_picker = None        # made the first time a still is asked for
        self._quality_kind = None       # the type the quality menu was filled for

        # Starting from the default in Settings, where the source allows it.
        self._wanted = choices.remembered(settings.video_quality, settings.video_container)
        for value, label in choices.types(self.source):
            self.kind.addItem(label, value)
        self._select(self.kind, choices.first_type(self.source, self._wanted[0]))
        self.kind.currentIndexChanged.connect(self._kind_changed)
        self.format.currentIndexChanged.connect(self._format_changed)
        self.quality.currentIndexChanged.connect(lambda _: self.changed.emit())
        self._kind_changed()

    @staticmethod
    def _menu(row, label: str) -> QComboBox:
        row.addWidget(theme.Label(label))
        menu = QComboBox()
        menu.setSizeAdjustPolicy(QComboBox.AdjustToContents)
        row.addWidget(menu)
        row.addSpacing(12)
        return menu

    @staticmethod
    def _select(menu: QComboBox, value):
        index = menu.findData(value)
        menu.setCurrentIndex(index if index >= 0 else 0)

    def _kind_changed(self, *_):
        kind = self.kind.currentData()
        self.format.blockSignals(True)
        self.format.clear()
        for value, label in choices.formats(kind, self.source):
            self.format.addItem(label, value)
        self._select(self.format, self._wanted[1] if kind == self._wanted[0] else None)
        self.format.blockSignals(False)
        self.format.setEnabled(self.format.count() > 1)      # a GIF is a GIF
        self._format_changed()

    def _format_changed(self, *_):
        kind, fmt = self.kind.currentData(), self.format.currentData()
        # The quality already chosen stays, where the new format has it too.
        kept = self.quality.currentData() if self._quality_kind == kind else None
        self._quality_kind = kind
        self.quality.blockSignals(True)
        self.quality.clear()
        for value, label in choices.qualities(kind, fmt, self.source,
                                              gif_width=self.settings.gif_width,
                                              fps=self.settings.gif_fps):
            self.quality.addItem(label, value)
        if kept is not None and self.quality.findData(kept) >= 0:
            self._select(self.quality, kept)
        elif kind == 'video':
            self._select(self.quality, self.settings.video_quality)
        elif kind == 'gif':
            self._select(self.quality, str(self.settings.gif_width))
        self.quality.blockSignals(False)
        self.quality.setEnabled(self.quality.count() > 1)
        self._show_frame_picker(kind == 'image')
        self.changed.emit()

    def _show_frame_picker(self, still: bool):
        """A still needs its moment chosen: a slider along the video."""
        if still and self.frame_picker is None:
            self.frame_picker = FramePicker(self.item.url or self.url, self.settings,
                                            self.item.duration or 0)
            self.body.addWidget(self.frame_picker)
        if self.frame_picker is not None:
            self.frame_picker.setVisible(still)
            if still:
                self.frame_picker.fetch()

    def shutdown(self):
        super().shutdown()
        if self.frame_picker is not None:
            self.frame_picker.stop()

    def _watch(self):
        def state(busy, message):
            self.preview_button.setEnabled(not busy)
            self.preview_button.setText(message or 'Watch')

        preview.play_link(self.item.url or self.url, self.settings, self, state)

    def requests(self):
        kind, fmt = self.kind.currentData(), self.format.currentData()
        chosen = choices.choice(kind, fmt, self.quality.currentData() or '', self.source)
        request = {'type': 'media', 'item': self.item, 'probe': self.probe,
                   'quality': chosen.pop('quality'),
                   'container': chosen.pop('container', self.settings.video_container)}
        if kind == 'image' and self.frame_picker is not None:
            request['frame_at'] = self.frame_picker.at
            request['frame_format'] = chosen.pop('frame_format')
        request['options'] = chosen
        return [request]


class GalleryCard(LinkCard):
    """Carousel / slideshow / playlist: pick which items to download."""

    def __init__(self, analysis, settings, parent=None):
        super().__init__(analysis.url, parent)
        self.analysis = analysis
        self.probe = analysis.probe
        self.settings = settings

        self.title.setText(self.probe.title or analysis.url)
        self.set_thumbnail(self.probe.thumbnail, self.probe.items[0].headers if self.probe.items else None)
        if analysis.hint:
            hint = theme.Label(analysis.hint)
            hint.setObjectName('Muted')
            hint.setWordWrap(True)
            self.body.addWidget(hint)

        self.grid = GalleryGrid()
        self.grid.set_items(self.probe.items)
        self.grid.selection_changed.connect(self._update_counts)
        self.grid.preview_requested.connect(self._preview)
        self.body.addWidget(self.grid)

        row = QHBoxLayout()
        select_all = QPushButton('Select all')
        select_none = QPushButton('Select none')
        select_all.clicked.connect(lambda: self.grid.set_all(True))
        select_none.clicked.connect(lambda: self.grid.set_all(False))
        row.addWidget(select_all)
        row.addWidget(select_none)
        row.addStretch(1)

        self.has_video = any(i.kind == 'video' for i in self.probe.items)
        if self.has_video:
            row.addWidget(theme.Label('Video quality'))
            self.quality = QComboBox()
            heights = sorted({h for i in self.probe.items for h in (i.heights or [])}, reverse=True)
            for value, label in quality_options(heights):
                self.quality.addItem(label, value)
            index = self.quality.findData(settings.video_quality)
            self.quality.setCurrentIndex(index if index >= 0 else 0)
            row.addWidget(self.quality)
        else:
            self.quality = None
        self.body.addLayout(row)
        self._update_counts()

    def shutdown(self):
        super().shutdown()
        self.grid.shutdown()

    def _update_counts(self):
        items = self.probe.items
        chosen = self.grid.selected_items()
        # A file a gallery fetches directly is 'image' to the engine, whatever it holds.
        kinds = [i.group or i.kind for i in items]
        photos, videos, audio, files = (kinds.count(k) for k in ('image', 'video', 'audio', 'file'))
        parts = [self.probe.site or site_name(self.url)]
        if self.probe.uploader:
            parts.append(self.probe.uploader)
        inventory = []
        if photos:
            inventory.append(f'{photos} photo' + ('s' if photos != 1 else ''))
        if videos:
            inventory.append(f'{videos} video' + ('s' if videos != 1 else ''))
        if audio:
            inventory.append(f'{audio} audio track' + ('s' if audio != 1 else ''))
        if files:
            inventory.append(f'{files} file' + ('s' if files != 1 else ''))
        parts.append(', '.join(inventory))
        parts.append(f'{len(chosen)} selected')
        self.subtitle.setText('   ·   '.join(p for p in parts if p))
        self.changed.emit()

    def _preview(self, row: int):
        items = self.probe.items
        checked = [self.grid.is_checked(i) for i in range(len(items))]
        dialog = PreviewDialog(items, row, checked, parent=self)
        dialog.exec()
        for index, value in enumerate(dialog.checked):
            self.grid.toggle(index, value)
        dialog.deleteLater()

    def requests(self):
        result = []
        quality = self.quality.currentData() if self.quality else self.settings.video_quality
        for item in self.grid.selected_items():
            if item.kind == 'image' or (item.kind == 'audio' and item.direct_url):
                result.append({'type': 'image', 'item': item, 'probe': self.probe})
            else:
                result.append({'type': 'media', 'item': item, 'probe': self.probe,
                               'quality': quality, 'container': self.settings.video_container})
        return result


# --------------------------------------------------------------------------- dialog

class AddDialog(QDialog):
    def __init__(self, settings, parent=None, text: str = ''):
        super().__init__(parent)
        theme.frost(self)
        self._closed = False
        self.settings = settings
        self.requests: list = []
        self.start_now = True
        self.save_dir = settings.download_dir
        self._cards: dict = {}
        self._local_files: set[str] = set()
        self._pool = QThreadPool(self)
        self._pool.setMaxThreadCount(4)
        self._signals = _AnalyzeSignals(self)
        self._signals.done.connect(self._on_analyzed)

        self.setWindowTitle('Add downloads')
        self.setMinimumSize(760, 560)
        self.resize(880, 680)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 24, 24, 24)
        layout.setSpacing(16)

        prompt = theme.Label('Links, one per line')
        layout.addWidget(prompt)

        # The box has the room until there are cards to show, so no empty list needs a line
        # saying what will appear in it (_show_cards).
        self.input = QPlainTextEdit()
        self.input.setPlaceholderText('https://www.youtube.com/watch?v=…\n'
                                      'https://www.instagram.com/p/…\nmagnet:?xt=urn:btih:…\n'
                                      'or a link to any file or .torrent')
        self.input.textChanged.connect(self._schedule_analysis)
        self.input.document().contentsChange.connect(self._typed)
        layout.addWidget(self.input, 1)

        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        container = QWidget()
        self.card_layout = QVBoxLayout(container)
        self.card_layout.setContentsMargins(0, 0, 8, 0)      # right: room for the scroll bar
        self.card_layout.setSpacing(16)
        self.card_layout.addStretch(1)
        self.scroll.setWidget(container)
        layout.addWidget(self.scroll, 1)
        self._show_cards(False)

        folder_row = QHBoxLayout()
        folder_row.addWidget(theme.Label('Save to'))
        self.folder = QComboBox()
        self.folder.setEditable(True)
        folders = [settings.download_dir, *[d for d in settings.recent_dirs
                                            if os.path.normcase(d) != os.path.normcase(settings.download_dir)]]
        self.folder.addItems(folders)
        folder_row.addWidget(self.folder, 1)
        browse = QPushButton('Browse…')
        browse.clicked.connect(self._browse)
        folder_row.addWidget(browse)
        layout.addLayout(folder_row)

        bottom = QHBoxLayout()
        self.start_check = QCheckBox('Start immediately')
        self.start_check.setChecked(True)
        bottom.addWidget(self.start_check)
        bottom.addStretch(1)
        self.buttons = QDialogButtonBox(QDialogButtonBox.Cancel)
        self.download_button = self.buttons.addButton('Download', QDialogButtonBox.AcceptRole)
        self.download_button.setEnabled(False)
        self.buttons.accepted.connect(self._accept)
        self.buttons.rejected.connect(self.reject)
        bottom.addWidget(self.buttons)
        layout.addLayout(bottom)

        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(500)
        self._timer.timeout.connect(self._analyze_new_links)

        if text:
            self.input.setPlainText(text)
            self._analyze_now()         # it opens as it will look, not as a box that jumps half a second in

    # ------------------------------------------------------------- analysis
    def _schedule_analysis(self):
        self._timer.start()

    def _typed(self, _position: int, _removed: int, added: int) -> None:
        """A link pasted or dropped in is looked at straight away; only typing waits for a pause."""
        if added > 1:
            QTimer.singleShot(0, self, self._analyze_now)

    def _analyze_now(self) -> None:
        self._timer.stop()
        self._analyze_new_links()

    def _analyze_new_links(self):
        if self._closed:
            return
        links = extract_links(self.input.toPlainText())
        for url in links:
            if url in self._cards:
                continue
            card = LoadingCard(url)
            self._add_card(url, card)
            self._pool.start(_AnalyzeJob(url, self.settings, self._signals))
        for url in list(self._cards):
            if url not in links and url not in self._local_files:
                self._drop_card(url)

    def add_torrent_file(self, path: str):
        """Used when a .torrent file is dropped onto the main window."""
        try:
            with open(path, 'rb') as source:
                data = source.read()
            analysis = analyze_mod.Analysis(url=path, kind=analyze_mod.KIND_TORRENT,
                                            torrent_data=data, torrent_info=parse_torrent(data))
            analysis.title = analysis.torrent_info.name
        except Exception as exc:
            analysis = analyze_mod.Analysis(url=path, kind=analyze_mod.KIND_ERROR,
                                            error=f'Could not read that torrent: {exc}')
        self._local_files.add(path)
        self._add_card(path, self._card_for(analysis))
        self._update_state()

    def _add_card(self, url: str, card: LinkCard):
        # One frame from the old look to the new: a card taken out is hidden at once (not left
        # on screen, link and all, until it is deleted), and nothing paints halfway through.
        self.setUpdatesEnabled(False)
        try:
            old = self._cards.get(url)
            index = self.card_layout.count() - 1
            if old is not None:
                index = self.card_layout.indexOf(old)       # the finished card takes its place
                old.shutdown()
                old.hide()
                self.card_layout.removeWidget(old)
                old.deleteLater()
            self._cards[url] = card
            card.removed.connect(lambda c=card: self._drop_card(c.url))
            card.changed.connect(self._update_state)
            self.card_layout.insertWidget(index, card)
            self._show_cards(True)
            self._update_state()
        finally:
            self.setUpdatesEnabled(True)

    def _show_cards(self, shown: bool) -> None:
        """With cards, the box keeps four lines and the cards take the rest; without, the box does."""
        self.scroll.setVisible(shown)
        self.input.setMaximumHeight(96 if shown else 16777215)      # (QWIDGETSIZE_MAX)
        self.layout().setStretchFactor(self.input, 0 if shown else 1)

    def _drop_card(self, url: str):
        self.setUpdatesEnabled(False)
        try:
            self._local_files.discard(url)
            card = self._cards.pop(url, None)
            if card is not None:
                card.shutdown()
                card.hide()
                self.card_layout.removeWidget(card)
                card.deleteLater()
            self._show_cards(bool(self._cards))
            self._update_state()
        finally:
            self.setUpdatesEnabled(True)

    def _on_analyzed(self, url: str, analysis):
        if self._closed or url not in self._cards:
            return
        self._add_card(url, self._card_for(analysis))

    def _card_for(self, analysis) -> LinkCard:
        kind = analysis.kind
        if kind == analyze_mod.KIND_MAGNET:
            return MagnetCard(analysis, self.settings)
        if kind == analyze_mod.KIND_TORRENT:
            return TorrentCard(analysis)
        if kind == analyze_mod.KIND_METALINK:
            return MetalinkCard(analysis)
        if kind == analyze_mod.KIND_MEDIA:
            return MediaCard(analysis, self.settings)
        if kind in (analyze_mod.KIND_GALLERY, analyze_mod.KIND_PLAYLIST):
            items = analysis.probe.items if analysis.probe else []
            if (kind == analyze_mod.KIND_GALLERY and len(items) == 1 and items[0].kind == 'image'
                    and items[0].direct_url and gifs.is_gif(
                        'image/gif' if (items[0].ext or '').lower() == 'gif' else '',
                        urllib.parse.urlparse(items[0].direct_url).path)):
                return GifCard(analysis, self.settings, item=items[0])     # a page of one GIF
            return GalleryCard(analysis, self.settings)
        if kind == analyze_mod.KIND_FILE:
            if gifs.is_gif(analysis.content_type, analysis.filename):
                return GifCard(analysis, self.settings)
            card = FileCard(analysis)
            if analysis.content_type.startswith('image/'):
                card.set_thumbnail(analysis.url)
            return card
        return ErrorCard(analysis.url, analysis.error or 'This link could not be read.',
                         allow_direct=analysis.url.lower().startswith(('http://', 'https://'))
                         and not analysis.robot)        # it would save the robot check

    def _update_state(self):
        total = sum(card.count() for card in self._cards.values())
        self.download_button.setEnabled(total > 0)
        self.download_button.setText(f'Download ({total})' if total else 'Download')

    def _browse(self):
        folder = QFileDialog.getExistingDirectory(self, 'Save downloads to', self.folder.currentText())
        if folder:
            if self.folder.findText(folder) < 0:
                self.folder.insertItem(0, folder)
            self.folder.setCurrentText(folder)

    def _accept(self):
        self.requests = [request for card in self._cards.values() for request in card.requests()]
        for request in self.requests:
            if request.get('frame_format'):
                self.settings.frame_format = request['frame_format']
        self.save_dir = self.folder.currentText().strip() or self.settings.download_dir
        self.start_now = self.start_check.isChecked()
        self.accept()

    def done(self, result):
        # Frames still being read for a picker have nowhere to go any more.
        self._closed = True
        self._timer.stop()
        self._pool.clear()
        for card in self._cards.values():
            card.shutdown()
        super().done(result)

    def dispose(self):
        """Free the window once whoever opened it has read its answers - and once nothing
        is still at work for it: destroying the pool would hold the app until a link being
        read was done, and a preview being looked up still has to open."""
        self._closed = True
        self._pool.clear()
        if self._pool.activeThreadCount() or self.findChildren(preview.Lookup):
            QTimer.singleShot(500, self, self.dispose)
        else:
            self.deleteLater()
