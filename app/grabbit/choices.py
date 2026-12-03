"""What a video or a sound can be saved as - its type, then its format, then
its quality - each offering only what the one before it allows, and only
what the source actually has.

A track with no picture is offered as audio alone; a clip with no sound is
never offered as audio, and one that is really a GIF kept as a video (X's,
Imgur's .gifv, Giphy's, Tenor's) starts on GIF; a format whose codecs the
site never named counts as a video by its container; a video's resolutions are
the ones it comes in, with their real dimensions; an audio file is offered no
higher a sample rate or bitrate than the original has. The desktop's Add
dialog asks these questions, and choice() turns the answers into what a
download is queued with (media.py reads them back).
"""

from dataclasses import dataclass, field

from .frames import IMAGE_TYPES

TYPES = [('video', 'Video'), ('audio', 'Audio'), ('gif', 'GIF'), ('image', 'Image')]

VIDEO_FORMATS = [('mp4', 'MP4'), ('mkv', 'MKV'), ('webm', 'WebM'), ('any', 'Original')]
AUDIO_FORMATS = [('mp3', 'MP3'), ('m4a', 'M4A (AAC)'), ('opus', 'Opus'), ('flac', 'FLAC'),
                 ('wav', 'WAV'), ('best', 'Original (not converted)')]
LOSSLESS = ('flac', 'wav')

BITRATES = [320, 256, 192, 160, 128, 96, 64]                  # kbps
SAMPLE_RATES = [192000, 176400, 96000, 88200, 48000, 44100, 32000, 22050]
GIF_WIDTHS = [720, 480, 360, 240]

# Containers a format whose codecs the site never named is a video in. X's
# GIFs and many plain MP4 links come like that: no codec, no size, only a URL.
VIDEO_EXTS = ('mp4', 'm4v', 'mov', 'webm', 'mkv', 'gif', 'gifv', '3gp')

_CODECS = {'mp4a': 'AAC', 'aac': 'AAC', 'opus': 'Opus', 'vorbis': 'Vorbis', 'mp3': 'MP3',
           'flac': 'FLAC', 'alac': 'ALAC', 'ac-3': 'AC-3', 'ec-3': 'E-AC-3', 'pcm': 'PCM'}


@dataclass
class Stream:
    """One of the source's sounds on its own."""
    id: str
    codec: str = ''
    kbps: int = 0
    rate: int = 0

    def describe(self, rate: bool = True) -> str:
        """'Opus 130 kbps · 48 kHz'."""
        bits = [' '.join(b for b in (self.codec, f'{self.kbps} kbps' if self.kbps else '') if b)]
        if rate and self.rate:
            bits.append(khz(self.rate))
        return ' · '.join(b for b in bits if b) or 'Audio'


@dataclass
class Source:
    """What the source has: its picture sizes, tallest first, and its sounds."""
    sizes: list = field(default_factory=list)         # [(width, height)]
    fps: dict = field(default_factory=dict)           # {height: frames a second}
    streams: list = field(default_factory=list)       # [Stream], best first
    picture: bool = True
    webm: bool = False
    rate: int = 0                                     # its best sound's, in Hz
    kbps: int = 0
    live: bool = False
    silent: bool = False                              # no sound at all
    animation: bool = False                           # a GIF, kept as a clip

    def sound(self, fmt: str = '') -> Stream | None:
        """The sound a download in that format starts from: the best - or for
        M4A, the best already AAC, which needs no converting. A sound only
        ever heard with the picture is described as well as it can be."""
        if fmt == 'm4a':
            aac = [s for s in self.streams if s.codec == 'AAC']
            if aac:
                return aac[0]
        if self.streams:
            return self.streams[0]
        return Stream('', kbps=self.kbps, rate=self.rate) if self.kbps or self.rate else None

    def size(self) -> str:
        """Its picture, as it is - '1080p60', '' when unknown."""
        return size_name(*self.sizes[0], self.fps.get(self.sizes[0][1], 0)) if self.sizes else ''


def khz(rate: int) -> str:
    return f'{rate / 1000:g} kHz'


def _codec(name: str) -> str:
    name = (name or '').lower()
    for key, label in _CODECS.items():
        if name.startswith(key):
            return label
    return name.upper() if name and name != 'none' else ''


# Where a clip is a GIF kept as a video, and so never has a sound: X's
# tweet_video MP4s, Imgur's .gifv, Giphy's and Tenor's MP4s, and a GIF itself.
GIF_MARKS = ('/tweet_video/', '.gifv', 'giphy.com/', 'tenor.com/', 'tenor.co/')


def _gif_like(f: dict) -> bool:
    url = (f.get('url') or '').lower().split('?')[0]
    return (f.get('ext') in ('gif', 'gifv') or url.endswith('.gif')
            or any(mark in url for mark in GIF_MARKS))


