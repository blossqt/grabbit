"""The window's side of the downloader.

The downloads run in a process of their own (host.py), so that they outlive
the window. This offers the window everything MobileEngine would, done over
there: a copy of the download list is kept here to draw from - read from disk
at once, so the window opens with the list already in it, then brought up to
date from the downloader every second while the window is on screen - and
anything that changes a download is sent across and done there.

One thread does all the talking, in turn: whatever the window asked, and a
snapshot every second in between. If the downloader goes - it ends itself once
there is nothing to do and no window asking - it is started again. Nothing that
goes wrong in one turn may end that thread: the list would never update again.
"""

import json
import logging
import os
import queue
import socket
import threading
import time
import uuid

from grabbit import analyze as analyze_mod
from grabbit.tasks import State, Task, TaskStore

from . import paths, wire

log = logging.getLogger(__name__)

# How long to wait for the downloader to come up before asking Android to
# start it again.
PATIENCE = 12.0
# How often the window's copy is brought up to date while it is on screen.
EVERY = 1.0
# The waits between the first tries to reach a downloader: it is often up
# already, or nearly. After these, a try every quarter of a second.
QUICK = (0.02, 0.03, 0.05, 0.1, 0.1)
# Extra looks after a tap: the downloader adds on a thread of its own, so the
# snapshot taken straight after may not have the download yet.
SETTLE = (0.15, 0.35)
# After a snapshot that failed: twice as long each time, from and up to.
BACKOFF = (0.25, 3.0)
# How long without a snapshot before the window is told (failing): with a line
# to the downloader, while it starts (longer than PATIENCE), and while it is
# doing something asked of it, such as deleting a large folder.
SILENT = 5.0
STARTING = 20.0
BUSY = 30.0
# After a line is lost, one more try at starting the downloader this much later:
# the first may have reached the one that was ending.
RELAUNCH = 2.0
# How long a closing window goes on sending what was asked, and how much of
# that shutdown() waits for. Downloads still unsent are kept in UNSENT.
CLOSING = 3.0
JOIN = 1.0
UNSENT = 'unsent.json'
STALE = 24 * 60 * 60.0                  # how long a kept download is still wanted
EXPIRED = ('A download from more than a day ago was not added. '
           'Add it again if it is still wanted.')
# A window opened as the last one closes shares that file with it.
_FILE_LOCK = threading.Lock()
# Requests that only read: a closing window does not wait for these.
READS = frozenset({'snapshot', 'log', 'query'})
# The requests that change what is in the list, worth extra looks afterwards.
TAPS = frozenset({'add', 'pause', 'resume', 'remove'})
FAILING = 'The downloader is not responding. Grabbit is trying again.'
# How long one request may wait for its reply, looked at every SLICE.
ANSWER = 60.0
SLICE = 0.25
# Requests that come to the same whether they are done once or twice, and so
# may be sent again when the reply was lost.
REPEATABLE = frozenset({'pause', 'resume', 'remove', 'settings', 'query', 'log'})
UNCONFIRMED = ('The downloader stopped before confirming the download. '
               'Check the list, and add it again if it is missing.')


class RemoteError(Exception):
    """The downloader was asked, and could not do it."""


class _ReadOnlyStore(TaskStore):
    """The window's copy: the downloader keeps the list on disk, not this."""

    def save(self, force: bool = False):
        pass


