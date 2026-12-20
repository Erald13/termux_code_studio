"""Unit tests for app.core.file_manager (pure stdlib, no Kivy needed).

Run from the repository root:  PYTHONPATH=. python -m pytest tests -q
"""
import codecs
import os

import pytest

from app.core.file_manager import (
    ExternalModificationError,
    FileManager,
    FileManagerError,
    InvalidNameError,
    NotATextFileError,
    PathTraversalError,
    UnsavedChangesError,
    validate_name,
)


# --------------------------------------------------------------------------- #
# Fixtures / helpers
# --------------------------------------------------------------------------- #
@pytest.fixture
def root(tmp_path):
    ws = tmp_path / "ws"
    ws.mkdir()
    return ws


@pytest.fixture
def fm(root):
    return FileManager(str(root))


def _symlink(target, link):
    try:
        os.symlink(str(target), str(link))
    except (OSError, NotImplementedError):
        pytest.skip("symlinks are not supported here")


def _touch_externally(path, text):
    """Rewrite a file behind the manager's back and make sure its mtime differs."""
    path.write_text(text, encoding="utf-8")
    st = os.stat(path)
    os.utime(path, ns=(st.st_atime_ns, st.st_mtime_ns + 5_000_000_000))


def _leftover_temp_files(directory):
    return [n for n in os.listdir(directory) if n.startswith(".tcs-") and n.endswith(".tmp")]


# --------------------------------------------------------------------------- #
# validate_name
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("name", ["main.py", "README", ".gitignore", "a b.txt", "é.txt", "a" * 255])
def test_validate_name_accepts(name):
    assert validate_name(name) == name


@pytest.mark.parametrize("name", [
    "", ".", "..", "a/b", "a\\b", "a:b", "a*b", "a?b", 'a"b', "a<b", "a>b", "a|b",
    "bad\nname", " leading", "trailing ", "dot.", "a" * 256,
])
def test_validate_name_rejects(name):
    with pytest.raises(InvalidNameError):
        validate_name(name)


# --------------------------------------------------------------------------- #
# Creating files and folders
# --------------------------------------------------------------------------- #
def test_create_file_with_content(fm, root):
    real = fm.create_file("hello.py", "print('hi')\n")
    assert real == os.path.join(fm.root, "hello.py")
    assert (root / "hello.py").read_text(encoding="utf-8") == "print('hi')\n"


def test_create_empty_file(fm, root):
    fm.create_file("empty.txt")
    assert (root / "empty.txt").read_bytes() == b""


def test_create_file_inside_subfolder(fm, root):
    fm.create_folder("pkg")
    fm.create_file("pkg/mod.py", "x = 1\n")
    assert (root / "pkg" / "mod.py").read_text() == "x = 1\n"


def test_create_file_refuses_existing_unless_overwrite(fm, root):
    fm.create_file("a.txt", "one")
    with pytest.raises(FileExistsError):
        fm.create_file("a.txt", "two")
    assert (root / "a.txt").read_text() == "one"
    fm.create_file("a.txt", "two", overwrite=True)
    assert (root / "a.txt").read_text() == "two"


def test_create_file_missing_parent(fm):
    with pytest.raises(FileNotFoundError):
        fm.create_file("nope/a.txt")


@pytest.mark.parametrize("name", ["bad:name.txt", "star*.txt", "trailing."])
def test_create_file_invalid_name(fm, name):
    with pytest.raises(InvalidNameError):
        fm.create_file(name)


def test_create_file_cannot_target_root_or_directory(fm, root):
    (root / "d").mkdir()
    with pytest.raises(InvalidNameError):
        fm.create_file(".")
    with pytest.raises(IsADirectoryError):
        fm.create_file("d", overwrite=True)


def test_create_file_overwrite_drops_stale_open_document(fm):
    fm.create_file("a.txt", "old")
    fm.open_document("a.txt")
    fm.create_file("a.txt", "new", overwrite=True)
    assert fm.open_paths() == []
    assert fm.open_document("a.txt").text == "new"


def test_create_folder_nested(fm, root):
    fm.create_folder("a/b/c")
    assert (root / "a" / "b" / "c").is_dir()


def test_create_folder_existing(fm):
    fm.create_folder("d")
    with pytest.raises(FileExistsError):
        fm.create_folder("d")
    fm.create_folder("d", exist_ok=True)  # no error


def test_create_folder_without_parents(fm):
    with pytest.raises(FileNotFoundError):
        fm.create_folder("a/b", parents=False)
    fm.create_folder("a")
    fm.create_folder("a/b", parents=False)
    fm.create_folder("a/b", parents=False, exist_ok=True)


