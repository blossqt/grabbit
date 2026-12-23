"""What "delete the file too" acts on (tasks.task_paths): only what the download made, and only
inside the folder it was saved to (util.path_inside).

    %LOCALAPPDATA%\\GrabbitBuild\\venv\\Scripts\\python.exe tests\\test_task_paths.py
"""

import json
import ntpath
import os
import posixpath
import shutil
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'android'))

from grabbit import ondisk, paths  # noqa: E402
from grabbit.tasks import (KIND_HTTP, KIND_MAGNET, KIND_MEDIA, KIND_TORRENT, State, Task,  # noqa: E402
                           TaskStore, direct_options, note_out, note_reported, remove_empty_folders,
                           shown_path, task_paths)
from grabbit.torrentmeta import parse_torrent  # noqa: E402
from grabbit.util import path_inside  # noqa: E402


def bencode(value) -> bytes:
    if isinstance(value, int):
        return b'i%de' % value
    if isinstance(value, str):
        value = value.encode()
    if isinstance(value, bytes):
        return b'%d:%s' % (len(value), value)
    if isinstance(value, list):
        return b'l' + b''.join(bencode(v) for v in value) + b'e'
    return b'd' + b''.join(bencode(k) + bencode(value[k]) for k in sorted(value)) + b'e'


def torrent(name: str, files=None) -> bytes:
    """A .torrent for one file (files None) or several (their paths)."""
    info = {'name': name, 'piece length': 16384, 'pieces': bytes(20)}
    if files is None:
        info['length'] = 4
    else:
        info['files'] = [{'path': path.split('/'), 'length': 4} for path in files]
    return bencode({'info': info})


# Names that lead out of the folder they are joined to, or to the folder itself.
NOT_INSIDE = ('', '.', './', 'a/..', '..', '../other', 'a/../../other', '/', '/etc')


class PosixPathTests(unittest.TestCase):
    def inside(self, name, folder='/home/user/Downloads'):
        return path_inside(folder, name, posixpath)

    def test_names_that_are_not_inside(self):
        for name in (*NOT_INSIDE, '//server/share', '/home/user/Downloads', '/home/user/Downloads/',
                     '/home/user/Downloads-old/a', '/home/user/downloads/a', 'a\0b'):
            self.assertEqual(self.inside(name), '', name)

    def test_names_that_are(self):
        for name, path in (('a', 'a'), ('a/b.txt', 'a/b.txt'), ('a//b/../c', 'a/c'), ('...', '...'),
                           ('What: now?', 'What: now?'), ('/home/user/Downloads/a', 'a')):
            self.assertEqual(self.inside(name), '/home/user/Downloads/' + path, name)

    def test_a_folder_that_is_a_root(self):
        self.assertEqual(self.inside('a', '/'), '/a')
        self.assertEqual(self.inside('/', '/'), '')

    def test_a_folder_that_is_not_a_full_path(self):
        for folder in ('', 'Downloads', '.'):
            self.assertEqual(self.inside('a', folder), '', folder)


