"""Hanami's look on the phone: the suite's colours, type and shapes, in the
form Kivy wants them.

Since 1.5.78 the phone app is drawn as Hanami and the suite's desktop apps
are (Hanami's suitetheme.py): a plain page - white, or #202127 on dark - with
what is read on it in faintly pink panels behind a hairline edge, Hanami's
text and dim greys, buttons as rounded panes rather than Material's pills,
the main one in the suite's pink, and titles in Geist Serif (SERIF). The role
names stay Material's, so the screens read the same; their colours are
Hanami's.

The colours are the suite's blossom pink, as in every suite app - Hanami's
suitetheme.py on the desktop, Homework Hub's dashboard - and never the
wallpaper's, which Android 12 and later would offer. They fill the roles
Android's own apps are drawn in:

- PRIMARY is the pink as words, a line or progress: deep rose #c2255c on
  light, where the pale pink would vanish, and #ffd1dc on dark.
- PRIMARY_CONTAINER is the one main button of a screen: #ffd1dc with #a61e4d
  on it, light or dark, as the suite's buttons are.
- SECONDARY_CONTAINER is what is chosen - chips, segments, rows - and the
  other buttons: a soft pink with the pink as words, as in Homework Hub.
- Surfaces are the suite's cool greys, in steps of tone for what holds things.

Light or dark follows the phone; in the preview, GRABBIT_THEME=light or dark decides.

Everything is worked out once, as this is first imported, and the rest of
the app reads the results as constants.
"""

import logging
import os

from kivy.metrics import dp

from grabbit.tasks import State

log = logging.getLogger(__name__)

# ------------------------------------------------------------- colour maths
def rgba(value: str, alpha: float = 1.0) -> tuple:
    """'#3a86ff' -> (0.23, 0.53, 1.0, alpha)."""
    text = value.lstrip('#')
    if len(text) == 3:
        text = ''.join(c * 2 for c in text)
    red, green, blue = (int(text[i:i + 2], 16) / 255 for i in (0, 2, 4))
    return red, green, blue, alpha


def with_alpha(color, alpha: float) -> tuple:
    return (*color[:3], alpha)


def hex_of(color) -> str:
    return '#' + ''.join(f'{round(max(0.0, min(1.0, c)) * 255):02x}' for c in color[:3])


def _linear(c):
    return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4


def _gamma(c):
    return 12.92 * c if c <= 0.0031308 else 1.055 * c ** (1 / 2.4) - 0.055


_WHITE = (0.95047, 1.0, 1.08883)          # D65


def _lab_f(t):
    return t ** (1 / 3) if t > 216 / 24389 else (24389 / 27 * t + 16) / 116


def _lab_f_inverse(t):
    return t ** 3 if t ** 3 > 216 / 24389 else (116 * t - 16) / (24389 / 27)


def to_lab(color) -> tuple:
    """CIELAB for an sRGB colour: L* is Material's tone, 0 black to 100 white."""
    r, g, b = (_linear(c) for c in color[:3])
    x = 0.4124 * r + 0.3576 * g + 0.1805 * b
    y = 0.2126 * r + 0.7152 * g + 0.0722 * b
    z = 0.0193 * r + 0.1192 * g + 0.9505 * b
    fx, fy, fz = (_lab_f(v / w) for v, w in zip((x, y, z), _WHITE))
    return 116 * fy - 16, 500 * (fx - fy), 200 * (fy - fz)


def _from_lab(lightness, a, b) -> tuple:
    fy = (lightness + 16) / 116
    x, y, z = (_lab_f_inverse(f) * w for f, w in zip((fy + a / 500, fy, fy - b / 200), _WHITE))
    r = 3.2406 * x - 1.5372 * y - 0.4986 * z
    g = -0.9689 * x + 1.8758 * y + 0.0415 * z
    b = 0.0557 * x - 0.2040 * y + 1.0570 * z
    return tuple(_gamma(max(0.0, c)) if c > 0 else c for c in (r, g, b))


