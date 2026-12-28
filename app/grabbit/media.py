"""yt-dlp integration: inspecting links, and downloading media through aria2.

A media download is driven by yt-dlp (it picks formats, merges video+audio,
converts audio, embeds thumbnails), but the actual bytes of plain http(s)
streams are fetched by the same aria2 process that handles torrents and file
downloads, through Aria2BridgeFD. Fragmented streams (HLS/DASH) stay with
yt-dlp's own downloader, which knows how to reassemble them.
"""

import contextlib
import copy
import gc
import glob
import itertools
import logging
import os
import re
import shutil
import subprocess
import tempfile
import threading
import time

from yt_dlp import YoutubeDL
from yt_dlp.downloader import get_suitable_downloader
from yt_dlp.downloader.common import FileDownloader
from yt_dlp.downloader.external import ExternalFD
from yt_dlp.downloader.fragment import FragmentFD
from yt_dlp.downloader.hls import HlsFD
from yt_dlp.downloader.http import HttpFD
from yt_dlp.postprocessor.common import PostProcessor
from yt_dlp.postprocessor.embedthumbnail import EmbedThumbnailPP
from yt_dlp.networking import Request
from yt_dlp.postprocessor.ffmpeg import FFmpegVideoRemuxerPP, resolve_mapping
from yt_dlp.utils import (DownloadCancelled, DownloadError, PostProcessingError, determine_protocol,
                          prepend_extension, replace_extension, traverse_obj)

from . import extractors
from .mediaitems import MediaItem, ProbeResult
from .paths import find_tool
from .tasks import INFO_FRESH_SECONDS
from .util import CLIP_PREFIX, CREATE_NO_WINDOW, safe_filename, site_name, unique_path

log = logging.getLogger(__name__)

PROBE_TIMEOUT = 120
# What yt-dlp's own downloader reads at a time. Fixed, not grown to suit the connection
# (it reaches 4 MiB), so a speed limit that arrives mid-download is kept to smoothly.
BLOCK = 128 * 1024

# What to suggest when a site refuses an anonymous download. The phone, which
# has no cookies to offer, clears it (grabbit_mobile/engine.py).
REFUSED_HINT = ('Sign in through Settings › Videos and photos › "Use cookies from". '
                'Firefox works best.')


# What a site says when a post needs an account.
SIGN_IN_SIGNS = ('403', 'forbidden', 'login', 'log in', 'sign in', 'private', 'not available in your',
                 'requires authentication', 'nsfw', 'age-restricted', 'age restricted',
                 'confirm your age', 'protected')
# X shows a visitor who is not signed in nothing at all of a post marked sensitive, as if
# it had no media: the very words a deleted post gets.
HIDDEN_SIGNS = ('no video could be found in this tweet', 'requested tweet is unavailable')
# A Chromium browser (Edge, Chrome) holds its cookie file shut while it runs, and newer
# ones also seal its contents to the browser itself.
LOCKED_SIGNS = ('could not copy chrome cookie database', 'failed to decrypt', 'app-bound',
                'permission denied')
BROWSER_NAMES = {'edge': 'Edge', 'chrome': 'Chrome', 'brave': 'Brave', 'opera': 'Opera',
                 'vivaldi': 'Vivaldi', 'chromium': 'Chromium', 'firefox': 'Firefox'}


def explain(message: str, settings) -> str:
    """A site's refusal, or a failed sign-in, turned into something the user can act on."""
    lowered = message.lower()
    cookies_file = getattr(settings, 'cookies_file', '')
    has_file = bool(cookies_file and os.path.isfile(cookies_file))
    browser = '' if has_file else getattr(settings, 'cookies_browser', '')
    tail = f' {REFUSED_HINT}' if REFUSED_HINT else ''
    if browser and 'cookie' in lowered and any(sign in lowered for sign in LOCKED_SIGNS):
        name = BROWSER_NAMES.get(browser, browser.title())
        return (f'Grabbit could not read your sign-in from {name}: {name} keeps it locked while it '
                f'is open. Close {name} and try again, or sign in to the site in Firefox and choose '
                'Firefox under Settings › Videos and photos › "Use cookies from".')
    if any(sign in lowered for sign in HIDDEN_SIGNS):
        if not (has_file or browser):
            return (f'{message.rstrip(".")}. X shows nothing of a post marked sensitive to someone '
                    f'who is not signed in, so it may be that, or the post was deleted.{tail}')
        return (f'{message.rstrip(".")}. If the post opens in your browser, it may be marked sensitive: '
                'turn on "Display media that may contain sensitive content" in X\'s Settings › '
                'Privacy and safety › Content you see.')
    if not (has_file or browser) and any(sign in lowered for sign in SIGN_IN_SIGNS):
        return f'{message.rstrip(".")}. The site refused an anonymous download.{tail}'
    return message


class JobCancelled(DownloadCancelled):
    """The user removed the download."""


# --------------------------------------------------------------------------- yt-dlp setup

class _Logger:
    """Feeds yt-dlp's chatter into a callback (per-task log)."""

    def __init__(self, sink=None):
        self.sink = sink

    def _write(self, message):
        if self.sink and message:
            try:
                self.sink(str(message))
            except Exception:
                pass

    def debug(self, message):
        if not str(message).startswith('[debug] '):
            self._write(message)

    def info(self, message):
        self._write(message)

    def warning(self, message):
        self._write(f'Warning: {message}')

    def error(self, message):
        self._write(str(message))


def base_params(settings, log_sink=None) -> dict:
    params = {
        'quiet': True,
        'no_warnings': False,
        'noprogress': True,
        'no_color': True,
        'logger': _Logger(log_sink),
        'noplaylist': True,
        'socket_timeout': 30,
        'retries': 5,
        'fragment_retries': 10,
        'concurrent_fragment_downloads': 8,
        'windowsfilenames': True,
        'continuedl': True,
        'overwrites': False,
        'ignoreerrors': False,
        'extractor_args': {},
    }
    deno = find_tool('deno')
    quickjs = find_tool('quickjs')
    if deno:
        params['js_runtimes'] = {'deno': {'path': deno}}
    elif quickjs:
        # The phone build carries QuickJS instead - Deno has no Android target.
        # Slower at YouTube's challenges, but it is a real JS engine.
        params['js_runtimes'] = {'quickjs': {'path': quickjs}}
    ffmpeg = find_tool('ffmpeg')
    if ffmpeg:
        params['ffmpeg_location'] = os.path.dirname(ffmpeg)
    if getattr(settings, 'user_agent', ''):
        params['http_headers'] = {'User-Agent': settings.user_agent}
    if getattr(settings, 'proxy', ''):
        params['proxy'] = settings.proxy
    cookies_file = getattr(settings, 'cookies_file', '')
    browser = getattr(settings, 'cookies_browser', '')
    if cookies_file and os.path.isfile(cookies_file):
        params['cookiefile'] = cookies_file
    elif browser:
        params['cookiesfrombrowser'] = (browser, None, None, None)
    return params


def make_ydl(settings, extra: dict | None = None, log_sink=None) -> YoutubeDL:
    params = base_params(settings, log_sink)
    params.update(extra or {})
    ydl = GrabbitYDL(params, auto_init='no_verbose_header')
    extractors.register(ydl)
    return ydl


