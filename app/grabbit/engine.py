"""The download engine: owns aria2, the task list and the media jobs.

Threading: tasks are only ever touched on the GUI thread. A poller thread
reads aria2's status and hands snapshots over via a Qt signal; media jobs run
on their own threads and report through the same mechanism.
"""

import base64
import functools
import logging
import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor

from PySide6.QtCore import QObject, QTimer, Signal

from . import ondisk
from .aria2rpc import Aria2Client, Aria2Error, Aria2Process
from .paths import find_tool, logs_dir, torrents_dir
from .tasks import (KIND_HTTP, KIND_IMAGE, KIND_MAGNET, KIND_MEDIA, KIND_TORRENT,
                    BUSY_STATES, CANT_PAUSE_NOTE, FINISHED_STATES, State, Task, TaskStore, direct_options,
                    checkpoint_direct, note_file, note_out, note_reported, remove_empty_folders, task_paths)
from .torrentmeta import parse_magnet, parse_torrent, select_file_spec
from .util import (ipv6_available, path_inside, safe_filename, send_to_recycle_bin, site_name, sweep_clips,
                   unique_path)

log = logging.getLogger(__name__)

POLL_KEYS = ['gid', 'status', 'totalLength', 'completedLength', 'uploadLength',
             'downloadSpeed', 'uploadSpeed', 'connections', 'numSeeders', 'seeder',
             'errorCode', 'errorMessage', 'infoHash', 'followedBy', 'verifiedLength',
             'verifyIntegrityPending']

# While a full-screen game is in front and downloads are to slow down (chosen in Hanami): at most
# this much, in KiB/s. Upload most of all, which a game's ping feels first.
GAME_DOWN_KIB, GAME_UP_KIB = 1024, 64

DEFAULT_UA = ('Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 '
              '(KHTML, like Gecko) Chrome/141.0.0.0 Safari/537.36')


POLL_MS = 1000           # ms between looks at aria2 while something downloads or seeds
POLL_IDLE_MS = 5000      # and while nothing does

# What a poll can change in a task: what is stored and worth saving at once, the counts
# (saved now and then), and what is only shown.
KEPT = ('state', 'error', 'gid', 'info_hash', 'torrent_file', 'name', 'file_path', 'completed_at')
COUNTS = ('total', 'done', 'uploaded')
SHOWN = ('down_speed', 'up_speed', 'connections', 'seeds', 'eta', 'progress_note')


