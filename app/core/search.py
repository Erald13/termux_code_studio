"""Find / replace logic (pure stdlib, no Kivy - unit-testable).

The UI (ui/find_bar.py) only deals with widgets; everything about *what* matches
and *what the replacement is* lives here.

  compile_query(query, Options) -> compiled regex (plain text is escaped)
  find_all(text, pattern)       -> ([(start, end), ...], truncated)
  next_index / prev_index       -> which match to jump to (wraps around)
  replacement_for(...)          -> replacement text for one match
  replace_all(...)              -> (new_text, count)
  changed_range(old, new)       -> smallest (lo, hi, segment) edit that turns
                                   old into new, so "Replace all" can touch only
                                   the part of the file that really changes

Empty matches (e.g. the regex ``x*``) are ignored everywhere: they cannot be
selected, and Replace all leaves them alone.
"""
from __future__ import annotations

import re
from bisect import bisect_left
from dataclasses import dataclass
from typing import List, Optional, Pattern, Tuple

Span = Tuple[int, int]
MAX_MATCHES = 50_000


class SearchError(Exception):
    """A user-facing problem (invalid regex, bad replacement template)."""


@dataclass(frozen=True)
class Options:
    case: bool = False    # match case
    word: bool = False    # whole words only
    regex: bool = False   # query is a regular expression


def compile_query(query: str, opts: Options = Options()) -> Optional[Pattern[str]]:
    """Compile `query`; None for an empty query. Raises SearchError if invalid."""
    if not query:
        return None
    body = query if opts.regex else re.escape(query)
    if opts.word:
        body = r"(?<!\w)(?:%s)(?!\w)" % body
    flags = re.MULTILINE | (0 if opts.case else re.IGNORECASE)
    try:
        return re.compile(body, flags)
    except re.error as exc:
        raise SearchError("Invalid regex: %s" % exc) from None


def find_all(text: str, pattern: Pattern[str], limit: int = MAX_MATCHES) -> Tuple[List[Span], bool]:
    """All non-empty matches, in order. The bool says the list was cut at `limit`."""
    spans: List[Span] = []
    for m in pattern.finditer(text):
        if m.end() == m.start():
            continue
        spans.append((m.start(), m.end()))
        if len(spans) >= limit:
            return spans, True
    return spans, False


def next_index(spans: List[Span], pos: int) -> int:
    """First match starting at or after `pos`; wraps to the first. -1 if none."""
    if not spans:
        return -1
    i = bisect_left([s for s, _ in spans], pos)
    return i if i < len(spans) else 0


def prev_index(spans: List[Span], pos: int) -> int:
    """Last match starting before `pos`; wraps to the last. -1 if none."""
    if not spans:
        return -1
    i = bisect_left([s for s, _ in spans], pos) - 1
    return i if i >= 0 else len(spans) - 1


def index_of(spans: List[Span], start: int, end: int) -> int:
    """Index of the match that is exactly [start, end), else -1."""
    i = bisect_left([s for s, _ in spans], start)
    return i if i < len(spans) and spans[i] == (start, end) else -1


def _expand(match: "re.Match[str]", template: str) -> str:
    try:
        return match.expand(template)
    except (re.error, IndexError) as exc:
        raise SearchError("Bad replacement: %s" % exc) from None


def replacement_for(pattern: Pattern[str], text: str, span: Span, template: str, regex: bool) -> str:
    """Replacement text for the match at `span`.

    Plain mode inserts `template` literally. Regex mode understands \\1, \\g<name>,
    \\n, \\t ... like re.sub."""
    if not regex:
        return template
    m = pattern.match(text, span[0])
    if m is None or m.end() != span[1]:
        m = pattern.search(text, span[0])
    if m is None:
        return template
    return _expand(m, template)


def replace_all(text: str, pattern: Pattern[str], template: str, regex: bool) -> Tuple[str, int]:
    """(new_text, number_of_replacements)."""
    count = 0

    def sub(m: "re.Match[str]") -> str:
        nonlocal count
        if m.end() == m.start():
            return m.group(0)
        count += 1
        return _expand(m, template) if regex else template

    return pattern.sub(sub, text), count


def changed_range(old: str, new: str) -> Tuple[int, int, str]:
    """Smallest edit turning `old` into `new`: old[lo:hi] is replaced by `segment`,
    i.e. new == old[:lo] + segment + old[hi:]."""
    n = min(len(old), len(new))
    i = 0
    while i < n and old[i] == new[i]:
        i += 1
    j = 0
    while j < n - i and old[-1 - j] == new[-1 - j]:
        j += 1
    return i, len(old) - j, new[i:len(new) - j]
