package com.hearth.tv;

import android.app.Activity;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.content.pm.ResolveInfo;
import android.webkit.JavascriptInterface;
import java.util.HashMap;
import java.util.List;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.os.PowerManager;
import android.os.SystemClock;
import android.util.Log;
import android.view.KeyEvent;
import android.view.View;
import android.view.WindowManager;
import android.webkit.ConsoleMessage;
import android.webkit.WebChromeClient;
import android.webkit.WebResourceError;
import android.webkit.WebResourceRequest;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;

/**
 * Hearth TV shell, v0.0.8.
 * One full-screen WebView. Default page: the TV home screen from the hub (/home); if the hub is down, Allegra's built-in light look.
 *
 * Fail-safe (agreed 27 Nov: a safeguard before anything ships):
 *  - Android's thermal status is watched all the time (PowerManager).
 *    MODERATE or above: the page is told to drop to low power (30 fps).
 *    SEVERE or above: the page stops drawing and the app closes itself; Google's screen comes back.
 *  - A run can be given a time limit: --ei minutes N closes the app after N minutes.
 *  - Drawing stops when the app is in the background or the screen is off (WebView timers paused).
 *  - Every minute, the thermal status and headroom go to logcat (tag HearthTV), for the soak test.
 *  - Back closes the app.
 *
 * Screensaver (0.0.7, M's 5-minute rule):
 *  - Any remote key resets an idle clock. After 5 min with no key, the shell loads the screensaver page.
 *    Loading a new page throws the old one away completely (Allegra's graphics are freed); log HEARTH_SAVER start.
 *  - Any key in the screensaver goes back to the page that was open before. That key does nothing else.
 *  - After 2 h of screensaver with no key, the app closes (the TV's own sleep takes over).
 *  - Spotify links (open.spotify.com, spotify:) open the Spotify app, not a web page (0.0.8, now-playing card).
 *  - Extras: --es saver <url> (default: the hub app), --ei idle_minutes N (0 = off), --ei saver_minutes N.
 *
 * Home bridge (0.0.8, TV home screen): window.HearthTV.apps() lists launchable apps as JSON [{pkg,label}],
 *  HearthTV.open(pkg, label) starts one (by package, else by matching label), HearthTV.icon(pkg) gives its banner as a data: URI.
 *  Back goes to window.hearthBack() first (returns true when the page used it). Only the hub pages and the built-in look may call it.
 *
 * Other page: adb shell am start -n com.hearth.tv/.MainActivity --es url <url>
 */
public class MainActivity extends Activity {
    private static final String TAG = "HearthTV";
    private static final String DEFAULT_URL = "file:///android_asset/look/index.html?seq=1";   // built-in Allegra look
    private static final String HOME_URL = "http://192.168.1.54:8098/home";                    // TV home screen from the hub
    private static final int LOW_POWER_AT = 2;   // PowerManager.THERMAL_STATUS_MODERATE
    private static final int SHUTDOWN_AT = 3;    // PowerManager.THERMAL_STATUS_SEVERE
    private WebView web;
    private PowerManager pm;
    private final Handler handler = new Handler(Looper.getMainLooper());
    private Object thermalListener;
    private boolean lowPower = false, closing = false;

    // ---------- screensaver ----------
    private static final String DEFAULT_SAVER_URL = "http://192.168.1.54:8098/";
    private String saverUrl = DEFAULT_SAVER_URL, homeUrl = null, lastPageUrl = null;
    private long idleMs = 5 * 60_000L, saverMaxMs = 120 * 60_000L;
    private long lastKey = SystemClock.elapsedRealtime(), saverSince = 0, saverRetryAt = 0;
    private boolean saverOn = false, swallowUp = false;
    private volatile String currentUrl = "";
    private static final String HUB_PREFIX = "http://192.168.1.54:8098/";

