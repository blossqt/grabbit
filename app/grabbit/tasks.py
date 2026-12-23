"""The download list: one Task per row, persisted to tasks.json."""

import glob
import json
import logging
import os
import time
import uuid
from dataclasses import asdict, dataclass, field, fields

from . import ondisk
from .aria2rpc import Aria2Error
from .paths import data_dir
from .torrentmeta import parse_torrent
from .util import path_inside

log = logging.getLogger(__name__)


class State:
    QUEUED = 'queued'            # waiting for a free slot
    METADATA = 'metadata'        # fetching torrent metadata for a magnet
    EXTRACTING = 'extracting'    # asking yt-dlp for the real media URLs
    DOWNLOADING = 'downloading'
    PROCESSING = 'processing'    # merging / converting / embedding
    SEEDING = 'seeding'
    PAUSED = 'paused'
    COMPLETED = 'completed'
    ERROR = 'error'
    CHECKING = 'checking'


BUSY_STATES = {State.QUEUED, State.METADATA, State.EXTRACTING, State.DOWNLOADING,
               State.PROCESSING, State.SEEDING, State.CHECKING}
RUNNING_STATES = {State.METADATA, State.EXTRACTING, State.DOWNLOADING, State.PROCESSING,
                  State.SEEDING, State.CHECKING}
FINISHED_STATES = {State.COMPLETED, State.ERROR}

STATE_LABELS = {
    State.QUEUED: 'Queued',
    State.METADATA: 'Fetching metadata',
    State.EXTRACTING: 'Reading page',
    State.DOWNLOADING: 'Downloading',
    State.PROCESSING: 'Processing',
    State.SEEDING: 'Seeding',
    State.PAUSED: 'Paused',
    State.COMPLETED: 'Completed',
    State.ERROR: 'Error',
    State.CHECKING: 'Checking',
}

# Kinds
KIND_HTTP = 'http'        # plain file over http(s)/ftp/sftp
KIND_MAGNET = 'magnet'    # magnet link, before its metadata arrives
KIND_TORRENT = 'torrent'
KIND_MEDIA = 'media'      # anything yt-dlp extracts (video/audio)
KIND_IMAGE = 'image'      # a photo from a carousel/slideshow

INFO_FRESH_SECONDS = 3600   # media URLs go stale; re-extract after an hour
PROGRESS_SAVE_SECONDS = 30  # how often progress alone is worth rewriting the list for
RENAMED_KEPT = 2000         # names aria2 gave a torrent's files that are kept, at most

CANT_PAUSE_NOTE = "Downloading with FFmpeg, which can't be paused"

_TRANSIENT = {'down_speed', 'up_speed', 'seeds', 'peers', 'connections', 'eta', 'progress_note'}


