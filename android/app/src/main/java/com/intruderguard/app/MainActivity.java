package com.intruderguard.app;

import android.Manifest;
import android.app.Activity;
import android.content.SharedPreferences;
import android.content.pm.PackageManager;
import android.graphics.Color;
import android.graphics.ImageFormat;
import android.graphics.Rect;
import android.graphics.YuvImage;
import android.hardware.Camera;
import android.os.Bundle;
import android.view.Gravity;
import android.view.KeyEvent;
import android.view.Surface;
import android.view.SurfaceHolder;
import android.view.SurfaceView;
import android.view.View;
import android.view.ViewGroup;
import android.view.WindowManager;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.Button;
import android.widget.EditText;
import android.widget.FrameLayout;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.TextView;

import java.io.ByteArrayOutputStream;
import java.io.OutputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.net.URLEncoder;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;

/**
 * Intruder Guard: one app, two jobs.
 *  - "Use this phone as a camera": streams the back camera to the detector on your laptop
 *    (JPEG frames over Wi-Fi, ~8 fps). The phone then shows up in the laptop's console by itself.
 *  - "Watch the console": opens the live console (video, AI-checked alerts) full screen.
 * No accounts, no cloud: phone and laptop just need to be on the same network.
 */
public class MainActivity extends Activity implements SurfaceHolder.Callback, Camera.PreviewCallback {
    private static final int REQ_CAMERA = 7;
    private static final int BG = Color.rgb(11, 15, 20), PANEL = Color.rgb(24, 33, 43), TXT = Color.rgb(230, 237, 243),
            MUTED = Color.rgb(139, 152, 165), ACCENT = Color.rgb(76, 194, 255);

    private SharedPreferences prefs;
    private EditText addrIn, keyIn, nameIn;
    private TextView statusTv;
    private WebView web;
    private Camera camera;
    private SurfaceView surface;
    private boolean streaming;
    private int pw, ph;
    private long lastSent;
    private volatile boolean sending;
    private int frames;
    private long lastStatus;
    private final ExecutorService net = Executors.newSingleThreadExecutor();

    @Override
    protected void onCreate(Bundle b) {
        super.onCreate(b);
        prefs = getSharedPreferences("guard", MODE_PRIVATE);
        showSetup();
    }

    // ------------------------------------------------------------------ setup screen
    private int dp(int v) {
        return (int) (v * getResources().getDisplayMetrics().density);
    }

    private TextView label(String t, int size, int color) {
        TextView v = new TextView(this);
        v.setText(t);
        v.setTextSize(size);
        v.setTextColor(color);
        return v;
    }

    private EditText field(String hint, String value) {
        EditText e = new EditText(this);
        e.setHint(hint);
        e.setText(value);
        e.setSingleLine(true);
        e.setTextColor(TXT);
        e.setHintTextColor(MUTED);
        e.setBackgroundColor(PANEL);
        e.setPadding(dp(12), dp(12), dp(12), dp(12));
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(-1, -2);
        lp.setMargins(0, dp(6), 0, dp(6));
        e.setLayoutParams(lp);
        return e;
    }

    private Button button(String t, int color) {
        Button bt = new Button(this);
        bt.setText(t);
        bt.setAllCaps(false);
        bt.setTextColor(Color.WHITE);
        bt.setBackgroundColor(color);
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(-1, dp(52));
        lp.setMargins(0, dp(8), 0, dp(4));
        bt.setLayoutParams(lp);
        return bt;
    }

