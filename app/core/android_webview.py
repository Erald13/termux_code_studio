"""Native android.webkit.WebView laid over a rectangle of the Kivy window.

Import only on Android. Public methods may be called from the Kivy thread; the
work is queued onto Android's UI thread. Callbacks arrive on the Kivy thread.
"""
from __future__ import annotations

import json
import traceback
from collections import deque
from itertools import count

from android import activity as android_activity
from android.runnable import run_on_ui_thread
from jnius import PythonJavaClass, autoclass, java_method
from jnius import cast
from kivy.clock import Clock

_KEYCODE_BACK = 4
_ACTION_DOWN, _ACTION_UP = 0, 1
_VISIBLE, _GONE = 0, 8
_request_codes = count(7100)  # one per web view, to route file picker results


class _KeyListener(PythonJavaClass):
    """While the page has focus, Back never reaches Kivy, so handle it here."""
    __javainterfaces__ = ["android/view/View$OnKeyListener"]
    __javacontext__ = "app"

    def __init__(self, owner):
        super().__init__()
        self.owner = owner

    @java_method("(Landroid/view/View;ILandroid/view/KeyEvent;)Z")
    def onKey(self, view, keycode, event):
        if keycode != _KEYCODE_BACK:
            return False
        if event.getAction() == _ACTION_UP:
            if self.owner.view.canGoBack():
                self.owner.view.goBack()
            else:
                Clock.schedule_once(lambda dt: self.owner.on_exit(), 0)
        return True


class _TouchListener(PythonJavaClass):
    __javainterfaces__ = ["android/view/View$OnTouchListener"]
    __javacontext__ = "app"

    def __init__(self, owner):
        super().__init__()
        self.owner = owner

    @java_method("(Landroid/view/View;Landroid/view/MotionEvent;)Z")
    def onTouch(self, view, event):
        if event.getAction() == _ACTION_DOWN:
            Clock.schedule_once(lambda dt: self.owner.on_touch(), 0)
        return False  # let the page handle the touch


class _DownloadListener(PythonJavaClass):
    """Every download the page starts (links, files, blob:/data: URLs)."""
    __javainterfaces__ = ["android/webkit/DownloadListener"]
    __javacontext__ = "app"

    def __init__(self, owner):
        super().__init__()
        self.owner = owner

    @java_method("(Ljava/lang/String;Ljava/lang/String;Ljava/lang/String;Ljava/lang/String;J)V")
    def onDownloadStart(self, url, agent, disposition, mimetype, length):
        try:
            self.owner.start_download(url, agent, disposition, mimetype)
        except Exception:
            self.owner.toast("Download failed")
            self.owner.report()


# Runs in the page: reads a blob:/data: file and hands it to the Java bridge.
_INLINE_SAVE_JS = """(function () {
  var u = %s, n = %s;
  var fail = function () { try { TcsDownload.fail(); } catch (e) {} };
  fetch(u).then(function (r) { return r.blob(); }).then(function (b) {
    var fr = new FileReader();
    fr.onload = function () { TcsDownload.save(fr.result, n); };
    fr.onerror = fail;
    fr.readAsDataURL(b);
  }).catch(fail);
})();"""


class _JsResult(PythonJavaClass):
    __javainterfaces__ = ["android/webkit/ValueCallback"]
    __javacontext__ = "app"

    def __init__(self):
        super().__init__()
        self.callback = None

    @java_method("(Ljava/lang/Object;)V")
    def onReceiveValue(self, value):
        callback, text = self.callback, str(value)
        if callback is not None:
            Clock.schedule_once(lambda dt: callback(text), 0)


