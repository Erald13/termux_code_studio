"""IDE theme for Termux Code Studio: palette, metrics and small widget helpers.

Every app/ui/* module imports this as ``T``. Colours are Kivy-style RGBA float
tuples. Syntax colours come from core.syntax_highlighter, so the editor, the
markup output and the canvas colours cannot drift apart.

Safe-area / keyboard padding is applied ONCE, on the root layout in main.py
(system bars + cutout + IME). The ui modules are plain in-flow widgets inside
that padded stack - they never add the insets a second time and never overlay
each other.
"""
from __future__ import annotations

import os
from typing import Dict, Optional, Sequence, Tuple

from kivy import kivy_data_dir
from kivy.core.text import Label as CoreLabel
from kivy.core.text import LabelBase
from kivy.graphics import Color, Ellipse, Rectangle
from kivy.metrics import dp, sp
from kivy.uix.button import Button
from kivy.uix.label import Label
from kivy.uix.textinput import TextInput
from kivy.uix.widget import Widget

from app.config import settings as cfg
from app.core import syntax_highlighter as hl

RGBA = Tuple[float, float, float, float]


def rgba(hex_color: str, alpha: float = 1.0) -> RGBA:
    h = hex_color.lstrip("#")
    return (int(h[0:2], 16) / 255.0, int(h[2:4], 16) / 255.0, int(h[4:6], 16) / 255.0, alpha)


def with_alpha(color: Sequence[float], alpha: float) -> RGBA:
    return (color[0], color[1], color[2], alpha)


# --------------------------------------------------------------------------- #
# Palette (deep slate chrome, One Dark editor)
# --------------------------------------------------------------------------- #
BG = rgba("#16181d")            # app background (matches main.py)
SURFACE = rgba("#20232b")       # bars, drawer, sheet
SURFACE2 = rgba("#2d313c")      # buttons, inputs
SURFACE3 = rgba("#3b4152")      # pressed buttons
EDITOR_BG = rgba(hl.BACKGROUND)
GUTTER = rgba("#21252b")
GUTTER_FG = rgba(hl.LINE_NUMBER)
GUTTER_FG_ACTIVE = rgba("#abb2bf")
BORDER = rgba("#3a3f4b")
ACCENT = rgba("#4ca6f2")
ACCENT_HI = rgba("#7cc0f7")
ACCENT_FG = rgba("#0f1115")     # text on accent buttons
TEXT = rgba("#e0e6ed")
FG = rgba(hl.FOREGROUND)        # default code colour
MUTED = rgba("#949ead")
ERR = rgba("#b22929")
ERR_HI = rgba("#d03a3a")
ERR_TEXT = rgba("#e06c75")      # error text on dark surfaces
OK = rgba(hl.THEME["string"])
WARN = rgba("#e5a14a")
DIRTY = WARN                    # unsaved dot
CURSOR = rgba(hl.CURSOR)
SELECTION = rgba("#528bff", 0.35)
WHITE = (1.0, 1.0, 1.0, 1.0)
TRANSPARENT = (0.0, 0.0, 0.0, 0.0)

SYNTAX: Dict[str, RGBA] = {kind: rgba(value) for kind, value in hl.THEME.items()}


def syntax_color(kind: str) -> RGBA:
    return SYNTAX.get(kind, FG)


# --------------------------------------------------------------------------- #
# Metrics (pixels, already dp/sp scaled)
# --------------------------------------------------------------------------- #
class M:
    TOPBAR_H = dp(46)
    ROW_H = dp(42)
    BTN_H = dp(38)
    INPUT_H = dp(40)
    HELPER_H = dp(42)
    BORDER = max(1.0, dp(1))
    PAD = dp(8)
    GAP = dp(4)
    EDITOR_PAD = dp(8)
    FONT_UI = sp(13)
    FONT_SMALL = sp(11)


