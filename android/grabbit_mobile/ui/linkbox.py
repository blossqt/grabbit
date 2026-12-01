"""The box a link is pasted into: Android's own text field, laid over the app.

Kivy draws its text boxes itself, and with them its own long-press bubble -
nothing like the menu every other app on the phone shows. So on a phone this
box is a real Android EditText, placed over the space the layout keeps for it:
holding it brings up Android's own Cut, Copy, Paste and Select all, with its
selection handles and the keyboard's clipboard - the stock behaviour, rather
than an imitation of it.

Android draws its views above the surface Kivy draws on, a frame or two behind
it, and nothing Kivy draws can pass over them. So the field is hidden while
anything is over the main screen (a page, a sheet, a dialog), and Kivy draws
what it held in its place, under whatever is opening - the link stays where it
was and is covered like everything around it. And the keyboard's focus goes back to Kivy's
surface whenever the field is done with: a Back press that reached Android
while the field held focus would close the whole app, not the page open in it.
Off a phone - the desktop preview - a Kivy TextInput stands in, so the layout
and the checks run the same way there.
"""

import logging

from kivy.clock import Clock
from kivy.core.window import Window
from kivy.core.text import Label as CoreLabel
from kivy.graphics import Color, Line, Rectangle, RoundedRectangle
from kivy.metrics import dp
from kivy.properties import StringProperty
from kivy.uix.boxlayout import BoxLayout
from kivy.uix.modalview import ModalView
from kivy.uix.textinput import TextInput

from ..bootstrap import public_class
from . import theme
from .widgets import HAIRLINE

log = logging.getLogger(__name__)

# android.view.View's values for these, which Android keeps fixed: reading them
# through pyjnius would mean reading all of View first.
VISIBLE, GONE = 0, 8

# Either side of the words in the box.
SIDE = dp(20)
RADIUS = dp(12)         # the box's corners, as a button's (widgets.BUTTON_RADIUS)
# How long Kivy's copy of the words stays once Android has been told to show
# the field, where Android cannot say when it has drawn it (no Choreographer).
HANDOVER = 0.07
# The longest Kivy's copy waits for Android to say it has drawn the field: an
# app put away meanwhile draws nothing.
HANDOVER_MOST = 0.5


def _android():
    """The pieces needed for a native field, or None off a phone."""
    try:
        from android.runnable import run_on_ui_thread
        from jnius import PythonJavaClass, autoclass, java_method
    except ImportError:
        return None
    return run_on_ui_thread, PythonJavaClass, autoclass, java_method


