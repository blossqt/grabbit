"""What a link can be saved as follows what it has, on any site: a clip with no
sound is never offered as audio (a Reddit clip, a GIF kept as a video on X,
Imgur, Giphy or Tenor), one that is really a GIF starts on GIF, a format whose
codecs were never named still counts as a video, and a sound is only audio.
    <Grabbit's venv python> tests\\test_silent_clips.py"""
import os
import shutil
import subprocess
import sys
import tempfile
import types
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))

from grabbit import choices  # noqa: E402
from grabbit.media import format_selection  # noqa: E402

X_GIF = {
    'id': '2128174726996545841', 'title': 'A GIF', 'extractor_key': 'Twitter',
    'webpage_url': 'https://x.com/someone/status/2128174726996545841',
    # As yt-dlp reads a tweet_video variant: a URL and a bitrate, nothing more.
    'formats': [{'url': 'https://video.twimg.com/tweet_video/GxAbCdEfGh.mp4',
                 'format_id': 'http-0', 'ext': 'mp4', 'protocol': 'https'}],
    'thumbnails': [{'id': 'small', 'url': 'https://pbs.twimg.com/a?name=small',
                    'width': 340, 'height': 190},
                   {'id': 'orig', 'url': 'https://pbs.twimg.com/a?name=orig',
                    'width': 498, 'height': 278}],
}

PLAIN_MP4 = {'formats': [{'url': 'https://example.com/clip.mp4', 'format_id': '0', 'ext': 'mp4'}]}

PODCAST = {'formats': [{'url': 'https://example.com/ep.mp3', 'format_id': '0', 'ext': 'mp3',
                        'vcodec': 'none', 'acodec': 'mp3', 'abr': 128}]}

SOUND_UNNAMED = {'formats': [{'url': 'https://example.com/ep.mp3', 'format_id': '0', 'ext': 'mp3'}]}

