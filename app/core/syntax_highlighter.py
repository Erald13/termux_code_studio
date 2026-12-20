"""Lightweight regex highlighter (Python, JS/TS, HTML, CSS, JSON, Bash,
Markdown, YAML) with an IDE-style dark theme (One Dark palette).

Pure standard library. Each language is one compiled "master" regex built
from ordered rules; at any position the first matching rule wins, so order
encodes priority (comments and strings before keywords, etc.).

Typical use
    lang = detect_language("script.py")
    spans = highlight(text, lang)            # [Token(start, end, kind), ...]
    markup = to_markup(text, lang)           # Kivy Label markup ([color=#..])
    lines = highlight_lines(text, lang)      # per line: [(col0, col1, kind)]
    rgba = color_rgba("keyword")             # for canvas instructions

Limits: whole-text regex scan, so the file size is capped (MAX_CHARS); this is
a heuristic highlighter, not a parser (no embedded CSS/JS in HTML, no regex
literals in JS, no nested Markdown).
"""
from __future__ import annotations

import bisect
import os
import re
from dataclasses import dataclass
from typing import Dict, List, Optional, Sequence, Tuple

MAX_CHARS = 300_000  # above this, highlighting is skipped (returns no tokens)

# --------------------------------------------------------------------------- #
# Theme (One Dark)
# --------------------------------------------------------------------------- #
BACKGROUND = "#282c34"
FOREGROUND = "#abb2bf"
CURSOR = "#528bff"
SELECTION = "#3e4451"
LINE_NUMBER = "#4b5263"

THEME: Dict[str, str] = {
    "keyword": "#c678dd",
    "string": "#98c379",
    "comment": "#7f848e",
    "number": "#d19a66",
    "constant": "#d19a66",
    "function": "#61afef",
    "builtin": "#56b6c2",
    "type": "#e5c07b",
    "decorator": "#e5c07b",
    "self": "#e06c75",
    "variable": "#e06c75",
    "tag": "#e06c75",
    "attr": "#d19a66",
    "key": "#e06c75",
    "selector": "#e5c07b",
    "property": "#56b6c2",
    "preprocessor": "#7f848e",
    "punctuation": "#abb2bf",
    "heading": "#61afef",
    "bold": "#e5c07b",
    "italic": "#c678dd",
    "link": "#56b6c2",
    "code": "#98c379",
    "quote": "#7f848e",
    "marker": "#d19a66",
}


@dataclass(frozen=True)
class Token:
    start: int
    end: int
    kind: str


def color_hex(kind: str) -> str:
    return THEME.get(kind, FOREGROUND)


def color_rgba(kind_or_hex: str) -> Tuple[float, float, float, float]:
    h = THEME.get(kind_or_hex, kind_or_hex).lstrip("#")
    return (int(h[0:2], 16) / 255, int(h[2:4], 16) / 255, int(h[4:6], 16) / 255, 1.0)


# --------------------------------------------------------------------------- #
# Lexer engine
# --------------------------------------------------------------------------- #
class _Lexer:
    def __init__(self, rules: Sequence[Tuple[str, str]]):
        self._kinds = [k for k, _ in rules]
        master = "|".join(f"(?P<t{i}>{pat})" for i, (_, pat) in enumerate(rules))
        self._re = re.compile(master, re.MULTILINE)

    def tokens(self, text: str) -> List[Token]:
        out: List[Token] = []
        kinds = self._kinds
        for m in self._re.finditer(text):
            if m.end() > m.start():
                out.append(Token(m.start(), m.end(), kinds[int(m.lastgroup[1:])]))
        return out


def _words(*names: str) -> str:
    return r"\b(?:" + "|".join(names) + r")\b"


# Numbers: no capturing groups anywhere in rule patterns (see _Lexer).
_NUM = (r"(?<![\w.])(?:0[xX][0-9a-fA-F_]+|0[bB][01_]+|0[oO][0-7_]+|"
        r"(?:\d[\d_]*)?\.?\d[\d_]*(?:[eE][+-]?\d+)?[jJ]?)(?!\w)")

# --------------------------------------------------------------------------- #
# Language rules
# --------------------------------------------------------------------------- #
_PY_KW = ("and", "as", "assert", "async", "await", "break", "class", "continue", "def", "del",
          "elif", "else", "except", "finally", "for", "from", "global", "if", "import", "in",
          "is", "lambda", "nonlocal", "not", "or", "pass", "raise", "return", "try", "while",
          "with", "yield")