def format_selection(quality: str, container: str, options: dict | None = None) -> dict:
    """yt-dlp params for a quality preset from the settings/UI - and, from
    options (choices.choice), a sound's bitrate or sample rate, or one of the
    source's own sounds to keep as it is."""
    options = options or {}
    params: dict = {}
    postprocessors: list[dict] = []

    if quality == 'frame':
        # One picture, read from the sharpest stream there is (frames.py).
        from .frames import FULL_FORMAT
        params['format'] = FULL_FORMAT
        params['_postprocessors'] = postprocessors
        return params
    if quality == 'gif':
        # No audio in a GIF, so skip downloading it. 720p is plenty of detail
        # for something that gets scaled down and reduced to 256 colours.
        #
        # AV1 is asked for last: it has to be decoded to make a GIF, and a
        # software AV1 decoder is a large thing to carry on a phone for a
        # format that ends up with 256 colours anyway. Anything else will do
        # just as well here.
        params['format'] = ('bv*[vcodec!^=av01][height<=720]/b[vcodec!^=av01][height<=720]'
                            '/bv*[vcodec!^=av01]/b[vcodec!^=av01]'
                            '/bv*[height<=720]/b[height<=720]/bv*/b')
    elif quality.startswith('audio_'):
        # mp3, m4a, opus, flac, wav - or best: the source's sound, not converted.
        codec = quality[len('audio_'):] or 'best'
        wanted = options.get('audio_format')
        if wanted:
            params['format'] = f'{wanted}/ba/b'
        else:
            params['format'] = 'ba[ext=m4a]/ba/b' if codec == 'm4a' else 'ba/b'
        # '0' is the encoder's best variable bitrate; ten and up, kbps.
        postprocessors.append({'key': 'FFmpegExtractAudio', 'preferredcodec': codec,
                               'preferredquality': str(options.get('audio_quality') or '0'),
                               'nopostoverwrites': False})
        rate = int(options.get('sample_rate') or 0)
        if rate and codec != 'best':
            params['postprocessor_args'] = {'extractaudio': ['-ar', str(rate)]}
    elif quality and quality != 'best' and quality.isdigit():
        height = int(quality)
        params['format'] = (f'bv*[height<={height}]+ba/b[height<={height}]'
                            f'/bv*[height<={height}]/bv*+ba/b')
    else:
        params['format'] = 'bv*+ba/b'

    if not quality.startswith('audio'):
        if container == 'mp4':
            params['format_sort'] = ['res', 'ext:mp4:m4a']
            params['merge_output_format'] = 'mp4'
        elif container == 'mkv':
            params['merge_output_format'] = 'mkv'
        elif container == 'webm':
            params['format_sort'] = ['res', 'ext:webm:webm']
            params['merge_output_format'] = 'webm'
        if container in ('mp4', 'mkv', 'webm'):
            # A video that comes as one file, picture and sound together, is
            # not merged, so would keep whatever form the site gave it - an
            # MP4 asked for as MKV. Put into the one asked for (_Remux).
            postprocessors.append({'key': 'FFmpegVideoRemuxer', 'preferedformat': container})
    params['_postprocessors'] = postprocessors
    return params


def download_params(settings, save_dir: str, quality: str | None = None,
                    container: str | None = None, options: dict | None = None) -> dict:
    quality = quality or settings.video_quality
    container = container or settings.video_container
    selection = format_selection(quality, container, options)
    postprocessors = selection.pop('_postprocessors')
    is_audio = quality.startswith('audio')
    if quality in ('gif', 'frame'):
        # Cover art, chapters and subtitles mean nothing in a GIF or a picture.
        return {'paths': {'home': save_dir},
                'outtmpl': {'default': settings.filename_template},
                'noplaylist': True, 'postprocessors': [], **selection}

    params = {
        'paths': {'home': save_dir},
        'outtmpl': {'default': settings.filename_template},
        'noplaylist': True,
        **selection,
    }
    if settings.download_subtitles and not is_audio:
        params.update({
            'writesubtitles': True,
            'writeautomaticsub': True,
            'subtitleslangs': [s.strip() for s in settings.subtitle_langs.split(',') if s.strip()],
        })
        postprocessors.append({'key': 'FFmpegEmbedSubtitle', 'already_have_subtitle': False})
    if settings.embed_metadata:
        postprocessors.append({'key': 'FFmpegMetadata', 'add_metadata': True, 'add_chapters': True})
    # A WAV has nowhere to keep a picture, and trying fails the download.
    if settings.embed_thumbnail and quality != 'audio_wav':
        params['writethumbnail'] = True
        postprocessors.append({'key': 'EmbedThumbnail', 'already_have_thumbnail': False})
    params['postprocessors'] = postprocessors
    return params


# --------------------------------------------------------------------------- probing

def _pick_thumbnail(entry: dict, target: int = 480) -> tuple[str, str]:
    """(grid thumbnail, large preview) from an info dict."""
    thumbs = [t for t in (entry.get('thumbnails') or []) if t.get('url')]
    if not thumbs:
        single = entry.get('thumbnail') or ''
        return single, single
    sized = [t for t in thumbs if t.get('width')]
    if sized:
        grid = min(sized, key=lambda t: abs(int(t['width']) - target))['url']
        preview = max(sized, key=lambda t: int(t['width']))['url']
    else:
        grid = thumbs[-1]['url']
        preview = thumbs[-1]['url']
    return grid, preview


def _video_heights(entry: dict) -> list:
    heights = {f.get('height') for f in (entry.get('formats') or [])
               if f.get('height') and f.get('vcodec') not in (None, 'none')}
    return sorted((h for h in heights if h), reverse=True)


def _best_image_format(entry: dict) -> dict | None:
    formats = [f for f in (entry.get('formats') or []) if f.get('url')]
    if not formats:
        return None
    return max(formats, key=lambda f: (f.get('width') or 0) * (f.get('height') or 0))


def _item_from_entry(entry: dict, index: int, parent: dict | None = None) -> MediaItem:
    kind = entry.get('grabbit_kind') or ('audio' if entry.get('vcodec') == 'none' else 'video')
    if kind not in ('video', 'image', 'audio'):
        kind = 'video'
    grid, preview = _pick_thumbnail(entry)
    item = MediaItem(
        key=str(entry.get('id') or f'item{index}'),
        kind=kind,
        title=entry.get('title') or entry.get('alt_title') or f'Item {index}',
        thumbnail=grid,
        preview=preview,
        duration=entry.get('duration'),
        url=entry.get('webpage_url') or entry.get('url') or '',
        index=index,
        optional=bool(entry.get('grabbit_optional')),
    )
    if kind in ('image', 'audio'):
        best = _best_image_format(entry) if kind == 'image' else (entry.get('formats') or [None])[0]
        if best:
            item.direct_url = best.get('url', '')
            item.ext = best.get('ext') or ''
            item.width = best.get('width') or 0
            item.height = best.get('height') or 0
            item.filesize = best.get('filesize') or best.get('filesize_approx')
            headers = dict(entry.get('http_headers') or {})
            headers.update(best.get('http_headers') or {})
            item.headers = headers
        if kind == 'image' and item.direct_url:
            item.preview = item.direct_url
    else:
        item.heights = _video_heights(entry)
        item.filesize = entry.get('filesize') or entry.get('filesize_approx')

    if entry.get('formats') or entry.get('url') and entry.get('_type') not in ('url', 'url_transparent'):
        item.info = entry
    if parent:
        for key in ('extractor', 'extractor_key', 'webpage_url_basename', 'http_headers'):
            if key in parent and key not in entry:
                entry[key] = parent[key]
    return item


