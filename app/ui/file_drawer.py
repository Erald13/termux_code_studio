"""Collapsible workspace tree.

Contract (main.py): FileDrawer(controller=app), refresh().

* Tap a folder: expand / collapse it and make it the target for new items.
* Tap a file: controller.open_file(path) (main closes the drawer afterwards).
* "..." on a row: Rename, Delete, + File here, + Folder here.
* Header: + File / + Folder (created in the target folder), Reload.
* "Open folder": browse the phone and make any folder the workspace (saved in settings).

All file operations go through core.file_manager.FileManager, so nothing can
escape the workspace root. Prompts and confirmations are shown in an in-flow
panel at the bottom of the drawer (no popups), so nothing overlaps and the
keyboard simply shrinks the tree.
"""
from __future__ import annotations

import os
from typing import Callable, List, Optional

from kivy.clock import Clock
from kivy.graphics import Color, Triangle
from kivy.metrics import dp, sp
from kivy.uix.boxlayout import BoxLayout
from kivy.uix.gridlayout import GridLayout
from kivy.uix.scrollview import ScrollView
from kivy.uix.widget import Widget

from app.config import settings as cfg
from app.core.file_manager import Entry, FileManager, FileManagerError
from app.ui import theme as T


def _supported(name: str) -> bool:
    return (os.path.splitext(name)[1].lower() in cfg.SUPPORTED_EXTENSIONS
            or name in cfg.SUPPORTED_FILENAMES)


class _Chevron(Widget):
    """Triangle: right = collapsed, down = expanded, hidden for files."""

    def __init__(self, mode: str = "none", **kw):
        super().__init__(size_hint_x=None, width=dp(20), **kw)
        self.mode = mode
        with self.canvas:
            self._color = Color(*T.MUTED)
            self._tri = Triangle(points=[0, 0, 0, 0, 0, 0])
        self.bind(pos=self._update, size=self._update)
        self._update()

    def _update(self, *_):
        cx, cy = self.center
        a = dp(4)
        self._color.a = 0 if self.mode == "none" else 1
        if self.mode == "open":
            pts = [cx - a, cy + a * 0.5, cx + a, cy + a * 0.5, cx, cy - a * 0.8]
        else:
            pts = [cx - a * 0.5, cy + a, cx - a * 0.5, cy - a, cx + a * 0.8, cy]
        self._tri.points = pts


class _TreeRow(BoxLayout):
    def __init__(self, entry: Entry, depth: int, expanded: bool, tint, supported: bool,
                 on_tap: Callable[[Entry], None], on_menu: Callable[[Entry], None], **kw):
        indent = dp(4) + min(depth, 12) * dp(14)
        super().__init__(orientation="horizontal", size_hint_y=None, height=T.M.ROW_H,
                         padding=[indent, 0, 0, 0], **kw)
        if tint:
            T.paint(self, tint)
        mode = "none"
        if entry.is_dir:
            mode = "open" if expanded else "closed"
        self.add_widget(_Chevron(mode))
        if entry.is_dir:
            fg = T.syntax_color("function")
        else:
            fg = T.TEXT if supported else T.MUTED
        self.add_widget(T.FlatButton(entry.name, lambda: on_tap(entry), kind="ghost",
                                     left=True, fg=fg))
        self.add_widget(T.FlatButton("...", lambda: on_menu(entry), kind="ghost",
                                     size_hint_x=None, width=dp(40), fg=T.MUTED))