# Reddit's DASH: picture-only streams, said to have no sound, and no sound stream.
REDDIT_SILENT = {'formats': [
    {'url': f'https://v.redd.it/abc/DASH_{h}.mp4', 'format_id': f'dash-{h}', 'ext': 'mp4',
     'vcodec': 'avc1', 'acodec': 'none', 'width': h * 16 // 9, 'height': h} for h in (240, 480, 720)]}

# YouTube's: picture-only streams and a sound alone - audio is there.
SPLIT = {'formats': [
    {'url': 'https://r.example/a', 'format_id': '140', 'ext': 'm4a', 'vcodec': 'none',
     'acodec': 'mp4a.40.2', 'abr': 128, 'asr': 44100},
    {'url': 'https://r.example/v', 'format_id': '137', 'ext': 'mp4', 'vcodec': 'avc1',
     'acodec': 'none', 'width': 1920, 'height': 1080}]}

IMGUR_GIFV = {'formats': [{'url': 'https://i.imgur.com/AbCdEf.mp4', 'format_id': 'gifv',
                           'ext': 'gifv', 'width': 640, 'height': 360}]}

GIPHY = {'formats': [{'url': 'https://media.giphy.com/media/xyz/giphy.mp4', 'format_id': '0',
                      'ext': 'mp4'}], 'width': 480, 'height': 270}


def item(info, kind='video'):
    return types.SimpleNamespace(info=info, kind=kind, heights=[])


class Types(unittest.TestCase):
    def test_x_gif_is_a_gif_first_and_never_audio(self):
        source = choices.source_of(item(X_GIF))
        self.assertTrue(source.picture)
        self.assertTrue(source.animation)
        offered = [t for t, _ in choices.types(source)]
        self.assertEqual(offered[0], 'gif')
        self.assertIn('video', offered)
        self.assertNotIn('audio', offered)
        self.assertEqual(choices.first_type(source, 'video'), 'gif')
        self.assertEqual(choices.first_type(source, 'audio'), 'gif')

    def test_x_gif_size_comes_from_its_orig_frame(self):
        source = choices.source_of(item(X_GIF))
        self.assertEqual(source.sizes, [(498, 278)])
        widths = [int(w) for w, _ in choices.qualities('gif', 'gif', source, gif_width=480)]
        self.assertEqual(max(widths), 480)
        self.assertTrue(all(w <= 498 for w in widths))

    def test_plain_mp4_with_no_codecs_is_a_video(self):
        source = choices.source_of(item(PLAIN_MP4))
        self.assertTrue(source.picture)
        self.assertFalse(source.animation)
        self.assertEqual([t for t, _ in choices.types(source)], ['video', 'audio', 'gif', 'image'])
        self.assertEqual(choices.first_type(source, 'video'), 'video')

    def test_sounds_stay_audio(self):
        for info in (PODCAST, SOUND_UNNAMED):
            source = choices.source_of(item(info, kind='audio'))
            self.assertFalse(source.picture, info)
            self.assertEqual([t for t, _ in choices.types(source)], ['audio'])
            self.assertEqual(choices.first_type(source, 'video'), 'audio')


    def test_any_site_with_no_sound_offers_no_audio(self):
        source = choices.source_of(item(REDDIT_SILENT))
        self.assertTrue(source.silent)
        self.assertFalse(source.animation)
        self.assertEqual([t for t, _ in choices.types(source)], ['video', 'gif', 'image'])
        self.assertEqual(choices.first_type(source, 'audio'), 'video')
        self.assertEqual(choices.first_type(source, 'video'), 'video')

    def test_video_with_its_sound_apart_keeps_audio(self):
        source = choices.source_of(item(SPLIT))
        self.assertFalse(source.silent)
        self.assertEqual([t for t, _ in choices.types(source)], ['video', 'audio', 'gif', 'image'])

    def test_gifs_kept_as_video_elsewhere_start_on_gif(self):
        for info in (IMGUR_GIFV, GIPHY):
            source = choices.source_of(item(info))
            self.assertTrue(source.animation, info)
            self.assertTrue(source.silent, info)
            self.assertEqual([t for t, _ in choices.types(source)], ['gif', 'video', 'image'])
        self.assertEqual(choices.source_of(item(GIPHY)).sizes, [(480, 270)])

    def test_live_with_no_sound_is_video_alone(self):
        source = choices.source_of(item(REDDIT_SILENT), live=True)
        self.assertEqual([t for t, _ in choices.types(source)], ['video'])


class Download(unittest.TestCase):
    def test_every_choice_picks_the_x_gif(self):
        import yt_dlp
        for quality, container in (('gif', 'mp4'), ('best', 'mp4'), ('720', 'mkv'), ('frame', 'mp4')):
            selection = format_selection(quality, container)
            params = {'format': selection['format'], 'quiet': True, 'no_warnings': True}
            if 'format_sort' in selection:
                params['format_sort'] = selection['format_sort']
            with yt_dlp.YoutubeDL(params) as ydl:
                chosen = ydl.process_ie_result(dict(X_GIF, formats=[dict(X_GIF['formats'][0])]),
                                               download=False)
            self.assertEqual(chosen.get('format_id'), 'http-0', quality)

    def test_silent_mp4_becomes_a_gif(self):
        from grabbit.media import convert_to_gif
        from grabbit.paths import find_tool
        ffmpeg = find_tool('ffmpeg')
        if not ffmpeg:
            self.skipTest('no ffmpeg')
        folder = tempfile.mkdtemp()
        try:
            clip = os.path.join(folder, 'clip.mp4')
            subprocess.run([ffmpeg, '-v', 'error', '-f', 'lavfi', '-i',
                            'testsrc=size=498x278:rate=25:duration=2', '-an',
                            '-pix_fmt', 'yuv420p', clip], check=True)
            settings = types.SimpleNamespace(gif_fps=15, gif_width=480, gif_max_seconds=30)
            gif = convert_to_gif(clip, settings, width=480)
            with open(gif, 'rb') as f:
                self.assertEqual(f.read(6), b'GIF89a')
        finally:
            shutil.rmtree(folder, ignore_errors=True)


if __name__ == '__main__':
    unittest.main()