@dataclass
class Task:
    id: str = field(default_factory=lambda: uuid.uuid4().hex[:16])
    kind: str = KIND_HTTP
    source: str = ''             # url / magnet / original page url
    name: str = ''
    save_dir: str = ''
    state: str = State.QUEUED
    added_at: float = field(default_factory=time.time)
    completed_at: float = 0.0
    total: int = 0
    done: int = 0
    uploaded_base: int = 0       # bytes uploaded in previous sessions
    uploaded: int = 0
    error: str = ''
    gid: str = ''                # current aria2 download id
    info_hash: str = ''
    torrent_file: str = ''       # our own copy of the .torrent
    select_files: str = ''       # aria2 --select-file spec
    out: str = ''                # fixed output filename (http downloads)
    mirrors: list = field(default_factory=list)   # extra sources (metalink)
    checksum: str = ''           # 'sha-256=...' for aria2 to verify
    headers: list = field(default_factory=list)   # 'Name: value' strings
    site: str = ''
    thumbnail: str = ''
    media: dict = field(default_factory=dict)     # yt-dlp job details
    file_path: str = ''          # final file on disk
    log: list = field(default_factory=list)
    game_paused: bool = False     # paused for a full-screen game, to go on after it
    # Files of a torrent's left unchosen that were there before it began (None: not looked).
    not_own: list | None = None
    # Where aria2 put a torrent's files, when not where the .torrent says (note_reported).
    renamed: list = field(default_factory=list)

    # transient, refreshed from aria2 on every poll
    down_speed: int = 0
    up_speed: int = 0
    seeds: int = 0
    peers: int = 0
    connections: int = 0
    eta: float | None = None
    progress_note: str = ''

    # ---------------------------------------------------------------- helpers
    @property
    def progress(self) -> float:
        if self.state == State.COMPLETED and not self.total:
            return 1.0
        if self.total <= 0:
            return 0.0
        return min(1.0, self.done / self.total)

    @property
    def ratio(self) -> float:
        if self.total <= 0 or self.kind not in (KIND_TORRENT, KIND_MAGNET):
            return 0.0
        return self.uploaded / self.total

    @property
    def is_torrent(self) -> bool:
        return self.kind in (KIND_TORRENT, KIND_MAGNET)

    @property
    def status_text(self) -> str:
        if self.state == State.ERROR and self.error:
            return f'Error: {self.error}'
        if self.progress_note:
            return self.progress_note
        return STATE_LABELS.get(self.state, self.state.title())

    def add_log(self, message: str):
        stamp = time.strftime('%H:%M:%S')
        self.log.append(f'{stamp}  {message}')
        del self.log[:-300]

    def to_json(self) -> dict:
        data = asdict(self)
        for key in _TRANSIENT:
            data.pop(key, None)
        data['log'] = self.log[-60:]
        return data

    @classmethod
    def from_json(cls, data: dict) -> 'Task':
        known = {f.name for f in fields(cls)}
        task = cls(**{k: v for k, v in data.items() if k in known})
        # Never restore a half-finished runtime state as if it were live.
        if task.state in (State.DOWNLOADING, State.PROCESSING, State.EXTRACTING, State.CHECKING):
            task.state = State.QUEUED
        return task


class TaskStore:
    """Ordered collection of tasks with throttled JSON persistence."""

    def __init__(self):
        self._tasks: dict[str, Task] = {}
        self._dirty = False
        self._progressed = False
        self._last_save = 0.0

    @property
    def path(self):
        return data_dir() / 'tasks.json'

    def load(self):
        try:
            raw = json.loads(self.path.read_text(encoding='utf-8'))
        except (OSError, ValueError):
            return
        for entry in raw.get('tasks', []):
            try:
                task = Task.from_json(entry)
                self._tasks[task.id] = task
            except (TypeError, ValueError) as exc:
                log.warning('skipping unreadable task: %s', exc)
        self._shed_info()

    def save(self, force: bool = False):
        if not force:
            since = time.time() - self._last_save
            if not (self._dirty or self._progressed and since >= PROGRESS_SAVE_SECONDS):
                return
            if since < 2:
                return
        self._shed_info()
        payload = {'version': 1, 'tasks': [t.to_json() for t in self._tasks.values()]}
        tmp = self.path.with_suffix('.tmp')
        try:
            tmp.write_text(json.dumps(payload, indent=1), encoding='utf-8')
            os.replace(tmp, self.path)
            self._dirty = self._progressed = False
            self._last_save = time.time()
        except OSError as exc:
            log.error('could not save task list: %s', exc)

    def mark_dirty(self, soon: bool = True):
        """Something to save: soon, or (progress alone) with the next slow save."""
        if soon:
            self._dirty = True
        else:
            self._progressed = True

    def _shed_info(self):
        """yt-dlp's reading of a page is large, and only a stand-in for reading it again
        (media.MediaJob._fetch_info): gone once finished with or too old for that."""
        now = time.time()
        for task in list(self._tasks.values()):
            media = task.media
            if 'info' in media and (task.state == State.COMPLETED
                                    or now - (media.get('info_time') or 0) >= INFO_FRESH_SECONDS):
                # A new dict: a job or another thread may be reading the old one.
                task.media = {key: value for key, value in media.items() if key != 'info'}

    def add(self, task: Task) -> Task:
        self._tasks[task.id] = task
        self._dirty = True
        return task

    def remove(self, task_id: str) -> Task | None:
        task = self._tasks.pop(task_id, None)
        self._dirty = True
        return task

    def get(self, task_id: str) -> Task | None:
        return self._tasks.get(task_id)

    def by_gid(self, gid: str) -> Task | None:
        if not gid:
            return None
        for task in self._tasks.values():
            if task.gid == gid:
                return task
        return None

    def by_info_hash(self, info_hash: str) -> Task | None:
        if not info_hash:
            return None
        for task in self._tasks.values():
            if task.info_hash and task.info_hash.lower() == info_hash.lower():
                return task
        return None

    def find_source(self, source: str) -> Task | None:
        for task in self._tasks.values():
            if task.source == source and task.state not in FINISHED_STATES:
                return task
        return None

    def values(self):
        return list(self._tasks.values())

    def __len__(self):
        return len(self._tasks)

    def __iter__(self):
        return iter(list(self._tasks.values()))


