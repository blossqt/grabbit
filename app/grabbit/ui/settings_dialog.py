"""Grabbit's settings, laid out as every suite app's are (suitesettings.py)."""

import os

from PySide6.QtCore import QEvent, Qt, Signal
from PySide6.QtWidgets import (QAbstractSpinBox, QComboBox, QDialog, QDoubleSpinBox, QFileDialog,
                               QHBoxLayout, QLineEdit, QPlainTextEdit, QPushButton, QScrollArea,
                               QSpinBox)

from .. import APP_NAME, APP_VERSION, associations
from ..paths import data_dir, find_tool
from ..settings import COOKIE_BROWSERS, VIDEO_QUALITIES, Settings
from . import icons, suitesettings, theme
from .suitesettings import form, label, note, section, switch


# What the engine only reads when it starts: saved at once, in force from Grabbit's next start.
RESTART_KEYS = ('bt_port', 'enable_dht', 'enable_pex', 'enable_lpd', 'require_encryption',
                'seed_after_download', 'seed_ratio', 'seed_time_minutes', 'max_peers',
                'extra_trackers', 'proxy', 'user_agent', 'aria2_extra_options', 'ipv6_mode')


NEXT_START = 'Changes here apply the next time Grabbit starts.'


def restart_values(settings) -> tuple:
    """Those as the engine reads them, so a blank line more or less is no difference."""
    def read(key):
        value = getattr(settings, key)
        if key in ('extra_trackers', 'aria2_extra_options'):
            return tuple(line.strip() for line in value.splitlines() if line.strip())
        return value
    return tuple(read(key) for key in RESTART_KEYS)