class WindowsPathTests(unittest.TestCase):
    def inside(self, name, folder='C:\\Users\\me\\Downloads'):
        return path_inside(folder, name, ntpath)

    def test_names_that_are_not_inside(self):
        for name in (*NOT_INSIDE, '..\\other', 'a\\..\\..\\other', 'a/..\\../other', '\\', '\\Windows',
                     'C:', 'C:name', 'D:name', 'D:\\name', 'C:\\Windows', 'c:/users/me', 'C:\\Users\\me\\Downloads',
                     'c:\\users\\me\\downloads\\', 'C:\\Users\\me\\Downloads2\\a', '\\\\server\\share\\a',
                     '//server/share/a', '\\\\?\\C:\\Users\\me\\Downloads\\a', '\\\\.\\C:', '\\\\.\\pipe\\x',
                     'a.', 'a ', '.. ', '...', 'a\\.. \\b', 'dir.\\a', 'a:stream', 'a\\b:stream', '::$DATA',
                     'NUL', 'a\\con', 'aux.c', 'con .txt', 'dir\\COM¹', 'lpt².log', 'a*', 'a?', 'a|b', 'a\nb'):
            self.assertEqual(self.inside(name), '', repr(name))

    def test_names_that_are(self):
        root = 'C:\\Users\\me\\Downloads\\'
        for name, path in (('a', 'a'), ('a/b\\c.txt', 'a\\b\\c.txt'), ('.hidden', '.hidden'),
                           ('C:\\Users\\me\\Downloads/a', 'a'), ('c:\\USERS\\me\\downloads\\A', 'A'),
                           ('auxiliary.c', 'auxiliary.c'), ('console', 'console')):
            self.assertEqual(self.inside(name).lower(), (root + path).lower(), name)

    def test_a_drive_root(self):
        self.assertEqual(self.inside('a', 'D:\\'), 'D:\\a')
        self.assertEqual(self.inside('D:\\a\\b', 'D:\\'), 'D:\\a\\b')
        for name in ('', '.', '..', 'D:\\', 'C:\\a', 'D:a'):
            self.assertEqual(self.inside(name, 'D:\\'), '', name)

    def test_a_folder_on_a_share(self):
        folder = '\\\\nas\\media\\Downloads'
        self.assertEqual(self.inside('a', folder), folder + '\\a')
        for name in ('..', '..\\x', '\\\\nas\\media\\other', '\\\\nas\\other\\Downloads\\a', 'C:\\a'):
            self.assertEqual(self.inside(name, folder), '', name)

    def test_a_folder_that_is_not_a_full_path(self):
        for folder in ('', 'Downloads', 'C:', 'C:Downloads', '\\Downloads'):
            self.assertEqual(self.inside('a', folder), '', folder)


class Client:
    def __init__(self, files=()):
        self.files = list(files)

    def call(self, method, *args):
        if method == 'aria2.getFiles':
            return [{'path': path} for path in self.files]
        return None


class Folders(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.root, True)
        self.saves = os.path.join(self.root, 'saves')
        os.makedirs(self.saves)

    def put(self, name: str) -> str:
        """A file at name, relative to the download folder."""
        path = os.path.normpath(os.path.join(self.saves, name))
        os.makedirs(os.path.dirname(path), exist_ok=True)
        Path(path).write_bytes(b'data')
        return path

    def path(self, name: str) -> str:
        return os.path.join(self.saves, *name.split('/'))

    def torrent_task(self, name, files=None, **fields) -> Task:
        saved = os.path.join(self.root, 'saved.torrent')
        Path(saved).write_bytes(torrent(name, files))
        fields = {'gid': '1', 'done': 4, **fields}
        return Task(kind=KIND_TORRENT, name=name, save_dir=self.saves, torrent_file=saved, **fields)