def _fits(rgb) -> bool:
    return all(-0.001 <= c <= 1.001 for c in rgb)


def at_tone(tone: float, a: float, b: float) -> tuple:
    """The colour of this tone and hue, as colourful as the screen can show
    it up to the chroma asked for."""
    rgb = _from_lab(tone, a, b)
    if not _fits(rgb):
        low, high = 0.0, 1.0
        for _ in range(24):
            middle = (low + high) / 2
            if _fits(_from_lab(tone, a * middle, b * middle)):
                low = middle
            else:
                high = middle
        rgb = _from_lab(tone, a * low, b * low)
    return (*(max(0.0, min(1.0, c)) for c in rgb), 1.0)


# --------------------------------------------------------------- palettes
class Palette:
    """One hue at every tone from black to white, as Material builds them."""

    def __init__(self, known: dict):
        self.known = known                      # tone -> colour, where it is known exactly
        self._labs = {tone: to_lab(color) for tone, color in known.items()}

    def tone(self, tone: float) -> tuple:
        """Exact at the known tones; between them, the neighbours' hue and
        chroma blended, at exactly this tone."""
        if tone in self.known:
            return self.known[tone]
        below = max(t for t in self.known if t < tone)
        above = min(t for t in self.known if t > tone)
        share = (tone - below) / (above - below)
        _, a1, b1 = self._labs[below]
        _, a2, b2 = self._labs[above]
        return at_tone(tone, a1 + (a2 - a1) * share, b1 + (b2 - b1) * share)


# The palettes beside the pink: Material's lilac for work in progress, and
# green and amber for finished and checking. Surfaces and text are Hanami's
# own colours, below.
def _table(tones: dict) -> Palette:
    return Palette({tone: rgba(value) for tone, value in tones.items()})


_TERTIARY = {
    100: '#ffffff', 99: '#fffbfe', 95: '#f6edff', 90: '#eaddff', 80: '#d0bcff', 70: '#b69df8',
    60: '#9a82db', 50: '#7f67be', 40: '#6750a4', 30: '#4f378b', 20: '#381e72', 10: '#21005d',
    0: '#000000'}
_GREEN = {
    100: '#ffffff', 99: '#f5fff4', 95: '#c6ffc6', 90: '#a6f5a8', 80: '#8ad88d', 70: '#6fbc73',
    60: '#54a159', 50: '#3a863f', 40: '#1c6d26', 30: '#005311', 20: '#003909', 10: '#002203',
    0: '#000000'}
_AMBER = {
    100: '#ffffff', 99: '#fffcf7', 95: '#ffeed8', 90: '#ffddb0', 80: '#fdba54', 70: '#e09f34',
    60: '#c38400', 50: '#a26c00', 40: '#815600', 30: '#624000', 20: '#442b00', 10: '#291800',
    0: '#000000'}


def _phone_is_dark():
    """Whether the phone is set to its dark theme - or None off a phone."""
    try:
        from jnius import JavaClass, JavaStaticMethod, MetaJavaClass, autoclass
    except ImportError:
        return None
    try:
        class Look(JavaClass, metaclass=MetaJavaClass):
            __javaclass__ = 'com/grabbit/downloader/Look'
            night = JavaStaticMethod('(Landroid/app/Activity;)Z')

        return bool(Look.night(autoclass('org.kivy.android.PythonActivity').mActivity))
    except Exception:
        log.exception('could not read whether the phone is dark')
        return True


# Light or dark, as Hanami's Settings > Appearance offers it: following the
# phone, or always one. Saved as the settings' `theme` (the desktop's own
# word for the same choice), and read here before anything is drawn - a
# change takes effect as Grabbit opens again (bootstrap.restart).
MODES = [('system', 'Follow phone'), ('light', 'Light'), ('dark', 'Dark')]


