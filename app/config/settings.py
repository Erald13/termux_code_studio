"""Static configuration and persisted user settings for Termux Code Studio.

Pure standard library: safe to import before Kivy (e.g. from the crash logger)
and from unit tests.
"""
from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass, fields

# --------------------------------------------------------------------------- #
# Identity / environment
# --------------------------------------------------------------------------- #
APP_NAME = "Termux Code Studio"
APP_ID = "termux_code_studio"
IS_ANDROID = "ANDROID_ARGUMENT" in os.environ  # set by python-for-android

# --------------------------------------------------------------------------- #
# Assets (paths resolve from this file, so they work on desktop and in the APK)
# --------------------------------------------------------------------------- #
_APP_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ASSETS_DIR = os.path.join(_APP_DIR, "assets")
FONT_NAME = "JetBrainsMono"
FONT_FILE = os.path.join(ASSETS_DIR, "fonts", "JetBrainsMono-Regular.ttf")

# --------------------------------------------------------------------------- #
# Termux integration
# https://github.com/termux/termux-app/wiki/RUN_COMMAND-Intent
#
# One-time setup inside Termux:
#   echo "allow-external-apps=true" >> ~/.termux/termux.properties
#   termux-reload-settings
# and (optional, for shared workspace access) `termux-setup-storage`.
# --------------------------------------------------------------------------- #
TERMUX_PACKAGE = "com.termux"
TERMUX_RUN_COMMAND_SERVICE = "com.termux.app.RunCommandService"
RUN_COMMAND_ACTION = "com.termux.RUN_COMMAND"
TERMUX_RUN_COMMAND_PERMISSION = "com.termux.permission.RUN_COMMAND"

EXTRA_COMMAND_PATH = "com.termux.RUN_COMMAND_PATH"
EXTRA_ARGUMENTS = "com.termux.RUN_COMMAND_ARGUMENTS"
EXTRA_WORKDIR = "com.termux.RUN_COMMAND_WORKDIR"
EXTRA_BACKGROUND = "com.termux.RUN_COMMAND_BACKGROUND"
EXTRA_SESSION_ACTION = "com.termux.RUN_COMMAND_SESSION_ACTION"
# 0 = new session + open Termux, 1 = new session, stay here,
# 2 = reuse current session + open Termux, 3 = reuse current, stay here.
SESSION_ACTION_NEW_AND_OPEN = "0"
SESSION_ACTION_NEW_NO_OPEN = "1"

TERMUX_PREFIX = "/data/data/com.termux/files/usr"
TERMUX_HOME = "/data/data/com.termux/files/home"
TERMUX_BASH = f"{TERMUX_PREFIX}/bin/bash"

# --------------------------------------------------------------------------- #
# Workspace / files
# --------------------------------------------------------------------------- #
MAX_OPEN_BYTES = 2 * 1024 * 1024  # refuse to load files larger than 2 MB

SUPPORTED_EXTENSIONS = frozenset({
    ".py", ".pyi", ".js", ".mjs", ".cjs", ".ts", ".tsx", ".jsx", ".json",
    ".html", ".htm", ".css", ".scss", ".md", ".markdown", ".txt", ".rst",
    ".sh", ".bash", ".zsh", ".fish", ".c", ".h", ".cpp", ".hpp", ".cc",
    ".java", ".kt", ".kts", ".go", ".rs", ".rb", ".php", ".lua", ".pl",
    ".sql", ".xml", ".yaml", ".yml", ".toml", ".ini", ".cfg", ".conf",
    ".env", ".gradle", ".properties", ".csv", ".log", ".spec", ".kv",
})

# Extension-less files that are still plain text.
SUPPORTED_FILENAMES = frozenset({
    "Makefile", "Dockerfile", "LICENSE", "README", "Procfile",
    ".gitignore", ".gitattributes", ".editorconfig", ".bashrc", ".profile",
})


def default_workspace_root() -> str:
    """Shared-storage workspace on Android (reachable from Termux through
    ~/storage/shared), a folder in $HOME on desktop. Override: TCS_WORKSPACE."""
    override = os.environ.get("TCS_WORKSPACE")
    if override:
        return override
    if IS_ANDROID:
        return "/storage/emulated/0/TermuxCodeStudio"
    return os.path.join(os.path.expanduser("~"), "TermuxCodeStudio")


def user_data_dir() -> str:
    """App-private directory (logs, settings.json)."""
    base = os.environ.get("ANDROID_PRIVATE")
    if not base:
        base = os.path.join(os.path.expanduser("~"), ".termux_code_studio")
    os.makedirs(base, exist_ok=True)
    return base


SETTINGS_FILE = "settings.json"

# --------------------------------------------------------------------------- #
# Layout
# --------------------------------------------------------------------------- #
APPLY_SYSTEM_INSETS = True  # pad for status/nav bars, cutout and keyboard (Android 15 edge-to-edge)
COMPACT_WIDTH_DP = 600      # below this the file drawer replaces the editor instead of sitting beside it
DRAWER_WIDTH_DP = 280


@dataclass
class AppSettings:
    """User-editable settings persisted as JSON in the private data dir."""

    workspace_root: str = ""
    autosave_enabled: bool = True
    autosave_interval_s: float = 5.0
    show_hidden: bool = False
    font_size_sp: float = 14.0
    wrap_lines: bool = False

    def __post_init__(self) -> None:
        if not self.workspace_root:
            self.workspace_root = default_workspace_root()

    @classmethod
    def path(cls) -> str:
        return os.path.join(user_data_dir(), SETTINGS_FILE)

    @classmethod
    def load(cls) -> "AppSettings":
        try:
            with open(cls.path(), "r", encoding="utf-8") as fh:
                raw = json.load(fh)
            known = {f.name for f in fields(cls)}
            return cls(**{k: v for k, v in raw.items() if k in known})
        except (OSError, ValueError, TypeError):
            return cls()

    def save(self) -> None:
        try:
            tmp = self.path() + ".tmp"
            with open(tmp, "w", encoding="utf-8") as fh:
                json.dump(asdict(self), fh, indent=2)
            os.replace(tmp, self.path())
        except OSError:
            pass