class Engine(QObject):
    tasks_updated = Signal(list)      # [task_id, ...] changed this tick
    task_added = Signal(str)
    task_removed = Signal(str)
    task_finished = Signal(str)       # finished successfully (for notifications)
    magnet_ready = Signal(str)        # torrent metadata arrived, ready to configure
    global_stats = Signal(dict)
    engine_message = Signal(str, str)  # level ('info'|'warning'|'error'), text

    _snapshot_ready = Signal(object)
    _media_event = Signal(str, str, object)
    _deferred_result = Signal(object, object)   # (callback, value) back on the GUI thread

    def __init__(self, settings, parent=None):
        super().__init__(parent)
        self.settings = settings
        self.store = TaskStore()
        self.store.load()
        self.process: Aria2Process | None = None
        self.client: Aria2Client | None = None
        self.running = False
        self.last_stats = {}

        self._executor = ThreadPoolExecutor(max_workers=4, thread_name_prefix='grabbit')
        self._poll_timer = QTimer(self)
        self._poll_timer.setInterval(POLL_MS)
        self._poll_timer.timeout.connect(self._poll)
        self._save_timer = QTimer(self)
        self._save_timer.setInterval(3000)
        self._save_timer.timeout.connect(lambda: self.store.save())
        self._polling = False

        self.game_mode = ''                # 'slow' or 'pause' while a full-screen game is in front

        self._media_jobs: dict = {}        # task_id -> MediaJob
        self._media_queue: list = []
        self._media_gids: dict = {}        # aria2 gid -> task_id (parts of media jobs)
        self._looks: dict = {}             # task_id -> the look at its files under way (ondisk)
        self._clearing: list = []          # folders a removed download's file is being deleted from
        self._held: set = set()            # task_ids waiting for that before they start
        self._deleting: set = set()        # removed task_ids whose files are not all gone yet
        self._named: set = set()           # gids whose file's name aria2 was asked for (_note_out)

        self._snapshot_ready.connect(self._apply_snapshot)
        self._media_event.connect(self._on_media_event)
        self._deferred_result.connect(self._run_deferred)

    @staticmethod
    def _run_deferred(callback, value):
        try:
            callback(value)
        except Exception:
            log.exception('deferred callback failed')

    # ------------------------------------------------------------------ setup
    def start(self) -> bool:
        threading.Thread(target=sweep_clips, name='grabbit-sweep', daemon=True).start()
        exe = find_tool('aria2c')
        if not exe:
            self.engine_message.emit('error', 'aria2c.exe was not found next to Grabbit.')
            return False
        self.process = Aria2Process(exe, self._aria2_options(), logs_dir() / 'aria2.log')
        try:
            self.client = self.process.start()
        except Aria2Error as exc:
            self.engine_message.emit('error', f'Could not start the download engine: {exc}')
            return False
        self.running = True
        self._restore_tasks()
        self._poll_timer.start()
        self._save_timer.start()
        return True

    def aria2_version(self) -> str:
        return self.process.version if self.process else ''

    def _aria2_options(self) -> dict:
        s = self.settings
        port = str(s.bt_port)
        options = {
            'dir': s.download_dir,
            'continue': 'true',
            'max-concurrent-downloads': str(max(1, s.max_active_downloads)),
            'max-connection-per-server': str(max(1, min(16, s.connections_per_server))),
            'split': str(max(1, min(64, s.connections_per_server))),
            'min-split-size': f'{max(1, s.min_split_size_mb)}M',
            'file-allocation': 'none',
            'disk-cache': '32M',
            'max-tries': '5',
            'retry-wait': '5',
            'connect-timeout': '30',
            'timeout': '60',
            'allow-overwrite': 'false',
            'auto-file-renaming': 'true',
            'content-disposition-default-utf8': 'true',
            'check-certificate': 'true',
            'max-download-result': '1000',
            'keep-unfinished-download-result': 'true',
            # Resume data stays close to current, so nothing meaningful is lost
            # when aria2 is told to exit without Grabbit waiting for it.
            'auto-save-interval': '15',
            'user-agent': s.user_agent or DEFAULT_UA,
            'bt-save-metadata': 'true',
            # Grabbit keeps its own .torrent copies and adds them explicitly.
            # Letting aria2 pick up a saved one turns a metadata-only magnet
            # into a full content download inside Grabbit's data folder.
            'bt-load-saved-metadata': 'false',
            'rpc-save-upload-metadata': 'false',
            'bt-detach-seed-only': 'true',
            'bt-max-peers': str(max(0, s.max_peers)),
            'enable-dht': 'true' if s.enable_dht else 'false',
            'dht-file-path': str(logs_dir().parent / 'dht.dat'),
            'dht-file-path6': str(logs_dir().parent / 'dht6.dat'),
            'listen-port': port,
            'dht-listen-port': port,
            'bt-enable-lpd': 'true' if s.enable_lpd else 'false',
            'enable-peer-exchange': 'true' if s.enable_pex else 'false',
            'bt-require-crypto': 'true' if s.require_encryption else 'false',
            'seed-ratio': str(max(0.0, s.seed_ratio)),
        }
        if s.enable_dht:
            # Without an entry point a fresh DHT routing table can never bootstrap.
            options['dht-entry-point'] = 'dht.transmissionbt.com:6881'
        use_ipv6 = ipv6_available() if s.ipv6_mode == 'auto' else s.ipv6_mode == 'on'
        if use_ipv6:
            options['enable-dht6'] = options['enable-dht']
            if s.enable_dht:
                options['dht-entry-point6'] = 'dht.libtorrent.org:25401'
        else:
            # Without a working IPv6 route, aria2 aborts tracker announces on the
            # first 'network unreachable' instead of falling back to IPv4.
            options['disable-ipv6'] = 'true'
        if not s.seed_after_download:
            options['seed-time'] = '0'
        elif s.seed_time_minutes > 0:
            options['seed-time'] = str(s.seed_time_minutes)
        if s.download_limit_kib > 0:
            options['max-overall-download-limit'] = f'{s.download_limit_kib}K'
        if s.upload_limit_kib > 0:
            options['max-overall-upload-limit'] = f'{s.upload_limit_kib}K'
        if s.proxy:
            options['all-proxy'] = s.proxy
        trackers = [t.strip() for t in (s.extra_trackers or '').splitlines() if t.strip()]
        if trackers:
            options['bt-tracker'] = ','.join(trackers)
        for line in (s.aria2_extra_options or '').splitlines():
            line = line.strip().lstrip('-')
            if line and '=' in line and not line.startswith('#'):
                key, _, value = line.partition('=')
                options[key.strip()] = value.strip()
        return options

    def apply_settings(self):
        """Push settings that aria2 can change without a restart."""
        if not self.client:
            return
        s = self.settings
        options = {
            'max-concurrent-downloads': str(max(1, s.max_active_downloads)),
            'max-overall-download-limit': f'{self.limits()[0]}K',
            'max-overall-upload-limit': f'{self.limits()[1]}K',
            'max-connection-per-server': str(max(1, min(16, s.connections_per_server))),
            'split': str(max(1, min(64, s.connections_per_server))),
            'min-split-size': f'{max(1, s.min_split_size_mb)}M',
            'dir': s.download_dir,
        }
        self._submit(lambda: self.client.call('aria2.changeGlobalOption', options))
        self._pump_media()

    def limits(self) -> tuple[int, int]:
        """The download and upload limits in force, in KiB/s (0: none) - lower while a game is in
        front, if downloads are to slow down then."""
        down, up = max(0, self.settings.download_limit_kib), max(0, self.settings.upload_limit_kib)
        if self.game_mode == 'slow':
            down = min(down, GAME_DOWN_KIB) if down else GAME_DOWN_KIB
            up = min(up, GAME_UP_KIB) if up else GAME_UP_KIB
        return down, up

    def game(self, quiet: bool, how: str) -> None:
        """A full-screen game came to the front (quiet), or left it. Meanwhile downloads slow down
        or pause, as chosen in Hanami (how: 'slow', 'pause' or 'keep'); after, they go on as before."""
        if quiet and not self.game_mode and how in ('slow', 'pause'):
            self.game_mode = how
            if how == 'pause':
                busy = [task.id for task in self.store if task.state in BUSY_STATES]
                self.pause(busy)
                for task_id in busy:
                    task = self.store.get(task_id)
                    if task.state == State.PAUSED:          # not one that could not be
                        task.game_paused = True
                self.store.mark_dirty()
            else:
                self.apply_settings()
        elif not quiet and self.game_mode:
            was, self.game_mode = self.game_mode, ''
            if was == 'pause':
                ours = [task for task in self.store if task.game_paused]
                paused = [task.id for task in ours if task.state == State.PAUSED]
                for task in ours:
                    task.game_paused = False
                self.store.mark_dirty()
                self.resume(paused)
            else:
                self.apply_settings()

    def shutdown(self, wait_for_aria2: bool = False):
        self.running = False
        self._poll_timer.stop()
        self._save_timer.stop()
        self.release_jobs()
        checkpoint_direct(self.store, self.client)
        self.store.save(force=True)
        self._executor.shutdown(wait=False)
        if self.process:
            self.process.stop(wait=wait_for_aria2)
        self.process = None
        self.client = None

    def release_jobs(self):
        """Quitting: a paused video's threads are waiting (MediaJob._hold), and Python
        waits for them in turn before it ends."""
        for job in list(self._media_jobs.values()):
            job.cancel()

    def _submit(self, fn):
        if self.running or self.client:
            self._executor.submit(self._guard, fn)

    @staticmethod
    def _guard(fn):
        try:
            fn()
        except Aria2Error as exc:
            log.warning('aria2 call failed: %s', exc)
        except Exception:
            log.exception('engine task failed')

    # -------------------------------------------------------------- restoring
    def _restore_tasks(self):
        if self.game_mode != 'pause':
            # Quit while a game had paused them, and no game is in front now.
            for task in self.store:
                if task.game_paused:
                    task.game_paused = False
                    if task.state == State.PAUSED:
                        task.state = (State.SEEDING if task.kind == KIND_TORRENT and task.completed_at
                                      else State.QUEUED)
        for task in self.store:
            try:
                if task.state in FINISHED_STATES:
                    continue
                if task.kind == KIND_MEDIA:
                    if task.state != State.PAUSED:
                        task.state = State.QUEUED
                        self._media_queue.append(task.id)
                elif task.kind in (KIND_HTTP, KIND_IMAGE):
                    self._add_uri_task(task, paused=task.state == State.PAUSED)
                elif task.kind == KIND_TORRENT and task.torrent_file and os.path.exists(task.torrent_file):
                    self._add_torrent_task(task, paused=task.state == State.PAUSED,
                                           seed_only=task.state == State.SEEDING)
                elif task.kind == KIND_MAGNET:
                    if task.torrent_file and os.path.exists(task.torrent_file):
                        # Metadata is already on disk - wait for the user to pick
                        # files rather than bothering the swarm again.
                        task.state = State.PAUSED
                        task.progress_note = 'Ready to start'
                    else:
                        self._add_magnet_task(task, paused=task.state == State.PAUSED)
            except Aria2Error as exc:
                task.state = State.ERROR
                task.error = str(exc)
        self.store.mark_dirty()
        # Videos carry on once the window is up, as starting one loads yt-dlp.
        QTimer.singleShot(0, self._pump_media)

    # ---------------------------------------------------------------- adding
    def _register(self, task: Task) -> Task:
        self.store.add(task)
        self.task_added.emit(task.id)
        return task

    def add_direct(self, url: str, save_dir: str = '', name: str = '', headers=None,
                   site: str = '', kind: str = KIND_HTTP, thumbnail: str = '',
                   start: bool = True, mirrors=None, checksum: str = '') -> Task:
        save_dir = save_dir or self.settings.download_dir
        task = Task(kind=kind, source=url, save_dir=save_dir, site=site or site_name(url),
                    thumbnail=thumbnail, headers=list(headers or []),
                    mirrors=[m for m in (mirrors or []) if m and m != url], checksum=checksum)
        if name:
            task.name = safe_filename(name)
            task.out = task.name
        else:
            task.name = _name_from_url(url)
        task.state = State.QUEUED if start else State.PAUSED
        self._register(task)
        self._add_uri_task(task, paused=not start)
        self.store.mark_dirty()
        return task

    def _add_uri_task(self, task: Task, paused: bool = False):
        if self._wait_for_clearing(task, functools.partial(self._add_uri_task, task)):
            return
        options = {**direct_options(task), 'gid': _gid_for(task)}
        self._named.discard(options['gid'])
        if task.headers:
            options['header'] = list(task.headers)
        if task.checksum:
            options['checksum'] = task.checksum
        if paused:
            options['pause'] = 'true'
        try:
            # Extra sources are mirrors of the same file; aria2 uses them together.
            task.gid = self.client.call('aria2.addUri', [task.source, *task.mirrors], options)
            task.error = ''
        except Aria2Error as exc:
            task.state = State.ERROR
            task.error = str(exc)

    def add_magnet(self, magnet: str, save_dir: str = '', start: bool = True) -> Task | None:
        info = parse_magnet(magnet)
        if not info.get('info_hash'):
            self.engine_message.emit('error', 'That magnet link has no usable BitTorrent hash.')
            return None
        existing = self.store.by_info_hash(info['info_hash'])
        if existing:
            self.engine_message.emit('warning', f'“{existing.name or "That torrent"}” is already in the list.')
            return None
        task = Task(kind=KIND_MAGNET, source=magnet, save_dir=save_dir or self.settings.download_dir,
                    name=info.get('name') or f'Magnet {info["info_hash"][:8]}',
                    info_hash=info['info_hash'], state=State.METADATA if start else State.PAUSED)
        self._register(task)

        # Already fetched this magnet's metadata before? Skip straight to the
        # file picker instead of asking the swarm again.
        cached = torrents_dir() / f'{info["info_hash"].lower()}.torrent'
        if cached.exists():
            task.torrent_file = str(cached)
            task.state = State.PAUSED
            task.progress_note = 'Ready to start'
            try:
                meta = parse_torrent(cached.read_bytes())
                task.name = meta.name or task.name
                task.total = meta.total_size
            except Exception:
                task.torrent_file = ''
            if task.torrent_file:
                self.store.mark_dirty()
                if start:
                    self.magnet_ready.emit(task.id)
                return task

        self._add_magnet_task(task, paused=not start)
        self.store.mark_dirty()
        return task

    def _add_magnet_task(self, task: Task, paused: bool = False):
        """Phase 1 of a magnet: fetch metadata only, save the .torrent privately."""
        options = {
            'dir': str(torrents_dir()),
            'gid': _gid_for(task),
            'bt-metadata-only': 'true',
            'bt-save-metadata': 'true',
            'bt-load-saved-metadata': 'false',   # never download content in here
            'follow-torrent': 'false',
        }
        if paused:
            options['pause'] = 'true'
        try:
            task.gid = self.client.call('aria2.addUri', [task.source], options)
            task.error = ''
        except Aria2Error as exc:
            task.state = State.ERROR
            task.error = str(exc)

    def add_torrent(self, data: bytes, save_dir: str = '', selected: list | None = None,
                    start: bool = True, source: str = '') -> Task | None:
        try:
            meta = parse_torrent(data)
        except Exception as exc:
            self.engine_message.emit('error', f'That torrent file could not be read: {exc}')
            return None
        existing = self.store.by_info_hash(meta.info_hash)
        if existing:
            self.engine_message.emit('warning', f'“{existing.name or meta.name}” is already in the list.')
            return None

        path = torrents_dir() / f'{meta.info_hash or int(time.time())}.torrent'
        try:
            path.write_bytes(data)
        except OSError as exc:
            self.engine_message.emit('error', f'Could not store the torrent file: {exc}')
            return None

        task = Task(kind=KIND_TORRENT, source=source or f'magnet:?xt=urn:btih:{meta.info_hash}',
                    name=meta.name, save_dir=save_dir or self.settings.download_dir,
                    info_hash=meta.info_hash, torrent_file=str(path),
                    total=meta.total_size, state=State.QUEUED if start else State.PAUSED)
        if selected is not None:
            task.select_files = select_file_spec(selected, len(meta.files))
            task.total = sum(f.length for f in meta.files
                             if not task.select_files or f.index in set(selected))
        self._register(task)
        self._add_torrent_task(task, paused=not start)
        self.store.mark_dirty()
        return task

    def _add_torrent_task(self, task: Task, paused: bool = False, seed_only: bool = False,
                          verdict: str = ''):
        if self._wait_for_clearing(task, functools.partial(self._add_torrent_task, task, seed_only=seed_only)):
            return
        try:
            with open(task.torrent_file, 'rb') as handle:
                data = handle.read()
        except OSError as exc:
            task.state, task.error = State.ERROR, f'torrent file missing: {exc}'
            return
        self._looks.pop(task.id, None)
        if not verdict and not seed_only and ondisk.needs_look(task.save_dir, data):
            # Its file is there without aria2's control file, which aria2 refuses outright.
            self._look_first(task, data, paused)
            return
        if verdict == ondisk.OTHER:
            # What is there isn't this download's: nothing for removing it to take (task_paths).
            task.gid, task.done, task.completed_at, task.file_path = '', 0, 0.0, ''
            task.not_own = None
            task.state = State.ERROR
            task.error = (f'Another file named “{task.name}” is already in {task.save_dir}. '
                          'Move or rename it, then start this again.')
            return
        if task.not_own is None and not (task.gid or task.done or task.completed_at):
            task.not_own = ondisk.already_there(task.save_dir, data, task.select_files)
        options = {
            'dir': task.save_dir,
            'gid': _gid_for(task),
            'continue': 'true',
        }
        if verdict == ondisk.CHECK:
            # The pieces already there are hashed, and only those missing or wrong are fetched.
            options['check-integrity'] = 'true'
        if task.select_files:
            options['select-file'] = task.select_files
        if paused:
            options['pause'] = 'true'
        if seed_only:
            options['bt-seed-unverified'] = 'true'
        try:
            task.gid = self.client.call('aria2.addTorrent',
                                        base64.b64encode(data).decode('ascii'), [], options)
            task.error = ''
        except Aria2Error as exc:
            task.state = State.ERROR
            task.error = str(exc)

    def _look_first(self, task: Task, data: bytes, paused: bool):
        """Hash a few of the pieces already there (ondisk.look) off the window's thread, then
        hand the torrent to aria2 as that says."""
        token = object()
        self._looks[task.id] = token
        task.state = State.CHECKING
        task.progress_note = ''
        save_dir, select = task.save_dir, task.select_files

        def work():
            try:
                verdict = ondisk.look(save_dir, data, select)
            except OSError as exc:
                verdict = exc
            self._deferred_result.emit(done, verdict)

        def done(verdict):
            if self._looks.get(task.id) is not token or self.store.get(task.id) is not task:
                return                  # removed, or started again, meanwhile
            self._looks.pop(task.id, None)
            if isinstance(verdict, OSError):
                task.state = State.ERROR
                task.error = f'Could not read the file already there: {verdict}'
            else:
                still_paused = paused or task.state == State.PAUSED
                task.state = State.PAUSED if still_paused else State.QUEUED
                self._add_torrent_task(task, paused=still_paused, verdict=verdict)
            self.store.mark_dirty()
            self.tasks_updated.emit([task.id])

        self._executor.submit(self._guard, work)

    def start_torrent_from_metadata(self, task: Task, selected: list | None,
                                    save_dir: str = '', start: bool = True):
        """Second phase of a magnet: metadata is in, download the content."""
        if not task.torrent_file or not os.path.exists(task.torrent_file):
            task.state, task.error = State.ERROR, 'torrent metadata went missing'
            return
        try:
            meta = parse_torrent(open(task.torrent_file, 'rb').read())
        except Exception as exc:
            task.state, task.error = State.ERROR, f'unreadable metadata: {exc}'
            return
        task.kind = KIND_TORRENT
        task.name = meta.name or task.name
        task.save_dir = save_dir or task.save_dir
        task.total = meta.total_size
        if selected is not None:
            task.select_files = select_file_spec(selected, len(meta.files))
            chosen = set(selected)
            task.total = sum(f.length for f in meta.files if not task.select_files or f.index in chosen)
        task.state = State.QUEUED if start else State.PAUSED
        task.done = 0
        self._add_torrent_task(task, paused=not start)
        self.store.mark_dirty()
        self.tasks_updated.emit([task.id])

    def add_media(self, item, probe_result, quality: str = '', container: str = '',
                  save_dir: str = '', start: bool = True, frame_at: float = 0.0,
                  frame_format: str = 'png', options: dict | None = None) -> Task:
        """Queue a video/audio item for yt-dlp - or, with quality 'frame', the
        one picture at frame_at seconds into it (grabbit.frames). options are
        what only some choices carry (choices.choice): a bitrate, a sample
        rate, one of the source's own sounds, a GIF's width."""
        save_dir = save_dir or self.settings.download_dir
        if self.settings.site_subfolders and probe_result.site:
            save_dir = os.path.join(save_dir, safe_filename(probe_result.site, 'site', 60))
        task = Task(kind=KIND_MEDIA, source=item.url or probe_result.url, save_dir=save_dir,
                    name=item.title or probe_result.title,
                    site=probe_result.site or site_name(probe_result.url),
                    thumbnail=item.thumbnail or probe_result.thumbnail)
        task.total = item.filesize or 0
        task.media = {
            'quality': quality or self.settings.video_quality,
            'container': container or self.settings.video_container,
            'info': item.info,
            'info_time': time.time() if item.info else 0,
            'parent_url': probe_result.url if len(probe_result.items) > 1 else '',
            'entry_id': item.key,
            'entry_index': item.index,
            'duration': item.duration,
        }
        for key in ('audio_quality', 'sample_rate', 'audio_format', 'gif_width'):
            if (options or {}).get(key):
                task.media[key] = options[key]
        if task.media['quality'] == 'frame':
            from .frames import frame_filename
            task.media['frame_at'] = max(0.0, float(frame_at or 0))
            task.media['frame_format'] = frame_format or 'png'
            task.name = frame_filename(task.name, task.media['frame_at'], task.media['frame_format'])
            task.total = 0                  # a picture, not the video's size
        task.state = State.QUEUED if start else State.PAUSED
        self._register(task)
        if start:
            self._queue_media(task)
        self.store.mark_dirty()
        return task

    def add_image(self, item, probe_result, save_dir: str = '', start: bool = True) -> Task:
        """Queue a photo (carousel slide / slideshow frame) as a direct download."""
        save_dir = save_dir or self.settings.download_dir
        if self.settings.site_subfolders and probe_result.site:
            save_dir = os.path.join(save_dir, safe_filename(probe_result.site, 'site', 60))
        os.makedirs(save_dir, exist_ok=True)
        ext = item.ext or 'jpg'
        if getattr(item, 'filename', ''):
            base = safe_filename(item.filename)          # the site's own name
        else:
            owner = probe_result.uploader or probe_result.site or 'post'
            post_id = _post_id(probe_result, item)
            base = safe_filename(f'{owner} - {post_id} - {item.index:02d}.{ext}')
        name = os.path.basename(unique_path(save_dir, base))
        headers = [f'{k}: {v}' for k, v in (item.headers or {}).items() if v]
        task = self.add_direct(item.direct_url, save_dir=save_dir, name=name, headers=headers,
                               site=probe_result.site, kind=KIND_IMAGE,
                               thumbnail=item.thumbnail or item.preview, start=start)
        task.total = item.filesize or 0
        return task

    def add_gif_frames(self, url: str, which, frame_format: str = 'png', save_dir: str = '',
                       title: str = '', headers: dict | None = None, start: bool = True) -> Task:
        """Queue a GIF's frames as pictures (grabbit.gifs): frame `which`, an index from 0,
        or gifs.ALL into a folder of their own. It runs as a media job does."""
        from . import gifs
        save_dir = save_dir or self.settings.download_dir
        title = title or os.path.splitext(_name_from_url(url))[0] or 'gif'
        task = Task(kind=KIND_MEDIA, source=url, save_dir=save_dir, site=site_name(url),
                    thumbnail=url)
        task.media = {'quality': 'frame', 'gif': which, 'frame_format': frame_format or 'png',
                      'title': title, 'headers': dict(headers or {})}
        task.name = (gifs.folder_name(title) if which == gifs.ALL
                     else f'{safe_filename(title, "gif", 150)} - frame {int(which) + 1}.{frame_format}')
        task.state = State.QUEUED if start else State.PAUSED
        self._register(task)
        if start:
            self._queue_media(task)
        self.store.mark_dirty()
        return task

    # ------------------------------------------------------------- media jobs
    def _queue_media(self, task: Task):
        if task.id not in self._media_queue and task.id not in self._media_jobs:
            self._media_queue.append(task.id)
        self._pump_media()

    def _media_full(self) -> bool:
        # A paused job waiting on aria2 (MediaJob.check_interrupts) takes up no room.
        running = sum(1 for job in self._media_jobs.values() if not job.paused)
        return running >= max(1, self.settings.max_media_jobs)

    def _pump_media(self):
        while self._media_queue and not self._media_full():
            task_id = self._media_queue.pop(0)
            task = self.store.get(task_id)
            if not task or task.state in FINISHED_STATES or task.state == State.PAUSED:
                continue
            job = self._media_jobs.get(task_id)
            if job:
                # Resumed while the slots were full: its turn now, from where it waits. (A GIF's
                # job stops instead, and is started again once it has, _on_media_event.)
                if not job.stopping:
                    job.resume()
                    task.state = State.DOWNLOADING
                    self.tasks_updated.emit([task_id])
                continue
            callbacks = {
                'emit': lambda tid, event, payload: self._media_event.emit(tid, event, payload),
                'aria2_add': self._media_aria2_add,
                'aria2_status': self._media_aria2_status,
                'aria2_control': self._media_aria2_control,
                'limit': lambda: self.limits()[0],
            }
            if 'gif' in (task.media or {}):
                from .gifs import GifJob                # a GIF's frames, no yt-dlp
                job = GifJob(task, self.settings, callbacks)
            else:
                # media.py brings yt-dlp, the slowest thing Grabbit loads: loaded
                # when a video is first fetched, the window opens without it.
                from . import media as media_mod
                job = media_mod.MediaJob(task, self.settings, callbacks)
            self._media_jobs[task_id] = job
            task.state = State.EXTRACTING
            task.error = ''
            self.tasks_updated.emit([task_id])
            job.start()

    def _media_aria2_add(self, task_id: str, url: str, options: dict) -> str:
        gid = self.client.call('aria2.addUri', [url], options)
        self._media_gids[gid] = task_id
        return gid

    def _media_aria2_status(self, gid: str) -> dict:
        return self.client.call('aria2.tellStatus', gid,
                                ['gid', 'status', 'totalLength', 'completedLength',
                                 'downloadSpeed', 'errorMessage', 'errorCode'])

    def _media_aria2_control(self, gid: str, action: str):
        try:
            if action == 'pause':
                self.client.call('aria2.forcePause', gid)
            elif action == 'unpause':
                self.client.call('aria2.unpause', gid)
            elif action == 'remove':
                self.client.call('aria2.forceRemove', gid)
                self.client.call('aria2.removeDownloadResult', gid)
                self._media_gids.pop(gid, None)
            elif action == 'forget':
                self.client.call('aria2.removeDownloadResult', gid)
                self._media_gids.pop(gid, None)
        except Aria2Error:
            self._media_gids.pop(gid, None)

    def _on_media_event(self, task_id: str, event: str, payload: object):
        task = self.store.get(task_id)
        if not task:
            if event in ('finished', 'error', 'paused', 'cancelled'):
                self._finish_media(task_id)     # removed: its slot is free again
            return
        payload = payload or {}
        previous = task.state
        # Events already on their way when Pause was clicked must not undo it.
        held = task.state in (State.PAUSED, State.QUEUED)
        if event == 'progress':
            task.done = payload.get('done', task.done)
            task.total = payload.get('total', task.total) or task.total
            if not held:
                task.down_speed = int(payload.get('speed') or 0)
                task.eta = payload.get('eta')
                task.progress_note = payload.get('note', '')
                task.state = State.DOWNLOADING
        elif event == 'state':
            if held:
                return
            task.state = payload.get('state', task.state)
            task.progress_note = payload.get('note', '')
            task.down_speed = 0
        elif event == 'log':
            task.add_log(payload.get('message', ''))
        elif event == 'file':
            note_file(task, payload.get('path', ''))
        elif event == 'finished':
            task.state = State.COMPLETED
            task.file_path = payload.get('filepath', '')
            task.name = os.path.basename(task.file_path) or task.name
            size = payload.get('size') or 0
            if size:
                task.total = task.done = size
            else:
                task.done = task.total
            task.completed_at = time.time()
            task.down_speed = 0
            task.progress_note = ''
            self._finish_media(task_id)
            self.task_finished.emit(task_id)
        elif event == 'error':
            task.state = State.ERROR
            task.error = payload.get('message', 'download failed')
            task.add_log(f'Error: {task.error}')
            task.down_speed = 0
            self._finish_media(task_id)
        elif event == 'unpausable':
            # FFmpeg is fetching it, paused or not: the row says so, and it keeps its slot.
            task.state = State.DOWNLOADING
            task.progress_note = CANT_PAUSE_NOTE
            task.game_paused = False
            job = self._media_jobs.get(task_id)
            if job:
                job.resume()
            if task_id in self._media_queue:
                self._media_queue.remove(task_id)
        elif event == 'paused':
            task.down_speed = 0
            if task.state != State.PAUSED:
                # Resumed before the job had finished stopping: a new one carries on.
                task.state = State.QUEUED
                if task_id not in self._media_queue:
                    self._media_queue.append(task_id)
            self._finish_media(task_id)
        elif event == 'cancelled':
            self._finish_media(task_id)
            return
        self.store.mark_dirty(soon=event not in ('progress', 'log') or task.state != previous)
        self.tasks_updated.emit([task_id])

    def _finish_media(self, task_id: str):
        self._media_jobs.pop(task_id, None)
        self._media_gids = {g: t for g, t in self._media_gids.items() if t != task_id}
        self._pump_media()

    # ---------------------------------------------------------------- polling
    def _poll(self):
        if not self.client or self._polling:
            return
        self._polling = True

        def work():
            try:
                results = self.client.multicall([
                    ('aria2.tellActive', [POLL_KEYS]),
                    ('aria2.tellWaiting', [0, 500, POLL_KEYS]),
                    ('aria2.tellStopped', [0, 500, POLL_KEYS]),
                    ('aria2.getGlobalStat', []),
                ])
            except Aria2Error as exc:
                self._snapshot_ready.emit({'error': str(exc)})
                return
            statuses = []
            for group in results[:3]:
                if isinstance(group, list):
                    statuses.extend(group)
            stats = results[3] if isinstance(results[3], dict) else {}
            self._snapshot_ready.emit({'statuses': statuses, 'stats': stats})

        self._executor.submit(self._guard, work)

    def _apply_snapshot(self, snapshot: dict):
        self._polling = False
        if snapshot.get('error'):
            if self.running and self.process and not self.process.is_running():
                self.running = False
                self._poll_timer.stop()
                self.engine_message.emit('error', 'The aria2 engine stopped unexpectedly.')
            return

        changed = []
        finished = []
        for status in snapshot.get('statuses') or []:
            gid = status.get('gid')
            if not gid or gid in self._media_gids:
                continue
            task = self.store.by_gid(gid)
            if not task:
                continue
            if self._update_task(task, status, finished):
                changed.append(task.id)

        stats = snapshot.get('stats') or {}
        if stats:
            self.last_stats = {
                'download_speed': int(stats.get('downloadSpeed') or 0),
                'upload_speed': int(stats.get('uploadSpeed') or 0),
                'active': int(stats.get('numActive') or 0),
                'waiting': int(stats.get('numWaiting') or 0),
                'stopped': int(stats.get('numStopped') or 0),
            }
            self.global_stats.emit(self.last_stats)
        if changed:
            self.tasks_updated.emit(changed)
        for task_id in finished:
            self.task_finished.emit(task_id)
        # Nothing moving (all done, paused or failed, no video job): aria2 is asked every few seconds,
        # not each second - each answer lists every finished download too. Starting anything asks
        # every second again at once (_quickly).
        moving = bool(self._media_jobs) or any(status.get('status') in ('active', 'waiting')
                                               for status in snapshot.get('statuses') or [])
        wanted = POLL_MS if moving else POLL_IDLE_MS
        if self._poll_timer.interval() != wanted:
            self._poll_timer.setInterval(wanted)

    def _quickly(self) -> None:
        if self._poll_timer.interval() != POLL_MS:
            self._poll_timer.setInterval(POLL_MS)
            if self._poll_timer.isActive():
                self._poll_timer.start()        # from now, not from the last slow tick

    def _update_task(self, task: Task, status: dict, finished: list) -> bool:
        """Take aria2's word for a task; True if anything about it changed."""
        def values(names):
            return [getattr(task, name) for name in names]

        kept, counts, shown = values(KEPT), values(COUNTS), values(SHOWN)
        state = status.get('status')
        task.total = int(status.get('totalLength') or 0) or task.total
        # A download handed back to aria2 paused, after a restart, is not
        # read from its control file until it goes again - aria2 says 0 done
        # meanwhile. What was done is still done.
        task.done = int(status.get('completedLength') or 0) or (
            task.done if state == 'paused' else 0)
        # aria2 goes on giving a download that has just stopped the speed it
        # last had, for a few seconds: only one that runs is moving.
        moving = state == 'active'
        task.down_speed = int(status.get('downloadSpeed') or 0) if moving else 0
        task.up_speed = int(status.get('uploadSpeed') or 0) if moving else 0
        task.connections = int(status.get('connections') or 0)
        task.seeds = int(status.get('numSeeders') or 0)
        task.uploaded = task.uploaded_base + int(status.get('uploadLength') or 0)
        if status.get('infoHash') and not task.info_hash:
            task.info_hash = status['infoHash']
        remaining = task.total - task.done
        task.eta = remaining / task.down_speed if task.down_speed and remaining > 0 else None

        previous = task.state
        if state == 'active':
            if status.get('verifyIntegrityPending') or status.get('verifiedLength'):
                task.state = State.CHECKING
            elif task.kind == KIND_MAGNET:
                task.state = State.METADATA
            elif status.get('seeder') == 'true' and task.total and task.done >= task.total:
                task.state = State.SEEDING
                if not task.completed_at:
                    task.completed_at = time.time()
                    finished.append(task.id)
            else:
                task.state = State.DOWNLOADING
                if task.done and task.kind in (KIND_HTTP, KIND_IMAGE) and task.gid not in self._named:
                    self._named.add(task.gid)
                    self._note_out(task)
        elif state == 'waiting':
            task.state = State.QUEUED
        elif state == 'paused':
            task.state = State.PAUSED
            task.down_speed = task.up_speed = 0
        elif state == 'error':
            task.state = State.ERROR
            task.error = status.get('errorMessage') or f'aria2 error {status.get("errorCode")}'
            task.down_speed = task.up_speed = 0
            self._resolve_file_path(task)       # and then forgets it
        elif state == 'complete':
            task.down_speed = task.up_speed = 0
            if task.kind == KIND_MAGNET:
                self._on_metadata_ready(task)
            else:
                task.state = State.COMPLETED
                task.done = task.total or task.done
                if not task.completed_at:
                    task.completed_at = time.time()
                    finished.append(task.id)
                self._resolve_file_path(task)       # and then forgets it
        elif state == 'removed':
            if task.state not in (State.PAUSED, State.COMPLETED):
                task.state = State.PAUSED
            self._forget(task.gid)
        if task.state != previous:
            task.progress_note = ''
        if values(KEPT) != kept:
            self.store.mark_dirty()
        elif values(COUNTS) != counts:
            self.store.mark_dirty(soon=False)
        else:
            return values(SHOWN) != shown
        return True

    def _forget(self, gid: str):
        if gid:
            self._submit(lambda: self.client.call('aria2.removeDownloadResult', gid))

    def _note_out(self, task: Task):
        """Ask aria2, once, under what name a running download is being saved."""
        def apply(files):
            if note_out(task, [f.get('path') for f in files]):
                self.store.mark_dirty()

        def work(gid=task.gid):
            self._deferred_result.emit(apply, self.client.call('aria2.getFiles', gid) or [])

        self._submit(work)

    def _resolve_file_path(self, task: Task):
        """Ask aria2 where the finished download actually landed."""
        gid = task.gid

        def apply(files):
            # Keep the result available to shutdown until the GUI has the name.
            if task.gid == gid and note_reported(task, [f.get('path') for f in (files or [])]):
                self.store.mark_dirty()
                self.tasks_updated.emit([task.id])
            self._forget(gid)

        def work():
            try:
                files = self.client.call('aria2.getFiles', gid) or []
            except Aria2Error:
                self._forget(gid)
                raise
            self._deferred_result.emit(apply, files)

        self._submit(work)

    def _on_metadata_ready(self, task: Task):
        """A magnet's metadata arrived: stash the .torrent and tell the UI."""
        info_hash = (task.info_hash or '').lower()
        path = torrents_dir() / f'{info_hash}.torrent'
        if not path.exists():
            task.state = State.ERROR
            task.error = 'metadata download finished but no torrent file was written'
            return
        task.torrent_file = str(path)
        task.state = State.PAUSED
        task.progress_note = 'Ready to start'
        try:
            meta = parse_torrent(path.read_bytes())
            task.name = meta.name or task.name
            task.total = meta.total_size
        except Exception:
            pass
        self._forget(task.gid)
        task.gid = ''
        self.store.mark_dirty()
        self.magnet_ready.emit(task.id)

    # ------------------------------------------------------------- commands
    def pause(self, task_ids):
        task_ids = list(task_ids)
        for task_id in task_ids:
            # Paused by hand during a game: it stays so afterwards.
            task = self.store.get(task_id)
            if task and task.game_paused:
                task.game_paused = False
                self.store.mark_dirty()
        changed = []
        for task_id in task_ids:
            task = self.store.get(task_id)
            if not task or task.state in (State.PAUSED, State.COMPLETED):
                continue
            if task.kind == KIND_MEDIA:
                job = self._media_jobs.get(task_id)
                if job and getattr(job, 'unpausable', False):
                    task.progress_note = CANT_PAUSE_NOTE
                    changed.append(task_id)
                    continue
                if job:
                    job.pause()
                if task_id in self._media_queue:
                    self._media_queue.remove(task_id)
                task.state = State.PAUSED
            elif task.gid:
                gid = task.gid
                self._submit(lambda g=gid: self.client.call('aria2.forcePause', g))
                task.state = State.PAUSED
            elif task_id in self._looks or task_id in self._held:
                task.state = State.PAUSED   # handed to aria2 paused once the look is done
            task.down_speed = task.up_speed = 0
            changed.append(task_id)
        if changed:
            self.store.mark_dirty()
            self.tasks_updated.emit(changed)
            self._pump_media()

    def resume(self, task_ids):
        changed = []
        for task_id in task_ids:
            task = self.store.get(task_id)
            if not task or task.state not in (State.PAUSED, State.ERROR):
                continue
            task.error = ''
            task.game_paused = False
            if task.kind == KIND_MEDIA:
                job = self._media_jobs.get(task_id)
                if job and not job.stopping and not self._media_full():
                    job.resume()
                    task.state = State.DOWNLOADING
                elif job:
                    # Waits its turn (_pump_media), or for the old job to stop.
                    task.state = State.QUEUED
                    if not job.stopping and task_id not in self._media_queue:
                        self._media_queue.append(task_id)
                else:
                    task.state = State.QUEUED
                    self._queue_media(task)
            elif task.kind == KIND_MAGNET and task.torrent_file:
                self.magnet_ready.emit(task_id)
                continue
            elif task.gid and self._gid_known(task.gid):
                gid = task.gid
                self._submit(lambda g=gid: self.client.call('aria2.unpause', g))
                task.state = State.QUEUED
            else:
                task.state = State.QUEUED
                if task.kind == KIND_TORRENT:
                    self._add_torrent_task(task)
                elif task.kind == KIND_MAGNET:
                    self._add_magnet_task(task)
                else:
                    self._add_uri_task(task)
            changed.append(task_id)
        if changed:
            self.store.mark_dirty()
            self.tasks_updated.emit(changed)

    def _gid_known(self, gid: str) -> bool:
        try:
            self.client.call('aria2.tellStatus', gid, ['gid'])
            return True
        except Aria2Error:
            return False

    def remove(self, task_ids, delete_files: bool = False):
        for task_id in list(task_ids):
            task = self.store.get(task_id)
            if not task:
                continue
            job = self._media_jobs.get(task_id)
            if job:
                job.discard = delete_files
                job.cancel()
            if task_id in self._media_queue:
                self._media_queue.remove(task_id)
            paths = self._task_paths(task) if delete_files else []
            removed = time.time()
            gid = task.gid
            waiting = self._take_back(task) if delete_files and paths and task.kind != KIND_MEDIA else []
            if gid:
                self._submit(lambda g=gid: self._remove_gid(g))
            self.store.remove(task_id)
            self.task_removed.emit(task_id)
            if delete_files and paths:
                over = functools.partial(self._delete_when_over, paths, job, task, removed)
                if job or self.running or self.client:
                    self._deleting.add(task.id)         # quitting waits for it
                if job:             # may take a while to end: not on a thread aria2 needs
                    threading.Thread(target=self._guard, daemon=True, args=(over,)).start()
                elif task.kind == KIND_MEDIA:
                    self._submit(over)
                elif self.running or self.client:
                    self._clearing.append(_folder(task))
                    self._submit(functools.partial(over, folder=_folder(task)))
                    for other in waiting:
                        add = self._add_torrent_task if other.kind == KIND_TORRENT else self._add_uri_task
                        add(other, paused=other.state == State.PAUSED)
        self.store.save(force=True)
        self._pump_media()

    def _take_back(self, task: Task) -> list:
        """Downloads for the same folder that aria2 holds but has not begun, taken from it again: with
        this one gone, one of them could start on its file (_delete_when_over)."""
        back = []
        for other in list(self.store):
            if (other is task or not other.gid or other.done or not self.client
                    or other.kind not in (KIND_HTTP, KIND_IMAGE, KIND_TORRENT)
                    or other.state not in (State.QUEUED, State.PAUSED)
                    or not _overlap(_folder(other), _folder(task))):
                continue
            try:
                now = self.client.call('aria2.tellStatus', other.gid, ['status', 'completedLength']) or {}
            except Aria2Error:
                continue
            if now.get('status') in ('waiting', 'paused') and not int(now.get('completedLength') or 0):
                self._remove_gid(other.gid)
                other.gid = ''
                back.append(other)
        return back

    def _remove_gid(self, gid: str):
        try:
            self.client.call('aria2.forceRemove', gid)
        except Aria2Error:
            pass
        try:
            self.client.call('aria2.removeDownloadResult', gid)
        except Aria2Error:
            pass

    def _task_paths(self, task: Task) -> list:
        return task_paths(task, self.client)

    def _delete_when_over(self, paths, job, task, removed, folder=''):
        """Delete what a removed download left. Another one for the same folder is only handed to
        aria2 after that (_wait_for_clearing): it would go on from the old file, whatever is in it,
        and then lose it here."""
        try:
            if job:
                job.join(15)  # Windows will not move a file yt-dlp still has open
            time.sleep(0.6)   # let aria2 close its handles first
            if task.kind == KIND_MEDIA and any(
                    t.added_at >= removed and (t.source, t.save_dir) == (task.source, task.save_dir)
                    for t in list(self.store)):
                return      # added again meanwhile: what is there now is the new one's
            send_to_recycle_bin([path for path in paths if path_inside(task.save_dir, path)])
            if task.kind == KIND_TORRENT:
                remove_empty_folders(task)
        finally:
            if folder:
                self._clearing.remove(folder)
            self._deleting.discard(task.id)

    def _being_cleared(self, task: Task) -> bool:
        return any(_overlap(_folder(task), folder) for folder in list(self._clearing))

    def _wait_for_clearing(self, task: Task, add) -> bool:
        """Whether a removed download's file is still being deleted from this one's folder. If so,
        add(paused=...) is called once that is over."""
        if task.id in self._held:
            return True
        if not self._being_cleared(task):
            return False
        self._held.add(task.id)

        def look():
            if self.store.get(task.id) is not task or not self.client:
                self._held.discard(task.id)
            elif self._being_cleared(task):
                QTimer.singleShot(100, look)
            else:
                self._held.discard(task.id)
                add(paused=task.state == State.PAUSED)
                self.store.mark_dirty()
                self.tasks_updated.emit([task.id])
                self._quickly()

        QTimer.singleShot(100, look)
        return True

    def set_speed_limits(self, download_kib: int, upload_kib: int):
        self.settings.download_limit_kib = max(0, int(download_kib))
        self.settings.upload_limit_kib = max(0, int(upload_kib))
        self.settings.save()
        self.apply_settings()

    # ------------------------------------------------------- detail queries
    def fetch_files(self, task: Task, callback):
        """aria2's per-file list for the Files tab (async)."""
        if not task.gid or not self.client:
            callback([])
            return

        def work():
            try:
                files = self.client.call('aria2.getFiles', task.gid) or []
            except Aria2Error:
                files = []
            self._deferred_result.emit(callback, files)

        self._submit(work)

    def fetch_peers(self, task: Task, callback):
        if not task.gid or not task.is_torrent or not self.client:
            callback([])
            return

        def work():
            try:
                peers = self.client.call('aria2.getPeers', task.gid) or []
            except Aria2Error:
                peers = []
            self._deferred_result.emit(callback, peers)

        self._submit(work)

    def fetch_status(self, task: Task, keys: list, callback):
        if not task.gid or not self.client:
            callback({})
            return

        def work():
            try:
                status = self.client.call('aria2.tellStatus', task.gid, keys) or {}
            except Aria2Error:
                status = {}
            self._deferred_result.emit(callback, status)

        self._submit(work)