    @Override
    protected void onCreate(Bundle state) {
        super.onCreate(state);
        getWindow().addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
        WebView.setWebContentsDebuggingEnabled(true);
        pm = (PowerManager) getSystemService(POWER_SERVICE);

        web = new WebView(this);
        web.setBackgroundColor(0xFF000000);
        web.setLayerType(View.LAYER_TYPE_HARDWARE, null);
        WebSettings s = web.getSettings();
        s.setJavaScriptEnabled(true);
        s.setDomStorageEnabled(true);
        s.setMediaPlaybackRequiresUserGesture(false);
        s.setAllowFileAccess(true);
        s.setCacheMode(WebSettings.LOAD_NO_CACHE);
        web.addJavascriptInterface(new Bridge(), "HearthTV");
        web.setWebViewClient(new WebViewClient() {
            @Override
            public void onPageStarted(WebView v, String u, android.graphics.Bitmap icon) { currentUrl = u == null ? "" : u; }

            @Override
            public void onPageFinished(WebView v, String u) {
                if (u != null && !u.startsWith("data:") && !u.equals(saverUrl)) lastPageUrl = u;
                // A new page (screensaver or back home) must hear the current heat state too.
                if (lowPower) v.evaluateJavascript("window.hearthLowPower && hearthLowPower(true)", null);
            }

            @Override
            public boolean shouldOverrideUrlLoading(WebView v, WebResourceRequest r) {
                Uri u = r.getUrl();
                boolean spotify = "spotify".equals(u.getScheme())
                        || ("https".equals(u.getScheme()) && "open.spotify.com".equals(u.getHost()));
                if (!spotify) return false;
                try {
                    startActivity(new Intent(Intent.ACTION_VIEW, u).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK));
                    Log.i(TAG, "HEARTH_OPEN spotify");
                } catch (Exception e) {
                    Log.w(TAG, "HEARTH_OPEN spotify failed: " + e.getClass().getSimpleName());
                }
                return true;
            }

            @Override
            public void onReceivedError(WebView v, WebResourceRequest r, WebResourceError err) {
                if (!r.isForMainFrame()) return;
                // Hub unreachable: plain black instead of the bright error page. The screensaver retries every 10 min.
                Log.w(TAG, "HEARTH_PAGE_ERROR " + err.getErrorCode() + " " + r.getUrl());
                if (!saverOn && HOME_URL.equals(r.getUrl().toString())) {   // hub down: fall back to the built-in Allegra look
                    Log.w(TAG, "HEARTH_HOME fallback to built-in page");
                    v.loadUrl(DEFAULT_URL);
                    return;
                }
                if (saverOn) saverRetryAt = SystemClock.elapsedRealtime() + 10 * 60_000L;
                v.loadData("<html><body style='background:#000'></body></html>", "text/html", null);
            }
        });
        web.setWebChromeClient(new WebChromeClient() {
            @Override
            public boolean onConsoleMessage(ConsoleMessage m) {
                Log.i(TAG, m.message());
                return true;
            }
        });
        setContentView(web);
        hideBars();
        startFailSafe();
        handleIntent(getIntent(), true);
    }

    @Override
    protected void onNewIntent(Intent intent) {
        super.onNewIntent(intent);
        handleIntent(intent, false);
    }

    private void handleIntent(Intent intent, boolean first) {
        String url = intent == null ? null : intent.getStringExtra("url");
        if (url != null || first) web.loadUrl(url != null ? url : HOME_URL);
        if (intent != null) {
            String sv = intent.getStringExtra("saver");
            if (sv != null) saverUrl = sv;
            if (intent.hasExtra("idle_minutes")) idleMs = Math.max(0, intent.getIntExtra("idle_minutes", 5)) * 60_000L;
            if (intent.hasExtra("saver_minutes")) saverMaxMs = Math.max(1, intent.getIntExtra("saver_minutes", 120)) * 60_000L;
        }
        if (url != null) { saverOn = false; homeUrl = null; }
        lastKey = SystemClock.elapsedRealtime();
        Log.i(TAG, "HEARTH_SAVER idle " + (idleMs / 60_000L) + " min, max " + (saverMaxMs / 60_000L) + " min, page " + saverUrl);
        int minutes = intent == null ? 0 : intent.getIntExtra("minutes", 0);
        if (minutes > 0) {
            handler.removeCallbacks(timeUp);
            handler.postDelayed(timeUp, minutes * 60_000L);
            Log.i(TAG, "HEARTH_SHELL time limit " + minutes + " min");
        }
    }

    private final Runnable timeUp = () -> close("HEARTH_SHELL time limit reached");

    // ---------- fail-safe ----------
    private void startFailSafe() {
        if (Build.VERSION.SDK_INT >= 29) {
            PowerManager.OnThermalStatusChangedListener l = this::onThermal;
            pm.addThermalStatusListener(getMainExecutor(), l);
            thermalListener = l;
        }
        handler.post(thermalLog);
        handler.postDelayed(idleCheck, 15_000L);
    }

    private final Runnable idleCheck = new Runnable() {
        @Override
        public void run() {
            if (closing) return;
            long now = SystemClock.elapsedRealtime();
            if (!saverOn && idleMs > 0 && now - lastKey >= idleMs) startSaver();
            else if (saverOn && now - saverSince >= saverMaxMs) { close("HEARTH_SAVER max time reached"); return; }
            else if (saverOn && saverRetryAt > 0 && now >= saverRetryAt) { saverRetryAt = 0; web.loadUrl(saverUrl); }
            handler.postDelayed(this, 15_000L);
        }
    };

    private void startSaver() {
        homeUrl = lastPageUrl;
        saverOn = true;
        saverRetryAt = 0;
        saverSince = SystemClock.elapsedRealtime();
        // Tell the old page to stop, then replace it: the old document and its graphics are thrown away.
        web.evaluateJavascript("window.hearthStop && hearthStop()", null);
        web.loadUrl(saverUrl);
        Log.i(TAG, "HEARTH_SAVER start (unloaded " + homeUrl + ")");
    }

    private void stopSaver() {
        saverOn = false;
        web.evaluateJavascript("window.hearthStop && hearthStop()", null);
        web.loadUrl(homeUrl != null ? homeUrl : HOME_URL);
        Log.i(TAG, "HEARTH_SAVER end (back to " + homeUrl + ")");
    }

    private void onThermal(int status) {
        Log.i(TAG, "HEARTH_THERMAL_STATUS " + status);
        if (status >= SHUTDOWN_AT) {
            close("HEARTH_THERMAL_SHUTDOWN status " + status);
        } else if (status >= LOW_POWER_AT && !lowPower) {
            lowPower = true;
            web.evaluateJavascript("window.hearthLowPower && hearthLowPower(true)", null);
        } else if (status < LOW_POWER_AT && lowPower) {
            lowPower = false;
            web.evaluateJavascript("window.hearthLowPower && hearthLowPower(false)", null);
        }
    }

    private final Runnable thermalLog = new Runnable() {
        @Override
        public void run() {
            int status = Build.VERSION.SDK_INT >= 29 ? pm.getCurrentThermalStatus() : -1;
            float headroom = Build.VERSION.SDK_INT >= 30 ? pm.getThermalHeadroom(10) : -1f;
            Log.i(TAG, "HEARTH_THERMAL {\"status\":" + status + ",\"headroom\":" + headroom + "}");
            onThermal(status);
            if (!closing) handler.postDelayed(this, 60_000L);
        }
    };

    private void close(String why) {
        if (closing) return;
        closing = true;
        Log.w(TAG, why);
        web.evaluateJavascript("window.hearthStop && hearthStop()", null);
        handler.postDelayed(this::finish, 300);
    }

    // ---------- home bridge ----------
    private boolean trusted() {
        String u = currentUrl;
        return u.startsWith(HUB_PREFIX) || u.startsWith("file:///android_asset/");
    }

    private Intent launchIntent(String pkg, String label) {
        PackageManager pmg = getPackageManager();
        Intent i = pkg == null || pkg.isEmpty() ? null : pmg.getLeanbackLaunchIntentForPackage(pkg);
        if (i != null) return i;
        if (label == null || label.isEmpty()) return null;
        Intent q = new Intent(Intent.ACTION_MAIN).addCategory(Intent.CATEGORY_LEANBACK_LAUNCHER);
        for (ResolveInfo r : pmg.queryIntentActivities(q, 0)) {
            if (label.equalsIgnoreCase(String.valueOf(r.loadLabel(pmg)))) return pmg.getLeanbackLaunchIntentForPackage(r.activityInfo.packageName);
        }
        return null;
    }

    private class Bridge {
        @JavascriptInterface
        public String apps() {
            if (!trusted()) return "[]";
            PackageManager pmg = getPackageManager();
            Intent q = new Intent(Intent.ACTION_MAIN).addCategory(Intent.CATEGORY_LEANBACK_LAUNCHER);
            List<ResolveInfo> l = pmg.queryIntentActivities(q, 0);
            StringBuilder b = new StringBuilder("[");
            for (ResolveInfo r : l) {
                if (r.activityInfo.packageName.equals(getPackageName())) continue;
                if (b.length() > 1) b.append(',');
                b.append("{\"pkg\":\"").append(esc(r.activityInfo.packageName)).append("\",\"label\":\"")
                 .append(esc(String.valueOf(r.loadLabel(pmg)))).append("\"}");
            }
            return b.append(']').toString();
        }

        @JavascriptInterface
        public void open(String pkg, String label) {
            if (!trusted()) { Log.w(TAG, "HEARTH_OPEN refused (untrusted page)"); return; }
            runOnUiThread(() -> {
                Intent i = launchIntent(pkg, label);
                if (i == null) { Log.w(TAG, "HEARTH_OPEN not installed: " + pkg + " / " + label); return; }
                try { startActivity(i); Log.i(TAG, "HEARTH_OPEN " + i.getPackage()); }
                catch (Exception e) { Log.w(TAG, "HEARTH_OPEN failed: " + e.getClass().getSimpleName()); }
            });
        }


        private final HashMap<String, String> iconCache = new HashMap<>();

        /** Banner (else icon) of an app as a small data: URI, or "" when the app has none. Cached. */
        @JavascriptInterface
        public synchronized String icon(String pkg) {
            if (!trusted() || pkg == null) return "";
            String hit = iconCache.get(pkg);
            if (hit != null) return hit;
            String out = "";
            try {
                PackageManager pmg = getPackageManager();
                Intent li = pmg.getLeanbackLaunchIntentForPackage(pkg);
                if (li != null && li.getComponent() != null) {
                    android.content.pm.ActivityInfo ai = pmg.getActivityInfo(li.getComponent(), 0);
                    android.graphics.drawable.Drawable d = ai.loadBanner(pmg);
                    if (d == null) d = ai.loadIcon(pmg);
                    android.graphics.Bitmap bm = android.graphics.Bitmap.createBitmap(192, 108, android.graphics.Bitmap.Config.ARGB_8888);
                    android.graphics.Canvas c = new android.graphics.Canvas(bm);
                    d.setBounds(0, 0, 192, 108);
                    d.draw(c);
                    java.io.ByteArrayOutputStream bo = new java.io.ByteArrayOutputStream();
                    bm.compress(android.graphics.Bitmap.CompressFormat.PNG, 100, bo);
                    out = "data:image/png;base64," + android.util.Base64.encodeToString(bo.toByteArray(), android.util.Base64.NO_WRAP);
                    bm.recycle();
                }
            } catch (Exception e) { Log.w(TAG, "HEARTH_ICON failed " + pkg + ": " + e.getClass().getSimpleName()); }
            iconCache.put(pkg, out);
            return out;
        }

        private String esc(String x) { return x.replace("\\", "\\\\").replace("\"", "\\\""); }
    }

    // ---------- keys and lifecycle ----------
    @Override
    public boolean dispatchKeyEvent(KeyEvent e) {
        lastKey = SystemClock.elapsedRealtime();
        if (saverOn) {
            // Any key wakes up; that key does nothing else (Back included: it does not close the app here).
            if (e.getAction() == KeyEvent.ACTION_DOWN) { swallowUp = true; stopSaver(); }
            return true;
        }
        if (swallowUp) {   // the rest of the waking key press (repeats and its release)
            if (e.getAction() == KeyEvent.ACTION_UP) swallowUp = false;
            return true;
        }
        if (e.getKeyCode() == KeyEvent.KEYCODE_BACK) {
            if (e.getAction() == KeyEvent.ACTION_UP) {
                // 0.0.8: the page gets Back first (closing the app wheel); only if it does not use it, the app closes.
                web.evaluateJavascript("(window.hearthBack && hearthBack()) === true", value -> {
                    if (!"true".equals(value)) close("HEARTH_SHELL back pressed");
                });
            }
            return true;
        }
        return super.dispatchKeyEvent(e);
    }

    private void hideBars() {
        getWindow().getDecorView().setSystemUiVisibility(
                View.SYSTEM_UI_FLAG_FULLSCREEN | View.SYSTEM_UI_FLAG_HIDE_NAVIGATION
                        | View.SYSTEM_UI_FLAG_IMMERSIVE_STICKY | View.SYSTEM_UI_FLAG_LAYOUT_STABLE);
    }

    @Override
    protected void onResume() { super.onResume(); web.onResume(); web.resumeTimers(); hideBars(); }

    @Override
    protected void onPause() { web.onPause(); web.pauseTimers(); super.onPause(); }

    @Override
    protected void onStop() {
        super.onStop();
        // Not visible (Home pressed, TV off): close, so nothing keeps drawing or warming the dongle.
        if (!isChangingConfigurations()) close("HEARTH_SHELL stopped (not visible)");
    }

    @Override
    protected void onDestroy() {
        handler.removeCallbacksAndMessages(null);
        if (Build.VERSION.SDK_INT >= 29 && thermalListener != null)
            pm.removeThermalStatusListener((PowerManager.OnThermalStatusChangedListener) thermalListener);
        web.destroy();
        super.onDestroy();
    }
}
