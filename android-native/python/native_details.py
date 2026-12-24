"""More about one download, and renaming what it made - PROTOCOL.md."""

import logging
import os
import threading
import unicodedata

from grabbit.aria2rpc import Aria2Error
from grabbit.tasks import KIND_HTTP, KIND_IMAGE, State
from grabbit.torrentmeta import parse_torrent, peer_client
from grabbit.util import human_eta, human_size, human_speed, human_time

from grabbit_mobile.files import finished, finished_files

log = logging.getLogger(__name__)

OPS = ('details', 'rename')

NAME_BYTES = 200
# What Android's shared storage will not have in a name.
REFUSED = '"*:<>?|'
_renaming = threading.Lock()        # a request sent again can arrive on a second connection


def answer(host, op: str, request: dict):
    task_id = str(request.get('task') or '')
    if op == 'details':
        return details(host, _task(host, task_id))
    if op == 'rename':
        with _renaming:
            return rename(host, task_id, str(request.get('name') or ''))
    raise ValueError(f'There is no question {op!r}')


def _task(host, task_id: str):
    task = host.engine.store.get(task_id)
    if task is None:
        raise ValueError('That download is not in the list any more')
    return task


# ----------------------------------------------------------------- details
def details(host, task) -> dict:
    """The five tabs of the Kivy app's details sheet (ui/details.py), in words.

    aria2 is asked without the engine's lock: a slow answer holds up nothing else.
    """
    engine = host.engine

    def ask(method, *args):
        if not task.gid or not engine.running or engine.client is None:
            return None
        try:
            return engine.client.call(method, task.gid, *args)
        except (Aria2Error, OSError, ValueError):
            return None             # aria2 is down, or has forgotten a finished download

    peers, trackers = [], []
    if task.is_torrent:
        peers = [_peer(peer) for peer in ask('aria2.getPeers') or []]
        status = ask('aria2.tellStatus', ['bittorrent']) or {}
        trackers = _trackers((status.get('bittorrent') or {}).get('announceList')
                             or _saved_trackers(task))
    return {'general': _general(task), 'files': _files(task, ask), 'peers': peers,
            'trackers': trackers, 'log': list(task.log[-200:])}


def _general(task) -> list:
    size = human_size(task.total) if task.total else ''
    lines = [('Name', task.name or task.source),
             ('Status', task.status_text),
             ('Size', size or 'Unknown'),
             ('Downloaded', f'{human_size(task.done)}  ({task.progress * 100:.1f}%)')]
    speed = human_speed(task.down_speed)
    if task.up_speed:
        speed = f'{speed}   ↑ {human_speed(task.up_speed)}'.strip()
    lines += [('Speed', speed),
              ('Time left', human_eta(task.eta) if task.eta else ''),
              ('Save path', task.file_path or task.save_dir),
              ('Source', task.source[:400]),
              ('Added', human_time(task.added_at)),
              ('Completed', human_time(task.completed_at))]
    if task.is_torrent:
        lines += [('Uploaded / ratio', f'{human_size(task.uploaded)}  ({task.ratio:.2f})'),
                  ('Peers', f'{task.seeds} seed(s), {max(0, task.connections - task.seeds)} peer(s)')]
    elif task.connections:
        lines.append(('Connections', str(task.connections)))
    if task.error:
        lines.append(('Error', task.error))
    return [[key, value] for key, value in lines if value]


def _file(name, path, size, done, openable) -> dict:
    return {'name': name, 'path': path, 'size': size, 'done': done, 'openable': openable}


def _files(task, ask) -> list:
    if finished(task):
        found = finished_files(task)
        if not found:
            return []
        # Inside a torrent's folder, each by its place in it.
        base = os.path.dirname(found[0]) if len(found) == 1 else os.path.commonpath(found)
        rows = []
        for path in found:
            try:
                size = human_size(os.path.getsize(path))
            except OSError:
                size = ''
            rows.append(_file(os.path.relpath(path, base), path, size, '100%', True))
        return rows
    rows = []
    for entry in ask('aria2.getFiles') or []:
        path = entry.get('path') or ''
        if not path or path.startswith('[METADATA]'):
            continue
        length = int(entry.get('length') or 0)
        done = int(entry.get('completedLength') or 0)
        percent = f'{(done / length * 100) if length else 0:.0f}%'
        rows.append(_file(os.path.basename(path), path, human_size(length),
                          'skipped' if entry.get('selected') == 'false' else percent, False))
    if not rows and task.file_path:
        rows.append(_file(os.path.basename(task.file_path), task.file_path,
                          human_size(task.total), human_size(task.done), False))
    return rows


def _peer(peer: dict) -> dict:
    bits = peer.get('bitfield') or ''
    try:
        have = f'{bin(int(bits, 16)).count("1") / (len(bits) * 4) * 100:.0f}%' if bits else ''
    except ValueError:
        have = ''
    return {'address': f"{peer.get('ip', '?')}:{peer.get('port', '')}",
            'client': peer_client(peer.get('peerId', '')),
            'down': human_speed(int(peer.get('downloadSpeed') or 0)),
            'up': human_speed(int(peer.get('uploadSpeed') or 0)),
            'progress': have}


def _saved_trackers(task) -> list:
    """The saved .torrent's, for when aria2 no longer has the download."""
    try:
        with open(task.torrent_file, 'rb') as handle:
            return [[url] for url in parse_torrent(handle.read()).trackers]
    except (OSError, ValueError, AttributeError):
        return []


