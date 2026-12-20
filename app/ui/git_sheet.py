"""Git sheet: quick Git actions sent to Termux, with a copyable command preview.

Contract (main.py): GitSheet(controller=app). Optional: refresh().

main.py shows this widget in an in-flow holder at the bottom of the content
area (45% of the height, min 180dp). The body is a ScrollView, so a short
holder (e.g. with the keyboard open) scrolls instead of clipping or overlapping.

Flow: a quick action builds a self-contained command
    cd '<repo>' && git ...
puts it in the preview box and sends it with termux_bridge.execute(), which uses
Termux's RUN_COMMAND intent or falls back to clipboard + opening Termux. The
preview is a read-only TextInput (select / copy) and has Copy and Send again.
Output appears in Termux itself; this sheet only reports whether the command
was sent.
"""
from __future__ import annotations

import os
import shlex

from kivy.core.clipboard import Clipboard
from kivy.metrics import dp, sp
from kivy.uix.boxlayout import BoxLayout
from kivy.uix.gridlayout import GridLayout
from kivy.uix.scrollview import ScrollView

from app.core import termux_bridge
from app.ui import theme as T


class GitSheet(BoxLayout):
    def __init__(self, controller=None, **kw):
        super().__init__(orientation="vertical", **kw)
        self.c = controller
        self.last_command = ""
        T.paint(self, T.SURFACE)
        T.edge(self, T.ACCENT, "top")
        mono = T.mono_font()
        small = sp(12)

        # ---- header (always visible) ---------------------------------------------
        header = BoxLayout(size_hint_y=None, height=dp(40), padding=(dp(8), dp(4)), spacing=dp(4))
        header.add_widget(T.label("Git", bold=True, color=T.ACCENT, size_hint_x=None, width=dp(30)))
        self.repo_lbl = T.label("", font_name=mono, font_size=T.M.FONT_SMALL, color=T.MUTED,
                                shorten=True, shorten_from="left")
        header.add_widget(self.repo_lbl)
        header.add_widget(T.FlatButton("Termux", self._open_termux, size_hint_x=None,
                                       width=dp(64), font_size=small))
        header.add_widget(T.FlatButton("Close", self._close, kind="ghost", size_hint_x=None,
                                       width=dp(54), font_size=small))
        T.edge(header, T.BORDER, "bottom")
        self.add_widget(header)

        # ---- scrolling body ----------------------------------------------------------
        scroll = ScrollView(bar_width=dp(3))
        body = GridLayout(cols=1, size_hint_y=None, spacing=dp(6),
                          padding=(dp(8), dp(6), dp(8), dp(8)))
        body.bind(minimum_height=body.setter("height"))

        quick = GridLayout(cols=4, size_hint_y=None, height=dp(40), spacing=dp(4))
        quick.add_widget(T.FlatButton("Status", self._status, font_size=small))
        quick.add_widget(T.FlatButton("Pull", self._pull, font_size=small))
        quick.add_widget(T.FlatButton("Add all", self._add_all, font_size=small))
        quick.add_widget(T.FlatButton("Push", self._push, font_size=small))
        body.add_widget(quick)

        commit_row = BoxLayout(size_hint_y=None, height=dp(40), spacing=dp(4))
        self.commit_in = T.text_input("Commit message", font_size=small)
        self.commit_in.bind(on_text_validate=lambda *_: self._commit())
        commit_row.add_widget(self.commit_in)
        commit_row.add_widget(T.FlatButton("Add + Commit", self._commit, kind="accent",
                                           size_hint_x=None, width=dp(104), font_size=small))
        body.add_widget(commit_row)

        custom_row = BoxLayout(size_hint_y=None, height=dp(40), spacing=dp(4))
        self.custom_in = T.text_input("Custom command, e.g. git log --oneline -5", font_size=small)
        self.custom_in.bind(on_text_validate=lambda *_: self._custom())
        custom_row.add_widget(self.custom_in)
        custom_row.add_widget(T.FlatButton("Run", self._custom, size_hint_x=None,
                                           width=dp(60), font_size=small))
        body.add_widget(custom_row)

        body.add_widget(T.label("Command preview (what is sent to Termux)", size_hint_y=None,
                                height=dp(20), color=T.MUTED, font_size=T.M.FONT_SMALL))
        self.preview = T.text_input("", multiline=True, readonly=True, font_size=sp(12),
                                    height=dp(76), hint_text_color=T.MUTED)
        self.preview.hint_text = "Pick an action above"
        body.add_widget(self.preview)

        actions = BoxLayout(size_hint_y=None, height=dp(38), spacing=dp(6))
        actions.add_widget(T.FlatButton("Copy", self._copy, font_size=small))
        actions.add_widget(T.FlatButton("Send again", self._resend, font_size=small))
        body.add_widget(actions)

        self.result = T.wrapped_label("", color=T.MUTED)
        body.add_widget(self.result)

        scroll.add_widget(body)
        self.add_widget(scroll)

        # main.py grows/shrinks the holder; update the repo path whenever we get room.
        self.bind(height=self._on_height)

    # ---- repo / commands ----------------------------------------------------------
    def repo_dir(self) -> str:
        root = os.path.abspath(self.c.settings.workspace_root)
        path = getattr(getattr(self.c, "editor", None), "file_path", None)
        start = os.path.dirname(path) if path else root
        d = start
        while True:
            if os.path.exists(os.path.join(d, ".git")):
                return d
            parent = os.path.dirname(d)
            if d == root or parent == d:
                break
            d = parent
        return root

    def refresh(self) -> str:
        d = self.repo_dir()
        self.repo_lbl.text = d
        return d

    def _on_height(self, _w, height) -> None:
        if height > 1:
            self.refresh()

    @staticmethod
    def _in_dir(directory: str, body: str) -> str:
        return f"cd {shlex.quote(directory)} && {body}"

    # ---- quick actions ---------------------------------------------------------------
    def _status(self) -> None:
        self._send(self._in_dir(self.refresh(), "git status"))

    def _pull(self) -> None:
        self._send(self._in_dir(self.refresh(), "git pull"))

    def _push(self) -> None:
        self._send(self._in_dir(self.refresh(), "git push"))

    def _add_all(self) -> None:
        self._send(self._in_dir(self.refresh(), "git add -A"))

    def _commit(self) -> None:
        message = self.commit_in.text.strip()
        if not message:
            self._report("Type a commit message first.", ok=False)
            return
        body = "git add -A && git commit -m " + shlex.quote(message)
        self._send(self._in_dir(self.refresh(), body))

    def _custom(self) -> None:
        typed = self.custom_in.text.strip()
        if not typed:
            self._report("Type a command first (it runs in the repo folder).", ok=False)
            return
        self._send(self._in_dir(self.refresh(), typed))

    # ---- sending ---------------------------------------------------------------------
    def _send(self, command: str) -> None:
        self.last_command = command
        self.preview.text = command
        try:
            res = termux_bridge.execute(command)
        except Exception as exc:  # execute() normally returns a RunResult instead of raising
            self._report(f"{type(exc).__name__}: {exc}", ok=False)
            return
        message = (res.message or "").strip()
        self._report(message or "Sent.", ok=res.ok)
        first = message.splitlines()[0] if message else ""
        self.c.set_status(first or ("Sent to Termux" if res.ok else "Termux bridge failed"))

    def _resend(self) -> None:
        command = self.preview.text.strip() or self.last_command
        if not command:
            self._report("Nothing to send yet.", ok=False)
            return
        self._send(command)

    def _copy(self) -> None:
        text = self.preview.text.strip()
        if not text:
            self._report("Nothing to copy yet.", ok=False)
            return
        try:
            Clipboard.copy(text)
        except Exception as exc:
            self._report(f"Could not copy: {exc}", ok=False)
            return
        self._report("Command copied.", ok=True)

    def _open_termux(self) -> None:
        try:
            termux_bridge.open_termux()
        except Exception as exc:
            self._report(str(exc), ok=False)

    def _close(self) -> None:
        self.c.close_git()

    def _report(self, text: str, ok: bool) -> None:
        self.result.color = T.OK if ok else T.ERR_TEXT
        self.result.text = text