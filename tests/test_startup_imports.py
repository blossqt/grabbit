"""The first window must be usable without loading the media download stack."""

import subprocess
import sys
import unittest
from pathlib import Path


class StartupImports(unittest.TestCase):
    def test_first_window_leaves_media_for_the_background_loader(self):
        # Fresh interpreter even when other tests have already used the downloader.
        check = """
import sys
from grabbit import app
from grabbit.ui import main_window
for name in ('grabbit.media', 'yt_dlp'):
    if name in sys.modules:
        raise AssertionError(f'{name} loaded before the window was shown')
"""
        subprocess.run([sys.executable, '-B', '-c', check],
                       cwd=Path(__file__).resolve().parents[1] / 'app', check=True)

    def test_a_link_read_while_the_downloader_loads_stops_neither(self):
        # A link's thread starts just as another is part way into loading yt-dlp.
        check = """
import sys, threading, time
from grabbit import analyze
found = []
link = threading.Thread(target=lambda: found.append(analyze.matching_extractor('https://youtu.be/dQw4w9WgXcQ')))
class Midway:
    def find_spec(self, name, *_):
        if name.startswith('yt_dlp.') and link.ident is None:
            link.start()
            time.sleep(0.3)
sys.meta_path.insert(0, Midway())
from grabbit import media
link.join()
assert found == ['Youtube'], found
"""
        subprocess.run([sys.executable, '-B', '-c', check],
                       cwd=Path(__file__).resolve().parents[1] / 'app', check=True)


if __name__ == '__main__':
    unittest.main()