class RemoteEngine:
    """MobileEngine, as the window sees it, with the work done elsewhere.

    controls and context are DownloadService's static methods for the window
    and the activity they take (bootstrap.window_controls). schedule(fn) runs
    fn on the thread that draws; by default it runs at once.
    """

    def __init__(self, settings, on_change=None, on_message=None,
                 controls=None, context=None, schedule=None):
        self.settings = settings
        self.store = _ReadOnlyStore()
        self.store.load()
        self.on_change = on_change or (lambda: None)
        self.on_message = on_message or (lambda level, text: None)
        self.controls = controls
        self.context = context
        self._schedule = schedule or (lambda fn: fn())
        self.connected = False          # talking to a downloader
        self.running = False            # and its aria2 is up
        self.version = ''
        self.stats = {}
        self.held = False               # Wi-Fi only, waiting for Wi-Fi
        self.failing = ''               # why the list is not updating, if so

        self._requests = queue.Queue()
        self._stop = threading.Event()
        self._active = True             # the window is on screen
        self._thread = None
        self._reader = None
        self._numbered = 0
        self._boot = None
        self._after = 0                 # the last message already shown
        self._latest = None             # a snapshot waiting to be drawn
        self._drawing = False           # and _draw is on its way for it
        self._handover = threading.Lock()
        self._launched = 0.0
        self._edits = 0                 # how many taps have changed the copy here
        self._unsent = None             # a request the line went down under
        self._outbox = {}               # downloads asked for, not yet confirmed
        self._outbox_lock = threading.Lock()
        self._kept = False              # and whether they are written down
        self._busy = ''                 # the request out, snapshots aside
        self._stop_by = 0.0             # when a closing window gives up sending
        self._relaunch = None           # when to try starting it once more
        self._tries = 0                 # how often its reply has been lost
        self._sent = False              # the latest request left in full
        self._keys = False              # this downloader knows a request done twice
        self._wake = threading.Event()  # cuts short a wait for the downloader
        self._quick = True              # try to reach it in quick succession
        self._wait = 0.0                # until the next snapshot is due
        self._settle = []               # the extra looks still owed to a tap
        self._failures = 0              # snapshots failed in a row
        self._drops = 0                 # lines lost in a row, nothing answered
        self._heard = None              # when the last snapshot arrived

    # ---------------------------------------------------------- starting
    def start(self) -> bool:
        """Start the downloader, if need be, and begin talking to it. From
        the main thread: Android starts a service only for an app on screen."""
        self.launch()
        self._heard = time.monotonic()
        self._restore()
        self._thread = threading.Thread(target=self._talk, name='grabbit-remote', daemon=True)
        self._thread.start()
        return True

    def launch(self) -> bool:
        self._launched = time.monotonic()
        if self.controls is None:
            return False
        try:
            self.controls.begin(self.context)
            return True
        except Exception as exc:
            # Off screen, Android starts nothing; the next time on screen will.
            # Ask again shortly, not after the whole of PATIENCE.
            self._launched -= max(0.0, PATIENCE - 2.0)
            log.warning('could not start the downloader: %s', exc)
            return False

    def expect(self, title: str):
        """A download was just asked for: have the downloader in the
        foreground at once, while the app is certainly on screen."""
        if self.controls is None:
            return
        try:
            self.controls.expect(self.context, title or 'Download')
        except Exception as exc:
            log.warning('could not bring the downloader forward: %s', exc)

    def set_active(self, active: bool):
        """The window came on screen, or left it. Off screen it stops asking,
        which lets the downloader end itself once there is nothing to do; back
        on screen it asks at once, starting it again if it has gone."""
        back = active and not self._active
        if back:
            # Time off screen is not time without an answer.
            self._heard = time.monotonic()
            self._launched = 0.0                # if it has gone, start it at once
            self._quick = True
        self._active = active
        if not active and self._outbox:
            # A phone may end the app from here on without another word.
            self._save_outbox(keep=True)
        if active:
            self._requests.put(None)            # wake the talker for a snapshot
            self._wake.set()
        else:
            self._set_failing('')

    def shutdown(self):
        """The window is closing. The downloads carry on regardless.

        What has been asked is still sent, for up to CLOSING. The thread ends
        with the process, so wait for it a moment, and first write down the
        downloads it has yet to deliver."""
        self._stop_by = time.monotonic() + CLOSING
        self._stop.set()
        self._requests.put(None)
        self._wake.set()
        if self._thread is not None and (
                self._outbox or (self._busy and self._busy not in READS) or self._pending()):
            self._save_outbox()
            self._thread.join(JOIN)

    def _pending(self) -> bool:
        """Whether a change asked for has still to be sent."""
        with self._requests.mutex:
            return any(item is not None and item[0].get('op') not in READS
                       for item in (self._unsent, *self._requests.queue))

    # ------------------------------------------------- downloads not yet sent
    @staticmethod
    def _read_kept() -> dict:
        """The downloads written down, by key. A file that cannot be read is
        removed, having been logged: it would only fail again."""
        path = paths.data_dir() / UNSENT
        try:
            entries = json.loads(path.read_text(encoding='utf-8'))
            kept = {}
            for entry in entries:
                request = entry['request']
                if not (request['op'] == 'add' and isinstance(request['analysis'], dict)):
                    raise ValueError('not a download')
                kept[request['key']] = entry
            return kept
        except FileNotFoundError:
            return {}
        except Exception:
            log.exception('could not read the unsent downloads')
            try:
                path.unlink(missing_ok=True)
            except OSError:
                pass
            return {}

    def _save_outbox(self, keep: bool = False, forget: str = '', revert: str = ''):
        """Bring the file up to date with this window's downloads, leaving any
        other window's as they are. Written only once there is reason to: the
        app leaving the screen or closing, or a file already there."""
        with _FILE_LOCK:
            if not (keep or self._stop.is_set() or self._kept):
                return
            try:
                kept = self._read_kept()
                kept.pop(forget, None)
                written = []
                with self._outbox_lock:
                    for key, entry in self._outbox.items():
                        if entry.get('filed') and key not in kept:
                            continue            # another window has seen to it
                        if entry['to'] is None and key != revert and key in kept:
                            entry['to'] = kept[key].get('to')
                        written.append(entry)
                        kept[key] = {name: entry[name] for name in ('request', 'to', 'at')}
                path = paths.data_dir() / UNSENT
                self._kept = bool(kept)
                if not kept:
                    path.unlink(missing_ok=True)
                    return
                tmp = path.with_suffix('.tmp')
                tmp.write_text(json.dumps(list(kept.values()), default=str), encoding='utf-8')
                os.replace(tmp, path)
                for entry in written:
                    entry['filed'] = True       # only once it is really there
            except OSError as exc:
                log.warning('could not keep the unsent downloads: %s', exc)

    def _restore(self):
        """Send what the window closed before it could, last time."""
        with _FILE_LOCK:
            kept = self._read_kept()
        stale = []
        for key, entry in kept.items():
            request = entry['request']
            at = entry.get('at') or time.time()
            self._kept = True
            if time.time() - at > STALE:
                stale.append(key)
                continue
            self._outbox[key] = {'request': request, 'to': entry.get('to'), 'at': at,
                                 'filed': True}
            self._ask(request)
            if entry.get('to') is None:
                self.expect(request['analysis'].get('fields', {}).get('title', ''))
        for key in stale:
            self._save_outbox(forget=key)
        if stale:
            self._later(self.on_message, 'warning', EXPIRED)
        elif not kept:
            try:
                (paths.data_dir() / UNSENT).unlink(missing_ok=True)
            except OSError:
                pass

    def _claim(self, entry: dict):
        """Before a download goes: what the file now says of it, since another
        window may have handed it over. None when it has been seen to, False
        when this downloader cannot tell whether it has had it."""
        with _FILE_LOCK:
            if entry.get('filed'):
                kept = self._read_kept().get(entry['request']['key'])
                if kept is None:
                    return None
                entry['to'] = kept.get('to') or entry['to']
        if entry['to'] is not None and not (self._keys and entry['to'] == self._boot):
            return False
        return True

    def _forget(self, request: dict):
        with self._outbox_lock:
            self._outbox.pop(request.get('key'), None)
        self._save_outbox(forget=request.get('key'))

    # --------------------------------------------------- what is asked for
    def analyze_link(self, url: str, on_done) -> None:
        """Reading a link happens here, in the window's process: nothing is
        fetched until a choice has been made, and there may be none."""
        def work():
            try:
                result = analyze_mod.analyze(url.strip(), self.settings)
            except Exception as exc:
                result = analyze_mod.Analysis(url=url, kind=analyze_mod.KIND_ERROR,
                                              error=f'Could not read that link: {exc}')
            on_done(result)

        threading.Thread(target=work, name='grabbit-analyze', daemon=True).start()

    def add_analysis(self, result, choice: dict | None = None) -> None:
        # The key lets the downloader tell a repeat from a second download.
        request = {'op': 'add', 'key': uuid.uuid4().hex, 'analysis': wire.encode(result),
                   'choice': dict(choice or {})}
        with self._outbox_lock:
            # 'to' is the downloader that may have had it.
            self._outbox[request['key']] = {'request': request, 'to': None, 'at': time.time()}
        self._ask(request)

    def pause(self, task_ids):
        self._mark(task_ids, State.PAUSED, 'pause')

    def resume(self, task_ids):
        self._mark(task_ids, State.QUEUED, 'resume')

    def remove(self, task_ids, delete_files: bool = False):
        task_ids = list(task_ids)
        for task_id in task_ids:
            self.store.remove(task_id)
        # Asked before counted: a snapshot that counts this tap has it sent.
        self._ask({'op': 'remove', 'ids': task_ids, 'delete_files': bool(delete_files)})
        self._edits += 1
        self._guard(self.on_change)

    def settings_changed(self):
        """The window saved new settings: the downloader reads them again."""
        self._ask({'op': 'settings'})

    def fetch_files(self, task, callback):
        self._query('aria2.getFiles', [task.gid], [], callback) if task.gid else callback([])

    def fetch_peers(self, task, callback):
        if task.gid and task.is_torrent:
            self._query('aria2.getPeers', [task.gid], [], callback)
        else:
            callback([])

    def fetch_status(self, task, keys, callback):
        self._query('aria2.tellStatus', [task.gid, keys], {}, callback) if task.gid else callback({})

    def fetch_log(self, task, callback):
        # 'task', not 'id': every request's id is its number on the line (_call).
        self._ask({'op': 'log', 'task': task.id}, lambda result: callback(result or []))

    def _query(self, method, args, default, callback):
        self._ask({'op': 'query', 'method': method, 'args': args},
                  lambda result: callback(result if result is not None else default))

    def _mark(self, task_ids, state, op):
        """Show a tap's effect at once; the next snapshot has the last word."""
        task_ids = list(task_ids)
        for task_id in task_ids:
            task = self.store.get(task_id)
            if task is not None:
                task.state = state
                if state == State.PAUSED:
                    task.down_speed = task.up_speed = 0
        self._ask({'op': op, 'ids': task_ids})
        self._edits += 1
        self._guard(self.on_change)

    def _ask(self, request: dict, callback=None):
        self._requests.put((request, callback))
        self._wake.set()

    # ---------------------------------------------------------- telling
    @staticmethod
    def _guard(fn, *args):
        """Call into the window: an error there is logged, and goes no further."""
        try:
            fn(*args)
        except Exception:
            log.exception('the window could not take what the downloader said')

    def _later(self, fn, *args) -> bool:
        """_guard, on the thread that draws."""
        try:
            self._schedule(lambda: self._guard(fn, *args))
            return True
        except Exception:
            log.exception('could not reach the thread that draws')
            return False

    def _set_failing(self, text: str):
        if text != self.failing:
            self.failing = text
            self._later(self.on_change)

    def _check_failing(self):
        if not self._active:
            self._set_failing('')
        elif self._heard is not None:
            limit = BUSY if self._busy else SILENT if self.connected else STARTING
            if time.monotonic() - self._heard > limit:
                self._set_failing(FAILING)

    # ------------------------------------------------------------ talking
    def _talk(self):
        sock = None
        tries = 0
        while not (self._stop.is_set()
                   and (not self._pending() or time.monotonic() > self._stop_by)):
            try:
                self._check_failing()
                if sock is None:
                    if self._quick:
                        self._quick, tries = False, 0
                    sock = self._connect()
                    if sock is None:
                        self._lost()
                        now = time.monotonic()
                        again = self._relaunch is not None and now >= self._relaunch
                        if self._active and (again or now - self._launched > PATIENCE):
                            if again:
                                self._relaunch = None
                            self.launch()
                            tries = 0
                        wait = QUICK[tries] if tries < len(QUICK) else 0.25
                        tries += 1
                        self._pause(wait if self._active else 2.0)
                        continue
                    tries = 0
                    self._wait, self._failures = 0.0, 0     # the list, at once
                self._exchange(sock)
            except Exception as exc:
                if isinstance(exc, (OSError, ValueError)):
                    log.info('lost the downloader: %s', exc)
                else:
                    log.exception('could not talk to the downloader')
                if sock is not None:
                    self._close(sock)
                    sock = None
                self._lost()
                # At once the first time; a line that keeps failing is not
                # worth a busy loop.
                self._drops += 1
                self._pause(min(0.05 * 2 ** min(self._drops - 1, 8), 2.0))
        if sock is not None:
            self._close(sock)

    def _pause(self, seconds: float):
        if self._stop.is_set():
            time.sleep(min(seconds, 0.1))       # sending what is left
        else:
            self._wake.wait(seconds)
        self._wake.clear()

    @staticmethod
    def _close(sock):
        try:
            sock.close()
        except OSError:
            pass

    def _connect(self):
        found = wire.published()
        if not found:
            return None
        sock = None
        try:
            # Short waits until it has answered: the address may be left over
            # from a downloader that is gone, and its port taken by something
            # that will never say hello.
            sock = socket.create_connection(('127.0.0.1', int(found['port'])), timeout=3)
            wire.send(sock, {'secret': found['secret']})
            reader = wire.Reader(sock)
            hello = reader.read()
            if not hello or not hello.get('ok'):
                raise ValueError('not the downloader')
        except Exception:
            if sock is not None:
                sock.close()
            return None
        if hello.get('boot') != self._boot:
            self._boot, self._after = hello.get('boot'), 0      # a new downloader
        self._keys = bool(hello.get('keys'))        # an older one does not say
        self._reader = reader
        self._relaunch = None
        if self._drops <= 1:
            # Silence is counted from here, not from before there was a line;
            # but a line that keeps dropping does not put it off for ever.
            self._heard = time.monotonic()
        self.connected = True
        return sock

    def _exchange(self, sock):
        """One turn: whatever was asked, then a snapshot while on screen."""
        if self._unsent is not None:
            item, self._unsent = self._unsent, None
        else:
            wait = 0.0 if self._stop.is_set() else self._wait if self._active else 30.0
            try:
                item = self._requests.get(timeout=wait) if wait > 0 else self._requests.get_nowait()
            except queue.Empty:
                item = None
        while item is not None:
            self._perform(sock, item)
            try:
                item = self._requests.get_nowait()
            except queue.Empty:
                item = None
        # Read before looking at the queue: a tap counted here was asked for
        # before this, so it has either been sent or is still waiting there.
        edits = self._edits
        if self._active and not self._stop.is_set() and self._requests.empty():
            self._look(sock, edits)

    def _perform(self, sock, item):
        """Send one request. Whatever happens to the line, it is neither lost
        before it was sent nor done twice after."""
        request, callback = item
        op = request.get('op')
        entry = self._outbox.get(request.get('key')) if op == 'add' else None
        self._sent = probing = False
        before = None
        self._busy = op
        try:
            if entry is not None:
                # A line left over from a downloader that has gone takes a
                # request without complaint. Find that out with one that
                # changes nothing.
                probing = True
                self._call(sock, {'op': 'ping'})
                probing = self._sent = False
                claimed = self._claim(entry)
                if not claimed:
                    self._tries = 0
                    self._forget(request)
                    if claimed is False:
                        log.warning('not sending %s again: it may have been done', op)
                        self._later(self.on_message, 'warning', UNCONFIRMED)
                    return
                before, entry['to'] = entry['to'], self._boot    # written down before it goes
                self._save_outbox()
            result = self._call(sock, request)
        except RemoteError as exc:
            log.warning('the downloader could not %s: %s', op, exc)
            self._later(self.on_message, 'error', str(exc))
            result = None
        except Exception:
            # The line went down with this on it - a download asked for, as
            # like as not. It goes first once there is a line again.
            if self._sent and not probing:
                self._tries += 1
            elif entry is not None and not probing:
                entry['to'] = before            # it never left
                self._save_outbox(revert=request['key'])
            if self._tries < 3:
                self._unsent = item
            else:
                self._tries = 0
                log.warning('giving up on %s', op)
                if op == 'add':
                    self._forget(request)
                    self._later(self.on_message, 'warning', UNCONFIRMED)
                else:
                    self._later(self.on_message, 'error',
                                'The downloader did not answer. Try that again.')
                if callback is not None:
                    self._guard(callback, None)
            raise
        finally:
            self._busy = ''
        self._tries = 0
        self._heard = time.monotonic()          # it answered, however long it took
        if entry is not None:
            self._forget(request)
        if op in TAPS:
            self._settle = list(SETTLE)
        if callback is not None:
            self._guard(callback, result)

    def _look(self, sock, edits: int):
        """Bring the copy up to date, and say when to look next."""
        try:
            self._take(self._call(sock, {'op': 'snapshot', 'after': self._after}), edits)
        except (OSError, ValueError):
            raise
        except Exception as exc:
            # It answered, badly: the line is good, so ask again.
            self._failures += 1
            if self._failures == 1:
                log.warning('could not get the list: %r', exc,
                            exc_info=not isinstance(exc, RemoteError))
            self._wait = min(BACKOFF[0] * 2 ** min(self._failures - 1, 8), BACKOFF[1])
            return
        self._failures = self._drops = 0
        self._heard = time.monotonic()
        self._set_failing('')
        self._wait = self._settle.pop(0) if self._settle else EVERY

    def _call(self, sock, request: dict):
        self._numbered += 1
        request = dict(request, id=self._numbered)
        sock.settimeout(ANSWER)
        wire.send(sock, request)
        self._sent = True
        # Waited for in slices, to notice a long silence, or the window closing.
        sock.settimeout(SLICE)
        deadline = time.monotonic() + ANSWER
        while True:
            try:
                reply = self._reader.read()
            except socket.timeout:
                self._check_failing()
                now = time.monotonic()
                # A closing window waits for what was asked, not for the list.
                if now > deadline or (self._stop.is_set() and (now > self._stop_by or (
                        request['op'] in READS and not self._pending()))):
                    raise OSError('the downloader did not answer')
                continue
            if reply is None:
                raise OSError('the downloader closed the connection')
            if not isinstance(reply, dict):
                raise ValueError('not a reply')
            if reply.get('id') == self._numbered:
                break
        if not reply.get('ok'):
            if reply.get('again'):
                self._sent = False              # turned away: nothing was done
                raise OSError('the downloader is stopping')
            raise RemoteError(reply.get('error') or 'it failed')
        return reply.get('result')

    def _take(self, snapshot: dict, asked: float = 0):
        """Hand a snapshot to the thread that draws - only the newest, however
        many arrive while it is busy, with every message none of them showed."""
        # Checked here, not while drawing: a reply that is not a list of
        # downloads must neither empty the copy nor raise on the thread that draws.
        tasks = snapshot.get('tasks') if isinstance(snapshot, dict) else None
        if not isinstance(tasks, list) or not all(
                isinstance(state, dict) and isinstance(state.get('id'), str)
                and isinstance(state.get('media') or {}, dict) for state in tasks):
            raise TypeError('not a list of downloads')
        snapshot['asked'] = asked
        messages = [entry for entry in snapshot.get('messages') or []
                    if len(entry) == 3 and entry[0] > self._after]
        if messages:
            self._after = max(entry[0] for entry in messages)
        with self._handover:
            pending, self._latest = self._latest, snapshot
            snapshot['messages'] = (pending['messages'] if pending else []) + messages
            schedule, self._drawing = not self._drawing, True
        if schedule and not self._later(self._draw):
            self._drawing = False               # or nothing is ever drawn again

    def _draw(self):
        with self._handover:
            snapshot, self._latest = self._latest, None
            self._drawing = False
        if snapshot is None:
            return
        # One asked for before the last tap cannot know of it, and would undo
        # on screen - for a second - what the tap did.
        if snapshot.get('asked', 0) >= self._edits:
            seen = set()
            for state in snapshot.get('tasks') or []:
                task = self.store.get(state.get('id', ''))
                if task is None:
                    task = self.store.add(Task(id=state['id']))
                wire.apply_state(task, state)
                seen.add(task.id)
            for task in list(self.store):
                if task.id not in seen:
                    self.store.remove(task.id)
        self.stats = snapshot.get('stats') or {}
        self.version = snapshot.get('version') or ''
        self.running = bool(snapshot.get('running'))
        self.held = bool(snapshot.get('held'))
        for _, level, text in snapshot['messages']:
            self._guard(self.on_message, level, text)
        self._guard(self.on_change)

    def _lost(self):
        if self.connected:
            self._relaunch = time.monotonic() + RELAUNCH
        if self.connected or self.running:
            self.connected = self.running = False
            self.stats = {}
            self._later(self.on_change)
