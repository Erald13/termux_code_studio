"""Android bridge to Termux (pyjnius + Intents).

Importable on desktop: jnius is only imported lazily, and the high-level
helpers return a RunResult(ok=False, ...) instead of raising when not on
Android.

Strategy for running something in Termux (see execute()):
  1. `com.termux.RUN_COMMAND` service intent, if Termux is installed and the
     `com.termux.permission.RUN_COMMAND` permission is granted.
  2. Otherwise / on failure: copy a ready-to-run command to the clipboard and
     open Termux, so the user only has to paste and press Enter.

One-time Termux setup (the intent is silently refused without it):
    mkdir -p ~/.termux && echo "allow-external-apps=true" >> ~/.termux/termux.properties
    termux-reload-settings        # then fully close and reopen Termux
Android cannot tell us whether that property is set, so a successful dispatch
is reported as "sent", with a hint if nothing shows up.

Public API
    diagnose() -> Diagnostics          is_termux_installed()   has_run_command_permission()
    request_run_command_permission()   open_termux()           copy_to_clipboard(text)
    run_command(path, args, workdir)   run_shell(command, workdir)
    execute(command, workdir)          git_status(directory)   run_file(path)
    write_helper_script(name, content) run_helper_script(name, content, workdir)
"""
from __future__ import annotations

import os
import re
import shlex
import tempfile
from dataclasses import dataclass, field
from typing import List, Optional, Sequence

from app.config import settings as cfg

# --------------------------------------------------------------------------- #
# Messages
# --------------------------------------------------------------------------- #
MSG_NOT_ANDROID = "The Termux bridge only works on Android."
MSG_NOT_INSTALLED = (
    "Termux (com.termux) was not found. Install Termux from F-Droid or its GitHub releases "
    "(the Google Play build is outdated and has no RUN_COMMAND support). If it is installed, "
    "this app's manifest is missing the <queries> entry for com.termux.")
MSG_PERMISSION = (
    "Permission 'com.termux.permission.RUN_COMMAND' is not granted. Allow it when asked, or via "
    "Settings > Apps > Termux Code Studio > Permissions (\"Run commands in Termux environment\").")
MSG_EXTERNAL_APPS = (
    "If nothing happened in Termux, enable external apps: open Termux and run\n"
    "  mkdir -p ~/.termux && echo \"allow-external-apps=true\" >> ~/.termux/termux.properties\n"
    "  termux-reload-settings\n"
    "then fully close and reopen Termux.")
MSG_SERVICE_MISSING = (
    "Termux's RunCommandService could not be reached. Update Termux (0.95 or newer is required), "
    "and make sure allow-external-apps=true is set in ~/.termux/termux.properties.")


# --------------------------------------------------------------------------- #
# Errors / results
# --------------------------------------------------------------------------- #
class TermuxError(Exception):
    """Base class; str(exc) is a user-presentable message."""


class TermuxNotAndroidError(TermuxError):
    pass


class TermuxNotInstalledError(TermuxError):
    pass


class TermuxPermissionError(TermuxError):
    pass


class TermuxServiceError(TermuxError):
    pass


@dataclass
class RunResult:
    ok: bool
    method: str            # "run_command" | "clipboard" | "none"
    message: str           # show this to the user
    command: Optional[str] = None


@dataclass
class Diagnostics:
    android: bool = False
    installed: bool = False
    version: str = ""
    run_command_permission: bool = False
    service_available: bool = False
    problems: List[str] = field(default_factory=list)

    @property
    def can_run_command(self) -> bool:
        return self.android and self.installed and self.run_command_permission


# --------------------------------------------------------------------------- #
# jnius helpers (lazy)
# --------------------------------------------------------------------------- #
def is_android() -> bool:
    return cfg.IS_ANDROID


def _autoclass(name: str):
    if not is_android():
        raise TermuxNotAndroidError(MSG_NOT_ANDROID)
    from jnius import autoclass
    return autoclass(name)


def _activity():
    return _autoclass("org.kivy.android.PythonActivity").mActivity


def _sdk_int() -> int:
    return int(_autoclass("android.os.Build$VERSION").SDK_INT)


def _java_message(exc: Exception) -> str:
    return f"{type(exc).__name__}: {exc}"


# --------------------------------------------------------------------------- #
# Checks
# --------------------------------------------------------------------------- #
def termux_version() -> Optional[str]:
    """versionName of Termux, or None if not installed / not visible."""
    try:
        info = _activity().getPackageManager().getPackageInfo(cfg.TERMUX_PACKAGE, 0)
        return str(info.versionName or "")
    except TermuxNotAndroidError:
        return None
    except Exception:  # NameNotFoundException (not installed, or hidden by package visibility)
        return None


def is_termux_installed() -> bool:
    return termux_version() is not None


