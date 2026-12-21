"""Unit tests for app.core.search (pure stdlib, no Kivy needed).

Run from the repository root:  PYTHONPATH=. python -m pytest tests -q
"""
import random

import pytest

from app.core import search
from app.core.search import Options, SearchError


def pat(query, **opts):
    return search.compile_query(query, Options(**opts))


def spans(text, query, **opts):
    return search.find_all(text, pat(query, **opts))[0]


# --------------------------------------------------------------------------- #
# compile_query / find_all
# --------------------------------------------------------------------------- #
def test_empty_query_is_none():
    assert search.compile_query("") is None


def test_plain_text_is_literal_not_regex():
    assert spans("a.c abc a.c", "a.c") == [(0, 3), (8, 11)]


def test_case_insensitive_by_default_and_case_option():
    assert spans("Foo foo FOO", "foo") == [(0, 3), (4, 7), (8, 11)]
    assert spans("Foo foo FOO", "foo", case=True) == [(4, 7)]


def test_whole_word():
    text = "cat concat cat_ cat."
    assert spans(text, "cat", word=True) == [(0, 3), (16, 19)]
    assert spans(text, "cat") == [(0, 3), (7, 10), (11, 14), (16, 19)]


def test_whole_word_with_regex_alternation_is_grouped():
    # Without the (?:...) group the \b-style guards would bind to one branch only.
    assert spans("ab abc c", "ab|c", regex=True, word=True) == [(0, 2), (7, 8)]


def test_regex_and_multiline_anchors():
    text = "one\ntwo\nthree"
    assert spans(text, r"^t\w+", regex=True) == [(4, 7), (8, 13)]
    assert spans(text, r"e$", regex=True) == [(2, 3), (12, 13)]


def test_invalid_regex_raises_search_error():
    with pytest.raises(SearchError):
        search.compile_query("(unclosed", Options(regex=True))
    search.compile_query("(unclosed", Options(regex=False))  # fine as plain text


def test_empty_matches_are_ignored():
    assert spans("aaa bbb", "x*", regex=True) == []
    assert spans("axxa", "x*", regex=True) == [(1, 3)]


def test_match_limit_reports_truncation():
    found, truncated = search.find_all("a" * 10, pat("a"), limit=4)
    assert len(found) == 4 and truncated is True
    found, truncated = search.find_all("a" * 4, pat("a"), limit=4)
    assert len(found) == 4 and truncated is True   # reached the limit exactly
    found, truncated = search.find_all("a" * 3, pat("a"), limit=4)
    assert len(found) == 3 and truncated is False


def test_multiline_text_and_unicode():
    assert spans("é\nÉ", "é") == [(0, 1), (2, 3)]


# --------------------------------------------------------------------------- #
# navigation
# --------------------------------------------------------------------------- #
SP = [(2, 4), (10, 12), (20, 22)]


def test_next_index_and_wrap():
    assert search.next_index(SP, 0) == 0
    assert search.next_index(SP, 2) == 0       # a match starting exactly at pos counts
    assert search.next_index(SP, 3) == 1
    assert search.next_index(SP, 21) == 0      # past the last start wraps
    assert search.next_index([], 5) == -1


def test_prev_index_and_wrap():
    assert search.prev_index(SP, 25) == 2
    assert search.prev_index(SP, 20) == 1      # strictly before pos
    assert search.prev_index(SP, 2) == 2       # nothing before -> wraps to last
    assert search.prev_index([], 5) == -1


def test_next_after_a_selected_match_moves_on():
    # selecting SP[1] and pressing Next uses pos = its end
    assert search.next_index(SP, SP[1][1]) == 2
    # pressing Prev uses pos = its start
    assert search.prev_index(SP, SP[1][0]) == 0


def test_index_of_exact_match_only():
    assert search.index_of(SP, 10, 12) == 1
    assert search.index_of(SP, 10, 11) == -1
    assert search.index_of(SP, 11, 12) == -1
    assert search.index_of([], 0, 1) == -1


