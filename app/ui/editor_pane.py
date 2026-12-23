"""Code editor: line-number gutter, helper key bar, live syntax highlighting.

Contract (main.py): EditorPane(controller=app)
    load(path, text), get_text(), mark_clean(), file_path, is_dirty
Extras used by other ui modules: undo(), redo(), close_file(), apply_settings(),
open_find(), close_find(), toggle_find(), find_is_open.

Layout (one vertical stack, nothing overlaps):

    [ find / replace bar (hidden until Find is tapped) ]
    [ gutter | CodeEditor (scrolls both ways) ]
    [ selection bar: Select All Copy Cut Paste ]
    [ helper bar: Tab { } ( ) [ ] " ' : (scrolls) | arrows ]

How the pieces work
* CodeEditor is a TextInput that renders each line through core.syntax_highlighter
  (same trick as kivy.extras.highlight.CodeInput, but with our own lexer).
  - A line you just edited is highlighted on its own, instantly.
  - ~0.3 s after you stop typing a worker thread re-lexes the whole text, so
    multi-line strings/comments get fixed; the main thread only swaps in the
    result. Lines longer than LONG_LINE are drawn plain (GPU texture limit).
* The gutter reads the editor's scroll_y / line_height / padding and draws only
  the visible numbers (cached textures), clipped to the text viewport, redrawn
  once per frame before rendering, so it follows scrolling with no lag.
* Scrolling is the TextInput's own (swipe, cursor-follow); horizontal scrolling
  is available while "wrap lines" is off. Safe-area / keyboard padding comes
  from the root layout in main.py (not repeated here).
"""
from __future__ import annotations

import threading
from typing import Dict, List, Optional, Tuple

from kivy.cache import Cache
from kivy.core.clipboard import Clipboard
from kivy.clock import Clock
from kivy.core.text import Label as CoreLabel
from kivy.core.text.markup import MarkupLabel
from kivy.graphics import Color, Rectangle, ScissorPop, ScissorPush, Triangle
from kivy.graphics.texture import Texture
from kivy.metrics import dp, sp
from kivy.uix.boxlayout import BoxLayout
from kivy.uix.gridlayout import GridLayout
from kivy.uix.scrollview import ScrollView
from kivy.uix.textinput import TextInput
from kivy.uix.widget import Widget

from app.core import syntax_highlighter as hl
from app.ui import theme as T
from app.ui.find_bar import FindBar

LONG_LINE = 240          # longer lines are drawn without highlighting
PRIME_MAX_CHARS = 150_000  # highlight synchronously on load below this size
_MISSING = object()

Spans = Tuple[Tuple[int, int, str], ...]


# --------------------------------------------------------------------------- #
# Highlight helpers
# --------------------------------------------------------------------------- #
def _build_map(text: str, lang: Optional[str]) -> Dict[str, Optional[Spans]]:
    """line text -> spans. A line that appears with different spans in different
    places (e.g. inside and outside a docstring) maps to None = re-lex alone."""
    lines = text.split("\n")
    per_line = hl.highlight_lines(text, lang)
    out: Dict[str, Optional[Spans]] = {}
    for line, spans in zip(lines, per_line):
        if not line or len(line) > LONG_LINE:
            continue
        key = tuple(spans)
        prev = out.get(line, _MISSING)
        if prev is _MISSING:
            out[line] = key
        elif prev != key:
            out[line] = None
    return out


def _escape(segment: str, tab_width: int) -> str:
    return hl.escape_markup(segment.replace("\t", " " * tab_width))


def _markup(text: str, spans, tab_width: int) -> str:
    out: List[str] = []
    pos = 0
    for c0, c1, kind in spans:
        if c0 > pos:
            out.append(_escape(text[pos:c0], tab_width))
        out.append("[color=%s]%s[/color]" % (hl.color_hex(kind), _escape(text[c0:c1], tab_width)))
        pos = c1
    if pos < len(text):
        out.append(_escape(text[pos:], tab_width))
    return "".join(out)


