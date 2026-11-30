package com.hearth.tv;

import android.app.Activity;
import android.content.Intent;
import android.os.Build;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.os.PowerManager;
import android.util.Log;
import android.view.KeyEvent;
import android.view.View;
import android.view.WindowManager;
import android.webkit.ConsoleMessage;
import android.webkit.WebChromeClient;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;

/**
 * Hearth TV shell, v0.0.2.
 * One full-screen WebView. Default page: Allegra's light look, looping her four modes.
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
 * Other page: adb shell am start -n com.hearth.tv/.MainActivity --es url <url>
 */
public class MainActivity extends Activity {
    private static final String TAG = "HearthTV";
    private static final String DEFAULT_URL = "file:///android_asset/look/index.html?seq=1";
    private static final int LOW_POWER_AT = 2;   // PowerManager.THERMAL_STATUS_MODERATE
    private static final int SHUTDOWN_AT = 3;    // PowerManager.THERMAL_STATUS_SEVERE
    private WebView web;
    private PowerManager pm;
    private final Handler handler = new Handler(Looper.getMainLooper());
    private Object thermalListener;
    private boolean lowPower = false, closing = false;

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
        web.setWebViewClient(new WebViewClient());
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
        if (url != null || first) web.loadUrl(url != null ? url : DEFAULT_URL);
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

    // ---------- keys and lifecycle ----------
    @Override
    public boolean dispatchKeyEvent(KeyEvent e) {
        if (e.getKeyCode() == KeyEvent.KEYCODE_BACK) {
            if (e.getAction() == KeyEvent.ACTION_UP) close("HEARTH_SHELL back pressed");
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