# --------------------------------------------------------------------------- #
# replacement
# --------------------------------------------------------------------------- #
def test_replacement_plain_is_literal():
    p = pat("a")
    assert search.replacement_for(p, "a", (0, 1), r"\1 \n $1", regex=False) == r"\1 \n $1"


def test_replacement_regex_groups_and_escapes():
    text = "john smith"
    p = pat(r"(\w+) (\w+)", regex=True)
    assert search.replacement_for(p, text, (0, 10), r"\2, \1", regex=True) == "smith, john"
    assert search.replacement_for(p, text, (0, 10), r"\2\n\1", regex=True) == "smith\njohn"
    named = pat(r"(?P<a>\w+) (?P<b>\w+)", regex=True)
    assert search.replacement_for(named, text, (0, 10), r"\g<b>-\g<a>", regex=True) == "smith-john"


def test_replacement_uses_lookbehind_context():
    text = "xa ya"
    p = pat(r"(?<=y)a", regex=True)
    assert search.replacement_for(p, text, (4, 5), "A", regex=True) == "A"


def test_bad_replacement_template_is_reported():
    p = pat("a")
    with pytest.raises(SearchError):
        search.replacement_for(p, "a", (0, 1), r"\9", regex=True)
    with pytest.raises(SearchError):
        search.replace_all("a", pat("a"), r"\q", regex=True)


def test_replace_all_counts_and_result():
    new, n = search.replace_all("a-A-a", pat("a"), "x", regex=False)
    assert (new, n) == ("x-x-x", 3)
    new, n = search.replace_all("a-A-a", pat("a", case=True), "x", regex=False)
    assert (new, n) == ("x-A-x", 2)


def test_replace_all_no_match_returns_same_text():
    assert search.replace_all("hello", pat("zzz"), "x", regex=False) == ("hello", 0)


def test_replace_all_regex_groups_and_empty_matches_untouched():
    new, n = search.replace_all("a1 b22", pat(r"(\w)(\d+)", regex=True), r"\2\1", regex=True)
    assert (new, n) == ("1a 22b", 2)
    new, n = search.replace_all("abc", pat("x*", regex=True), "-", regex=True)
    assert (new, n) == ("abc", 0)


def test_replace_all_with_empty_replacement_deletes():
    assert search.replace_all("a-b-c", pat("-"), "", regex=False) == ("abc", 2)


def test_replace_all_is_not_recursive():
    assert search.replace_all("aa", pat("a"), "aa", regex=False) == ("aaaa", 2)


# --------------------------------------------------------------------------- #
# changed_range
# --------------------------------------------------------------------------- #
def apply(old, lo, hi, seg):
    return old[:lo] + seg + old[hi:]


@pytest.mark.parametrize("old,new", [
    ("hello world", "hello brave world"),     # pure insertion
    ("hello brave world", "hello world"),     # pure deletion
    ("abcabc", "abXabc"),
    ("same", "same"),                         # nothing changed
    ("", "abc"),
    ("abc", ""),
    ("aaa", "aaaaaa"),                        # ambiguous prefix/suffix overlap
    ("aaaaaa", "aaa"),
    ("xaby", "xacby"),
])
def test_changed_range_roundtrip(old, new):
    lo, hi, seg = search.changed_range(old, new)
    assert 0 <= lo <= hi <= len(old)
    assert apply(old, lo, hi, seg) == new


def test_changed_range_is_minimal_for_a_local_edit():
    old = "line one\nline two\nline three\n"
    new, _ = search.replace_all(old, pat("two"), "2", regex=False)
    lo, hi, seg = search.changed_range(old, new)
    assert (old[lo:hi], seg) == ("two", "2")


def test_changed_range_random_roundtrip():
    rng = random.Random(1234)
    for _ in range(300):
        old = "".join(rng.choice("ab\n") for _ in range(rng.randint(0, 12)))
        new = "".join(rng.choice("ab\n") for _ in range(rng.randint(0, 12)))
        lo, hi, seg = search.changed_range(old, new)
        assert apply(old, lo, hi, seg) == new