class TorrentTests(Folders):
    def test_a_single_file(self):
        file, control = self.put('movie.mkv'), self.put('movie.mkv.aria2')
        self.put('other.txt')
        self.assertEqual(task_paths(self.torrent_task('movie.mkv')), [file, control])

    def test_a_folder_of_nothing_but_its_files_goes_whole(self):
        self.put('pack/a.bin')
        self.put('pack/sub/b.bin')
        control = self.put('pack.aria2')
        task = self.torrent_task('pack', ['a.bin', 'sub/b.bin', 'never-made.bin'], info_hash='AB12')
        metadata = self.put('ab12.torrent')
        self.assertEqual(task_paths(task), [self.path('pack'), control, metadata])

    def test_a_folder_with_the_persons_own_files_in_it(self):
        ours = [self.put('pack/a.bin'), self.put('pack/sub/b.bin')]
        self.put('pack/mine.txt')
        self.put('pack/sub/mine.txt')
        for client in (None, Client(ours)):
            self.assertEqual(sorted(task_paths(self.torrent_task('pack', ['a.bin', 'sub/b.bin']), client)),
                             sorted(ours))

    def test_a_folder_with_another_folder_in_it(self):
        ours = self.put('pack/a.bin')
        os.makedirs(self.path('pack/mine'))
        self.assertEqual(task_paths(self.torrent_task('pack', ['a.bin'])), [ours])

    def test_a_same_named_folder_that_is_all_the_persons(self):
        self.put('pack/mine.txt')
        self.assertEqual(task_paths(self.torrent_task('pack', ['a.bin'])), [])
        self.assertEqual(task_paths(self.torrent_task('pack')), [])     # a one-file torrent, too
        os.makedirs(self.path('empty'))
        self.assertEqual(task_paths(self.torrent_task('empty', ['a.bin'])), [])

    def test_without_a_list_the_folder_is_never_taken_by_name(self):
        self.put('pack/a.bin')
        task = self.torrent_task('pack', ['a.bin'])
        task.torrent_file = ''
        self.assertEqual(task_paths(task), [])
        task.file_path = self.path('pack')
        self.assertEqual(task_paths(task), [])
        # aria2's list is a list: all the folder holds is in it.
        self.assertEqual(task_paths(task, Client([self.path('pack/a.bin')])), [self.path('pack')])

    def test_names_that_lead_out_of_the_folder(self):
        outside = os.path.join(self.root, 'other.txt')
        Path(outside).write_bytes(b'data')
        mine = self.put('mine.txt')
        for name in (*NOT_INSIDE, '../other.txt', outside, self.root, self.saves):
            for files in (None, ['other.txt', 'mine.txt']):
                task = self.torrent_task(name, files, file_path=name, info_hash='../other')
                self.assertEqual(task_paths(task, Client([outside, self.saves])), [], (name, files))
        task = self.torrent_task('pack', ['../mine.txt', '../../other.txt', '..'])
        self.assertEqual(task_paths(task), [])
        self.assertTrue(os.path.exists(mine))

    def test_a_name_leading_out_is_never_looked_for(self):
        asked = []
        real = os.stat

        def stat(path, *args, **kwargs):
            asked.append(str(path))
            return real(path, *args, **kwargs)

        data = torrent('//server/share', ['a'])
        task = self.torrent_task('//server/share', ['a'])
        with mock.patch('os.stat', stat):
            task_paths(task)
            self.assertFalse(ondisk.needs_look(self.saves, data))
            self.assertEqual(ondisk.look(self.saves, data), ondisk.NOTHING)
        self.assertEqual([path for path in asked if 'server' in path], [])

    def test_ondisk_paths(self):
        meta = parse_torrent(torrent('..', ['a']))
        self.assertEqual(ondisk.control_file(self.saves, meta), '')
        self.assertEqual([f[1] for f in ondisk.files_of(self.saves, meta)], [''])
        meta = parse_torrent(torrent('pack', ['a', '../b']))
        self.assertEqual([f[1] for f in ondisk.files_of(self.saves, meta)], [self.path('pack/a'), ''])

    def test_one_that_never_wrote_anything(self):
        self.put('movie.mkv')           # the person's: the torrent was turned away, or never begun
        self.assertEqual(task_paths(self.torrent_task('movie.mkv', gid='', done=0, state=State.ERROR)), [])

    def test_a_magnet_without_its_metadata(self):
        self.put('movie.mkv')
        self.put('pack/mine.txt')
        for name in ('movie.mkv', 'pack', '..'):
            task = Task(kind=KIND_MAGNET, name=name, save_dir=self.saves, gid='1', info_hash='ab12')
            self.assertEqual(task_paths(task, Client(['[METADATA]ab12'])), [], name)

    def test_aria2s_placeholders_are_not_paths(self):
        self.put('[METADATA]ab12')
        self.assertEqual(task_paths(self.torrent_task('pack', ['a']), Client(['[METADATA]ab12'])), [])

    @unittest.skipUnless(hasattr(os, 'symlink') and os.name != 'nt', 'needs symbolic links')
    def test_a_folder_with_a_link_in_it_does_not_go_whole(self):
        ours = self.put('pack/a.bin')
        theirs = self.put('elsewhere/mine.txt')
        os.symlink(os.path.dirname(theirs), self.path('pack/link'))
        self.assertEqual(task_paths(self.torrent_task('pack', ['a.bin'])), [ours])
        os.symlink(self.path('elsewhere'), self.path('linked'))
        self.assertEqual(task_paths(self.torrent_task('linked', ['other'])), [])