# --------------------------------------------------------------------------- #
# Monospace font + metrics
# --------------------------------------------------------------------------- #
_mono_name: Optional[str] = None
_cw_cache: Dict[Tuple[str, float], float] = {}


def mono_font() -> str:
    """JetBrains Mono if the bundled file is real, else Kivy's Roboto Mono /
    Droid Sans Mono, else Roboto. (An empty placeholder .ttf is ignored.)"""
    global _mono_name
    if _mono_name:
        return _mono_name
    name = "Roboto"
    try:
        if os.path.isfile(cfg.FONT_FILE) and os.path.getsize(cfg.FONT_FILE) > 4096:
            LabelBase.register(name=cfg.FONT_NAME, fn_regular=cfg.FONT_FILE)
            name = cfg.FONT_NAME
    except Exception:
        name = "Roboto"
    if name == "Roboto":
        for fname in ("RobotoMono-Regular.ttf", "DroidSansMono.ttf"):
            path = os.path.join(kivy_data_dir, "fonts", fname)
            if os.path.isfile(path):
                try:
                    LabelBase.register(name="TCSMono", fn_regular=path)
                    name = "TCSMono"
                    break
                except Exception:
                    continue
    _mono_name = name
    return name


def char_width(font_name: str, font_size_px: float) -> float:
    """Advance width of one glyph ('0') in pixels."""
    key = (font_name, float(font_size_px))
    width = _cw_cache.get(key)
    if width is None:
        label = CoreLabel(font_name=font_name, font_size=font_size_px)
        width = float(label.get_extents("0")[0] or font_size_px * 0.6)
        _cw_cache[key] = width
    return width


# --------------------------------------------------------------------------- #
# Canvas helpers
# --------------------------------------------------------------------------- #
def paint(widget, color: Sequence[float]) -> Color:
    """Solid background that follows the widget's geometry. Returns the Color
    instruction so callers can recolour it later (``.rgba = ...``)."""
    with widget.canvas.before:
        instr = Color(*color)
        rect = Rectangle(pos=widget.pos, size=widget.size)
    widget.bind(pos=lambda w, v: setattr(rect, "pos", v),
                size=lambda w, v: setattr(rect, "size", v))
    return instr


def edge(widget, color: Sequence[float], side: str = "bottom", width: Optional[float] = None):
    """1dp border on one side, drawn above the children."""
    width = width or M.BORDER
    with widget.canvas.after:
        Color(*color)
        rect = Rectangle()

    def _update(*_):
        x, y = widget.pos
        w, h = widget.size
        if side == "bottom":
            rect.pos, rect.size = (x, y), (w, width)
        elif side == "top":
            rect.pos, rect.size = (x, y + h - width), (w, width)
        elif side == "left":
            rect.pos, rect.size = (x, y), (width, h)
        else:
            rect.pos, rect.size = (x + w - width, y), (width, h)

    widget.bind(pos=_update, size=_update)
    _update()
    return rect


def set_visible(widget, visible: bool) -> None:
    widget.opacity = 1 if visible else 0
    widget.disabled = not visible


# --------------------------------------------------------------------------- #
# Labels
# --------------------------------------------------------------------------- #
def label(text: str = "", **kw) -> Label:
    """Single-line label whose text box follows its size (halign works)."""
    kw.setdefault("color", TEXT)
    kw.setdefault("halign", "left")
    kw.setdefault("valign", "middle")
    kw.setdefault("font_size", M.FONT_UI)
    lbl = Label(text=text, **kw)
    lbl.bind(size=lambda w, s: setattr(w, "text_size", s))
    return lbl


def wrapped_label(text: str = "", **kw) -> Label:
    """Multi-line label that grows in height with its text."""
    kw.setdefault("color", TEXT)
    kw.setdefault("halign", "left")
    kw.setdefault("valign", "top")
    kw.setdefault("font_size", sp(12))
    kw["size_hint_y"] = None
    lbl = Label(text=text, **kw)
    lbl.bind(width=lambda w, v: setattr(w, "text_size", (v, None)))
    lbl.bind(texture_size=lambda w, v: setattr(w, "height", v[1] + dp(4)))
    return lbl


