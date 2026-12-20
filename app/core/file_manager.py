"""Workspace-confined file operations for Termux Code Studio.

Pure standard library (no Kivy / jnius), so it is unit-testable on desktop.

Safety model
  * Every path is resolved with realpath() and must stay inside the workspace
    root, so "..", absolute paths and symlinks pointing outside are rejected
    (PathTraversalError).
  * delete()/rename() act on a symlink itself, never on its target.
  * Writes are atomic (temp file + os.replace) so a crash or an Android kill
    never leaves a half-written script.
  * Open documents remember the on-disk mtime; saving refuses to overwrite a
    file that Termux (or anything else) changed meanwhile, unless force=True.

Errors: our own errors derive from FileManagerError; ordinary I/O problems
surface as the usual FileNotFoundError / FileExistsError / PermissionError ...
"""
from __future__ import annotations

import codecs
import os
import re
import shutil
import tempfile
import threading
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

from app.config import settings as cfg

# Directories that are listed but never expanded by tree().
IGNORED_DIRS = frozenset({".git", "__pycache__", "node_modules", ".venv", "venv", ".idea", ".gradle"})

# Android's shared storage (FUSE/FAT semantics) rejects these in file names.
_INVALID_NAME_CHARS = re.compile(r'[\x00-\x1f/\\:*?"<>|]')
_MAX_NAME_BYTES = 255


# --------------------------------------------------------------------------- #
# Errors
# --------------------------------------------------------------------------- #
class FileManagerError(Exception):
    """Base class for file manager errors."""


class PathTraversalError(FileManagerError):
    """A path resolves outside the workspace root."""


class InvalidNameError(FileManagerError):
    """A file or folder name is not allowed."""


class NotATextFileError(FileManagerError):
    """File is binary, not valid UTF-8, or too large to edit."""


class UnsavedChangesError(FileManagerError):
    def __init__(self, paths: List[str]):
        self.paths = list(paths)
        names = ", ".join(os.path.basename(p) for p in self.paths[:5])
        super().__init__(f"Unsaved changes in: {names}")


class ExternalModificationError(FileManagerError):
    """The file changed on disk since it was opened/saved here."""


# --------------------------------------------------------------------------- #
# Data classes
# --------------------------------------------------------------------------- #
@dataclass
class Entry:
    name: str
    path: str
    is_dir: bool
    is_symlink: bool = False
    size: int = 0
    mtime: float = 0.0


@dataclass
class TreeNode:
    name: str
    path: str
    is_dir: bool
    is_symlink: bool = False
    children: List["TreeNode"] = field(default_factory=list)
    truncated: bool = False  # directory not (fully) expanded: depth/entry limit, ignored or symlinked


@dataclass
class Document:
    path: str
    text: str
    saved_text: str
    bom: bool = False
    mtime_ns: int = 0

    @property
    def dirty(self) -> bool:
        return self.text != self.saved_text


def validate_name(name: str) -> str:
    """Return `name` if it is a legal single path component, else raise."""
    if not isinstance(name, str) or not name:
        raise InvalidNameError("Name must not be empty")
    if name in (".", ".."):
        raise InvalidNameError(f"Invalid name: {name!r}")
    if _INVALID_NAME_CHARS.search(name):
        raise InvalidNameError('Name must not contain / \\ : * ? " < > | or control characters')
    if name != name.strip() or name.endswith("."):
        raise InvalidNameError("Name must not start/end with spaces or end with a dot")
    if len(name.encode("utf-8")) > _MAX_NAME_BYTES:
        raise InvalidNameError("Name is too long")
    return name