class AndroidWebView:
    def __init__(self, on_state, on_exit, on_touch, on_error):
        self.on_state, self.on_exit = on_state, on_exit
        self.on_touch, self.on_error = on_touch, on_error
        self.activity = autoclass("org.kivy.android.PythonActivity").mActivity
        self.view = None
        self._bounds = None
        self._queue = deque()
        self._js_result = _JsResult()
        self._request_code = next(_request_codes)
        self._chooser = None
        self._Chooser = autoclass("org.tcs.browser.ChooserChromeClient")
        android_activity.bind(on_activity_result=self._on_activity_result)
        self._drain = run_on_ui_thread(self._run_queue)

    def report(self):
        text = traceback.format_exc()
        Clock.schedule_once(lambda dt: self.on_error(text), 0)

    def toast(self, text):
        """Short on-screen message; call on Android's UI thread."""
        String = autoclass("java.lang.String")
        autoclass("android.widget.Toast").makeText(self.activity, String(text), 1).show()

    def _on_activity_result(self, request_code, result_code, intent):
        if request_code == self._request_code:
            self._post(lambda: self._chooser is not None
                       and self._chooser.onResult(result_code, intent))

    def _post(self, fn):
        self._queue.append(fn)
        self._drain()

    def _run_queue(self):
        while self._queue:
            try:
                self._queue.popleft()()
            except Exception:
                self.report()

    def _with_view(self, fn):
        self._post(lambda: self.view is not None and fn(self.view))

    def create(self, url):
        def make():
            view = autoclass("android.webkit.WebView")(self.activity)
            s = view.getSettings()
            s.setJavaScriptEnabled(True)
            s.setDomStorageEnabled(True)
            s.setUseWideViewPort(True)
            s.setLoadWithOverviewMode(True)
            s.setBuiltInZoomControls(True)
            s.setDisplayZoomControls(False)
            # this app has All files access: keep web pages away from local files
            s.setAllowFileAccess(False)
            s.setAllowContentAccess(True)  # picked upload files are content:// URIs
            # a WebViewClient keeps links inside the app
            view.setWebViewClient(autoclass("android.webkit.WebViewClient")())
            self._chooser = self._Chooser(self.activity, self._request_code)
            view.setWebChromeClient(self._chooser)
            self._listeners = (_KeyListener(self), _TouchListener(self), _DownloadListener(self))
            view.setOnKeyListener(self._listeners[0])
            view.setOnTouchListener(self._listeners[1])
            view.setDownloadListener(self._listeners[2])
            Params = autoclass("android.widget.FrameLayout$LayoutParams")
            self.activity.addContentView(view, Params(1, 1))
            self.view = view
            view.loadUrl(url)
        self._post(make)

    def set_bounds(self, left, top, width, height):
        bounds = (int(left), int(top), int(width), int(height))
        if bounds == self._bounds:
            return
        self._bounds = bounds

        def apply(view):
            Params = autoclass("android.widget.FrameLayout$LayoutParams")
            params = Params(bounds[2], bounds[3])
            params.leftMargin, params.topMargin = bounds[0], bounds[1]
            view.setLayoutParams(params)
        self._with_view(apply)

    def show(self):
        def apply(view):
            view.setVisibility(_VISIBLE)
            view.onResume()
        self._with_view(apply)

    def hide(self):
        def apply(view):
            view.onPause()
            view.clearFocus()
            view.setVisibility(_GONE)
            # give keyboard and Back key events back to Kivy
            # pyjnius types these as View / ViewParent, so cast before using
            # ViewGroup methods
            root = cast("android.view.ViewGroup",
                        self.activity.findViewById(autoclass("android.R$id").content))
            root.getChildAt(0).requestFocus()
        self._with_view(apply)

    def load(self, url):
        self._with_view(lambda v: v.loadUrl(url))

    def back(self):
        self._with_view(lambda v: v.canGoBack() and v.goBack())

    def forward(self):
        self._with_view(lambda v: v.canGoForward() and v.goForward())

    def reload(self):
        self._with_view(lambda v: v.reload())

    def stop(self):
        self._with_view(lambda v: v.stopLoading())

    def run_js(self, script, callback):
        """Evaluate `script` in the page; callback gets the JSON-encoded result."""
        def run(view):
            self._js_result.callback = callback
            view.evaluateJavascript(script, self._js_result)
        self._with_view(run)

    def clear_focus(self):
        self._with_view(lambda v: v.clearFocus())

    def poll(self):
        def read(view):
            state = (view.getUrl() or "", view.getTitle() or "", view.getProgress(),
                     view.canGoBack(), view.canGoForward())
            Clock.schedule_once(lambda dt: self.on_state(*state), 0)
        self._with_view(read)

    # ---- downloads ----------------------------------------------------------------
    def start_download(self, url, agent, disposition, mimetype):
        """Save what the page offers. Call on Android's UI thread."""
        if url.startswith(("blob:", "data:")):
            self._save_inline(url, disposition, mimetype)
            return
        if not url.startswith(("http://", "https://")):
            self.toast("This kind of download is not supported")
            return
        URLUtil = autoclass("android.webkit.URLUtil")
        name = URLUtil.guessFileName(url, disposition, mimetype)
        Request = autoclass("android.app.DownloadManager$Request")
        request = Request(autoclass("android.net.Uri").parse(url))
        # send the page's sign-in cookies, or private files fail
        cookie = autoclass("android.webkit.CookieManager").getInstance().getCookie(url)
        if cookie:
            request.addRequestHeader("Cookie", cookie)
        if not agent and self.view is not None:
            agent = self.view.getSettings().getUserAgentString()
        if agent:
            request.addRequestHeader("User-Agent", agent)
        if mimetype:
            request.setMimeType(mimetype)
        request.setNotificationVisibility(1)  # keep the "finished" notification
        folder = autoclass("android.os.Environment").DIRECTORY_DOWNLOADS
        request.setDestinationInExternalPublicDir(folder, name)
        manager = cast("android.app.DownloadManager",
                       self.activity.getSystemService("download"))
        manager.enqueue(request)
        self.toast("Downloading to Download/" + name)

    def download_current(self):
        """Save the file the current page shows (the Save button)."""
        self._with_view(lambda v: self.start_download(v.getUrl() or "", None, None, None))

    def _save_inline(self, url, disposition, mimetype):
        view = self.view
        if view is None:
            return
        name = autoclass("android.webkit.URLUtil").guessFileName(url, disposition, mimetype)
        # The bridge is only attached while this one save runs, and removed when
        # it finishes (or after a timeout), so pages cannot use it at other times.
        bridge = autoclass("org.tcs.browser.DownloadBridge")(self.activity, view)
        view.addJavascriptInterface(bridge, "TcsDownload")
        view.evaluateJavascript(_INLINE_SAVE_JS % (json.dumps(url), json.dumps(name)), None)
        self.toast("Saving " + name + " ...")
        Clock.schedule_once(
            lambda dt: self._post(lambda: view.removeJavascriptInterface("TcsDownload")), 60)

    def destroy(self):
        android_activity.unbind(on_activity_result=self._on_activity_result)
        def apply(view):
            cast("android.view.ViewGroup", view.getParent()).removeView(view)
            view.destroy()
            self.view = None
        self._with_view(apply)