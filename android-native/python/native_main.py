"""The native app's downloader, a program of its own (PROTOCOL.md).

Started by the Kotlin service as `libpythonbin.so native_main.py`, with the
GRABBIT_* folders in the environment. It sets up what python-for-android used
to - paths, tools, certificates, gallery-dl - then runs NativeHost until the
app goes away or there is nothing left to do.
"""

import fcntl
import json
import logging
import os
import signal
import sys
import threading
import time

APP = os.path.dirname(os.path.abspath(__file__))

# How long to wait for an earlier downloader to finish saving, and then for it
# to end once told to.
PATIENCE = 6.0
# How long the first "net" line is waited for before going on without it.
NET_WAIT = 2.0
# How long aria2 is given to write its control files before this process ends.
ARIA2_WAIT = 5.0

log = logging.getLogger('native')


def claim_pipes() -> tuple:
    """Keep the protocol's pipes to ourselves.

    A stray print - ours, a library's, or a program we start - must not land
    among the lines the app reads, and a program that reads its input (FFmpeg
    does) must not eat the app's. So the protocol moves to private copies, and
    the usual numbers are given stderr and nothing.
    """
    incoming, outgoing = os.dup(0), os.dup(1)      # not inherited by children
    nothing = os.open(os.devnull, os.O_RDONLY)
    os.dup2(nothing, 0)
    os.close(nothing)
    os.dup2(2, 1)
    sys.stdout = sys.stderr
    return incoming, outgoing


def set_environment() -> None:
    """The names the shared phone code looks for (grabbit_mobile/paths.py)."""
    env = os.environ
    env['ANDROID_PRIVATE'] = env['GRABBIT_FILES']
    # Where downloads go when the shared Download folder cannot be written.
    env['ANDROID_APP_PATH'] = env.get('GRABBIT_EXTERNAL') or env['GRABBIT_FILES']
    if env.get('GRABBIT_CACHE'):
        env['XDG_CACHE_HOME'] = env['GRABBIT_CACHE']
    for folder in (os.path.join(APP, 'packages'), APP):
        if folder not in sys.path:
            sys.path.insert(0, folder)


def adopt_gallery_dl() -> bool:
    """bootstrap.adopt_gallery_dl for this layout: the same separate program,
    run with this Python. PYTHONHOME is already the one it needs."""
    folder = os.path.join(APP, 'gallery-dl')
    if not sys.executable or not os.path.isdir(os.path.join(folder, 'gallery_dl')):
        return False
    environment = dict(os.environ)
    environment['PYTHONPATH'] = os.pathsep.join([folder, os.path.join(APP, 'packages')])
    environment['PYTHONWARNINGS'] = 'ignore:Unable to find acceptable character detection'
    from grabbit import gallerydl
    gallerydl.COMMAND = [sys.executable, '-m', 'gallery_dl']
    gallerydl.ENVIRONMENT = environment
    return True


def unpack_tools() -> None:
    from grabbit_mobile import bootstrap
    # The app says where its lib*.so files are; no need to work it out.
    lib = os.environ.get('GRABBIT_LIB')
    if lib:
        bootstrap.native_library_dir = lambda: lib
    bootstrap.adopt_gallery_dl = adopt_gallery_dl
    try:
        bootstrap.unpack_tools()
    except Exception:
        log.exception('could not set up the tools')


def _is_downloader(pid: int) -> bool:
    try:
        with open(f'/proc/{pid}/cmdline', 'rb') as handle:
            arguments = handle.read().split(b'\0')
    except OSError:
        return False
    return any(a.endswith((b'native_main.py', b'native_main.pyc')) for a in arguments)


def _locked(handle, within: float) -> bool:
    deadline = time.monotonic() + within
    while True:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return True
        except BlockingIOError:
            if time.monotonic() >= deadline:
                return False
            time.sleep(0.1)