    private void showSetup() {
        stopCamera();
        web = null;
        getWindow().clearFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
        LinearLayout col = new LinearLayout(this);
        col.setOrientation(LinearLayout.VERTICAL);
        col.setPadding(dp(22), dp(40), dp(22), dp(22));
        col.setBackgroundColor(BG);
        col.addView(label("Intruder Guard", 26, TXT));
        col.addView(label("AI that watches the cameras so people don't have to", 13, MUTED));
        col.addView(label("\nLaptop address (shown by demo.py)", 12, MUTED));
        addrIn = field("192.168.1.5:8000", prefs.getString("addr", ""));
        col.addView(addrIn);
        col.addView(label("Pairing key", 12, MUTED));
        keyIn = field("e.g. 4f9a2c", prefs.getString("key", ""));
        col.addView(keyIn);
        col.addView(label("Name of this camera", 12, MUTED));
        nameIn = field("phone-1", prefs.getString("name", "phone-1"));
        col.addView(nameIn);
        Button cam = button("Use this phone as a camera", Color.rgb(15, 95, 134));
        Button watch = button("Watch the console", Color.rgb(60, 70, 82));
        col.addView(cam);
        col.addView(watch);
        statusTv = label("Phone and laptop must be on the same Wi-Fi (or the laptop on the phone's hotspot).", 12, MUTED);
        statusTv.setPadding(0, dp(14), 0, 0);
        col.addView(statusTv);
        cam.setOnClickListener(v -> {
            if (!save()) return;
            if (checkSelfPermission(Manifest.permission.CAMERA) == PackageManager.PERMISSION_GRANTED) startStreaming();
            else requestPermissions(new String[]{Manifest.permission.CAMERA}, REQ_CAMERA);
        });
        watch.setOnClickListener(v -> {
            if (save()) openConsole();
        });
        ScrollView sv = new ScrollView(this);
        sv.setBackgroundColor(BG);
        sv.addView(col);
        setContentView(sv);
    }

    private boolean save() {
        String a = addrIn.getText().toString().trim().replace("http://", "").replaceAll("/+$", "");
        String k = keyIn.getText().toString().trim();
        String n = nameIn.getText().toString().trim();
        if (n.isEmpty()) n = "phone-1";
        if (a.isEmpty()) {
            statusTv.setText("Enter the laptop address first, e.g. 192.168.1.5:8000");
            return false;
        }
        if (!a.contains(":")) a = a + ":8000";
        prefs.edit().putString("addr", a).putString("key", k).putString("name", n).apply();
        return true;
    }

    // ------------------------------------------------------------------ watch the console
    private void openConsole() {
        web = new WebView(this);
        WebSettings s = web.getSettings();
        s.setJavaScriptEnabled(true);
        s.setDomStorageEnabled(true);
        web.setBackgroundColor(BG);
        web.setWebViewClient(new WebViewClient());
        web.loadUrl("http://" + prefs.getString("addr", "") + "/");
        setContentView(web);
    }

    // ------------------------------------------------------------------ phone as a camera
    @Override
    public void onRequestPermissionsResult(int code, String[] perms, int[] res) {
        if (code == REQ_CAMERA && res.length > 0 && res[0] == PackageManager.PERMISSION_GRANTED) startStreaming();
        else if (statusTv != null) statusTv.setText("Camera permission is needed to stream.");
    }

    private void startStreaming() {
        FrameLayout root = new FrameLayout(this);
        root.setBackgroundColor(Color.BLACK);
        surface = new SurfaceView(this);
        root.addView(surface, new FrameLayout.LayoutParams(-1, -1));
        statusTv = label("Starting camera...", 14, Color.WHITE);
        statusTv.setBackgroundColor(Color.argb(150, 0, 0, 0));
        statusTv.setPadding(dp(12), dp(8), dp(12), dp(8));
        FrameLayout.LayoutParams tp = new FrameLayout.LayoutParams(-1, -2, Gravity.TOP);
        root.addView(statusTv, tp);
        Button stop = button("Stop", Color.argb(220, 160, 40, 40));
        FrameLayout.LayoutParams bp = new FrameLayout.LayoutParams(-1, dp(52), Gravity.BOTTOM);
        bp.setMargins(dp(22), 0, dp(22), dp(22));
        root.addView(stop, bp);
        stop.setOnClickListener(v -> showSetup());
        setContentView(root);
        getWindow().addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
        streaming = true;
        frames = 0;
        surface.getHolder().addCallback(this);
    }

    @Override
    public void surfaceCreated(SurfaceHolder holder) {
        try {
            camera = Camera.open();
            Camera.Parameters p = camera.getParameters();
            Camera.Size best = null;
            for (Camera.Size s : p.getSupportedPreviewSizes())
                if (s.width <= 800 && (best == null || s.width > best.width)) best = s;
            if (best != null) p.setPreviewSize(best.width, best.height);
            p.setPreviewFormat(ImageFormat.NV21);
            if (p.getSupportedFocusModes().contains(Camera.Parameters.FOCUS_MODE_CONTINUOUS_VIDEO))
                p.setFocusMode(Camera.Parameters.FOCUS_MODE_CONTINUOUS_VIDEO);
            camera.setParameters(p);
            pw = p.getPreviewSize().width;
            ph = p.getPreviewSize().height;
            camera.setDisplayOrientation(rotation());
            camera.setPreviewDisplay(holder);
            camera.setPreviewCallback(this);
            camera.startPreview();
            setStatus("Streaming to " + prefs.getString("addr", "") + " as '" + prefs.getString("name", "") + "' ...");
        } catch (Exception e) {
            setStatus("Camera error: " + e.getMessage());
        }
    }