def _silent(formats: list) -> bool:
    """Nothing to hear: every format says it has no sound, as a Reddit or
    Tumblr clip posted without one does - or every one is a GIF kept as a
    video, which never has one whatever its codecs say."""
    if not formats:
        return False
    return (all(f.get('acodec') == 'none' for f in formats)
            or all(_gif_like(f) for f in formats))


def _seen(f: dict) -> bool:
    """Whether a format has a picture - said so, or, its codecs unnamed, a
    size or a video's container."""
    if f.get('vcodec') not in (None, 'none'):
        return True
    if f.get('vcodec') is not None:
        return False
    return bool(f.get('height')) or (f.get('ext') in VIDEO_EXTS
                                     and f.get('acodec') in (None, 'none'))


def _orig_size(info: dict) -> tuple:
    """(width, height) of a picture whose formats did not say: the link's
    own, or X's 'orig' thumbnail, which is the clip's first frame as it is."""
    if info.get('width') and info.get('height'):
        return int(info['width']), int(info['height'])
    for thumb in info.get('thumbnails') or []:
        if thumb.get('id') == 'orig' and thumb.get('width') and thumb.get('height'):
            return int(thumb['width']), int(thumb['height'])
    return 0, 0


def source_of(item, live: bool = False) -> Source:
    """Read the source's formats, as the link was read (item.info)."""
    info = item.info or {}
    formats = [f for f in (info.get('formats') or [])
               if f.get('ext') != 'mhtml']                     # storyboards, not video
    source = Source(live=live, animation=bool(formats) and all(_gif_like(f) for f in formats))
    widest = {}
    unsized = False
    for f in formats:
        if _seen(f):
            if not f.get('height'):
                unsized = True
            height = int(f.get('height') or 0)
            if height:
                widest[height] = max(widest.get(height, 0), int(f.get('width') or 0))
                source.fps[height] = max(source.fps.get(height, 0), round(f.get('fps') or 0))
            if f.get('ext') == 'webm':
                source.webm = True
    source.sizes = sorted(((w, h) for h, w in widest.items()), key=lambda s: -s[1])
    if unsized and not source.sizes:
        width, height = _orig_size(info)
        if height:
            source.sizes = [(width, height)]
    if not source.sizes and not formats:
        # Read without its formats - a playlist's entry: what the link said.
        source.sizes = [(0, h) for h in sorted(set(item.heights or []), reverse=True)]

    seen = set()
    sounds = [f for f in formats if f.get('acodec') not in (None, 'none')]
    ids = {str(f.get('format_id')) for f in sounds}
    # Best first: the probe leaves the formats in yt-dlp's order, worst first.
    for f in reversed(sounds):
        if f.get('vcodec') not in (None, 'none') or f.get('height'):
            continue                                           # sound with a picture
        stream = Stream(str(f.get('format_id') or ''), _codec(f.get('acodec')),
                        int(f.get('abr') or f.get('tbr') or 0), int(f.get('asr') or 0))
        if stream.id.endswith('-drc') and stream.id[:-4] in ids:
            continue            # YouTube's evened-out copy of a sound it has as it is
        key = (stream.codec, stream.kbps, stream.rate)
        if stream.id and key not in seen:
            seen.add(key)
            source.streams.append(stream)
    if source.streams:          # the best, then the rest by their bitrate
        source.streams[1:] = sorted(source.streams[1:], key=lambda s: -s.kbps)
    source.rate = max([int(f.get('asr') or 0) for f in sounds] or [0])
    source.kbps = max([int(f.get('abr') or 0) for f in sounds] or [0])
    # Every format a sound alone - SoundCloud, a podcast: nothing to see.
    source.picture = (bool(source.sizes) or unsized
                      or (not formats and item.kind != 'audio'))
    if formats and not source.sizes and all(f.get('vcodec') == 'none' for f in formats):
        source.picture = False
    source.silent = source.picture and _silent(formats)
    return source


def types(source: Source) -> list:
    """What it can be saved as: audio alone for a sound, never audio for a
    clip with nothing to hear, a GIF first for a GIF, and no GIF or frame
    from a stream with no end."""
    if not source.picture:
        return [t for t in TYPES if t[0] == 'audio']
    offered = [t for t in TYPES if not (source.silent and t[0] == 'audio')]
    if source.live:
        return [t for t in offered if t[0] in ('video', 'audio')]
    if source.animation:
        return sorted(offered, key=lambda t: t[0] != 'gif')
    return offered


def first_type(source: Source, wanted: str) -> str:
    """The type a card starts on: the one Settings remembers where the source
    has it, but a GIF for a GIF."""
    offered = [t[0] for t in types(source)]
    if source.animation and wanted in ('video', 'audio'):
        return 'gif'
    return wanted if wanted in offered else offered[0]


def formats(kind: str, source: Source) -> list:
    if kind == 'video':
        # WebM only holds what the site has as WebM; anything else would fail.
        return [f for f in VIDEO_FORMATS if f[0] != 'webm' or source.webm]
    if kind == 'audio':
        return list(AUDIO_FORMATS)
    if kind == 'gif':
        return [('gif', 'GIF')]
    return list(IMAGE_TYPES)