class OtherKindTests(Folders):
    def test_media_parts(self):
        video = self.path('site/clip.mp4')
        made = [self.put('site/clip.mp4' + end) for end in ('', '.part', '.ytdl', '.part-Frag1')]
        task = Task(kind=KIND_MEDIA, save_dir=self.saves, state=State.ERROR,
                    media={'files': [video, os.path.join(self.root, 'away.mp4'), '..']})
        self.assertEqual(sorted(task_paths(task)), sorted(made))

    def test_a_gifs_frames(self):
        self.put('frames/1.png')
        folder = self.path('frames')
        task = Task(kind=KIND_MEDIA, save_dir=self.saves, file_path=folder, state=State.COMPLETED,
                    media={'gif': 'all', 'files': [folder]})
        self.assertEqual([path for path in task_paths(task) if os.path.exists(path)], [folder])

    def test_a_download_does_not_take_a_folder(self):
        self.put('name/mine.txt')
        task = Task(kind=KIND_HTTP, save_dir=self.saves, out='name', name='name', done=4)
        self.assertEqual(task_paths(task), [])

    def test_old_saved_tasks(self):
        outside = os.path.join(self.root, 'other.txt')
        Path(outside).write_bytes(b'data')
        file = self.put('a.bin')
        paths.set_data_dir(os.path.join(self.root, 'data'))
        old = [{'kind': 'http', 'save_dir': self.saves, 'file_path': file, 'name': 'a.bin'},
               {'kind': 'http', 'save_dir': self.saves, 'file_path': outside, 'out': '../other.txt'},
               {'kind': 'http', 'save_dir': self.saves, 'file_path': self.saves},
               {'kind': 'torrent', 'save_dir': self.saves, 'file_path': self.saves, 'name': '..', 'done': 4},
               {'kind': 'torrent', 'save_dir': '', 'file_path': outside, 'name': outside, 'done': 4}]
        Path(paths.data_dir(), 'tasks.json').write_text(json.dumps({'tasks': old}), encoding='utf-8')
        store = TaskStore()
        store.load()
        self.assertEqual([task_paths(task) for task in store], [[file], [], [], [], []])
        self.assertEqual([shown_path(task) for task in store], [file, '', '', '', ''])


class WroteNothingTests(Folders):
    """A plain download takes only what it wrote."""

    def task(self, **fields) -> Task:
        return Task(kind=KIND_HTTP, save_dir=self.saves, out='x.zip', name='x.zip', gid='1', **fields)

    def test_one_that_never_started_or_failed_at_once(self):
        self.put('x.zip')                      # the person's
        for kind in (KIND_HTTP, 'image'):
            task = self.task()
            task.kind = kind
            self.assertEqual(task_paths(task), [])
            self.assertEqual(task_paths(task, Client([self.path('x.zip')])), [])
        task = self.task(state=State.ERROR)
        self.assertFalse(note_reported(task, [self.path('x.zip')]))
        self.assertEqual(task.file_path, '')

    def test_one_aria2_renamed(self):
        self.put('x.zip')
        ours = self.put('x.1.zip')
        self.assertEqual(task_paths(self.task(done=4), Client([ours])), [ours])
        task = self.task(done=4)
        self.assertTrue(note_reported(task, [ours]))
        self.assertEqual(task_paths(task), [ours])

    def test_its_control_file_says_it_wrote(self):
        made, control = self.put('x.zip'), self.put('x.zip.aria2')
        self.assertEqual(task_paths(self.task()), [made, control])

    def test_begun_since_the_last_look(self):
        made = self.put('x.zip')
        client = mock.Mock()
        client.call.side_effect = lambda method, *args: (
            [{'path': made}] if method == 'aria2.getFiles' else {'completedLength': '4'})
        self.assertEqual(task_paths(self.task(), client), [made])

    def test_an_old_finished_task_without_a_file_path(self):
        made = self.put('x.zip')
        task = Task.from_json({'kind': 'http', 'save_dir': self.saves, 'out': 'x.zip', 'completed_at': 1.0})
        self.assertEqual(task_paths(task), [made])