    @Override
    public void surfaceChanged(SurfaceHolder h, int f, int w, int hh) {
    }

    @Override
    public void surfaceDestroyed(SurfaceHolder h) {
        stopCamera();
    }

    /** Clockwise degrees to turn a raw sensor frame so people are upright (back camera). */
    private int rotation() {
        Camera.CameraInfo info = new Camera.CameraInfo();
        Camera.getCameraInfo(0, info);
        int deg = 0;
        switch (getWindowManager().getDefaultDisplay().getRotation()) {
            case Surface.ROTATION_90: deg = 90; break;
            case Surface.ROTATION_180: deg = 180; break;
            case Surface.ROTATION_270: deg = 270; break;
            default: deg = 0;
        }
        return (info.orientation - deg + 360) % 360;
    }

    @Override
    public void onPreviewFrame(byte[] data, Camera cam) {
        long now = System.currentTimeMillis();
        if (!streaming || sending || now - lastSent < 110) return;     // ~9 fps max, never queue up
        lastSent = now;
        sending = true;
        final int rot = rotation(), w = pw, h = ph;
        final String url = "http://" + prefs.getString("addr", "") + "/api/push/" + enc(prefs.getString("name", "phone-1"))
                + "?key=" + enc(prefs.getString("key", ""));
        net.execute(() -> {
            try {
                ByteArrayOutputStream bos = new ByteArrayOutputStream();
                new YuvImage(data, ImageFormat.NV21, w, h, null).compressToJpeg(new Rect(0, 0, w, h), 60, bos);
                byte[] jpg = bos.toByteArray();
                HttpURLConnection c = (HttpURLConnection) new URL(url).openConnection();
                c.setRequestMethod("POST");
                c.setDoOutput(true);
                c.setConnectTimeout(3000);
                c.setReadTimeout(3000);
                c.setFixedLengthStreamingMode(jpg.length);
                c.setRequestProperty("Content-Type", "image/jpeg");
                c.setRequestProperty("X-Rotate", String.valueOf(rot));
                try (OutputStream os = c.getOutputStream()) {
                    os.write(jpg);
                }
                int code = c.getResponseCode();
                c.disconnect();
                if (code == 200) {
                    frames++;
                    if (System.currentTimeMillis() - lastStatus > 1000) {
                        lastStatus = System.currentTimeMillis();
                        setStatus("Streaming OK: " + frames + " frames sent");
                    }
                } else {
                    setStatus(code == 403 ? "Wrong pairing key (see the laptop screen)" : "Server answered HTTP " + code);
                }
            } catch (Exception e) {
                setStatus("Cannot reach " + prefs.getString("addr", "") + ": check Wi-Fi and that demo.py runs with --lan");
            } finally {
                sending = false;
            }
        });
    }

    private static String enc(String s) {
        try {
            return URLEncoder.encode(s, "UTF-8");
        } catch (Exception e) {
            return s;
        }
    }

    private void setStatus(String t) {
        runOnUiThread(() -> {
            if (statusTv != null) statusTv.setText(t);
        });
    }

    private void stopCamera() {
        streaming = false;
        if (camera != null) {
            try {
                camera.setPreviewCallback(null);
                camera.stopPreview();
                camera.release();
            } catch (Exception ignored) {
            }
            camera = null;
        }
    }

    @Override
    protected void onPause() {
        super.onPause();
        if (streaming) showSetup();      // leaving the app releases the camera cleanly
    }

    @Override
    public boolean onKeyDown(int keyCode, KeyEvent e) {
        if (keyCode == KeyEvent.KEYCODE_BACK && (web != null || streaming)) {
            if (web != null && web.canGoBack()) web.goBack();
            else showSetup();
            return true;
        }
        return super.onKeyDown(keyCode, e);
    }
}