def _folder(task: Task) -> str:
    return os.path.normcase(os.path.abspath(task.save_dir))


def _overlap(one: str, two: str) -> bool:
    """Whether one folder is the other, or is inside it."""
    one, two = os.path.join(one, ''), os.path.join(two, '')
    return one.startswith(two) or two.startswith(one)


def _gid_for(task: Task) -> str:
    """Stable 16-hex-character aria2 gid derived from the task id."""
    gid = ''.join(c for c in task.id.lower() if c in '0123456789abcdef')
    return (gid + '0' * 16)[:16]


def _post_id(probe_result, item) -> str:
    """Identify the post a photo came from, for its file name."""
    from urllib.parse import urlparse
    parts = [p for p in urlparse(probe_result.url or '').path.split('/') if p]
    for marker in ('p', 'reel', 'reels', 'tv', 'photo', 'video', 'status'):
        if marker in parts:
            index = parts.index(marker)
            if index + 1 < len(parts):
                return parts[index + 1]
    if parts:
        return parts[-1]
    return (item.key or 'post').split('_')[0]


def _name_from_url(url: str) -> str:
    from urllib.parse import unquote, urlparse
    name = os.path.basename(unquote(urlparse(url).path or '')).strip()
    return safe_filename(name) if name else (site_name(url) or 'download')


def _quickening(method):
    """A way of starting or resuming downloads: aria2 is asked every second again from then on."""
    @functools.wraps(method)
    def wrapper(self, *args, **kwargs):
        self._quickly()
        return method(self, *args, **kwargs)
    return wrapper


for _name in ('add_direct', 'add_magnet', 'add_torrent', 'start_torrent_from_metadata', 'add_media', 'add_image',
              'add_gif_frames', 'resume'):
    setattr(Engine, _name, _quickening(getattr(Engine, _name)))
