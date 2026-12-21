"""Termux Code Studio - application entry point.

Crash handling (top of this file, stdlib only, runs before Kivy is imported):
  * every uncaught exception (main thread, worker threads, Kivy event loop,
    build()) is appended to  <private dir>/logs/crash.log
  * native crashes (SIGSEGV etc.) go to  <private dir>/logs/native_crash.log
  * a red banner is shown at the top of the screen with the error summary,
    expandable to the full traceback, with a Copy button.

Layout: one vertical stack (banner / top bar / [drawer | editor] / status bar).
Nothing is overlaid - panels push and shrink their neighbours.
On narrow screens the file drawer takes the whole body width instead of
squeezing the editor.

Optional UI modules (app/ui/*.py) are used when present and importable.
Contract: each class is a Kivy widget constructed as  Cls(controller=app).
  top_bar.TopBar         set_title(text)
  file_drawer.FileDrawer refresh()
  editor_pane.EditorPane load(path, text), get_text(), mark_clean(),
                         attributes: file_path, is_dirty
Controller API: toggle_drawer, close_drawer, open_file, save_current,
set_status, refresh_title, report_error.
Shared state: app.settings, app.editor and app.fm - the single FileManager used
by the drawer (create / rename / delete) and by the app itself (open / save /
reload), so open-document and dirty tracking can never diverge.
"""
from __future__ import annotations

import faulthandler
import importlib
import os
import sys
import threading
import traceback
import types
from datetime import datetime

_HERE = os.path.dirname(os.path.abspath(__file__))
IS_ANDROID = "ANDROID_ARGUMENT" in os.environ

# --------------------------------------------------------------------------- #
# Crash logging (stdlib only)
# --------------------------------------------------------------------------- #
_BASE_DIR = os.environ.get("ANDROID_PRIVATE") or os.path.join(
    os.path.expanduser("~"), ".termux_code_studio")
LOG_DIR = os.path.join(_BASE_DIR, "logs")
LOG_PATH = os.path.join(LOG_DIR, "crash.log")
NATIVE_LOG_PATH = os.path.join(LOG_DIR, "native_crash.log")
_crash_listeners = []  # callables(text) -> None, may be invoked from any thread
_native_log_fh = None


def _append_log(text: str) -> None:
    try:
        os.makedirs(LOG_DIR, exist_ok=True)
        if os.path.exists(LOG_PATH) and os.path.getsize(LOG_PATH) > 512 * 1024:
            os.replace(LOG_PATH, LOG_PATH + ".1")
        with open(LOG_PATH, "a", encoding="utf-8") as fh:
            fh.write(text)
    except OSError:
        pass


def log_exception(exc_type, exc, tb, context: str = "") -> str:
    """Write an exception to crash.log, notify the UI, return the text."""
    body = "".join(traceback.format_exception(exc_type, exc, tb))
    stamp = datetime.now().isoformat(timespec="seconds")
    text = f"[{stamp}] {context}\n{body}"
    _append_log("=" * 60 + "\n" + text + "\n")
    for cb in list(_crash_listeners):
        try:
            cb(text)
        except Exception:
            pass
    return text


def _sys_hook(exc_type, exc, tb):
    log_exception(exc_type, exc, tb, "uncaught exception")
    sys.__excepthook__(exc_type, exc, tb)


def _thread_hook(args):
    name = args.thread.name if args.thread else "?"
    log_exception(args.exc_type, args.exc_value, args.exc_traceback, f"thread {name}")


sys.excepthook = _sys_hook
threading.excepthook = _thread_hook
try:
    os.makedirs(LOG_DIR, exist_ok=True)
    _native_log_fh = open(NATIVE_LOG_PATH, "a")
    faulthandler.enable(_native_log_fh, all_threads=True)
except Exception:
    pass
_append_log(f"--- session start {datetime.now().isoformat(timespec='seconds')} "
            f"android={IS_ANDROID} python={sys.version.split()[0]} ---\n")

# --------------------------------------------------------------------------- #
# `app` package alias: buildozer packages app/ as the source root, so on the
# device there is no `app` package. Recreate it so imports are identical.
# --------------------------------------------------------------------------- #
try:
    import app as _app_pkg  # noqa: F401