def note_file(task: Task, path: str) -> None:
    """Remember a file a media download began writing (MediaJob's 'file')."""
    if path:
        files = task.media.setdefault('files', [])
        if path not in files:
            files.append(path)


def shown_path(task: Task) -> str:
    """The file or folder that opening or showing a task is about, '' if there is none to trust.

    A video's file_path is yt-dlp's own answer, and the file name pattern in Settings may put
    it elsewhere; anything else has to be inside the task's folder.
    """
    if task.kind == KIND_MEDIA and task.file_path:
        return task.file_path
    return path_inside(task.save_dir, task.file_path or task.out or task.name)


def direct_options(task: Task) -> dict:
    """aria2's options for where a plain download goes, and whether it goes on from a file there.

    A new one never does: a file of its name is somebody else's, and with "continue" aria2 would
    write over it or call it finished. Without it aria2 picks another name. With its control file
    beside it a download goes on either way, so one cut short needs only its name (note_out).
    """
    out = task.out
    if task.file_path and path_inside(task.save_dir, task.file_path):
        out = os.path.basename(task.file_path)          # the name aria2 gave it the last time
    options = {'dir': task.save_dir, 'continue': 'true' if task.file_path else 'false'}
    if out:
        options['out'] = './' + out
    return options


def checkpoint_direct(store, client) -> None:
    """Stop plain transfers before aria2's shutdown delay and save their actual names.

    Closing before the next poll can miss a rename or a completion. Keep the
    user's pause state unchanged so running downloads resume on next start.
    """
    running = (State.QUEUED, State.DOWNLOADING, State.CHECKING)
    pending = [t for t in store if t.gid and t.kind in (KIND_HTTP, KIND_IMAGE)
               and (t.state in running or t.state == State.PAUSED
                    or (t.state == State.COMPLETED and not t.file_path))]
    if not client or not pending:
        return
    keys = ['status', 'files', 'completedLength', 'totalLength']
    calls = [('aria2.forcePause', [t.gid]) for t in pending if t.state in running]
    calls.extend(('aria2.tellStatus', [t.gid, keys]) for t in pending)
    try:
        results = client.multicall(calls)
    except Aria2Error as exc:
        log.warning('Could not check downloads on exit: %s', exc)
        return
    for task, status in zip(pending, results[-len(pending):]):
        if not isinstance(status, dict) or status.get('status') not in ('active', 'paused', 'complete'):
            continue
        paths = [f.get('path') for f in status.get('files', [])]
        note_out(task, paths)
        # A restored, paused transfer has not read its control file yet.
        task.done = int(status.get('completedLength') or 0) or task.done
        task.total = int(status.get('totalLength') or 0) or task.total
        if status['status'] == 'complete':
            task.state = State.COMPLETED
            task.completed_at = task.completed_at or time.time()
            note_reported(task, paths)


def note_out(task: Task, reported: list) -> bool:
    """Keep the name aria2 gave a plain download that is running, which is another than asked for
    when that was taken: after a restart it is to go on with its own file. True if it changed."""
    path = path_inside(task.save_dir, reported[0] or '') if reported else ''
    if not path or os.path.basename(path) == task.out:
        return False
    task.out = os.path.basename(path)
    return True


