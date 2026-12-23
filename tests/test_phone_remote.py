"""The phone window's talk with its downloader, over a real socket on this machine: the list comes
at once, goes on coming whatever goes wrong, and a download is never added twice.
    <Grabbit's venv python> tests\\test_phone_remote.py"""
import os
import socket
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'android'), str(ROOT / 'app')]

from grabbit import analyze as analyze_mod  # noqa: E402
from grabbit import paths as grabbit_paths  # noqa: E402
from grabbit.settings import Settings  # noqa: E402
from grabbit.tasks import State, Task  # noqa: E402
from grabbit_mobile import host as host_mod  # noqa: E402
from grabbit_mobile import paths as phone_paths  # noqa: E402
from grabbit_mobile import remote, wire  # noqa: E402


def wait(check, seconds=8.0):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if check():
            return True
        time.sleep(0.005)
    return bool(check())


class RemoteTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(temp.cleanup)
        env = mock.patch.dict(os.environ, {'ANDROID_PRIVATE': temp.name})
        env.start()
        self.addCleanup(env.stop)
        grabbit_paths.set_data_dir(os.path.join(temp.name, 'grabbit'))
        self.messages, self.hosts = [], []
        self.fault = None       # fault(host, request, answer) -> the result

    def host(self, keys=True):
        """A real Host and its socket, without aria2: adds are only counted."""
        host = host_mod.Host(Settings())
        host.added = []
        host.engine.add_analysis = lambda result, choice=None: host.added.append(result.url)
        host.engine.store.add(Task(id='one', name='one', state=State.DOWNLOADING))
        answer = host.answer

        def answering(request):
            if self.fault:
                return self.fault(host, request, answer)
            return answer(request)

        host.answer = answering
        host.server = host_mod._Server(('127.0.0.1', 0), host)
        threading.Thread(target=host.server.serve_forever, args=(0.05,), daemon=True).start()
        wire.publish(host.server.server_address[1], host.secret, host.boot)
        self.hosts.append(host)
        self.addCleanup(self.end, host)
        return host

    def end(self, host):
        server, host.server = host.server, None
        if server is None:
            return
        server.shutdown()
        server.server_close()
        self.drop(host)

    def drop(self, host):
        """Cut every line to it."""
        for connection in list(host.connections):
            try:
                connection.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass

    def window(self, start=True, **kw):
        kw.setdefault('on_message', lambda level, text: self.messages.append((level, text)))
        engine = remote.RemoteEngine(Settings(), **kw)
        if start:
            self.run_window(engine)
        return engine

    def run_window(self, engine):
        self.addCleanup(lambda: engine._thread.join(5))
        self.addCleanup(engine.shutdown)
        engine.start()

    def link(self, url='http://example.invalid/a'):
        return analyze_mod.Analysis(url=url, kind=analyze_mod.KIND_FILE)

    def test_the_list_comes_at_once(self):
        self.host()
        began = time.monotonic()
        engine = self.window()
        self.assertTrue(wait(lambda: engine.store.get('one')))
        taken = time.monotonic() - began
        print(f'\n  first snapshot after {taken * 1000:.0f} ms')
        self.assertLess(taken, 0.5)

    def test_a_downloader_slow_to_appear_is_found_quickly(self):
        engine = self.window()
        time.sleep(0.12)
        began = time.monotonic()
        self.host()
        self.assertTrue(wait(lambda: engine.store.get('one')))
        taken = time.monotonic() - began
        print(f'\n  snapshot {taken * 1000:.0f} ms after the downloader appeared')
        self.assertLess(taken, 0.5)

    def test_back_on_screen_it_asks_at_once(self):
        host = self.host()
        engine = self.window()
        self.assertTrue(wait(lambda: engine.store.get('one')))
        engine.set_active(False)
        time.sleep(1.3)
        host.engine.store.add(Task(id='two'))
        began = time.monotonic()
        engine.set_active(True)
        self.assertTrue(wait(lambda: engine.store.get('two')))
        self.assertLess(time.monotonic() - began, 0.5)

    def test_failed_snapshots_are_tried_again_and_commands_still_go(self):
        host = self.host()
        broken = [True]

        def fault(host, request, answer):
            if broken[0] and request['op'] == 'snapshot':
                raise RuntimeError('broken')
            return answer(request)

        self.fault = fault
        changes = []
        with mock.patch.object(remote, 'SILENT', 0.6, create=True):
            engine = self.window(on_change=lambda: changes.append(getattr(engine, 'failing', '')))
            engine.add_analysis(self.link())
            self.assertTrue(wait(lambda: host.added))
            self.assertTrue(wait(lambda: getattr(engine, 'failing', ''), 4))
            self.assertIn(engine.failing, changes)
            self.assertTrue(engine._thread.is_alive())
            broken[0] = False
            self.assertTrue(wait(lambda: engine.store.get('one')))
            self.assertTrue(wait(lambda: engine.failing == ''))
            self.assertEqual(changes[-1], '')

    def test_a_malformed_reply_stops_nothing_and_keeps_the_list(self):
        self.host()
        engine = self.window()
        self.assertTrue(wait(lambda: engine.store.get('one')))
        quick = mock.patch.object(remote, 'BACKOFF', (0.05, 0.1), create=True)
        quick.start()
        self.addCleanup(quick.stop)
        for bad in ({'tasks': [{}]}, {'tasks': None}, None, {'tasks': [], 'messages': [5]}):
            seen = []

            def fault(host, request, answer, bad=bad, seen=seen):
                if request['op'] == 'snapshot':
                    seen.append(1)
                    return bad
                return answer(request)

            self.fault = fault
            self.assertTrue(wait(lambda: len(seen) >= 2), bad)
            self.assertTrue(engine._thread.is_alive(), bad)
            self.assertIsNotNone(engine.store.get('one'), bad)
        self.fault = None
        self.hosts[0].engine.store.add(Task(id='two'))
        self.assertTrue(wait(lambda: engine.store.get('two')))

    def test_a_callback_that_raises_stops_nothing(self):
        host = self.host()

        def raising(*_):
            raise KeyError('window')

        engine = self.window(on_change=raising, on_message=raising)
        self.assertTrue(wait(lambda: engine.store.get('one')))
        host._message('info', 'hello')
        engine.fetch_log(engine.store.get('one'), raising)
        engine.pause(['one'])
        host.engine.store.add(Task(id='two'))
        self.assertTrue(wait(lambda: engine.store.get('two')))
        self.assertTrue(engine._thread.is_alive())

    def test_a_tap_is_confirmed_without_waiting(self):
        host = self.host()

        def slow_add(result, choice=None):
            threading.Timer(0.05, lambda: host.engine.store.add(Task(id='new'))).start()

        host.engine.add_analysis = slow_add
        engine = self.window()
        self.assertTrue(wait(lambda: engine.store.get('one')))
        time.sleep(0.1)
        began = time.monotonic()
        engine.add_analysis(self.link())
        self.assertTrue(wait(lambda: engine.store.get('new')))
        self.assertLess(time.monotonic() - began, 0.6)

    def lose_the_reply(self, lost):
        def fault(host, request, answer):
            result = answer(request)
            if request['op'] == 'add' and lost:
                lost.pop()
                self.drop(host)
            return result

        self.fault = fault

    def test_a_lost_reply_does_not_add_twice(self):
        host = self.host()
        engine = self.window()
        self.assertTrue(wait(lambda: engine.store.get('one')))
        self.lose_the_reply([1])
        engine.add_analysis(self.link())
        engine.remove(['one'])          # goes after it, once there is a line again
        self.assertTrue(wait(lambda: host.engine.store.get('one') is None))
        self.assertEqual(len(host.added), 1)
        self.assertEqual(self.messages, [])

    def test_a_downloader_restarted_under_an_add_is_not_sent_it_again(self):
        old = self.host()
        engine = self.window()
        self.assertTrue(wait(lambda: engine.store.get('one')))

        def fault(host, request, answer):
            result = answer(request)
            if request['op'] == 'add' and host is old:
                self.host()             # the next one, published before this one goes
                self.drop(old)
            return result

        self.fault = fault
        engine.add_analysis(self.link())
        self.assertTrue(wait(lambda: self.messages))
        time.sleep(0.3)
        self.assertEqual([len(h.added) for h in self.hosts], [1, 0])
        self.assertEqual(self.messages, [('warning', remote.UNCONFIRMED)])

    def test_a_line_gone_dead_keeps_the_download_for_the_next(self):
        old = self.host()
        engine = self.window()
        self.assertTrue(wait(lambda: engine.store.get('one')))
        engine.set_active(False)
        time.sleep(1.3)                 # the talker is now waiting for a request
        self.end(old)                   # as the downloader ending does
        new = self.host()
        engine.add_analysis(self.link())
        self.assertTrue(wait(lambda: new.added))
        self.assertEqual((len(old.added), len(new.added)), (0, 1))

    def test_an_older_downloader_is_never_sent_an_add_twice(self):
        """One left running by the version before does not know the keys."""
        host = self.host()
        real = wire.send

        def older(sock, message):
            message = {k: v for k, v in message.items() if k != 'keys'}
            real(sock, message)

        with mock.patch.object(wire, 'send', older):
            engine = self.window()
            self.assertTrue(wait(lambda: engine.store.get('one')))
            self.lose_the_reply([1])
            engine.add_analysis(self.link())
            self.assertTrue(wait(lambda: self.messages))
            time.sleep(0.3)
        self.assertEqual(len(host.added), 1)

    def test_a_stopping_downloader_turns_an_add_away(self):
        old = self.host()
        engine = self.window()
        self.assertTrue(wait(lambda: engine.store.get('one')))
        old.stopping = True
        engine.add_analysis(self.link())
        time.sleep(0.3)
        old.server.shutdown()
        old.server.server_close()
        new = self.host()
        self.drop(old)
        self.assertTrue(wait(lambda: new.added))
        self.assertEqual((len(old.added), len(new.added)), (0, 1))

    def test_a_download_asked_for_just_before_closing_is_sent(self):
        host = self.host()
        engine = self.window()
        self.assertTrue(wait(lambda: engine.store.get('one')))

        def fault(host, request, answer):
            if request['op'] in ('ping', 'add'):
                time.sleep(0.3)
            return answer(request)

        self.fault = fault
        engine.add_analysis(self.link())
        time.sleep(0.02)
        began = time.monotonic()
        engine.shutdown()
        self.assertLess(time.monotonic() - began, 1.5)
        engine._thread.join(5)
        self.assertEqual(len(host.added), 1)
        self.assertFalse((phone_paths.data_dir() / 'unsent.json').exists())

    def test_a_download_that_could_not_be_sent_is_sent_at_the_next_start(self):
        with mock.patch.object(remote, 'CLOSING', 0.3, create=True):
            first = self.window()
            first.add_analysis(self.link())
            first.shutdown()
            first._thread.join(5)
        host = self.host()
        second = self.window()
        self.assertTrue(wait(lambda: host.added, 4))
        self.assertTrue(wait(lambda: not (phone_paths.data_dir() / 'unsent.json').exists()))
        second.shutdown()
        second._thread.join(5)
        self.window()
        time.sleep(0.3)
        self.assertEqual(len(host.added), 1)

    def test_a_download_sent_but_unconfirmed_at_closing_is_not_sent_to_another(self):
        old = self.host()
        first = self.window()
        self.assertTrue(wait(lambda: first.store.get('one')))
        release = threading.Event()
        self.addCleanup(release.set)

        def fault(host, request, answer):
            result = answer(request)
            if request['op'] == 'add' and host is old:
                release.wait(10)
            return result

        self.fault = fault
        with mock.patch.object(remote, 'CLOSING', 0.3, create=True):
            first.add_analysis(self.link())
            self.assertTrue(wait(lambda: old.added))
            first.shutdown()
            first._thread.join(5)
        self.end(old)
        new = self.host()
        self.window()
        self.assertTrue(wait(lambda: self.messages, 4))
        self.assertEqual((len(new.added), self.messages),
                         (0, [('warning', remote.UNCONFIRMED)]))

    def test_a_stopping_downloader_changes_nothing(self):
        host = host_mod.Host(Settings())
        saving, save = threading.Event(), threading.Event()
        done = []
        host.engine.pause = host.engine.resume = lambda ids: done.append('change')
        host.engine.remove = lambda ids, delete_files=False: done.append('change')
        host.engine.apply_settings = lambda settings: done.append('change')

        def shutdown():
            saving.set()
            save.wait(5)

        host.engine.shutdown = shutdown
        stopper = threading.Thread(target=host.stop)
        stopper.start()
        self.assertTrue(saving.wait(5))
        refused = []

        def ask(op):
            try:
                host.answer({'op': op, 'ids': ['one']})
            except Exception:
                refused.append(op)

        ops = ('pause', 'resume', 'remove', 'settings')
        askers = [threading.Thread(target=ask, args=(op,)) for op in ops]
        for thread in askers:
            thread.start()
        time.sleep(0.2)
        save.set()
        for thread in askers + [stopper]:
            thread.join(5)
        self.assertEqual((done, sorted(refused)), ([], sorted(ops)))

    def test_a_slow_start_and_a_long_removal_are_not_failures(self):
        with mock.patch.object(remote, 'SILENT', 0.6, create=True):
            engine = self.window()
            time.sleep(1.2)
            self.assertEqual(engine.failing, '')
            self.host()
            self.assertTrue(wait(lambda: engine.store.get('one')))
            seen = []
            engine.on_change = lambda: seen.append(engine.failing)

            def fault(host, request, answer):
                if request['op'] == 'remove':
                    time.sleep(1.5)
                return answer(request)

            self.fault = fault
            engine.remove(['one'])
            time.sleep(2.0)
        self.assertEqual(set(seen), {''})

    def test_the_details_sheet_asks_for_no_extra_snapshots(self):
        asked = []

        def fault(host, request, answer):
            asked.append(request['op'])
            return answer(request)

        self.fault = fault
        self.host()
        engine = self.window()
        self.assertTrue(wait(lambda: engine.store.get('one')))
        time.sleep(0.2)
        del asked[:]
        for _ in range(3):
            engine.fetch_log(engine.store.get('one'), lambda lines: None)
            time.sleep(0.8)
        self.assertLessEqual(asked.count('snapshot'), 4)

    def test_an_add_given_up_on_does_not_say_to_try_again(self):
        host = self.host()
        engine = self.window()
        self.assertTrue(wait(lambda: engine.store.get('one')))
        self.lose_the_reply([1, 1, 1])
        engine.add_analysis(self.link())
        self.assertTrue(wait(lambda: self.messages))
        self.assertEqual(self.messages, [('warning', remote.UNCONFIRMED)])
        self.assertEqual(len(host.added), 1)

    def test_after_a_lost_line_the_downloader_is_started_twice_then_left(self):
        host = self.host()
        begun = []
        controls = mock.Mock()
        controls.begin = lambda context: begun.append(time.monotonic())
        with mock.patch.object(remote, 'RELAUNCH', 0.4, create=True):
            engine = self.window(controls=controls)
            self.assertTrue(wait(lambda: engine.store.get('one')))
            del begun[:]
            engine._launched = 0.0
            wire.address_file().unlink()
            self.end(host)
            time.sleep(1.5)
        self.assertEqual(len(begun), 2)

    def unsent(self):
        return phone_paths.data_dir() / 'unsent.json'

    def slow(self, seconds, *ops):
        def fault(host, request, answer):
            if request['op'] in ops:
                time.sleep(seconds)
            return answer(request)

        self.fault = fault

    def test_a_slow_start_does_not_flash_the_banner(self):
        with mock.patch.object(remote, 'SILENT', 0.6):
            engine = self.window(start=False)
            seen = []
            engine.on_change = lambda: seen.append(engine.failing)
            self.run_window(engine)
            time.sleep(1.2)
            self.slow(0.4, 'snapshot')
            self.host()
            self.assertTrue(wait(lambda: engine.store.get('one')))
        self.assertEqual(set(seen) - {''}, set())

    def test_a_closing_window_leaves_the_new_one_its_downloads(self):
        self.host()
        self.slow(0.6, 'ping')
        old = self.window()
        self.assertTrue(wait(lambda: old.store.get('one')))
        old.add_analysis(self.link('http://example.invalid/1'))
        time.sleep(0.05)
        with mock.patch.object(remote, 'JOIN', 0.05):
            old.shutdown()
        new = self.window(start=False)
        new.add_analysis(self.link('http://example.invalid/2'))
        new.set_active(False)
        old._thread.join(5)
        kept = self.unsent().read_text(encoding='utf-8')
        self.assertIn('invalid/2', kept)
        self.assertNotIn('invalid/1', kept)

    def test_an_add_another_window_handed_over_is_not_sent_to_the_replacement(self):
        first = self.host()
        pings, go = [], threading.Event()
        self.addCleanup(go.set)

        def fault(host, request, answer):
            if request['op'] == 'ping' and host is first:
                pings.append(1)
                if len(pings) == 1:
                    time.sleep(0.5)         # the old window's, and then it sends
                else:
                    go.wait(5)              # the new one's: the downloader goes
            result = answer(request)
            if request['op'] == 'add' and host is first:
                release.wait(5)             # taken, and never confirmed
            return result

        release = threading.Event()
        self.addCleanup(release.set)
        self.fault = fault
        old = self.window()
        self.assertTrue(wait(lambda: old.store.get('one')))
        old.add_analysis(self.link())
        time.sleep(0.05)
        with mock.patch.object(remote, 'CLOSING', 1.0), mock.patch.object(remote, 'JOIN', 0.05):
            old.shutdown()
        self.window()
        self.assertTrue(wait(lambda: first.added))
        old._thread.join(5)
        second = self.host()
        self.end(first)
        go.set()
        self.assertTrue(wait(lambda: self.messages, 5))
        time.sleep(0.3)
        self.assertEqual((len(first.added), len(second.added)), (1, 0))

    def test_a_download_a_day_old_is_dropped_and_said(self):
        with mock.patch.object(remote, 'CLOSING', 0.2):
            first = self.window()
            first.add_analysis(self.link())
            first.add_analysis(self.link())
            first.shutdown()
            first._thread.join(5)
        host = self.host()
        later = time.time() + 90000
        with mock.patch.object(remote.time, 'time', lambda: later):
            second = self.window()
        self.assertTrue(wait(lambda: second.store.get('one')))
        time.sleep(0.2)
        self.assertEqual((host.added, self.messages, self.unsent().exists()),
                         ([], [('warning', remote.EXPIRED)], False))

    def test_leaving_the_screen_writes_down_what_is_still_to_send(self):
        engine = self.window()
        engine.add_analysis(self.link())
        engine.set_active(False)
        self.assertIn('invalid/a', self.unsent().read_text(encoding='utf-8'))

    def test_closing_does_not_wait_for_a_request_that_only_reads(self):
        release = threading.Event()
        self.addCleanup(release.set)

        def fault(host, request, answer):
            if request['op'] == 'log':
                release.wait(5)
            return answer(request)

        self.fault = fault
        self.host()
        engine = self.window()
        self.assertTrue(wait(lambda: engine.store.get('one')))
        engine.fetch_log(engine.store.get('one'), lambda lines: None)
        time.sleep(0.1)
        began = time.monotonic()
        engine.shutdown()
        self.assertLess(time.monotonic() - began, 0.2)

    def test_an_unreadable_file_of_downloads_is_removed(self):
        for text in ('{bad', 'null', '[5]', '[{"request": {"op": "add", "key": "k"}}]'):
            self.unsent().write_text(text, encoding='utf-8')
            engine = self.window()
            self.assertFalse(self.unsent().exists(), text)
            engine.shutdown()
            engine._thread.join(5)

    def test_closing_does_not_wait_for_a_silent_downloader(self):
        release = threading.Event()
        self.addCleanup(release.set)

        def fault(host, request, answer):
            release.wait(10)
            return answer(request)

        self.fault = fault
        self.host()
        engine = self.window()
        self.assertTrue(wait(lambda: engine.connected))
        time.sleep(1.3)
        began = time.monotonic()
        engine.shutdown()
        engine._thread.join(5)
        self.assertLess(time.monotonic() - began, 1.0)

    def test_a_silent_downloader_is_reported_while_still_waiting(self):
        release = threading.Event()
        self.addCleanup(release.set)

        def fault(host, request, answer):
            release.wait(10)
            return answer(request)

        self.fault = fault
        self.host()
        with mock.patch.object(remote, 'SILENT', 0.6, create=True):
            engine = self.window()
            self.assertTrue(wait(lambda: getattr(engine, 'failing', ''), 4))
            engine.set_active(False)
            self.assertEqual(engine.failing, '')


if __name__ == '__main__':
    unittest.main()
