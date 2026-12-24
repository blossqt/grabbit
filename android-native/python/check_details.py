"""Checks the details and rename questions (native_details.py) on a Linux desktop.

    python3 check_details.py

Needs aria2; ffmpeg is not used. A torrent is handed to a real aria2, paused, so
nothing outside 127.0.0.1 is touched.
"""

import errno
import os
import shutil
import sys
import tempfile
import threading
from pathlib import Path
from types import SimpleNamespace

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
sys.path[:0] = [str(HERE), str(REPO / 'app'), str(REPO / 'android')]
ROOT = Path(tempfile.mkdtemp(prefix='grabbit-details-'))

from grabbit import paths                                              # noqa: E402

paths.DATA_DIR_OVERRIDE = ROOT / 'data'

from grabbit.aria2rpc import Aria2Client, Aria2Process                 # noqa: E402
from grabbit.tasks import (KIND_HTTP, KIND_MEDIA, KIND_TORRENT, State,  # noqa: E402
                           Task, TaskStore)

import native_details                                                  # noqa: E402

PASSED = []


def check(what: str, ok, detail='') -> None:
    if not ok:
        raise AssertionError(f'{what}: {detail}' if detail != '' else what)
    PASSED.append(what)
    print('  ok  ', what, flush=True)


def refused(what: str, host, task, name: str) -> None:
    try:
        answer = native_details.answer(host, 'rename', {'task': task.id, 'name': name})
    except ValueError as exc:
        check(f'{what} is refused ({exc})', True)
    else:
        check(f'{what} is refused', False, answer)


def rename(host, task, name: str) -> str:
    return native_details.answer(host, 'rename', {'task': task.id, 'name': name})['name']


def details(host, task) -> dict:
    return native_details.answer(host, 'details', {'task': task.id})


def fake_host():
    indexed = []
    engine = SimpleNamespace(store=TaskStore(), client=None, running=False,
                             _lock=threading.RLock(), on_change=lambda: None)
    return SimpleNamespace(engine=engine, service=SimpleNamespace(index=indexed.extend)), indexed


def bencode(value) -> bytes:
    if isinstance(value, int):
        return b'i%de' % value
    if isinstance(value, bytes):
        return b'%d:%s' % (len(value), value)
    if isinstance(value, list):
        return b'l' + b''.join(map(bencode, value)) + b'e'
    return b'd' + b''.join(bencode(k) + bencode(v) for k, v in sorted(value.items())) + b'e'


def check_rename(folder: Path) -> None:
    host, indexed = fake_host()
    old = folder / 'clip one.mp4'
    old.write_bytes(b'video')
    (folder / 'taken.mp4').write_bytes(b'mine')
    task = host.engine.store.add(Task(
        kind=KIND_MEDIA, name=old.name, save_dir=str(folder), file_path=str(old),
        state=State.COMPLETED, total=5, done=5, gid='abc', thumbnail=str(old),
        media={'files': [str(old), str(folder / 'part.m4a')]}))

    for what, name in (('an empty name', '  '), ('only the extension', '.mp4'), ('a slash', 'a/b'),
                       ('a backslash', 'a\\b'), ('a way out', '../up'), ('a leading dot', '.hidden'),
                       ('a control character', 'a\nb'), ('a colon', 'a:b'),
                       ('a long name', 'é' * 120), ('a taken name', 'taken')):
        refused(what, host, task, name)
    check('refusals changed nothing', old.read_bytes() == b'video'
          and (folder / 'taken.mp4').read_bytes() == b'mine' and not indexed)

    check('renamed, keeping the extension', rename(host, task, 'two') == 'two.mp4')
    new = folder / 'two.mp4'
    check('the file moved', new.read_bytes() == b'video' and not old.exists())
    check('the task follows', (task.name, task.file_path, task.thumbnail, task.gid)
          == ('two.mp4', str(new), str(new), ''), task)
    check('its part list follows', task.media['files'][0] == str(new), task.media)
    check('the media index hears of both', indexed == [str(old), str(new)], indexed)
    saved = TaskStore()
    saved.load()
    check('saved', saved.get(task.id).file_path == str(new))
    check('asked twice', rename(host, task, 'two.mp4') == 'two.mp4'
          and rename(host, task, 'two') == 'two.mp4' and len(indexed) == 2)
    check('only the capitals', rename(host, task, 'Two') == 'Two.mp4'
          and (folder / 'Two.mp4').exists() and not new.exists())

    # As on Android's shared storage.
    link = os.link
    os.link = lambda *_: (_ for _ in ()).throw(OSError(errno.EPERM, 'no hard links'))
    try:
        refused('a taken name without hard links', host, task, 'taken')
        check('renamed without hard links', rename(host, task, 'three') == 'three.mp4'
              and (folder / 'three.mp4').read_bytes() == b'video'
              and not (folder / 'Two.mp4').exists())
    finally:
        os.link = link

    plain = folder / 'plain.bin'
    plain.write_bytes(b'x')
    http = host.engine.store.add(Task(kind=KIND_HTTP, name=plain.name, save_dir=str(folder),
                                      out=plain.name, file_path=str(plain),
                                      state=State.COMPLETED, total=1, done=1))
    check('a plain download keeps its new name for aria2',
          rename(host, http, 'other') == 'other.bin' and http.out == 'other.bin')
    http.state = State.DOWNLOADING
    refused('an unfinished download', host, http, 'x')
    torrent = host.engine.store.add(Task(kind=KIND_TORRENT, state=State.COMPLETED))
    refused('a torrent', host, torrent, 'x')

    rows = details(host, task)
    general = dict(rows['general'])
    check('a finished file is listed to open', rows['files'] == [{
        'name': 'three.mp4', 'path': str(folder / 'three.mp4'), 'size': '5 B', 'done': '100%',
        'openable': True}], rows['files'])
    check('general in words', general['Name'] == 'three.mp4' and general['Size'] == '5 B'
          and 'Speed' not in general and rows['peers'] == [] and rows['trackers'] == [], rows)
    check('the log tells of it', rows['log'][-1].endswith('Renamed to three.mp4'), rows['log'])