def probe(url: str, settings, max_entries: int = 400, log_sink=None) -> ProbeResult:
    """Inspect a link without downloading: what is it, and what's inside?"""
    result = ProbeResult(url=url, site=site_name(url))
    ydl = make_ydl(settings, {'skip_download': True, 'extract_flat': 'in_playlist'}, log_sink)
    try:
        with ydl:
            info = ydl.extract_info(url, download=False, process=False)
            for _ in range(4):  # follow short links / redirects (vm.tiktok.com etc.)
                if not isinstance(info, dict) or info.get('_type') not in ('url', 'url_transparent'):
                    break
                info = ydl.extract_info(info['url'], download=False, process=False,
                                        ie_key=info.get('ie_key'))
    except Exception as exc:
        result.error = explain(_clean_error(exc), settings)
        return result

    if not isinstance(info, dict):
        result.error = 'Nothing downloadable was found on that page'
        return result

    result.site = (info.get('extractor_key') or result.site or '').replace('Generic', '') or result.site
    result.title = info.get('title') or url
    result.uploader = (info.get('uploader') or info.get('channel') or info.get('uploader_id') or '')
    result.description = info.get('description') or ''
    result.is_live = bool(info.get('is_live'))
    result.thumbnail = _pick_thumbnail(info)[0]

    if info.get('_type') in ('playlist', 'multi_video'):
        entries = []
        for entry in itertools.islice(info.get('entries') or [], max_entries):
            if isinstance(entry, dict):
                entries.append(entry)
        result.items = [_item_from_entry(entry, i, info) for i, entry in enumerate(entries, 1)]
        if not result.items:
            result.error = 'This playlist is empty or needs an account'
            return result
        result.kind = 'gallery' if any(i.kind == 'image' for i in result.items) else 'playlist'
        if not result.thumbnail and result.items:
            result.thumbnail = result.items[0].thumbnail
    else:
        # Read unprocessed, its formats are in the site's order: put them in
        # yt-dlp's, worst first, so the best sound named (grabbit.choices) is
        # the one yt-dlp itself would take.
        try:
            if info.get('formats'):
                ydl.sort_formats(info)
        except Exception:
            log.debug('the formats could not be sorted', exc_info=True)
        item = _item_from_entry(info, 1)
        result.items = [item]
        result.kind = 'gallery' if item.kind == 'image' else 'video'
        result.heights = item.heights
        if not result.thumbnail:
            result.thumbnail = item.thumbnail
    return result


# Prefer one stream a player can open by itself (and seek in); fall back to a
# separate video and audio track, which the stream server joins with ffmpeg.
PREVIEW_FORMAT = ('b[vcodec!=none][acodec!=none][protocol^=http]'
                  '/b[vcodec!=none][acodec!=none]'
                  '/bv*[protocol^=http]+ba[protocol^=http]'
                  '/bv*+ba/b/bv*')


def resolve_stream(url: str, settings, log_sink=None) -> dict:
    """Find a directly playable stream for a link, with the headers it needs.

    The URL is extracted here and played through Grabbit's local stream server,
    so it carries this session's cookies - the same reason downloads re-extract
    rather than reusing what the preview found.
    """
    ydl = make_ydl(settings, {'format': PREVIEW_FORMAT, 'skip_download': True,
                              'noplaylist': True}, log_sink)
    with ydl:
        info = ydl.extract_info(url, download=False)
        if info.get('_type') in ('playlist', 'multi_video'):
            entries = [e for e in (info.get('entries') or []) if isinstance(e, dict)]
            if not entries:
                raise RuntimeError('Nothing playable on that page')
            info = entries[0]
        requested = info.get('requested_formats') or [info]
        chosen = requested[0]
        stream_url = chosen.get('url') or info.get('url')
        if not stream_url:
            raise RuntimeError('No playable stream was offered')

        headers = dict(info.get('http_headers') or {})
        headers.update(chosen.get('http_headers') or {})
        try:
            cookie = ydl.cookiejar.get_cookie_header(stream_url)
            if cookie:
                headers['Cookie'] = cookie
        except Exception:
            pass

        # Split tracks: hand both back so they can be joined while playing.
        audio_url = ''
        if len(requested) > 1 and chosen.get('acodec') in (None, 'none'):
            audio_url = requested[1].get('url') or ''
        has_audio = bool(audio_url) or chosen.get('acodec') not in (None, 'none')
        extension = 'mkv' if audio_url else (chosen.get('ext') or info.get('ext') or 'mp4')
        title = info.get('title') or 'video'
        return {
            'url': stream_url,
            'audio_url': audio_url,
            'headers': headers,
            'title': title,
            'filename': f'{safe_filename(title, "video", 80)}.{extension}',
            'is_live': bool(info.get('is_live')),
            'has_audio': has_audio,
            'seekable': not audio_url,
            'height': chosen.get('height'),
        }


def convert_to_gif(source: str, settings, log_sink=None, width: int = 0, beside: str = '') -> str:
    """Turn a downloaded video into an animated GIF.

    Two passes: ffmpeg first works out one colour palette for the whole clip,
    then re-encodes using it. A GIF only holds 256 colours, and letting ffmpeg
    pick them per frame is what makes home-made GIFs look muddy and banded.
    """
    ffmpeg = find_tool('ffmpeg')
    if not ffmpeg:
        raise RuntimeError('FFmpeg is needed to make a GIF')

    fps = max(1, int(getattr(settings, 'gif_fps', 15) or 15))
    width = max(64, int(width or getattr(settings, 'gif_width', 480) or 480))
    limit = max(0, int(getattr(settings, 'gif_max_seconds', 30) or 0))
    # Beside the video, under its name - or ' (2)' and so on, rather than
    # over a GIF made from it before. `beside` is where the video would have
    # been saved, for one fetched somewhere else (MediaJob._gif_from_the_start).
    named = beside or source
    # Another GIF of the same video, being made alongside, gets another name.
    folder, stem = os.path.dirname(named) or '.', os.path.splitext(os.path.basename(named))[0]
    with _writing_lock:
        target, number = unique_path(folder, stem + '.gif'), 1
        while (key := os.path.normcase(os.path.abspath(target))) in _gifs:
            number += 1
            target = unique_path(folder, f'{stem} ({number}).gif')
        _gifs.add(key)
    palette = target + '.palette.png'
    scale = f'fps={fps},scale={width}:-1:flags=lanczos'
    duration = ['-t', str(limit)] if limit else []

    def run(args):
        result = subprocess.run([ffmpeg, '-y', '-v', 'error', '-nostdin', *args],
                                capture_output=True, text=True, errors='replace',
                                creationflags=CREATE_NO_WINDOW)
        if result.returncode != 0:
            raise RuntimeError((result.stderr or '').strip().splitlines()[-1:][0]
                               if result.stderr else 'ffmpeg failed')

    try:
        # The colours come from the part the GIF shows: -t before -i, since what
        # palettegen writes is one picture, made once all it is given has been read.
        run([*duration, '-i', source, '-vf', f'{scale},palettegen=stats_mode=diff', palette])
        run(['-i', source, '-i', palette, *duration,
             '-lavfi', f'{scale}[x];[x][1:v]paletteuse=dither=bayer:bayer_scale=5:diff_mode=rectangle',
             '-loop', '0', target])
    except BaseException:
        with contextlib.suppress(OSError):      # nothing half made keeps the name
            os.remove(target)
        raise
    finally:
        try:
            os.remove(palette)
        except OSError:
            pass
        with _writing_lock:
            _gifs.discard(key)

    if log_sink:
        size = os.path.getsize(target) if os.path.exists(target) else 0
        log_sink(f'GIF ready: {os.path.basename(target)} ({size / 1048576:.1f} MiB, '
                 f'{fps} fps, {width}px wide)')
    return target


