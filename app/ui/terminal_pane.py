"""Terminal tab: a Termux shell (served by ttyd) plus extra key rows."""
from __future__ import annotations

import threading

from kivy.clock import Clock
from kivy.core.clipboard import Clipboard
from kivy.core.window import Window
from kivy.metrics import dp, sp
from kivy.uix.boxlayout import BoxLayout

from app.config import settings as cfg
from app.core import termux_bridge, ttyd
from app.ui import theme as T
from app.ui.editor_pane import ArrowButton

# (label, command) - typed into the shell; you press Enter to run it
SHORTCUTS = (
    ("Update", "pkg update && pkg upgrade -y"),
    ("Python", "pkg install -y python"),
    ("Git", "pkg install -y git"),
    ("Ubuntu", "pkg install -y proot-distro && proot-distro install ubuntu "
               "&& proot-distro login ubuntu"),
)

SETUP_HELP = (
    "Set up once, inside the Termux app:\n\n"
    "mkdir -p ~/.termux\n"
    "echo allow-external-apps=true >> ~/.termux/termux.properties\n"
    "termux-reload-settings\n"
    "pkg update && pkg install -y ttyd\n\n"
    "Then close Termux completely and tap Start terminal.")


class TerminalPane(BoxLayout):
    def __init__(self, controller=None, **kw):
        super().__init__(orientation="vertical", **kw)
        self.c = controller
        self.web = None
        self._active = False
        self._tick_event = None
        self._probe_event = None
        self._waiting = 0       # probes left while the server starts
        self.url = ttyd.url(ttyd.token(cfg.user_data_dir()))
        T.paint(self, T.BG)

        head = self._row(
            T.FlatButton("Start terminal", self.start, font_size=sp(12)),
            T.FlatButton("New session", self.reconnect, font_size=sp(12)),
            T.FlatButton("Open Termux", self._open_termux, font_size=sp(12)))
        self.add_widget(head)

        self.area = T.label(SETUP_HELP, halign="center", color=T.MUTED, font_size=sp(12),
                            padding=[dp(10), dp(10)])
        self.add_widget(self.area)

        self.btn_ctrl = self._key("Ctrl", lambda: self._js(ttyd.js_toggle("ctrl")))
        self.btn_alt = self._key("Alt", lambda: self._js(ttyd.js_toggle("alt")))
        self.add_widget(self._row(
            self._send("Esc", "\x1b"), self._send("Tab", "\t"), self.btn_ctrl, self.btn_alt,
            self._nav("Home", "home"), self._arrow("up"), self._nav("End", "end"),
            self._nav("PgUp", "pgup")))
        self.add_widget(self._row(
            self._send("^C", "\x03"), self._send("^D", "\x04"), self._send("-", "-"),
            self._send("/", "/"), self._send("|", "|"), self._send("~", "~"),
            self._arrow("left"), self._arrow("down"), self._arrow("right"),
            self._nav("PgDn", "pgdn")))
        self.btn_select = self._key("Select", lambda: self._js(ttyd.js_select()))
        self.add_widget(self._row(
            self.btn_select,
            self._key("Paste", self._paste),
            self._send("Clear", "\x0c"),
            *[self._key(label, lambda c=cmd: self._js(ttyd.js_paste(c)))
              for label, cmd in SHORTCUTS]))

    # ---- widgets -----------------------------------------------------------
    def _row(self, *buttons) -> BoxLayout:
        row = BoxLayout(size_hint_y=None, height=dp(40), padding=(dp(3), dp(2)), spacing=dp(3))
        T.paint(row, T.SURFACE)
        for b in buttons:
            row.add_widget(b)
        return row

    def _key(self, text, action):
        return T.FlatButton(text, action, font_size=sp(12))

    def _send(self, text, data):
        return self._key(text, lambda: self._js(ttyd.js_send(data)))

    def _nav(self, text, name):
        return self._key(text, lambda: self._js(ttyd.js_nav(name)))

    def _arrow(self, name):
        return ArrowButton(name, lambda: self._js(ttyd.js_nav(name)))

    # ---- tab lifecycle -----------------------------------------------------
    def show(self) -> None:
        self._active = True
        if not cfg.IS_ANDROID:
            self.area.text = "The terminal only works on Android."
            return
        if self.web is not None:
            self.web.show()
            self._start_ticking()
        else:
            self._probe()

    def hide(self) -> None:
        self._active = False
        self._cancel_probe()
        if self._tick_event is not None:
            self._tick_event.cancel()
            self._tick_event = None
        if self.web is not None:
            self.web.hide()

    def destroy(self) -> None:
        self.hide()
        if self.web is not None:
            self.web.destroy()
            self.web = None

    def handle_back(self) -> bool:
        return False  # Back returns to the editor

    # ---- server ------------------------------------------------------------
    def start(self) -> None:
        if not cfg.IS_ANDROID:
            return
        if self.web is not None:
            self.destroy()
            self._active = True
        secret = self.url.rstrip("/").rsplit("/", 1)[-1]
        result = termux_bridge.execute(ttyd.start_command(secret), background=True)
        self.area.text = result.message + "\n\n" + SETUP_HELP
        if result.ok:
            self._waiting = 120
            self._cancel_probe()
            self._probe_event = Clock.schedule_once(lambda dt: self._probe(), 1.5)

    def reconnect(self) -> None:
        """Drop the page (ending its shell) and open a fresh one."""
        self.destroy()
        self.area.text = "Connecting..."
        self.show()

    def _cancel_probe(self) -> None:
        if self._probe_event is not None:
            self._probe_event.cancel()
            self._probe_event = None

    def _probe(self) -> None:
        def work():
            state = ttyd.probe(self.url)
            Clock.schedule_once(lambda dt: self._probed(state), 0)
        threading.Thread(target=work, daemon=True).start()

    def _probed(self, state: str) -> None:
        if not self._active or self.web is not None:
            return
        if state == "ok":
            self._connect()
        elif self._waiting > 0:
            self._waiting -= 1
            self._cancel_probe()
            self._probe_event = Clock.schedule_once(lambda dt: self._probe(), 1.5)
        else:
            self.area.text = "The terminal server is not running.\n\n" + SETUP_HELP

    def _connect(self) -> None:
        from app.core.android_webview import AndroidWebView
        self._waiting = 0
        self.web = AndroidWebView(on_state=lambda *_: None,
                                  on_exit=lambda: self.c.show_tab("editor"),
                                  on_touch=lambda: None, on_error=self.c.report_error)
        self.web.create(self.url)
        self.web.show()
        self._start_ticking()
        self.c.set_status("Terminal connected. Tap it to type.")

    # ---- keys --------------------------------------------------------------
    def _js(self, script: str) -> None:
        if self.web is None:
            self.c.set_status("Start the terminal first")
        else:
            self.web.run_js(script, self._on_modifiers)

    def _on_modifiers(self, result: str) -> None:
        parts = result.strip('"').split(",")
        if len(parts) == 3:
            self.btn_ctrl.set_active(parts[0] == "1")
            self.btn_alt.set_active(parts[1] == "1")
            self.btn_select.set_active(parts[2] == "1")
            self.btn_select.text = "Done" if parts[2] == "1" else "Select"

    def _paste(self) -> None:
        text = Clipboard.paste()
        if text:
            self._js(ttyd.js_paste(text))

    def _open_termux(self) -> None:
        try:
            termux_bridge.open_termux()
        except termux_bridge.TermuxError as exc:
            self.c.set_status(str(exc))

    # ---- sync --------------------------------------------------------------
    def _start_ticking(self) -> None:
        if self._tick_event is None:
            self._tick_event = Clock.schedule_interval(self._tick, 0.25)

    def _tick(self, _dt) -> None:
        x, y = self.area.to_window(self.area.x, self.area.y)
        self.web.set_bounds(x, Window.height - y - self.area.height,
                            self.area.width, self.area.height)
        self.web.run_js(ttyd.js_state(), self._on_modifiers)