def chosen_mode() -> str:
    try:
        import json
        from grabbit_mobile.paths import data_dir
        with open(data_dir() / 'settings.json', encoding='utf-8') as handle:
            value = json.load(handle).get('theme', 'system')
    except Exception:
        return 'system'
    return value if value in dict(MODES) else 'system'


MODE = chosen_mode()
_night = _phone_is_dark()
if _night is None:
    _night = os.environ.get('GRABBIT_THEME', 'dark') != 'light'
elif MODE != 'system':
    _night = MODE == 'dark'
DARK = _night
_tertiary = _table(_TERTIARY)

# Material's own error colours.
_error = Palette({tone: rgba(value) for tone, value in {
    100: '#ffffff', 99: '#fffbf9', 95: '#fceeee', 90: '#f9dedc', 80: '#f2b8b5', 70: '#ec928e',
    60: '#e46962', 50: '#dc362e', 40: '#b3261e', 30: '#8c1d18', 20: '#601410', 10: '#410e0b',
    0: '#000000'}.items()})
# And two Material has no role for: finished and seeding are green on the
# desktop, and checking is amber.
_green = _table(_GREEN)
_amber = _table(_AMBER)


def _role(palette, light: int, dark: int) -> tuple:
    return palette.tone(dark if DARK else light)


def _pick(light: str, dark: str, alpha: float = 1.0) -> tuple:
    return rgba(dark if DARK else light, alpha)


# ------------------------------------------------------------------ roles
# The suite's pink: ACCENT filled, ON_ACCENT on it, ROSE for the pink as
# words or a line on light. The same three as Hanami's suitetheme.py.
ACCENT = rgba('#ffd1dc')
ON_ACCENT = rgba('#a61e4d')
ROSE = rgba('#c2255c')
# ACCENT as an outline: deeper on white, where the pale pink would vanish
# (suitetheme's Colors.edge).
EDGE = _pick('#ee9fb5', '#ffd1dc')

PRIMARY = ACCENT if DARK else ROSE
ON_PRIMARY = ON_ACCENT if DARK else rgba('#ffffff')
PRIMARY_CONTAINER = ACCENT
ON_PRIMARY_CONTAINER = ON_ACCENT
SECONDARY = PRIMARY
# What is chosen - a row picked out, the graph's download: a deeper blush
# than a panel's, under the pink as words.
SECONDARY_CONTAINER = _pick('#ffe6ec', '#3d2b33')
ON_SECONDARY_CONTAINER = _pick('#a61e4d', '#ffd1dc')
TERTIARY = _role(_tertiary, 40, 80)
TERTIARY_CONTAINER = _role(_tertiary, 90, 30)
ON_TERTIARY_CONTAINER = _role(_tertiary, 10, 90)
ERROR = _pick('#c62828', '#ff8a80')
ON_ERROR = _role(_error, 100, 20)
ERROR_CONTAINER = _role(_error, 90, 30)
ON_ERROR_CONTAINER = _role(_error, 10, 90)

# Hanami's surfaces: the page, and the panels on it (suitetheme's tile) -
# faintly pink on light, a step up from the page on dark. A sheet or a
# dialog is solid and a step further up.
SURFACE = _pick('#ffffff', '#202127')
SURFACE_CONTAINER_LOWEST = _pick('#ffffff', '#1b1c21')
SURFACE_CONTAINER_LOW = _pick('#fffafb', '#26262c')
SURFACE_CONTAINER = _pick('#fff6f8', '#2b2a31')
SURFACE_CONTAINER_HIGH = _pick('#ffffff', '#2f2e35')
SURFACE_CONTAINER_HIGHEST = _pick('#f1e8ea', '#3a3940')
# A panel's hairline edge (suitetheme's border over the tile).
PANEL_EDGE = _pick('#ecdfe3', '#403f45')
# Hanami's text and its dim grey.
ON_SURFACE = _pick('#1d1d22', '#ececf1')
ON_SURFACE_VARIANT = _pick('#6e6e7a', '#9a9aa6')
OUTLINE = _pick('#a9a5ab', '#6c6b74')
OUTLINE_VARIANT = _pick('#e3dfe1', '#403f45')
INVERSE_SURFACE = _pick('#2b2a31', '#ececf1')
INVERSE_ON_SURFACE = _pick('#ececf1', '#202127')
SCRIM = (0.0, 0.0, 0.0, 1.0)