_PY_BUILTINS = ("print", "len", "range", "int", "str", "float", "list", "dict", "set", "tuple",
                "bool", "bytes", "bytearray", "open", "isinstance", "issubclass", "type", "super",
                "enumerate", "zip", "map", "filter", "sorted", "reversed", "sum", "min", "max",
                "abs", "any", "all", "repr", "id", "hash", "iter", "next", "input", "getattr",
                "setattr", "hasattr", "delattr", "callable", "format", "vars", "dir", "object",
                "property", "staticmethod", "classmethod", "round", "pow", "divmod", "chr", "ord",
                "Exception", "ValueError", "TypeError", "KeyError", "IndexError", "OSError",
                "RuntimeError", "AttributeError", "ImportError", "StopIteration", "NotImplementedError")

_PY_STR_PREFIX = r"(?:[rRbBuUfF]{1,2})?"
_PYTHON = [
    ("comment", r"#[^\n]*"),
    ("string", _PY_STR_PREFIX + r'"""[\s\S]*?(?:"""|\Z)'),
    ("string", _PY_STR_PREFIX + r"'''[\s\S]*?(?:'''|\Z)"),
    ("string", _PY_STR_PREFIX + r'"(?:\\.|[^"\\\n])*"?'),
    ("string", _PY_STR_PREFIX + r"'(?:\\.|[^'\\\n])*'?"),
    ("decorator", r"^[ \t]*@[A-Za-z_][\w.]*"),
    ("function", r"(?<=\bdef )[A-Za-z_]\w*"),
    ("type", r"(?<=\bclass )[A-Za-z_]\w*"),
    ("constant", _words("True", "False", "None", "Ellipsis", "NotImplemented")),
    ("self", _words("self", "cls")),
    ("keyword", _words(*_PY_KW)),
    ("builtin", _words(*_PY_BUILTINS)),
    ("number", _NUM),
    ("function", r"\b[A-Za-z_]\w*(?=\()"),
    ("type", r"\b[A-Z][A-Za-z0-9]*[a-z]\w*\b"),
]

_JS_KW = ("break", "case", "catch", "class", "const", "continue", "debugger", "default", "delete",
          "do", "else", "export", "extends", "finally", "for", "function", "if", "import", "in",
          "instanceof", "let", "new", "of", "return", "super", "switch", "this", "throw", "try",
          "typeof", "var", "void", "while", "with", "yield", "async", "await", "static", "from", "as")
_TS_KW = ("interface", "type", "enum", "implements", "namespace", "declare", "abstract", "readonly",
          "private", "public", "protected", "keyof", "infer", "is", "satisfies", "module")
_TS_TYPES = ("string", "number", "boolean", "any", "unknown", "never", "object", "symbol", "bigint")
_JS_BUILTINS = ("console", "window", "document", "Math", "JSON", "Object", "Array", "Promise", "Map",
                "Set", "Date", "Error", "RegExp", "Number", "String", "Boolean", "parseInt",
                "parseFloat", "require", "module", "exports", "process", "setTimeout",
                "setInterval", "fetch")


def _js_rules(ts: bool):
    rules = [
        ("comment", r"/\*[\s\S]*?(?:\*/|\Z)"),
        ("comment", r"//[^\n]*"),
        ("string", r'"(?:\\.|[^"\\\n])*"?'),
        ("string", r"'(?:\\.|[^'\\\n])*'?"),
        ("string", r"`(?:\\[\s\S]|[^`\\])*(?:`|\Z)"),
        ("function", r"(?<=\bfunction )[A-Za-z_$][\w$]*"),
        ("type", r"(?<=\bclass )[A-Za-z_$][\w$]*"),
        ("constant", _words("true", "false", "null", "undefined", "NaN", "Infinity")),
    ]
    if ts:
        rules.append(("type", _words(*_TS_TYPES)))
        rules.append(("keyword", _words(*_JS_KW, *_TS_KW)))
    else:
        rules.append(("keyword", _words(*_JS_KW)))
    rules += [
        ("builtin", _words(*_JS_BUILTINS)),
        ("number", _NUM),
        ("function", r"\b[A-Za-z_$][\w$]*(?=\()"),
        ("type", r"\b[A-Z][A-Za-z0-9_$]*[a-z]\w*\b"),
    ]
    return rules


_HTML = [
    ("comment", r"<!--[\s\S]*?(?:-->|\Z)"),
    ("preprocessor", r"(?i:<!doctype[^>]*>)"),
    ("tag", r"</?[A-Za-z][\w:.-]*"),
    ("tag", r"/?>"),
    ("string", r'(?<==)(?:"[^"]*"|\'[^\']*\')'),
    ("attr", r"[A-Za-z_:@][\w:.@-]*(?=\s*=)"),
    ("constant", r"&#?\w+;"),
]