def note_reported(task: Task, reported: list) -> bool:
    """Keep aria2's word for where a download's files are: ask before it forgets the download,
    once it has finished or failed. True if that was taken."""
    if task.kind not in (KIND_HTTP, KIND_IMAGE, KIND_TORRENT):
        return False
    found = [path_inside(task.save_dir, p) for p in reported if p and not p.startswith('[METADATA]')]
    found = [path for path in found if path]
    # One that failed before it wrote anything may name a file that was there already.
    if not found or not (task.done or task.completed_at or os.path.exists(found[0] + '.aria2')):
        return False
    if task.kind != KIND_TORRENT:
        task.file_path = found[0]
    else:
        meta = _saved_torrent(task)
        predicted = {os.path.normcase(f[1]) for f in ondisk.files_of(task.save_dir, meta)} if meta else set()
        renamed = [*task.renamed, *(p for p in found if os.path.normcase(p) not in predicted)]
        task.renamed = list(dict.fromkeys(renamed))[:RENAMED_KEPT]
        # The torrent's folder if its files are in one, under its own name or aria2's.
        folder = path_inside(task.save_dir, task.name)
        if not (folder and any(path_inside(folder, path) for path in found)):
            tops = {_first_folder(task.save_dir, path) for path in found}
            folder = tops.pop() if len(tops) == 1 else ''
        task.file_path = folder or found[0]
    if not task.name:
        task.name = os.path.basename(found[0])
    return True


def _saved_torrent(task: Task):
    """What the task's saved .torrent says, or None."""
    try:
        with open(task.torrent_file, 'rb') as handle:
            return parse_torrent(handle.read())
    except Exception:
        return None


def _first_folder(save_dir: str, path: str) -> str:
    """The folder directly in save_dir that path (inside it) lies in, '' if it lies in none."""
    root = os.path.join(os.path.normpath(save_dir), '')
    first, separator, _ = path[len(root):].partition(os.sep)
    return root + first if separator else ''


def task_paths(task: Task, client=None) -> list:
    """Everything a task may have put on disk, aria2's control files included.

    Worth being thorough about, because this is what "delete the file too"
    acts on - and for the same reason it holds to two rules: every path is
    strictly inside the task's folder (util.path_inside), and it is only
    what the download made. A torrent's name is not proof of either.

    Call this *before* removing the download: afterwards there is nothing left
    to ask.
    """
    if task.kind == KIND_MAGNET:
        return []       # only its metadata was fetched, into Grabbit's own folder
    reported = []
    if client is not None and task.gid:
        try:
            for entry in client.call('aria2.getFiles', task.gid) or []:
                path = entry.get('path') or ''
                if path and not path.startswith('[METADATA]'):       # not a path
                    reported.append(path)
        except Exception:                      # the download may be gone already
            log.debug('aria2 could not list files for %s', task.gid)
    if task.kind == KIND_TORRENT:
        return _torrent_paths(task, reported)

    # A plain download that wrote nothing has no file: one of its name is someone else's.
    direct = task.kind in (KIND_HTTP, KIND_IMAGE)
    wrote = bool(task.done or task.completed_at or task.file_path)
    if direct and not wrote and client is not None and task.gid:
        try:        # begun since the last look
            status = client.call('aria2.tellStatus', task.gid, ['completedLength']) or {}
            wrote = int(status.get('completedLength') or 0) > 0
        except Exception:
            log.debug('aria2 has no status for %s', task.gid)

    if task.kind == KIND_MEDIA:
        made = [task.file_path, *(task.media or {}).get('files', [])]
        if any(path and not path_inside(task.save_dir, path) for path in made):
            log.warning('removing %s: what it made outside %s is left there (see the file name '
                        'pattern in Settings)', task.name or task.id, task.save_dir)

    found = [task.file_path]
    # A video's parts, as it began each one: all there is to go on when it
    # failed, or was removed, before saying what it made.
    for path in (task.media or {}).get('files', []):
        path = path_inside(task.save_dir, path)
        if not path:
            continue
        found.extend([path, path + '.part', path + '.ytdl'])
        if task.state != State.COMPLETED:       # looks through the whole folder
            found.extend(glob.glob(glob.escape(path + '.part') + '-Frag*'))
    found.extend(reported)
    if task.out and not (reported or task.file_path):
        found.append(task.out)

    frames = 'gif' in (task.media or {})       # all of a GIF's frames go into a folder it makes
    result = []
    for path in found:
        path = path_inside(task.save_dir, path)
        if path and path not in result and (frames or not os.path.isdir(path)):
            if direct and not wrote and not os.path.exists(path + '.aria2'):
                continue
            result.append(path)
            if os.path.exists(path + '.aria2'):
                result.append(path + '.aria2')
    return result