def has_run_command_permission() -> bool:
    try:
        pm = _autoclass("android.content.pm.PackageManager")
        granted = _activity().checkSelfPermission(cfg.TERMUX_RUN_COMMAND_PERMISSION)
        return int(granted) == int(pm.PERMISSION_GRANTED)
    except Exception:
        return False


def request_run_command_permission(callback=None) -> None:
    """Show the runtime permission prompt (callback(permissions, grants) optional)."""
    if not is_android():
        raise TermuxNotAndroidError(MSG_NOT_ANDROID)
    from android.permissions import request_permissions
    request_permissions([cfg.TERMUX_RUN_COMMAND_PERMISSION], callback)


def _service_intent():
    Intent = _autoclass("android.content.Intent")
    intent = Intent()
    intent.setClassName(cfg.TERMUX_PACKAGE, cfg.TERMUX_RUN_COMMAND_SERVICE)
    intent.setAction(cfg.RUN_COMMAND_ACTION)
    return intent


def diagnose() -> Diagnostics:
    d = Diagnostics(android=is_android())
    if not d.android:
        d.problems.append(MSG_NOT_ANDROID)
        return d
    version = termux_version()
    d.installed = version is not None
    d.version = version or ""
    if not d.installed:
        d.problems.append(MSG_NOT_INSTALLED)
        return d
    d.run_command_permission = has_run_command_permission()
    if not d.run_command_permission:
        d.problems.append(MSG_PERMISSION)
    try:
        resolved = _activity().getPackageManager().resolveService(_service_intent(), 0)
        d.service_available = resolved is not None
    except Exception:
        d.service_available = False
    if d.run_command_permission and not d.service_available:
        d.problems.append(MSG_SERVICE_MISSING)
    return d


# --------------------------------------------------------------------------- #
# Launch Termux / clipboard
# --------------------------------------------------------------------------- #
def open_termux() -> None:
    act = _activity()
    intent = act.getPackageManager().getLaunchIntentForPackage(cfg.TERMUX_PACKAGE)
    if intent is None:
        raise TermuxNotInstalledError(MSG_NOT_INSTALLED)
    intent.addFlags(_autoclass("android.content.Intent").FLAG_ACTIVITY_NEW_TASK)
    act.startActivity(intent)


def copy_to_clipboard(text: str) -> None:
    try:
        from kivy.core.clipboard import Clipboard
        Clipboard.copy(text)
        return
    except Exception:
        pass
    try:  # direct ClipboardManager fallback, on the UI thread
        from android.runnable import run_on_ui_thread

        @run_on_ui_thread
        def _copy():
            act = _activity()
            cm = act.getSystemService(_autoclass("android.content.Context").CLIPBOARD_SERVICE)
            clip = _autoclass("android.content.ClipData").newPlainText("termux command", text)
            cm.setPrimaryClip(clip)

        _copy()
    except Exception as exc:
        raise TermuxError(f"Could not copy to the clipboard ({_java_message(exc)})") from exc


# --------------------------------------------------------------------------- #
# RUN_COMMAND
# --------------------------------------------------------------------------- #
def run_command(executable: str, args: Sequence[str] = (), workdir: Optional[str] = None,
                background: bool = False,
                session_action: str = cfg.SESSION_ACTION_NEW_AND_OPEN) -> None:
    """Fire the RUN_COMMAND intent. Raises a TermuxError subclass on failure.

    `executable` must be an absolute path inside Termux (e.g. cfg.TERMUX_BASH).
    Extras go through a Bundle: Bundle.putStringArray has a single signature,
    which avoids pyjnius picking the wrong Intent.putExtra overload for String[].
    """
    if not is_android():
        raise TermuxNotAndroidError(MSG_NOT_ANDROID)
    if not is_termux_installed():
        raise TermuxNotInstalledError(MSG_NOT_INSTALLED)
    if not has_run_command_permission():
        raise TermuxPermissionError(MSG_PERMISSION)

    Bundle = _autoclass("android.os.Bundle")
    extras = Bundle()
    extras.putString(cfg.EXTRA_COMMAND_PATH, executable)
    extras.putStringArray(cfg.EXTRA_ARGUMENTS, [str(a) for a in args])
    extras.putString(cfg.EXTRA_WORKDIR, workdir or cfg.TERMUX_HOME)
    extras.putBoolean(cfg.EXTRA_BACKGROUND, bool(background))
    extras.putString(cfg.EXTRA_SESSION_ACTION, str(session_action))
    intent = _service_intent()
    intent.putExtras(extras)

    act = _activity()
    try:
        if _sdk_int() >= 26:
            component = act.startForegroundService(intent)
        else:
            component = act.startService(intent)
    except Exception as exc:
        text = _java_message(exc)
        if "SecurityException" in text:
            raise TermuxPermissionError(MSG_PERMISSION) from exc
        raise TermuxServiceError(f"Termux refused the command ({text}).\n{MSG_EXTERNAL_APPS}") from exc
    if component is None:
        raise TermuxServiceError(MSG_SERVICE_MISSING)