_CSS = [
    ("comment", r"/\*[\s\S]*?(?:\*/|\Z)"),
    ("string", r'"(?:\\.|[^"\\\n])*"?'),
    ("string", r"'(?:\\.|[^'\\\n])*'?"),
    ("keyword", r"@[A-Za-z-]+"),
    ("number", r"#(?:[0-9a-fA-F]{8}|[0-9a-fA-F]{6}|[0-9a-fA-F]{3,4})(?![\w-])"),
    ("property", r"(?<![\w-])[A-Za-z-][\w-]*(?=\s*:(?!:)\s*[^;{}]*[;}])"),
    ("constant", r"!important"),
    ("number", r"(?<![\w#.-])-?(?:\d*\.)?\d+(?:%|[a-zA-Z]{1,4})?(?![\w-])"),
    ("function", r"(?<![\w-])[A-Za-z-][\w-]*(?=\()"),
    ("builtin", r"::?[A-Za-z-]+(?=[^;{}]*\{)"),  # pseudo-class/element, only inside a selector
    ("selector", r"[.#][A-Za-z_][\w-]*"),
]

_JSON = [
    ("key", r'"(?:\\.|[^"\\\n])*"(?=\s*:)'),
    ("string", r'"(?:\\.|[^"\\\n])*"?'),
    ("number", r"-?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?"),
    ("constant", _words("true", "false", "null")),
    ("punctuation", r"[{}\[\],:]"),
]

_BASH_KW = ("if", "then", "else", "elif", "fi", "for", "while", "until", "do", "done", "case", "esac",
            "in", "function", "select", "return", "exit", "break", "continue", "local", "export",
            "readonly", "declare", "unset", "shift", "source", "alias", "time")
_BASH_BUILTINS = ("echo", "cd", "pwd", "printf", "read", "test", "eval", "exec", "set", "trap",
                  "kill", "ls", "cat", "grep", "sed", "awk", "mkdir", "rm", "cp", "mv", "chmod",
                  "chown", "touch", "find", "git", "python", "python3", "pip", "pkg", "apt", "node",
                  "npm", "curl", "wget", "tar", "sudo", "ssh", "make")
_BASH = [
    ("preprocessor", r"\A#![^\n]*"),
    ("comment", r"(?<![^\s;|&(])#[^\n]*"),
    ("string", r'"(?:\\[\s\S]|[^"\\])*(?:"|\Z)'),
    ("string", r"'[^']*(?:'|\Z)"),
    ("variable", r"\$(?:\{[^}\n]*\}?|\(\(|\(|[A-Za-z_]\w*|[0-9@*#?$!-])"),
    ("function", r"\b[A-Za-z_][\w-]*(?=\s*\(\))"),
    ("keyword", _words(*_BASH_KW)),
    ("builtin", _words(*_BASH_BUILTINS)),
    ("attr", r"(?<=\s)--?[A-Za-z][\w-]*"),
    ("number", r"(?<![\w.-])\d+(?![\w.-])"),
    ("punctuation", r"[|&;<>]+"),
]

_MARKDOWN = [
    ("code", r"^[ \t]*```[\s\S]*?(?:^[ \t]*```[ \t]*$|\Z)"),
    ("heading", r"^#{1,6}[ \t].*$"),
    ("quote", r"^>.*$"),
    ("marker", r"^(?:-{3,}|\*{3,}|_{3,})[ \t]*$"),
    ("marker", r"^[ \t]*(?:[-*+]|\d+[.)])(?=[ \t])"),
    ("code", r"`[^`\n]+`"),
    ("link", r"!?\[[^\]\n]*\]\([^)\n]*\)"),
    ("link", r"<https?://[^>\s]+>"),
    ("bold", r"\*\*[^*\n]+\*\*|__[^_\n]+__"),
    ("italic", r"(?<![*\w])\*[^*\s][^*\n]*\*(?![*\w])|(?<![_\w])_[^_\s][^_\n]*_(?![_\w])"),
]

_YAML = [
    ("comment", r"(?:^|(?<=\s))#[^\n]*"),
    ("preprocessor", r"^(?:---|\.\.\.)[ \t]*$"),
    ("key", r"^[ \t]*(?:-[ \t]+)*[\w.\-/\"'][\w.\-/ \"']*?(?=:(?:[ \t]|$))"),
    ("string", r'"(?:\\.|[^"\\\n])*"'),
    ("string", r"'(?:''|[^'\n])*'"),
    ("variable", r"[&*][\w-]+"),
    ("type", r"!\S+"),
    ("constant", r"\b(?:true|false|yes|no|on|off|null|True|False|Null|NULL)\b|~"),
    ("number", r"(?<![\w.-])-?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?(?![\w.-])"),
    ("marker", r"(?<=\s)[|>][+-]?(?=[ \t]*$)"),
    ("punctuation", r"^[ \t]*-(?=[ \t])"),
]

