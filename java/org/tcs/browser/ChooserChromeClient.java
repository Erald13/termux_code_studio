package org.tcs.browser;

import android.app.Activity;
import android.content.ActivityNotFoundException;
import android.content.ClipData;
import android.content.Intent;
import android.net.Uri;
import android.webkit.ValueCallback;
import android.webkit.WebChromeClient;
import android.webkit.WebView;

/** Opens Android's file picker for web upload buttons. */
public class ChooserChromeClient extends WebChromeClient {
    private final Activity activity;
    private final int requestCode;
    private ValueCallback<Uri[]> pending;

    public ChooserChromeClient(Activity activity, int requestCode) {
        this.activity = activity;
        this.requestCode = requestCode;
    }

    @Override
    public boolean onShowFileChooser(WebView view, ValueCallback<Uri[]> callback,
                                     FileChooserParams params) {
        if (pending != null) {
            pending.onReceiveValue(null);
        }
        pending = callback;
        Intent intent = params.createIntent();
        if (params.getMode() == FileChooserParams.MODE_OPEN_MULTIPLE) {
            intent.putExtra(Intent.EXTRA_ALLOW_MULTIPLE, true);
        }
        try {
            activity.startActivityForResult(intent, requestCode);
        } catch (ActivityNotFoundException e) {
            pending = null;
            return false;
        }
        return true;
    }

    /** The page waits until this is called, even if the picker was cancelled. */
    public void onResult(int resultCode, Intent data) {
        if (pending == null) {
            return;
        }
        Uri[] uris = FileChooserParams.parseResult(resultCode, data);
        if (resultCode == Activity.RESULT_OK && data != null && data.getClipData() != null) {
            ClipData clip = data.getClipData();
            uris = new Uri[clip.getItemCount()];
            for (int i = 0; i < uris.length; i++) {
                uris[i] = clip.getItemAt(i).getUri();
            }
        }
        pending.onReceiveValue(uris);
        pending = null;
    }
}