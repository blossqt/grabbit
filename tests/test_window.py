"""The main window's frame: the suite's bar, the row over the list, the details, the status bar and
what older versions saved.
    <Grabbit's venv python> tests\\test_window.py"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
# test_blossom sets up the app, a data folder, and a stand-in engine and tray.
from test_blossom import WORK, _Engine, _Tray, app, run

from PySide6.QtCore import QByteArray, QItemSelectionModel, Qt
from PySide6.QtGui import QAction
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QLineEdit, QMainWindow, QSplitter, QToolBar, QWidget

from grabbit.settings import Settings
from grabbit.tasks import State, Task
from grabbit.ui import main_window, suitesettings, theme


def encode(data: QByteArray) -> str:
    return bytes(data.toBase64()).decode('ascii')


class WindowTest(unittest.TestCase):
    def setUp(self):
        for owner, name, stand_in in ((main_window, 'SuiteTray', _Tray),
                                      (main_window.MainWindow, 'check_for_updates', lambda *a, **k: None)):
            self.addCleanup(setattr, owner, name, getattr(owner, name))
            setattr(owner, name, stand_in)
        theme.apply_theme(app, 'dark')

    def make(self, count=3, **settings):
        self.settings = Settings(download_dir=str(WORK), check_for_updates=False, watch_clipboard=False,
                                 **settings)
        self.engine = _Engine(count)
        window = main_window.MainWindow(self.engine, self.settings)
        window.tray.stop = lambda: None
        self.addCleanup(window.deleteLater)
        self.addCleanup(window.hide)
        window.resize(1180, 720)
        window.show()
        window.activateWindow()
        run(100)
        return window

    def choose(self, window, row=0):
        window.view.selectionModel().select(window.view.model().index(row, 0),
                                            QItemSelectionModel.ClearAndSelect | QItemSelectionModel.Rows)
        run(30)

    def test_there_is_no_menu_bar_or_toolbar_and_every_key_is_the_windows(self):
        window = self.make()
        self.assertIsNone(window.menuWidget())
        self.assertEqual(window.findChildren(QToolBar), [])
        keys = {a.shortcut().toString() for a in window.actions()}
        self.assertLessEqual({'Ctrl+N', 'Ctrl+O', 'Del', 'Shift+Del', 'Ctrl+A', 'Ctrl+G', 'Ctrl+,', 'Ctrl+Q',
                              'Ctrl+F', 'Esc'}, keys)
        self.assertIn(('Ctrl+F', 'Search downloads'), window._shortcuts[0][1])

    def test_ctrl_f_goes_to_the_search(self):
        window = self.make()
        self.assertIsNot(app.focusWidget(), window.search)
        QTest.keyClick(window, Qt.Key_F, Qt.ControlModifier)
        run(20)
        self.assertIs(app.focusWidget(), window.search)
        self.assertEqual(window.search.placeholderText(), 'Search downloads')

    def test_the_menus(self):
        window = self.make()
        self.assertEqual([a.text() for a in window.add_menu.actions()], ['Add a link', 'Add a torrent file'])
        self.assertEqual([a.text().split('\t')[0] for a in window.more_menu.actions() if not a.isSeparator()],
                         ['Speed graph', 'Choose them all', 'Check for updates…', 'Open data folder',
                          'Keyboard shortcuts', 'About Grabbit', 'Quit Grabbit'])
        self.assertTrue(window.action_graph.isCheckable())

    def test_the_buttons_over_the_list_follow_what_is_chosen(self):
        window = self.make()
        buttons = window.tool_buttons
        self.assertEqual([b.isEnabled() for b in buttons.values()], [False] * 4)
        self.engine.store.get('t0').state = State.PAUSED
        self.choose(window, window.view.model().rowCount() - 1)      # newest first: t0 is last
        self.assertEqual({mark: b.isEnabled() for mark, b in buttons.items()},
                         {'play': True, 'pause': False, 'trash': True, 'folder': True})

    def test_the_filters_name_is_over_the_list(self):
        window = self.make()
        self.assertEqual(window.filter_label.text(), 'All')
        rows = {window.sidebar.item(n).text(): n for n in range(window.sidebar.count())}
        for row, name in (('Paused', 'Paused'), ('Videos', 'Paused · Videos'), ('All', 'Videos'),
                          ('Everything', 'Everything')):
            window.sidebar.setCurrentRow(rows[row])
            self.assertEqual(window.filter_label.text(), name)

    def test_long_download_details_fit_and_can_be_copied_during_refresh(self):
        window = self.make(1)
        window.resize(920, 690)
        task = self.engine.store.get('t0')
        task.name = '<b>report</b>.txt'
        task.source = 'https://example.com/' + 'a' * 600
        task.save_dir = 'C:/' + 'Long directory/' * 14
        self.choose(window)
        fields = window.details._fields
        self.assertEqual(window.width(), 920)
        self.assertEqual(window.sidebar.verticalScrollBar().maximum(), 0)
        for key, text in [('Name', task.name), ('Source', task.source), ('Save path', task.save_dir)]:
            field = fields[key]
            self.assertTrue(field.isReadOnly())
            self.assertEqual(field.text(), text)
            self.assertEqual(field.cursorPosition(), 0)
            field.selectAll()
            window.details.refresh(force=True)
            self.assertEqual(field.selectedText(), text)

    def test_the_details_show_only_with_something_chosen_and_keep_their_height(self):
        window = self.make()
        self.assertFalse(window.details.isVisible())
        self.choose(window)
        self.assertTrue(window.details.isVisible())
        total = sum(window.vertical_splitter.sizes())
        window.vertical_splitter.setSizes([total - 260, 0, 260])
        window._details_dragged()
        height = window.details.height()
        window.view.clearSelection()
        run(30)
        self.assertFalse(window.details.isVisible())
        self.choose(window, 1)
        self.assertEqual(window.details.height(), height)

    def test_the_height_is_remembered_across_runs_even_if_nothing_was_chosen(self):
        first = self.make()
        self.choose(first)
        total = sum(first.vertical_splitter.sizes())
        first.vertical_splitter.setSizes([total - 250, 0, 250])
        first._details_dragged()
        first.view.clearSelection()
        run(30)
        first._save_layout()
        saved = self.settings.details_splitter_state
        self.assertEqual(main_window._saved_details(QByteArray.fromBase64(saved.encode())), 250)
        second = self.make(details_splitter_state=saved)
        second._save_layout()                       # quit without choosing anything
        self.assertEqual(main_window._saved_details(
            QByteArray.fromBase64(self.settings.details_splitter_state.encode())), 250)
        self.choose(second)
        self.assertEqual(second.details.height(), 250)

    def test_an_older_versions_layout_loads_and_ours_does_not_hide_its_toolbar(self):
        def old_window():
            old = QMainWindow()
            bar = QToolBar('Main', old)
            old.addToolBar(bar)
            old.menuBar().addMenu('File')
            split = QSplitter(Qt.Vertical)
            for _ in range(3):
                split.addWidget(QWidget())
            split.widget(1).hide()
            old.setCentralWidget(split)
            old.resize(1180, 720)
            old.show()
            run(30)
            self.addCleanup(old.deleteLater)
            self.addCleanup(old.hide)
            return old, bar, split

        old, _, split = old_window()
        total = sum(split.sizes())
        split.setSizes([total - 230, 0, 230])
        window = self.make(window_state=encode(old.saveState()), window_geometry=encode(old.saveGeometry()),
                           details_splitter_state=encode(split.saveState()), header_state='nonsense',
                           splitter_state='nonsense')
        self.choose(window)
        self.assertEqual(window.details.height(), 230)
        window._save_layout()
        again, bar, split = old_window()
        again.restoreState(QByteArray.fromBase64(self.settings.window_state.encode()))
        self.assertTrue(split.restoreState(QByteArray.fromBase64(self.settings.details_splitter_state.encode())))
        run(30)
        self.assertFalse(bar.isHidden())
        self.assertGreater(split.sizes()[2], 150)

    def test_the_status_bar(self):
        window = self.make(count=1)
        self.assertEqual(window.count_label.text().strip(), '1 download, 0 active')
        self.assertFalse(window.engine_label.isVisible())
        self.engine.store.add(Task(id='b', kind='http', name='b', state=State.DOWNLOADING, save_dir=str(WORK)))
        self.engine.running = False
        window._refresh_status()
        self.assertEqual(window.count_label.text().strip(), '2 downloads, 1 active')
        self.assertTrue(window.engine_label.isVisible())
        said = []
        window.count_label.setText = said.append
        window._refresh_status()
        self.assertEqual(said, [], 'unchanged words are not set again')

    def test_the_tick_looks_for_a_new_day_only_while_the_window_is_seen(self):
        window = self.make()
        asked = []
        window.view.new_day = lambda: asked.append(True)
        window._tick()
        window.hide()
        window._tick()
        self.assertEqual(asked, [True])
        self.assertFalse(window.view.alternatingRowColors())

    def test_settings_turns_the_bar_without_a_jump(self):
        window = self.make()
        top, at = window.top.height(), window.body.y()
        window.bar.settings_button.click()
        run(50)
        self.assertEqual((window.top.height(), window.body.y()), (top, at))
        self.assertFalse(window.action_find.isEnabled())
        QTest.keyClick(app.focusWidget(), Qt.Key_Escape)
        run(50)
        self.assertIsNone(window.settings_page)
        self.assertFalse(window.action_back.isEnabled())

    def test_it_never_asks_to_grow_to_its_words(self):
        window = self.make()
        self.choose(window)
        self.assertFalse(window.hasHeightForWidth())
        self.assertFalse(window.layout().hasHeightForWidth())

    def test_letters_are_centred_on_what_is_beside_them(self):
        window = self.make(count=9)
        for size in ((1180, 720), (100, 100)):
            window.resize(*size)
            run(100)
            for chosen in (False, True):
                self.choose(window) if chosen else window.view.clearSelection()
                run(50)
                self.assertEqual(suitesettings.misaligned(window), [], (size, chosen))


if __name__ == '__main__':
    unittest.main(verbosity=2)
