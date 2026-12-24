"""The old app's data for upgrade_check.sh, and the checks on it afterwards.

    upgrade_data.py seed <folder>                        write tasks.json, settings.json and files
    upgrade_data.py check <folder> <tasks.json> <settings.json>    compare what the new app kept

Both are written by the project's own classes, so the format is the real one.
"""

import hashlib
import json
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'app'))

from grabbit import paths                                    # noqa: E402
from grabbit.settings import Settings                        # noqa: E402
from grabbit.tasks import KIND_HTTP, State, Task, TaskStore  # noqa: E402

PKG = 'com.grabbit.downloader'
SHARED = '/storage/emulated/0/Download/Grabbit'
# What Android calls /data/data/<package>/files, as the old app saw it.
PRIVATE = f'/data/user/0/{PKG}/files/app/Download'

# Changed from the defaults, every one.
CHANGED = {
    'video_quality': '720',
    'video_container': 'mkv',
    'theme': 'dark',
    'seed_ratio': 2.0,
    'android_downloads_at_once': 2,
    'filename_template': '%(title).80B.%(ext)s',
    'bt_port': 45678,
}

# id, file name, folder, bytes
FINISHED = [
    ('a1b2c3d4e5f60001', 'harbour-photos.zip', SHARED, 300_000),
    ('a1b2c3d4e5f60002', 'field-notes.pdf', PRIVATE, 200_000),
]
PAUSED = ('a1b2c3d4e5f60003', 'survey-map.iso')


def seed(out: Path):
    out.mkdir(parents=True, exist_ok=True)
    paths.set_data_dir(out)
    store = TaskStore()
    now = time.time()
    for number, (task_id, name, folder, size) in enumerate(FINISHED):
        data = os.urandom(size)
        (out / name).write_bytes(data)
        store.add(Task(id=task_id, kind=KIND_HTTP, source=f'http://10.0.2.2:8099/{name}',
                       name=name, out=name, save_dir=folder, file_path=f'{folder}/{name}',
                       state=State.COMPLETED, total=size, done=size,
                       added_at=now - 120 + number, completed_at=now - 60 + number))
    task_id, name = PAUSED
    store.add(Task(id=task_id, kind=KIND_HTTP, source=f'http://10.0.2.2:8099/{name}', name=name,
                   out=name, save_dir=SHARED, state=State.PAUSED, total=50_000_000, added_at=now - 30))
    store.save(force=True)
    Settings(download_dir=SHARED, **CHANGED).save()
    # name, where it goes on the phone, sha256
    (out / 'files.txt').write_text(''.join(
        f'{name} {folder}/{name} {hashlib.sha256((out / name).read_bytes()).hexdigest()}\n'
        for _, name, folder, _ in FINISHED), encoding='ascii')


def check(folder: Path, tasks_file: Path, settings_file: Path) -> int:
    failed = 0

    def line(ok, what, detail=''):
        nonlocal failed
        failed += not ok
        print(f"{'PASS' if ok else 'FAIL'}: {what}" + ('' if ok else f' ({detail})'))

    def read(path):
        try:
            return json.loads(Path(path).read_text(encoding='utf-8'))
        except (OSError, ValueError) as exc:
            line(False, f'{Path(path).name} can be read', exc)
            return {}

    want = {t['id']: t for t in read(folder / 'tasks.json').get('tasks', [])}
    got = {t['id']: t for t in read(tasks_file).get('tasks', [])}
    line(set(want) == set(got), 'the list has the same three ids', sorted(got))
    for key, what in (('name', 'names'), ('state', 'states'), ('file_path', 'file paths')):
        kept = {i: got.get(i, {}).get(key) for i in want}
        line(kept == {i: t.get(key) for i, t in want.items()}, f'the downloads keep their {what}', kept)
    settings = read(settings_file)
    lost = {k: settings.get(k) for k, v in CHANGED.items() if settings.get(k) != v}
    line(not lost, 'the changed settings are kept', lost)
    return 1 if failed else 0


if __name__ == '__main__':
    if sys.argv[1] == 'seed':
        seed(Path(sys.argv[2]))
    else:
        sys.exit(check(*map(Path, sys.argv[2:5])))