except ImportError:
    _alias = types.ModuleType("app")
    _alias.__path__ = [_HERE]
    sys.modules["app"] = _alias

# --------------------------------------------------------------------------- #
# Kivy
# --------------------------------------------------------------------------- #
os.environ.setdefault("KIVY_NO_ARGS", "1")
from kivy.config import Config  # noqa: E402

if not IS_ANDROID:  # phone-shaped window for desktop development
    Config.set("graphics", "width", "412")
    Config.set("graphics", "height", "860")
Config.set("kivy", "exit_on_escape", "0")

from kivy.app import App  # noqa: E402
from kivy.base import ExceptionHandler, ExceptionManager  # noqa: E402
from kivy.clock import Clock  # noqa: E402
from kivy.core.clipboard import Clipboard  # noqa: E402
from kivy.core.text import LabelBase  # noqa: E402
from kivy.core.window import Window  # noqa: E402
from kivy.graphics import Color, Rectangle  # noqa: E402
from kivy.metrics import dp, sp  # noqa: E402
from kivy.uix.boxlayout import BoxLayout  # noqa: E402
from kivy.uix.button import Button  # noqa: E402
from kivy.uix.gridlayout import GridLayout  # noqa: E402
from kivy.uix.label import Label  # noqa: E402
from kivy.uix.scrollview import ScrollView  # noqa: E402
from kivy.uix.textinput import TextInput  # noqa: E402

from app.config import settings as cfg  # noqa: E402
from app.core.file_manager import (  # noqa: E402
    ExternalModificationError, FileManager, FileManagerError)

# Palette
BG = (0.086, 0.094, 0.114, 1)
SURFACE = (0.125, 0.137, 0.169, 1)
SURFACE2 = (0.176, 0.192, 0.235, 1)
ACCENT = (0.30, 0.65, 0.95, 1)
TEXT = (0.88, 0.90, 0.93, 1)
MUTED = (0.58, 0.62, 0.68, 1)
ERR = (0.70, 0.16, 0.16, 1)
WHITE = (1, 1, 1, 1)

MONO_FONT = "Roboto"  # replaced by JetBrainsMono in _register_font()


# --------------------------------------------------------------------------- #
# Small helpers
# --------------------------------------------------------------------------- #
def paint(widget, rgba):
    """Solid background that follows the widget's geometry."""
    with widget.canvas.before:
        Color(*rgba)
        rect = Rectangle(pos=widget.pos, size=widget.size)
    widget.bind(pos=lambda w, v: setattr(rect, "pos", v),
                size=lambda w, v: setattr(rect, "size", v))


def _set_visible(widget, visible: bool) -> None:
    widget.opacity = 1 if visible else 0
    widget.disabled = not visible


def _flat_button(text, on_release=None, left=False, **kw):
    kw.setdefault("font_size", sp(13))
    btn = Button(text=text, background_normal="", background_down="",
                 background_color=SURFACE2, color=TEXT, **kw)
    if left:
        btn.halign = "left"
        btn.bind(size=lambda w, s: setattr(w, "text_size", (s[0] - dp(12), s[1])))
        btn.shorten = True
        btn.shorten_from = "left"
    if on_release:
        btn.bind(on_release=lambda *_: on_release())
    return btn


def _label(text="", **kw):
    kw.setdefault("color", TEXT)
    kw.setdefault("halign", "left")
    kw.setdefault("valign", "middle")
    lbl = Label(text=text, **kw)
    lbl.bind(size=lambda w, s: setattr(w, "text_size", s))
    return lbl


def _register_font() -> None:
    global MONO_FONT
    if os.path.isfile(cfg.FONT_FILE) and os.path.getsize(cfg.FONT_FILE) > 4096:
        LabelBase.register(name=cfg.FONT_NAME, fn_regular=cfg.FONT_FILE)
        MONO_FONT = cfg.FONT_NAME
    else:
        _append_log(f"font missing or empty (using fallback): {cfg.FONT_FILE}\n")


def _android_activity():
    from jnius import autoclass
    return autoclass("org.kivy.android.PythonActivity").mActivity


