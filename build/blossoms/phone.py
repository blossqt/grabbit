r"""Makes the phone's blossom from the desktop's: one still frame of the weeping cherry, its colours
brought close to the phone's page, and three petals under it for the ones that fall.

    %LOCALAPPDATA%\GrabbitBuild\venv\Scripts\python.exe build\blossoms\phone.py

The phone's words lie over the flower, and it cannot dim under them as the desktop's does. So every
colour here is an opaque one that the dim text still reads against (4.5:1 or better): however the petals
and the flower lie over each other, nothing is stronger than that.

Writes plain RGBA PNGs, so that a native app can use them as they are, into android\\grabbit_mobile\\ui:

    blossom_light.png, blossom_dark.png  250 x 290 art pixels, anchored by their top right corner
    petals_light.png, petals_dark.png    39 x 13: three petals, each in a 13 x 13 square, tip up

build\\leakcheck.py asks for each picture's sha256 to be approved; this prints them.
"""

import hashlib
import json
import os
import struct
import sys
import tempfile
import zlib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / 'android'), str(ROOT / 'app')]
# Kivy comes with the theme's colours: no window of its own, and nothing logged.
for name, value in (('KIVY_NO_ARGS', '1'), ('KIVY_NO_CONSOLELOG', '1'), ('KIVY_NO_FILELOG', '1'),
                    ('KIVY_METRICS_DENSITY', '1'), ('KCFG_GRAPHICS_WINDOW_STATE', 'hidden')):
    os.environ.setdefault(name, value)
os.environ.setdefault('ANDROID_PRIVATE', tempfile.mkdtemp(prefix='grabbit-bloom-'))

from grabbit_mobile.ui import theme  # noqa: E402

SOURCE = ROOT / 'app' / 'grabbit' / 'ui' / 'blossom.bloom'
OUT = ROOT / 'android' / 'grabbit_mobile' / 'ui'

# The strongest the flower may be, as a CIELAB tone: white's is 100, the dark page's (#202127) about 13.
# The dim text reads 4.57:1 on the one and 4.56:1 on the other.
LIGHT_MOST, LIGHT_PAGE = 96.0, 100.0
DARK_MOST, DARK_PAGE = 21.0, 12.9
_FAINTEST = 0.35            # of the way from the page to the most: the art's palest colour
_DARK_CHROMA = 0.45         # at full colour a dark page's flower glows

PETAL = 13                  # art px: the square a petal is drawn in
# Each petal: how wide for its length; the last one is seen from its side.
_SHAPES = ('classic', 'long', 'side')


def read(path):
    """The head of a .bloom file, and its first frame: dark colours, light colours, a byte a pixel."""
    data = Path(path).read_bytes()
    size = struct.unpack_from('<I', data, 4)[0]
    head = json.loads(data[8:8 + size])
    raw = zlib.decompress(data[8 + size:8 + size + head['sizes'][0]])
    count = struct.unpack_from('<H', raw)[0]
    dark = struct.unpack_from(f'<{count}I', raw, 2)
    light = struct.unpack_from(f'<{count}I', raw, 2 + 4 * count)
    return head, dark, light, raw[2 + 8 * count:]


def softened(colours, dark: bool) -> list:
    """The palette brought close to the page: the further a colour was from it, the stronger it stays."""
    page, most = (DARK_PAGE, DARK_MOST) if dark else (LIGHT_PAGE, LIGHT_MOST)
    seen = [(c, theme.to_lab((((c >> 16) & 255) / 255, ((c >> 8) & 255) / 255, (c & 255) / 255)))
            for c in colours]
    far = [abs(lab[0] - page) for c, lab in seen if c >> 24]
    least, span = min(far), max(far) - min(far) or 1.0
    out = []
    for colour, (tone, a, b) in seen:
        if not colour >> 24:
            out.append(0)
            continue
        share = _FAINTEST + (1 - _FAINTEST) * (abs(tone - page) - least) / span
        chroma = _DARK_CHROMA if dark else 1.0
        r, g, bl, _ = theme.at_tone(page + (most - page) * share, a * chroma, b * chroma)
        out.append(0xff000000 | int(r * 255 + 0.5) << 16 | int(g * 255 + 0.5) << 8 | int(bl * 255 + 0.5))
    return out


def _curve(start, a, b, end, steps=12):
    for i in range(1, steps + 1):
        t = i / steps
        yield tuple((1 - t) ** 3 * start[k] + 3 * (1 - t) ** 2 * t * a[k]
                    + 3 * (1 - t) * t * t * b[k] + t ** 3 * end[k] for k in (0, 1))


