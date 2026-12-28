"""The main window: toolbar, filters, transfer list, details and tray icon."""

import contextlib
import logging
import os
import secrets
import threading
import time

from PySide6.QtCore import QByteArray, QEvent, QPoint, QSize, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QAction, QDesktopServices, QGuiApplication, QKeySequence
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QCheckBox, QDialog, QFileDialog,
                               QHBoxLayout, QInputDialog, QLabel, QLineEdit,
                               QListWidget, QListWidgetItem, QMainWindow, QMenu,
                               QPlainTextEdit, QProgressDialog, QPushButton, QSplitter,
                               QToolBar, QVBoxLayout, QWidget)

from .. import APP_NAME, APP_VERSION, selfupdate, updates
from ..paths import data_dir
from ..suitetray import SuiteTray
from ..tasks import KIND_MEDIA, RUNNING_STATES, State, shown_path
from ..torrentmeta import parse_torrent
from ..util import extract_links, human_speed, open_path, reveal_in_explorer
from . import icons, suitesettings, theme
from .add_dialog import AddDialog
from .columns import FittingHeader
from .details import DetailsPanel
from .settings_dialog import SettingsDialog, restart_values
from .speedgraph import SpeedGraph
from .suitebloom import Blossom
from .suitetoast import ToastStack, ask, choose, tell
from .torrent_dialog import TorrentFilesDialog
from .transfer_model import (COL_NAME, COL_PROGRESS, ProgressDelegate, TASK_ID_ROLE,
                             TransferFilter, TransferModel)
from .transfer_view import TransferView

log = logging.getLogger(__name__)

COLUMN_LEAST = {COL_NAME: 96, 1: 62, 2: 84, 3: 84, 4: 56, 5: 68, 6: 68, 7: 52, 8: 44, 9: 104}     # px each column's contents read in

STATUS_FILTERS = [
    ('all', 'All', 'queue'),
    ('downloading', 'Downloading', 'down'),
    ('seeding', 'Seeding', 'seed'),
    ('completed', 'Completed', 'check'),
    ('paused', 'Paused', 'pause'),
    ('active', 'Active', 'play'),
    ('inactive', 'Inactive', 'pause'),
    ('error', 'Errored', 'error'),
]

KIND_FILTERS = [
    ('all', 'Everything', 'grid'),
    ('torrent', 'Torrents', 'magnet'),
    ('video', 'Videos', 'video'),
    ('image', 'Photos', 'image'),
    ('file', 'Files', 'file'),
]


# What closing the window waits for, when Grabbit isn't to stay in the tray. Seeding, paused and
# failed ones have nothing left to fetch.
UNDER_WAY = {State.QUEUED, State.METADATA, State.EXTRACTING, State.DOWNLOADING, State.PROCESSING,
             State.CHECKING}
IDLE_BEFORE_QUIT = 2.0      # s with nothing under way: one can end a moment before the next starts
# Settings the running engine takes as they are changed (Engine.apply_settings).
LIVE_ENGINE_KEYS = {'download_dir', 'max_active_downloads', 'max_media_jobs', 'connections_per_server',
                    'min_split_size_mb', 'download_limit_kib', 'upload_limit_kib'}


@contextlib.contextmanager
def _freed(dialog):
    """A window that goes once its answers have been read: parented to this one,
    it would otherwise stay in memory, cards and pictures and all, until Grabbit quits."""
    try:
        yield dialog
    finally:
        getattr(dialog, 'dispose', dialog.deleteLater)()


