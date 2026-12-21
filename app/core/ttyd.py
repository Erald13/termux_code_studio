"""The Terminal tab's server side: ttyd running inside Termux (pure stdlib).

ttyd listens on 127.0.0.1 only, under a random secret path, so other apps and
web pages cannot reach the shell without knowing it.
"""
from __future__ import annotations

import json
import os
import secrets
import urllib.error
import urllib.request

PORT = 7681


def token(data_dir: str) -> str:
    """The secret path segment, created once and kept in app-private storage."""
    path = os.path.join(data_dir, "terminal_token")
    try:
        with open(path, encoding="ascii") as fh:
            value = fh.read().strip()
        if value:
            return value
    except OSError:
        pass
    value = secrets.token_urlsafe(18)
    with open(path, "w", encoding="ascii") as fh:
        fh.write(value)
    return value


def url(secret: str) -> str:
    return f"http://127.0.0.1:{PORT}/{secret}/"


def start_command(secret: str) -> str:
    """Install ttyd if needed, stop a stale copy, then serve a login shell."""
    return (
        "command -v ttyd >/dev/null || pkg install -y ttyd; "
        f"pkill -f '^ttyd -p {PORT}'; "
        f"exec ttyd -p {PORT} -i 127.0.0.1 -b /{secret} -W -O "
        "-t disableLeaveAlert=true -t fontSize=14 bash -l")


def probe(address: str) -> str:
    """"ok" = our server, "other" = something else on the port, "down" = none."""
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(address, timeout=2):
            return "ok"
    except urllib.error.HTTPError:
        return "other"
    except (OSError, ValueError):
        return "down"


# Installs sticky Ctrl/Alt into ttyd's xterm.js page (safe to run repeatedly).
# Evaluates to "" until the terminal exists, then to "<ctrl>,<alt>".
_SETUP = r"""
var t = window.term;
if (!t || !t._core) return "";
if (!window.tcs) {
  var m = window.tcs = {ctrl: false, alt: false};
  var core = t._core.coreService, send = core.triggerDataEvent.bind(core);
  m.send = function (d) { send(d, true); };
  core.triggerDataEvent = function (d, user) {
    if (user && (m.ctrl || m.alt)) {
      if (m.ctrl && d.length === 1) {
        var c = d.toUpperCase().charCodeAt(0);
        if (c >= 64 && c <= 95) d = String.fromCharCode(c & 31);
        else if (d === " ") d = "\x00";
        else if (d === "/") d = "\x1f";
      }
      if (m.alt && d.charAt(0) !== "\x1b") d = "\x1b" + d;
      m.ctrl = m.alt = false;
    }
    send(d, user);
  };
}
var m = window.tcs;
"""
_STATE = ('return (m.ctrl ? 1 : 0) + "," + (m.alt ? 1 : 0) + ","'
          ' + (document.getElementById("tcs-select") ? 1 : 0);')

# xterm.js text cannot be long-pressed, so show it as ordinary selectable text
_SELECT = r"""
var o = document.getElementById("tcs-select");
if (o) { o.remove(); t.focus(); }
else {
  var b = t.buffer.active, text = "";
  for (var i = 0; i < b.length; i++) {
    var line = b.getLine(i);
    if (i && !line.isWrapped) text += "\n";
    text += line.translateToString(true);
  }
  o = document.createElement("pre");
  o.id = "tcs-select";
  o.textContent = text.replace(/\s+$/, "");
  o.style.cssText = "position:fixed;top:0;left:0;right:0;bottom:0;z-index:9999;" +
    "margin:0;padding:8px;overflow:auto;background:#1e1f24;color:#eee;" +
    "font:13px monospace;white-space:pre-wrap;word-break:break-all;" +
    "user-select:text;-webkit-user-select:text";
  document.body.appendChild(o);
  o.scrollTop = o.scrollHeight;
  t.blur();
}
"""

# name -> (CSI parameter, final byte)
_NAV = {"up": ("", "A"), "down": ("", "B"), "right": ("", "C"), "left": ("", "D"),
        "home": ("", "H"), "end": ("", "F"), "pgup": ("5", "~"), "pgdn": ("6", "~")}


def _script(body: str = "") -> str:
    return "(function(){" + _SETUP + body + _STATE + "})()"


def js_state() -> str:
    return _script()


def js_toggle(modifier: str) -> str:
    """modifier: "ctrl" or "alt"."""
    return _script(f"m.{modifier} = !m.{modifier};")


def js_select() -> str:
    """Open or close the selectable copy of the terminal text."""
    return _script(_SELECT)


def js_send(data: str) -> str:
    """Send as if typed, so an armed Ctrl/Alt applies to it."""
    return _script(f"m.send({json.dumps(data)});")


def js_paste(text: str) -> str:
    """Insert text without applying modifiers or pressing Enter for the user."""
    return _script(f"m.ctrl = m.alt = false; t.paste({json.dumps(text)});")


def js_nav(name: str) -> str:
    param, final = _NAV[name]
    return _script(
        "var mod = 1 + (m.alt ? 2 : 0) + (m.ctrl ? 4 : 0);"
        "m.ctrl = m.alt = false;"
        f"var p = '{param}', f = '{final}', seq;"
        "if (mod > 1) seq = '\\x1b[' + (p || '1') + ';' + mod + f;"
        "else if (!p && t.modes.applicationCursorKeysMode) seq = '\\x1bO' + f;"
        "else seq = '\\x1b[' + p + f;"
        "m.send(seq);")