_RULES = {
    "python": _PYTHON,
    "javascript": _js_rules(False),
    "typescript": _js_rules(True),
    "html": _HTML,
    "css": _CSS,
    "json": _JSON,
    "bash": _BASH,
    "markdown": _MARKDOWN,
    "yaml": _YAML,
}
SUPPORTED_LANGUAGES = tuple(_RULES)
_lexers: Dict[str, _Lexer] = {}

_ALIASES = {
    "py": "python", "python3": "python", "js": "javascript", "jsx": "javascript", "node": "javascript",
    "ts": "typescript", "tsx": "typescript", "htm": "html", "xml": "html", "scss": "css",
    "sh": "bash", "shell": "bash", "zsh": "bash", "md": "markdown", "yml": "yaml",
}
_EXT = {
    ".py": "python", ".pyi": "python", ".js": "javascript", ".mjs": "javascript",
    ".cjs": "javascript", ".jsx": "javascript", ".ts": "typescript", ".tsx": "typescript",
    ".html": "html", ".htm": "html", ".xml": "html", ".css": "css", ".scss": "css",
    ".json": "json", ".sh": "bash", ".bash": "bash", ".zsh": "bash", ".md": "markdown",
    ".markdown": "markdown", ".yml": "yaml", ".yaml": "yaml",
}
_NAMES = {".bashrc": "bash", ".profile": "bash", ".zshrc": "bash", ".bash_profile": "bash"}


def normalize_language(language: Optional[str]) -> Optional[str]:
    if not language:
        return None
    key = language.strip().lower()
    key = _ALIASES.get(key, key)
    return key if key in _RULES else None


def detect_language(filename: str = "", first_line: str = "") -> Optional[str]:
    """Language from the file name, falling back to a #! line. None = plain text."""
    base = os.path.basename(filename or "")
    lang = _NAMES.get(base) or _EXT.get(os.path.splitext(base)[1].lower())
    if lang:
        return lang
    if first_line.startswith("#!"):
        fl = first_line.lower()
        for needle, name in (("python", "python"), ("node", "javascript"),
                             ("bash", "bash"), ("/sh", "bash"), ("zsh", "bash")):
            if needle in fl:
                return name
    return None


# --------------------------------------------------------------------------- #
# Public API
# --------------------------------------------------------------------------- #
def highlight(text: str, language: Optional[str]) -> List[Token]:
    """Sorted, non-overlapping tokens. Unlisted ranges are plain text."""
    lang = normalize_language(language)
    if lang is None or not text or len(text) > MAX_CHARS:
        return []
    lexer = _lexers.get(lang)
    if lexer is None:
        lexer = _lexers[lang] = _Lexer(_RULES[lang])
    return lexer.tokens(text)


def highlight_lines(text: str, language: Optional[str]) -> List[List[Tuple[int, int, str]]]:
    """Per-line spans (col_start, col_end, kind); multi-line tokens are split."""
    lines = text.split("\n")
    starts: List[int] = []
    pos = 0
    for ln in lines:
        starts.append(pos)
        pos += len(ln) + 1
    result: List[List[Tuple[int, int, str]]] = [[] for _ in lines]
    for tok in highlight(text, language):
        i = bisect.bisect_right(starts, tok.start) - 1
        s = tok.start
        while s < tok.end and i < len(lines):
            line_end = starts[i] + len(lines[i])
            e = min(tok.end, line_end)
            if e > s:
                result[i].append((s - starts[i], e - starts[i], tok.kind))
            s = line_end + 1
            i += 1
    return result


def escape_markup(s: str) -> str:
    """Escape text for Kivy markup."""
    return s.replace("&", "&amp;").replace("[", "&bl;").replace("]", "&br;")


def to_markup(text: str, language: Optional[str], default_color: str = FOREGROUND) -> str:
    """Kivy Label markup: [color=#rrggbb]...[/color] around each token."""
    out: List[str] = []
    pos = 0
    for tok in highlight(text, language):
        if tok.start > pos:
            out.append(escape_markup(text[pos:tok.start]))
        out.append(f"[color={color_hex(tok.kind)}]{escape_markup(text[tok.start:tok.end])}[/color]")
        pos = tok.end
    out.append(escape_markup(text[pos:]))
    return "".join(out)