def _read_insets():
    """(left, top, right, bottom) in px: system bars + cutout + keyboard.
    Returns None while unavailable. Android 15 forces edge-to-edge, so the
    window extends under the bars and we pad for them ourselves."""
    if not IS_ANDROID:
        return (0, 0, 0, 0)
    try:
        from jnius import autoclass
        decor = _android_activity().getWindow().getDecorView()
        wi = decor.getRootWindowInsets()
        if wi is None:
            return None
        if autoclass("android.os.Build$VERSION").SDK_INT >= 30:
            Type = autoclass("android.view.WindowInsets$Type")
            bars = wi.getInsets(Type.systemBars() | Type.displayCutout())
            ime = wi.getInsets(Type.ime())
            return (int(bars.left), int(bars.top), int(bars.right),
                    int(max(bars.bottom, ime.bottom)))
        return (int(wi.getSystemWindowInsetLeft()), int(wi.getSystemWindowInsetTop()),
                int(wi.getSystemWindowInsetRight()), int(wi.getSystemWindowInsetBottom()))
    except Exception:
        return None


# --------------------------------------------------------------------------- #
# Crash UI
# --------------------------------------------------------------------------- #
class CrashBanner(BoxLayout):
    """Red banner at the top of the layout stack (takes space, never overlays)."""

    HEADER_H = dp(44)

    def __init__(self, **kw):
        super().__init__(orientation="vertical", size_hint_y=None, height=0,
                         opacity=0, disabled=True, **kw)
        paint(self, ERR)
        self._text = ""
        self._shown = False
        self._expanded = False

        header = BoxLayout(size_hint_y=None, height=self.HEADER_H,
                           padding=(dp(8), dp(4)), spacing=dp(4))
        self.summary = _label("", color=WHITE, font_size=sp(12),
                              shorten=True, shorten_from="right")
        header.add_widget(self.summary)
        self.btn_more = _flat_button("Details", self._toggle, size_hint_x=None, width=dp(62))
        header.add_widget(self.btn_more)
        header.add_widget(_flat_button("Copy", self._copy, size_hint_x=None, width=dp(52)))
        header.add_widget(_flat_button("Hide", self.hide, size_hint_x=None, width=dp(48)))
        self.add_widget(header)

        self.scroll = ScrollView(size_hint_y=1)
        self.detail = Label(text="", size_hint_y=None, halign="left", valign="top",
                            font_name=MONO_FONT, font_size=sp(10.5), color=WHITE,
                            padding=(dp(8), dp(4)))
        self.detail.bind(width=lambda w, v: setattr(w, "text_size", (v - dp(16), None)),
                         texture_size=lambda w, v: setattr(w, "height", v[1] + dp(8)))
        self.scroll.add_widget(self.detail)

    def show(self, text: str) -> None:
        self._text = text
        lines = [ln for ln in text.strip().splitlines() if ln.strip()]
        self.summary.text = ("Crash: " + lines[-1]) if lines else "Crash"
        self.detail.font_name = MONO_FONT
        self.detail.text = text + f"\nLog: {LOG_PATH}"
        self._shown = True
        _set_visible(self, True)
        self.relayout()

    def hide(self) -> None:
        self._shown = False
        self._expanded = False
        if self.scroll.parent:
            self.remove_widget(self.scroll)
        self.btn_more.text = "Details"
        _set_visible(self, False)
        self.relayout()

    def relayout(self, *_) -> None:
        if not self._shown:
            self.height = 0
            return
        extra = min(Window.height * 0.45, dp(360)) if self._expanded else 0
        self.height = self.HEADER_H + extra

    def _toggle(self) -> None:
        self._expanded = not self._expanded
        if self._expanded:
            if not self.scroll.parent:
                self.add_widget(self.scroll)
            self.btn_more.text = "Less"
        else:
            if self.scroll.parent:
                self.remove_widget(self.scroll)
            self.btn_more.text = "Details"
        self.relayout()

    def _copy(self) -> None:
        try:
            Clipboard.copy(self._text + f"\nLog: {LOG_PATH}")
        except Exception:
            pass


