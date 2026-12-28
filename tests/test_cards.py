"""The cards and question boxes: what their clicks and buttons do, and a click that comes too late.
    <Grabbit's venv python> tests\\test_cards.py"""
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
# test_blossom sets up the app, a data folder, and a stand-in engine and tray.
from test_blossom import WORK, _Engine, _Tray, app, run

from PySide6.QtCore import Qt, QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from grabbit import updates
from grabbit.settings import Settings
from grabbit.ui import main_window, preview
from grabbit.ui.add_dialog import AddDialog


class _Cards(_Tray):
    in_suite = False

    def __init__(self, *args):
        super().__init__()
        self.cards, self.menu = [], []

    def notify(self, title, body='', msecs=5000, click='', button='', error=False):
        self.cards.append((title, body, click, button))

    def set_menu(self, items, tooltip=''):
        self.menu = items


class CardsTest(unittest.TestCase):
    def setUp(self):
        for owner, name, stand_in in ((main_window, 'SuiteTray', _Cards),
                                      (main_window.MainWindow, 'check_for_updates', lambda *a, **k: None)):
            self.addCleanup(setattr, owner, name, getattr(owner, name))
            setattr(owner, name, stand_in)
        self.settings = Settings(download_dir=str(WORK), check_for_updates=False)
        self.engine = _Engine(3)
        self.removed = []
        self.engine.remove = lambda ids, files: self.removed.append((ids, files))
        self.window = main_window.MainWindow(self.engine, self.settings)
        self.tray = self.window.tray
        self.addCleanup(self.window.deleteLater)
        self.addCleanup(self.window.hide)
        self.addCleanup(self.window.toasts.close_all)

    def click(self, item):
        self.tray.clicked.emit(item)
        run(30)

    def test_the_tray_has_the_cards_and_says_open_and_quit(self):
        self.assertIs(self.tray.toasts, self.window.toasts)
        words = [item.get('text') for item in self.tray.menu]
        self.assertIn('Open Grabbit', words)
        self.assertIn('Quit Grabbit', words)

    def test_a_finished_download_shows_its_folder_until_it_is_gone(self):
        self.window._on_task_finished('t1')
        title, body, click, button = self.tray.cards[-1]
        self.assertEqual((title, body, click, button), ('file 01.zip', 'Download finished', 'folder:t1', 'Show in folder'))
        with mock.patch.object(main_window, 'reveal_in_explorer', return_value=True) as shown:
            self.click(click)
            self.assertEqual(shown.call_count, 1)
            self.engine.store.remove('t1')
            self.click(click)
            self.assertEqual(shown.call_count, 1)

    def test_a_copied_links_card_downloads_only_the_latest_one(self):
        with mock.patch.object(self.window, 'open_add_dialog') as add:
            for link in ('https://example.com/first.zip', 'https://example.com/second.zip'):
                QApplication.clipboard().setText(link)
                self.window._on_clipboard()
            first, second = [card[2] for card in self.tray.cards]
            self.assertEqual([card[3] for card in self.tray.cards], ['Download', 'Download'])
            self.assertNotIn('example', first + second)
            self.click(first)
            add.assert_not_called()
            self.assertFalse(self.window.isVisible())
            self.click(second)
            self.click(second)
            add.assert_called_once_with('https://example.com/second.zip')

    def test_remove_asks_and_keeps_the_files_choice(self):
        self.window.view.selectAll()
        with mock.patch.object(main_window, 'ask', return_value=False) as asked:
            self.window.remove_selected(False)
        self.assertEqual(self.removed, [])
        self.assertEqual(asked.call_args.args[3], 'Remove')
        self.assertFalse(asked.call_args.kwargs['extra'].isChecked())

        def tick(*args, extra):
            extra.setChecked(True)
            return True

        with mock.patch.object(main_window, 'ask', side_effect=tick):
            self.window.remove_selected(False)
        self.assertEqual([files for _, files in self.removed], [True])

    def test_an_automatic_look_under_hanami_says_nothing(self):
        newer = mock.Mock(available=True, latest='9.0.0', current='1.0.0', asset=None, error='')
        newer.release.notes = ''
        self.tray.in_suite = True
        with mock.patch.object(main_window, '_choose_or_leave', return_value=0) as asked:
            self.window._on_update_checked(newer, False)        # in the tray
            self.window.show()
            self.window._on_update_checked(newer, False)
            asked.assert_not_called()
            self.assertEqual((self.tray.cards, self.window.toasts.titles()), ([], []))
            self.assertTrue(self.window.update_banner.isVisibleTo(self.window))
            self.window._on_update_checked(newer, True)         # asked for: it answers with the question
            self.assertEqual(asked.call_count, 1)

    def test_an_update_card_opens_the_question_unless_it_is_old(self):
        newer = mock.Mock(available=True, latest='9.0.0', current='1.0.0', asset=None, error='')
        newer.release.notes = ''
        with mock.patch.object(main_window, '_choose_or_leave', return_value=0) as asked:
            self.window._on_update_checked(newer, False)        # in the tray, without Hanami
            self.assertEqual([card[2:] for card in self.tray.cards], [('update:9.0.0', 'Update')])
            self.click('update:8.0.0')
            asked.assert_not_called()
            self.click('update:9.0.0')
            self.assertEqual(asked.call_count, 1)

    def test_a_look_that_was_asked_for_answers_with_a_card(self):
        self.window._on_update_checked(updates.Check('1.0.0', error='offline'), True)
        self.assertEqual(self.window.toasts.titles(), ['Updates could not be checked'])

    def test_a_preview_failure_is_a_card(self):
        with mock.patch.object(preview.player_mod, 'play', return_value=(False, '')):
            preview.play_file(__file__, self.window)
        self.assertEqual(self.window.toasts.titles(), ['No video player could be started'])

    def test_only_a_press_of_later_stops_the_update_being_asked_again(self):
        newer = mock.Mock(available=True, latest='9.0.0', current='1.0.0', asset=None, error='')
        newer.release.notes = ''
        self.window.show()
        run(50)

        def answer(how):
            def act():
                box = QApplication.activeModalWidget()
                if how == 'escape':
                    QTest.keyClick(box, Qt.Key_Escape)
                elif how == 'enter':
                    QTest.keyClick(box.buttons[0], Qt.Key_Return)
                elif how == 'close':
                    box.close()
                else:
                    box.buttons[0].click()
            QTimer.singleShot(100, act)
            self.window._ask_to_update(newer, True)

        for how, declined in (('escape', set()), ('close', set()), ('enter', {'9.0.0'}), ('later', {'9.0.0'})):
            self.window._update_declined.clear()
            with mock.patch.object(self.window, 'install_update') as install:
                answer(how)
            install.assert_not_called()
            self.assertEqual(self.window._update_declined, declined, how)

    def test_the_add_window_leaves_cards_clickable_and_opens_once(self):
        self.window.show()
        run(50)
        seen = []

        def while_up():
            first = QApplication.activeModalWidget()
            seen.append(first.windowModality())
            self.window.open_add_dialog()                   # asked again: nothing more
            self.window.open_add_dialog('https://example.com/later.zip')
            seen.append(len(self.window.findChildren(AddDialog)))
            seen.append(len(self.window._waiting_adds))
            QTimer.singleShot(200, second)
            first.reject()

        def second():
            box = QApplication.activeModalWidget()
            seen.append(box.input.toPlainText())
            box.reject()

        with mock.patch.object(AddDialog, '_analyze_new_links'):
            QTimer.singleShot(100, while_up)
            self.window.open_add_dialog('https://example.com/a.zip')
            run(600)
        self.assertEqual(seen, [Qt.WindowModal, 1, 1, 'https://example.com/later.zip'])
        self.assertIsNone(self.window._asking)

    def test_a_torrent_window_waits_its_turn(self):
        self.window._asking = object()
        self.window._pending_magnets = ['t0']
        with mock.patch.object(main_window, 'TorrentFilesDialog') as dialog:
            self.window._drain_magnets()
        dialog.assert_not_called()
        self.assertEqual(self.window._pending_magnets, ['t0'])
        self.window._asking = None
        self.window._pending_magnets = []

    def test_hanami_gone_is_said_on_a_card(self):
        self.window.bar.hanami_missing.emit()
        self.assertIn('Could not open Hanami', self.window.toasts.titles())


if __name__ == '__main__':
    unittest.main()
