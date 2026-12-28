"""Opening a video in the user's player, before or after downloading it."""

import logging
import os

from PySide6.QtCore import QObject, QRunnable, QThreadPool, Signal
from PySide6.QtWidgets import QApplication

from .. import player as player_mod
from .. import streamserver

log = logging.getLogger(__name__)


class Lookup(QObject):
    """One preview being looked up; a child of whoever asked, until it is done."""

    done = Signal(object, str)      # (stream dict or None, error)


class _Resolve(QRunnable):
    def __init__(self, url, settings, signals):
        super().__init__()
        self.url, self.settings, self.signals = url, settings, signals

    def run(self):
        try:
            from .. import media as media_mod     # yt-dlp: only once something is watched
            self.signals.done.emit(media_mod.resolve_stream(self.url, self.settings), '')
        except Exception as exc:
            self.signals.done.emit(None, str(exc))


def _say(window, title: str, text: str = '') -> None:
    """An error card from the main window's stack, for it or a window of its own."""
    while window is not None and not hasattr(window, 'toasts'):
        window = window.parentWidget()
    if window is not None:
        window.toasts.show(title, text, error=True)


def play_file(path: str, parent=None) -> bool:
    """Play a file that is already on disk."""
    if not path or not os.path.exists(path):
        return False
    ok, _ = player_mod.play(path, os.path.basename(path))
    if not ok and parent is not None:
        _say(parent, 'No video player could be started')
    return ok


def play_link(url: str, settings, parent=None, on_state=None):
    """Look up a playable stream for a link, then hand it to the player.

    on_state(busy: bool, message: str) is called so the caller can show
    progress on its own button.
    """
    if on_state:
        on_state(True, 'Opening…')

    signals = Lookup(parent)

    def finished(stream, error):
        if on_state:
            on_state(False, '')
        if not stream:
            log.warning('could not open a preview: %s', error)
            _say(parent, 'Could not open the preview', error)
            return
        server = streamserver.server()
        if stream.get('audio_url'):
            # Only split tracks on offer: joined by ffmpeg while it plays.
            local_url = server.publish_muxed(stream['url'], stream['audio_url'],
                                             stream['headers'], stream.get('filename', 'video.mkv'))
        else:
            local_url = server.publish(stream['url'], stream['headers'],
                                       stream.get('filename', 'video.mp4'))
        ok, player_name = player_mod.play(local_url, stream.get('title', ''))
        if not ok:
            streamserver.server().forget(local_url)
            _say(parent, 'No video player could open the stream', 'Install VLC or mpv.')
        else:
            log.info('previewing in %s', player_name)
            window = QApplication.activeWindow()
            if window is not None and hasattr(window, 'statusBar'):
                window.statusBar().showMessage(f'Opening preview in {player_name}…', 4000)

    signals.done.connect(finished)
    signals.done.connect(signals.deleteLater)
    QThreadPool.globalInstance().start(_Resolve(url, settings, signals))