def _fatal_screen(text: str):
    """Minimal full-screen fallback if the real UI could not be built."""
    root = BoxLayout(orientation="vertical", padding=dp(12), spacing=dp(8))
    paint(root, BG)
    root.add_widget(_label("Termux Code Studio failed to start", color=WHITE,
                           font_size=sp(16), size_hint_y=None, height=dp(36)))
    scroll = ScrollView()
    body = Label(text=text + f"\nLog: {LOG_PATH}", size_hint_y=None, halign="left",
                 valign="top", color=TEXT, font_size=sp(11))
    body.bind(width=lambda w, v: setattr(w, "text_size", (v, None)),
              texture_size=lambda w, v: setattr(w, "height", v[1]))
    scroll.add_widget(body)
    root.add_widget(scroll)
    root.add_widget(_flat_button("Copy error", lambda: Clipboard.copy(text),
                                 size_hint_y=None, height=dp(44)))
    return root


class _KivyCrashHandler(ExceptionHandler):
    """Catches exceptions raised inside Kivy callbacks / event loop."""

    def __init__(self, app):
        super().__init__()
        self.app = app

    def handle_exception(self, inst):
        text = log_exception(type(inst), inst, inst.__traceback__, "kivy event loop")
        Clock.schedule_once(lambda dt: self.app.show_crash(text), 0)
        return ExceptionManager.PASS  # keep the app alive


# --------------------------------------------------------------------------- #
# Built-in fallbacks (used until app/ui/* provides the real widgets)
# --------------------------------------------------------------------------- #
class _FallbackTopBar(BoxLayout):
    def __init__(self, controller, **kw):
        super().__init__(orientation="horizontal", size_hint_y=None, height=dp(48),
                         padding=(dp(4), dp(4)), spacing=dp(4), **kw)
        paint(self, SURFACE)
        c = controller
        self.add_widget(_flat_button("Files", c.toggle_drawer, size_hint_x=None, width=dp(54)))
        self.title = _label("No file", font_size=sp(13), shorten=True, shorten_from="left")
        self.add_widget(self.title)
        self.add_widget(_flat_button("Save", c.save_current, size_hint_x=None, width=dp(54)))

    def set_title(self, text: str) -> None:
        self.title.text = text


class _FallbackDrawer(BoxLayout):
    def __init__(self, controller, **kw):
        super().__init__(orientation="vertical", spacing=dp(2), **kw)
        paint(self, SURFACE)
        self.c = controller
        self.cwd = os.path.abspath(controller.settings.workspace_root)
        head = BoxLayout(size_hint_y=None, height=dp(40), padding=(dp(4), dp(2)), spacing=dp(4))
        self.up_btn = _flat_button("..", self._up, size_hint_x=None, width=dp(40))
        self.path_lbl = _label("", font_size=sp(11), color=MUTED, shorten=True, shorten_from="left")
        head.add_widget(self.up_btn)
        head.add_widget(self.path_lbl)
        self.add_widget(head)
        self.scroll = ScrollView()
        self.grid = GridLayout(cols=1, size_hint_y=None, spacing=dp(2), padding=(dp(4), 0))
        self.grid.bind(minimum_height=self.grid.setter("height"))
        self.scroll.add_widget(self.grid)
        self.add_widget(self.scroll)

    def refresh(self) -> None:
        root = os.path.abspath(self.c.settings.workspace_root)
        if not self.cwd.startswith(root):
            self.cwd = root
        self.path_lbl.text = self.cwd
        self.up_btn.disabled = self.cwd == root
        self.grid.clear_widgets()
        try:
            entries = sorted(os.scandir(self.cwd),
                             key=lambda e: (not e.is_dir(), e.name.lower()))
        except OSError as exc:
            self.grid.add_widget(_label(f"Cannot read folder: {exc}", size_hint_y=None,
                                        height=dp(48), color=MUTED, font_size=sp(12)))
            return
        for e in entries:
            if e.name.startswith(".") and not self.c.settings.show_hidden:
                continue
            is_dir = e.is_dir()
            label = ("[dir] " if is_dir else "") + e.name
            self.grid.add_widget(_flat_button(
                label, (lambda p=e.path, d=is_dir: self._tap(p, d)),
                left=True, size_hint_y=None, height=dp(44)))

    def _tap(self, path: str, is_dir: bool) -> None:
        if is_dir:
            self.cwd = path
            self.refresh()
        else:
            self.c.open_file(path)

    def _up(self) -> None:
        self.cwd = os.path.dirname(self.cwd)
        self.refresh()


