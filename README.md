# Termux Code Studio

A small Kivy code editor for Android. It edits files in a shared workspace
(`/storage/emulated/0/TermuxCodeStudio`).

## 1. Let Termux accept commands from this app

*Only needed if you add Termux integration back; the editor itself no longer calls Termux.*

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
- If Termux does not come to the front when you tap Run, also allow Termux
  **Display over other apps**.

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
5. Open the app, grant the permissions from section 2, and make sure section 1 is done.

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

## Development

```sh
pip install -r requirements.txt
PYTHONPATH=. python -m pytest tests -q   # unit tests (no Kivy needed)
python app/main.py                       # desktop preview (phone-sized window)
```

Override the workspace folder with the `TCS_WORKSPACE` environment variable.
Crash logs go to `<app private dir>/logs/crash.log`.