def only_one(path):
    """The lock that one downloader at a time holds, until its process ends.

    Two would write tasks.json over each other. An earlier one, left by an app
    that was killed, is given a while to finish saving, then told to end - by
    its pid, once that is seen to be a downloader still. Returns the open file,
    which must be kept; None if the lock cannot be had.
    """
    handle = open(path, 'a+')
    if not _locked(handle, PATIENCE):
        for number in (signal.SIGTERM, signal.SIGKILL):
            handle.seek(0)
            text = handle.read().strip()
            pid = int(text) if text.isdigit() else 0
            if pid > 1 and pid != os.getpid() and _is_downloader(pid):
                log.warning('ending an earlier downloader (pid %s)', pid)
                try:
                    os.kill(pid, number)
                except OSError:
                    pass
            if _locked(handle, PATIENCE):
                break
        else:
            handle.close()
            return None
    handle.seek(0)
    handle.truncate()
    handle.write(str(os.getpid()))
    handle.flush()
    return handle


def listen(incoming: int, bridge, gone) -> None:
    """The app's lines, until there are no more: then the app is gone."""
    try:
        with os.fdopen(incoming, 'rb') as lines:
            for line in lines:
                try:
                    message = json.loads(line)
                    if 'net' in message:
                        bridge.net(message['net'])
                    if 'foreground' in message:
                        bridge.foreground(message['foreground'])
                except (ValueError, TypeError, AttributeError):
                    log.warning('not a line of ours: %r', line[:200])
    except OSError as exc:
        log.info('the app went away: %s', exc)
    gone()


def warm_up() -> None:
    """Load yt-dlp and its sites' patterns now, so the first link is not slow."""
    try:
        from native_host import load_media
        load_media()
        from grabbit import analyze
        analyze.matching_extractor('https://example.invalid/')
    except Exception:
        log.exception('could not load yt-dlp ahead of time')


def run(incoming: int, outgoing: int) -> int:
    set_environment()
    leaving = threading.Event()
    hosts = []

    def leave(*_):
        leaving.set()
        for host in hosts:
            host.wake.set()

    signal.signal(signal.SIGTERM, leave)
    signal.signal(signal.SIGINT, leave)

    from grabbit_mobile import host as host_mod
    from grabbit_mobile import paths

    lock = only_one(paths.data_dir() / 'native.lock')
    if lock is None:
        log.error('another downloader is still running')
        return 1

    from grabbit.settings import Settings
    from native_host import Bridge, NativeHost

    if os.environ.get('GRABBIT_IDLE'):          # the check shortens the minute
        host_mod.IDLE = float(os.environ['GRABBIT_IDLE'])

    bridge = Bridge(outgoing)

    def gone():
        bridge.net_known.set()
        leave()

    threading.Thread(target=listen, args=(incoming, bridge, gone), name='grabbit-app',
                     daemon=True).start()
    unpack_tools()
    bridge.net_known.wait(NET_WAIT)

    relay = None
    try:
        import relay
        relay.install()                 # aria2 and yt-dlp fetch in pieces (relay.py)
    except Exception:
        log.exception('the relay did not start: downloads go straight')

    host = None
    try:
        if not leaving.is_set():
            host = NativeHost(Settings.load(), bridge)
            hosts.append(host)
            # Publish a running warm-up before the service accepts links.
            host.warmup = threading.Thread(target=warm_up, name='grabbit-warm', daemon=True)
            host.warmup.start()
            host.start()
            if not leaving.is_set():
                host.run()
    finally:
        if host is not None:
            host.stop()
        bridge.close()
        if host is not None and host.aria2 is not None:
            try:
                host.aria2.wait(ARIA2_WAIT)
            except Exception:
                log.info('aria2 is still saving; it ends with this process')
        if relay is not None:
            relay.stop()
    return 0


def main():
    incoming, outgoing = claim_pipes()
    logging.basicConfig(level=logging.INFO, format='%(name)s: %(message)s', stream=sys.stderr)
    logging.raiseExceptions = False             # the app may stop reading stderr too
    code = 1
    try:
        code = run(incoming, outgoing)
    except Exception:
        log.exception('the downloader failed')
    finally:
        # Not a normal exit: that waits for yt-dlp's download threads, which
        # have nothing left to save.
        try:
            sys.stderr.flush()
        except OSError:
            pass
        os._exit(code)


if __name__ == '__main__':
    main()