def check_torrent(folder: Path) -> None:
    host, _ = fake_host()
    data = bencode({b'announce-list': [[b'http://127.0.0.1:9/announce'],
                                       [b'http://127.0.0.1:10/announce']],
                    b'info': {b'name': b'pack', b'piece length': 16384, b'pieces': bytes(20),
                              b'files': [{b'length': 10, b'path': [b'a.txt']},
                                         {b'length': 20, b'path': [b'b.txt']}]}})
    saved = folder / 'pack.torrent'
    saved.write_bytes(data)
    process = Aria2Process(shutil.which('aria2c'), {
        'dir': str(folder), 'enable-dht': 'false', 'bt-enable-lpd': 'false',
        'disable-ipv6': 'true'}, ROOT / 'aria2.log')
    client = process.start()
    try:
        import base64
        gid = client.call('aria2.addTorrent', base64.b64encode(data).decode(), [],
                          {'pause': 'true', 'select-file': '1'})
        task = host.engine.store.add(Task(kind=KIND_TORRENT, name='pack', save_dir=str(folder),
                                          state=State.PAUSED, total=30, gid=gid,
                                          torrent_file=str(saved)))
        host.engine.client, host.engine.running = client, True
        rows = details(host, task)
        check('a torrent’s files, the unchosen one marked',
              [(f['name'], f['done'], f['openable']) for f in rows['files']]
              == [('a.txt', '0%', False), ('b.txt', 'skipped', False)], rows['files'])
        check('its trackers in order', rows['trackers'] == [
            ['http://127.0.0.1:9/announce', 'First choice'],
            ['http://127.0.0.1:10/announce', 'Backup']], rows['trackers'])
        check('no peers yet', rows['peers'] == [])
    finally:
        process.stop()
    peer = native_details._peer({'ip': '10.0.0.1', 'port': '1', 'peerId': '-TR4000-x',
                                 'bitfield': 'f0', 'downloadSpeed': '2048'})
    check('a peer in words', peer['progress'] == '50%' and peer['down'] == '2.00 KiB/s'
          and peer['up'] == '', peer)

    host.engine.client = Aria2Client(9, 'x', timeout=2)      # nothing there
    rows = details(host, task)
    check('aria2 down: still answered', rows['peers'] == [] and len(rows['trackers']) >= 1
          and dict(rows['general'])['Name'] == 'pack', rows)


def main() -> int:
    if not shutil.which('aria2c'):
        print('aria2c is not installed; this check needs it')
        return 2
    folder = ROOT / 'downloads'
    folder.mkdir()
    check_rename(folder)
    check_torrent(folder)
    print(f'\nall {len(PASSED)} checks passed')
    shutil.rmtree(ROOT, ignore_errors=True)
    return 0


if __name__ == '__main__':
    sys.exit(main())