def size_name(width: int, height: int, fps: int = 0) -> str:
    """'1080p', or '1080p60' for a fast one - named by the shorter side, as a
    phone's tall video is still called 1080p."""
    short = min(width, height) if width else height
    return f'{short}p' + (str(fps) if fps > 30 else '')


def _size(width: int, height: int, fps: int = 0, source: bool = False) -> str:
    """'1080p · 1920×1080' - or 'Source (1080p · 1920×1080)', the source's own."""
    short = min(width, height) if width else height
    tag = '8K' if short >= 4320 else '4K' if short >= 2160 else ''
    bits = [size_name(width, height, fps)] + ([f'{width}×{height}'] if width else [])
    if source:
        return f"Source ({' · '.join(bits + ([tag] if tag else []))})"
    return ' · '.join(bits) + (f' ({tag})' if tag else '')


def qualities(kind: str, fmt: str, source: Source, gif_width: int = 480, fps: int = 15) -> list:
    """(value, label) for each quality the type and format allow, best first:
    the first, where it keeps the source as it is, saying what that is."""
    if kind == 'video':
        if not source.sizes:
            return [('best', 'Best available')]
        (width, height), *lower = source.sizes[:8]
        return ([('best', _size(width, height, source.fps.get(height, 0), source=True))]
                + [(str(h), _size(w, h, source.fps.get(h, 0))) for w, h in lower])
    if kind == 'audio':
        if fmt == 'best':
            if not source.streams:
                return [('', 'Best available')]
            # Each one the very stream it names - the best too, rather than
            # whichever yt-dlp would favour, which need not be the one shown.
            first, *rest = source.streams
            return ([(f'id:{first.id}', f'Source ({first.describe()})')]
                    + [(f'id:{s.id}', s.describe()) for s in rest])
        sound = source.sound(fmt)
        if fmt in LOSSLESS:
            # A site that does not say: no compressed sound is above 48 kHz.
            ceiling = (sound and sound.rate) or 48001
            rates = [r for r in SAMPLE_RATES if r < ceiling]
            top = f'Source ({sound.describe()})' if sound else 'Source sample rate'
            return [('', top)] + [(str(r), khz(r)) for r in rates]
        # A bitrate past the first one above the original's adds nothing to it.
        kbps = sound.kbps if sound else 0
        ceiling = min([b for b in BITRATES if b >= kbps] or [BITRATES[0]])
        rates = [b for b in BITRATES if not kbps or b <= ceiling]
        top = (f'Highest (source: {sound.describe(rate=False)})' if sound and (sound.codec or kbps)
               else 'Highest · variable bitrate')
        return [('0', top)] + [(str(b), f'{b} kbps') for b in rates]
    if kind == 'gif':
        widest = max([w for w, _ in source.sizes] or [0])
        widths = [w for w in GIF_WIDTHS if not widest or w <= widest] or [GIF_WIDTHS[-1]]
        if gif_width not in widths:
            widths = sorted(set(widths) | {min(gif_width, widest or gif_width)}, reverse=True)
        return [(str(w), f'{w} px wide · {fps} fps') for w in widths]
    size = (f' · {source.sizes[0][0]}×{source.sizes[0][1]}'
            if source.sizes and source.sizes[0][0] else '')
    return [('', f'Full size{size}')]


def remembered(quality: str, container: str) -> tuple:
    """(type, format) from a remembered quality and container - the
    settings', the phone's last choice."""
    quality = quality or 'best'
    if quality == 'gif':
        return 'gif', 'gif'
    if quality.startswith('audio_'):
        return 'audio', quality[len('audio_'):]
    if quality == 'frame':
        return 'image', IMAGE_TYPES[0][0]
    return 'video', container or 'mp4'


def choice(kind: str, fmt: str, quality: str, source: Source | None = None) -> dict:
    """What a download is queued with: the quality and container it always
    had, and what only some choices need - a bitrate, a sample rate, one of
    the source's own sounds, a GIF's width, a picture's type. A sound is
    converted from the very one its quality menu named (Source.sound)."""
    if kind == 'video':
        return {'quality': quality or 'best', 'container': fmt}
    if kind == 'audio':
        chosen = {'quality': f'audio_{fmt}'}
        if quality.startswith('id:'):
            chosen['audio_format'] = quality[3:]
            return chosen
        sound = source.sound(fmt) if source else None
        if sound and sound.id:
            chosen['audio_format'] = sound.id
        if quality and fmt in LOSSLESS:
            chosen['sample_rate'] = int(quality)
        elif quality:
            chosen['audio_quality'] = quality
        return chosen
    if kind == 'gif':
        return {'quality': 'gif', 'gif_width': int(quality or 0)}
    return {'quality': 'frame', 'frame_format': fmt}
