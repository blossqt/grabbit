"""Throwaway: the real engine code against the real YouTube."""
import logging, os, sys, time
from pathlib import Path
from types import SimpleNamespace
R = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(R / 'android-native/python'), str(R / 'app'), str(R / 'android')]
os.environ['PATH'] = '/usr/local/bin:' + os.environ['PATH']
logging.basicConfig(level=logging.INFO)
from native_host import load_media
media = load_media()
from grabbit import choices
from grabbit.settings import Settings
s = Settings()
base = media.base_params
media.base_params = lambda *a: {**base(*a), 'js_runtimes': {'quickjs': {'path': '/usr/local/bin/qjs'}}}
print('runtimes', media.base_params(s).get('js_runtimes'))
LINKS = ['dQw4w9WgXcQ', 'dQw4w9WgXcQ']
for v in LINKS:
    url = 'https://www.youtube.com/watch?v=' + v
    out = {}
    for way in ('quick', 'full'):
        began = time.monotonic()
        y = media.make_ydl(s)
        y.grabbit_job = SimpleNamespace(paused=False, was_paused=False, cancelled=False, unpausable=False, check_interrupts=lambda *a: None, _log=print, media={'retries': int(way == 'full')})
        try:
            info = y.extract_info(url, download=False, process=False)
        except Exception as e:
            print(v, way, 'FAILED', str(e)[:90]); continue
        y.sort_formats(info)
        out[way] = info
        f = [x for x in info['formats'] if x.get('ext') != 'mhtml']
        print(v, way, round(time.monotonic() - began, 1), 's', info['title'][:40], 'sizes', sorted({x['height'] for x in f if x.get('height')}),
              'sounds', sorted(x['format_id'] for x in f if x.get('vcodec') == 'none'), 'hdr', sorted({str(x.get('dynamic_range')) for x in f}))
    if 'quick' in out and 'full' in out:
        a, b = ({x['format_id'] for x in out[w]['formats']} for w in ('quick', 'full'))
        print('   only quick', sorted(a - b), 'only full', sorted(b - a))
    if 'quick' in out:
        for fid in ('137', '251', '313'):
            f = next((x for x in out['quick']['formats'] if x['format_id'] == fid), None)
            if not f: continue
            import urllib.request
            t = time.monotonic(); n = 0
            try:
                q = urllib.request.Request(f['url'], headers={'User-Agent': 'Mozilla/5.0', 'Range': 'bytes=0-20000000'})
                with urllib.request.urlopen(q, timeout=20) as r:
                    while time.monotonic() - t < 8 and (b := r.read(1 << 16)): n += len(b)
                print('   fetched', fid, n, 'of', f.get('filesize'), 'in', round(time.monotonic() - t, 2))
            except Exception as e:
                print('   fetch', fid, 'FAILED', e)

# A whole download by the engine's own job, as the app makes it.
import tempfile
from grabbit.tasks import Task, KIND_MEDIA
import subprocess
for quality in ('1080', 'audio_mp3'):
    folder = tempfile.mkdtemp()
    task = Task(kind=KIND_MEDIA, source='https://www.youtube.com/watch?v=dQw4w9WgXcQ', save_dir=folder, media={'quality': quality, 'container': 'mp4'})
    s.media_via_aria2 = False
    began = time.monotonic(); seen = []
    def emit(i, event, data):
        if event != 'progress': seen.append((round(time.monotonic() - began, 1), event, str(data)[:200]))
    job = media.MediaJob(task, s, {'emit': emit, 'aria2_add': None, 'aria2_status': None, 'aria2_control': None})
    job.start(); job.join(150)
    print(quality, *seen, sep='\n    ')
    for f in os.listdir(folder):
        print('   made', f, os.path.getsize(folder + '/' + f)); subprocess.run(['ffprobe', '-v', 'error', '-show_entries', 'stream=codec_name,height:format=duration', '-of', 'csv', folder + '/' + f])