class UnchosenTests(Folders):
    def test_an_unchosen_file_that_was_there_before_stays(self):
        theirs = self.put('pack/b.bin')
        data = torrent('pack', ['a.bin', 'b.bin', 'c.bin'])
        not_own = ondisk.already_there(self.saves, data, '1')
        self.assertEqual(not_own, [theirs])
        ours = [self.put('pack/a.bin'), self.put('pack/c.bin')]      # c: its pieces next to a's
        task = self.torrent_task('pack', ['a.bin', 'b.bin', 'c.bin'], not_own=not_own)
        self.assertEqual(sorted(task_paths(task, Client([theirs, *ours]))), ours)

    def test_both_engines_note_them_at_the_first_hand_over(self):
        self.enterContext(mock.patch.dict(os.environ, ANDROID_PRIVATE=self.root))
        paths.set_data_dir(os.path.join(self.root, 'data'))
        from grabbit.engine import Engine
        from grabbit.settings import Settings
        from grabbit_mobile.engine import MobileEngine
        theirs = self.put('pack/b.bin')
        data = torrent('pack', ['a.bin', 'b.bin'])
        client = mock.Mock()
        client.call.return_value = 'gid'
        desktop = Engine(Settings(download_dir=self.saves))
        desktop.client, desktop.running = client, True
        with mock.patch.object(ondisk, 'needs_look', lambda *args: False):
            task = desktop.add_torrent(data, selected=[1])
            self.assertEqual(task.not_own, [theirs])
            phone = MobileEngine(Settings(android_download_dir=self.saves), on_change=lambda: None)
            phone.client = client
            self.assertEqual(phone.add_torrent(data, selected=[1]).not_own, [theirs])


class RenamedTests(Folders):
    """aria2 may write a torrent's files under names of its own."""

    def test_they_are_kept_and_go_with_it(self):
        ours = [self.put('pack_/a_.bin'), self.put('pack_/b.bin')]
        task = self.torrent_task('pack?', ['a?.bin', 'b.bin'])
        self.assertTrue(note_reported(task, ours))
        self.assertEqual(sorted(task.renamed), ours)
        self.assertEqual(task.file_path, self.path('pack_'))
        self.assertEqual(task_paths(task), [self.path('pack_')])
        self.put('pack_/mine.txt')
        self.assertEqual(sorted(task_paths(task)), ours)

    def test_none_are_kept_when_the_names_are_the_torrents(self):
        ours = self.put('pack/a.bin')
        task = self.torrent_task('pack', ['a.bin'])
        note_reported(task, [ours, os.path.join(self.root, 'out')])
        self.assertEqual((task.renamed, task.file_path), ([], self.path('pack')))

    def test_they_persist_and_older_lists_load(self):
        paths.set_data_dir(os.path.join(self.root, 'data'))
        store = TaskStore()
        store.add(Task(id='new', renamed=['r'], not_own=['n']))
        store.save(force=True)
        again = TaskStore()
        again.load()
        self.assertEqual((again.get('new').renamed, again.get('new').not_own), (['r'], ['n']))
        old = Task.from_json({'kind': 'torrent'})
        self.assertEqual((old.renamed, old.not_own), ([], None))

    def test_both_engines_ask_before_forgetting(self):
        paths.set_data_dir(os.path.join(self.root, 'data'))
        from grabbit.settings import Settings
        from grabbit_mobile.engine import MobileEngine
        made = self.put('x.1.zip')
        phone = MobileEngine(Settings(android_download_dir=self.saves), on_change=lambda: None)
        for status in ('complete', 'error'):
            phone.client = Client([made])
            task = Task(kind=KIND_HTTP, save_dir=self.saves, out='x.zip', gid='1')
            phone._apply(task, {'status': status, 'completedLength': '4', 'totalLength': '8'})
            self.assertEqual(task.file_path, made, status)
        from grabbit.engine import Engine
        desktop = Engine(Settings(download_dir=self.saves))
        desktop.client = Client([made])
        desktop._submit = lambda work: work()
        desktop._deferred_result = mock.Mock(emit=lambda apply, files: apply(files))
        for status in ('complete', 'error'):
            task = Task(kind=KIND_HTTP, save_dir=self.saves, out='x.zip', gid='1')
            desktop._update_task(task, {'status': status, 'completedLength': '4', 'totalLength': '8'}, [])
            self.assertEqual(task.file_path, made, status)