class _FallbackEditor(BoxLayout):
    def __init__(self, controller, **kw):
        super().__init__(**kw)
        self.c = controller
        self.file_path = None
        self.is_dirty = False
        self._loading = False
        s = controller.settings
        self.input = TextInput(multiline=True, font_name=MONO_FONT, font_size=sp(s.font_size_sp),
                               do_wrap=s.wrap_lines, background_color=SURFACE, foreground_color=TEXT,
                               cursor_color=ACCENT, padding=(dp(10), dp(8)),
                               hint_text="Open a file from the drawer",
                               disabled=True)
        self.input.bind(text=self._on_text)
        self.add_widget(self.input)

    def load(self, path: str, text: str) -> None:
        self._loading = True
        self.file_path = path
        self.input.disabled = False
        self.input.text = text
        self.input.cursor = (0, 0)
        self._loading = False
        self.is_dirty = False

    def get_text(self) -> str:
        return self.input.text

    def mark_clean(self) -> None:
        self.is_dirty = False
        self.c.refresh_title()

    def _on_text(self, *_):
        if not self._loading and self.file_path and not self.is_dirty:
            self.is_dirty = True
            self.c.refresh_title()


class _FallbackBrowser(BoxLayout):
    def __init__(self, controller, **kw):
        super().__init__(**kw)
        self.add_widget(_label("This tab could not be loaded.", halign="center"))


