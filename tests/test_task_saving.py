"""The list is rewritten when something in it changed: at once for a change of state, now and then
for progress alone, and not at all for a download that sits paused. yt-dlp's reading of a page goes
once it can no longer be used.
    <Grabbit's venv python> tests\\test_task_saving.py"""
import json
import os
import shutil
import sys
import tempfile
import time
import unittest
from pathlib import Path

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))

from PySide6.QtCore import QCoreApplication  # noqa: E402

app = QCoreApplication.instance() or QCoreApplication([])

from grabbit import paths, tasks  # noqa: E402


class SavingTests(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.root, True)
        paths.set_data_dir(os.path.join(self.root, 'data'))
        from grabbit import engine
        from grabbit.settings import Settings
        self.engine = engine.Engine(Settings(download_dir=self.root))
        self.store = self.engine.store

    def saved(self):
        """Whether the next save, a few seconds later, writes."""
        self.store._last_save -= 3
        before = self.store._last_save
        self.store.save()
        return self.store._last_save != before

    def poll(self, **status):
        heard = []
        self.engine.tasks_updated.connect(heard.append)
        self.engine._apply_snapshot({'statuses': [{'gid': 'g', **status}], 'stats': {}})
        self.engine.tasks_updated.disconnect(heard.append)
        return bool(heard)

    def test_only_real_changes_are_saved(self):
        self.store.add(tasks.Task(gid='g', state=tasks.State.DOWNLOADING))
        paused = {'status': 'paused', 'totalLength': '100', 'completedLength': '40'}
        self.assertTrue(self.poll(**paused))
        self.assertTrue(self.saved(), 'a change of state: at once')
        self.assertFalse(self.poll(**paused), 'the same again is no news')
        self.assertFalse(self.saved())
        self.assertTrue(self.poll(status='active', totalLength='100', completedLength='40'))
        self.assertTrue(self.saved())
        self.assertTrue(self.poll(status='active', totalLength='100', completedLength='60'))
        self.assertFalse(self.saved(), 'progress alone waits')
        self.store._last_save -= tasks.PROGRESS_SAVE_SECONDS
        self.assertTrue(self.saved())
        self.assertFalse(self.saved())
        self.assertTrue(self.poll(status='active', totalLength='100', completedLength='60',
                                  downloadSpeed='5'), 'a speed is shown')
        self.store._last_save -= tasks.PROGRESS_SAVE_SECONDS
        self.assertFalse(self.saved(), 'but not stored')

    def test_quitting_saves_progress(self):
        task = self.store.add(tasks.Task(gid='g'))
        self.store.save(force=True)
        task.done = 7
        self.store.mark_dirty(soon=False)
        self.engine.shutdown()
        self.assertEqual(json.loads(self.store.path.read_text())['tasks'][0]['done'], 7)

    def test_info_goes_when_it_can_no_longer_be_used(self):
        def add(state, age):
            return self.store.add(tasks.Task(kind=tasks.KIND_MEDIA, state=state, media={
                'info': {'id': 'x'}, 'info_time': time.time() - age, 'quality': 'best'}))

        fresh = add(tasks.State.PAUSED, 60)
        old = add(tasks.State.PAUSED, tasks.INFO_FRESH_SECONDS + 1)
        done = add(tasks.State.COMPLETED, 60)
        self.store.save(force=True)
        self.assertIn('info', fresh.media)
        for task in (old, done):
            self.assertNotIn('info', task.media)
            self.assertEqual(task.media['quality'], 'best')
        again = tasks.TaskStore()
        again.load()
        self.assertEqual(['info' in t.media for t in again], [True, False, False])


if __name__ == '__main__':
    unittest.main()
