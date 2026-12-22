"""The phone's downloader holds a paused video where it is, as the desktop does: paused by hand or
for Wi-Fi it goes on to the same bytes, and leaves its slot to the next meanwhile.
    <Grabbit's venv python> tests\\test_phone_pause.py"""
import os
import sys
import threading
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'android'), str(ROOT / 'tests')]

import test_media_pause as desktop  # noqa: E402 - its server, and grabbit on the path

from grabbit import media, paths  # noqa: E402
from grabbit.settings import Settings  # noqa: E402
from grabbit.tasks import State  # noqa: E402
from grabbit_mobile.engine import MobileEngine  # noqa: E402

wait, SIZE = desktop.wait, desktop.SIZE


class PhoneTests(desktop.DownloadBase):
    def phone(self):
        paths.set_data_dir(os.path.join(self.root, 'phone'))
        e = MobileEngine(Settings(download_dir=os.path.join(self.root, 'phone-saves'), embed_metadata=False,
                                  embed_thumbnail=False, download_subtitles=False, site_subfolders=False,
                                  max_media_jobs=1))
        e.download_dir = lambda: e.settings.download_dir
        e.at_once = lambda: 1
        self.addCleanup(e.shutdown)
        return e

    def add(self, e):
        probe = media.probe(desktop.url_of(self.base, 'plain'), e.settings)
        e.add_media(probe.items[0], probe, {'quality': 'best', 'container': 'mp4'})
        return list(e.store)[-1]

    def test_paused_and_held_for_wifi_it_goes_on_to_the_same_bytes(self):
        sha = self.reference('plain')
        self.server.delay = 0.03
        e = self.phone()
        task = self.add(e)
        self.assertTrue(wait(lambda: task.done > 3 * SIZE))
        e.pause([task.id])
        second = self.add(e)
        self.assertNotEqual(second.state, State.QUEUED, 'the paused one takes no slot')
        e.resume([task.id])
        self.assertEqual(task.state, State.QUEUED, 'waits its turn')
        e.pause([second.id])
        self.assertTrue(wait(lambda: task.state == State.DOWNLOADING and task.done > 9 * SIZE))
        e.hold(True)
        self.assertEqual(task.state, State.QUEUED)
        wait(lambda: False, 1.0)
        self.assertEqual(task.state, State.QUEUED)
        self.server.delay = 0
        e.hold(False)
        self.assertTrue(wait(lambda: task.state in (State.COMPLETED, State.ERROR)), task.state)
        self.assertEqual(desktop.digest(task.file_path), sha, task.error)


if __name__ == '__main__':
    unittest.main(defaultTest='PhoneTests')