# --------------------------------------------------------------------------- #
# The text widget
# --------------------------------------------------------------------------- #
class CodeEditor(TextInput):
    # True: a finger that drags over the text scrolls it and does NOT focus the
    # editor, so the keyboard stays closed. Only a tap focuses it.
    # EditorPane turns this off in Select mode, where dragging selects text.
    hold_keyboard = True

    def __init__(self, **kw):
        # Plain attributes first: Kivy may call our overrides during __init__.
        self._tap = None          # (touch uid, x, y) of a press that may be a tap
        self._hl_lang: Optional[str] = None
        self._hl_map: Dict[str, Optional[Spans]] = {}
        self._hl_version = 0
        self._hl_event = None
        self._hl_plain = False
        self.indent_unit = "    "
        self.auto_indent_on = True
        super().__init__(**kw)

    # ---- keyboard: tap to edit, drag to scroll -----------------------------------
    def on_touch_down(self, touch):
        if (self.hold_keyboard and not self.focus and not self.disabled
                and self.collide_point(*touch.pos)
                and not getattr(touch, "is_mouse_scrolling", False)):
            # Stop Kivy from focusing us on press (that is what opens the keyboard).
            # TextInput still handles the touch, so swiping scrolls as before.
            self._tap = (touch.uid, touch.x, touch.y)
            self.is_focusable = False
            handled = super().on_touch_down(touch)
            self.is_focusable = True
            if self.focus:
                self.focus = False
            return handled
        return super().on_touch_down(touch)

    def on_touch_move(self, touch):
        tap = self._tap
        if tap and touch.uid == tap[0] and (
                abs(touch.x - tap[1]) > dp(12) or abs(touch.y - tap[2]) > dp(12)):
            self._tap = None      # it is a scroll (or a drag), not a tap
        return super().on_touch_move(touch)

    def on_touch_up(self, touch):
        tap = self._tap
        if tap and touch.uid == tap[0]:
            self._tap = None
            if (not self.disabled and self.collide_point(*touch.pos)
                    and abs(touch.x - tap[1]) <= dp(12) and abs(touch.y - tap[2]) <= dp(12)):
                try:
                    self.cursor = self.get_cursor_from_xy(*touch.pos)
                except Exception:
                    pass
                self.focus = True  # the tap: now open the keyboard
        return super().on_touch_up(touch)

    # ---- highlighting -----------------------------------------------------------
    def set_language(self, lang: Optional[str]) -> None:
        self._hl_lang = lang
        self._hl_map = {}
        self._hl_version += 1
        if self._hl_event is not None:
            self._hl_event.cancel()
            self._hl_event = None

    def prime(self, text: str) -> None:
        """Highlight `text` synchronously, before it is assigned (file load)."""
        self._hl_map = _build_map(text, self._hl_lang) if self._hl_lang else {}

    def schedule_highlight(self, delay: float = 0.3) -> None:
        if self._hl_event is not None:
            self._hl_event.cancel()
            self._hl_event = None
        if self._hl_lang:
            self._hl_event = Clock.schedule_once(self._hl_start, delay)

    def _hl_start(self, _dt) -> None:
        self._hl_event = None
        self._hl_version += 1
        threading.Thread(target=self._hl_worker, args=(self.text, self._hl_lang, self._hl_version),
                         daemon=True).start()

    def _hl_worker(self, text: str, lang: Optional[str], version: int) -> None:
        result = _build_map(text, lang)
        Clock.schedule_once(lambda dt: self._hl_apply(result, version), 0)

    def _hl_apply(self, result, version: int) -> None:
        if version != self._hl_version or not self._hl_lang or result == self._hl_map:
            return
        if self.selection_text:  # do not disturb an active selection
            Clock.schedule_once(lambda dt: self._hl_apply(result, version), 0.6)
            return
        self._hl_map = result
        scroll = (self.scroll_x, self.scroll_y)
        cursor = tuple(self.cursor)
        try:
            self._trigger_refresh_text()
        except Exception:
            try:
                self._refresh_text(self.text)
            except Exception:
                return

        def restore(_dt):  # a full refresh can nudge the viewport towards the cursor
            if tuple(self.cursor) == cursor:
                self.scroll_x, self.scroll_y = scroll

        Clock.schedule_once(restore, 0.08)

    def _spans_for(self, text: str):
        spans = self._hl_map.get(text, _MISSING)
        if spans is _MISSING or spans is None:
            return hl.highlight_lines(text, self._hl_lang)[0] if text else ()
        return spans

    # ---- TextInput hooks (same ones kivy.extras.highlight.CodeInput uses) ---------
    def _get_line_options(self):
        kw = dict(super()._get_line_options())
        kw["color"] = T.FG
        if not self._hl_plain:
            kw["markup"] = True
            kw["valign"] = "top"
        return kw

    def _create_line_label(self, text, hint=False):
        text = text.replace("\n", "")
        if hint or not self._hl_lang or len(text) > LONG_LINE:
            self._hl_plain = True
            try:
                return super()._create_line_label(text, hint)
            finally:
                self._hl_plain = False
        markup = _markup(text, self._spans_for(text), self.tab_width)
        kw = self._get_line_options()
        cid = "%s\0%s" % (markup, kw)
        texture = Cache.get("textinput.label", cid)
        if texture is None:
            if not text:
                texture = Texture.create(size=(1, 1))
            else:
                label = MarkupLabel(text=markup, **kw)  # CoreLabel would print the tags
                label.refresh()
                texture = label.texture
            Cache.append("textinput.label", cid, texture)
        return texture

    # ---- editing helpers ------------------------------------------------------------
    def insert_text(self, substring, from_undo=False):
        if (substring == "\n" and not from_undo and self.auto_indent_on
                and not self.do_wrap and not self.readonly):
            try:
                before = self._lines[self.cursor_row][:self.cursor_col]
            except Exception:
                before = ""
            indent = before[:len(before) - len(before.lstrip(" \t"))]
            openers = ("{", "(", "[")
            if self._hl_lang in ("python", "yaml"):
                openers += (":",)
            if before.rstrip().endswith(openers):
                indent += self.indent_unit
            substring = "\n" + indent
        return super().insert_text(substring, from_undo=from_undo)

    def type_text(self, s: str) -> None:
        if self.selection_text:
            self.delete_selection()
        self.insert_text(s)

    def insert_pair(self, opening: str, closing: str) -> None:
        selected = self.selection_text
        if selected:
            self.delete_selection()
            self.insert_text(opening + selected + closing)
        else:
            self.insert_text(opening + closing)
            self.do_cursor_movement("cursor_left")

    def insert_indent(self) -> None:
        selected = self.selection_text
        if selected and "\n" in selected:
            self.delete_selection()
            self.insert_text("\n".join(self.indent_unit + ln for ln in selected.split("\n")))
        else:
            self.type_text(self.indent_unit)


