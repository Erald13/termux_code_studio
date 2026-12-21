"""Turn address-bar text into a URL (pure stdlib)."""
from __future__ import annotations

import re
from urllib.parse import quote_plus

HOME_URL = "https://www.google.com"
SEARCH_URL = "https://www.google.com/search?q="

_HOST = re.compile(r"^(localhost|(\d{1,3}\.){3}\d{1,3}|([\w-]+\.)+[^\W\d_]{2,})(:\d+)?([/?#]\S*)?$")
_LOCAL = re.compile(r"^(localhost|127\.|10\.|192\.168\.)")


def to_url(text: str) -> str:
    """"" for empty input; http(s) kept; host names get a scheme; else search."""
    text = text.strip()
    if not text:
        return ""
    if text.lower().startswith(("http://", "https://")):
        return text
    if _HOST.match(text):
        # local dev servers (e.g. one started in Termux) rarely have TLS
        return ("http://" if _LOCAL.match(text) else "https://") + text
    return SEARCH_URL + quote_plus(text)