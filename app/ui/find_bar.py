"""Find / replace bar shown at the top of the editor pane.

    [ find ................ ] [3/12] [Aa] [Word] [.*] [X]
    [ replace ............. ] [Prev] [Next] [Replace] [All]

Contract: FindBar(pane); open(seed=None), close(refocus=True), is_open,
on_file_changed(). The bar is added to / removed from the pane's layout by
open() / close(); it is never present (not even at zero height) while closed. All matching logic is in core/search.py.

How it works with Kivy's TextInput
* The current match is shown as the editor's *selection*. select_text() draws it
  even though the keyboard belongs to the find field; the editor scrolls to it
  because the cursor is moved to the end of the match.
* Typing in the find field jumps to the first match at/after the current position
  (debounced, so a long file is not re-scanned on every key).
* Replace / Replace all edit through the TextInput's own delete + insert, so the
  normal Undo button works and the file is marked as modified.
* Replace all only rewrites the stretch of text between the first and last
  change, which keeps the cursor/scroll position and the undo entry small.
"""
from __future__ import annotations

from typing import List, Optional, Tuple

from kivy.clock import Clock
from kivy.metrics import dp, sp
from kivy.uix.boxlayout import BoxLayout

from app.core import search
from app.ui import theme as T


class FindBar(BoxLayout):
    ROW_H = dp(38)
    GAP = dp(3)

    def __init__(self, pane, **kw):
        super().__init__(orientation="vertical", size_hint_y=None,
                         height=2 * self.ROW_H + self.GAP + 2 * dp(3),
                         padding=(dp(4), dp(3)), spacing=self.GAP, **kw)
        self.pane = pane
        self.is_open = False
        self._debounce = None
        T.paint(self, T.SURFACE)
        T.edge(self, T.BORDER, "bottom")

        small = sp(12)
        mono = T.mono_font()

        def button(text, callback, width, **extra):
            return T.FlatButton(text, callback, size_hint_x=None, width=width, font_size=small, **extra)

        # ---- row 1: query, match counter, options, close ----------------------
        self.find_in = T.text_input("Find", height=self.ROW_H, text_validate_unfocus=False)
        self.count = T.label("", halign="right", size_hint_x=None, width=dp(50),
                             font_name=mono, font_size=sp(11), color=T.MUTED)
        self.btn_case = button("Aa", lambda: self._toggle(self.btn_case), dp(34))
        self.btn_word = button("Word", lambda: self._toggle(self.btn_word), dp(46))
        self.btn_regex = button(".*", lambda: self._toggle(self.btn_regex), dp(34), font_name=mono)
        self.btn_close = button("X", self.close, dp(34))
        row1 = self._row(self.find_in, self.count, self.btn_case, self.btn_word, self.btn_regex,
                         self.btn_close)

        # ---- row 2: replacement + actions ----------------------------------------
        self.repl_in = T.text_input("Replace with", height=self.ROW_H, text_validate_unfocus=False)
        row2 = self._row(
            self.repl_in,
            button("Prev", lambda: self.step(False), dp(42)),
            button("Next", lambda: self.step(True), dp(42)),
            button("Replace", self.replace_current, dp(62), kind="accent"),
            button("All", self.replace_all, dp(36)),
        )
        self.add_widget(row1)
        self.add_widget(row2)

        self.find_in.bind(text=self._on_query_changed,
                          on_text_validate=lambda *_: self.step(True))
        self.repl_in.bind(on_text_validate=lambda *_: self.replace_current())

    def _row(self, *widgets) -> BoxLayout:
        row = BoxLayout(orientation="horizontal", size_hint_y=None, height=self.ROW_H, spacing=self.GAP)
        for w in widgets:
            row.add_widget(w)
        return row

    # ---- open / close ---------------------------------------------------------------
    def open(self, seed: Optional[str] = None) -> None:
        sel = self._selection(self.pane.input) if seed else None
        self.is_open = True
        # The bar is only part of the widget tree while it is open. (A zero-height
        # bar would still hold its fixed-height rows; they would stick out over the
        # top bar, invisible but swallowing every touch there.)
        if self.parent is None:
            self.pane.add_widget(self, index=len(self.pane.children))   # first child = top
        if seed:
            self.find_in.text = seed
        # Giving the find field the keyboard makes Kivy drop the editor's selection,
        # so the first jump happens only after that switch.
        Clock.schedule_once(lambda dt: self._after_open(sel[0] if sel else None, bool(seed)), 0.05)

    def _after_open(self, pos: Optional[int], jump: bool) -> None:
        if not self.is_open:
            return
        self.find_in.focus = True
        Clock.schedule_once(lambda dt: self._finish_open(pos, jump), 0.08)

    def _finish_open(self, pos: Optional[int], jump: bool) -> None:
        if not self.is_open:
            return
        self.find_in.select_all()
        self.refresh(jump=jump, pos=pos)

    def close(self, refocus: bool = True) -> None:
        if not self.is_open:
            return
        self.is_open = False
        if self._debounce is not None:
            self._debounce.cancel()
            self._debounce = None
        self.find_in.focus = False
        self.repl_in.focus = False
        if self.parent is not None:
            self.pane.remove_widget(self)
        ed = self.pane.input
        ed.cancel_selection()
        if refocus and not ed.disabled:
            ed.focus = True

    def on_file_changed(self) -> None:
        """A different file was loaded (or the file was closed)."""
        if self.is_open:
            self.refresh(jump=False)

    # ---- options ---------------------------------------------------------------------
    def options(self) -> search.Options:
        return search.Options(case=self.btn_case._active, word=self.btn_word._active,
                              regex=self.btn_regex._active)

    def _toggle(self, button) -> None:
        button.set_active(not button._active)
        self.refresh(jump=True)

    # ---- helpers ---------------------------------------------------------------------
    def _status(self, text: str) -> None:
        setter = getattr(self.pane.c, "set_status", None)
        if callable(setter):
            setter(text)

    def _set_count(self, text: str, ok: bool = True) -> None:
        self.count.text = text
        self.count.color = T.MUTED if ok else T.ERR_TEXT

    def _editor(self):
        """The editor, or None (with a hint) while no file is open."""
        ed = self.pane.input
        if ed.disabled:
            self._status("Open a file first")
            return None
        return ed

    def _pattern(self):
        """Compiled pattern, or None (empty query / invalid regex, already reported)."""
        try:
            return search.compile_query(self.find_in.text, self.options())
        except search.SearchError as exc:
            self._set_count("err", ok=False)
            self._status(str(exc))
            return None

    @staticmethod
    def _selection(ed) -> Optional[Tuple[int, int]]:
        if not ed.selection_text:
            return None
        a, b = sorted((int(ed.selection_from), int(ed.selection_to)))
        return (a, b) if b > a else None

    def _goto(self, spans: List[search.Span], i: int, truncated: bool = False) -> None:
        ed = self.pane.input
        a, b = spans[i]
        ed.cursor = ed.get_cursor_from_index(b)   # scrolls the match into view
        ed.select_text(a, b)
        self._set_count("%d/%d%s" % (i + 1, len(spans), "+" if truncated else ""))

    # ---- searching ---------------------------------------------------------------------
    def _on_query_changed(self, *_) -> None:
        if self._debounce is not None:
            self._debounce.cancel()
        self._debounce = Clock.schedule_once(lambda dt: self.refresh(jump=True), 0.2)

    def refresh(self, jump: bool = True, pos: Optional[int] = None) -> None:
        """Recount matches; with jump=True also select the first one at/after `pos`
        (default: the current selection start, else the cursor)."""
        ed = self.pane.input
        self._debounce = None
        if ed.disabled or not self.find_in.text:
            self._set_count("")
            if jump and not ed.disabled:
                ed.cancel_selection()
            return
        pat = self._pattern()
        if pat is None:
            return
        spans, truncated = search.find_all(ed.text, pat)
        if not spans:
            self._set_count("0", ok=False)
            if jump:
                ed.cancel_selection()
            return
        sel = self._selection(ed)
        if jump:
            if pos is None:
                pos = sel[0] if sel else ed.cursor_index()
            self._goto(spans, search.next_index(spans, pos), truncated)
        else:
            i = search.index_of(spans, *sel) if sel else -1
            self._set_count(("%d/%d" % (i + 1, len(spans)) if i >= 0 else str(len(spans)))
                            + ("+" if truncated else ""))

    def step(self, forward: bool = True) -> None:
        ed = self._editor()
        pat = self._pattern() if ed is not None else None
        if pat is None:
            return
        spans, truncated = search.find_all(ed.text, pat)
        if not spans:
            self._set_count("0", ok=False)
            return
        sel = self._selection(ed)
        if sel:
            pos = sel[1] if forward else sel[0]
        else:
            pos = ed.cursor_index()
        i = search.next_index(spans, pos) if forward else search.prev_index(spans, pos)
        self._goto(spans, i, truncated)

    # ---- replacing ---------------------------------------------------------------------
    def _edit(self, a: int, b: int, new: str) -> None:
        """Replace text[a:b] with `new` through the TextInput (so Undo works)."""
        ed = self.pane.input
        keep = ed.auto_indent_on
        ed.auto_indent_on = False   # a replacement of exactly "\n" must stay exactly "\n"
        try:
            if b > a:
                ed.select_text(a, b)
                ed.delete_selection()
            ed.cursor = ed.get_cursor_from_index(a)
            if new:
                ed.insert_text(new)
        finally:
            ed.auto_indent_on = keep

    def replace_current(self) -> None:
        ed = self._editor()
        pat = self._pattern() if ed is not None else None
        if pat is None:
            return
        text = ed.text
        spans, truncated = search.find_all(text, pat)
        if not spans:
            self._set_count("0", ok=False)
            return
        sel = self._selection(ed)
        i = search.index_of(spans, *sel) if sel else -1
        if i < 0:   # not standing on a match yet: first jump to one
            pos = sel[0] if sel else ed.cursor_index()
            self._goto(spans, search.next_index(spans, pos), truncated)
            return
        try:
            new = search.replacement_for(pat, text, spans[i], self.repl_in.text, self.options().regex)
        except search.SearchError as exc:
            self._status(str(exc))
            return
        a, _b = spans[i]
        self._edit(a, spans[i][1], new)
        spans, truncated = search.find_all(ed.text, pat)
        if spans:
            self._goto(spans, search.next_index(spans, a + len(new)), truncated)
        else:
            ed.cancel_selection()
            self._set_count("0", ok=False)
        self._status("Replaced 1 occurrence")

    def replace_all(self) -> None:
        ed = self._editor()
        pat = self._pattern() if ed is not None else None
        if pat is None:
            return
        old = ed.text
        try:
            new, count = search.replace_all(old, pat, self.repl_in.text, self.options().regex)
        except search.SearchError as exc:
            self._status(str(exc))
            return
        if count == 0:
            self._set_count("0", ok=False)
            self._status("No matches")
            return
        lo, hi, segment = search.changed_range(old, new)
        self._edit(lo, hi, segment)
        ed.cancel_selection()
        self.refresh(jump=False)
        self._status("Replaced %d occurrence%s" % (count, "" if count == 1 else "s"))
