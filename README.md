# Termux Code Studio

A small Kivy code editor for Android with a built-in web browser. It edits files
in a shared workspace (`/storage/emulated/0/TermuxCodeStudio`).

Switch between the **Editor**, **Browser 1**, **Browser 2** and **Terminal** tabs at the top of the screen.

## 1. Let Termux accept commands from this app

*Needed for the Terminal tab.*

Install Termux from **F-Droid** or its **GitHub releases** (the Google Play build
is outdated and has no `RUN_COMMAND` support), then run inside Termux:

```sh
mkdir -p ~/.termux
grep -qx 'allow-external-apps=true' ~/.termux/termux.properties 2>/dev/null \
  || echo 'allow-external-apps=true' >> ~/.termux/termux.properties
termux-reload-settings
```

Then **fully close Termux** (swipe it out of Recents, or run `exit` in every
session) and open it again. Without this, Android delivers the intent but
Termux silently ignores it. The app then falls back to copying the command to
the clipboard and opening Termux, so you can paste it yourself.

## 2. Permissions on Android 15

**Run commands in Termux (`RUN_COMMAND`)**
- The app asks for it on first launch. Choose **Allow**.
- If you denied it: *Settings > Apps > Termux Code Studio > Permissions*, and
  enable **Run commands in Termux environment** (it may sit under
  *Additional / Other permissions*, depending on the Android skin).
- The Terminal tab uses this permission to start its server.

**Storage**
- Android 11+ ignores the old read/write storage permissions. On first launch
  the app opens the **All files access** page: turn it on for *Termux Code
  Studio*. Manual path: *Settings > Apps > Termux Code Studio > Permissions >
  Files and media > Allow management of all files*.
- So Termux can see the same workspace, run once in Termux and accept the prompt:
  ```sh
  termux-setup-storage
  ls ~/storage/shared/TermuxCodeStudio
  ```

## Opening files outside the workspace

The editor only touches files inside the current workspace folder. To work on
files elsewhere on the phone, open the drawer (**Files**) and tap **Open folder**.
Browse to the folder (shortcuts: Phone storage, Download, Documents), then tap
**Use this folder**. The choice is remembered. This needs **All files access**
(section 2); Android hides `Android/data` and `Android/obb` even then.

## 3. Build the APK with GitHub Actions and sideload it on the vivo Y27

**Build**
1. Push the repository to GitHub (a push to `main` starts a debug build), or open
   *Actions > Build APK > Run workflow* and pick `debug`.
2. The first build downloads the SDK and NDK and can take 30-60 minutes; later
   builds reuse the cache. The unit tests run first, so a failing test stops the build.
3. When the run is green, open it and download the artifact
   **termux-code-studio-debug-&lt;sha&gt;** (a zip containing the `.apk`).

Use the `debug` build for sideloading. A `release` build is unsigned, and so not
installable, unless the repository secrets `ANDROID_KEYSTORE_BASE64`,
`ANDROID_KEY_ALIAS`, `ANDROID_KEYSTORE_PASSWORD` (and optionally
`ANDROID_KEY_PASSWORD`) are set.

**Sideload**
1. Download the artifact zip on the phone (or copy it over), and extract the
   `.apk` with the Files app.
2. Tap the APK. When Android asks, allow **Install unknown apps** for the app you
   opened it from (Files or your browser).
3. Accept any Play Protect or vivo security-scan prompt (**Install anyway** /
   **Continue**).
4. Alternatively, from a computer with USB debugging on: `adb install -r termuxcodestudio-*-debug.apk`.
5. Open the app and grant the storage permission from section 2.

The APK is built for `arm64-v8a` only, which is what the Y27 uses.

## Find and replace

Tap **Find** in the top bar (or select a word first to search for it).

- **Aa** matches case, **Word** matches whole words only, **.\*** treats the text as
  a regular expression (Python `re` syntax; use `\1` or `\g<name>` in the
  replacement to reuse groups, `\n` for a new line).
- Typing jumps to the first match from the cursor; **Next / Prev** wrap around.
  The counter shows `current/total`.
- **Replace** changes the selected match and moves to the next one (if no match is
  selected yet it just jumps to one). **All** replaces every match in the file.
- Both go through the editor's normal undo, so **Undo** reverts them. The Back key
  closes the bar.

## Browser

Tap **Browser 1** or **Browser 2**. Each starts on Google and keeps its own page
and history while you switch tabs. They share cookies, so signing in to a site in
one normally signs you in on the other.

- Type an address or search words, then tap **Go** (or Enter). Anything that does
  not look like an address is searched on Google.
- **<** and **>** move through history. **Reload** turns into **Stop** while a page
  loads.
- The Android Back button goes to the previous page, or returns to the Editor
  when there is none.
- Switching to a browser tab saves the open file first, so a server or page you are
  testing sees your latest changes.
- To view a local server running in Termux, enter its address, for example
  `localhost:8000`. Local addresses use `http://` unless you type otherwise.

**Uploads:** tap a page's upload button to open Android's file picker.
**Downloads** are saved to the phone's `Download` folder.

Limits: two browser tabs, with no bookmarks or way to add more; no camera or
location access, fullscreen video, app links such as `intent:`, or downloads of
`blob:` and `data:` links. Some sites, including Google sign-in, may refuse
embedded browsers. Uploads use `java/`, so keep that folder in the repository.

The browser uses Android's WebView, so it does not work in the desktop preview.
Plain `http://` is enabled by `manifest/cleartext.xml`, which `buildozer.spec`
reads during the build. Keep that file in the repository.

| File | Purpose |
|---|---|
| `app/ui/browser_pane.py` | Address bar and tab behaviour |
| `app/core/android_webview.py` | Bridge to Android's WebView |
| `app/core/web_address.py` | Turns typed text into a link or search |

## Terminal

The **Terminal** tab shows a real Termux shell, served by
[ttyd](https://github.com/tsl0922/ttyd) running inside Termux. Install Termux
first (section 1), then run this in Termux once:

```sh
pkg update && pkg install -y ttyd
```

In the app, open **Terminal** and tap **Start terminal**. If the permission is
missing, the start command is copied instead: paste it into Termux, press Enter
and come back.

- **Ctrl** and **Alt** apply to the next key, then switch off.
- **Update**, **Python**, **Git** and **Ubuntu** type a command; press Enter to run it.
- To copy, tap **Select**, long-press the text, choose **Copy**, then tap
  **Done**. **Paste** inserts the clipboard into the shell.
- **New session** reconnects with a fresh shell and ends the old one. Run `tmux`
  (`pkg install tmux`) for work that must survive this.
- For long installs, run `termux-wake-lock` and allow Termux to run in the
  background in the phone's battery settings.

The server listens on `127.0.0.1` only, under a random path stored in the app's
private folder. It keeps running until you exit it from the Termux notification.

## Development

```sh
pip install -r requirements.txt
PYTHONPATH=. python -m pytest tests -q   # unit tests (no Kivy needed)
python app/main.py                       # desktop preview (phone-sized window)
```

Override the workspace folder with the `TCS_WORKSPACE` environment variable.
Crash logs go to `<app private dir>/logs/crash.log`.