class MainWindow(QMainWindow):
    links_dropped = Signal(list)
    # An update check's answer, delivered back on the interface thread:
    # (updates.Check, whether someone asked for it).
    update_checked = Signal(object, bool)
    # Installing one, from its worker thread: (what it is doing, done, total),
    # then either the unpacked folder or why it stopped.
    update_progress = Signal(str, int, int)
    update_staged = Signal(object)
    update_stopped = Signal(str)

    def __init__(self, engine, settings):
        super().__init__()
        theme.frost(self)
        # A weeping cherry up close in the top right corner, under the toolbar, list and status bar: it
        # sways while the window is the one in use (suitebloom.py).
        self.blossom = Blossom(self, theme.BLOSSOM, corner=(1, 0), strength=(0.92, 0.65))
        self.setProperty('_suite_place', False)     # it keeps its own size and place (settings.window_geometry)
        self.engine = engine
        self.settings = settings
        self._clipboard_seen = ''
        self._copied = ('', [])             # the last copied link's card: its token and links
        self._pending_magnets: list = []
        self.settings_page = None           # Settings, while it is up in place of the list
        self._engine_settings = restart_values(settings)    # what the engine starts with
        self.background = False             # started in the background (app.py): closing goes back there
        self._closing = False               # quitting for good
        self.signing_out = False            # Windows is ending the session (session_ending)
        self._idle_since = None
        self._quit_timer = QTimer(self)     # closed with downloads under way: waiting for them
        self._quit_timer.setInterval(500)
        self._quit_timer.timeout.connect(self._quit_when_done)

        self.setWindowTitle(APP_NAME)
        self.setWindowIcon(icons.app_icon())
        self.resize(1180, 720)
        self.setAcceptDrops(True)

        self._build_toolbar()
        self._build_body()
        self._build_status_bar()
        self.toasts = ToastStack(icons.render_app_icon(40))     # its cards, in the corner of the screen
        self._build_tray()
        self._connect_engine()

        self._status_visible = False
        self._ui_timer = QTimer(self)
        self._ui_timer.setInterval(1000)
        self._ui_timer.timeout.connect(self._tick)
        self._restore_layout()

        # Updates: as soon as the window is up, then twice a day.
        self._update_answer = None          # the last check that found one
        self._update_announced = ''         # the version the tray last mentioned
        self._update_declined = set()       # "Later", for this session
        self._update_checking = False
        self._installing = False
        self._install_without_asking = False
        self._update_dialog = None
        self._update_cancel = threading.Event()
        self.update_checked.connect(self._on_update_checked)
        self.update_progress.connect(self._on_update_progress)
        self.update_staged.connect(self._on_update_staged)
        self.update_stopped.connect(self._on_update_stopped)
        # The moment the event loop runs - the window is up by then, and the
        # check itself runs on a thread of its own.
        QTimer.singleShot(0, lambda: self.check_for_updates(False))
        self._update_timer = QTimer(self)
        self._update_timer.setInterval(updates.CHECK_INTERVAL * 1000)
        self._update_timer.timeout.connect(lambda: self.check_for_updates(False))
        self._update_timer.start()
        # What an earlier update left behind, once any swap still finishing
        # after a restart is surely done.
        QTimer.singleShot(120_000, self._clean_up_after_updates)

        QGuiApplication.clipboard().dataChanged.connect(self._on_clipboard)
        self._update_actions()

    # ---------------------------------------------------------------- layout
    def _build_toolbar(self):
        bar = QToolBar('Main')
        bar.setIconSize(QSize(19, 19))
        bar.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
        bar.setMovable(False)
        self.addToolBar(bar)
        self.toolbar = bar

        self.action_add = QAction(icons.icon('add', icons.theme_color('accent')), 'Add link', self)
        self.action_add.setShortcut(QKeySequence('Ctrl+N'))
        self.action_add.triggered.connect(self.open_add_dialog)
        bar.addAction(self.action_add)

        self.action_add_file = QAction(icons.icon('file'), 'Add torrent file', self)
        self.action_add_file.setShortcut(QKeySequence('Ctrl+O'))
        self.action_add_file.triggered.connect(self.open_torrent_file)
        bar.addAction(self.action_add_file)
        bar.addSeparator()

        self.action_resume = QAction(icons.icon('play'), 'Resume', self)
        self.action_resume.triggered.connect(lambda: self.engine.resume(self._selected_ids()))
        bar.addAction(self.action_resume)

        self.action_pause = QAction(icons.icon('pause'), 'Pause', self)
        self.action_pause.triggered.connect(lambda: self.engine.pause(self._selected_ids()))
        bar.addAction(self.action_pause)

        self.action_remove = QAction(icons.icon('trash'), 'Remove', self)
        self.action_remove.setShortcut(QKeySequence.Delete)
        self.action_remove.triggered.connect(lambda: self.remove_selected(False))
        bar.addAction(self.action_remove)
        bar.addSeparator()

        self.action_open_folder = QAction(icons.icon('folder'), 'Open folder', self)
        self.action_open_folder.triggered.connect(self.open_containing_folder)
        bar.addAction(self.action_open_folder)

        spacer = QWidget()
        spacer.setSizePolicy(spacer.sizePolicy().horizontalPolicy().Expanding,
                             spacer.sizePolicy().verticalPolicy().Preferred)
        bar.addWidget(spacer)

        self.search = QLineEdit()
        self.search.setPlaceholderText('Filter')
        self.search.setClearButtonEnabled(True)
        self.search.setMaximumWidth(260)
        self.search.addAction(icons.icon('search', icons.theme_color('dim'), 16),
                              QLineEdit.LeadingPosition)
        self.search.textChanged.connect(lambda text: self.proxy.set_search(text))
        bar.addWidget(self.search)

        self.action_settings = QAction(icons.icon('settings'), 'Settings', self)
        self.action_settings.setShortcut(QKeySequence('Ctrl+,'))
        self.action_settings.triggered.connect(self.open_settings)
        bar.addAction(self.action_settings)

        self._build_menus()

    def _build_menus(self):
        # One action, in both File and Help: File is where people look for
        # it here, and Help is where most Windows programs keep it.
        self.action_check_updates = QAction('Check for &updates…', self)
        self.action_check_updates.triggered.connect(lambda: self.check_for_updates(True))

        file_menu = self.menuBar().addMenu('&File')
        file_menu.addAction(self.action_add)
        file_menu.addAction(self.action_add_file)
        file_menu.addSeparator()
        file_menu.addAction(self.action_check_updates)
        file_menu.addSeparator()
        quit_action = QAction('E&xit', self)
        quit_action.setShortcut(QKeySequence('Ctrl+Q'))
        quit_action.triggered.connect(self.quit_app)
        file_menu.addAction(quit_action)

        edit_menu = self.menuBar().addMenu('&Edit')
        edit_menu.addAction(self.action_resume)
        edit_menu.addAction(self.action_pause)
        edit_menu.addAction(self.action_remove)
        remove_files = QAction('Remove and delete files…', self)
        remove_files.setShortcut(QKeySequence('Shift+Del'))
        remove_files.triggered.connect(lambda: self.remove_selected(True))
        edit_menu.addAction(remove_files)
        edit_menu.addSeparator()
        select_all = QAction('Select all', self)
        select_all.setShortcut(QKeySequence.SelectAll)
        select_all.triggered.connect(lambda: self.view.selectAll())
        edit_menu.addAction(select_all)

        view_menu = self.menuBar().addMenu('&View')
        self.action_graph = QAction('Speed graph', self)
        self.action_graph.setCheckable(True)
        self.action_graph.setShortcut(QKeySequence('Ctrl+G'))
        suitesettings.shortcut_sheet(self, 'Grabbit', [
            ('Downloads', [('Ctrl+N', 'Add a link'), ('Ctrl+O', 'Add a torrent file'), ('Ctrl+A', 'Choose them all'),
                           ('Del', 'Remove'), ('Shift+Del', 'Remove and delete the files')]),
            ('Grabbit', [('Ctrl+G', 'Speed graph'), ('Ctrl+,', 'Settings'), ('Ctrl+/', 'These shortcuts'),
                         ('Ctrl+Q', 'Quit Grabbit')])])
        self.action_graph.toggled.connect(self.show_graph)
        view_menu.addAction(self.action_graph)
        # What acts on the list, or opens Settings: off while Settings is up (open_settings). So is
        # looking for updates, as one restarts Grabbit, and what was changed there would be lost.
        self._list_actions = [remove_files, select_all, self.action_graph, self.action_settings,
                              self.action_check_updates]

        tools_menu = self.menuBar().addMenu('&Tools')
        tools_menu.addAction(self.action_settings)
        open_data = QAction('Open data folder', self)
        open_data.triggered.connect(lambda: open_path(str(data_dir())))
        tools_menu.addAction(open_data)

        help_menu = self.menuBar().addMenu('&Help')
        help_menu.addAction(self.action_check_updates)
        about = QAction(f'About {APP_NAME}', self)
        about.triggered.connect(self.show_about)
        help_menu.addAction(about)

    def _build_body(self):
        self.splitter = QSplitter(Qt.Horizontal)

        self.sidebar = QListWidget()
        self.sidebar.setObjectName('Sidebar')
        self.sidebar.setFixedWidth(196)
        suitesettings.sidebar(self.sidebar)         # the settings window's rows and sliding pill
        self._fill_sidebar()
        self.sidebar.currentItemChanged.connect(self._on_filter_changed)
        self.sidebar.itemClicked.connect(self._on_sidebar_clicked)
        self.splitter.addWidget(self.sidebar)

        right = QWidget()
        right_layout = QVBoxLayout(right)
        right_layout.setContentsMargins(0, 0, 0, 0)
        right_layout.setSpacing(8)

        self.banner = QWidget()
        self.banner.setObjectName('Banner')
        banner_layout = QHBoxLayout(self.banner)
        banner_layout.setContentsMargins(12, 8, 8, 8)    # right: its close button's own padding
        self.banner_label = theme.Label()
        self.banner_label.setTextFormat(Qt.PlainText)
        banner_layout.addWidget(theme.Label(pixmap=icons.icon('clipboard', icons.theme_color('accent'), 18).pixmap(18, 18)))
        banner_layout.addWidget(self.banner_label, 1)
        banner_add = QPushButton('Download')
        banner_add.clicked.connect(self._banner_accept)
        banner_dismiss = QPushButton('Dismiss')
        banner_dismiss.clicked.connect(lambda: self.banner.hide())
        banner_layout.addWidget(banner_add)
        banner_layout.addWidget(banner_dismiss)
        self.banner.hide()
        right_layout.addWidget(self.banner)

        # A newer Grabbit, when a check finds one. The same shape as the
        # clipboard banner above, so it reads as part of the window.
        self.update_banner = QWidget()
        self.update_banner.setObjectName('Banner')
        update_layout = QHBoxLayout(self.update_banner)
        update_layout.setContentsMargins(12, 8, 8, 8)    # right: its buttons' own padding
        update_layout.addWidget(theme.Label(pixmap=icons.icon('refresh', icons.theme_color('accent'), 18).pixmap(18, 18)))
        self.update_label = theme.Label()
        self.update_label.setTextFormat(Qt.PlainText)
        update_layout.addWidget(self.update_label, 1)
        update_get = QPushButton('Update now')
        update_get.clicked.connect(self.install_update)
        update_notes = QPushButton('What’s new')
        update_notes.clicked.connect(self._open_release_page)
        update_later = QPushButton('Later')
        update_later.clicked.connect(lambda: self.update_banner.hide())
        for button in (update_get, update_notes, update_later):
            update_layout.addWidget(button)
        self.update_banner.hide()
        right_layout.addWidget(self.update_banner)

        self.model = TransferModel(self.engine, self)
        self.proxy = TransferFilter(self)
        self.proxy.setSourceModel(self.model)

        self.view = TransferView(self.engine.store)
        self.view.flower = self.blossom
        header = FittingHeader(self.view, COL_NAME, COLUMN_LEAST)
        self.view.setHeader(header)
        self.view.setModel(self.proxy)
        self.view.setRootIsDecorated(False)
        self.view.setUniformRowHeights(True)
        self.view.setAlternatingRowColors(True)
        self.view.setSortingEnabled(True)
        self.view.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.view.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.view.setContextMenuPolicy(Qt.CustomContextMenu)
        self.view.customContextMenuRequested.connect(self._show_context_menu)
        self.view.doubleClicked.connect(self._on_double_click)
        self.view.setItemDelegateForColumn(COL_PROGRESS, ProgressDelegate(self))
        header.setSectionsMovable(True)
        header.setContextMenuPolicy(Qt.CustomContextMenu)
        header.customContextMenuRequested.connect(self._show_header_menu)
        header.setSectionHidden(10, True)               # save path: on demand
        self.view.sortByColumn(9, Qt.DescendingOrder)
        header.set_widths({COL_NAME: 320, 1: 80, 2: 100, 3: 150, 4: 95, 5: 95,
                           6: 85, 7: 70, 8: 55, 9: 120, 10: 200})
        right_layout.addWidget(self.view, 1)
        # Nothing in the list: what to do, over the empty table - rather than a blank one.
        self.empty_label = suitesettings.Empty('download', '', '', self.view.viewport())
        self.view.viewport().installEventFilter(self)
        for signal in (self.proxy.rowsInserted, self.proxy.rowsRemoved, self.proxy.modelReset,
                       self.proxy.layoutChanged):
            signal.connect(self._update_empty)

        self.details = DetailsPanel(self.engine, self)

        # The graph is a pane of its own between the list and the details, so
        # dragging either handle resizes it. It starts hidden; the sidebar and
        # the View menu turn it on.
        self.graph = SpeedGraph(store=self.engine.store)
        self.graph.hide()

        self.vertical_splitter = QSplitter(Qt.Vertical)
        self.vertical_splitter.addWidget(right)
        self.vertical_splitter.addWidget(self.graph)
        self.vertical_splitter.addWidget(self.details)
        self.vertical_splitter.setStretchFactor(0, 3)
        self.vertical_splitter.setStretchFactor(1, 2)
        self.vertical_splitter.setStretchFactor(2, 1)
        self.splitter.addWidget(self.vertical_splitter)
        self.splitter.setStretchFactor(0, 0)
        self.splitter.setStretchFactor(1, 1)
        self.splitter.setCollapsible(0, False)
        self.body = theme.Pages()           # the list, and Settings over it while open
        self.body.addWidget(self.splitter)
        self.body.currentChanged.connect(self.blossom.turned)
        self.setCentralWidget(self.body)
        self._update_empty()

        self.view.selectionModel().selectionChanged.connect(self._on_selection_changed)

    def _fill_sidebar(self):
        def header(text):
            item = QListWidgetItem(text)
            item.setFlags(Qt.NoItemFlags)           # drawn as a heading
            item.setData(Qt.UserRole, None)
            self.sidebar.addItem(item)

        header('Status')
        for key, label, icon_name in STATUS_FILTERS:
            item = QListWidgetItem(icons.icon(icon_name, icons.theme_color('dim'), 16), label)
            item.setData(Qt.UserRole, ('status', key))
            self.sidebar.addItem(item)
        header('Type')
        for key, label, icon_name in KIND_FILTERS:
            item = QListWidgetItem(icons.icon(icon_name, icons.theme_color('dim'), 16), label)
            item.setData(Qt.UserRole, ('kind', key))
            self.sidebar.addItem(item)

        header('View')
        # Not selectable: clicking it turns the graph on and off rather than
        # changing what the list is filtered to.
        self.graph_item = QListWidgetItem(
            icons.icon('chart', icons.theme_color('dim'), 16), 'Speed graph')
        self.graph_item.setData(Qt.UserRole, ('view', 'graph'))
        self.graph_item.setFlags(Qt.ItemIsEnabled | Qt.ItemIsUserCheckable)
        self.graph_item.setCheckState(Qt.Unchecked)
        self.sidebar.addItem(self.graph_item)

        self.sidebar.setCurrentRow(1)

    def _build_status_bar(self):
        bar = self.statusBar()
        self.engine_label = theme.Label()
        self.count_label = theme.Label()
        self.down_label = theme.Label()
        self.up_label = theme.Label()
        for widget in (self.down_label, self.up_label):
            widget.setCursor(Qt.PointingHandCursor)
            widget.setToolTip('Click to set a speed limit')
        self.down_label.mousePressEvent = lambda event: self._ask_limit('download')
        self.up_label.mousePressEvent = lambda event: self._ask_limit('upload')
        bar.addWidget(self.engine_label)
        bar.addPermanentWidget(self.count_label)
        bar.addPermanentWidget(self.down_label)
        bar.addPermanentWidget(self.up_label)

    def _build_tray(self):
        # In Hanami's cherry-blossom icon while Hanami runs, else an icon of its own.
        self.tray = SuiteTray(APP_NAME, icons.app_icon(), self)
        self._tray_items = [
            {'id': 'show', 'text': 'Open Grabbit', 'default': True},
            {'id': 'add', 'text': 'Add link…'},
            {'separator': True},
            {'id': 'quit', 'text': 'Quit Grabbit'},
        ]
        self.tray.toasts = self.toasts
        self.tray.clicked.connect(self._tray_clicked)
        self.tray.set_menu(self._tray_items, APP_NAME)

    def _tray_clicked(self, item: str):
        """A tray menu item, or a card's click id (Hanami's card or our own). A card can be clicked
        long after it came: one about something gone or replaced does nothing."""
        kind, _, value = item.partition(':')
        if item == 'show':
            self._restore_window()
        elif item == 'add':
            self.open_add_dialog()
        elif item == 'quit':
            self.quit_app()
        elif kind == 'folder':
            task = self.engine.store.get(value)
            if task:
                self._show_in_folder(task)
        elif kind == 'copied':
            token, links = self._copied
            # (a window already asking something comes forward instead, and the card's link waits)
            if value != token or any(self.engine.store.find_source(link) for link in links):
                return
            self._restore_window()
            if not QApplication.activeModalWidget():
                self._copied = ('', [])
                QTimer.singleShot(0, lambda: self.open_add_dialog('\n'.join(links)))
        elif kind == 'update':
            answer = self._update_answer
            if answer is None or answer.latest != value or self._installing:
                return
            self._restore_window()
            if not QApplication.activeModalWidget():
                QTimer.singleShot(0, lambda: self._ask_to_update(answer, True))

    # ---------------------------------------------------------------- engine
    def _connect_engine(self):
        self.engine.task_added.connect(self.model.add_task)
        self.engine.task_removed.connect(self.model.remove_task)
        self.engine.tasks_updated.connect(self._on_tasks_updated)
        self.engine.task_finished.connect(self._on_task_finished)
        self.engine.magnet_ready.connect(self._on_magnet_ready)
        self.engine.global_stats.connect(self._on_stats)
        self.engine.engine_message.connect(self._on_engine_message)

    def _on_tasks_updated(self, task_ids):
        self.model.update_tasks(task_ids)
        if self._status_visible and self.details.task_id in task_ids:
            self.details.refresh()
        self._update_actions()

    def _on_stats(self, stats):
        self.graph.push(stats.get('download_speed') or 0, stats.get('upload_speed') or 0)
        down = human_speed(stats.get('download_speed')) or '0 B/s'
        up = human_speed(stats.get('upload_speed')) or '0 B/s'
        down_kib, up_kib = self.engine.limits()
        limit_down = f' / {down_kib} KiB/s' if down_kib else ''
        limit_up = f' / {up_kib} KiB/s' if up_kib else ''
        self.down_label.setText(f'  ↓ {down}{limit_down}  ')
        self.up_label.setText(f'  ↑ {up}{limit_up}  ')
        self.tray.set_menu(self._tray_items, f'{APP_NAME}\n↓ {down}   ↑ {up}')

    def _on_engine_message(self, level: str, message: str):
        if level == 'error':
            self.toasts.later(APP_NAME, message, error=True)
        elif level == 'warning':
            self.statusBar().showMessage(message, 6000)
        else:
            self.statusBar().showMessage(message, 4000)

    def _on_task_finished(self, task_id: str):
        task = self.engine.store.get(task_id)
        if not task or not self.settings.notify_on_complete:
            return
        if task.state == State.SEEDING:
            body = 'Finished, now seeding'
        else:
            body = 'Download finished'
        self.tray.notify(task.name or APP_NAME, body, 5000, click=f'folder:{task_id}', button='Show in folder')

    def _on_magnet_ready(self, task_id: str):
        task = self.engine.store.get(task_id)
        if not task or not task.torrent_file:
            return
        if not self.settings.show_torrent_dialog:
            self.engine.start_torrent_from_metadata(task, None, task.save_dir)
            return
        self._pending_magnets.append(task_id)
        QTimer.singleShot(0, self._drain_magnets)

    def _drain_magnets(self):
        while self._pending_magnets:
            task_id = self._pending_magnets.pop(0)
            task = self.engine.store.get(task_id)
            if not task or not task.torrent_file or not os.path.exists(task.torrent_file):
                continue
            try:
                meta = parse_torrent(open(task.torrent_file, 'rb').read())
            except Exception as exc:
                self.toasts.show('Could not read the torrent', str(exc), error=True)
                continue
            self._settle()
            with _freed(TorrentFilesDialog(meta, None, task.save_dir or self.settings.download_dir,
                                           self.settings.recent_dirs, parent=self)) as dialog:
                if dialog.exec() == QDialog.Accepted:
                    folder = dialog.save_dir() or task.save_dir
                    self.settings.remember_dir(folder)
                    self.settings.save()
                    self.engine.start_torrent_from_metadata(task, dialog.selected_indexes(), folder)
                else:
                    self.engine.pause([task_id])

    # ----------------------------------------------------------- user actions
    def _settle(self):
        """Before a window opens over this one: whatever was just hidden or changed in it is gone
        from the screen now, not when the new window's event loop first gets round to it. Else
        the old frame (the clipboard banner and its link, say) stays up while the new window is
        made, is what the new window's opening glass is taken from, and shows again for a moment
        as it closes."""
        QApplication.sendPostedEvents(None, QEvent.LayoutRequest)
        self.repaint()

    def _covered_by_add(self) -> None:
        """The add window takes up the clipboard banner's link, so the banner goes first."""
        self.banner.hide()
        self._settle()

    def open_add_dialog(self, text: str = ''):
        clipboard_text = ''
        if not text:
            clipboard = QGuiApplication.clipboard().text()
            if extract_links(clipboard or ''):
                clipboard_text = clipboard.strip()
        self._covered_by_add()
        with _freed(AddDialog(self.settings, self, text or clipboard_text)) as dialog:
            if dialog.exec() == QDialog.Accepted:
                self._run_requests(dialog.requests, dialog.save_dir, dialog.start_now)
                self.settings.remember_dir(dialog.save_dir)
                self.settings.save()

    def open_torrent_file(self):
        paths, _ = QFileDialog.getOpenFileNames(self, 'Open torrent files', self.settings.download_dir,
                                                'Torrents (*.torrent);;All files (*)')
        if not paths:
            return
        self._covered_by_add()
        with _freed(AddDialog(self.settings, self)) as dialog:
            for path in paths:
                dialog.add_torrent_file(path)
            if dialog.exec() == QDialog.Accepted:
                self._run_requests(dialog.requests, dialog.save_dir, dialog.start_now)

    def _run_requests(self, requests, save_dir: str, start: bool):
        added = 0
        for request in requests:
            kind = request.get('type')
            try:
                if kind == 'media':
                    self.engine.add_media(request['item'], request['probe'], request['quality'],
                                          request['container'], save_dir, start,
                                          frame_at=request.get('frame_at', 0.0),
                                          frame_format=request.get('frame_format', 'png'),
                                          options=request.get('options'))
                elif kind == 'image':
                    self.engine.add_image(request['item'], request['probe'], save_dir, start)
                elif kind == 'gif_frames':
                    self.engine.add_gif_frames(request['url'], request['which'],
                                               request.get('frame_format', 'png'), save_dir,
                                               request.get('title', ''), request.get('headers'),
                                               start=start)
                elif kind == 'magnet':
                    self.engine.add_magnet(request['url'], save_dir, start)
                elif kind == 'torrent':
                    self.engine.add_torrent(request['data'], save_dir, request.get('selected'),
                                            start, request.get('source', ''))
                elif kind == 'file':
                    self.engine.add_direct(request['url'], save_dir, request.get('name', ''),
                                           start=start, mirrors=request.get('urls'),
                                           checksum=request.get('checksum', ''))
                added += 1
            except Exception as exc:
                log.exception('could not add download')
                self.toasts.show('Could not add that download', str(exc), error=True)
        if added:
            self.statusBar().showMessage(f'Added {added} download(s)', 4000)

    def remove_selected(self, delete_files: bool):
        ids = self._selected_ids()
        if not ids:
            return
        if self.settings.confirm_remove or delete_files:
            names = [self.engine.store.get(i).name or '(unnamed)' for i in ids[:5]
                     if self.engine.store.get(i)]
            listing = '\n'.join(f'• {n}' for n in names)
            if len(ids) > 5:
                listing += f'\n• …and {len(ids) - 5} more'
            delete_check = QCheckBox('Also move the downloaded files to the Recycle Bin')
            delete_check.setChecked(delete_files)
            what = 'this download' if len(ids) == 1 else f'{len(ids)} downloads'
            if not ask(self, f'Remove {what} from the list?', listing, 'Remove', extra=delete_check):
                return
            delete_files = delete_check.isChecked()
        self.engine.remove(ids, delete_files)

    def watch_task(self, task):
        """Play the finished file, or stream the source if it isn't downloaded yet."""
        from . import preview
        path = shown_path(task) if task.file_path and task.completed_at else ''
        if path and os.path.exists(path):
            preview.play_file(path, self)
        else:
            preview.play_link(task.source, self.settings, self)

    def open_containing_folder(self):
        for task_id in self._selected_ids()[:5]:
            task = self.engine.store.get(task_id)
            if task:
                self._show_in_folder(task)

    def _show_in_folder(self, task):
        if not reveal_in_explorer(shown_path(task)):
            open_path(task.save_dir)

    def open_settings(self):
        if self.settings_page is not None:
            return                          # up already: keep what has been changed on it
        page = self.settings_page = SettingsDialog(self.settings, self, self._engine_settings)
        page.finished.connect(self._close_settings)
        page.changed.connect(self._apply_setting)
        page.pages.currentChanged.connect(self.blossom.turned)
        # The list's toolbar makes way for one with the way back, as tall, so nothing jumps.
        self._toolbar_hidden = self.toolbar.isHidden()
        self.back_bar = QToolBar('Back')
        self.back_bar.setMovable(False)
        back = self.back_bar.addAction('‹  Back')
        back.setShortcut(QKeySequence(Qt.Key_Escape))     # wherever the focus is; gone with the bar
        back.triggered.connect(page.reject)
        if not self._toolbar_hidden:
            self.back_bar.setFixedHeight(self.toolbar.sizeHint().height())
        self._height_before = self.height()     # see _close_settings
        self.toolbar.hide()
        self.addToolBar(self.back_bar)
        self.body.addWidget(page)
        self.body.setCurrentWidget(page)
        for action in self._list_actions:
            action.setEnabled(False)
        self._update_actions()
        page.nav.setFocus()

    def _apply_setting(self, key: str):
        """One setting was changed and saved: only what it touches is done again."""
        if key == 'theme':
            theme.apply_theme(QApplication.instance(), self.settings.theme)
            icons.clear_cache()
        elif key in LIVE_ENGINE_KEYS:
            self.engine.apply_settings()

    def session_ending(self):
        """Windows is signing out or shutting down: the close that follows is for good. Said
        before it (commitDataRequest), as by the close isSavingSession() is over."""
        self.signing_out = True
        if self.settings_page:
            self.settings_page.commit_boxes()

    def changeEvent(self, event):
        # In use again, so the sign-out was called off.
        if event.type() == QEvent.ActivationChange and self.isActiveWindow():
            self.signing_out = False
        super().changeEvent(event)

    def _leave_settings_for_close(self):
        """Before the window hides: a box losing the keyboard then would save with nobody told."""
        page = self.settings_page
        if page is None:
            return
        page.window_closing = True
        page.reject()
        if not page.unsaved:
            return
        if self._closing and not self.signing_out and not self.tray.in_suite:
            tell(self, 'Settings were not saved', page.unsaved)      # a card of ours would go with Grabbit
        else:
            self.tray.notify(APP_NAME, page.unsaved, 5000, error=True)

    def _close_settings(self, result: int):
        page, self.settings_page = self.settings_page, None
        if page is None:
            return
        # A window near its least height was pushed taller to fit the page: not for good.
        pushed = self._height_before < self.height() == self.minimumHeight()
        self.body.setCurrentWidget(self.splitter)
        self.body.removeWidget(page)
        page.deleteLater()
        self.removeToolBar(self.back_bar)
        self.back_bar.deleteLater()
        self.toolbar.setVisible(not self._toolbar_hidden)
        for action in self._list_actions:
            action.setEnabled(True)
        self._update_actions()
        if pushed:
            self.layout().activate()                    # the least height is the list's again
            self.resize(self.width(), self._height_before)
        self.view.setFocus()
        if page.check_now_requested and not self._closing:
            self.check_for_updates(True)

    def createPopupMenu(self):
        # The toolbars' right-click menu would bring the list's toolbar back over Settings.
        return None if self.settings_page else super().createPopupMenu()

    def show_about(self):
        aria2 = self.engine.aria2_version() or 'not running'
        try:
            import yt_dlp                     # noqa: F401 - the package first, as in analyze.py
            from yt_dlp.version import __version__ as ytdlp_version
        except Exception:
            ytdlp_version = 'unavailable'
        tell(self, f'{APP_NAME} {APP_VERSION}',
             'Downloads videos, photo posts, torrents and files from links.\n\n'
             f'Download engine: aria2 {aria2}, compiled from source\n'
             f'Site support: yt-dlp {ytdlp_version}\n'
             'Media tools: FFmpeg, Deno\n\n'
             'aria2 is GPLv2+; yt-dlp is Unlicense; FFmpeg here is a GPL build.', 'Close')

    # --------------------------------------------------------------- updates
    def after_start(self, updated: str = '', update_marker: str = '', update_failed: str = '',
                    install_update: bool = False):
        """What the updater asked for when it started this copy (app.py)."""
        if update_marker:
            # The window is up: tell the updater waiting outside that the new
            # version works, so it can clear the old one away.
            selfupdate.record_started(update_marker)
        if updated:
            self.statusBar().showMessage(f'Updated to {APP_NAME} {updated}.', 15000)
        if update_failed:
            QTimer.singleShot(300, lambda: self._show_update_failed(update_failed))
        if install_update:
            # Started with --install-update: running it was the permission.
            self._install_without_asking = True
            QTimer.singleShot(0, lambda: self.check_for_updates(False, force=True))

    def check_for_updates(self, manual: bool = True, force: bool = False):
        """Ask whether a newer Grabbit is out, off the interface thread.

        The automatic checks respect the setting and say nothing unless there
        is something to offer; asking from a menu always answers.
        """
        if not manual and not force and not self.settings.check_for_updates:
            return
        if self._update_checking or self._installing:
            return
        self._update_checking = True
        if manual:
            self.statusBar().showMessage('Checking for updates…')

        def ask():
            self.update_checked.emit(updates.check('windows'), manual)

        threading.Thread(target=ask, name='grabbit-update-check', daemon=True).start()

    def _on_update_checked(self, answer, manual: bool):
        self._update_checking = False
        if manual:
            self.statusBar().clearMessage()
        if answer.available:
            self._update_answer = answer
            self.update_label.setText(f'{APP_NAME} {answer.latest} is available. Version {answer.current} is installed.')
            self.update_banner.show()
            if self._install_without_asking:
                self._install_without_asking = False
                self.install_update()
            elif manual or answer.latest not in self._update_declined:
                self._ask_to_update(answer, manual)
            return
        if self._install_without_asking:
            self._install_without_asking = False
            log.info('asked to install an update, but %s', answer.error or 'this is the newest')
            return
        if not manual:
            return      # up to date, or offline: nothing worth interrupting for
        if answer.error:
            self.toasts.show('Updates could not be checked', answer.error, error=True)
        else:
            self.toasts.show(f'{APP_NAME} is up to date', f'This is the newest version, {APP_VERSION}.')

    def _ask_to_update(self, answer, manual: bool = False):
        """Ask before installing - the permission is the point."""
        # Nobody asked and Hanami is running: it tells of updates and installs them once Grabbit
        # is closed, so only the banner says it here.
        if not manual and self.tray.in_suite:
            return
        if not self.isVisible() or self.isMinimized():
            # Nobody is looking: a card, once, and the question waits on the banner and behind it.
            if answer.latest != self._update_announced:
                self._update_announced = answer.latest
                self.tray.notify(f'{APP_NAME} {answer.latest} is out', 'Click to update.', 8000,
                                 click=f'update:{answer.latest}', button='Update')
            return
        blocked = selfupdate.blocker()
        active = sum(1 for task in self.engine.store if task.state in RUNNING_STATES)
        if blocked:
            text, accept = f'{blocked} Download the new version instead.', 'Download'
        else:
            carry_on = ' Downloads in progress resume after the restart.' if active else ''
            text, accept = f'Grabbit restarts to finish updating.{carry_on}', 'Update now'
        notes = None
        if answer.release.notes:
            notes = QPlainTextEdit(answer.release.notes)
            notes.setReadOnly(True)
            notes.setFixedHeight(120)
            notes.setStyleSheet('QPlainTextEdit { background: transparent; border: none; }')
        if choose(self, f'{APP_NAME} {answer.latest} is available',
                  f'Version {answer.current} is installed. {text}', ['Later', accept], extra=notes) == 1:
            self.install_update()
        else:
            self._update_declined.add(answer.latest)

    def install_update(self):
        """Download, check and unpack the new version, then restart into it."""
        answer = self._update_answer
        if answer is None or answer.asset is None or self._installing:
            return
        blocked = selfupdate.blocker()
        if blocked:
            # Cannot replace itself from here (source, or a folder it may not
            # write to): the zip, in the browser, is the next best thing.
            QDesktopServices.openUrl(QUrl(answer.asset.url))
            self.update_banner.hide()
            self.statusBar().showMessage(f'Downloading {answer.asset.name} in your browser…', 8000)
            return
        self._installing = True
        self.update_banner.hide()
        self._update_cancel = threading.Event()
        dialog = QProgressDialog(f'Downloading {APP_NAME} {answer.latest}…', 'Cancel', 0, 100, self)
        dialog.setWindowTitle('Updating Grabbit')
        dialog.setWindowModality(Qt.WindowModal)
        dialog.setMinimumDuration(0)
        dialog.setAutoClose(False)
        dialog.setAutoReset(False)
        dialog.canceled.connect(self._update_cancel.set)
        dialog.show()
        self._update_dialog = dialog
        install, cancel = selfupdate.install_dir(), self._update_cancel

        def work():
            try:
                archive = selfupdate.download(
                    answer.asset, cancel=cancel,
                    progress=lambda done, total: self.update_progress.emit('download', done, total))
                staged = selfupdate.stage(
                    archive, answer.latest, install,
                    progress=lambda done, total: self.update_progress.emit('unpack', done, total))
                self.update_staged.emit(staged)
            except updates.UpdateError as error:
                self.update_stopped.emit(str(error))
            except Exception as error:          # reported, never fatal
                log.exception('the update failed')
                self.update_stopped.emit(f'The update failed: {error}')

        threading.Thread(target=work, name='grabbit-update-install', daemon=True).start()

    def _on_update_progress(self, phase: str, done: int, total: int):
        dialog = self._update_dialog
        if dialog is None:
            return
        if phase == 'download':
            dialog.setLabelText(f'Downloading {APP_NAME} {self._update_answer.latest}… '
                                f'{done / 1e6:.0f} of {total / 1e6:.0f} MB')
        else:
            # Past the point of cancelling: what is left is quick, and all of
            # it happens beside the install rather than in it.
            dialog.setCancelButton(None)
            dialog.setLabelText('Verifying the new version…')
        dialog.setValue(int(done * 100 / max(1, total)))

    def _on_update_staged(self, staged):
        answer = self._update_answer
        if self._update_dialog is not None:
            self._update_dialog.setLabelText('Restarting to finish the update…')
            QApplication.processEvents()
        try:
            selfupdate.launch_helper(selfupdate.install_dir(), staged, answer.latest)
        except OSError as error:
            self._on_update_stopped(f'The installer could not be started: {error}')
            return
        log.info('restarting into %s', answer.latest)
        self.quit_app()

    def _on_update_stopped(self, message: str):
        self._installing = False
        if self._update_dialog is not None:
            self._update_dialog.close()
            self._update_dialog = None
        if self._update_answer is not None:
            self.update_banner.show()
        if self._update_cancel.is_set():
            self.statusBar().showMessage('Update cancelled.', 6000)
            return
        log.warning('the update did not go in: %s', message)
        self.toasts.show('Grabbit could not update', message, error=True)

    def _show_update_failed(self, version: str):
        # The button shows the updater's log, which says why.
        self.toasts.show('Grabbit could not update', f'{version} was not installed.', error=True,
                         action=('Show in folder', lambda: reveal_in_explorer(str(selfupdate.log_path()))))

    def _clean_up_after_updates(self):
        if not self._installing:
            threading.Thread(target=selfupdate.cleanup, name='grabbit-update-cleanup',
                             daemon=True).start()

    def _open_release_page(self):
        answer = self._update_answer
        QDesktopServices.openUrl(QUrl(answer.release.page if answer else updates.RELEASES_PAGE))

    def _ask_limit(self, which: str):
        current = (self.settings.download_limit_kib if which == 'download'
                   else self.settings.upload_limit_kib)
        value, ok = QInputDialog.getInt(
            self, f'{which.title()} limit', f'{which.title()} speed limit in KiB/s (0 = unlimited):',
            current, 0, 10_000_000, 64)
        if ok:
            if which == 'download':
                self.engine.set_speed_limits(value, self.settings.upload_limit_kib)
            else:
                self.engine.set_speed_limits(self.settings.download_limit_kib, value)
            if self.settings_page:
                self.settings_page.reload(f'{which}_limit_kib')
            self._on_stats(self.engine.last_stats)

    # ------------------------------------------------------------- list glue
    def _selected_ids(self) -> list:
        ids = []
        for index in self.view.selectionModel().selectedRows():
            task_id = index.data(TASK_ID_ROLE)
            if task_id:
                ids.append(task_id)
        return ids

    def _update_empty(self, *_):
        """The empty list's line: how to start, with nothing at all - or that this filter has none."""
        if self.proxy.rowCount():
            self.empty_label.hide()
            return
        if not self.model.rowCount():
            self.empty_label.set('download', 'No downloads yet', 'Paste a link (Ctrl+N) or drop a torrent file here.')
        else:
            self.empty_label.set('filter', 'Nothing matches this filter')
        self.empty_label.setGeometry(self.view.viewport().rect())
        self.empty_label.show()

    def eventFilter(self, watched, event):
        if watched is self.view.viewport() and event.type() == QEvent.Resize:
            self.empty_label.setGeometry(self.view.viewport().rect())
        return super().eventFilter(watched, event)

    def _on_selection_changed(self):
        ids = self._selected_ids()
        self.details.set_task(ids[0] if ids else '')
        self.graph.select(ids[:1] or None)
        self._update_actions()

    def _on_double_click(self, index):
        task = self.engine.store.get(index.data(TASK_ID_ROLE))
        if not task:
            return
        if task.state == State.COMPLETED:
            if not open_path(shown_path(task)):
                open_path(task.save_dir)
        elif task.state == State.PAUSED:
            self.engine.resume([task.id])
        else:
            self.engine.pause([task.id])

    def _update_actions(self):
        # none while Settings is up: nothing acts on a list that can't be seen
        ids = [] if self.settings_page else self._selected_ids()
        tasks = [self.engine.store.get(i) for i in ids]
        tasks = [t for t in tasks if t]
        self.action_pause.setEnabled(any(t.state in RUNNING_STATES or t.state == State.QUEUED
                                         for t in tasks))
        self.action_resume.setEnabled(any(t.state in (State.PAUSED, State.ERROR) for t in tasks))
        self.action_remove.setEnabled(bool(tasks))
        self.action_open_folder.setEnabled(bool(tasks))

    def _show_context_menu(self, position: QPoint):
        ids = self._selected_ids()
        if not ids:
            return
        task = self.engine.store.get(ids[0])
        menu = QMenu(self)
        menu.addAction(self.action_resume)
        menu.addAction(self.action_pause)
        menu.addSeparator()
        if task and task.kind == KIND_MEDIA:
            menu.addAction(icons.icon('play'), 'Watch', lambda: self.watch_task(task))
        if task and task.state == State.COMPLETED:
            menu.addAction('Open file', lambda: self._on_double_click(
                self.view.selectionModel().selectedRows()[0]))
        menu.addAction('Open containing folder', self.open_containing_folder)
        menu.addSeparator()
        menu.addAction('Copy link', lambda: QGuiApplication.clipboard().setText(
            '\n'.join(self.engine.store.get(i).source for i in ids if self.engine.store.get(i))))
        if task and task.is_torrent and task.info_hash:
            menu.addAction('Copy magnet link', lambda: QGuiApplication.clipboard().setText(
                f'magnet:?xt=urn:btih:{task.info_hash}'))
        menu.addSeparator()
        menu.addAction(self.action_remove)
        menu.addAction('Remove and delete files…', lambda: self.remove_selected(True))
        menu.exec(self.view.viewport().mapToGlobal(position))

    def _show_header_menu(self, position: QPoint):
        from .transfer_model import HEADERS
        menu = QMenu(self)
        header = self.view.header()
        for column, label in enumerate(HEADERS):
            action = menu.addAction(label)
            action.setCheckable(True)
            action.setChecked(not header.isSectionHidden(column))
            action.setEnabled(column != COL_NAME)
            action.toggled.connect(lambda checked, c=column: header.setSectionHidden(c, not checked))
        menu.exec(header.mapToGlobal(position))

    def _on_sidebar_clicked(self, item):
        role = item.data(Qt.UserRole)
        if role and role[0] == 'view':
            self.show_graph(item.checkState() != Qt.Checked)

    def show_graph(self, visible: bool):
        """Turn the speed graph on or off, keeping the sidebar and menu honest."""
        visible = bool(visible)
        if self.action_graph.isChecked() != visible:
            self.action_graph.setChecked(visible)  # toggled calls us, including on layout restore
            return
        was_hidden = self.graph.isHidden()
        self.graph.setVisible(visible)
        self.graph_item.setCheckState(Qt.Checked if visible else Qt.Unchecked)
        self.settings.show_graph = visible

        if visible:
            sizes = self.vertical_splitter.sizes()
            if sizes[1] < 80:
                # First time, or after being hidden: about half the window, as
                # a starting point. Once it has been dragged, that height is
                # what comes back.
                total = max(360, self.vertical_splitter.height())
                details = min(sizes[2] or int(total * 0.22), int(total * 0.35))
                graph = int(total * 0.45)
                self.vertical_splitter.setSizes(
                    [max(120, total - graph - details), graph, details])
            self.graph.select(self._selected_ids()[:1] or None)
            if was_hidden:
                self.graph.push_tasks(self.engine.store)
                self._ui_timer.start()         # one second from the initial sample
        elif not self._status_visible:
            self._ui_timer.stop()

    def _on_filter_changed(self, current, previous):
        if current is None:
            return
        data = current.data(Qt.UserRole)
        if not data:
            return
        which, key = data
        if which == 'status':
            self.proxy.set_status(key)
        else:
            self.proxy.set_kind(key)

    def showEvent(self, event):
        super().showEvent(event)
        self._quit_timer.stop()         # opened again: it isn't to quit after all
        self._status_visible = True
        self._refresh_status()
        if not self._ui_timer.isActive():
            self._ui_timer.start()

    def hideEvent(self, event):
        self._status_visible = False
        if not self.settings.show_graph:
            self._ui_timer.stop()
        super().hideEvent(event)

    def _tick(self):
        # The graph keeps a per-download history even in the tray. Engine
        # polls slow down while idle, so they cannot supply its one-second clock.
        if self._status_visible:
            self._refresh_status()
        if self.settings.show_graph:
            self.graph.push_tasks(self.engine.store)

    def _refresh_status(self):
        """Refresh derived UI when shown and once a second while visible."""
        counts = {}
        active = 0
        for task in self.engine.store:
            counts[task.state] = counts.get(task.state, 0) + 1
            if task.down_speed or task.up_speed:
                active += 1
        total = len(self.engine.store)
        running = sum(counts.get(state, 0) for state in RUNNING_STATES)
        self.count_label.setText(f'  {total} download(s), {running} active  ')
        self.engine_label.setText(
            f'  aria2 {self.engine.aria2_version()} · ready  ' if self.engine.running
            else '  engine stopped  ')
        for row in range(self.sidebar.count()):
            item = self.sidebar.item(row)
            data = item.data(Qt.UserRole)
            if not data:
                continue
            which, key = data
            if which != 'status':
                continue
            if key == 'all':
                count = total
            elif key == 'downloading':
                count = sum(counts.get(s, 0) for s in (State.DOWNLOADING, State.QUEUED,
                                                       State.METADATA, State.EXTRACTING,
                                                       State.PROCESSING))
            elif key == 'seeding':
                count = counts.get(State.SEEDING, 0)
            elif key == 'completed':
                count = counts.get(State.COMPLETED, 0)
            elif key == 'paused':
                count = counts.get(State.PAUSED, 0)
            elif key == 'error':
                count = counts.get(State.ERROR, 0)
            elif key == 'active':
                count = active
            else:
                count = total - active
            item.setData(suitesettings.COUNT, count or None)
        if self.details.task_id:
            self.details.refresh()

    # -------------------------------------------------------- clipboard/drops
    def _on_clipboard(self):
        if not self.settings.watch_clipboard:
            return
        text = (QGuiApplication.clipboard().text() or '').strip()
        if not text or text == self._clipboard_seen or len(text) > 4000:
            return
        links = extract_links(text)
        if not links:
            return
        self._clipboard_seen = text
        if any(self.engine.store.find_source(link) for link in links):
            return
        self._banner_links = links
        first = links[0]
        extra = f' and {len(links) - 1} more' if len(links) > 1 else ''
        self.banner_label.setText(f'Link copied: {first[:90]}{extra}')
        self.banner.show()
        if not self.isVisible() or self.isMinimized():
            self._copied = (secrets.token_hex(4), list(links))      # never the link itself in the id
            self.tray.notify('Copied link', 'Click to download it.', 4000,
                             click=f'copied:{self._copied[0]}', button='Download')

    def _banner_accept(self):
        self.open_add_dialog('\n'.join(getattr(self, '_banner_links', [])))

    def dragEnterEvent(self, event):
        if event.mimeData().hasUrls() or event.mimeData().hasText():
            event.acceptProposedAction()

    def dropEvent(self, event):
        mime = event.mimeData()
        torrents, links = [], []
        for url in mime.urls():
            if url.isLocalFile():
                path = url.toLocalFile()
                if path.lower().endswith('.torrent'):
                    torrents.append(path)
            else:
                links.append(url.toString())
        if mime.hasText():
            links.extend(extract_links(mime.text()))
        if torrents:
            self._covered_by_add()
            with _freed(AddDialog(self.settings, self)) as dialog:
                for path in torrents:
                    dialog.add_torrent_file(path)
                if links:
                    dialog.input.setPlainText('\n'.join(links))
                if dialog.exec() == QDialog.Accepted:
                    self._run_requests(dialog.requests, dialog.save_dir, dialog.start_now)
        elif links:
            self.open_add_dialog('\n'.join(dict.fromkeys(links)))
        event.acceptProposedAction()

    def handle_links(self, links):
        """Links passed on the command line or from a second instance."""
        if not links:
            self._restore_window()
            return
        magnets = [link for link in links if link.lower().startswith('magnet:')]
        torrents = [link for link in links if link.lower().endswith('.torrent') and os.path.isfile(link)]
        others = [link for link in links if link not in magnets and link not in torrents]
        self._restore_window()
        if torrents:
            self._covered_by_add()
            with _freed(AddDialog(self.settings, self)) as dialog:
                for path in torrents:
                    dialog.add_torrent_file(path)
                if dialog.exec() == QDialog.Accepted:
                    self._run_requests(dialog.requests, dialog.save_dir, dialog.start_now)
        if magnets or others:
            self.open_add_dialog('\n'.join(magnets + others))

    # ------------------------------------------------------------ window life
    def _restore_window(self):
        self.showNormal()
        self.raise_()
        self.activateWindow()

    def _restore_layout(self):
        for value, target in ((self.settings.window_geometry, self.restoreGeometry),
                              (self.settings.window_state, self.restoreState)):
            if value:
                try:
                    target(QByteArray.fromBase64(value.encode('ascii')))
                except Exception:
                    pass
        if self.settings.header_state:
            try:
                self.view.header().restore(QByteArray.fromBase64(self.settings.header_state.encode('ascii')))
            except Exception:
                pass
        for value, splitter in ((self.settings.splitter_state, self.splitter),
                                (self.settings.details_splitter_state, self.vertical_splitter)):
            if value:
                try:
                    splitter.restoreState(QByteArray.fromBase64(value.encode('ascii')))
                except Exception:
                    pass
        # The sidebar is a fixed width: its slot no wider, whatever an older layout remembered (a
        # wider one left a blank strip beside it).
        sizes = self.splitter.sizes()
        self.splitter.setSizes([self.sidebar.width(), max(1, sum(sizes) - self.sidebar.width())])
        # After the splitter, so a remembered height survives being shown.
        if self.settings.show_graph:
            self.show_graph(True)

    def _save_layout(self):
        def encode(data: QByteArray) -> str:
            return bytes(data.toBase64()).decode('ascii')

        self.settings.window_geometry = encode(self.saveGeometry())
        self.settings.window_state = encode(self.saveState())
        self.settings.header_state = encode(self.view.header().remembered())
        self.settings.splitter_state = encode(self.splitter.saveState())
        self.settings.details_splitter_state = encode(self.vertical_splitter.saveState())
        try:
            self.settings.save()
        except OSError as error:        # a full disk: quitting goes on
            log.error('could not save the window layout: %s', error)

    def quit_app(self):
        self._closing = True
        self.close()
        QApplication.instance().quit()

    def closeEvent(self, event):
        # Windows signing out is not someone closing the window: nothing waits or holds that up.
        if not self._closing and not self.signing_out:
            keep = self.settings.close_to_tray or self.background
            if keep or self._under_way() is not None:
                event.ignore()
                self._leave_settings_for_close()        # closing the window leaves Settings
                self.hide()
                if not keep:
                    self._quit_once_done()
                elif self.settings.close_to_tray:
                    self.tray.notify(APP_NAME, 'Grabbit is still running in the notification area.', 3000)
                return
        self._closing = True
        self._quit_timer.stop()
        self._leave_settings_for_close()    # or the layout would be saved with the toolbar put away
        # Get off the screen first: everything below is bookkeeping, and a
        # window that lingers while it happens just looks stuck.
        self.hide()
        self.tray.stop()
        QApplication.processEvents()

        self._save_layout()
        self.engine.shutdown()
        from .. import streamserver
        streamserver.server().stop()
        event.accept()
        # The app keeps running with no windows open (so the tray option works),
        # so closing for real has to end it explicitly.
        QApplication.instance().quit()

    def _under_way(self):
        """How many downloads closing should wait for, or None when nothing is going on."""
        jobs = [task_id for task_id, job in list(self.engine._media_jobs.items())
                if not job.paused or job.converting]    # FFmpeg at work goes on through a pause
        tasks = {task.id for task in self.engine.store
                 if self.engine.running and (task.state in UNDER_WAY
                                             # paused for a game, to go on after it
                                             or task.game_paused and not task.completed_at)}
        tasks.update(jobs, self._pending_magnets)
        # A removed one's files still going, or a question of ours still up (which files of a
        # torrent, a link added from the tray).
        if tasks or self.engine._clearing or self.engine._deleting or QApplication.activeModalWidget():
            return len(tasks)
        return None

    def _quit_once_done(self):
        count = self._under_way()
        self._idle_since = None
        self._quit_timer.start()
        if count:
            downloads = '1 download' if count == 1 else f'{count} downloads'
            self.tray.notify(APP_NAME, f'Grabbit is finishing {downloads} and will then quit.', 5000)

    def _quit_when_done(self):
        if self._under_way() is not None:
            self._idle_since = None
        elif self._idle_since is None:
            self._idle_since = time.monotonic()
        elif time.monotonic() - self._idle_since >= IDLE_BEFORE_QUIT:
            self.quit_app()