class LinkBox(BoxLayout):
    """`text` follows what is in the box; on_submit is the keyboard's Go."""

    text = StringProperty('')
    __events__ = ('on_submit',)

    def __init__(self, hint='Paste a link', **kwargs):
        super().__init__(**kwargs)
        self.hint = hint
        # A panel, as Hanami's text boxes are: the panels' blush, rounded,
        # with their hairline edge.
        with self.canvas.before:
            Color(*theme.SURFACE_CONTAINER)
            self._fill = RoundedRectangle()
            Color(*theme.PANEL_EDGE)
            self._edge = Line(width=HAIRLINE)
        with self.canvas:
            self._copy_color = Color(*theme.TRANSPARENT)
            self._copy = Rectangle()
        self._copied = False            # Kivy is drawing what the field holds
        self._scrolled = 0
        self.bind(pos=self._redraw, size=self._redraw, text=self._draw_copy)
        pieces = _android()
        self.native = _NativeField(self, *pieces) if pieces else None
        if self.native is None:
            self._stand_in()

    def on_submit(self):
        pass

    def _redraw(self, *_):
        self._fill.pos = self.pos
        self._fill.size = self.size
        self._fill.radius = [RADIUS]
        self._edge.rounded_rectangle = (self.x, self.y, self.width, self.height, RADIUS)
        self._draw_copy()

    def copy_field(self, scrolled: int):
        """Draw what the field holds, as far along as it is scrolled."""
        self._copied, self._scrolled = True, scrolled
        self._draw_copy()

    def drop_copy(self):
        self._copied = False
        self._copy_color.rgba = theme.TRANSPARENT
        self._copy.texture = None

    def _draw_copy(self, *_):
        if not self._copied:
            return
        label = CoreLabel(text=self.text or self.hint, font_size=theme.BODY_LARGE)
        label.refresh()
        words = label.texture
        room = max(1, self.width - 2 * SIDE)
        along = min(max(0, self._scrolled if self.text else 0), max(0, words.width - room))
        width = min(room, words.width - along)
        self._copy.texture = words.get_region(along, 0, width, words.height)
        self._copy.size = (width, words.height)
        self._copy.pos = (self.x + SIDE, self.center_y - words.height / 2)
        self._copy_color.rgba = theme.ON_SURFACE if self.text else theme.ON_SURFACE_VARIANT

    def _stand_in(self):
        field = TextInput(hint_text=self.hint, multiline=False, background_normal='',
                          background_active='', background_color=theme.TRANSPARENT,
                          foreground_color=theme.ON_SURFACE,
                          hint_text_color=theme.ON_SURFACE_VARIANT,
                          cursor_color=theme.PRIMARY, font_size=theme.BODY_LARGE,
                          padding=[dp(20), dp(17)])
        field.bind(text=lambda _, value: setattr(self, 'text', value),
                   on_text_validate=lambda *_: self.dispatch('on_submit'))
        self.bind(text=lambda _, value: setattr(field, 'text', value)
                  if field.text != value else None)
        self.stand_in = field
        self.add_widget(field)

    def ready(self):
        """The app is on screen: Android's field can be made.

        It is made on Android's UI thread, which is also where the splash
        screen is taken down - made any sooner, it would keep the splash up
        until it was done (main.py calls this just after the splash goes).
        And not while something covers the main screen: a link shared to open
        the app opens its page at once, and the field would only be hidden
        behind it, slowing the page down as it appeared.
        """
        if self.native is not None:
            self.native.wanted = True
            self.native.follow()

    def set_text(self, value: str):
        self.text = value
        if self.native is not None:
            self.native.set_text(value)

    def unfocus(self):
        """Put the keyboard away, as a tap on Download should."""
        if self.native is not None:
            self.native.unfocus()
        else:
            self.stand_in.focus = False


def _chars(text: str):
    """Text as Android's views take it. pyjnius turns a Python str into a
    Java String, but not into the CharSequence setText and setHint ask for."""
    from jnius import cast
    return cast('java.lang.CharSequence', public_class('java.lang.String')(text))