# --------------------------------------------------------------------------- #
# FileManager
# --------------------------------------------------------------------------- #
class FileManager:
    def __init__(self, root: str, show_hidden: bool = False,
                 max_bytes: int = cfg.MAX_OPEN_BYTES):
        self._root = os.path.realpath(os.path.abspath(root))
        self.show_hidden = show_hidden
        self._max_bytes = max_bytes
        self._docs: Dict[str, Document] = {}
        self._lock = threading.RLock()

    # ---- paths ---------------------------------------------------------------
    @property
    def root(self) -> str:
        return self._root

    def set_root(self, root: str) -> None:
        with self._lock:
            dirty = self.dirty_paths()
            if dirty:
                raise UnsavedChangesError(dirty)
            self._docs.clear()
            self._root = os.path.realpath(os.path.abspath(root))

    def _inside(self, real: str) -> bool:
        try:
            return os.path.commonpath([self._root, real]) == self._root
        except ValueError:  # different drives / mixed absolute+relative
            return False

    def resolve(self, path: str = ".", follow_final: bool = True) -> str:
        """Absolute, symlink-free path inside the root, or PathTraversalError.

        follow_final=False keeps a final symlink component as-is (used by
        delete/rename so they never touch a link's target)."""
        p = os.fspath(path)
        if "\x00" in p:
            raise PathTraversalError("Invalid path")
        candidate = p if os.path.isabs(p) else os.path.join(self._root, p)
        if follow_final:
            real = os.path.realpath(candidate)
        else:
            candidate = os.path.normpath(candidate)
            real = os.path.join(os.path.realpath(os.path.dirname(candidate)),
                                os.path.basename(candidate))
        if not self._inside(real):
            raise PathTraversalError(f"Path is outside the workspace: {path!r}")
        return real

    def relative(self, path: str) -> str:
        real = self.resolve(path)
        return "." if real == self._root else os.path.relpath(real, self._root)

    def exists(self, path: str) -> bool:
        try:
            return os.path.lexists(self.resolve(path, follow_final=False))
        except FileManagerError:
            return False

    # ---- listing --------------------------------------------------------------
    def _hidden(self, name: str) -> bool:
        if name.startswith(".tcs-") and name.endswith(".tmp"):
            return True  # our own atomic-write temp files
        return name.startswith(".") and not self.show_hidden

    def list_dir(self, path: str = ".") -> List[Entry]:
        """Directories first, then files, case-insensitive. Symlinks that point
        outside the workspace are omitted."""
        real = self.resolve(path)
        if not os.path.isdir(real):
            raise NotADirectoryError(path)
        entries: List[Entry] = []
        with os.scandir(real) as it:
            for e in it:
                if self._hidden(e.name):
                    continue
                try:
                    is_link = e.is_symlink()
                    if is_link and not self._inside(os.path.realpath(e.path)):
                        continue
                    st = e.stat()  # follows links; may raise for broken ones
                    entries.append(Entry(e.name, os.path.join(real, e.name), e.is_dir(),
                                         is_link, 0 if e.is_dir() else st.st_size, st.st_mtime))
                except OSError:
                    continue
        entries.sort(key=lambda x: (not x.is_dir, x.name.lower()))
        return entries

    def tree(self, path: str = ".", max_depth: int = 4, max_entries: int = 5000) -> TreeNode:
        """Bounded recursive listing. Never follows symlinked directories and
        does not expand IGNORED_DIRS."""
        real = self.resolve(path)
        if not os.path.isdir(real):
            raise NotADirectoryError(path)
        node = TreeNode(os.path.basename(real) or real, real, True)
        self._fill(node, 0, max_depth, [max_entries])
        return node

    def _fill(self, node: TreeNode, depth: int, max_depth: int, budget: List[int]) -> None:
        if depth >= max_depth:
            node.truncated = True
            return
        try:
            entries = self.list_dir(node.path)
        except (OSError, FileManagerError):
            node.truncated = True
            return
        for e in entries:
            if budget[0] <= 0:
                node.truncated = True
                break
            budget[0] -= 1
            child = TreeNode(e.name, e.path, e.is_dir, e.is_symlink)
            node.children.append(child)
            if e.is_dir:
                if e.is_symlink or e.name in IGNORED_DIRS:
                    child.truncated = True
                else:
                    self._fill(child, depth + 1, max_depth, budget)

    # ---- create / rename / delete --------------------------------------------
    def create_file(self, path: str, content: str = "", overwrite: bool = False) -> str:
        real = self.resolve(path, follow_final=False)
        if real == self._root:
            raise InvalidNameError("Cannot create the workspace root")
        validate_name(os.path.basename(real))
        parent = os.path.dirname(real)
        if not os.path.isdir(parent):
            raise FileNotFoundError(f"Parent folder does not exist: {parent}")
        if os.path.lexists(real) and not overwrite:
            raise FileExistsError(f"Already exists: {os.path.basename(real)}")
        if os.path.isdir(real):
            raise IsADirectoryError(real)
        self._write_atomic(real, content, bom=False)
        with self._lock:
            self._docs.pop(real, None)
        return real

    def create_folder(self, path: str, parents: bool = True, exist_ok: bool = False) -> str:
        real = self.resolve(path, follow_final=False)
        if real == self._root:
            raise InvalidNameError("Cannot create the workspace root")
        rel = os.path.relpath(real, self._root)
        for part in rel.split(os.sep):
            validate_name(part)
        if parents:
            os.makedirs(real, exist_ok=exist_ok)
        else:
            try:
                os.mkdir(real)
            except FileExistsError:
                if not (exist_ok and os.path.isdir(real)):
                    raise
        return real

    def rename(self, path: str, new_name: str) -> str:
        """Rename in place (same parent folder). Returns the new path."""
        src = self.resolve(path, follow_final=False)
        if src == self._root:
            raise InvalidNameError("Cannot rename the workspace root")
        validate_name(new_name)
        if not os.path.lexists(src):
            raise FileNotFoundError(path)
        dst = os.path.join(os.path.dirname(src), new_name)
        if os.path.lexists(dst):
            raise FileExistsError(f"Already exists: {new_name}")
        os.rename(src, dst)
        self._rekey(src, dst)
        return dst

    def delete(self, path: str, recursive: bool = False, discard_unsaved: bool = False) -> None:
        src = self.resolve(path, follow_final=False)
        if src == self._root:
            raise InvalidNameError("Cannot delete the workspace root")
        if not os.path.lexists(src):
            raise FileNotFoundError(path)
        with self._lock:
            affected = [p for p in self._docs if p == src or p.startswith(src + os.sep)]
            dirty = [p for p in affected if self._docs[p].dirty]
            if dirty and not discard_unsaved:
                raise UnsavedChangesError(dirty)
            if os.path.islink(src) or os.path.isfile(src):
                os.unlink(src)
            elif recursive:
                shutil.rmtree(src)  # does not follow symlinks
            else:
                try:
                    os.rmdir(src)
                except OSError as exc:
                    raise FileManagerError("Folder is not empty (recursive delete required)") from exc
            for p in affected:
                self._docs.pop(p, None)

    # ---- raw read / write ------------------------------------------------------
    def _read_file(self, real: str) -> Tuple[str, bool, int]:
        if os.path.isdir(real):
            raise IsADirectoryError(real)
        if not os.path.isfile(real):
            raise FileNotFoundError(real)
        if os.path.getsize(real) > self._max_bytes:
            raise NotATextFileError(f"File is larger than {self._max_bytes // 1024} KB")
        with open(real, "rb") as fh:
            data = fh.read()
        if b"\x00" in data[:8192]:
            raise NotATextFileError("Binary file")
        bom = data.startswith(codecs.BOM_UTF8)
        try:
            text = data.decode("utf-8-sig")
        except UnicodeDecodeError as exc:
            raise NotATextFileError("File is not valid UTF-8") from exc
        return text, bom, os.stat(real).st_mtime_ns

    def _write_atomic(self, real: str, text: str, bom: bool) -> int:
        try:
            data = text.encode("utf-8")
        except UnicodeEncodeError as exc:
            raise FileManagerError(f"Text contains characters that cannot be saved as UTF-8: {exc}") from exc
        if bom:
            data = codecs.BOM_UTF8 + data
        fd, tmp = tempfile.mkstemp(prefix=".tcs-", suffix=".tmp", dir=os.path.dirname(real))
        try:
            with os.fdopen(fd, "wb") as fh:
                fh.write(data)
                fh.flush()
                os.fsync(fh.fileno())
            try:
                if os.path.exists(real):
                    shutil.copymode(real, tmp)
                else:
                    os.chmod(tmp, 0o644)
            except OSError:
                pass  # shared storage ignores modes
            os.replace(tmp, real)
        except BaseException:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise
        return os.stat(real).st_mtime_ns

    def read_text(self, path: str) -> str:
        """Read a UTF-8 text file (BOM stripped) without opening a document."""
        return self._read_file(self.resolve(path))[0]

    def write_text(self, path: str, text: str) -> str:
        """Write UTF-8 text atomically. Also syncs an open document, if any."""
        real = self.resolve(path)
        validate_name(os.path.basename(real))
        if os.path.isdir(real):
            raise IsADirectoryError(real)
        with self._lock:
            doc = self._docs.get(real)
            mtime = self._write_atomic(real, text, doc.bom if doc else False)
            if doc:
                doc.text = doc.saved_text = text
                doc.mtime_ns = mtime
        return real

    # ---- open documents / dirty tracking ----------------------------------------
    def open_document(self, path: str) -> Document:
        real = self.resolve(path)
        with self._lock:
            doc = self._docs.get(real)
            if doc is None:
                text, bom, mtime = self._read_file(real)
                doc = Document(real, text, text, bom, mtime)
                self._docs[real] = doc
            return doc

    def get_document(self, path: str) -> Optional[Document]:
        with self._lock:
            return self._docs.get(self.resolve(path))

    def update_buffer(self, path: str, text: str) -> bool:
        """Record the editor's current text. Returns the dirty state."""
        with self._lock:
            doc = self._docs.get(self.resolve(path))
            if doc is None:
                raise FileManagerError("Document is not open")
            doc.text = text
            return doc.dirty

    def is_dirty(self, path: Optional[str] = None) -> bool:
        with self._lock:
            if path is None:
                return any(d.dirty for d in self._docs.values())
            doc = self._docs.get(self.resolve(path))
            return bool(doc and doc.dirty)

    def dirty_paths(self) -> List[str]:
        with self._lock:
            return sorted(p for p, d in self._docs.items() if d.dirty)

    def open_paths(self) -> List[str]:
        with self._lock:
            return sorted(self._docs)

    def changed_on_disk(self, path: str) -> bool:
        """True if the file was modified/removed outside this editor."""
        real = self.resolve(path)
        with self._lock:
            doc = self._docs.get(real)
            if doc is None:
                return False
            try:
                st = os.stat(real)
            except OSError:
                return True
            if st.st_mtime_ns == doc.mtime_ns:
                return False
            # The timestamp differs, but some filesystems (Android shared storage)
            # change it without the content changing: identical content is no conflict.
            try:
                text, bom, _ = self._read_file(real)
            except (OSError, FileManagerError):
                return True
            if text == doc.saved_text and bom == doc.bom:
                doc.mtime_ns = st.st_mtime_ns
                return False
            return True

    def save_document(self, path: str, force: bool = False) -> str:
        real = self.resolve(path)
        with self._lock:
            doc = self._docs.get(real)
            if doc is None:
                raise FileManagerError("Document is not open")
            if not force and os.path.exists(real) and self.changed_on_disk(real):
                raise ExternalModificationError(
                    f"{os.path.basename(real)} changed on disk (e.g. from Termux). "
                    "Reload it, or save again with force=True to overwrite.")
            doc.mtime_ns = self._write_atomic(real, doc.text, doc.bom)
            doc.saved_text = doc.text
        return real

    def save_all(self, force: bool = False) -> Tuple[List[str], Dict[str, str]]:
        """Save every dirty document. Returns (saved paths, {path: error})."""
        saved: List[str] = []
        failed: Dict[str, str] = {}
        for p in self.dirty_paths():
            try:
                saved.append(self.save_document(p, force=force))
            except (OSError, FileManagerError) as exc:
                failed[p] = str(exc)
        return saved, failed

    def reload_document(self, path: str, discard_unsaved: bool = False) -> Document:
        real = self.resolve(path)
        with self._lock:
            doc = self._docs.get(real)
            if doc and doc.dirty and not discard_unsaved:
                raise UnsavedChangesError([real])
            text, bom, mtime = self._read_file(real)
            self._docs[real] = Document(real, text, text, bom, mtime)
            return self._docs[real]

    def close_document(self, path: str, discard_unsaved: bool = False) -> None:
        real = self.resolve(path)
        with self._lock:
            doc = self._docs.get(real)
            if doc and doc.dirty and not discard_unsaved:
                raise UnsavedChangesError([real])
            self._docs.pop(real, None)

    def _rekey(self, old: str, new: str) -> None:
        with self._lock:
            for p in [p for p in self._docs if p == old or p.startswith(old + os.sep)]:
                doc = self._docs.pop(p)
                doc.path = new + p[len(old):]
                self._docs[doc.path] = doc