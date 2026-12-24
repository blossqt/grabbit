"""Checks which way a YouTube link is read (native_youtube.py), with no web: python3 check_youtube.py"""

import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parents[1] / 'app'), str(HERE.parents[1] / 'android')]

from yt_dlp.utils import DownloadError                                 # noqa: E402

from grabbit.settings import Settings                                  # noqa: E402
from native_host import load_media                                     # noqa: E402

LINK = 'https://www.youtube.com/watch?v=dQw4w9WgXcQ'
VIDEO = {'title': 'A video', 'duration': 9, 'formats': [
    {'format_id': '137', 'ext': 'mp4', 'height': 1080, 'width': 1920, 'vcodec': 'avc1', 'acodec': 'none', 'url': 'https://a/v'},
    {'format_id': '251', 'ext': 'webm', 'vcodec': 'none', 'acodec': 'opus', 'abr': 130, 'url': 'https://a/a'}]}
STORYBOARD = {'title': 'A video', 'formats': [{'format_id': 'sb0', 'ext': 'mhtml', 'height': 90, 'vcodec': 'none'}]}

media = load_media()
assert load_media() is media
asked = []
answers = {}


def extract_info(ydl, url, download=True, **_):
    clients = ydl.params['extractor_args'].get('youtube', {}).get('player_client')
    asked.append('quick' if clients else 'full')
    answer = answers[asked[-1]]
    if isinstance(answer, Exception):
        ydl.params['logger'].error(str(answer))
        raise answer
    return dict(answer)


media.GrabbitYDL.extract_info = extract_info
settings = Settings()


def check(what, expected, url=LINK, quick=VIDEO, full=VIDEO, fails=False, using=settings):
    asked.clear()
    answers.update(quick=quick, full=full)
    result = media.probe(url, using)
    assert asked == expected, (what, asked)
    assert bool(result.error) == fails, (what, result.error)
    print('  ok  ', what, flush=True)
    return result


assert check('a video is read the quick way', ['quick']).heights == [1080]
check('a short address too', ['quick'], url='https://youtu.be/dQw4w9WgXcQ')
check('no video that way: both are asked', ['quick', 'full'], quick=STORYBOARD)
check('refused that way: both are asked', ['quick', 'full'], quick=DownloadError('Sign in to confirm your age'))
check('no network: asked once', ['quick'], quick=DownloadError('Unable to download webpage: timed out'), fails=True)
check('both refused: the full answer is told', ['quick', 'full'], quick=DownloadError('one'),
      full=DownloadError('This video is private'), fails=True)
check('another site is left alone', ['full'], url='https://vimeo.com/76979871')
cookies = Path(tempfile.mkdtemp(prefix='grabbit-youtube-')) / 'cookies.txt'
cookies.write_text('# Netscape HTTP Cookie File\n')
signed_in = SimpleNamespace(cookies_file=str(cookies), cookies_browser='', user_agent='', proxy='')
check('signed in: as yt-dlp does it', ['full'], using=signed_in)

said = []
for retries, expected in ((0, ['quick']), (1, ['full'])):
    ydl = media.make_ydl(settings, {}, said.append)
    ydl.grabbit_job = SimpleNamespace(media={'retries': retries})      # what a MediaJob has
    asked.clear()
    ydl.extract_info(LINK, download=False, process=False)
    assert asked == expected, (retries, asked)
    assert ydl.params['extractor_args'] == {}
    print('  ok  ', 'a download after a failure asks both' if retries else 'a download starts the quick way')
print('all passed')