def _names(folder: str) -> set:
    """What is in a folder before a download that only needs a video on the
    way to something else (_drop)."""
    try:
        return set(os.listdir(folder))
    except OSError:
        return set()


def _drop(video: str, before: set) -> None:
    """Remove a video fetched only to make a GIF or read a picture from -
    unless it was there before. yt-dlp uses a video already saved under the
    name rather than fetch it again, and that one is the user's to keep."""
    if not video or os.path.basename(video) in before:
        return
    try:
        os.remove(video)
    except OSError:
        pass


# --------------------------------------------------------------- a GIF's first seconds

# A GIF shows no more than the first gif_max_seconds of a video, so of a longer one only
# that much is fetched - and this much past it, so the last frames come out the same.
GIF_SLACK = 2.0


class _NoShortCut(Exception):
    """The start of this video cannot be fetched by itself: all of it is."""


class _Enough(Exception):
    """As much of a file as was asked for has arrived."""


def _seconds_in(path: str) -> float:
    """How far into the video a file goes, one cut short included: 0 if it cannot be read."""
    try:
        result = subprocess.run(
            [find_tool('ffmpeg'), '-v', 'quiet', '-nostdin', '-progress', 'pipe:1', '-i', path,
             '-map', '0:v:0', '-c', 'copy', '-f', 'null', '-'],
            capture_output=True, text=True, errors='replace', timeout=120,
            creationflags=CREATE_NO_WINDOW)
    except (OSError, subprocess.SubprocessError):
        return 0.0
    reached = re.findall(r'^out_time_us=(\d+)', result.stdout or '', re.MULTILINE)
    return max(map(int, reached), default=0) / 1_000_000


def _first_fragments(fragments, need: float) -> list:
    """The fragments (DASH) that hold the first `need` seconds, with the one that sets them up."""
    if not isinstance(fragments, list):
        raise _NoShortCut('its parts are not listed')
    total = 0.0
    for index, fragment in enumerate(fragments):
        length = fragment.get('duration')
        if length is None and index:
            raise _NoShortCut('its parts have no lengths')
        total += length or 0
        if total >= need:
            if index + 1 == len(fragments):
                break
            return fragments[:index + 1]
    raise _NoShortCut('all of it is needed')


def _first_segments(playlist: str, need: float) -> str:
    """An HLS playlist cut off after the segment that passes `need` seconds."""
    lines = playlist.splitlines()
    total = 0.0
    for index, line in enumerate(lines):
        if line.startswith('#EXTINF:'):
            total += float(line[len('#EXTINF:'):].split(',')[0])
        elif line.strip() and not line.startswith('#') and total >= need:
            if not any(rest.startswith('#EXTINF:') for rest in lines[index + 1:]):
                break
            return '\n'.join([*lines[:index + 1], '#EXT-X-ENDLIST', ''])
    raise _NoShortCut('all of it is needed')


def _clean_error(exc: Exception) -> str:
    message = str(exc)
    for prefix in ('ERROR: ', ):
        if message.startswith(prefix):
            message = message[len(prefix):]
    message = message.split('; please report this issue')[0]
    return message.strip() or exc.__class__.__name__


# --------------------------------------------------------------------------- downloading

def _pieces(name: str) -> list:
    """What yt-dlp keeps beside the .part of a file that comes in fragments."""
    return [name + '.ytdl', *glob.glob(glob.escape(name + '.part') + '-Frag*')]


def _start_over(name: str) -> None:
    """Remove what an earlier attempt left of a file that comes in fragments. yt-dlp
    cannot be trusted to carry one on: its note of how many it has can run ahead, keys
    and byte ranges are worked out afresh from where it resumes, and some kinds of
    stream start again on the end of the old file. (A pause within a session never
    gets here: the download waits where it is, MediaJob._hold.)"""
    for path in [name + '.part', *_pieces(name)]:
        try:
            os.remove(path)
        except FileNotFoundError:
            pass
        except OSError as exc:
            raise DownloadError(f'Could not start {os.path.basename(name)} over ({exc.strerror}). '
                                'Close whatever has it open, then try again.') from exc


_SKIPPED = re.compile(r'Skipping fragment \d+ \.\.\.$')
_being_written: dict = {}       # file -> the job writing it
_writing_lock = threading.Lock()
_gifs: set = set()              # GIFs being made, not all there yet


@contextlib.contextmanager
def _writing(name: str, job):
    """Keep a file to one job while it is fetched: the same video twice, at two qualities,
    has one name, and the second would clear away the first one's parts (_start_over)."""
    key = os.path.normcase(os.path.abspath(name))
    patience = time.monotonic() + 10
    while True:
        with _writing_lock:
            other = _being_written.get(key)
            if other is None:
                _being_written[key] = job
                break
        if not other.cancelled:
            raise DownloadError(f'{os.path.basename(name)} is already being downloaded. '
                                'Try again once that is done.')
        if time.monotonic() > patience:         # FFmpeg goes on to the end by itself
            raise DownloadError(f'The {os.path.basename(name)} removed before is still being '
                                'stopped. Try again shortly.')
        job.check_interrupts()
        time.sleep(0.05)            # removed, and about to let go of it
    try:
        yield
    finally:
        # A removed job's .part is still open here, held by the exception on its way:
        # it keeps the name until that is over (MediaJob.run).
        if not job.cancelled:
            with _writing_lock:
                del _being_written[key]


class _Pace:
    """One speed limit for all that yt-dlp fetches itself, whichever job and
    thread fetched it. yt-dlp's own 'ratelimit' holds each of the eight fragment
    threads to the whole limit, and they work from a copy of the settings made
    as the download starts, so a limit changed later never reaches them."""

    def __init__(self):
        self._lock = threading.Lock()
        self._due = 0.0

    def book(self, size: int, rate: float) -> float:
        """Count size bytes at rate bytes/s; the monotonic time to go on at."""
        with self._lock:
            self._due = max(self._due, time.monotonic()) + size / rate
            return self._due

    def clear(self):
        with self._lock:
            self._due = 0.0


_pace = _Pace()


