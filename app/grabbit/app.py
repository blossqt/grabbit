"""Application entry point."""

import logging
import os
import sys
import threading
import time
from logging.handlers import RotatingFileHandler

from PySide6.QtCore import QTimer
from PySide6.QtNetwork import QLocalServer, QLocalSocket
from PySide6.QtWidgets import QApplication, QMessageBox

from . import APP_NAME, APP_VERSION, suitelog
from .engine import Engine
from .paths import data_dir, logs_dir
from .settings import Settings
from .util import hide_child_consoles

log = logging.getLogger('grabbit')
SERVER_NAME = f'{APP_NAME}-instance-{os.environ.get("USERNAME", "user")}'


def setup_logging():
    handler = RotatingFileHandler(logs_dir() / 'grabbit.log', maxBytes=1_000_000,
                                  backupCount=2, encoding='utf-8')
    handler.setFormatter(logging.Formatter('%(asctime)s %(levelname)-7s %(name)s: %(message)s'))
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    root.addHandler(handler)
    if sys.stderr and sys.stderr.isatty():
        console = logging.StreamHandler()
        console.setFormatter(logging.Formatter('%(levelname)-7s %(name)s: %(message)s'))
        root.addHandler(console)


def server_pid(socket: QLocalSocket) -> int:
    """The process at the other end of a connected local socket (a named pipe on Windows), or 0."""
    if sys.platform != 'win32':
        return 0
    import ctypes
    pid = ctypes.c_ulong(0)
    handle = ctypes.c_void_p(int(socket.socketDescriptor()))
    if ctypes.windll.kernel32.GetNamedPipeServerProcessId(handle, ctypes.byref(pid)):
        return pid.value
    return 0


def let_forward(pid: int) -> None:
    """Pass this process's right to bring a window to the front on to pid. A browser starting
    Grabbit for a magnet link gives that right to the Grabbit it starts, not to the one already
    running, which then could not come forward: its window and add box stayed behind the
    browser, only flashing on the taskbar."""
    if sys.platform == 'win32':
        import ctypes
        ASFW_ANY = -1
        ctypes.windll.user32.AllowSetForegroundWindow(ctypes.c_long(pid or ASFW_ANY))


def send_to_running_instance(arguments) -> bool:
    """True when another Grabbit took over these arguments."""
    socket = QLocalSocket()
    socket.connectToServer(SERVER_NAME)
    if not socket.waitForConnected(300):
        return False
    let_forward(server_pid(socket))
    payload = '\n'.join(arguments).encode('utf-8')
    socket.write(payload if payload else b'\n')
    socket.flush()
    socket.waitForBytesWritten(1000)
    socket.disconnectFromServer()
    return True


class SingleInstanceServer(QLocalServer):
    def __init__(self, window):
        super().__init__()
        self.window = window
        QLocalServer.removeServer(SERVER_NAME)
        self.listen(SERVER_NAME)
        self.newConnection.connect(self._on_connection)

    def _on_connection(self):
        """A second start of Grabbit, handing over its links: read as they come, and taken once it
        has hung up - all of them, however many pieces they come in. Waited for here, one that took
        its time froze the window for up to half a second."""
        while self.hasPendingConnections():
            socket = self.nextPendingConnection()
            parts = [bytes(socket.readAll())]          # what came before it was taken
            socket.readyRead.connect(lambda s=socket, p=parts: p.append(bytes(s.readAll())))
            # Hung up: what it said is still there to read (by disconnected, it has gone).
            socket.readChannelFinished.connect(lambda s=socket, p=parts: self._handed_over(s, p))
            socket.disconnected.connect(lambda s=socket, p=parts: self._handed_over(s, p))
            socket.disconnected.connect(socket.deleteLater)
            QTimer.singleShot(HANDING_OVER_MOST, socket, socket.abort)     # one that never hangs up

    def _handed_over(self, socket, parts):
        if socket.property('handed'):
            return
        socket.setProperty('handed', True)
        parts.append(bytes(socket.readAll()))
        data = b''.join(parts).decode('utf-8', 'replace')
        self.window.handle_links([line.strip() for line in data.splitlines() if line.strip()])


HANDING_OVER_MOST = 5000    # ms a second start gets to hand its links over


# Switches the updater passes (selfupdate.py), each followed by a value. Their
# values are not links, so they are taken out before anything else sees them.
VALUED_SWITCHES = ('--self-test', '--updated', '--update-marker', '--update-failed')


def split_arguments(argv):
    """(switches, links): {'--updated': '1.3.0', '--install-update': True}, [urls]."""
    switches, links = {}, []
    remaining = iter(argv[1:])
    for argument in remaining:
        if argument in VALUED_SWITCHES:
            switches[argument] = next(remaining, '')
        elif argument.startswith('-'):
            switches[argument] = True
        else:
            links.append(argument)
    return switches, links