# --------------------------------------------------------------------------- #
# Buttons
# --------------------------------------------------------------------------- #
_ACTIVE = (ACCENT, ACCENT_HI, ACCENT_FG)
_KINDS = {
    "normal": (SURFACE2, SURFACE3, TEXT),
    "accent": (ACCENT, ACCENT_HI, ACCENT_FG),
    "danger": (ERR, ERR_HI, WHITE),
    "ghost": (TRANSPARENT, with_alpha(SURFACE3, 0.7), TEXT),
}


class FlatButton(Button):
    """Flat button with press feedback and an optional 'active' (toggled) look.

    FlatButton(text, on_release=callable_without_args, kind=normal|accent|danger|ghost,
               left=False, fg=None)
    """

    def __init__(self, text: str = "", on_release=None, kind: str = "normal",
                 left: bool = False, fg: Optional[Sequence[float]] = None, **kw):
        self._kind = kind if kind in _KINDS else "normal"
        self._active = False
        self._fg = fg
        bg, _hi, default_fg = _KINDS[self._kind]
        kw.setdefault("font_size", M.FONT_UI)
        super().__init__(text=text, background_normal="", background_down="",
                         background_color=bg, color=fg or default_fg, **kw)
        if left:
            self.halign = "left"
            self.valign = "middle"
            self.shorten = True
            self.shorten_from = "right"
            self.bind(size=lambda w, s: setattr(w, "text_size", (max(s[0] - dp(12), 0), s[1])))
        self.bind(state=lambda *_: self._paint())
        if on_release:
            self.bind(on_release=lambda *_: on_release())

    def set_active(self, flag: bool) -> None:
        flag = bool(flag)
        if flag != self._active:
            self._active = flag
            self._paint()

    def _paint(self) -> None:
        bg, hi, fg = _ACTIVE if self._active else _KINDS[self._kind]
        self.background_color = hi if self.state == "down" else bg
        self.color = self._fg if (self._fg and not self._active) else fg


class StatusDot(Widget):
    """Small filled circle; zero width (and invisible) while inactive."""

    def __init__(self, color: Sequence[float] = DIRTY, diameter: Optional[float] = None, **kw):
        self._diameter = diameter or dp(8)
        super().__init__(size_hint_x=None, width=0, opacity=0, **kw)
        with self.canvas:
            Color(*color)
            self._ellipse = Ellipse()
        self.bind(pos=self._update, size=self._update)

    def _update(self, *_):
        d = self._diameter
        self._ellipse.size = (d, d)
        self._ellipse.pos = (self.center_x - d / 2, self.center_y - d / 2)

    def set_active(self, flag: bool) -> None:
        self.width = dp(14) if flag else 0
        self.opacity = 1 if flag else 0


# --------------------------------------------------------------------------- #
# Inputs
# --------------------------------------------------------------------------- #
def text_input(hint: str = "", multiline: bool = False, **kw) -> TextInput:
    """Flat, dark, monospace TextInput (single line by default)."""
    kw.setdefault("font_name", mono_font())
    kw.setdefault("font_size", M.FONT_UI)
    kw.setdefault("padding", [dp(10), dp(11), dp(10), dp(11)])
    kw.setdefault("background_color", SURFACE2)
    kw.setdefault("foreground_color", TEXT)
    kw.setdefault("cursor_color", ACCENT)
    kw.setdefault("hint_text_color", MUTED)
    kw.setdefault("selection_color", SELECTION)
    kw.setdefault("write_tab", False)
    kw.setdefault("size_hint_y", None)
    kw.setdefault("height", M.INPUT_H)
    return TextInput(hint_text=hint, multiline=multiline,
                     background_normal="", background_active="",
                     background_disabled_normal="", background_disabled_active="", **kw)