class FileDrawer(BoxLayout):
    MAX_ROWS_PER_DIR = 400
    MAX_DEPTH = 12

    def __init__(self, controller=None, **kw):
        super().__init__(orientation="vertical", **kw)
        self.c = controller
        s = controller.settings
        # Share the app's FileManager so open documents / dirty state stay in sync.
        self.fm = getattr(controller, "fm", None)
        if self.fm is None:
            self.fm = FileManager(s.workspace_root, show_hidden=s.show_hidden)
        self.expanded = set()
        self.target_dir: Optional[str] = None
        self.picking = False       # folder-picker mode (choose a new workspace)
        self.pick_dir = ""
        T.paint(self, T.SURFACE)
        T.edge(self, T.BORDER, "right")

        # ---- header ----------------------------------------------------------
        head = BoxLayout(size_hint_y=None, height=dp(44), padding=(dp(8), dp(4)), spacing=dp(4))
        self.title = T.label("", bold=True, shorten=True, shorten_from="right")
        head.add_widget(self.title)
        small = sp(12)
        head.add_widget(T.FlatButton("+ File", lambda: self._new("file"), size_hint_x=None,
                                     width=dp(56), font_size=small))
        head.add_widget(T.FlatButton("+ Folder", lambda: self._new("folder"), size_hint_x=None,
                                     width=dp(68), font_size=small))
        head.add_widget(T.FlatButton("Reload", self.refresh, size_hint_x=None,
                                     width=dp(56), font_size=small))
        T.edge(head, T.BORDER, "bottom")
        self.add_widget(head)

        # ---- workspace folder row ------------------------------------------------
        root_row = BoxLayout(size_hint_y=None, height=dp(36), padding=(dp(10), dp(2), dp(4), dp(2)),
                             spacing=dp(4))
        self.root_lbl = T.label("", font_name=T.mono_font(), font_size=T.M.FONT_SMALL,
                                color=T.MUTED, shorten=True, shorten_from="left")
        root_row.add_widget(self.root_lbl)
        self.open_btn = T.FlatButton("Open folder", self._toggle_pick, size_hint_x=None,
                                     width=dp(108), font_size=T.M.FONT_SMALL)
        root_row.add_widget(self.open_btn)
        self.add_widget(root_row)

        # ---- target / hidden toggle -------------------------------------------
        trow = BoxLayout(size_hint_y=None, height=dp(30), padding=(dp(10), 0, dp(4), 0), spacing=dp(4))
        self.target_lbl = T.label("", font_name=T.mono_font(), font_size=T.M.FONT_SMALL,
                                  color=T.MUTED, shorten=True, shorten_from="left")
        trow.add_widget(self.target_lbl)
        self.hidden_btn = T.FlatButton("", self._toggle_hidden, kind="ghost", size_hint_x=None,
                                       width=dp(104), font_size=T.M.FONT_SMALL, fg=T.MUTED)
        trow.add_widget(self.hidden_btn)
        self.add_widget(trow)

        # ---- tree ----------------------------------------------------------------
        self.scroll = ScrollView(bar_width=dp(3), scroll_type=["bars", "content"])
        self.grid = GridLayout(cols=1, size_hint_y=None, spacing=dp(1))
        self.grid.bind(minimum_height=self.grid.setter("height"))
        self.scroll.add_widget(self.grid)
        self.add_widget(self.scroll)

        # ---- bottom panel (menu / prompt / confirm), in flow ----------------------
        self.panel = GridLayout(cols=1, size_hint_y=None, height=0, spacing=dp(6), padding=dp(8))
        T.paint(self.panel, T.SURFACE2)
        T.edge(self.panel, T.BORDER, "top")
        self.panel.bind(minimum_height=self._fit_panel)
        T.set_visible(self.panel, False)
        self.add_widget(self.panel)

    # ---- helpers ----------------------------------------------------------------
    def _editor(self):
        return getattr(self.c, "editor", None)

    def _target(self) -> str:
        t = self.target_dir
        if t and os.path.isdir(t):
            return t
        return self.fm.root

    def _rel_label(self, path: str) -> str:
        try:
            rel = self.fm.relative(path)
        except FileManagerError:
            return "/"
        return "/" if rel == "." else rel + "/"

    def _update_header(self) -> None:
        self.root_lbl.text = self.fm.root
        self.open_btn.text = "Cancel" if self.picking else "Open folder"
        if self.picking:
            self.title.text = "Choose folder"
            self.target_lbl.text = "tap a folder to enter it"
        else:
            self.title.text = os.path.basename(self.fm.root) or self.fm.root
            self.target_lbl.text = "new items in " + self._rel_label(self._target())
        self.hidden_btn.text = "Hidden: " + ("on" if self.fm.show_hidden else "off")

    def _toggle_hidden(self) -> None:
        s = self.c.settings
        s.show_hidden = not s.show_hidden
        s.save()
        self.refresh()

    # ---- tree ---------------------------------------------------------------------
    def refresh(self, *_) -> None:
        s = self.c.settings
        root = os.path.realpath(os.path.abspath(s.workspace_root))
        if root != self.fm.root:
            try:
                self.fm.set_root(root)
            except FileManagerError as exc:  # unsaved changes: keep the shared manager
                self.c.set_status(str(exc))
                return
            self.expanded.clear()
            self.target_dir = None
        self.fm.show_hidden = s.show_hidden
        self._update_header()
        self.grid.clear_widgets()
        if self.picking:
            self._refresh_picker()
            return
        if not os.path.isdir(root):
            self.grid.add_widget(self._info(f"Workspace folder not found:\n{root}", 0, dp(64)))
            return
        self._add_dir(root, 0)

    def _info(self, text: str, depth: int, height: float = dp(36)):
        return T.label(text, size_hint_y=None, height=height, color=T.MUTED, font_size=sp(12),
                       padding=[dp(14) + depth * dp(14), 0])

    def _add_dir(self, path: str, depth: int) -> None:
        try:
            entries: List[Entry] = self.fm.list_dir(path)
        except (OSError, FileManagerError) as exc:
            self.grid.add_widget(self._info(f"Cannot read folder: {exc}", depth, dp(48)))
            return
        if not entries:
            self.grid.add_widget(self._info(
                "Empty. Use + File or + Folder." if depth == 0 else "(empty)", depth))
            return
        cur = getattr(self._editor(), "file_path", None)
        for e in entries[:self.MAX_ROWS_PER_DIR]:
            expanded = e.is_dir and e.path in self.expanded
            tint = None
            if not e.is_dir and cur and e.path == cur:
                tint = T.with_alpha(T.ACCENT, 0.18)
            elif e.is_dir and e.path == self.target_dir:
                tint = T.with_alpha(T.SURFACE3, 0.55)
            self.grid.add_widget(_TreeRow(e, depth, expanded, tint, _supported(e.name),
                                          self._tap, self._open_menu))
            if expanded and not e.is_symlink and depth < self.MAX_DEPTH:
                self._add_dir(e.path, depth + 1)
        if len(entries) > self.MAX_ROWS_PER_DIR:
            self.grid.add_widget(self._info(
                f"... {len(entries) - self.MAX_ROWS_PER_DIR} more not shown", depth))

    def _tap(self, e: Entry) -> None:
        if e.is_dir:
            self.target_dir = e.path
            if e.path in self.expanded:
                self.expanded.discard(e.path)
            else:
                self.expanded.add(e.path)
            self._close_panel()
            self.refresh()
        else:
            self.c.open_file(e.path)

    # ---- folder picker (choose any folder on the phone as the workspace) ----------------
    def _toggle_pick(self) -> None:
        if self.picking:
            self._cancel_pick()
        else:
            self._start_pick()

    def _start_pick(self) -> None:
        self._close_panel()
        start = self.fm.root
        while start and not os.path.isdir(start) and os.path.dirname(start) != start:
            start = os.path.dirname(start)
        self.pick_dir = start or os.path.sep
        self.picking = True
        self.refresh()

    def _cancel_pick(self) -> None:
        self.picking = False
        self.refresh()

    @staticmethod
    def _shortcuts():
        base = "/storage/emulated/0"
        candidates = [("Phone storage", base), ("Download", base + "/Download"),
                      ("Documents", base + "/Documents"),
                      ("Workspace", cfg.default_workspace_root())]
        if not cfg.IS_ANDROID:
            candidates.append(("Home", os.path.expanduser("~")))
        seen, out = set(), []
        for label, path in candidates:
            if os.path.isdir(path) and path not in seen:
                seen.add(path)
                out.append((label, path))
        return out

    def _refresh_picker(self) -> None:
        d = self.pick_dir
        grid = self.grid
        grid.add_widget(T.label(d, font_name=T.mono_font(), font_size=sp(12), size_hint_y=None,
                                height=dp(30), shorten=True, shorten_from="left",
                                padding=[dp(10), 0]))
        actions = BoxLayout(size_hint_y=None, height=dp(44), spacing=dp(6),
                            padding=(dp(8), dp(2)))
        actions.add_widget(T.FlatButton("Use this folder", lambda: self._use_folder(d), kind="accent"))
        actions.add_widget(T.FlatButton("Cancel", self._cancel_pick))
        grid.add_widget(actions)

        shortcuts = self._shortcuts()
        if shortcuts:
            rows = (len(shortcuts) + 1) // 2
            quick = GridLayout(cols=2, size_hint_y=None, spacing=dp(4), padding=(dp(8), dp(2)),
                               height=rows * dp(38) + (rows - 1) * dp(4) + dp(4))
            for label, path in shortcuts:
                quick.add_widget(T.FlatButton(label, (lambda p=path: self._pick_enter(p)),
                                              font_size=sp(12)))
            grid.add_widget(quick)

        parent = os.path.dirname(d)
        if parent and parent != d:
            grid.add_widget(self._pick_row(".. (up)", parent, muted=True))
        try:
            names = []
            with os.scandir(d) as it:
                for e in it:
                    if e.name.startswith(".") and not self.c.settings.show_hidden:
                        continue
                    try:
                        if e.is_dir():
                            names.append((e.name, e.path))
                    except OSError:
                        continue
        except OSError as exc:
            grid.add_widget(self._info(
                f"Cannot read this folder: {exc}\nTurn on 'All files access' for this app.", 0, dp(64)))
            return
        names.sort(key=lambda x: x[0].lower())
        if not names:
            grid.add_widget(self._info("No subfolders here. Tap 'Use this folder' to pick it.", 0, dp(40)))
        for name, path in names[:self.MAX_ROWS_PER_DIR]:
            grid.add_widget(self._pick_row(name + "/", path))
        if len(names) > self.MAX_ROWS_PER_DIR:
            grid.add_widget(self._info(f"... {len(names) - self.MAX_ROWS_PER_DIR} more not shown", 0))

    def _pick_row(self, text: str, path: str, muted: bool = False):
        return T.FlatButton(text, (lambda p=path: self._pick_enter(p)), kind="ghost", left=True,
                            size_hint_y=None, height=T.M.ROW_H,
                            fg=T.MUTED if muted else T.syntax_color("function"))

    def _pick_enter(self, path: str) -> None:
        self.pick_dir = path
        self.refresh()
        self.scroll.scroll_y = 1

    def _use_folder(self, path: str) -> None:
        new = os.path.realpath(path)
        if not os.path.isdir(new):
            self.c.set_status(f"Not a folder: {path}")
            return
        if new == self.fm.root:
            self._cancel_pick()
            return
        ed = self._editor()
        if ed is not None and getattr(ed, "is_dirty", False) and not self.c.save_current(silent=True):
            self.c.set_status("Save your changes before switching folders")
            return
        try:
            self.fm.set_root(new)
        except FileManagerError as exc:
            self.c.set_status(str(exc))
            return
        if ed is not None and getattr(ed, "file_path", None):
            close = getattr(ed, "close_file", None)
            if callable(close):
                close()
            self.c.refresh_title()
        clear = getattr(self.c, "_clear_conflict", None)
        if callable(clear):
            clear()
        s = self.c.settings
        s.workspace_root = new
        s.save()
        self.expanded.clear()
        self.target_dir = None
        self.picking = False
        self.refresh()
        self.c.set_status(f"Workspace: {new}")

    # ---- bottom panel ---------------------------------------------------------------
    def _fit_panel(self, *_) -> None:
        self.panel.height = self.panel.minimum_height if self.panel.children else 0

    def _show_panel(self, widgets) -> None:
        self.panel.clear_widgets()
        for w in widgets:
            self.panel.add_widget(w)
        T.set_visible(self.panel, True)
        Clock.schedule_once(self._fit_panel, 0)

    def _close_panel(self, *_) -> None:
        self.panel.clear_widgets()
        T.set_visible(self.panel, False)
        self.panel.height = 0

    @staticmethod
    def _row(*buttons) -> BoxLayout:
        row = BoxLayout(size_hint_y=None, height=dp(40), spacing=dp(6))
        for b in buttons:
            row.add_widget(b)
        return row

    @staticmethod
    def _caption(text: str, color=T.MUTED):
        return T.label(text, size_hint_y=None, height=dp(22), color=color, font_size=sp(12),
                       shorten=True, shorten_from="right")

    def _open_menu(self, e: Entry) -> None:
        self.target_dir = e.path if e.is_dir else os.path.dirname(e.path)
        self._update_header()
        base = self.target_dir
        self._show_panel([
            self._caption(e.name, T.TEXT),
            self._row(
                T.FlatButton("Rename", lambda: self._rename(e)),
                T.FlatButton("Delete", lambda: self._confirm_delete(e), kind="danger"),
                T.FlatButton("Close", self._close_panel, kind="ghost"),
            ),
            self._row(
                T.FlatButton("+ File here", lambda: self._new("file", base)),
                T.FlatButton("+ Folder here", lambda: self._new("folder", base)),
            ),
        ])

    def _prompt(self, title: str, initial: str, ok_text: str,
                on_ok: Callable[[str], Optional[str]], select_stem: bool = False) -> None:
        field = T.text_input("name", text=initial)
        error = T.label("", color=T.ERR_TEXT, font_size=sp(11), size_hint_y=None, height=dp(18))

        def submit(*_):
            name = field.text.strip()
            if not name:
                error.text = "Enter a name"
                return
            message = on_ok(name)
            if message:
                error.text = message
            else:
                self._close_panel()

        field.bind(on_text_validate=submit)
        self._show_panel([
            self._caption(title),
            field,
            error,
            self._row(T.FlatButton(ok_text, submit, kind="accent"),
                      T.FlatButton("Cancel", self._close_panel)),
        ])
        stem = len(os.path.splitext(initial)[0]) if select_stem else 0

        def focus(_dt):
            field.focus = True
            if stem:
                try:
                    field.select_text(0, stem)
                except Exception:
                    pass

        Clock.schedule_once(focus, 0.12)

    # ---- create / rename / delete ---------------------------------------------------
    def _new(self, kind: str, base: Optional[str] = None) -> None:
        base = base or self._target()
        what = "file" if kind == "file" else "folder"
        self._prompt(f"New {what} in {self._rel_label(base)}", "", "Create",
                     lambda name: self._create(kind, base, name))

    def _create(self, kind: str, base: str, name: str) -> Optional[str]:
        path = os.path.join(base, name)
        try:
            if kind == "file":
                real = self.fm.create_file(path)
            else:
                real = self.fm.create_folder(path)
        except (FileManagerError, OSError) as exc:
            return str(exc)
        self.expanded.add(base)
        if kind == "folder":
            self.expanded.add(real)
            self.target_dir = real
        self.refresh()
        self.c.set_status(f"Created {name}")
        if kind == "file":
            self.c.open_file(real)
        return None

    def _rename(self, e: Entry) -> None:
        def ok(name: str) -> Optional[str]:
            try:
                new = self.fm.rename(e.path, name)
            except (FileManagerError, OSError) as exc:
                return str(exc)
            self._rekey(e.path, new)
            self.refresh()
            self.c.set_status(f"Renamed to {name}")
            return None

        self._prompt(f"Rename {e.name}", e.name, "Rename", ok, select_stem=True)

    def _confirm_delete(self, e: Entry) -> None:
        note = f"Delete '{e.name}'?" + (" Everything inside it goes too." if e.is_dir else "")
        self._show_panel([
            T.wrapped_label(note, color=T.TEXT),
            self._row(T.FlatButton("Delete", lambda: self._delete(e), kind="danger"),
                      T.FlatButton("Cancel", self._close_panel)),
        ])

    def _delete(self, e: Entry) -> None:
        try:
            self.fm.delete(e.path, recursive=True, discard_unsaved=True)
        except (FileManagerError, OSError) as exc:
            self.c.set_status(f"Delete failed: {exc}")
            return
        self._forget(e.path)
        self._close_panel()
        self.refresh()
        self.c.set_status(f"Deleted {e.name}")

    # ---- keep editor / tree state in sync ----------------------------------------------
    @staticmethod
    def _under(path: Optional[str], root: str) -> bool:
        return bool(path) and (path == root or path.startswith(root + os.sep))

    def _rekey(self, old: str, new: str) -> None:
        def move(p):
            return new + p[len(old):] if self._under(p, old) else p

        self.expanded = {move(p) for p in self.expanded}
        if self.target_dir:
            self.target_dir = move(self.target_dir)
        ed = self._editor()
        cur = getattr(ed, "file_path", None)
        if ed is not None and self._under(cur, old):
            ed.file_path = move(cur)
            self.c.refresh_title()

    def _forget(self, path: str) -> None:
        self.expanded = {p for p in self.expanded if not self._under(p, path)}
        if self._under(self.target_dir, path):
            self.target_dir = None
        ed = self._editor()
        if ed is not None and self._under(getattr(ed, "file_path", None), path):
            close = getattr(ed, "close_file", None)
            if callable(close):
                close()
            else:
                ed.file_path = None
                ed.is_dirty = False
            self.c.refresh_title()