def test_create_folder_validates_every_component(fm):
    with pytest.raises(InvalidNameError):
        fm.create_folder("ok/bad|name")
    with pytest.raises(InvalidNameError):
        fm.create_folder(".")


# --------------------------------------------------------------------------- #
# Reading / writing / editing / saving
# --------------------------------------------------------------------------- #
def test_read_and_write_text_roundtrip_unicode(fm):
    text = "caf\u00e9 \u2603 \U0001f600\n"
    fm.create_file("u.txt")
    fm.write_text("u.txt", text)
    assert fm.read_text("u.txt") == text


def test_write_text_leaves_no_temp_files(fm, root):
    fm.create_file("a.txt", "x")
    fm.write_text("a.txt", "y")
    assert _leftover_temp_files(root) == []


def test_write_text_unencodable_keeps_original(fm, root):
    fm.create_file("a.txt", "keep me")
    with pytest.raises(FileManagerError):
        fm.write_text("a.txt", "bad \ud800 surrogate")
    assert (root / "a.txt").read_text() == "keep me"
    assert _leftover_temp_files(root) == []


def test_write_text_to_directory_fails(fm, root):
    (root / "d").mkdir()
    with pytest.raises(IsADirectoryError):
        fm.write_text("d", "x")


def test_open_edit_save_cycle(fm, root):
    fm.create_file("a.txt", "one")
    doc = fm.open_document("a.txt")
    assert doc.text == "one" and not doc.dirty and not fm.is_dirty()

    assert fm.update_buffer("a.txt", "two") is True
    assert fm.is_dirty("a.txt") and fm.dirty_paths() == [doc.path]
    assert (root / "a.txt").read_text() == "one"  # nothing written yet

    assert fm.save_document("a.txt") == doc.path
    assert (root / "a.txt").read_text() == "two"
    assert not fm.is_dirty() and fm.dirty_paths() == []
    assert _leftover_temp_files(root) == []


def test_update_buffer_back_to_saved_text_is_clean(fm):
    fm.create_file("a.txt", "one")
    fm.open_document("a.txt")
    fm.update_buffer("a.txt", "two")
    assert fm.update_buffer("a.txt", "one") is False


def test_open_document_is_cached(fm):
    fm.create_file("a.txt", "x")
    assert fm.open_document("a.txt") is fm.open_document("a.txt")
    assert fm.get_document("a.txt") is not None
    assert fm.get_document("other.txt") is None


def test_update_and_save_require_open_document(fm):
    fm.create_file("a.txt", "x")
    with pytest.raises(FileManagerError):
        fm.update_buffer("a.txt", "y")
    with pytest.raises(FileManagerError):
        fm.save_document("a.txt")


def test_write_text_syncs_open_document(fm):
    fm.create_file("a.txt", "one")
    doc = fm.open_document("a.txt")
    fm.write_text("a.txt", "two")
    assert doc.text == doc.saved_text == "two" and not doc.dirty
    assert not fm.changed_on_disk("a.txt")


def test_crlf_is_preserved(fm, root):
    (root / "w.txt").write_bytes(b"a\r\nb\r\n")
    fm.open_document("w.txt")
    fm.update_buffer("w.txt", "a\r\nb\r\nc\r\n")
    fm.save_document("w.txt")
    assert (root / "w.txt").read_bytes() == b"a\r\nb\r\nc\r\n"


def test_utf8_bom_is_stripped_on_read_and_kept_on_save(fm, root):
    (root / "bom.txt").write_bytes(codecs.BOM_UTF8 + b"hi")
    doc = fm.open_document("bom.txt")
    assert doc.text == "hi" and doc.bom is True
    fm.update_buffer("bom.txt", "hello")
    fm.save_document("bom.txt")
    assert (root / "bom.txt").read_bytes() == codecs.BOM_UTF8 + b"hello"


def test_save_refuses_to_overwrite_external_change(fm, root):
    p = root / "a.txt"
    fm.create_file("a.txt", "orig")
    fm.open_document("a.txt")
    fm.update_buffer("a.txt", "mine")
    _touch_externally(p, "theirs")

    assert fm.changed_on_disk("a.txt")
    with pytest.raises(ExternalModificationError):
        fm.save_document("a.txt")
    assert p.read_text() == "theirs"
    assert fm.is_dirty("a.txt")  # edits are not lost

    fm.save_document("a.txt", force=True)
    assert p.read_text() == "mine"
    assert not fm.changed_on_disk("a.txt") and not fm.is_dirty("a.txt")