def _trackers(announce: list) -> list:
    """[url, state]. aria2 does not say how a tracker is doing, only the order they are tried in."""
    found = []
    for place, tier in enumerate(announce):
        for url in (tier if isinstance(tier, list) else [tier]):
            found.append([url, 'First choice' if place == 0 else 'Backup'])
    return found


# ------------------------------------------------------------------ rename
def rename(host, task_id: str, wanted: str) -> dict:
    """A new name for the one file a finished download made, keeping its extension."""
    engine = host.engine
    with engine._lock:          # only the disk in here, never the network
        task = _task(host, task_id)
        if task.is_torrent:
            raise ValueError('A torrent keeps its names, so that it can be shared')
        if task.state != State.COMPLETED or not finished(task):
            raise ValueError('Only a finished download can be renamed')
        found = finished_files(task)
        if not found:
            raise ValueError('The file was moved or deleted')
        if len(found) != 1:
            raise ValueError('Only a download with one file can be renamed')
        old = found[0]
        folder, was = os.path.split(old)
        name = _checked(wanted, os.path.splitext(was)[1])
        if name == was:
            return {'name': name}           # asked twice: it is that already
        if os.path.islink(old):
            raise ValueError('This file cannot be renamed')
        new = os.path.join(folder, name)
        others = [other for other in engine.store if other is not task]
        # The same video fetched twice is one file on two rows: both follow it.
        sharing = [other for other in others if other.state == State.COMPLETED
                   and other.file_path and os.path.normpath(other.file_path) == os.path.normpath(old)]
        # Removing the download that holds this name would delete the renamed file.
        if any(_claims(other, new) for other in others if other not in sharing):
            raise ValueError('Another download in the list uses that name')
        try:
            _move(old, new)
        except FileExistsError:
            raise ValueError('There is already a file with that name') from None
        except OSError as exc:
            log.warning('could not rename %s: %s', old, exc)
            raise ValueError('The file could not be renamed') from None
        for each in (task, *sharing):
            _remember(each, old, new)
        engine.store.mark_dirty()
        engine.store.save(force=True)
    if host.service is not None:
        host.service.index([old, new])      # the old one drops out of the index
    engine.on_change()
    return {'name': name}


def _claims(task, path: str) -> bool:
    """Whether another download says this path is its file, there or not."""
    if task.is_torrent:
        return False                # it goes by what is on the disk
    names = [task.file_path or task.out, *(task.media or {}).get('files', [])]
    return any(name and os.path.normpath(os.path.join(task.save_dir, name)).lower()
               == os.path.normpath(path).lower() for name in names)


def _checked(wanted: str, extension: str) -> str:
    """The whole new file name, or ValueError saying what is wrong with it."""
    name = wanted.strip()
    if extension and name.lower().endswith(extension.lower()):
        name = name[:-len(extension)].rstrip()
    if not name:
        raise ValueError('Type a name')
    if '/' in name or '\\' in name:
        raise ValueError('A name cannot have / or \\ in it')
    if any(unicodedata.category(c) in ('Cc', 'Cs') for c in name):
        raise ValueError('A name cannot have hidden control characters in it')
    if any(c in REFUSED for c in name):
        raise ValueError(f'A name cannot have any of {REFUSED} in it')
    if name.startswith('.'):
        raise ValueError('A name cannot start with a dot')
    name += extension
    if len(name.encode('utf-8')) > NAME_BYTES:
        raise ValueError('That name is too long')
    return name


def _move(old: str, new: str) -> None:
    """Rename without ever writing over another file, even one that appears this moment."""
    folder, name = os.path.split(new)
    # aria2's control file: a download under that name is under way.
    if os.path.exists(new + '.aria2'):
        raise FileExistsError(new)
    # Only the capitals changed, on storage that does not tell them apart.
    if (name.lower() == os.path.basename(old).lower() and os.path.exists(new)
            and name not in os.listdir(folder or '.')):
        between = old + '.renaming'
        _claim(old, between)
        try:
            _claim(between, new)
        except OSError:
            _claim(between, old)        # the task still says old
            raise
        return
    _claim(old, new)


def _claim(old: str, new: str) -> None:
    try:
        os.link(old, new)           # fails if new is there
    except FileExistsError:
        raise
    except OSError:
        # No hard links (Android's shared storage): hold the name with an empty
        # file of our own, then move the download over it.
        os.close(os.open(new, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o666))
        try:
            os.replace(old, new)
        except OSError:
            os.remove(new)
            raise
        return
    try:
        os.remove(old)
    except OSError:
        os.remove(new)
        raise


def _remember(task, old: str, new: str) -> None:
    """Every place the task keeps where its file is."""
    name = os.path.basename(new)

    def swap(value):
        if isinstance(value, list):
            return [swap(item) for item in value]
        if isinstance(value, str) and value and os.path.normpath(value) == os.path.normpath(old):
            return new
        return value

    # A new dict: another thread may be reading the old one. Left as it was, removing this
    # download could delete a later file that took the old name.
    task.media = {key: swap(value) for key, value in (task.media or {}).items()}
    task.thumbnail = swap(task.thumbnail)
    task.file_path = new
    task.name = name
    if task.kind in (KIND_HTTP, KIND_IMAGE):
        task.out = name
    task.gid = ''               # aria2's old answer must not put the old path back
    task.add_log(f'Renamed to {name}')