# A segmented choice's track and the chosen one's pane on it - Hanami's
# segmented rows: a sunk grey track, the choice a raised white pane.
TRACK = _pick('#f1e8ea', '#1d1d22')
THUMB = _pick('#ffffff', '#414147')
# Hanami's plain button: a pane with a ring around it, its face lighter at
# the top. And its main one: the pink, from blush at the top to ACCENT.
BUTTON_FACE = (_pick('#ffffff', '#46464c'), _pick('#f7f5f7', '#3c3c42'))
BUTTON_RING = _pick('#e0d9dc', '#55545b')
PINK_FACE = (rgba('#fff8fa'), rgba('#ffe4eb'), rgba('#ffc2d1'))
# A switch's track while off (suitetheme's _pill_switch).
SWITCH_TRACK = (1, 1, 1, 34 / 255) if DARK else (0, 0, 0, 22 / 255)

SUCCESS = _role(_green, 40, 80)
WARNING = _role(_amber, 50, 80)

TRANSPARENT = (0, 0, 0, 0)

# How far a pressed thing is tinted with the colour of what is on it.
PRESSED = 0.10
# What cannot be used just now: its words, and its fill.
DISABLED_TEXT = with_alpha(ON_SURFACE, 0.38)
DISABLED_FILL = with_alpha(ON_SURFACE, 0.12)

STATE_COLORS = {
    State.DOWNLOADING: PRIMARY,
    State.EXTRACTING: PRIMARY,
    State.METADATA: TERTIARY,
    State.PROCESSING: TERTIARY,
    State.SEEDING: SUCCESS,
    State.COMPLETED: SUCCESS,
    State.PAUSED: OUTLINE,
    State.QUEUED: OUTLINE,
    State.CHECKING: WARNING,
    State.ERROR: ERROR,
}


def state_color(state: str, alpha: float = 1.0) -> tuple:
    return with_alpha(STATE_COLORS.get(state, ON_SURFACE_VARIANT), alpha)


# Vercel's Geist Serif (SIL Open Font License, beside this file), Hanami's
# face for titles: the app's name, a page's, a dialog's.
SERIF_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'GeistSerif-Regular.ttf')
# Kivy's name for its default font, which fonts.py makes the phone's own,
# stands in should the file be missing.
SERIF = 'GeistSerif' if os.path.isfile(SERIF_FILE) else 'Roboto'


def register_serif() -> None:
    """Make SERIF a font Kivy knows - before any title is drawn, so as this
    is first imported."""
    if SERIF != 'Roboto':
        from kivy.core.text import LabelBase
        LabelBase.register(SERIF, SERIF_FILE)


register_serif()


# -------------------------------------------------------------- type, shape
# Material's type scale. In dp, as the rest of the app's sizes are, so a
# larger font setting on the phone does not push words out of their rows.
HEADLINE_SMALL = dp(24)
# The app's name and a page's, in SERIF: Hanami's title, a little larger than
# Material's, as a serif face reads smaller.
PAGE_TITLE = dp(26)
TITLE_LARGE = dp(22)
TITLE_MEDIUM = dp(16)
TITLE_SMALL = dp(14)
BODY_LARGE = dp(16)
BODY_MEDIUM = dp(14)
BODY_SMALL = dp(12)
LABEL_LARGE = dp(14)
LABEL_MEDIUM = dp(12)
LABEL_SMALL = dp(11)

# Material's corners, in dp.
EXTRA_SMALL, SMALL, MEDIUM, LARGE, EXTRA_LARGE = 4, 8, 12, 16, 28
