"""Reads a YouTube link without running YouTube's player code, where that does.

As yt-dlp comes, it asks YouTube as a television and as a Vision Pro. The addresses the television
gets only work once YouTube's player, 2 MB of JavaScript, has been run: over 8 of the 9 seconds a
link took on a server, and longer on a phone. The other's work as they are, and offer the same sizes
and sounds. So only that one is asked, and both when it has no video to give, or when a download
from its addresses has failed.
"""

import logging
import time

log = logging.getLogger('youtube')

QUICK = ['visionos']


class _Quiet:
    """Takes what yt-dlp says about a try that may not count."""

    def debug(self, _):
        pass

    info = warning = error = debug


def _worth_it(ydl, url: str) -> bool:
    from grabbit import analyze
    params = ydl.params
    if params.get('cookiefile') or params.get('cookiesfrombrowser'):
        return False        # signed in: this one cannot be
    if (params.get('extractor_args') or {}).get('youtube'):
        return False
    job = getattr(ydl, 'grabbit_job', None)
    if job is not None and int(job.media.get('retries') or 0):
        return False        # what it gave was refused
    return analyze.matching_extractor(url) == 'Youtube'


def _has_video(info) -> bool:
    return isinstance(info, dict) and any(
        f.get('height') and f.get('vcodec') != 'none' and f.get('ext') != 'mhtml'
        for f in info.get('formats') or [])


def _offline(error: Exception) -> bool:
    from grabbit_mobile.engine import NETWORK_SIGNS
    text = str(error).lower()
    return any(sign in text for sign in NETWORK_SIGNS)


def _quickly(ydl, url: str, args, kwargs):
    """The video's details from QUICK alone; None to have both asked."""
    before = {name: ydl.params.get(name) for name in ('extractor_args', 'logger')}
    began = time.monotonic()
    ydl.params.update(logger=_Quiet(), extractor_args={
        **(before['extractor_args'] or {}), 'youtube': {'player_client': QUICK}})
    try:
        info = type(ydl).extract_info(ydl, url, *args, **kwargs)
    except Exception as error:
        if _offline(error):
            raise           # asking again would only be waiting twice
        log.info('no quick answer: %s', str(error)[:200])
        return None
    finally:
        ydl.params.update(before)
    if not _has_video(info):
        log.info('no video in the quick answer')
        return None
    log.info('read in %.1f s', time.monotonic() - began)
    return info


def install(media) -> None:
    """Have every YoutubeDL the engine makes try the quick way first."""
    make = media.make_ydl

    def make_ydl(*args, **kwargs):
        ydl = make(*args, **kwargs)

        def extract_info(url, *more, **named):
            if not named.get('download', True) and _worth_it(ydl, url):
                info = _quickly(ydl, url, more, named)
                if info is not None:
                    return info
            return type(ydl).extract_info(ydl, url, *more, **named)

        ydl.extract_info = extract_info
        return ydl

    media.make_ydl = make_ydl
