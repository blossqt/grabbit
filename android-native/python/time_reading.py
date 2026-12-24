"""Times reading a YouTube link step by step. Needs the web and qjs; not one of the checks."""
import sys
import time

import yt_dlp

LINKS = sys.argv[1:] or ['https://www.youtube.com/watch?v=aqz-KE-bpKQ', 'https://www.youtube.com/watch?v=dQw4w9WgXcQ',
                         'https://www.youtube.com/watch?v=LXb3EKWsInQ', 'https://youtu.be/jNQXAC9IVRw']


class Steps:
    def __init__(self):
        self.last = time.monotonic()

    def debug(self, text):
        now = time.monotonic()
        print(f'    +{now - self.last:5.2f}  {text[:150]}')
        self.last = now

    info = warning = error = debug


for link in LINKS:
    for name, clients in (('as now', None), ('visionos', ['visionos'])):
        print(link, name, flush=True)
        began = time.monotonic()
        params = {'logger': Steps(), 'verbose': False, 'noplaylist': True,
                  'js_runtimes': {'quickjs': {'path': 'qjs'}}, 'cachedir': False,
                  'extractor_args': {'youtube': {'player_client': clients}} if clients else {}}
        try:
            with yt_dlp.YoutubeDL(params) as ydl:
                info = ydl.extract_info(link, download=False, process=False)
                ydl.sort_formats(info)
        except Exception as error:
            print('  FAILED', str(error)[:200])
            continue
        print(f'  {time.monotonic() - began:.2f} s, {info.get("title")}')
        formats = info.get('formats') or []
        print('  sizes', sorted({f['height'] for f in formats if f.get('height') and f.get('vcodec') != 'none'}))
        print('  ', sorted(f'{f["format_id"]}:{(f.get("vcodec") or "")[:4]}:{(f.get("acodec") or "")[:4]}:{f.get("protocol")}'
                           for f in formats if f.get('ext') != 'mhtml'), flush=True)