def test_touched_but_identical_file_is_not_a_conflict(fm, root):
    p = root / "a.txt"
    fm.create_file("a.txt", "orig")
    fm.open_document("a.txt")
    fm.update_buffer("a.txt", "mine")
    st = os.stat(p)
    os.utime(p, ns=(st.st_atime_ns, st.st_mtime_ns + 5_000_000_000))  # timestamp only
    assert not fm.changed_on_disk("a.txt")
    fm.save_document("a.txt")  # no force needed
    assert p.read_text() == "mine"


def test_changed_on_disk_when_deleted_and_for_unopened(fm, root):
    fm.create_file("a.txt", "x")
    assert fm.changed_on_disk("a.txt") is False  # not open
    fm.open_document("a.txt")
    (root / "a.txt").unlink()
    assert fm.changed_on_disk("a.txt") is True


def test_save_document_recreates_a_deleted_file(fm, root):
    fm.create_file("a.txt", "x")
    fm.open_document("a.txt")
    fm.update_buffer("a.txt", "y")
    (root / "a.txt").unlink()
    fm.save_document("a.txt")
    assert (root / "a.txt").read_text() == "y"


def test_save_all_reports_successes_and_failures(fm, root):
    fm.create_file("ok.txt", "1")
    fm.create_file("conflict.txt", "1")
    fm.create_file("clean.txt", "1")
    for n in ("ok.txt", "conflict.txt", "clean.txt"):
        fm.open_document(n)
    fm.update_buffer("ok.txt", "2")
    fm.update_buffer("conflict.txt", "2")
    _touch_externally(root / "conflict.txt", "external")

    saved, failed = fm.save_all()
    assert saved == [os.path.join(fm.root, "ok.txt")]
    assert list(failed) == [os.path.join(fm.root, "conflict.txt")]
    assert (root / "ok.txt").read_text() == "2"

    saved, failed = fm.save_all(force=True)
    assert failed == {} and (root / "conflict.txt").read_text() == "2"


def test_reload_document(fm, root):
    fm.create_file("a.txt", "one")
    fm.open_document("a.txt")
    fm.update_buffer("a.txt", "dirty")
    _touch_externally(root / "a.txt", "external")
    with pytest.raises(UnsavedChangesError):
        fm.reload_document("a.txt")
    doc = fm.reload_document("a.txt", discard_unsaved=True)
    assert doc.text == "external" and not doc.dirty
    assert not fm.changed_on_disk("a.txt")


def test_close_document(fm):
    fm.create_file("a.txt", "one")
    fm.open_document("a.txt")
    fm.update_buffer("a.txt", "two")
    with pytest.raises(UnsavedChangesError):
        fm.close_document("a.txt")
    fm.close_document("a.txt", discard_unsaved=True)
    assert fm.open_paths() == []


def test_set_root_requires_saved_documents(fm, tmp_path):
    other = tmp_path / "other"
    other.mkdir()
    fm.create_file("a.txt", "one")
    fm.open_document("a.txt")
    fm.update_buffer("a.txt", "two")
    with pytest.raises(UnsavedChangesError):
        fm.set_root(str(other))
    fm.save_document("a.txt")
    fm.set_root(str(other))
    assert fm.root == os.path.realpath(str(other))
    assert fm.open_paths() == []


# --------------------------------------------------------------------------- #
# Files that cannot be edited
# --------------------------------------------------------------------------- #
def test_binary_file_is_rejected(fm, root):
    (root / "b.bin").write_bytes(b"\x00\x01\x02binary")
    with pytest.raises(NotATextFileError):
        fm.open_document("b.bin")
    with pytest.raises(NotATextFileError):
        fm.read_text("b.bin")


def test_non_utf8_file_is_rejected(fm, root):
    (root / "latin.txt").write_bytes(b"caf\xe9 \xff\xfe")
    with pytest.raises(NotATextFileError):
        fm.open_document("latin.txt")


def test_too_large_file_is_rejected(root):
    small = FileManager(str(root), max_bytes=16)
    (root / "big.txt").write_text("x" * 100)
    with pytest.raises(NotATextFileError):
        small.open_document("big.txt")


def test_open_missing_file_and_directory(fm, root):
    (root / "d").mkdir()
    with pytest.raises(FileNotFoundError):
        fm.open_document("missing.txt")
    with pytest.raises(IsADirectoryError):
        fm.open_document("d")


