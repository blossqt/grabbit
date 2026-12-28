"""Closing the window: quitting once downloads are done, or staying in the tray.
    <Grabbit's venv python> tests\\test_closing.py"""
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
# test_blossom sets up the app, a data folder, and a stand-in engine and tray.
from test_blossom import WORK, _Engine, _Tray, app, run

from PySide6.QtCore import QObject, Signal

from grabbit import app as grabbit_app, engine as engine_module, gifs, media
from grabbit.engine import Engine
from grabbit.settings import Settings
from grabbit.tasks import KIND_MEDIA, State, Task
from grabbit.ui import main_window


class _Note(_Tray):
    def __init__(self, *args):
        super().__init__()
        self.said = []

    def notify(self, title, body='', msecs=0, **more):
        self.said.append(body)


class _Job:
    def __init__(self, paused=False, converting=False):
        self.paused, self.converting = paused, converting


class ClosingTest(unittest.TestCase):
    def setUp(self):
        for owner, name, stand_in in ((main_window, 'SuiteTray', _Note),
                                      (main_window.MainWindow, 'check_for_updates', lambda *a, **k: None),
                                      (main_window, 'IDLE_BEFORE_QUIT', 0.6)):
            self.addCleanup(setattr, owner, name, getattr(owner, name))
            setattr(owner, name, stand_in)
        quitter = mock.patch.object(main_window.QApplication, 'quit')
        self.quit = quitter.start()
        self.addCleanup(quitter.stop)
        self.settings = Settings(download_dir=str(WORK), check_for_updates=False, watch_clipboard=False)
        self.engine = _Engine(3)                # three finished ones
        self.engine._media_jobs, self.engine._clearing, self.engine._deleting = {}, [], set()
        self.shut = []
        self.engine.shutdown = lambda: self.shut.append(True)
        self.window = main_window.MainWindow(self.engine, self.settings)
        self.addCleanup(self.window.deleteLater)
        self.addCleanup(self.window.hide)
        self.addCleanup(self.window._quit_timer.stop)
        self.window.show()
        run(50)

    def add(self, state, **more):
        task = Task(state=state, save_dir=str(WORK), **more)
        self.engine.store.add(task)
        return task

    def assert_quit(self):
        self.assertEqual(self.shut, [True])
        self.quit.assert_called()

    def assert_running(self):
        self.assertEqual(self.shut, [])
        self.quit.assert_not_called()

    def test_nothing_under_way_quits_at_once(self):
        for state in (State.PAUSED, State.ERROR, State.SEEDING):
            self.add(state)
        self.window.close()
        self.assert_quit()

    def test_it_waits_and_says_so_once(self):
        one, two = self.add(State.DOWNLOADING), self.add(State.QUEUED)
        self.window.close()
        self.assertFalse(self.window.isVisible())
        self.assertEqual(self.window.tray.said, ['Grabbit is finishing 2 downloads and will then quit.'])
        one.state = State.COMPLETED
        run(900)
        two.state = State.PROCESSING            # merging
        run(1400)
        self.assert_running()
        two.state = State.ERROR
        run(1800)
        self.assert_quit()
        self.assertEqual(len(self.window.tray.said), 1)

    def cards(self):
        """Whether a card of ours is up, as the test says."""
        busy = mock.patch.object(main_window.ToastStack, 'busy', new_callable=mock.PropertyMock, return_value=True)
        self.addCleanup(busy.stop)
        return busy.start()

    def test_the_quiet_quit_waits_for_our_cards(self):
        task = self.add(State.DOWNLOADING)
        self.window.close()
        busy = self.cards()
        task.state = State.COMPLETED
        run(1800)
        self.assert_running()
        busy.return_value = False
        run(700)
        self.assert_quit()

    def test_cards_hold_it_only_so_long(self):
        with mock.patch.object(main_window, 'CARDS_MOST', 0.7):
            task = self.add(State.DOWNLOADING)
            self.window.close()
            self.cards()
            task.state = State.COMPLETED
            run(2600)
        self.assert_quit()

    def test_a_short_gap_does_not_quit(self):
        task = self.add(State.DOWNLOADING)
        self.window.close()
        run(200)
        task.state = State.PAUSED
        run(300)
        self.add(State.QUEUED)                  # added while hidden
        run(1500)
        self.assert_running()

    def test_removed_lets_it_go(self):
        task = self.add(State.DOWNLOADING)
        self.window.close()
        self.engine.store.remove(task.id)
        run(1800)
        self.assert_quit()

    def test_a_video_being_converted_holds_it(self):
        self.engine._media_jobs['x'] = _Job()
        self.window.close()
        run(1400)
        self.assert_running()
        self.engine._media_jobs['x'] = _Job(paused=True)
        run(1800)
        self.assert_quit()

    def test_opening_it_again_cancels(self):
        task = self.add(State.DOWNLOADING)
        self.window.close()
        self.window._restore_window()
        task.state = State.COMPLETED
        run(1500)
        self.assert_running()
        self.assertTrue(self.window.isVisible())
        self.window.close()
        self.assert_quit()

    def test_exit_quits_at_once(self):
        self.add(State.DOWNLOADING)
        self.window.close()
        self.window.quit_app()
        self.assert_quit()
        self.assertFalse(self.window._quit_timer.isActive())

    def test_kept_in_the_tray_when_asked(self):
        self.settings.close_to_tray = True
        self.window.close()
        run(1200)
        self.assert_running()
        self.assertEqual(self.window.tray.said, ['Grabbit is still running in the notification area.'])

    def test_started_in_the_background_it_goes_back(self):
        self.window.background = True
        self.window.close()
        run(1200)
        self.assert_running()
        self.assertFalse(self.window.isVisible())
        self.assertEqual(self.window.tray.said, [])

    def test_closing_with_settings_open_leaves_them(self):
        self.add(State.DOWNLOADING)
        self.window.open_settings()
        self.window.settings_page.proxy.setText('http://h:1')
        self.window.close()
        self.assertIsNone(self.window.settings_page)
        self.assertEqual(self.settings.proxy, 'http://h:1')

    def test_paused_for_a_game_is_still_waited_for(self):
        engine = Engine(self.settings)
        for task in list(engine.store):
            engine.store.remove(task.id)
        self.addCleanup(engine._executor.shutdown)
        engine.client, engine.running = mock.Mock(), True
        engine.shutdown = lambda: self.shut.append(True)
        task = Task(state=State.DOWNLOADING, kind='http', gid='1', save_dir=str(WORK))
        engine.store.add(task)
        self.window.engine = engine
        self.window.close()
        engine.game(True, 'pause')
        self.assertEqual((task.state, task.game_paused), (State.PAUSED, True))
        run(1500)
        self.assert_running()
        task.state, task.game_paused = State.COMPLETED, False
        run(1800)
        self.assert_quit()

    def test_a_disk_that_cannot_be_written_still_quits(self):
        for leave in (self.window.close, self.window.quit_app):
            self.shut.clear()
            self.quit.reset_mock()
            self.window._closing = False
            self.window.show()
            with mock.patch.object(Settings, 'save', side_effect=OSError(28, 'No space left')):
                leave()
            self.assert_quit()

    def test_a_save_that_fails_as_the_window_closes_is_said(self):
        self.settings.close_to_tray = True
        self.window.open_settings()
        page = self.window.settings_page
        page.proxy.setFocus()
        page.proxy.setText('http://h:9')
        with mock.patch.object(Settings, 'save', side_effect=OSError(28, 'No space left')):
            self.window.close()
        self.assertIsNone(self.window.settings_page)
        self.assertEqual(self.settings.proxy, '')
        self.assertIn('That change could not be saved: No space left', self.window.tray.said)

    def test_a_merge_holds_it_even_paused(self):
        job = self.engine._media_jobs['x'] = _Job(paused=True, converting=True)
        self.window.close()
        run(1400)
        self.assert_running()
        job.converting = False
        run(1800)
        self.assert_quit()

    def test_a_job_says_when_it_is_converting(self):
        job = media.MediaJob.__new__(media.MediaJob)
        job.cancelled, job._emit, job.task_id = False, lambda *a: None, 't'
        job._pp_hook({'status': 'started', 'postprocessor': 'Merger'})
        self.assertTrue(job.converting)
        job._pp_hook({'status': 'finished', 'postprocessor': 'Merger'})
        self.assertFalse(job.converting)
        seen = []
        task = Task(kind=KIND_MEDIA, source='http://a/x.gif', save_dir=str(WORK))
        gif = gifs.GifJob(task, self.settings, {'emit': lambda *a: None})
        with mock.patch.object(gifs, 'fetch', return_value=b''), \
                mock.patch.object(gifs, 'save_frames', side_effect=lambda *a, **k: seen.append(gif.converting) or 1 / 0):
            gif.run()
        self.assertEqual((seen, gif.converting), ([True], False))

    def test_signing_out_shuts_down_and_waits_for_nothing(self):
        class _App(QObject):
            commitDataRequest = Signal(object)

        session = _App()
        self.settings.close_to_tray = True
        self.add(State.DOWNLOADING)
        saved = []
        self.window._save_layout = lambda: saved.append(True)
        grabbit_app.watch_session(session, self.window, self.engine)
        session.commitDataRequest.emit(None)
        self.window.close()                     # as Qt does next
        self.assert_quit()
        self.assertEqual(saved, [True])

    def test_files_still_being_deleted_hold_it(self):
        engine = Engine(self.settings)
        for task in list(engine.store):
            engine.store.remove(task.id)
        self.addCleanup(engine._executor.shutdown)
        engine.client, engine.running = mock.Mock(), True
        engine.shutdown = lambda: self.shut.append(True)
        video = WORK / 'clip.mp4'
        video.write_bytes(b'x')
        task = Task(kind=KIND_MEDIA, state=State.COMPLETED, save_dir=str(WORK), file_path=str(video))
        engine.store.add(task)
        self.window.engine = engine
        with mock.patch.object(engine_module, 'send_to_recycle_bin') as binned:
            engine.remove([task.id], True)
            self.assertEqual(engine._clearing, [], 'new downloads there are not held up')
            self.window.close()
            self.assert_running()
            run(2500)
        binned.assert_called_once()
        self.assert_quit()


if __name__ == '__main__':
    unittest.main(verbosity=2)