class SettingsDialog(QDialog):
    """A page of the main window (MainWindow.open_settings), not a window of its own.
    No OK or Cancel: a change is saved as it is made, a box's on leaving it or on Enter."""

    changed = Signal(str)       # the name of a setting just saved, to be applied

    PAGES = [('download', 'Downloads'), ('magnet', 'BitTorrent'), ('video', 'Videos and photos'),
             ('gear', 'General'), ('wrench', 'Advanced')]

    def __init__(self, settings, parent=None, running=None):
        super().__init__(parent)
        # restart_values as the engine started with them
        self._running = restart_values(settings) if running is None else running
        self.setWindowFlags(Qt.Widget)          # a QDialog would be a window over its parent
        self.settings = settings
        self._fields = {}           # setting -> (its widget, read it, put a value in it)
        self._shown = {}            # setting -> what was last put there or saved from there
        self._boxes = []            # the settings typed into, saved on leaving the box
        self._putting = False
        self._left = False
        self.window_closing = False     # leaving because the window is: no staying then
        self.unsaved = ''               # why a box could not be saved on the way out
        frame = suitesettings.SettingsFrame(self, icons.render_app_icon(28))
        self.nav, self.pages = frame.nav, frame.pages
        self.setMinimumSize(0, 0)               # the main window sets its own size; the pages scroll
        # The main window's background is under it already: the card colour over that tinted it twice.
        theme.restyle(self, lambda: suitesettings.style() + 'QWidget#settings { background: transparent; }'
                      f'QLabel[waiting="true"] {{ color: {theme.ink()}; }}')
        pages = iter(self.PAGES)

        # ---------------------------------------------------------- downloads
        layout = frame.add(*next(pages))
        box_frame, box = section('Where')
        rows = form()
        row = QHBoxLayout()
        self.download_dir = QLineEdit(settings.download_dir)
        browse = QPushButton('Browse…')
        browse.clicked.connect(self._browse_dir)
        row.addWidget(self.download_dir, 1)
        row.addWidget(browse)
        rows.addRow(label('Save downloads to'), row)
        box.addLayout(rows)
        self.folder_problem = label('', suitesettings.SMALL, role='error', wrap=True)
        self.folder_problem.hide()
        box.addWidget(self.folder_problem)
        holder, self.site_subfolders = switch('Put downloads in a folder per site (YouTube, Instagram…)', '',
                                              settings.site_subfolders)
        box.addWidget(holder)
        layout.addWidget(box_frame)

        box_frame, box = section('Speed')
        rows = form()
        self.max_active = QSpinBox()
        self.max_active.setRange(1, 50)
        self.max_active.setValue(settings.max_active_downloads)
        rows.addRow(label('Most downloads at once'), self.max_active)

        self.max_media = QSpinBox()
        self.max_media.setRange(1, 20)
        self.max_media.setValue(settings.max_media_jobs)
        rows.addRow(label('Most video downloads at once'), self.max_media)

        self.connections = QSpinBox()
        self.connections.setRange(1, 16)
        self.connections.setValue(settings.connections_per_server)
        rows.addRow(label('Connections per download'), self.connections)

        self.min_split = QSpinBox()
        self.min_split.setRange(1, 64)
        self.min_split.setSuffix(' MiB')
        self.min_split.setValue(settings.min_split_size_mb)
        rows.addRow(label('Smallest piece per connection'), self.min_split)

        self.down_limit = QSpinBox()
        self.down_limit.setRange(0, 10_000_000)
        self.down_limit.setSuffix(' KiB/s')
        self.down_limit.setSpecialValueText('No limit')
        self.down_limit.setValue(settings.download_limit_kib)
        rows.addRow(label('Download speed limit'), self.down_limit)

        self.up_limit = QSpinBox()
        self.up_limit.setRange(0, 10_000_000)
        self.up_limit.setSuffix(' KiB/s')
        self.up_limit.setSpecialValueText('No limit')
        self.up_limit.setValue(settings.upload_limit_kib)
        rows.addRow(label('Upload speed limit'), self.up_limit)
        box.addLayout(rows)
        layout.addWidget(box_frame)
        layout.addStretch(1)

        # -------------------------------------------------------- bittorrent
        layout = frame.add(*next(pages))
        self.torrent_line = note(NEXT_START)
        layout.addWidget(self.torrent_line)
        box_frame, box = section('Peers')
        rows = form()
        self.bt_port = QSpinBox()
        self.bt_port.setRange(1024, 65535)
        self.bt_port.setValue(settings.bt_port)
        rows.addRow(label('Listening port'), self.bt_port)
        self.max_peers = QSpinBox()
        self.max_peers.setRange(1, 500)
        self.max_peers.setValue(settings.max_peers)
        rows.addRow(label('Most peers per torrent'), self.max_peers)
        box.addLayout(rows)
        holder, self.enable_dht = switch('Use DHT', 'Finds peers without a tracker.', settings.enable_dht)
        box.addWidget(holder)
        holder, self.enable_pex = switch('Use peer exchange', '', settings.enable_pex)
        box.addWidget(holder)
        holder, self.enable_lpd = switch('Look for peers on the local network', '', settings.enable_lpd)
        box.addWidget(holder)
        holder, self.require_encryption = switch('Require encrypted peer connections', '',
                                                 settings.require_encryption)
        box.addWidget(holder)
        layout.addWidget(box_frame)

        box_frame, box = section('Seeding')
        holder, self.seed_after = switch('Keep seeding after a torrent finishes', '', settings.seed_after_download)
        box.addWidget(holder)
        rows = form()
        self.seed_ratio = QDoubleSpinBox()
        self.seed_ratio.setRange(0.0, 100.0)
        self.seed_ratio.setSingleStep(0.1)
        self.seed_ratio.setDecimals(2)
        self.seed_ratio.setSpecialValueText('No limit')
        self.seed_ratio.setValue(settings.seed_ratio)
        rows.addRow(label('Stop seeding at ratio'), self.seed_ratio)
        self.seed_time = QSpinBox()
        self.seed_time.setRange(0, 100000)
        self.seed_time.setSuffix(' min')
        self.seed_time.setSpecialValueText('No limit')
        self.seed_time.setValue(settings.seed_time_minutes)
        rows.addRow(label('Stop seeding after'), self.seed_time)
        box.addLayout(rows)
        layout.addWidget(box_frame)

        box_frame, box = section('Adding torrents')
        holder, self.show_torrent_dialog = switch('Ask which files to download when adding a torrent', '',
                                                  settings.show_torrent_dialog)
        box.addWidget(holder)
        box.addWidget(label('Extra trackers'))
        self.trackers = QPlainTextEdit(settings.extra_trackers)
        self.trackers.setPlaceholderText('One tracker URL per line, added to every torrent')
        self.trackers.setMaximumHeight(90)
        box.addWidget(self.trackers)
        layout.addWidget(box_frame)
        layout.addStretch(1)

        # ------------------------------------------------------ videos/photos
        layout = frame.add(*next(pages))
        box_frame, box = section('Videos')
        rows = form()
        self.quality = QComboBox()
        for value, title in VIDEO_QUALITIES:
            self.quality.addItem(title, value)
        index = self.quality.findData(settings.video_quality)
        self.quality.setCurrentIndex(max(0, index))
        rows.addRow(label('Quality'), self.quality)

        self.container = QComboBox()
        for value, title in (('mp4', 'MP4 (most compatible)'), ('mkv', 'MKV'),
                             ('webm', 'WebM, where the site has it'),
                             ('any', 'Whatever the site offers')):
            self.container.addItem(title, value)
        index = self.container.findData(settings.video_container)
        self.container.setCurrentIndex(max(0, index))
        rows.addRow(label('Container'), self.container)

        self.filename_template = QLineEdit(settings.filename_template)
        rows.addRow(label('File name pattern'), self.filename_template)
        box.addLayout(rows)
        box.addWidget(note('A yt-dlp output template, such as %(title)s [%(id)s].%(ext)s'))
        holder, self.embed_thumbnail = switch('Embed the thumbnail as cover art', '', settings.embed_thumbnail)
        box.addWidget(holder)
        holder, self.embed_metadata = switch('Embed title, uploader and chapters', '', settings.embed_metadata)
        box.addWidget(holder)
        holder, self.media_via_aria2 = switch('Download video streams through aria2',
                                              'Faster, with several connections at once.', settings.media_via_aria2)
        box.addWidget(holder)
        layout.addWidget(box_frame)

        box_frame, box = section('Subtitles')
        holder, self.subtitles = switch('Download and embed subtitles', '', settings.download_subtitles)
        box.addWidget(holder)
        rows = form()
        self.subtitle_langs = QLineEdit(settings.subtitle_langs)
        self.subtitle_langs.setPlaceholderText('en.*, de, fr')
        rows.addRow(label('Languages'), self.subtitle_langs)
        box.addLayout(rows)
        layout.addWidget(box_frame)

        box_frame, box = section('GIFs')
        gif_row = QHBoxLayout()
        gif_row.setSpacing(8)
        self.gif_fps = QSpinBox()
        self.gif_fps.setRange(5, 50)
        self.gif_fps.setSuffix(' fps')
        self.gif_fps.setValue(settings.gif_fps)
        self.gif_width = QSpinBox()
        self.gif_width.setRange(120, 1920)
        self.gif_width.setSingleStep(40)
        self.gif_width.setSuffix(' px wide')
        self.gif_width.setValue(settings.gif_width)
        self.gif_seconds = QSpinBox()
        self.gif_seconds.setRange(0, 600)
        self.gif_seconds.setSuffix(' s')
        self.gif_seconds.setSpecialValueText('Whole video')
        self.gif_seconds.setValue(settings.gif_max_seconds)
        for widget in (self.gif_fps, self.gif_width, self.gif_seconds):
            gif_row.addWidget(widget)
        gif_row.addStretch(1)
        box.addLayout(gif_row)
        box.addWidget(note('A minute of GIF at 480 px and 15 fps is tens of megabytes.'))
        layout.addWidget(box_frame)

        box_frame, box = section('Signed-in sites')
        rows = form()
        self.cookies_browser = QComboBox()
        for value, title in COOKIE_BROWSERS:
            self.cookies_browser.addItem(title, value)
        index = self.cookies_browser.findData(settings.cookies_browser)
        self.cookies_browser.setCurrentIndex(max(0, index))
        rows.addRow(label('Use cookies from'), self.cookies_browser)
        row = QHBoxLayout()
        self.cookies_file = QLineEdit(settings.cookies_file)
        self.cookies_file.setPlaceholderText('Optional cookies.txt, used instead of the browser')
        pick = QPushButton('Browse…')
        pick.clicked.connect(self._browse_cookies)
        row.addWidget(self.cookies_file, 1)
        row.addWidget(pick)
        rows.addRow(label('Cookies file'), row)
        box.addLayout(rows)
        box.addWidget(note('Required for posts that need a signed-in account. Firefox works best, '
                           'because Chrome and Edge lock their cookies.'))
        layout.addWidget(box_frame)
        layout.addStretch(1)

        # -------------------------------------------------------- general
        layout = frame.add(*next(pages))
        box_frame, box = section('Links')
        holder, self.watch_clipboard = switch('Offer to download links I copy', '', settings.watch_clipboard)
        box.addWidget(holder)
        picked = ('Magnet links open with another app. Change it in Windows Settings › Apps › '
                  'Default apps.' if associations.windows_picked_another_app() else '')
        holder, self.magnet_handler = switch('Open magnet links with Grabbit', picked,
                                             associations.is_magnet_handler())
        box.addWidget(holder)
        layout.addWidget(box_frame)

        box_frame, box = section('Window and notifications')
        holder, self.close_to_tray = switch(
            'Keep running in the tray when closed',
            'When off, closing quits Grabbit once downloads under way are done. Started in the '
            'background, it stays there.', settings.close_to_tray)
        box.addWidget(holder)
        holder, self.notify = switch('Show a notification when a download finishes', '',
                                     settings.notify_on_complete)
        box.addWidget(holder)
        holder, self.confirm_remove = switch('Ask before removing downloads', '', settings.confirm_remove)
        box.addWidget(holder)
        rows = form()
        self.theme = QComboBox()
        for value, title in (('system', 'As the suite (Hanami)'), ('light', 'Light'), ('dark', 'Dark')):
            self.theme.addItem(title, value)
        index = self.theme.findData(settings.theme)
        self.theme.setCurrentIndex(max(0, index))
        rows.addRow(label('Light or dark'), self.theme)
        box.addLayout(rows)
        layout.addWidget(box_frame)

        # Updates: whether to look at start, and a way to look now. "Check now"
        # leaves Settings first, so an update that restarts Grabbit cannot
        # take anything typed here with it.
        box_frame, box = section('Updates')
        holder, self.check_for_updates = switch('Check for updates when Grabbit starts', '',
                                                settings.check_for_updates)
        box.addWidget(holder)
        self.check_now_requested = False
        check_now = QPushButton('Check now')
        check_now.clicked.connect(self._check_now)
        version_row = QHBoxLayout()
        version_row.addWidget(label(f'{APP_NAME} {APP_VERSION}'))
        version_row.addStretch(1)
        version_row.addWidget(check_now)
        box.addLayout(version_row)
        layout.addWidget(box_frame)
        layout.addStretch(1)

        # --------------------------------------------------------- advanced
        layout = frame.add(*next(pages))
        self.advanced_line = note(NEXT_START)
        layout.addWidget(self.advanced_line)
        box_frame, box = section('Network')
        rows = form()
        self.proxy = QLineEdit(settings.proxy)
        self.proxy.setPlaceholderText('http://host:port, for aria2 and yt-dlp')
        rows.addRow(label('Proxy'), self.proxy)

        self.user_agent = QLineEdit(settings.user_agent)
        self.user_agent.setPlaceholderText('Empty: as Chrome')
        rows.addRow(label('User agent'), self.user_agent)

        self.ipv6 = QComboBox()
        for value, title in (('auto', 'Automatic (off when unreachable)'), ('on', 'Always on'), ('off', 'Always off')):
            self.ipv6.addItem(title, value)
        index = self.ipv6.findData(settings.ipv6_mode)
        self.ipv6.setCurrentIndex(max(0, index))
        rows.addRow(label('IPv6'), self.ipv6)
        box.addLayout(rows)
        layout.addWidget(box_frame)

        box_frame, box = section('Extra aria2 options')
        self.extra_options = QPlainTextEdit(settings.aria2_extra_options)
        self.extra_options.setPlaceholderText('One aria2 option per line, such as\nfile-allocation=falloc')
        self.extra_options.setMaximumHeight(90)
        box.addWidget(self.extra_options)
        layout.addWidget(box_frame)

        box_frame, box = section('Components')
        tools = []
        for name in ('aria2c', 'ffmpeg', 'deno'):
            path = find_tool(name)
            tools.append(f'{name}: {path if path else "not found"}')
        tools.append(f'Data folder: {data_dir()}')
        info = note('\n'.join(tools))
        info.setTextInteractionFlags(Qt.TextSelectableByMouse)
        box.addWidget(info)
        layout.addWidget(box_frame)
        layout.addStretch(1)

        for box in self.findChildren(QAbstractSpinBox):
            box.setMinimumWidth(140)                # one width down a section, as a column
        for area in self.findChildren(QScrollArea):     # in a narrow main window, scrolled to rather than cut off
            area.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded)

        self.save_problem = label('', suitesettings.SMALL, role='error', wrap=True)
        self.save_problem.hide()
        bottom = QHBoxLayout()
        bottom.setSpacing(16)
        bottom.addWidget(label(f'{APP_NAME} {APP_VERSION}', 9, role='dim'))
        bottom.addWidget(self.save_problem, 1)
        bottom.addStretch()
        frame.footer(bottom)
        self._connect_fields()
        self._mark_waiting()

    # ------------------------------------------------------------- saving
    def _connect_fields(self):
        def spin(key, box):
            self._field(key, box, box.value, box.setValue)
            box.editingFinished.connect(lambda: self.commit(key))
            self._boxes.append(key)

        def check(key, box):
            self._field(key, box, box.isChecked, box.setChecked)
            box.toggled.connect(lambda _: self.commit(key))

        def choice(key, box):
            self._field(key, box, box.currentData,
                        lambda value: box.setCurrentIndex(max(0, box.findData(value))))
            box.currentIndexChanged.connect(lambda _: self.commit(key))

        def line(key, box):
            self._field(key, box, lambda: box.text().strip(), box.setText)
            box.editingFinished.connect(lambda: self.commit(key))
            self._boxes.append(key)

        def lines(key, box):
            self._field(key, box, box.toPlainText, box.setPlainText)
            box.installEventFilter(self)            # it has no editingFinished
            self._boxes.append(key)

        for key, box in (('max_active_downloads', self.max_active), ('max_media_jobs', self.max_media),
                         ('connections_per_server', self.connections), ('min_split_size_mb', self.min_split),
                         ('download_limit_kib', self.down_limit), ('upload_limit_kib', self.up_limit),
                         ('bt_port', self.bt_port), ('max_peers', self.max_peers),
                         ('seed_ratio', self.seed_ratio), ('seed_time_minutes', self.seed_time),
                         ('gif_fps', self.gif_fps), ('gif_width', self.gif_width),
                         ('gif_max_seconds', self.gif_seconds)):
            spin(key, box)
        for key, box in (('site_subfolders', self.site_subfolders), ('enable_dht', self.enable_dht),
                         ('enable_pex', self.enable_pex), ('enable_lpd', self.enable_lpd),
                         ('require_encryption', self.require_encryption),
                         ('seed_after_download', self.seed_after),
                         ('show_torrent_dialog', self.show_torrent_dialog),
                         ('embed_thumbnail', self.embed_thumbnail), ('embed_metadata', self.embed_metadata),
                         ('media_via_aria2', self.media_via_aria2), ('download_subtitles', self.subtitles),
                         ('watch_clipboard', self.watch_clipboard), ('magnet_handler', self.magnet_handler),
                         ('close_to_tray', self.close_to_tray), ('notify_on_complete', self.notify),
                         ('confirm_remove', self.confirm_remove),
                         ('check_for_updates', self.check_for_updates)):
            check(key, box)
        for key, box in (('video_quality', self.quality), ('video_container', self.container),
                         ('cookies_browser', self.cookies_browser), ('theme', self.theme),
                         ('ipv6_mode', self.ipv6)):
            choice(key, box)
        for key, box in (('download_dir', self.download_dir), ('filename_template', self.filename_template),
                         ('subtitle_langs', self.subtitle_langs), ('cookies_file', self.cookies_file),
                         ('proxy', self.proxy), ('user_agent', self.user_agent)):
            line(key, box)
        lines('extra_trackers', self.trackers)
        lines('aria2_extra_options', self.extra_options)

    def _field(self, key, widget, read, put):
        self._fields[key] = (widget, read, put)
        self._shown[key] = read()

    def _put(self, key, value):
        self._putting = True
        try:
            self._fields[key][2](value)
        finally:
            self._putting = False

    def reload(self, key):
        """A setting changed somewhere else (the status bar's speed limit): show that."""
        self._put(key, getattr(self.settings, key))
        self._shown[key] = self._fields[key][1]()

    def commit(self, key):
        """Save one setting from its widget, if it was changed here: what was not keeps what it
        may have been changed to elsewhere."""
        if self._putting or self._left:
            return
        widget, read, _ = self._fields[key]
        value = read()
        if key == 'download_dir':
            problem = '' if value == self._shown[key] else _folder_problem(value)
            self.folder_problem.setText(problem)
            self.folder_problem.setVisible(bool(problem))
            if problem:
                return
        elif key in ('subtitle_langs', 'filename_template') and not value:
            value = getattr(Settings, key)          # emptied: the usual one
            self._put(key, value)
        if value == self._shown[key]:
            return
        was = getattr(self.settings, key)
        if not self._store(key, value):
            self._put(key, was)
            self._shown[key] = read()
            return False
        if isinstance(widget, QLineEdit) and widget.text() != value:
            self._put(key, value)                   # without the spaces around it
        self._shown[key] = value
        if key in RESTART_KEYS:
            self._mark_waiting()
        if key == 'magnet_handler':
            self._associate(value, was)
        if value != was:
            self.changed.emit(key)

    def _mark_waiting(self):
        """A page's line stands out while something on it differs from what the engine runs with."""
        advanced = ('proxy', 'user_agent', 'aria2_extra_options', 'ipv6_mode')
        differs = {key for key, was, now in zip(RESTART_KEYS, self._running, restart_values(self.settings))
                   if was != now}
        for line, waiting in ((self.torrent_line, differs.difference(advanced)),
                              (self.advanced_line, differs.intersection(advanced))):
            line.setProperty('waiting', bool(waiting))
            line.style().unpolish(line)
            line.style().polish(line)

    def _store(self, key, value) -> bool:
        was = getattr(self.settings, key)
        setattr(self.settings, key, value)
        try:
            self.settings.save()
        except OSError as error:
            setattr(self.settings, key, was)
            self._say(f'That change could not be saved: {error.strerror or error}')
            return False
        self.save_problem.hide()
        return True

    def _say(self, problem: str):
        self.save_problem.setText(problem)
        self.save_problem.show()

    def _associate(self, on: bool, was: bool):
        if associations.set_magnet_handler(on):
            if on:
                associations.register_torrent_type()
            return
        self._store('magnet_handler', was)
        self._put('magnet_handler', associations.is_magnet_handler())
        self._shown['magnet_handler'] = self.magnet_handler.isChecked()
        self._say('Windows did not let Grabbit change what opens magnet links.')

    def commit_boxes(self) -> bool:
        """The boxes typed into and not yet left. False if one could not be saved."""
        problem = ''
        for key in self._boxes:
            widget = self._fields[key][0]
            if isinstance(widget, QAbstractSpinBox):
                widget.interpretText()
            if self.commit(key) is False:
                problem = self.save_problem.text()
        if problem:
            self._say(problem)          # a later box that saved had cleared it
        self.unsaved = problem
        return not problem

    def eventFilter(self, watched, event):
        if event.type() == QEvent.FocusOut and event.reason() != Qt.PopupFocusReason:
            for key in ('extra_trackers', 'aria2_extra_options'):
                if self._fields[key][0] is watched:
                    self.commit(key)
        return super().eventFilter(watched, event)

    def done(self, result):
        """Every way out (Back, Esc, the window closing) comes through here."""
        if not self.commit_boxes() and not self.window_closing:
            self.check_now_requested = False
            return                      # stay, with the reason on show
        self._left = True               # a box losing the keyboard on the way has been seen to
        super().done(result)

    def keyPressEvent(self, event):
        # Enter is for the box being typed in: it never leaves Settings.
        if event.key() in (Qt.Key_Return, Qt.Key_Enter):
            event.accept()
        else:
            super().keyPressEvent(event)

    def _browse_dir(self):
        folder = QFileDialog.getExistingDirectory(self, 'Save downloads to', self.download_dir.text())
        if folder:
            self.download_dir.setText(folder)
            self.commit('download_dir')

    def _browse_cookies(self):
        path, _ = QFileDialog.getOpenFileName(self, 'Choose a cookies.txt file',
                                              os.path.dirname(self.cookies_file.text()),
                                              'Cookie files (*.txt);;All files (*)')
        if path:
            self.cookies_file.setText(path)
            self.commit('cookies_file')

    def _check_now(self):
        self.check_now_requested = True
        self.accept()


def _folder_problem(folder: str) -> str:
    """Why downloads can't be saved there, '' if they can: it is made if it isn't there yet."""
    if not folder:
        return 'Choose a folder. The last one is still in use.'
    if not os.path.isabs(folder):
        return 'Type the whole path, drive and all. The last folder is still in use.'
    try:
        os.makedirs(folder, exist_ok=True)
    except (OSError, ValueError) as error:
        reason = getattr(error, 'strerror', None) or str(error)
        return f'That folder can’t be made: {reason}. The last one is still in use.'
    return ''
