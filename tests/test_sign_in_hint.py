"""What Grabbit says when a site keeps a post from it: a sensitive X post seen signed out,
a refusal that needs an account, and a browser whose sign-in Grabbit cannot read.

    %LOCALAPPDATA%\\GrabbitBuild\\venv\\Scripts\\python.exe tests\\test_sign_in_hint.py
"""

import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))

from grabbit import media  # noqa: E402

HIDDEN = '[twitter] 1575199173472927762: No video could be found in this tweet'
NSFW = '[twitter] 1575199173472927762: NSFW tweet requires authentication'
LOCKED = 'Could not copy Chrome cookie database. See https://github.com/yt-dlp/yt-dlp/issues/7271 for more info'
DENIED = ("[Errno 13] Permission denied: 'C:\\\\Users\\\\h\\\\AppData\\\\Local\\\\Microsoft\\\\Edge\\\\"
          "User Data\\\\Default\\\\Network\\\\Cookies'")


def settings(browser='', cookies_file=''):
    return SimpleNamespace(cookies_browser=browser, cookies_file=cookies_file)


class SignInHint(unittest.TestCase):
    def setUp(self):
        self.hint, media.REFUSED_HINT = media.REFUSED_HINT, 'Sign in through Settings.'

    def tearDown(self):
        media.REFUSED_HINT = self.hint

    def test_hidden_x_post_signed_out(self):
        said = media.explain(HIDDEN, settings())
        self.assertIn('marked sensitive', said)
        self.assertIn('deleted', said)
        self.assertTrue(said.endswith('Sign in through Settings.'))

    def test_hidden_x_post_signed_in_points_at_x_setting(self):
        said = media.explain(HIDDEN, settings('firefox'))
        self.assertIn('Display media that may contain sensitive content', said)
        self.assertNotIn('Sign in through Settings.', said)

    def test_needs_account(self):
        said = media.explain(NSFW, settings())
        self.assertIn('refused an anonymous download', said)
        self.assertEqual(media.explain(NSFW, settings('firefox')), NSFW)

    def test_locked_browser(self):
        for message in (LOCKED, DENIED):
            said = media.explain(message, settings('edge'))
            self.assertIn('could not read your sign-in from Edge', said)
            self.assertIn('Close Edge', said)
            self.assertIn('Firefox', said)

    def test_cookie_file_wins_over_browser(self):
        with tempfile.NamedTemporaryFile(suffix='.txt', delete=False) as f:
            path = f.name
        try:
            self.assertEqual(media.explain(LOCKED, settings('edge', path)), LOCKED)
        finally:
            Path(path).unlink()

    def test_phone_has_no_hint(self):
        media.REFUSED_HINT = ''
        self.assertTrue(media.explain(HIDDEN, settings()).endswith('or the post was deleted.'))

    def test_other_errors_untouched(self):
        message = 'Unable to download webpage: timed out'
        self.assertEqual(media.explain(message, settings()), message)


if __name__ == '__main__':
    unittest.main()