# --------------------------------------------------------------------------- #
# Line-number gutter
# --------------------------------------------------------------------------- #
class Gutter(Widget):
    PAD = dp(8)

    def __init__(self, editor: CodeEditor, **kw):
        super().__init__(size_hint_x=None, width=dp(40), **kw)
        self.ed = editor
        self._tex: Dict[Tuple[int, bool], object] = {}
        self._font_key = None
        self._trigger = Clock.create_trigger(self._draw, -1)  # before the frame renders
        for prop in ("scroll_y", "size", "pos", "font_size", "font_name", "cursor",
                     "text", "padding", "line_height", "do_wrap"):
            try:
                editor.bind(**{prop: self.request})
            except Exception:
                pass
        self.bind(pos=self.request, size=self.request)

    def request(self, *_) -> None:
        self._trigger()

    def _texture(self, num: int, active: bool):
        key = (num, active)
        tex = self._tex.get(key)
        if tex is None:
            if len(self._tex) > 3000:
                self._tex.clear()
            label = CoreLabel(text=str(num), font_name=self.ed.font_name, font_size=self.ed.font_size,
                              color=T.GUTTER_FG_ACTIVE if active else T.GUTTER_FG)
            label.refresh()
            tex = label.texture
            self._tex[key] = tex
        return tex

    @staticmethod
    def _numbers(ed) -> Tuple[List[Optional[int]], int]:
        """Logical line number per visual row (None for wrapped continuations)."""
        flags = getattr(ed, "_lines_flags", None) or []
        rows = len(getattr(ed, "_lines", None) or [])
        nums: List[Optional[int]] = []
        n = 0
        for i in range(rows):
            f = flags[i] if i < len(flags) else 1
            if i == 0 or (f & 1):
                n += 1
                nums.append(n)
            else:
                nums.append(None)
        return nums, max(n, 1)

    def _draw(self, *_) -> None:
        ed = self.ed
        lh = ed.line_height
        dy = lh + ed.line_spacing
        if lh <= 1 or dy <= 1:
            return  # not laid out yet
        key = (ed.font_name, ed.font_size)
        if key != self._font_key:
            self._font_key = key
            self._tex.clear()

        rows = len(getattr(ed, "_lines", None) or []) or 1
        if ed.do_wrap:
            nums, total = self._numbers(ed)
        else:
            nums, total = None, rows

        digits = max(2, len(str(total)))
        want = digits * self._texture(0, False).width + 2 * self.PAD
        if abs(self.width - want) > 0.5:
            self.width = want  # triggers another request through the size binding

        pl, pt, pr, pb = ed.padding
        top = ed.top - pt                 # y of the first row's top edge (scroll_y == 0)
        sy = ed.scroll_y
        view_bottom = ed.y + pb
        k0 = max(0, int(sy // dy) - 1)
        k1 = min(rows, int((top + sy - view_bottom) // dy) + 2)

        if nums is not None:
            active = nums[min(ed.cursor_row, len(nums) - 1)] if nums else 1
        else:
            active = ed.cursor_row + 1

        self.canvas.clear()
        with self.canvas:
            Color(*T.GUTTER)
            Rectangle(pos=self.pos, size=self.size)
            Color(*T.BORDER)
            Rectangle(pos=(self.right - T.M.BORDER, self.y), size=(T.M.BORDER, self.height))
            # clip exactly like the text: only the viewport between the paddings
            ScissorPush(x=int(self.x), y=int(view_bottom), width=int(self.width),
                        height=max(int(ed.height - pt - pb), 0))
            Color(1, 1, 1, 1)
            for k in range(k0, k1):
                num = (k + 1) if nums is None else (nums[k] if k < len(nums) else None)
                if not num:
                    continue
                tex = self._texture(num, num == active)
                y_top = top + sy - k * dy
                Rectangle(texture=tex, size=tex.size,
                          pos=(self.right - self.PAD - tex.width, y_top - lh))
            ScissorPop()


# --------------------------------------------------------------------------- #
# Helper key bar
# --------------------------------------------------------------------------- #
class ArrowButton(T.FlatButton):
    """Cursor key with a drawn triangle (no font glyphs) and hold-to-repeat."""

    REPEAT_DELAY = 0.40
    REPEAT_RATE = 0.06

    def __init__(self, direction: str, action, **kw):
        self._dir = direction
        self._action = action
        self._rep = None
        super().__init__("", None, **kw)
        with self.canvas.after:
            Color(*T.TEXT)
            self._tri = Triangle(points=[0, 0, 0, 0, 0, 0])
        self.bind(pos=self._layout_icon, size=self._layout_icon, state=self._on_state)
        self._layout_icon()

    def _layout_icon(self, *_):
        cx, cy = self.center
        h, w = dp(5), dp(6)
        d = self._dir
        if d == "left":
            pts = [cx + h, cy + w, cx + h, cy - w, cx - h, cy]
        elif d == "right":
            pts = [cx - h, cy + w, cx - h, cy - w, cx + h, cy]
        elif d == "up":
            pts = [cx - w, cy - h, cx + w, cy - h, cx, cy + h]
        else:
            pts = [cx - w, cy + h, cx + w, cy + h, cx, cy - h]
        self._tri.points = pts

    def _on_state(self, _w, state):
        self._cancel()
        if state == "down":
            self._action()
            self._rep = Clock.schedule_once(self._start_repeat, self.REPEAT_DELAY)

    def _start_repeat(self, _dt):
        self._rep = Clock.schedule_interval(lambda dt: self._action(), self.REPEAT_RATE)

    def _cancel(self):
        if self._rep is not None:
            self._rep.cancel()
            self._rep = None


class HelperBar(BoxLayout):
    def __init__(self, pane: "EditorPane", **kw):
        super().__init__(orientation="horizontal", size_hint_y=None, height=T.M.HELPER_H,
                         padding=(dp(4), dp(3)), spacing=dp(6), **kw)
        T.paint(self, T.SURFACE)
        T.edge(self, T.BORDER, "top")
        ed = pane.input
        mono = T.mono_font()

        keys = [
            ("Tab", dp(54), lambda: pane.run(ed.insert_indent)),
            ("{ }", dp(46), lambda: pane.run(ed.insert_pair, "{", "}")),
            ("( )", dp(46), lambda: pane.run(ed.insert_pair, "(", ")")),
            ("[ ]", dp(46), lambda: pane.run(ed.insert_pair, "[", "]")),
            ('" "', dp(46), lambda: pane.run(ed.insert_pair, '"', '"')),
            ("' '", dp(46), lambda: pane.run(ed.insert_pair, "'", "'")),
            (":", dp(38), lambda: pane.run(ed.type_text, ":")),
        ]
        scroller = ScrollView(do_scroll_x=True, do_scroll_y=False, bar_width=0,
                              scroll_type=["content"])
        strip = GridLayout(rows=1, size_hint_x=None, spacing=dp(4))
        strip.bind(minimum_width=strip.setter("width"))
        for text, width, action in keys:
            strip.add_widget(T.FlatButton(text, action, size_hint_x=None, width=width,
                                          font_name=mono, font_size=sp(13)))
        scroller.add_widget(strip)
        self.add_widget(scroller)

        arrows = BoxLayout(size_hint_x=None, width=4 * dp(38) + 3 * dp(2), spacing=dp(2))
        for direction in ("left", "up", "down", "right"):
            move = "cursor_" + direction
            arrows.add_widget(ArrowButton(direction, lambda m=move: pane.run(ed.do_cursor_movement, m),
                                          size_hint_x=None, width=dp(38)))
        self.add_widget(arrows)


# --------------------------------------------------------------------------- #
# Selection bar
# --------------------------------------------------------------------------- #
class SelectionBar(BoxLayout):
    """[Select] [All] [Copy] [Cut] [Paste]

    Select: while on, dragging in the editor selects text instead of scrolling.
    """

    def __init__(self, pane: "EditorPane", **kw):
        super().__init__(orientation="horizontal", size_hint_y=None, height=dp(40),
                         padding=(dp(4), dp(2)), spacing=dp(4), **kw)
        T.paint(self, T.SURFACE)
        T.edge(self, T.BORDER, "top")
        small = sp(12)
        self.btn_mode = T.FlatButton("Select", pane.toggle_select_mode, font_size=small)
        self.add_widget(self.btn_mode)
        for text, action in (("All", pane.select_all), ("Copy", pane.copy_selection),
                             ("Cut", pane.cut_selection), ("Paste", pane.paste_clipboard)):
            self.add_widget(T.FlatButton(text, action, font_size=small))


# --------------------------------------------------------------------------- #
# The pane
# --------------------------------------------------------------------------- #
class EditorPane(BoxLayout):
    def __init__(self, controller=None, **kw):
        super().__init__(orientation="vertical", **kw)
        self.c = controller
        self.file_path: Optional[str] = None
        self.is_dirty = False
        self.language: Optional[str] = None
        self._loading = False
        self._eol = "\n"
        s = controller.settings

        pad = T.M.EDITOR_PAD
        self.input = CodeEditor(
            font_name=T.mono_font(), font_size=sp(s.font_size_sp), do_wrap=bool(s.wrap_lines),
            multiline=True, disabled=True, tab_width=4, padding=[pad, pad, pad, pad],
            background_normal="", background_active="",
            background_disabled_normal="",
            background_color=T.EDITOR_BG, foreground_color=T.WHITE, cursor_color=T.CURSOR,
            cursor_width=dp(2), selection_color=T.SELECTION,
            hint_text="Open a file from the drawer", hint_text_color=T.MUTED)
        # Optional properties: only set what this Kivy version has.
        for name, value in (("scroll_from_swipe", True), ("keyboard_suggestions", False),
                            ("input_type", "text"), ("write_tab", False),
                            ("use_handles", True), ("use_bubble", True)):
            if hasattr(self.input, name):
                setattr(self.input, name, value)
        self.input.bind(text=self._on_text)
        self.select_mode = False
        self._sel = None          # last non-empty selection (start, end)
        self._sel_clear = None
        self.input.bind(selection_text=self._remember_selection)

        self.find_bar = FindBar(self)   # joins this pane only while open (see FindBar)

        row = BoxLayout(orientation="horizontal")
        self.gutter = Gutter(self.input)
        row.add_widget(self.gutter)
        row.add_widget(self.input)
        self.add_widget(row)
        self.select_bar = SelectionBar(self)
        self.add_widget(self.select_bar)
        self.helper = HelperBar(self)
        self.add_widget(self.helper)

        # Hiding the pane (drawer open on a narrow screen) must also drop the keyboard.
        self.bind(disabled=lambda w, v: setattr(self.input, "focus", False) if v else None)

    # ---- contract used by main.py --------------------------------------------------
    def load(self, path: str, text: str) -> None:
        ed = self.input
        self._loading = True
        try:
            self._eol = "\r\n" if "\r\n" in text else "\n"
            if self._eol == "\r\n":
                text = text.replace("\r\n", "\n")
            self.file_path = path
            first_line = text[:200].split("\n", 1)[0]
            self.language = hl.detect_language(path, first_line)
            ed.set_language(self.language)
            ed.indent_unit = "\t" if path.rsplit("/", 1)[-1] == "Makefile" else "    "
            primed = len(text) <= PRIME_MAX_CHARS
            if primed:
                ed.prime(text)
            ed.disabled = False
            ed.text = text
            ed.cursor = (0, 0)
            ed.scroll_x = 0
            ed.scroll_y = 0
            for attr in ("_undo", "_redo"):  # no undo back into the previous file
                if hasattr(ed, attr):
                    setattr(ed, attr, [])
        finally:
            self._loading = False
        self.is_dirty = False
        if not primed:
            ed.schedule_highlight(0.05)
        self.gutter.request()
        self.find_bar.on_file_changed()

    def get_text(self) -> str:
        text = self.input.text
        return text.replace("\n", "\r\n") if self._eol == "\r\n" else text

    def mark_clean(self) -> None:
        self.is_dirty = False
        self._notify()

    # ---- extras -------------------------------------------------------------------------
    def undo(self) -> None:
        if not self.input.disabled:
            self.input.do_undo()

    def redo(self) -> None:
        if not self.input.disabled:
            self.input.do_redo()

    def close_file(self) -> None:
        self._loading = True
        try:
            self.input.set_language(None)
            self.input.text = ""
            self.input.disabled = True
        finally:
            self._loading = False
        self.file_path = None
        self.is_dirty = False
        self.language = None
        self._eol = "\n"
        self.find_bar.close(refocus=False)
        self._notify()

    def apply_settings(self) -> None:
        s = self.c.settings
        self.input.font_size = sp(s.font_size_sp)
        self.input.do_wrap = bool(s.wrap_lines)

    # ---- find / replace ------------------------------------------------------------------
    @property
    def find_is_open(self) -> bool:
        return self.find_bar.is_open

    def open_find(self) -> None:
        if self.input.disabled:
            setter = getattr(self.c, "set_status", None)
            if callable(setter):
                setter("Open a file first")
            return
        seed = self.input.selection_text
        if not seed or "\n" in seed or len(seed) > 200:
            seed = None   # only a short one-line selection becomes the search text
        self.find_bar.open(seed)

    def close_find(self) -> None:
        self.find_bar.close()

    def toggle_find(self) -> None:
        if self.find_bar.is_open:
            self.close_find()
        else:
            self.open_find()

    def run(self, fn, *args) -> None:
        """Helper-bar actions: ignored while no file is open."""
        if not self.input.disabled:
            fn(*args)

    # ---- internals ----------------------------------------------------------------------
    def _notify(self) -> None:
        if self.c is not None:
            self.c.refresh_title()

    def _on_text(self, *_) -> None:
        self._sel = None
        if self._loading or not self.file_path:
            return
        if not self.is_dirty:
            self.is_dirty = True
            self._notify()
        self.input.schedule_highlight()

    # ---- selection ------------------------------------------------------------------------
    def _status(self, text: str) -> None:
        setter = getattr(self.c, "set_status", None)
        if callable(setter):
            setter(text)

    def _ready(self) -> bool:
        if self.input.disabled:
            self._status("Open a file first")
            return False
        return True

    def _remember_selection(self, _w, value) -> None:
        # Tapping a button can drop the editor's selection before the button
        # fires, so keep the last selection for a moment.
        if self._sel_clear is not None:
            self._sel_clear.cancel()
            self._sel_clear = None
        if value:
            ed = self.input
            a, b = sorted((int(ed.selection_from), int(ed.selection_to)))
            if b > a:
                self._sel = (a, b)
        else:
            self._sel_clear = Clock.schedule_once(lambda dt: setattr(self, "_sel", None), 0.6)

    def _range(self) -> Optional[Tuple[int, int]]:
        ed = self.input
        if ed.selection_text:
            a, b = sorted((int(ed.selection_from), int(ed.selection_to)))
            if b > a:
                return a, b
        if self._sel and self._sel[1] <= len(ed.text):
            return self._sel
        return None

    def _refocus(self, reselect: Optional[Tuple[int, int]] = None) -> None:
        ed = self.input

        def focus(_dt):
            ed.focus = True
            if reselect:
                Clock.schedule_once(lambda dt: self._reselect(reselect), 0.08)

        Clock.schedule_once(focus, 0.05)

    def _reselect(self, rng: Tuple[int, int]) -> None:
        ed = self.input
        a, b = rng
        if b <= len(ed.text):
            ed.cursor = ed.get_cursor_from_index(b)
            ed.select_text(a, b)

    def toggle_select_mode(self) -> None:
        if not self._ready():
            return
        self.select_mode = not self.select_mode
        # With swipe-scrolling off, dragging a finger selects text.
        if hasattr(self.input, "scroll_from_swipe"):
            self.input.scroll_from_swipe = not self.select_mode
        self.input.hold_keyboard = not self.select_mode
        self.select_bar.btn_mode.set_active(self.select_mode)
        self._status("Select mode: drag to select. Tap Select again to scroll"
                     if self.select_mode else "Scroll mode")

    def select_all(self) -> None:
        if not self._ready():
            return
        ed = self.input
        ed.focus = True
        Clock.schedule_once(lambda dt: ed.select_all(), 0.08)

    def copy_selection(self) -> None:
        if not self._ready():
            return
        rng = self._range()
        if not rng:
            self._status("Select some text first")
            return
        Clipboard.copy(self.input.text[rng[0]:rng[1]])
        self._status("Copied %d characters" % (rng[1] - rng[0]))
        self._refocus(rng)

    def cut_selection(self) -> None:
        if not self._ready():
            return
        rng = self._range()
        if not rng:
            self._status("Select some text first")
            return
        ed = self.input
        Clipboard.copy(ed.text[rng[0]:rng[1]])
        ed.select_text(*rng)
        ed.delete_selection()
        self._status("Cut %d characters" % (rng[1] - rng[0]))
        self._refocus()

    def paste_clipboard(self) -> None:
        if not self._ready():
            return
        text = (Clipboard.paste() or "").replace("\r\n", "\n")
        if not text:
            self._status("Clipboard is empty")
            return
        ed = self.input
        rng = self._range()
        if rng:  # pasting over a selection replaces it
            ed.select_text(*rng)
            ed.delete_selection()
        ed.insert_text(text)
        self._refocus()