class Aria2BridgeFD(FileDownloader):
    """A yt-dlp downloader that hands the URL to Grabbit's aria2 instance."""

    FD_NAME = 'aria2'

    def real_download(self, filename, info_dict):
        job = self.ydl.grabbit_job
        job.aria2_owns = True           # its pauses and its speed limit are aria2's to keep
        try:
            return self._by_aria2(job, filename, info_dict)
        finally:
            job.aria2_owns = False

    def _by_aria2(self, job, filename, info_dict):
        tmpfilename = self.temp_name(filename)
        folder = os.path.dirname(os.path.abspath(tmpfilename)) or '.'
        os.makedirs(folder, exist_ok=True)

        headers = dict(info_dict.get('http_headers') or {})
        try:
            cookie = self.ydl.cookiejar.get_cookie_header(info_dict['url'])
            if cookie:
                headers['Cookie'] = cookie
        except Exception:
            pass

        options = {
            'dir': folder,
            # './' guards against aria2 trimming leading/trailing spaces in names
            'out': './' + os.path.basename(tmpfilename),
            'header': [f'{key}: {value}' for key, value in headers.items() if value],
            'continue': 'true',
            'allow-overwrite': 'true',
            'auto-file-renaming': 'false',
            'always-resume': 'false',
            'remote-time': 'false',
        }
        connections = (job.media or {}).get('connections')
        if connections:
            # The site asked for fewer at once last time (grabbit_mobile/engine.py).
            options['max-connection-per-server'] = options['split'] = str(connections)
        self.report_destination(filename)
        started = time.time()
        gid = job.aria2_add(info_dict['url'], options)
        try:
            while True:
                job.check_interrupts(gid)
                status = job.aria2_status(gid)
                state = status.get('status')
                done = int(status.get('completedLength') or 0)
                total = int(status.get('totalLength') or 0)
                speed = int(status.get('downloadSpeed') or 0)
                self._hook_progress({
                    'status': 'downloading',
                    'downloaded_bytes': done,
                    'total_bytes': total or None,
                    'speed': speed or None,
                    'eta': (total - done) / speed if speed and total else None,
                    'filename': filename,
                    'tmpfilename': tmpfilename,
                    'elapsed': time.time() - started,
                }, info_dict)
                if state == 'complete':
                    break
                if state in ('error', 'removed'):
                    raise RuntimeError(status.get('errorMessage')
                                       or f'aria2 could not download this stream ({state})')
                time.sleep(0.4)
        finally:
            job.aria2_forget(gid)

        size = os.path.getsize(tmpfilename) if os.path.exists(tmpfilename) else 0
        self.try_rename(tmpfilename, filename)
        self._hook_progress({
            'status': 'finished',
            'downloaded_bytes': size,
            'total_bytes': size,
            'filename': filename,
            'elapsed': time.time() - started,
        }, info_dict)
        return True


class _CoverArt(EmbedThumbnailPP):
    """yt-dlp's EmbedThumbnail, except that cover art it cannot add leaves the
    download as it is rather than failing it - a WebM has nowhere to keep a
    picture, and without mutagen neither has an Opus or a FLAC. What it wrote
    on the way, the picture and a half-made copy, goes."""

    @classmethod
    def pp_key(cls):
        return EmbedThumbnailPP.pp_key()      # its name in the log, and _PP_NOTES

    def run(self, info):
        try:
            return super().run(info)
        except PostProcessingError as exc:
            self.report_warning(f'Saved without its cover art: {exc}')
            left = [prepend_extension(info.get('filepath') or '', 'temp')]
            for thumbnail in info.get('thumbnails') or []:
                picture = thumbnail.get('filepath')
                if picture:
                    stem = os.path.splitext(picture)[0]
                    left += [picture, stem + '.png', stem + '.jpg']
            return [path for path in dict.fromkeys(left) if path and os.path.isfile(path)], info


class _Remux(FFmpegVideoRemuxerPP):
    """yt-dlp's remuxer, except that a video whose picture or sound the
    container asked for cannot hold - H.264 in a WebM - is kept as it came
    rather than failing the download."""

    @classmethod
    def pp_key(cls):
        return FFmpegVideoRemuxerPP.pp_key()

    def run(self, info):
        try:
            return super().run(info)
        except PostProcessingError as exc:
            self.report_warning(f'Kept as {info.get("ext")}: {exc}')
            target, _ = resolve_mapping(info['ext'].lower(), self.mapping)
            half = replace_extension(info['filepath'], target, info['ext'])
            if half != info['filepath'] and os.path.isfile(half):
                os.remove(half)
            return [], info


class GrabbitYDL(YoutubeDL):
    """YoutubeDL that routes plain http(s) streams through aria2."""

    grabbit_job = None

    def to_screen(self, message, *args, **kwargs):
        super().to_screen(message, *args, **kwargs)
        # yt-dlp leaves out a fragment the site no longer has and carries on. After a pause
        # that is more likely an address gone stale, and all the rest with it.
        job = self.grabbit_job
        if job is not None and job.was_paused and _SKIPPED.search(str(message)):
            raise DownloadError('Part of it can no longer be fetched')

    def add_post_processor(self, pp, when='post_process'):
        # yt-dlp's own, made never to fail a download that is already saved.
        if type(pp) is EmbedThumbnailPP:
            pp = _CoverArt(self, already_have_thumbnail=pp._already_have_thumbnail)
        elif type(pp) is FFmpegVideoRemuxerPP:
            pp = _Remux(self, preferedformat=pp.mapping)
        super().add_post_processor(pp, when)

    def _start_of_file(self, name, info, need: float):
        """Fetch the front of a file that comes in one piece: as much as its size and
        length suggest, then twice that while it does not reach far enough. By yt-dlp's
        own downloader, which pauses and keeps to the speed limit (_progress_hook),
        stops when told to and carries on from where it stopped."""
        job = self.grabbit_job
        length = info.get('duration') or 0
        size = (info.get('filesize') or info.get('filesize_approx')
                or (info.get('tbr') or 0) * 125 * length)
        if length <= need or not size:
            raise _NoShortCut('how much of it to fetch cannot be told')
        downloader = HttpFD(self, self.params)
        for hook in self._progress_hooks:
            downloader.add_progress_hook(hook)

        def enough(status):
            if status.get('status') == 'downloading' and (status.get('downloaded_bytes') or 0) >= job.clip_cap:
                raise _Enough

        downloader.add_progress_hook(enough)
        new_info = self._copy_infodict(info)
        if new_info.get('http_headers') is None:
            new_info['http_headers'] = self._calc_headers(new_info)
        cap = int(size * need / length * 1.3) + 512 * 1024
        while cap < size * 0.8:             # past that, all of it is as quick
            job.clip_cap = cap
            try:
                return downloader.download(name, new_info)
            except _Enough:
                part = downloader.temp_name(name)
                reached = _seconds_in(part)
                if reached >= need - 1:
                    downloader.try_rename(part, name)
                    return True, True
                if not reached:     # an MP4 with its index at the end: no front will do
                    raise _NoShortCut('its front cannot be read by itself') from None
            gc.collect()            # hangs up: the site is still sending
            job.check_interrupts()
            cap *= 2
        raise _NoShortCut('its start is most of it')

    def _start_of(self, info, protocol: str, need: float) -> dict:
        """`info` for a stream that comes in pieces, listing only the first ones."""
        if protocol == 'http_dash_segments':
            return {**info, 'fragments': _first_fragments(info.get('fragments'), need)}
        if protocol != 'm3u8_native':
            raise _NoShortCut(f'{protocol or "this kind of stream"} is fetched whole')
        url, playlist = info['url'], info.get('hls_media_playlist_data')
        if not playlist:
            response = self.urlopen(Request(url, headers=info.get('http_headers') or {}))
            url, playlist = response.url, response.read().decode('utf-8', 'ignore')
        # One FFmpeg would have to fetch (live, unusual encryption) cannot be paused.
        if '#EXT-X-ENDLIST' not in playlist or not HlsFD.can_download(playlist, info):
            raise _NoShortCut('not a finished stream')
        return {**info, 'url': url, 'hls_media_playlist_data': _first_segments(playlist, need)}

    def dl(self, name, info, subtitle=False, test=False):
        job = self.grabbit_job
        if job is not None and job.clip_seconds and not test and not subtitle:
            # One saved already is used as it is, as ever.
            if os.path.exists(os.path.join(job.save_dir, os.path.relpath(name, job.clip_dir))):
                raise _NoShortCut('the video is saved already')
            need = job.clip_seconds + GIF_SLACK
            protocol = info.get('protocol') or determine_protocol(info)
            if protocol in ('http', 'https') and not info.get('fragments'):
                return self._start_of_file(name, info, need)
            info = self._start_of(info, protocol, need)
        # Formats that ask for browser impersonation (TikTok, some Cloudflare
        # sites) are checked against the TLS fingerprint of the client, which
        # aria2 cannot fake - those stay with yt-dlp's own downloader, exactly
        # as yt-dlp does for external downloaders.
        if (job is not None and not test and job.use_aria2
                and not info.get('fragments') and info.get('impersonate') is None):
            try:
                protocol = info.get('protocol') or determine_protocol(info)
            except Exception:
                protocol = ''
            if protocol in ('http', 'https'):
                downloader = Aria2BridgeFD(self, self.params)
                for hook in self._progress_hooks:
                    downloader.add_progress_hook(hook)
                new_info = self._copy_infodict(info)
                if new_info.get('http_headers') is None:
                    new_info['http_headers'] = self._calc_headers(new_info)
                if subtitle:
                    return downloader.download(name, new_info, subtitle)
                with _writing(name, job):
                    return downloader.download(name, new_info, subtitle)
        if job is None or test:
            return super().dl(name, info, subtitle=subtitle, test=test)
        fd = get_suitable_downloader(dict(info), self.params, to_stdout=name == '-')
        try:
            if fd is not None and issubclass(fd, ExternalFD):     # FFmpeg: live streams
                job.check_interrupts()          # paused before it started: not yet
                job.ffmpeg_takes_over()
            elif fd is not None and issubclass(fd, FragmentFD):
                with _writing(name, job):
                    job.written.add(name)
                    _start_over(name)
                    try:
                        return super().dl(name, info, subtitle=subtitle, test=test)
                    finally:
                        # Removed: each thread may have begun one more fragment since
                        # task_paths listed them. They have all ended by here.
                        if job.cancelled:
                            for path in _pieces(name):
                                with contextlib.suppress(OSError):
                                    os.remove(path)
            elif not subtitle and name != '-':
                with _writing(name, job):
                    job.written.add(name)
                    return super().dl(name, info, subtitle=subtitle, test=test)
            return super().dl(name, info, subtitle=subtitle, test=test)
        finally:
            job.unpausable = False


