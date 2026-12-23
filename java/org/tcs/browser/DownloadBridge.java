package org.tcs.browser;

import android.app.Activity;
import android.media.MediaScannerConnection;
import android.os.Environment;
import android.os.Handler;
import android.os.Looper;
import android.util.Base64;
import android.webkit.JavascriptInterface;
import android.webkit.WebView;
import android.widget.Toast;

import java.io.File;
import java.io.FileOutputStream;

/**
 * JavaScript bridge used only while the app saves a blob: or data: file that a
 * page offers. The page passes the file as a data URL; we write it to the
 * phone's Download folder, then detach the bridge again.
 */
public class DownloadBridge {
    private static final String INTERFACE_NAME = "TcsDownload";

    private final Activity activity;
    private final WebView view;
    private final Handler ui = new Handler(Looper.getMainLooper());

    public DownloadBridge(Activity activity, WebView view) {
        this.activity = activity;
        this.view = view;
    }

    @JavascriptInterface
    public void save(final String dataUrl, final String name) {
        String message;
        try {
            int comma = dataUrl.indexOf(',');
            if (comma < 0) {
                throw new IllegalArgumentException("not a data URL");
            }
            byte[] bytes = Base64.decode(dataUrl.substring(comma + 1), Base64.DEFAULT);
            File dir = Environment.getExternalStoragePublicDirectory(Environment.DIRECTORY_DOWNLOADS);
            dir.mkdirs();
            File out = uniqueFile(dir, sanitize(name));
            FileOutputStream fos = new FileOutputStream(out);
            try {
                fos.write(bytes);
            } finally {
                fos.close();
            }
            MediaScannerConnection.scanFile(activity, new String[]{out.getAbsolutePath()}, null, null);
            message = "Saved to Download/" + out.getName();
        } catch (Exception e) {
            message = "Download failed";
        }
        finish(message);
    }

    @JavascriptInterface
    public void fail() {
        finish("Download failed");
    }

    private void finish(final String message) {
        ui.post(new Runnable() {
            @Override
            public void run() {
                try {
                    view.removeJavascriptInterface(INTERFACE_NAME);
                } catch (Exception ignored) {
                }
                Toast.makeText(activity, message, Toast.LENGTH_SHORT).show();
            }
        });
    }

    /** Keep only characters that are safe in a file name. */
    private static String sanitize(String name) {
        String s = (name == null ? "" : name).replaceAll("[\\\\/:*?\"<>|\\x00-\\x1f]", "_").trim();
        return s.isEmpty() ? "download" : s;
    }

    /** "name.ext", or "name (1).ext" if that already exists. */
    private static File uniqueFile(File dir, String name) {
        File f = new File(dir, name);
        int dot = name.lastIndexOf('.');
        String base = dot > 0 ? name.substring(0, dot) : name;
        String ext = dot > 0 ? name.substring(dot) : "";
        for (int i = 1; f.exists(); i++) {
            f = new File(dir, base + " (" + i + ")" + ext);
        }
        return f;
    }
}