def outline(shape: str) -> list:
    """A cherry petal one unit long about its middle, the notched tip up (Hanami's petals.py)."""
    if shape == 'side':
        parts = [((-0.48, 0.30), (-0.46, -0.30), (0.16, -0.5)), ((0.02, -0.16), (0.02, 0.18), (0, 0.5))]
    elif shape == 'long':
        parts = [((-0.16, 0.34), (-0.48, -0.02), (-0.38, -0.24)), ((-0.34, -0.36), (-0.24, -0.48), (-0.15, -0.5)),
                 (0, -0.30), (0.15, -0.5),
                 ((0.24, -0.48), (0.34, -0.36), (0.38, -0.24)), ((0.48, -0.02), (0.16, 0.34), (0, 0.5))]
    else:
        parts = [((-0.30, 0.36), (-0.50, 0.02), (-0.40, -0.28)), ((-0.34, -0.42), (-0.22, -0.52), (-0.13, -0.5)),
                 (0, -0.26), (0.13, -0.5),
                 ((0.22, -0.52), (0.34, -0.42), (0.40, -0.28)), ((0.50, 0.02), (0.30, 0.36), (0, 0.5))]
    points = [(0.0, 0.5)]
    for part in parts:
        if isinstance(part[0], tuple):
            points.extend(_curve(points[-1], *part))
        else:
            points.append(part)
    return points


def _inside(x, y, points) -> bool:
    inside = False
    for (x0, y0), (x1, y1) in zip(points, points[1:] + points[:1]):
        if (y0 > y) != (y1 > y) and x < x0 + (y - y0) / (y1 - y0) * (x1 - x0):
            inside = not inside
    return inside


def petals(first: int) -> list:
    """The petals side by side, a byte a pixel: 0, or `first` to `first` + 2, pale at the tip."""
    rows = [bytearray(PETAL * len(_SHAPES)) for _ in range(PETAL)]
    for i, shape in enumerate(_SHAPES):
        points = outline(shape)
        for y in range(PETAL):
            for x in range(PETAL):
                at = ((x + 0.5) / PETAL - 0.5) * 1.04, ((y + 0.5) / PETAL - 0.5) * 1.04
                if _inside(*at, points):
                    rows[y][i * PETAL + x] = first + (0 if at[1] < -0.15 else 1 if at[1] < 0.2 else 2)
    return rows


def png(path, width: int, pixels: list) -> None:
    """Rows of 0xAARRGGBB, top first, as an 8-bit RGBA PNG."""
    def chunk(kind, data):
        return struct.pack('>I', len(data)) + kind + data + struct.pack('>I', zlib.crc32(kind + data))

    rows = b''.join(b'\0' + b''.join(struct.pack('>I', (c << 8 | c >> 24) & 0xffffffff) for c in row)
                    for row in pixels)
    path.write_bytes(b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', struct.pack('>IIBBBBB', width, len(pixels), 8, 6, 0, 0, 0))
                     + chunk(b'IDAT', zlib.compress(rows, 9)) + chunk(b'IEND', b''))
    print(f'{path.name}: {width} x {len(pixels)}, {path.stat().st_size} bytes, '
          f'sha256:{hashlib.sha256(path.read_bytes()).hexdigest()}')


def main():
    head, dark, light, pixels = read(SOURCE)
    width, height = head['width'], head['height']
    left, top, right, foot = head['margins']        # what the desktop's file cut off the drawing
    full = left + width + right
    for name, colours, is_dark, page, most, chroma in (
            ('dark', dark, True, DARK_PAGE, DARK_MOST, 24), ('light', light, False, LIGHT_PAGE, LIGHT_MOST, 40)):
        palette = softened(colours, is_dark)
        art = [[0] * full for _ in range(top)]
        art += [[0] * left + [palette[b] for b in pixels[y * width:(y + 1) * width]] + [0] * right
                for y in range(height)]
        art += [[0] * full for _ in range(foot)]
        png(OUT / f'blossom_{name}.png', full, art)
        # The petals' three tones: the strong end of the bound, so they show as they move.
        tones = [0]
        for share in (0.75, 0.9, 1.0):
            r, g, b, _ = theme.at_tone(page + (most - page) * share, chroma, 2)
            tones.append(0xff000000 | int(r * 255 + 0.5) << 16 | int(g * 255 + 0.5) << 8 | int(b * 255 + 0.5))
        png(OUT / f'petals_{name}.png', PETAL * len(_SHAPES), [[tones[b] for b in row] for row in petals(1)])


if __name__ == '__main__':
    main()
