"""Browser tab: navigation row above a native Android WebView.

    [ < ] [ > ] [ address or search ............ ] [ Go ] [ Reload/Stop ]

The WebView is drawn by Android on top of the Kivy window, so it is kept exactly
over `self.area` and hidden whenever this tab is not shown.
"""
from __future__ import annotations

from kivy.clock import Clock
from kivy.core.window import Window
from kivy.metrics import dp, sp
from kivy.uix.boxlayout import BoxLayout

from app.config import settings as cfg
from app.core.web_address import HOME_URL, to_url
from app.ui import theme as T


class BrowserPane(BoxLayout):
    def __init__(self, controller=None, **kw):
        super().__init__(orientation="vertical", **kw)
        self.c = controller
        self.web = None
        self._poll = None
        self._last_url = ""
        self._loading = False
        T.paint(self, T.BG)

        bar = BoxLayout(size_hint_y=None, height=T.M.TOPBAR_H, padding=(dp(4), dp(4)), spacing=dp(4))
        T.paint(bar, T.SURFACE)
        T.edge(bar, T.BORDER, "bottom")

        def button(text, callback, width):
            return T.FlatButton(text, callback, size_hint_x=None, width=width, font_size=sp(12))

        self.btn_back = button("<", lambda: self.web and self.web.back(), dp(34))
        self.btn_fwd = button(">", lambda: self.web and self.web.forward(), dp(34))
        self.url_in = T.text_input("Search or enter address", height=T.M.BTN_H,
                                   padding=[dp(8), dp(10), dp(8), dp(8)])
        self.btn_reload = button("Reload", self._reload_or_stop, dp(56))
        for w in (self.btn_back, self.btn_fwd, self.url_in,
                  button("Go", self.go, dp(36)), button("Save", self.save, dp(44)),
                  self.btn_reload):
            bar.add_widget(w)
        self.add_widget(bar)
        self.url_in.bind(on_text_validate=lambda *_: self.go(), focus=self._on_url_focus)

        self.area = T.label("" if cfg.IS_ANDROID else "The browser only works on Android.",
                            halign="center", color=T.MUTED)
        self.add_widget(self.area)

    # ---- tab lifecycle -----------------------------------------------------
    def show(self) -> None:
        if not cfg.IS_ANDROID:
            return
        if self.web is None:
            from app.core.android_webview import AndroidWebView
            self.web = AndroidWebView(on_state=self._on_state, on_exit=self._exit,
                                      on_touch=self._unfocus_url, on_error=self.c.report_error)
            self.web.create(HOME_URL)
        self.web.show()
        if self._poll is None:
            self._poll = Clock.schedule_interval(self._tick, 0.25)

    def hide(self) -> None:
        self._unfocus_url()
        if self._poll is not None:
            self._poll.cancel()
            self._poll = None
        if self.web is not None:
            self.web.hide()

    def destroy(self) -> None:
        self.hide()
        if self.web is not None:
            self.web.destroy()
            self.web = None

    def handle_back(self) -> bool:
        """Android Back: go to the previous page. False if there is none."""
        if self.web is None or self.btn_back.disabled:
            return False
        self.web.back()
        return True

    # ---- actions -----------------------------------------------------------
    def go(self) -> None:
        url = to_url(self.url_in.text)
        self._unfocus_url()
        if url and self.web is not None:
            self.web.load(url)

    def save(self) -> None:
        """Download the file behind this page (or the page itself) to Download/."""
        if self.web is not None:
            self._unfocus_url()
            self.web.download_current()

    def _reload_or_stop(self) -> None:
        if self.web is not None:
            self.web.stop() if self._loading else self.web.reload()

    def _exit(self) -> None:
        self.c.show_tab("editor")

    def _unfocus_url(self) -> None:
        self.url_in.focus = False

    def _on_url_focus(self, _w, focused) -> None:
        if focused and self.web is not None:
            self.web.clear_focus()

    # ---- sync --------------------------------------------------------------
    def _tick(self, _dt) -> None:
        x, y = self.area.to_window(self.area.x, self.area.y)
        # Kivy's origin is bottom-left, Android's is top-left
        self.web.set_bounds(x, Window.height - y - self.area.height,
                            self.area.width, self.area.height)
        self.web.poll()

    def _on_state(self, url, title, progress, can_back, can_forward) -> None:
        if self._poll is None:
            return  # tab was left while this update was on its way
        if url != self._last_url and not self.url_in.focus:
            self._last_url = url
            self.url_in.text = url
            self.url_in.cursor = (0, 0)
        self._loading = progress < 100
        self.btn_reload.text = "Stop" if self._loading else "Reload"
        self.btn_back.disabled = not can_back
        self.btn_fwd.disabled = not can_forward
        self.c.set_status(f"Loading {progress}%" if self._loading else title)