def self_test(answer: str) -> int:
    """Start far enough to load everything, say which version this is, and stop.

    The updater runs a new version this way before it lets it replace the old
    one: Qt and its Windows plugin, the engine and the window's modules all
    have to import, which is where a broken build fails. No window is shown,
    and nothing is read or written but the answer.
    """
    try:
        app = QApplication([sys.argv[0]])
        from .engine import Engine                    # noqa: F401
        from .ui.main_window import MainWindow        # noqa: F401
        from . import media                           # noqa: F401 - yt-dlp, loaded late
        app.quit()
        with open(answer, 'w', encoding='utf-8') as handle:
            handle.write(APP_VERSION)
        return 0
    except Exception:
        return 1


def main(argv=None) -> int:
    argv = list(sys.argv if argv is None else argv)
    switches, arguments = split_arguments(argv)
    if '--self-test' in switches:
        return self_test(switches['--self-test'])

    hide_child_consoles()
    # Prints, uncaught tracebacks and a native crash's stack: logging has none of them.
    suitelog.start(APP_NAME, data_dir())
    setup_logging()
    log.info('%s %s starting', APP_NAME, APP_VERSION)

    QApplication.setApplicationName(APP_NAME)
    QApplication.setApplicationVersion(APP_VERSION)
    QApplication.setOrganizationName(APP_NAME)
    app = QApplication(argv)
    app.setQuitOnLastWindowClosed(False)

    if send_to_running_instance(arguments):
        log.info('handed over to the running instance')
        # Started by the updater while a copy of the new version was already
        # open (someone clicked the shortcut mid-swap): that copy running is
        # the proof the updater waits for.
        if switches.get('--update-marker'):
            from .selfupdate import record_started
            record_started(switches['--update-marker'])
        return 0

    settings = Settings.load()

    from .ui import theme
    theme.install(app)
    theme.apply_theme(app, settings.theme)

    engine = Engine(settings)
    # A full-screen game in front: downloads slow down or pause meanwhile, as chosen in Hanami.
    theme.on_game(lambda quiet: engine.game(quiet, theme.game_downloads()))
    from .ui.main_window import MainWindow
    window = MainWindow(engine, settings)

    if not engine.start():
        QMessageBox.critical(None, APP_NAME,
                             'The aria2 download engine could not be started.\n\n'
                             'Check that tools\\aria2c.exe sits next to Grabbit.exe.')
        return 1

    window.model.reload()
    # Started by Hanami (with it, or after an update): in the tray, and back there when closed.
    window.background = '--startup' in switches
    if not window.background:
        window.show()
    server = SingleInstanceServer(window)
    app.aboutToQuit.connect(server.close)
    # Progress is otherwise saved only now and then (tasks.py), and signing out of
    # Windows need not close the window first.
    app.aboutToQuit.connect(lambda: engine.store.save(force=True))
    app.aboutToQuit.connect(engine.release_jobs)
    watch_session(app, window, engine)
    window.after_start(updated=switches.get('--updated') or '',
                       update_marker=switches.get('--update-marker') or '',
                       update_failed=switches.get('--update-failed') or '',
                       install_update='--install-update' in switches)

    def follow_system_theme():
        if settings.theme == 'system':
            theme.apply_theme(app, 'system')
            from .ui import icons
            icons.clear_cache()

    app.styleHints().colorSchemeChanged.connect(lambda _: follow_system_theme())
    # The suite's look changing in Hanami: the style sheet for the whole app is made again.
    theme.on_restyle(lambda: app.setStyleSheet(theme.stylesheet()))

    if arguments:
        QTimer.singleShot(400, lambda: window.handle_links(arguments))
    threading.Thread(target=load_ytdlp, name='grabbit-load-ytdlp', daemon=True).start()

    return theme.leave(app.exec())


def watch_session(app, window, engine):
    """Signing out of Windows: heard of before the windows are closed."""
    app.commitDataRequest.connect(lambda _: (window.session_ending(), engine.store.save(force=True)))


def load_ytdlp():
    """Load yt-dlp now that the window is up, so reading a link does not wait for it.

    It is the largest thing Grabbit loads - most of a second, several straight
    after Windows starts - and nothing needs it until a link is read or a
    video is fetched, so the window opens without it and it comes in here.
    Its sites are matched once too, which compiles every address pattern.
    """
    started = time.monotonic()
    try:
        from . import analyze, media                  # noqa: F401 - loading is the point
        analyze.matching_extractor('https://grabbit.invalid/')
    except Exception:
        return        # the first link loads it instead, and reports what is wrong
    log.info('yt-dlp loaded in %.2fs', time.monotonic() - started)


if __name__ == '__main__':
    sys.exit(main())
