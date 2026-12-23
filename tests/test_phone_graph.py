"""The phone's speed graph says "2 min ago" at its left edge: a sample from before the app was put
away must not be drawn closer to "now" than it was.

    %LOCALAPPDATA%\\GrabbitBuild\\venv\\Scripts\\python.exe tests\\test_phone_graph.py
"""

import os
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'android'), str(ROOT / 'app')]
for name, value in (('KIVY_NO_ARGS', '1'), ('KIVY_NO_CONSOLELOG', '1'), ('KIVY_NO_FILELOG', '1'),
                    ('KIVY_METRICS_DENSITY', '1'), ('KCFG_GRAPHICS_WINDOW_STATE', 'hidden')):
    os.environ.setdefault(name, value)

from grabbit_mobile.ui import graph  # noqa: E402


class AfterAPause(unittest.TestCase):
    def setUp(self):
        self.now = 1000.0
        patcher = mock.patch.object(graph, '_seconds', lambda: self.now, create=True)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.history = graph.Histories()
        self.task = SimpleNamespace(id='a', down_speed=500, up_speed=50)

    def tick(self, after=1.0, speed=500):
        self.now += after
        self.task.down_speed = speed
        self.history.push(speed, 0)
        self.history.push_tasks([self.task])

    def both(self):
        return [list(self.history.of(key).down) for key in (graph.GLOBAL, 'a')]

    def test_old_speeds_move_back_by_the_time_away(self):
        for _ in range(5):
            self.tick()
        self.tick(after=60, speed=7)
        for down in self.both():
            self.assertEqual(down[-1], 7)
            self.assertEqual(down[-60:-1], [0] * 59)
            self.assertEqual(down[-65:-60], [500] * 5)

    def test_after_two_minutes_away_none_are_left(self):
        for _ in range(5):
            self.tick()
        self.tick(after=3600, speed=7)
        for down in self.both():
            self.assertEqual(down, [0] * 119 + [7])

    def test_a_late_tick_leaves_no_gap(self):
        for _ in range(3):
            self.tick()
        for late in (1.4, 2.2, 0.9):
            self.tick(after=late)
        for down in self.both():
            self.assertEqual(down[-6:], [500] * 6)


if __name__ == '__main__':
    unittest.main()