# --------------------------------------------------------------------------- #
# Rename
# --------------------------------------------------------------------------- #
def test_rename_file(fm, root):
    fm.create_file("old.txt", "x")
    new = fm.rename("old.txt", "new.txt")
    assert new == os.path.join(fm.root, "new.txt")
    assert not (root / "old.txt").exists() and (root / "new.txt").read_text() == "x"


def test_rename_keeps_open_document_and_unsaved_text(fm, root):
    fm.create_file("old.txt", "x")
    doc = fm.open_document("old.txt")
    fm.update_buffer("old.txt", "edited")
    new = fm.rename("old.txt", "new.txt")
    assert doc.path == new and fm.open_paths() == [new]
    fm.save_document("new.txt")
    assert (root / "new.txt").read_text() == "edited"


def test_rename_folder_rekeys_documents_inside(fm):
    fm.create_folder("d/sub")
    fm.create_file("d/sub/a.txt", "x")
    fm.open_document("d/sub/a.txt")
    fm.rename("d", "e")
    expected = os.path.join(fm.root, "e", "sub", "a.txt")
    assert fm.open_paths() == [expected]
    assert fm.get_document("e/sub/a.txt").path == expected


def test_rename_errors(fm):
    fm.create_file("a.txt")
    fm.create_file("b.txt")
    with pytest.raises(FileExistsError):
        fm.rename("a.txt", "b.txt")
    with pytest.raises(FileNotFoundError):
        fm.rename("missing.txt", "c.txt")
    with pytest.raises(InvalidNameError):
        fm.rename("a.txt", "../escape.txt")
    with pytest.raises(InvalidNameError):
        fm.rename("a.txt", "sub/dir.txt")
    with pytest.raises(InvalidNameError):
        fm.rename("a.txt", "")
    with pytest.raises(InvalidNameError):
        fm.rename(".", "newroot")


# --------------------------------------------------------------------------- #
# Delete
# --------------------------------------------------------------------------- #
def test_delete_file(fm, root):
    fm.create_file("a.txt")
    fm.delete("a.txt")
    assert not (root / "a.txt").exists()
    with pytest.raises(FileNotFoundError):
        fm.delete("a.txt")


def test_delete_folder_needs_recursive(fm, root):
    fm.create_folder("d")
    fm.create_file("d/a.txt")
    with pytest.raises(FileManagerError):
        fm.delete("d")
    assert (root / "d" / "a.txt").exists()
    fm.delete("d", recursive=True)
    assert not (root / "d").exists()
    fm.create_folder("empty")
    fm.delete("empty")  # an empty folder needs no flag
    assert not (root / "empty").exists()


def test_delete_with_unsaved_changes(fm):
    fm.create_folder("d")
    fm.create_file("d/a.txt", "x")
    fm.open_document("d/a.txt")
    fm.update_buffer("d/a.txt", "y")
    with pytest.raises(UnsavedChangesError):
        fm.delete("d", recursive=True)
    assert fm.exists("d/a.txt")
    fm.delete("d", recursive=True, discard_unsaved=True)
    assert not fm.exists("d") and fm.open_paths() == []


def test_delete_root_is_refused(fm, root):
    with pytest.raises(InvalidNameError):
        fm.delete(".", recursive=True)
    assert root.exists()


# --------------------------------------------------------------------------- #
# Path traversal guard
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("path", ["..", "../outside.txt", "a/../../outside.txt", "../../../../etc/passwd"])
def test_relative_escape_is_rejected(fm, path):
    with pytest.raises(PathTraversalError):
        fm.resolve(path)
    with pytest.raises(PathTraversalError):
        fm.create_file(path)
    with pytest.raises(PathTraversalError):
        fm.read_text(path)
    with pytest.raises(PathTraversalError):
        fm.write_text(path, "x")
    with pytest.raises(PathTraversalError):
        fm.delete(path)
    with pytest.raises(PathTraversalError):
        fm.open_document(path)
    with pytest.raises(PathTraversalError):
        fm.rename(path, "x.txt")


def test_dotdot_that_stays_inside_is_fine(fm, root):
    fm.create_folder("a")
    fm.create_file("a/../ok.txt", "x")
    assert (root / "ok.txt").exists()


def test_absolute_paths(fm, root, tmp_path):
    outside = tmp_path / "outside.txt"
    outside.write_text("secret")
    with pytest.raises(PathTraversalError):
        fm.read_text(str(outside))
    with pytest.raises(PathTraversalError):
        fm.create_file(str(tmp_path / "new.txt"))
    inside = root / "in.txt"
    inside.write_text("fine")
    assert fm.read_text(str(inside)) == "fine"