class _NativeField:
    """The EditText itself, and keeping it where the layout wants it."""

    def __init__(self, box, run_on_ui_thread, PythonJavaClass, autoclass, java_method):
        self.box = box
        self.view = None
        self.visible = True
        self.wanted = False         # set by LinkBox.ready()
        self._making = False
        self._placed = None
        self._copy_going = None         # the end of the handover to the field
        self._handback = 0              # which handover to the field is the current one
        self._ui = run_on_ui_thread
        self._autoclass = autoclass
        # Read once, on Android's thread, as soon as the field is made: read the
        # first time the keyboard is put away, pyjnius takes most of a second over
        # them on a phone, and the field stays over the page opening meanwhile.
        self._keyboards = None          # InputMethodManager
        self._sdl = None                # the view Kivy draws on
        self._choreographer = None      # Android's frame clock, for the handover

        class Watcher(PythonJavaClass):
            __javainterfaces__ = ['android/text/TextWatcher']

            @java_method('(Ljava/lang/CharSequence;III)V')
            def beforeTextChanged(self, text, start, count, after):
                pass

            @java_method('(Ljava/lang/CharSequence;III)V')
            def onTextChanged(self, text, start, before, count):
                pass

            @java_method('(Landroid/text/Editable;)V')
            def afterTextChanged(self, editable):
                value = editable.toString()
                Clock.schedule_once(lambda _: box.text != value and setattr(box, 'text', value))

        class Actions(PythonJavaClass):
            __javainterfaces__ = ['android/widget/TextView$OnEditorActionListener']

            @java_method('(Landroid/widget/TextView;ILandroid/view/KeyEvent;)Z')
            def onEditorAction(self, view, action, event):
                # The keyboard's Go comes once, with no event; a real Enter key
                # comes as a press and a release - act on the press alone.
                if event is None or event.getAction() == 0:
                    Clock.schedule_once(lambda _: box.dispatch('on_submit'))
                return True

        field = self

        class Keys(PythonJavaClass):
            __javainterfaces__ = ['android/view/View$OnKeyListener']

            @java_method('(Landroid/view/View;ILandroid/view/KeyEvent;)Z')
            def onKey(self, view, code, event):
                # Back with no keyboard left to close is Kivy's to handle, as
                # it is when the box is not in use - never Android's, which
                # would finish the activity.
                if code != 4:                                  # KEYCODE_BACK
                    return False
                surface = field._surface()
                view.clearFocus()
                if surface is not None:
                    surface.requestFocus()
                    surface.dispatchKeyEvent(event)
                return True

        class Drawn(PythonJavaClass):
            __javainterfaces__ = ['android/view/Choreographer$FrameCallback']

            @java_method('(J)V')
            def doFrame(self, nanos):
                # Called as Android's frame begins, before its views are drawn:
                # the field shown just before is drawn in this frame, so Kivy
                # draws its next frame without its copy.
                token = field._handing
                Clock.schedule_once(lambda _: field._drop_copy(token))

        # Held here: a listener Java still calls must not be collected.
        self._watcher, self._actions, self._keys = Watcher(), Actions(), Keys()
        self._drawn = Drawn()
        self._handing = 0
        # In the frame the layout changes, so the field is told as Kivy draws it.
        self._place_later = Clock.create_trigger(lambda _: self._place(), -1)
        box.bind(pos=self._place_later, size=self._place_later)
        Window.bind(size=self._place_later)
        # The moment anything opens or goes, rather than whenever follow next looks.
        Window.fbind('children', self._follow_cover)
        Clock.schedule_interval(lambda _: self.follow(), 0.15)

    def create(self):
        autoclass = self._autoclass
        box = self.box

        @self._ui
        def make():
            try:
                activity = autoclass('org.kivy.android.PythonActivity').mActivity
                Color = public_class('android.graphics.Color')
                EditorInfo = public_class('android.view.inputmethod.EditorInfo')
                InputType = public_class('android.text.InputType')
                # The device's own theme, dark or light as the app is, so the
                # menu, the handles and the cursor look exactly as they do in
                # any other app here. Looked up by name: android.R.style would
                # have pyjnius read all of Android's styles to find the one.
                style = activity.getResources().getIdentifier(
                    'Theme.DeviceDefault' if theme.DARK else 'Theme.DeviceDefault.Light',
                    'style', 'android')
                themed = public_class('android.view.ContextThemeWrapper')(activity, style)
                edit = public_class('android.widget.EditText')(themed)
                edit.setSingleLine(True)
                edit.setHint(_chars(box.hint))
                edit.setTextColor(Color.parseColor(theme.hex_of(theme.ON_SURFACE)))
                edit.setHintTextColor(Color.parseColor(theme.hex_of(theme.ON_SURFACE_VARIANT)))
                edit.setBackgroundColor(Color.TRANSPARENT)      # Kivy draws the box
                edit.setTextSize(1, 16.0)                        # 16dp, Material's body large
                edit.setPadding(int(dp(20)), 0, int(dp(20)), 0)
                edit.setGravity(public_class('android.view.Gravity').CENTER_VERTICAL)
                edit.setInputType(InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_URI)
                edit.setImeOptions(EditorInfo.IME_ACTION_GO | EditorInfo.IME_FLAG_NO_EXTRACT_UI)
                edit.addTextChangedListener(self._watcher)
                edit.setOnEditorActionListener(self._actions)
                edit.setOnKeyListener(self._keys)
                # Over SDL's surface, in the window's content frame beside it.
                # Asking for SDL's own layout to put it in would hand pyjnius
                # a ViewGroup to read in full.
                activity.addContentView(edit, self._params())
                self.view = edit
            except Exception:
                log.exception('could not make the link box')

        @self._ui
        def prepare():
            """After the field is up: what hiding and showing it will need."""
            from jnius import cast
            try:
                self._choreographer = public_class('android.view.Choreographer').getInstance()
            except Exception:
                log.exception('no frame clock for the link box')
            try:
                # Their public side only, as public_class reads them; pyjnius then
                # wraps what getSurface and cast return with these.
                public_class('org.libsdl.app.SDLSurface')
                self._sdl = autoclass('org.kivy.android.PythonActivity').getSurface()
            except Exception:
                log.exception('could not find the surface Kivy draws on')
            try:
                manager = public_class('android.view.inputmethod.InputMethodManager')
                service = autoclass('org.kivy.android.PythonActivity').mActivity \
                    .getSystemService('input_method')
                self._keyboards = cast(manager, service)
            except Exception:
                log.exception('could not reach the keyboard service')
        make()
        prepare()

    def _params(self):
        """Where the box is, in the content frame's pixels: Kivy measures
        from the bottom of the surface, Android from its top."""
        box = self.box
        x, y = box.to_window(box.x, box.y)
        params = public_class('android.widget.FrameLayout$LayoutParams')(
            max(1, int(box.width)), max(1, int(box.height)))
        params.leftMargin = int(x)
        params.topMargin = int(Window.height - (y + box.height))
        return params

    def _place(self):
        if self.view is None:
            return
        box = self.box
        self._placed = (*box.to_window(box.x, box.y), box.width, box.height, Window.height)
        params = self._params()
        view = self.view

        @self._ui
        def place():
            view.setLayoutParams(params)
        place()

    def follow(self):
        """Out of the way while something covers the main screen - and where
        the layout last put the box, which may have moved before Android had
        made the field to move. Made, once wanted, when nothing covers it."""
        box = self.box
        if self.view is None:
            if self.wanted and not self._covered() and not self._making:
                self._making = True
                self.create()
            return
        if self._placed != (*box.to_window(box.x, box.y), box.width, box.height, Window.height):
            self._place()
        self._follow_cover()

    @staticmethod
    def _covered() -> bool:
        return any(isinstance(child, ModalView) for child in Window.children)

    def _follow_cover(self, *_):
        """Hand the words over to Kivy as something opens, and back as it goes.

        Going, Kivy draws them first and the field goes once that frame is out,
        so the link is never missing from the box. Coming back, the field is
        shown and Kivy's copy stays until the field has had time to be drawn."""
        covered = self._covered()
        view = self.view
        if view is None or covered == (not self.visible):
            return
        self.visible = not covered
        self._handback += 1             # a handover still under way is over
        if self._copy_going is not None:
            self._copy_going.cancel()
            self._copy_going = None
        if not covered:
            token = self._handback
            self._show_field(view, True, token)
            # Kivy's copy goes when Android has drawn the field, not a set time
            # after: sooner, both show for a moment, one never quite on the
            # other; later, the box is empty for a moment.
            self._copy_going = Clock.schedule_once(
                lambda _: self._drop_copy(token),
                HANDOVER if self._choreographer is None else HANDOVER_MOST)
            return
        try:
            scrolled = view.getScrollX()
        except Exception:
            scrolled = 0
        self.box.copy_field(scrolled)

        def drawn(*_):
            Window.unbind(on_flip=drawn)
            if not self.visible:
                self._show_field(view, False)
        Window.bind(on_flip=drawn)

    def _show_field(self, view, shown: bool, token: int = 0):
        @self._ui
        def show():
            view.setVisibility(VISIBLE if shown else GONE)
            if not shown:
                # Hidden first, so the focus it gives up cannot land back on it.
                self._drop_keyboard(view)
            elif self._choreographer is not None:
                self._handing = token
                try:
                    self._choreographer.postFrameCallback(self._drawn)
                except Exception:
                    log.exception('could not wait for the link box to be drawn')
        show()

    def _drop_copy(self, token: int):
        """Kivy's copy goes, if this handover to the field is still the current one."""
        if token != self._handback or not self.visible:
            return
        if self._copy_going is not None:
            self._copy_going.cancel()
            self._copy_going = None
        self.box.drop_copy()

    def _surface(self):
        """The view SDL draws Kivy on, which should hold focus by default."""
        if self._sdl is not None:
            return self._sdl
        try:
            return self._autoclass('org.kivy.android.PythonActivity').getSurface()
        except Exception:
            return None

    def _drop_keyboard(self, view):
        """On Android's thread: no keyboard, and focus back with Kivy."""
        try:
            keyboards = self._keyboards
            if keyboards is None:
                from jnius import cast
                service = self._autoclass('org.kivy.android.PythonActivity').mActivity \
                    .getSystemService('input_method')
                keyboards = cast('android.view.inputmethod.InputMethodManager', service)
            keyboards.hideSoftInputFromWindow(view.getWindowToken(), 0)
            view.clearFocus()
            surface = self._surface()
            if surface is not None:
                surface.requestFocus()
        except Exception:
            log.exception('could not put the keyboard away')

    def set_text(self, value: str):
        view = self.view
        if view is None:
            return

        text = _chars(value)

        @self._ui
        def write():
            view.setText(text)
        write()

    def unfocus(self):
        view = self.view
        if view is None:
            return

        @self._ui
        def drop():
            self._drop_keyboard(view)
        drop()
