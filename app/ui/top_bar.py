"""Compact single-row header.

    [Files] (dot) filename ............ [Undo] [Redo] [Save] [Run] [Git]

Contract (main.py): TopBar(controller=app), set_title(text). main passes the
file name with a trailing " *" when the buffer is dirty; the bar turns that
into the orange dot and highlights Save.

Controller calls used: toggle_drawer, save_current, run_current, toggle_git,
set_status, plus editor.undo()/redo() when the editor provides them.
"""
from __future__ import annotations

from kivy.clock import Clock
from kivy.metrics import dp, sp
from kivy.uix.boxlayout import BoxLayout

from app.ui import theme as T


class TopBar(BoxLayout):
    def __init__(self, controller=None, **kw):
        super().__init__(orientation="horizontal", size_hint_y=None, height=T.M.TOPBAR_H,
                         padding=(dp(4), dp(4)), spacing=dp(4), **kw)
        self.c = controller
        T.paint(self, T.SURFACE)
        T.edge(self, T.BORDER, "bottom")

        small = sp(12)

        def button(text, callback, width):
            return T.FlatButton(text, callback, size_hint_x=None, width=width, font_size=small)

        self.btn_files = button("Files", self._on_files, dp(48))
        self.add_widget(self.btn_files)

        self.dot = T.StatusDot(color=T.DIRTY)
        self.add_widget(self.dot)

        self.title = T.label("No file", font_name=T.mono_font(), font_size=sp(13),
                             shorten=True, shorten_from="center")
        self.add_widget(self.title)

        self.btn_undo = button("Undo", lambda: self._editor_call("undo"), dp(42))
        self.btn_redo = button("Redo", lambda: self._editor_call("redo"), dp(42))
        self.btn_save = button("Save", self._on_save, dp(46))
        self.btn_run = button("Run", self._on_run, dp(38))
        self.btn_git = button("Git", self._on_git, dp(38))
        for btn in (self.btn_undo, self.btn_redo, self.btn_save, self.btn_run, self.btn_git):
            self.add_widget(btn)

        # Drawer / git sheet can be closed from elsewhere (Back key, open_file),
        # so mirror their state a few times per second instead of assuming it.
        self._poll = Clock.schedule_interval(self._sync, 0.25)

    # ---- public (called by main.py) -------------------------------------
    def set_title(self, text: str) -> None:
        dirty = text.endswith(" *")
        self.title.text = text[:-2] if dirty else text
        self.dot.set_active(dirty)
        self.btn_save.set_active(dirty)

    # ---- actions -----------------------------------------------------------
    def _on_files(self) -> None:
        self.c.toggle_drawer()
        self._sync()

    def _on_git(self) -> None:
        self.c.toggle_git()
        self._sync()

    def _on_save(self) -> None:
        self.c.save_current()

    def _on_run(self) -> None:
        self.c.run_current()

    def _editor_call(self, name: str) -> None:
        fn = getattr(getattr(self.c, "editor", None), name, None)
        if callable(fn):
            fn()
        else:
            self.c.set_status(f"{name.capitalize()} is not available in this editor")

    def _sync(self, *_) -> None:
        self.btn_files.set_active(bool(getattr(self.c, "drawer_open", False)))
        self.btn_git.set_active(bool(getattr(self.c, "git_open", False)))