def _torrent_paths(task: Task, reported: list) -> list:
    """task_paths for a torrent, going by its list of files: the saved .torrent's and aria2's.

    Its folder goes as a whole only when everything in it is the torrent's; otherwise only the
    torrent's own files do, and whatever else is there stays.
    """
    save_dir = task.save_dir
    # Never handed to aria2, or turned away for what was already there: nothing here is its own.
    if not (task.gid or task.done or task.completed_at or task.file_path):
        return []
    listed, folders, control = [], [], []       # listed: inside save_dir already
    meta = _saved_torrent(task)
    if meta:
        top = path_inside(save_dir, meta.name)
        if top:
            listed.extend(path for _, path, _, _ in ondisk.files_of(save_dir, meta) if path)
            control.append(top + '.aria2')
            if not meta.is_single_file:
                folders.append(top)
    for path in dict.fromkeys([*reported, *task.renamed, task.file_path]):
        listed.append(path_inside(save_dir, path))
    for path in task.renamed:
        folder = _first_folder(save_dir, path_inside(save_dir, path))
        if folder:
            folders.append(folder)
            control.append(folder + '.aria2')

    not_own = {os.path.normcase(path) for path in task.not_own or []}
    own, seen = {}, set()
    for path in listed:
        key = os.path.normcase(path)
        if path and key not in seen and key not in not_own and os.path.isfile(path):
            own[key] = path
        seen.add(key)

    allowed = {key + extra for key in own for extra in ('', os.path.normcase('.aria2'))}
    parents = set()
    for key in own:
        while (parent := os.path.dirname(key)) != key and parent not in parents:
            parents.add(parent)
            key = parent
    whole = {}
    for folder in [*folders, path_inside(save_dir, task.file_path), path_inside(save_dir, task.name)]:
        key = os.path.normcase(folder)
        if folder and key not in whole and _holds_only(folder, allowed, parents):
            whole[key] = folder

    def taken(key):             # goes with its folder
        while (parent := os.path.dirname(key)) != key:
            if parent in whole:
                return True
            key = parent
        return False

    result = list(whole.values())
    result += [path for key, path in own.items() if not taken(key)]
    control += [path + '.aria2' for path in result]
    if task.info_hash:
        # aria2 saves the torrent it was handed next to the download.
        control.append(path_inside(save_dir, f'{task.info_hash.lower()}.torrent'))
    seen = set(result)
    for path in control:
        path = path_inside(save_dir, path)
        if path and path not in seen and os.path.isfile(path):
            seen.add(path)
            result.append(path)
    return result


def remove_empty_folders(task: Task) -> None:
    """Once a torrent's files are gone: its own folders that are left empty, deepest first.
    Never the download folder, and nothing that is a link or reached through one."""
    meta = _saved_torrent(task)
    files = [path for _, path, _, _ in ondisk.files_of(task.save_dir, meta)] if meta else []
    files += [path_inside(task.save_dir, path) for path in task.renamed]
    folders = set()
    for path in files:
        while path and (path := path_inside(task.save_dir, os.path.dirname(path))):
            if path in folders:
                break
            folders.add(path)
    linked = set()
    for folder in sorted(folders, key=len):                # a parent before what is in it
        if os.path.dirname(folder) in linked or _is_link(folder):
            linked.add(folder)
    for folder in sorted(folders - linked, key=len, reverse=True):
        try:
            os.rmdir(folder)        # only ever an empty one
        except OSError:
            pass


def _is_link(path: str) -> bool:
    """A symbolic link, or a Windows junction."""
    try:
        info = os.lstat(path)
    except OSError:
        return False
    return os.path.islink(path) or getattr(info, 'st_reparse_tag', 0) == 0xA0000003


def _holds_only(folder: str, allowed: set, parents: set) -> bool:
    """Whether folder is a real folder with some of the allowed files (normcased paths) in it,
    and nothing else: no other file, no folder that isn't one of their parents, no link."""
    if _is_link(folder) or not os.path.isdir(folder):
        return False
    waiting, held = [folder], False
    try:
        while waiting:
            with os.scandir(waiting.pop()) as entries:
                for entry in entries:
                    name = os.path.normcase(entry.path)
                    junction = getattr(entry, 'is_junction', None)     # Python 3.12
                    if entry.is_symlink() or (junction() if junction else _is_link(entry.path)):
                        return False
                    if entry.is_dir(follow_symlinks=False):
                        if name not in parents:
                            return False
                        waiting.append(entry.path)
                    elif name in allowed:
                        held = True
                    else:
                        return False
    except OSError:
        return False
    return held