class _RecordFormats(PostProcessor):
    """Runs just before downloading, so the job knows how many parts to expect."""

    def __init__(self, job):
        super().__init__()
        self._job = job

    def run(self, info):
        try:
            self._job.note_formats(info)
        except Exception:
            pass
        return [], info


# By yt-dlp's names for them (pp_key: the class's, less 'FFmpeg' and 'PP').
_PP_NOTES = {
    'Merger': 'Merging video and audio',
    'ExtractAudio': 'Converting audio',
    'EmbedThumbnail': 'Embedding thumbnail',
    'Metadata': 'Writing metadata',
    'EmbedSubtitle': 'Embedding subtitles',
    'VideoRemuxer': 'Remuxing',
    'VideoConvertor': 'Converting video',
}


class MediaJob(threading.Thread):
    """Downloads one media item with yt-dlp, reporting progress as events."""

    stopping = False        # a paused video waits where it is (a GIF's job stops: gifs.py)
    converting = False      # merging, converting or making a GIF, which a pause does not hold

    def __init__(self, task, settings, callbacks):
        super().__init__(daemon=True, name=f'media-{task.id}')
        self.task_id = task.id
        self.source = task.source
        self.save_dir = task.save_dir or settings.download_dir
        self.media = dict(task.media or {})
        self.settings = settings
        self.use_aria2 = bool(getattr(settings, 'media_via_aria2', True))
        # callbacks provided by the engine (thread-safe)
        self._emit = callbacks['emit']            # (task_id, event, payload)
        self._aria2_add = callbacks['aria2_add']  # (task_id, url, options) -> gid
        self._aria2_status = callbacks['aria2_status']
        self._aria2_control = callbacks['aria2_control']  # (gid, action)
        self._limit = callbacks.get('limit') or (lambda: 0)  # () -> KiB/s, 0: none
        self.cancelled = False
        self.discard = False        # removed, and its file is to go with it
        self.paused = False
        self.was_paused = False
        self._reported = ''         # the last error yt-dlp gave
        self.unpausable = False     # FFmpeg is fetching, which nothing here can hold
        self.clip_seconds = 0       # only this much of the video is being fetched (a GIF)
        self.clip_dir = ''          # and here, not where videos are saved
        self.clip_cap = 0           # bytes of it asked for, where it is one file
        self.aria2_owns = False     # the part being fetched now is aria2's
        self._counted: dict = {}    # file -> bytes already counted against the limit
        self._count_lock = threading.Lock()
        self.parts: dict = {}
        self.written: set = set()   # files yt-dlp's own downloaders were writing
        self.expected_sizes: list = []
        self.part_count = 1
        self._gids: list = []
        self._last_progress = 0.0

    # -------------------------------------------------- aria2 bridge callbacks
    def aria2_add(self, url, options) -> str:
        gid = self._aria2_add(self.task_id, url, options)
        self._gids.append(gid)
        return gid

    def aria2_status(self, gid) -> dict:
        return self._aria2_status(gid)

    def aria2_forget(self, gid):
        if gid in self._gids:
            self._gids.remove(gid)
        self._aria2_control(gid, 'forget')

    def check_interrupts(self, gid=None):
        if self.cancelled:
            if gid:
                self._aria2_control(gid, 'remove')
            raise JobCancelled('removed')
        if self.paused:
            if gid:
                self._aria2_control(gid, 'pause')
                while self.paused and not self.cancelled:
                    time.sleep(0.25)
                if self.cancelled:
                    self._aria2_control(gid, 'remove')
                    raise JobCancelled('removed')
                self._aria2_control(gid, 'unpause')
            else:
                self._hold()

    def _hold(self):
        """Keep this thread where it is while paused. Nothing is closed, so nothing has
        to be carried on from what is on disk. Cancelling, and quitting, let it go."""
        while self.paused and not self.cancelled:
            time.sleep(0.1)
        if self.cancelled:
            raise JobCancelled('removed')

    def ffmpeg_takes_over(self):
        self.unpausable = True
        self._emit(self.task_id, 'unpausable', {})

    def pause(self):
        self.paused = self.was_paused = True

    def resume(self):
        self.paused = False

    def cancel(self):
        self.cancelled = True
        self.paused = False

    # ------------------------------------------------------------ progress
    def note_formats(self, info):
        formats = info.get('requested_formats') or [info]
        self.part_count = max(1, len(formats))
        self.expected_sizes = [(f.get('filesize') or f.get('filesize_approx') or 0) for f in formats]

    def _progress_hook(self, status):
        if self.cancelled:
            raise JobCancelled('removed')
        state = status.get('status')
        name = status.get('filename') or status.get('tmpfilename') or 'part'
        if (name not in self.parts and status.get('filename') and state == 'downloading'
                and not self.clip_seconds):     # a GIF's clip goes by itself
            # Each file as it is begun - the video, its sound - so that
            # removing the download can take them with it, even if it never
            # got as far as saying what it made (task_paths). Only those it
            # writes: one yt-dlp found already saved is only ever 'finished',
            # and is not this download's to take.
            self._emit(self.task_id, 'file', {'path': status['filename']})
        part = self.parts.setdefault(name, {'done': 0, 'total': 0})
        if state in ('downloading', 'finished'):
            part['done'] = status.get('downloaded_bytes') or part['done']
            part['total'] = (status.get('total_bytes') or status.get('total_bytes_estimate')
                             or part['total'] or part['done'])
            if self.clip_cap:
                part['total'] = min(part['total'], self.clip_cap)
        if state == 'finished':
            part['done'] = part['total'] = part['total'] or part['done']

        done = sum(p['done'] for p in self.parts.values())
        total = sum(p['total'] for p in self.parts.values())
        pending = max(0, self.part_count - len(self.parts))
        if pending and self.expected_sizes:
            total += sum(self.expected_sizes[len(self.parts):])
        now = time.time()
        if state == 'finished' or now - self._last_progress > 0.4:
            self._last_progress = now
            self._emit(self.task_id, 'progress', {
                'done': done, 'total': total,
                'speed': status.get('speed') or 0,
                'eta': status.get('eta'),
                'note': f'Downloading part {min(len(self.parts), self.part_count)} of {self.part_count}'
                        if self.part_count > 1 else '',
            })
        # yt-dlp's own downloads (fragments, impersonated sites) are limited and paused
        # from here, on each thread as it reports; aria2's by aria2 (check_interrupts).
        if not self.aria2_owns:
            if state == 'downloading':
                self._keep_to_limit(name, status.get('downloaded_bytes') or 0)
            self._hold()

    def _keep_to_limit(self, name: str, done: int):
        """Hold this download thread back until what it just read fits the limit."""
        with self._count_lock:
            # The first report of a file may include what an earlier run saved.
            new = done - self._counted.get(name, done)
            self._counted[name] = done
        kib = self._limit()
        if new <= 0 or not kib:
            return
        until = _pace.book(new, kib * 1024)
        while (wait := until - time.monotonic()) > 0:
            if self.cancelled:
                raise JobCancelled('removed')
            if self.paused:
                return
            if self._limit() != kib:
                _pace.clear()           # what was owed was owed at the old limit
                return
            time.sleep(min(0.1, wait))

    def _pp_hook(self, status):
        if self.cancelled:
            raise JobCancelled('removed')
        name = status.get('postprocessor') or ''
        self.converting = status.get('status') != 'finished'
        if status.get('status') == 'started' and name in _PP_NOTES:
            self._emit(self.task_id, 'state', {'state': 'processing', 'note': _PP_NOTES[name]})

    def _log(self, message):
        self._emit(self.task_id, 'log', {'message': message})
        if message.startswith('ERROR: '):
            self._reported = message
        if message.startswith('Warning: ') and 'extraction will be delegated to' in message:
            self.ffmpeg_takes_over()

    # ------------------------------------------------------------ main body
    def run(self):
        try:
            self._work()
        finally:
            self.converting = False             # a post-processor that failed said nothing
            with _writing_lock:
                for key in [key for key, job in _being_written.items() if job is self]:
                    del _being_written[key]

    def _work(self):
        ended = None
        try:
            self._run()
        except JobCancelled:
            ended = 'cancelled', {}
        except Exception as exc:
            if self.cancelled:
                ended = 'cancelled', {}
            else:
                log.exception('media job failed')
                # With fragments that fail, yt-dlp closes the file under its own writer and
                # what arrives here is that; what went wrong is what it reported before.
                if isinstance(exc, ValueError) and self._reported:
                    exc = RuntimeError(self._reported)
                message = self._explain(_clean_error(exc))
                if self.was_paused:
                    message = (f'Could not carry on after the pause: {message.rstrip(".")}. '
                               'Resume to try again.')
                ended = 'error', {'message': message}
        if ended:
            # An exception's traceback holds on to yt-dlp's open .part, which Windows will
            # then neither remove nor rename: let go of it before anyone tries.
            gc.collect()
            self._clear_away()
            self._emit(self.task_id, *ended)

    def _clear_away(self) -> None:
        """What a removed download's own clean-up could not remove while its exception
        was on the way: Windows keeps a file that is still open."""
        if not self.cancelled:
            return
        if self.clip_dir:
            shutil.rmtree(self.clip_dir, ignore_errors=True)
        if not self.discard:
            return
        # The .part too, though the same link added again keeps the engine from deleting
        # anything (Engine._delete_when_over) - unless a job writes that name now.
        with _writing_lock:
            for name in self.written:
                if _being_written.get(os.path.normcase(os.path.abspath(name)), self) is self:
                    for path in [name + '.part', *_pieces(name)]:
                        with contextlib.suppress(OSError):
                            os.remove(path)

    def _discarded(self, made: str) -> None:
        """Removed, file and all, while FFmpeg was making the GIF."""
        if self.cancelled and self.discard:
            with contextlib.suppress(OSError):
                os.remove(made)
            raise JobCancelled('removed')

    def _explain(self, message: str) -> str:
        return explain(message, self.settings)

    def _run(self):
        params = download_params(self.settings, self.save_dir,
                                 self.media.get('quality'), self.media.get('container'),
                                 self.media)
        params['progress_hooks'] = [self._progress_hook]
        params['postprocessor_hooks'] = [self._pp_hook]
        params.update(buffersize=BLOCK, noresizebuffer=True)
        ydl = make_ydl(self.settings, params, self._log)
        ydl.grabbit_job = self
        ydl.add_post_processor(_RecordFormats(self), when='before_dl')

        with ydl:
            info = self._fetch_info(ydl)
            while self.paused or self.cancelled:
                self.check_interrupts()
                info = self._fetch_info(ydl)        # its addresses may have aged meanwhile
            if self.media.get('quality') == 'frame':
                self._save_frame(ydl, info)
                return
            if self.media.get('quality') == 'gif':
                made, info = self._gif_from_the_start(ydl, info)
                if made:
                    self._emit(self.task_id, 'finished',
                               {'filepath': made, 'size': os.path.getsize(made)})
                    return
            self._emit(self.task_id, 'state', {'state': 'downloading', 'note': ''})
            before = _names(self.save_dir)
            result = ydl.process_ie_result(info, download=True)

        filepath = (traverse_obj(result, ('requested_downloads', 0, 'filepath'))
                    or result.get('filepath') or '')

        if self.media.get('quality') == 'gif' and filepath and os.path.exists(filepath):
            self.check_interrupts()
            self._emit(self.task_id, 'state', {'state': 'processing', 'note': 'Making the GIF'})
            video = filepath
            self.converting = True
            try:
                filepath = convert_to_gif(video, self.settings, self._log,
                                          width=int(self.media.get('gif_width') or 0))
                _drop(video, before)          # the source clip was only a means to an end
                self._discarded(filepath)
            finally:
                self.converting = False

        size = os.path.getsize(filepath) if filepath and os.path.exists(filepath) else 0
        self._emit(self.task_id, 'finished', {'filepath': filepath, 'size': size})

    def _gif_from_the_start(self, ydl, info: dict) -> tuple:
        """(the GIF, info) made from the first seconds of a longer video, fetched by
        themselves. ('', info) where that cannot be done, or fails: the whole video is
        then downloaded, with the info handed back."""
        limit = max(0, int(getattr(self.settings, 'gif_max_seconds', 30) or 0))
        length = info.get('duration')
        if (not limit or info.get('is_live') or not find_tool('ffmpeg')
                or (length and length <= limit + GIF_SLACK)):
            return '', info
        failed = ''
        try:
            folder = tempfile.mkdtemp(prefix=CLIP_PREFIX)
        except OSError as exc:
            self._log(f'No temporary folder for the start alone ({exc}); downloading the whole video.')
            return '', info
        home = ydl.params.get('paths')
        ydl.params['paths'] = {'home': folder}
        self.clip_seconds, self.clip_dir = limit, folder
        try:
            self._emit(self.task_id, 'state', {'state': 'downloading', 'note': ''})
            result = ydl.process_ie_result(copy.deepcopy(info), download=True)
            clip = (traverse_obj(result, ('requested_downloads', 0, 'filepath'))
                    or result.get('filepath') or '')
            if _seconds_in(clip) < limit + 1:
                raise RuntimeError('what arrived is too short')
            self.check_interrupts()
            self._emit(self.task_id, 'state', {'state': 'processing', 'note': 'Making the GIF'})
            saved_as = os.path.join(self.save_dir, os.path.relpath(clip, folder))
            os.makedirs(os.path.dirname(saved_as), exist_ok=True)
            self.converting = True
            try:
                made = convert_to_gif(clip, self.settings, self._log,
                                      width=int(self.media.get('gif_width') or 0), beside=saved_as)
                self._discarded(made)
            finally:
                self.converting = False
            return made, info
        except JobCancelled:
            raise
        except _NoShortCut as exc:
            log.debug('the whole video is needed: %s', exc)
        except Exception as exc:
            if self.cancelled:
                raise JobCancelled('removed') from None
            failed = _clean_error(exc)
        finally:
            self.clip_seconds = self.clip_cap = 0
            ydl.params['paths'] = home
            gc.collect()            # lets go of a .part, which Windows will not remove while open
            shutil.rmtree(folder, ignore_errors=True)
            self.parts, self._counted, self._reported = {}, {}, ''
        if failed:
            self._log(f'Could not make the GIF from the start alone ({failed}); '
                      'downloading the whole video.')
            self.check_interrupts()
            info = self._fetch_info(ydl)
        return '', info

    def _save_frame(self, ydl, info: dict) -> None:
        """One frame, read from the stream at the moment that was chosen.

        FFmpeg seeks in the stream itself, so this costs the frame rather than
        the video. A stream it cannot seek in is downloaded instead, and the
        frame read from the file.
        """
        from . import frames
        from .util import unique_path

        at = max(0.0, float(self.media.get('frame_at') or 0))
        kind = self.media.get('frame_format') or 'png'
        self._emit(self.task_id, 'state', {'state': 'downloading',
                                           'note': f'Reading the frame at {frames.clock(at)}'})
        processed = ydl.process_ie_result(copy.deepcopy(info), download=False)
        title = processed.get('title') or info.get('title') or 'frame'
        os.makedirs(self.save_dir, exist_ok=True)
        target = unique_path(self.save_dir, frames.frame_filename(title, at, kind))

        # The sharpest stream first, then the next best; and if the site turns
        # all of those away - YouTube does, now and then, with addresses it has
        # only just handed out - a second look at the page brings fresh ones.
        saved = False
        for look in range(2):
            if look:
                self.check_interrupts()
                info = self._fetch_info(ydl)
                self._emit(self.task_id, 'state', {
                    'state': 'downloading', 'note': f'Reading the frame at {frames.clock(at)}'})
                processed = ydl.process_ie_result(copy.deepcopy(info), download=False)
            for stream in frames.streams_from_info(processed, ydl.cookiejar):
                try:
                    frames.save(stream.url, stream.headers, at, target)
                    saved = True
                    break
                except frames.FrameError as exc:
                    self.check_interrupts()
                    which = f'the {stream.height}p stream' if stream.height else 'the stream'
                    self._log(f'Could not read the frame from {which}: {exc}')
            if saved:
                break
        if not saved:
            self._log('Downloading the video to read the frame.')
            self._emit(self.task_id, 'state', {'state': 'downloading', 'note': ''})
            before = _names(self.save_dir)
            result = ydl.process_ie_result(info, download=True)
            video = (traverse_obj(result, ('requested_downloads', 0, 'filepath'))
                     or result.get('filepath') or '')
            if not video or not os.path.exists(video):
                raise RuntimeError('The video could not be downloaded to read the frame from')
            try:
                self._emit(self.task_id, 'state', {'state': 'processing',
                                                   'note': f'Reading the frame at {frames.clock(at)}'})
                frames.save(video, None, at, target)
            finally:
                _drop(video, before)          # only ever a means to the picture
        self._log(f'Saved the frame at {frames.clock(at)}: {os.path.basename(target)}')
        self._emit(self.task_id, 'finished', {'filepath': target, 'size': os.path.getsize(target)})

    def _fetch_info(self, ydl) -> dict:
        """Read the page again with the session that is about to download it.

        Some sites (TikTok, for one) tie their media URLs to the cookies of the
        session that handed them out, so downloading a URL captured earlier in
        the preview gets a 403. The preview's copy is kept only as a fallback
        for when the page cannot be read a second time.
        """
        self._emit(self.task_id, 'state', {'state': 'extracting', 'note': ''})
        parent_url = self.media.get('parent_url')
        try:
            # A carousel slide has no page of its own, so go via the post.
            if parent_url and parent_url == self.source:
                return self._entry_from_parent(ydl, parent_url)
            return self._extract_url(ydl, self.source)
        except Exception as exc:
            cached = self.media.get('info')
            fetched_at = self.media.get('info_time') or 0
            if cached and time.time() - fetched_at < INFO_FRESH_SECONDS:
                self._log(f'Could not read the page again ({_clean_error(exc)}); '
                          'using the details from the preview.')
                return dict(cached)
            raise

    def _extract_url(self, ydl, url: str) -> dict:
        info = ydl.extract_info(url, download=False, process=False)
        for _ in range(4):
            if not isinstance(info, dict) or info.get('_type') not in ('url', 'url_transparent'):
                break
            info = ydl.extract_info(info['url'], download=False, process=False,
                                    ie_key=info.get('ie_key'))
        if not isinstance(info, dict):
            raise RuntimeError('Could not read this link any more')
        return info

    def _entry_from_parent(self, ydl, parent_url: str) -> dict:
        entry_id = self.media.get('entry_id')
        entry_index = self.media.get('entry_index')
        playlist = self._extract_url(ydl, parent_url)
        entries = list(itertools.islice(playlist.get('entries') or [], 500))
        if not entries:
            return playlist
        match = None
        for index, entry in enumerate(entries, 1):
            if entry_id and str(entry.get('id')) == str(entry_id):
                match = entry
                break
            if entry_index and index == entry_index:
                match = entry
        if match is None:
            raise RuntimeError('That item is no longer in the post')
        for key in ('extractor', 'extractor_key', 'webpage_url', 'http_headers'):
            match.setdefault(key, playlist.get(key))
        return match