# --------------------------------------------------------------------------- #
# Application
# --------------------------------------------------------------------------- #
class TermuxCodeStudioApp(App):

    def __init__(self, **kw):
        super().__init__(**kw)
        self.title = cfg.APP_NAME
        self.settings = cfg.AppSettings.load()
        self.fm = FileManager(self.settings.workspace_root,
                              show_hidden=self.settings.show_hidden)
        self.drawer_open = False
        self.tab = "editor"
        self.browsers = {}          # tab key -> browser page
        self._insets = (0, 0, 0, 0)
        self._pending_errors = []
        self._asked_all_files = False
        self._events = []
        self._blocked_path = None   # autosave paused: file changed on disk
        self._confirm_path = None   # explicit Save hit a conflict; next Save overwrites
        self._save_error = ""       # why the last save_current() failed
        self.root_layout = None
        ExceptionManager.add_handler(_KivyCrashHandler(self))
        _crash_listeners.append(
            lambda text: Clock.schedule_once(lambda dt: self.show_crash(text), 0))

    # ---- build ------------------------------------------------------------
    def build(self):
        try:
            _register_font()
            return self._build_ui()
        except Exception:
            text = log_exception(*sys.exc_info(), "build()")
            return _fatal_screen(text)

    def _make(self, module, cls_name, fallback):
        full = f"app.ui.{module}"
        try:
            mod = importlib.import_module(full)
        except ModuleNotFoundError as exc:
            if exc.name != full:  # the module exists but one of its imports is missing
                self._pending_errors.append(log_exception(*sys.exc_info(), f"import {full}"))
            return fallback(controller=self)
        except Exception:
            self._pending_errors.append(log_exception(*sys.exc_info(), f"import {full}"))
            return fallback(controller=self)
        cls = getattr(mod, cls_name, None)
        if cls is None:
            return fallback(controller=self)
        try:
            return cls(controller=self)
        except Exception:
            self._pending_errors.append(log_exception(*sys.exc_info(), f"{full}.{cls_name}()"))
            return fallback(controller=self)

    def _build_ui(self):
        Window.clearcolor = BG
        root = BoxLayout(orientation="vertical", spacing=0, padding=[0, 0, 0, 0])
        paint(root, BG)
        self.root_layout = root

        self.banner = CrashBanner()
        root.add_widget(self.banner)

        tabs = BoxLayout(size_hint_y=None, height=dp(40), padding=(dp(4), dp(3)), spacing=dp(4))
        paint(tabs, SURFACE)
        self.tab_buttons = {}
        for key, text in (("editor", "Editor"), ("browser1", "Browser 1"),
                          ("browser2", "Browser 2"), ("terminal", "Terminal")):
            self.tab_buttons[key] = _flat_button(text, lambda k=key: self.show_tab(k))
            tabs.add_widget(self.tab_buttons[key])
        self.tab_buttons["editor"].background_color = ACCENT
        root.add_widget(tabs)

        # `pages` holds exactly one tab page at a time
        self.pages = BoxLayout()
        self.editor_page = BoxLayout(orientation="vertical")
        self.top_bar = self._make("top_bar", "TopBar", _FallbackTopBar)
        self.editor_page.add_widget(self.top_bar)

        self.content = BoxLayout(orientation="vertical")
        self.body = BoxLayout(orientation="horizontal")
        self.drawer_holder = BoxLayout(size_hint=(None, 1), width=0, opacity=0, disabled=True)
        self.editor_holder = BoxLayout()
        self.drawer = self._make("file_drawer", "FileDrawer", _FallbackDrawer)
        self.editor = self._make("editor_pane", "EditorPane", _FallbackEditor)
        self.drawer_holder.add_widget(self.drawer)
        self.editor_holder.add_widget(self.editor)
        self.body.add_widget(self.drawer_holder)
        self.body.add_widget(self.editor_holder)

        self.content.add_widget(self.body)
        self.editor_page.add_widget(self.content)
        for key in ("browser1", "browser2"):  # each has its own page and history
            self.browsers[key] = self._make("browser_pane", "BrowserPane", _FallbackBrowser)
        # the terminal is a web page too, with the same show/hide/destroy methods
        self.browsers["terminal"] = self._make("terminal_pane", "TerminalPane", _FallbackBrowser)
        self.pages.add_widget(self.editor_page)
        root.add_widget(self.pages)

        self.status = _label("Ready", size_hint_y=None, height=dp(24), font_size=sp(11),
                             color=MUTED, padding=(dp(8), 0))
        paint(self.status, SURFACE)
        root.add_widget(self.status)

        root.bind(size=self._apply_layout, padding=self._apply_layout)
        self.content.bind(height=self._apply_layout)
        Window.bind(on_keyboard=self._on_key, size=self._on_window_size)
        Clock.schedule_once(self._apply_layout, 0)
        return root

    # ---- responsive layout (no overlap: everything lives in one stack) ------
    def _apply_layout(self, *_):
        r = self.root_layout
        if r is None or not hasattr(self, "status"):
            return
        pl, pt, pr, pb = r.padding
        inner_w = max(r.width - pl - pr, 1)
        compact = inner_w < dp(cfg.COMPACT_WIDTH_DP)
        dw = (inner_w if compact else dp(cfg.DRAWER_WIDTH_DP)) if self.drawer_open else 0
        self.drawer_holder.width = dw
        _set_visible(self.drawer_holder, dw > 0)
        _set_visible(self.editor_holder, not (self.drawer_open and compact))
        self.banner.relayout()

    def _on_window_size(self, *_):
        self.banner.relayout()

    def _poll_insets(self, dt):
        if not cfg.APPLY_SYSTEM_INSETS:
            return
        ins = _read_insets()
        if ins is None or ins == self._insets:
            return
        self._insets = ins
        self.root_layout.padding = list(ins)

    # ---- controller API (used by ui/* widgets) ------------------------------
    def show_tab(self, name: str):
        if name == self.tab:
            return
        self._browser_call("hide")  # does nothing when leaving the editor
        self.tab = name
        for key, btn in self.tab_buttons.items():
            btn.background_color = ACCENT if key == name else SURFACE2
        self.pages.clear_widgets()
        if name in self.browsers:
            editor_input = getattr(self.editor, "input", None)
            if editor_input is not None:
                editor_input.focus = False
            self.save_current(silent=True)
            self.pages.add_widget(self.browsers[name])
            self._browser_call("show")
        else:
            self.pages.add_widget(self.editor_page)
            self.set_status("Ready")

    def _browser_call(self, method: str, key: str = None):
        """Call `method` on a browser page (default: the one in the current tab)."""
        fn = getattr(self.browsers.get(key or self.tab), method, None)
        if fn is None:
            return None
        try:
            return fn()
        except Exception:
            self.show_crash(log_exception(*sys.exc_info(), f"browser.{method}()"))
            return None

    def toggle_drawer(self):
        self.drawer_open = not self.drawer_open
        if self.drawer_open and hasattr(self.drawer, "refresh"):
            self.drawer.refresh()
        self._apply_layout()

    def close_drawer(self):
        if self.drawer_open:
            self.drawer_open = False
            self._apply_layout()

    def set_status(self, text: str):
        self.status.text = text

    def report_error(self, text: str):
        self.show_crash(text)

    def show_crash(self, text: str):
        if getattr(self, "banner", None) is not None:
            self.banner.show(text)

    def refresh_title(self):
        ed = self.editor
        path = getattr(ed, "file_path", None)
        name = os.path.basename(path) if path else "No file"
        if getattr(ed, "is_dirty", False):
            name += " *"
        if hasattr(self.top_bar, "set_title"):
            self.top_bar.set_title(name)

    def _clear_conflict(self):
        self._blocked_path = None
        self._confirm_path = None

    def open_file(self, path: str):
        name = os.path.basename(path)
        ext = os.path.splitext(path)[1].lower()
        if ext not in cfg.SUPPORTED_EXTENSIONS and name not in cfg.SUPPORTED_FILENAMES:
            self.set_status(f"Unsupported file type: {name}")
            return
        cur = getattr(self.editor, "file_path", None)
        if cur and os.path.realpath(cur) == os.path.realpath(path):
            self.close_drawer()  # already open: keep the buffer as it is
            return
        if getattr(self.editor, "is_dirty", False) and not self.save_current(silent=True):
            self.set_status("Current file has unsaved changes that could not be saved; not switching")
            return
        try:
            doc = self.fm.get_document(path)
            if doc is not None and not doc.dirty:
                self.fm.close_document(path)  # drop the cached copy: always read fresh
            doc = self.fm.open_document(path)
        except (FileManagerError, OSError) as exc:  # includes binary / too large / not UTF-8
            self.set_status(f"Cannot open {name}: {exc}")
            return
        self._clear_conflict()
        self.editor.load(doc.path, doc.text)
        self.refresh_title()
        self.set_status(f"Opened {name}")
        self.close_drawer()

    def save_current(self, silent: bool = False) -> bool:
        ed = self.editor
        path = getattr(ed, "file_path", None)
        if not path:
            if not silent:
                self.set_status("No file open")
            return False
        self._save_error = ""
        dirty = getattr(ed, "is_dirty", False)
        if silent and not dirty:
            return True
        if silent and self._blocked_path == path:
            self._save_error = f"{os.path.basename(path)} changed on disk; tap Save to resolve"
            return False  # autosave stays paused until the user resolves the conflict
        name = os.path.basename(path)
        force = (not silent) and self._confirm_path == path
        try:
            self.fm.update_buffer(path, ed.get_text())
            self.fm.save_document(path, force=force)
        except ExternalModificationError:
            self._save_error = f"{name} changed on disk"
            if silent:
                if self._blocked_path != path:
                    self.set_status(f"{name} changed on disk; autosave paused")
                self._blocked_path = path
            else:
                self._blocked_path = self._confirm_path = path
                self.set_status(f"{name} changed on disk. Tap Save again to overwrite it")
            return False
        except (FileManagerError, OSError) as exc:
            self._save_error = f"{type(exc).__name__}: {exc}"
            self.set_status(f"Save failed: {exc}")
            log_exception(type(exc), exc, exc.__traceback__, f"save {path}")
            return False
        self._clear_conflict()
        ed.mark_clean()
        self.refresh_title()
        if not silent:
            self.set_status(f"Saved {name}")
        return True

    def _check_external_change(self):
        """On resume (e.g. back from Termux): pick up changes made outside the editor."""
        ed = self.editor
        path = getattr(ed, "file_path", None)
        if not path:
            return
        name = os.path.basename(path)
        try:
            if not self.fm.changed_on_disk(path):
                return
            if getattr(ed, "is_dirty", False):
                self.set_status(f"{name} changed on disk; you have unsaved edits")
                return
            doc = self.fm.reload_document(path)
        except FileNotFoundError:
            self.set_status(f"{name} was deleted or moved outside the editor")
            return
        except (FileManagerError, OSError) as exc:
            self.set_status(f"Cannot reload {name}: {exc}")
            return
        self._clear_conflict()
        ed.load(doc.path, doc.text)
        self.refresh_title()
        self.set_status(f"Reloaded {name} (changed on disk)")

    # ---- Android permissions ---------------------------------------------
    def _request_permissions(self):
        if not IS_ANDROID:
            self._ensure_workspace()
            return
        try:
            from android.permissions import Permission, request_permissions
            request_permissions([Permission.READ_EXTERNAL_STORAGE,
                                 Permission.WRITE_EXTERNAL_STORAGE,
                                 cfg.TERMUX_RUN_COMMAND_PERMISSION],
                                self._on_permissions)
        except Exception:
            self.show_crash(log_exception(*sys.exc_info(), "request_permissions"))

    def _on_permissions(self, permissions, grants):
        _append_log(f"permissions: {dict(zip(permissions, grants))}\n")
        Clock.schedule_once(lambda dt: self._after_permissions(), 0)

    def _after_permissions(self):
        if not self._has_all_files_access() and not self._asked_all_files:
            self._asked_all_files = True
            self.set_status("Grant 'All files access' to use the shared workspace")
            self._open_all_files_settings()
        self._ensure_workspace()

    def _has_all_files_access(self) -> bool:
        if not IS_ANDROID:
            return True
        try:
            from jnius import autoclass
            if autoclass("android.os.Build$VERSION").SDK_INT < 30:
                return True
            return bool(autoclass("android.os.Environment").isExternalStorageManager())
        except Exception:
            return True

    def _open_all_files_settings(self):
        try:
            from jnius import autoclass
            Intent = autoclass("android.content.Intent")
            Settings = autoclass("android.provider.Settings")
            Uri = autoclass("android.net.Uri")
            act = _android_activity()
            try:
                intent = Intent(Settings.ACTION_MANAGE_APP_ALL_FILES_ACCESS_PERMISSION,
                                Uri.parse("package:" + act.getPackageName()))
                act.startActivity(intent)
            except Exception:
                act.startActivity(Intent(Settings.ACTION_MANAGE_ALL_FILES_ACCESS_PERMISSION))
        except Exception:
            self.show_crash(log_exception(*sys.exc_info(), "all-files access settings"))

    def _ensure_workspace(self):
        try:
            os.makedirs(self.settings.workspace_root, exist_ok=True)
        except OSError as exc:
            self.set_status(f"Workspace unavailable: {exc}")
        if hasattr(self.drawer, "refresh"):
            self.drawer.refresh()

    # ---- lifecycle ----------------------------------------------------------
    def on_start(self):
        for text in self._pending_errors:
            self.show_crash(text)
        self._pending_errors.clear()
        self._events.append(Clock.schedule_interval(self._autosave_tick,
                                                    max(1.0, self.settings.autosave_interval_s)))
        if IS_ANDROID:
            self._events.append(Clock.schedule_interval(self._poll_insets, 0.2))
        self._request_permissions()
        self.refresh_title()

    def on_pause(self):
        self._flush()
        self._browser_call("hide")
        return True  # keep the process alive; on_resume will be called

    def on_resume(self):
        if self._asked_all_files and self._has_all_files_access():
            self.set_status("All files access granted")
        self._ensure_workspace()
        self._check_external_change()
        self._browser_call("show")

    def on_stop(self):
        self._flush()
        for key in self.browsers:
            self._browser_call("destroy", key)
        for ev in self._events:
            ev.cancel()
        self._events.clear()
        Window.unbind(on_keyboard=self._on_key, size=self._on_window_size)
        _append_log(f"--- session stop {datetime.now().isoformat(timespec='seconds')} ---\n")

    def _flush(self):
        try:
            self.save_current(silent=True)
            self.settings.save()
        except Exception:
            log_exception(*sys.exc_info(), "flush")

    def _autosave_tick(self, dt):
        if self.settings.autosave_enabled and getattr(self.editor, "is_dirty", False):
            self.save_current(silent=True)

    def _on_key(self, window, key, *args):
        if key == 27:  # Android back / Esc
            if self.tab in self.browsers:
                if not self._browser_call("handle_back"):
                    self.show_tab("editor")
            elif getattr(self.editor, "find_is_open", False):
                self.editor.close_find()
            elif self.drawer_open:
                self.close_drawer()
            else:
                self.save_current(silent=True)
                if IS_ANDROID:
                    try:
                        _android_activity().moveTaskToBack(True)
                    except Exception:
                        pass
            return True
        return False


def main() -> None:
    try:
        TermuxCodeStudioApp().run()
    except Exception:
        log_exception(*sys.exc_info(), "App.run()")
        raise


if __name__ == "__main__":
    main()