def run_shell(command: str, workdir: Optional[str] = None, background: bool = False,
              session_action: str = cfg.SESSION_ACTION_NEW_AND_OPEN) -> None:
    """Run a shell command line through Termux's bash (-lc)."""
    run_command(cfg.TERMUX_BASH, ["-lc", command], workdir, background, session_action)


# --------------------------------------------------------------------------- #
# High level: RUN_COMMAND with clipboard fallback
# --------------------------------------------------------------------------- #
def execute(command: str, workdir: Optional[str] = None, background: bool = False) -> RunResult:
    """Run `command` in Termux, or fall back to clipboard + opening Termux."""
    if not is_android():
        return RunResult(False, "none", MSG_NOT_ANDROID, command)
    if not is_termux_installed():
        return RunResult(False, "none", MSG_NOT_INSTALLED, command)

    reason = ""
    if has_run_command_permission():
        try:
            run_shell(command, workdir, background)
            return RunResult(True, "run_command",
                             "Sent to Termux. " + MSG_EXTERNAL_APPS.split("\n")[0], command)
        except TermuxError as exc:
            reason = str(exc)
    else:
        reason = MSG_PERMISSION

    try:
        copy_to_clipboard(command)
        open_termux()
    except TermuxError as exc:
        return RunResult(False, "none", f"{reason}\n\nFallback failed: {exc}", command)
    return RunResult(True, "clipboard",
                     f"{reason}\n\nCommand copied to the clipboard. In Termux, long-press and "
                     f"choose Paste, then press Enter:\n{command}", command)


def git_status_command(directory: str) -> str:
    return f"cd {shlex.quote(directory)} && git status"


def git_status(directory: str) -> RunResult:
    return execute(git_status_command(directory))


_RUNNERS = {".py": "python", ".js": "node", ".mjs": "node", ".sh": "bash", ".bash": "bash",
            ".rb": "ruby", ".lua": "lua", ".pl": "perl"}


def run_file(path: str) -> RunResult:
    """Run a script with the interpreter matching its extension, from its folder."""
    interpreter = _RUNNERS.get(os.path.splitext(path)[1].lower())
    if interpreter is None:
        return RunResult(False, "none", f"No runner configured for '{os.path.splitext(path)[1]}' files.")
    folder, name = os.path.split(os.path.abspath(path))
    command = f"cd {shlex.quote(folder)} && {interpreter} {shlex.quote(name)}"
    return execute(command)


# --------------------------------------------------------------------------- #
# Helper scripts in Termux-accessible storage
# --------------------------------------------------------------------------- #
TERMUX_SHEBANG = f"#!{cfg.TERMUX_BASH}"
_SCRIPT_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")


@dataclass
class HelperScript:
    path: str
    command: str  # how to run it from Termux (shared storage is mounted noexec)


def default_helper_dir() -> str:
    return os.path.join(cfg.default_workspace_root(), ".termux_helpers")


def write_helper_script(name: str, content: str, directory: Optional[str] = None) -> HelperScript:
    """Write `content` as an LF-only script into shared storage, which Termux can
    read (after termux-setup-storage). Run it with `bash <path>`."""
    if not name.endswith(".sh"):
        name += ".sh"
    if not _SCRIPT_NAME.match(name):
        raise TermuxError("Script name may only contain letters, digits, '.', '_' and '-'.")
    directory = directory or default_helper_dir()
    body = content.replace("\r\n", "\n").replace("\r", "\n")
    if not body.startswith("#!"):
        body = TERMUX_SHEBANG + "\n" + body
    if not body.endswith("\n"):
        body += "\n"
    path = os.path.join(directory, name)
    try:
        os.makedirs(directory, exist_ok=True)
        fd, tmp = tempfile.mkstemp(prefix=".tcs-", suffix=".tmp", dir=directory)
        try:
            with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
                fh.write(body)
            try:
                os.chmod(tmp, 0o755)
            except OSError:
                pass  # FUSE storage ignores modes
            os.replace(tmp, path)
        except BaseException:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise
    except OSError as exc:
        raise TermuxError(
            f"Cannot write {path}: {exc}. Grant 'All files access' to Termux Code Studio.") from exc
    return HelperScript(path, f"bash {shlex.quote(path)}")


def run_helper_script(name: str, content: str, workdir: Optional[str] = None,
                      directory: Optional[str] = None) -> RunResult:
    """Write a helper script, then run it via execute()."""
    try:
        script = write_helper_script(name, content, directory)
    except TermuxError as exc:
        return RunResult(False, "none", str(exc))
    command = script.command if not workdir else f"cd {shlex.quote(workdir)} && {script.command}"
    return execute(command, workdir)