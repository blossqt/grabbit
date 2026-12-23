"""A ScrollView whose taps feel like Android's.

Kivy keeps a touch in a list until it knows whether it is a scroll, which
leaves three things to put right: nothing looks pressed until then; a finger
lifting sooner reaches what only listens for on_touch_up (a download's card)
a fifth of a second late; and the tap that stops a flung list also presses
whatever it lands on.
"""

from kivy.clock import Clock
from kivy.core.window import Window
from kivy.metrics import dp
from kivy.uix.behaviors import ButtonBehavior
from kivy.uix.scrollview import ScrollView

from .motion import Ripple

# How long a finger rests before what is under it shows as pressed: long
# enough that a flick shows nothing. Android's own wait is 100ms.
PRESS_DELAY = 0.08
# A list moving faster than this, a second, is being stopped by the touch,
# not tapped.
MOVING = dp(40)


def _pressable(widget, x, y):
    """The deepest thing a tap at this window position would press."""
    for child in widget.children:
        found = _pressable(child, x, y)
        if found is not None:
            return found
    if isinstance(widget, ButtonBehavior) or isinstance(getattr(widget, 'ripple', None), Ripple):
        if widget.collide_point(*widget.to_widget(x, y)):
            return widget
    return None


class TouchScroll(ScrollView):
    """A ScrollView whose taps are not held back."""

    def on_scroll_start(self, touch, check_children=True):
        if check_children and not touch.is_mouse_scrolling:
            # A second finger takes Kivy's one note of which touch it holds,
            # and the first one's tap with it: hand that one on first.
            self._hand_over()
            if self.collide_point(*touch.pos) and self._moving():
                touch.ud['grabbit.stopping'] = True
        uid = self._get_uid()
        had = uid in touch.ud
        result = super().on_scroll_start(touch, check_children)
        if not had and uid in touch.ud:
            if touch.ud.get('grabbit.stopping'):
                touch.ud[uid]['user_stopped'] = True
            else:
                Clock.schedule_once(lambda _: self._show_press(touch), PRESS_DELAY)
        return result

    def on_scroll_move(self, touch):
        result = super().on_scroll_move(touch)
        ud = touch.ud.get(self._get_uid())
        if ud is not None and (ud['mode'] == 'scroll' or self._wandered(touch)):
            self._hide_press(touch)
        return result

    def on_scroll_stop(self, touch, check_children=True):
        ud = touch.ud.get(self._get_uid())
        if ud is not None and ud['mode'] == 'unknown' and self._wandered(touch):
            # A swipe this list does not follow - up a sideways strip - is no tap.
            ud['user_stopped'] = True
        result = super().on_scroll_stop(touch, check_children)
        ud = touch.ud.get(self._get_uid())
        if ud is not None and ud['mode'] == 'unknown':
            # Before this frame is drawn, and after whatever grabbed the touch
            # has had its release.
            Clock.schedule_once(lambda _: self._finish(touch), -1)
        return result

    def _do_touch_up(self, touch, *largs):
        """Kivy asks for this a fifth of a second after a tap: _finish has
        done it already."""

    def _finish(self, touch):
        super()._do_touch_up(touch)
        self._hide_press(touch)

    def _wandered(self, touch) -> bool:
        return max(abs(touch.sx - touch.osx) * Window.width,
                   abs(touch.sy - touch.osy) * Window.height) > self.scroll_distance

    def _moving(self) -> bool:
        return any(allowed and effect is not None and abs(effect.velocity) > MOVING
                   for allowed, effect in ((self.do_scroll_x, self.effect_x),
                                           (self.do_scroll_y, self.effect_y)))

    def _hand_over(self):
        """Give a touch still being made up our mind about to what is under it."""
        touch = self._touch
        ud = touch.ud.get(self._get_uid()) if touch else None
        if ud is not None and ud['mode'] == 'unknown' and not ud['user_stopped']:
            ud['frames'] = Clock.frames - 3         # Kivy's wait for three frames
            self._change_touch_mode()

    def _show_press(self, touch):
        ud = touch.ud.get(self._get_uid())
        # Lifted, scrolling, or handed on already, which shows it itself.
        if (ud is None or self._touch is not touch or touch.time_end != -1
                or ud['mode'] != 'unknown' or ud['user_stopped'] or self._wandered(touch)
                or not self._viewport):
            return
        x, y = touch.sx * Window.width, touch.sy * Window.height
        widget = _pressable(self._viewport, x, y)
        if widget is None or widget.disabled:
            return
        # A row's name is a button with nothing to show: the row shows for it.
        while widget is not self._viewport and not isinstance(getattr(widget, 'ripple', None), Ripple):
            widget = widget.parent
        effect = getattr(widget, 'ripple', None)
        # Not one another finger is holding: that one is its to end.
        if isinstance(effect, Ripple) and not effect._pressed:
            effect.press(widget.to_widget(x, y))
            touch.ud['grabbit.pressed'] = effect

    def simulate_touch_down(self, touch):
        """Kivy handing the touch on. What was shown as pressed may have moved
        from under the finger by now, and would then never hear it lift."""
        effect = touch.ud.get('grabbit.pressed')
        if effect is not None:
            effect.claimed = False
        result = super().simulate_touch_down(touch)
        if effect is not None and not effect.claimed:
            self._hide_press(touch)
        return result

    def _hide_press(self, touch):
        effect = touch.ud.pop('grabbit.pressed', None)
        if effect is not None:
            effect.release()
