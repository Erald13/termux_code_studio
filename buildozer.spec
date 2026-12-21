[app]

# ---- Identity ---------------------------------------------------------------
title = Termux Code Studio
package.name = termuxcodestudio
package.domain = org.tcs
version = 0.1.0

# ---- Branding ---------------------------------------------------------------
# Paths are relative to this file. The adaptive pair is used on Android 8+,
# icon.filename on older versions. The presplash is shown while Python loads.
icon.filename = branding/icon.png
icon.adaptive_foreground.filename = branding/icon_foreground.png
icon.adaptive_background.filename = branding/icon_background.png
presplash.filename = branding/presplash.png
presplash.color = #000000

# ---- Sources ----------------------------------------------------------------
# The `app/` folder itself is the packaged source root (it contains main.py,
# which python-for-android requires at the root). app/main.py re-creates the
# `app` package alias at runtime so `from app.config import settings` works on
# the device exactly like it does on the desktop.
source.dir = app
source.include_exts = py,ttf,json,md
source.include_patterns = assets/fonts/*.ttf
source.exclude_dirs = __pycache__, tests, bin, .github

# ---- Python / recipes -------------------------------------------------------
requirements = python3,kivy==2.3.1,pyjnius,android,pygments

# ---- Display ----------------------------------------------------------------
orientation = portrait
fullscreen = 0

# ---- Android target ---------------------------------------------------------
android.api = 35
android.minapi = 26
android.ndk = 28c
android.ndk_api = 26
android.archs = arm64-v8a
android.accept_sdk_license = True

# Always produce installable APKs (release defaults to AAB otherwise).
android.debug_artifact = apk
android.release_artifact = apk

# ---- Permissions ------------------------------------------------------------
# - *_EXTERNAL_STORAGE: only effective up to Android 12 (API 32).
# - MANAGE_EXTERNAL_STORAGE: "All files access" for the shared workspace on
#   Android 11+ (the app sends the user to the settings page on first run).
# - com.termux.permission.RUN_COMMAND: lets us fire Termux's RUN_COMMAND intent.
android.permissions = INTERNET,READ_EXTERNAL_STORAGE(maxSdkVersion=32),WRITE_EXTERNAL_STORAGE(maxSdkVersion=32),MANAGE_EXTERNAL_STORAGE,com.termux.permission.RUN_COMMAND

# Android 11+ package visibility for com.termux (<queries>). The CI workflow
# generates this file and enables the line below. For local builds create
# .ci/queries.xml containing:
#   <queries><package android:name="com.termux" /></queries>
# then uncomment:
#android.extra_manifest_xml = ./.ci/queries.xml

# Come back to the same task when returning from Termux / settings.
android.manifest.launch_mode = singleTask
android.allow_backup = False
# The browser tab may open plain http:// sites (e.g. a local dev server).
android.extra_manifest_application_arguments = ./manifest/cleartext.xml
# Java helper that opens the file picker for uploads in the browser tabs.
android.add_src = ./java
android.copy_libs = 1
android.logcat_filters = *:S python:D
android.enable_androidx = True

# ---- python-for-android -----------------------------------------------------
# API 35 support needs a recent p4a; `develop` tracks it.
p4a.branch = develop

[buildozer]
log_level = 2
warn_on_root = 1