def test_sibling_folder_with_same_prefix_is_outside(fm, tmp_path):
    evil = tmp_path / "ws-evil"
    evil.mkdir()
    (evil / "f.txt").write_text("x")
    with pytest.raises(PathTraversalError):
        fm.resolve(str(evil / "f.txt"))


def test_nul_byte_in_path(fm):
    with pytest.raises(PathTraversalError):
        fm.resolve("a\x00b")


def test_exists_and_relative(fm, root):
    fm.create_folder("d")
    fm.create_file("d/a.txt")
    assert fm.exists("d/a.txt") and not fm.exists("nope.txt")
    assert fm.exists("../ws") is True  # resolves back inside the root
    assert fm.exists("../elsewhere") is False  # outside never "exists"
    assert fm.relative("d/a.txt") == os.path.join("d", "a.txt")
    assert fm.relative(".") == "."


def test_symlink_pointing_outside_cannot_be_read_or_written(fm, root, tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "secret.txt").write_text("secret")
    _symlink(outside, root / "link")
    with pytest.raises(PathTraversalError):
        fm.read_text("link/secret.txt")
    with pytest.raises(PathTraversalError):
        fm.create_file("link/evil.txt", "x")
    with pytest.raises(PathTraversalError):
        fm.create_folder("link/newdir")
    assert not (outside / "evil.txt").exists()


def test_delete_symlink_removes_link_not_target(fm, root, tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "keep.txt").write_text("keep")
    _symlink(outside, root / "link")
    fm.delete("link", recursive=True)
    assert not os.path.lexists(root / "link")
    assert (outside / "keep.txt").read_text() == "keep"


def test_rename_symlink_renames_link_not_target(fm, root, tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    _symlink(outside, root / "link")
    fm.rename("link", "renamed")
    assert os.path.islink(root / "renamed") and outside.is_dir()


# --------------------------------------------------------------------------- #
# Listing / tree
# --------------------------------------------------------------------------- #
def test_list_dir_sorts_dirs_first_case_insensitive(fm):
    fm.create_file("b.txt")
    fm.create_file("A.txt")
    fm.create_folder("zdir")
    fm.create_folder("Adir")
    assert [e.name for e in fm.list_dir()] == ["Adir", "zdir", "A.txt", "b.txt"]


def test_list_dir_entry_fields(fm):
    fm.create_file("a.txt", "12345")
    fm.create_folder("d")
    by_name = {e.name: e for e in fm.list_dir()}
    assert by_name["a.txt"].size == 5 and not by_name["a.txt"].is_dir
    assert by_name["d"].is_dir and by_name["d"].size == 0


def test_list_dir_hidden_files_and_own_temp_files(fm, root):
    (root / ".secret").write_text("x")
    (root / ".tcs-abc123.tmp").write_text("x")
    (root / "shown.txt").write_text("x")
    assert [e.name for e in fm.list_dir()] == ["shown.txt"]
    fm.show_hidden = True
    assert [e.name for e in fm.list_dir()] == [".secret", "shown.txt"]  # temp file stays hidden


def test_list_dir_on_file_and_outside(fm):
    fm.create_file("a.txt")
    with pytest.raises(NotADirectoryError):
        fm.list_dir("a.txt")
    with pytest.raises(PathTraversalError):
        fm.list_dir("..")


def test_list_dir_omits_symlinks_leaving_the_workspace(fm, root, tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    _symlink(outside, root / "escape")
    fm.create_folder("real")
    _symlink(root / "real", root / "inside_link")
    names = [e.name for e in fm.list_dir()]
    assert "escape" not in names
    assert "real" in names and "inside_link" in names


def test_tree_structure_and_limits(fm):
    fm.create_folder("a/b/c")
    fm.create_file("a/b/c/deep.txt")
    fm.create_file("a/top.txt")
    fm.create_folder("node_modules")
    fm.create_file("node_modules/pkg.js")

    tree = fm.tree()
    top = {c.name: c for c in tree.children}
    assert set(top) == {"a", "node_modules"}
    assert top["node_modules"].truncated and top["node_modules"].children == []  # ignored dir
    assert [c.name for c in top["a"].children] == ["b", "top.txt"]

    shallow = fm.tree(max_depth=1)
    a = next(c for c in shallow.children if c.name == "a")
    assert a.truncated and a.children == []

    capped = fm.tree(max_entries=1)
    assert capped.truncated and len(capped.children) == 1