class LeftoverTests(Folders):
    def test_empty_folders_of_the_torrents_go(self):
        self.put('pack/sub/deep/a.bin')
        task = self.torrent_task('pack', ['sub/deep/a.bin', 'mine/b.bin'])
        self.put('pack/mine/kept.txt')
        os.remove(self.path('pack/sub/deep/a.bin'))
        remove_empty_folders(task)
        self.assertEqual(os.listdir(self.path('pack')), ['mine'])
        self.assertTrue(os.path.isdir(self.saves))

    @unittest.skipUnless(os.name != 'nt', 'needs symbolic links')
    def test_nothing_through_a_link(self):
        os.makedirs(self.path('elsewhere/sub'))
        os.symlink(self.path('elsewhere'), self.path('pack'))
        remove_empty_folders(self.torrent_task('pack', ['sub/a.bin']))
        self.assertTrue(os.path.isdir(self.path('elsewhere/sub')) and os.path.islink(self.path('pack')))

    def test_a_video_left_outside_is_logged(self):
        task = Task(kind=KIND_MEDIA, save_dir=self.saves, file_path=os.path.join(self.root, 'away.mp4'))
        with self.assertLogs('grabbit.tasks', 'WARNING'):
            self.assertEqual(task_paths(task), [])


class EngineTests(Folders):
    """Removing with the files, from the desktop's engine and the phone's."""

    def setUp(self):
        super().setUp()
        paths.set_data_dir(os.path.join(self.root, 'data'))

    def test_the_desktop_engine_checks_again_before_the_recycle_bin(self):
        from grabbit import engine
        binned = []
        outside = os.path.join(self.root, 'other.txt')
        inside = self.put('a.bin')
        fake = mock.Mock()
        task = Task(save_dir=self.saves)
        with mock.patch.object(engine, 'send_to_recycle_bin', binned.extend):
            engine.Engine._delete_when_over(fake, [inside, outside, self.saves], None, task, time.time())
        self.assertEqual(binned, [inside])

    def mobile(self):
        from grabbit.settings import Settings
        from grabbit_mobile.engine import MobileEngine
        engine = MobileEngine(Settings(android_download_dir=self.saves), on_change=lambda: None)
        engine.client = Client()
        return engine

    def test_the_phone_takes_a_torrents_files_and_leaves_the_rest(self):
        engine = self.mobile()
        ours = [self.put('pack/a.bin'), self.put('pack/sub/b.bin')]
        mine = self.put('pack/sub/mine.txt')
        task = engine.store.add(self.torrent_task('pack', ['a.bin', 'sub/b.bin']))
        engine.remove([task.id], delete_files=True)
        self.assertEqual([os.path.exists(path) for path in (*ours, mine)], [False, False, True])

    def test_the_phone_takes_a_whole_torrent(self):
        engine = self.mobile()
        self.put('pack/sub/b.bin')
        task = engine.store.add(self.torrent_task('pack', ['sub/b.bin']))
        engine.remove([task.id], delete_files=True)
        self.assertFalse(os.path.exists(self.path('pack')))
        self.assertTrue(os.path.isdir(self.saves))

    def test_the_phone_deletes_only_inside(self):
        engine = self.mobile()
        file = self.put('a.bin')
        engine._delete(self.saves, self.saves)
        engine._delete(file, os.path.join(self.root, 'elsewhere'))
        self.assertTrue(os.path.exists(file))
        removed = []
        with mock.patch('os.remove', removed.append), mock.patch('os.path.exists', lambda path: True):
            engine._delete(os.path.abspath('/a-file-in-the-root'), os.path.abspath('/'))
        self.assertEqual(removed, [os.path.abspath('/a-file-in-the-root')])

    def test_a_new_download_never_goes_on_from_a_file_there(self):
        task = Task(kind=KIND_HTTP, save_dir=self.saves, out='x.zip')
        self.assertEqual(direct_options(task), {'dir': self.saves, 'continue': 'false', 'out': './x.zip'})
        task.done = 10              # cut short: its control file is what it goes on from
        self.assertTrue(note_out(task, [os.path.join(self.saves, 'x.1.zip')]))
        self.assertFalse(note_out(task, [os.path.join(self.saves, 'x.1.zip')]))
        self.assertFalse(note_out(task, [os.path.join(self.root, 'y.zip')]))
        self.assertEqual(direct_options(task), {'dir': self.saves, 'continue': 'false', 'out': './x.1.zip'})
        task.file_path = os.path.join(self.saves, 'x.2.zip')
        self.assertEqual(direct_options(task), {'dir': self.saves, 'continue': 'true', 'out': './x.2.zip'})

    def test_shutdown_before_the_first_poll_and_after_an_unseen_completion(self):
        from grabbit.engine import Engine
        from grabbit.settings import Settings
        from grabbit.aria2rpc import Aria2Error
        for engine in (self.mobile(), Engine(Settings(download_dir=self.saves))):
            engine.store = TaskStore()
            engine.client = mock.Mock()
            running = engine.store.add(Task(save_dir=self.saves, out='x.zip', gid='1'))
            finished = engine.store.add(Task(save_dir=self.saves, out='y.zip', gid='2'))
            paused = engine.store.add(Task(save_dir=self.saves, gid='3', state=State.PAUSED, done=5, total=12))
            late = engine.store.add(Task(save_dir=self.saves, gid='4', state=State.COMPLETED, out='z.zip'))
            engine.client.multicall.return_value = [
                '1', Aria2Error('Already complete'),
                {'status': 'active', 'files': [{'path': self.path('x.1.zip')}], 'completedLength': '0'},
                {'status': 'complete', 'files': [{'path': self.path('y.1.zip')}], 'completedLength': '7'},
                {'status': 'paused', 'completedLength': '0', 'totalLength': '0'},
                {'status': 'complete', 'files': [{'path': self.path('z.1.zip')}], 'completedLength': '8'}]
            client = engine.client
            with mock.patch.object(engine.store, 'save') as save:
                engine.shutdown()
            save.assert_called_once_with(force=True)
            self.assertEqual(client.multicall.call_args.args[0][:2],
                             [('aria2.forcePause', ['1']), ('aria2.forcePause', ['2'])])
            self.assertEqual((running.out, running.state), ('x.1.zip', State.QUEUED))
            self.assertEqual((finished.file_path, finished.state), (self.path('y.1.zip'), State.COMPLETED))
            self.assertEqual((paused.state, paused.done, paused.total), (State.PAUSED, 5, 12))
            self.assertEqual(late.file_path, self.path('z.1.zip'))

    def test_the_phone_notes_the_name_a_download_runs_under(self):
        engine = self.mobile()
        task = engine.store.add(Task(kind=KIND_HTTP, save_dir=self.saves, out='x.zip', gid='1'))
        files = [{'path': os.path.join(self.saves, 'x.1.zip')}]
        with mock.patch.object(engine.client, 'call', return_value=files, create=True) as call:
            for done in ('0', '5', '9'):
                engine._apply(task, {'status': 'active', 'completedLength': done, 'totalLength': '10'})
        self.assertEqual((task.out, call.call_count), ('x.1.zip', 1))

    def test_the_phone_lists_only_inside(self):
        from grabbit_mobile.files import finished_files
        Path(self.root, 'other.txt').write_bytes(b'data')
        ours = self.put('pack/a.bin')
        task = self.torrent_task('pack', ['a.bin', '../../other.txt'])
        self.assertEqual(finished_files(task), [ours])
        self.assertEqual(finished_files(self.torrent_task('..')), [])


if __name__ == '__main__':
    unittest.main()
