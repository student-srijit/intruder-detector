package com.intruderguard.app;

import android.Manifest;
import android.content.Context;
import android.content.pm.PackageManager;
import android.os.Handler;
import android.view.View;
import android.view.inputmethod.EditorInfo;
import android.widget.Button;
import android.widget.EditText;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.TextView;
import android.widget.Toast;

import org.json.JSONArray;
import org.json.JSONObject;

/** Turn this phone into a camera: pick lens and quality, press Start. It keeps streaming in the background. */
class PhoneScreen extends Screen {
    private TextView state, stats, hint;
    private Button toggle;
    private LinearLayout segFacing, segQuality;
    private MjpegView preview;
    private android.widget.ImageView local;
    private TextView localCap, aiCap;
    private final Handler h = new Handler();
    private boolean ticking;
    private final Runnable tick = new Runnable() {
        @Override
        public void run() {
            if (!ticking) return;
            refresh();
            h.postDelayed(this, 1000);
        }
    };
    private final Runnable live = new Runnable() {                // on-screen preview straight from the camera, ~5 fps
        @Override
        public void run() {
            if (!ticking) return;
            android.graphics.Bitmap b = CameraService.lastFrame;
            if (local != null && CameraService.running) {
                if (b != null) local.setImageBitmap(b);
                int l = CameraService.luma;
                localCap.setText(b == null ? "Starting the camera..." : l >= 0 && l < 14
                        ? "The camera image is almost black: it is covered, facing a dark spot, or has no light."
                        : "Live from this phone's camera");
                localCap.setTextColor(b != null && l >= 0 && l < 14 ? UI.AMBER : UI.MUTED);
            }
            h.postDelayed(this, 200);
        }
    };

    PhoneScreen(MainActivity a) { super(a); }

    private LinearLayout segmented(String[] names, int sel, java.util.function.IntConsumer on) {
        LinearLayout seg = UI.hbox(a);
        seg.setBackground(UI.shape(UI.PANEL2, 12, UI.LINE));
        seg.setPadding(UI.dp(3), UI.dp(3), UI.dp(3), UI.dp(3));
        for (int i = 0; i < names.length; i++) {
            final int idx = i;
            TextView t = UI.tv(a, names[i], 13.5f, i == sel ? 0xFF06121A : UI.TXT, true);
            t.setGravity(android.view.Gravity.CENTER);
            t.setPadding(0, UI.dp(9), 0, UI.dp(9));
            t.setBackground(i == sel ? UI.shape(UI.ACCENT, 10, 0) : null);
            t.setOnClickListener(v -> {
                on.accept(idx);
                for (int k = 0; k < seg.getChildCount(); k++) {
                    TextView o = (TextView) seg.getChildAt(k);
                    o.setTextColor(k == idx ? 0xFF06121A : UI.TXT);
                    o.setBackground(k == idx ? UI.shape(UI.ACCENT, 10, 0) : null);
                }
                if (CameraService.running) Toast.makeText(a, "Applies the next time you start streaming", Toast.LENGTH_SHORT).show();
            });
            seg.addView(t, UI.weight(1, 0, 0, 0, 0));
        }
        return seg;
    }

    @Override
    View build() {
        Context c = a;
        LinearLayout col = UI.vbox(c);
        col.setPadding(UI.dp(16), UI.dp(4), UI.dp(16), UI.dp(20));

        LinearLayout hero = UI.card(c);
        state = UI.tv(c, "Not streaming", 20, UI.TXT, true);
        hero.addView(state);
        stats = UI.tv(c, "", 13, UI.MUTED, false);
        hero.addView(stats, UI.lp(UI.MATCH, UI.WRAP, 0, 2, 0, 12));
        toggle = UI.primary(c, "Start streaming", v -> toggle());
        hero.addView(toggle, UI.lp(UI.MATCH, 52));
        hint = UI.tv(c, "Your phone becomes a camera in the system: it is analysed like any CCTV feed and keeps running with the screen off.", 12, UI.MUTED, false);
        hero.addView(hint, UI.lp(UI.MATCH, UI.WRAP, 0, 10, 0, 0));
        col.addView(hero, UI.lp(UI.MATCH, UI.WRAP, 0, 0, 0, 12));

        local = new android.widget.ImageView(c);
        local.setScaleType(android.widget.ImageView.ScaleType.FIT_CENTER);
        local.setBackground(UI.shape(0xFF05080B, 14, UI.LINE));
        local.setClipToOutline(true);
        local.setVisibility(View.GONE);
        localCap = UI.tv(c, "", 12, UI.MUTED, false);
        localCap.setVisibility(View.GONE);
        col.addView(local, UI.lp(UI.MATCH, 240, 0, 0, 0, 4));
        col.addView(localCap, UI.lp(UI.MATCH, UI.WRAP, 4, 0, 0, 12));
        aiCap = UI.tv(c, "What the AI sees (boxes and zones drawn by the server)", 12, UI.MUTED, false);
        aiCap.setVisibility(View.GONE);
        col.addView(aiCap, UI.lp(UI.MATCH, UI.WRAP, 4, 0, 0, 4));
        preview = new MjpegView(c);
        preview.setBackground(UI.shape(0xFF05080B, 14, UI.LINE));
        preview.setClipToOutline(true);
        preview.setVisibility(View.GONE);
        col.addView(preview, UI.lp(UI.MATCH, 210, 0, 0, 0, 12));

        LinearLayout opts = UI.card(c);
        opts.addView(UI.tv(c, "Camera", 13, UI.MUTED, false));
        segFacing = segmented(new String[]{"Back", "Front"}, Store.facing(), Store::setFacing);
        opts.addView(segFacing, UI.lp(UI.MATCH, UI.WRAP, 0, 4, 0, 12));
        opts.addView(UI.tv(c, "Quality", 13, UI.MUTED, false));
        segQuality = segmented(new String[]{"Saver", "Balanced", "Sharp"}, Store.quality(), Store::setQuality);
        opts.addView(segQuality, UI.lp(UI.MATCH, UI.WRAP, 0, 4, 0, 12));
        opts.addView(UI.tv(c, "Name shown to the system", 13, UI.MUTED, false));
        EditText name = new EditText(c);
        name.setText(Store.deviceName());
        name.setSingleLine(true);
        name.setTextColor(UI.TXT);
        name.setBackground(UI.shape(UI.PANEL2, 10, UI.LINE));
        name.setPadding(UI.dp(12), UI.dp(10), UI.dp(12), UI.dp(10));
        name.setImeOptions(EditorInfo.IME_ACTION_DONE);
        name.setOnFocusChangeListener((v, f) -> {
            if (!f) {
                Store.setDeviceName(name.getText().toString().isEmpty() ? Store.deviceName() : name.getText().toString());
                name.setText(Store.deviceName());
            }
        });
        opts.addView(name, UI.lp(UI.MATCH, UI.WRAP, 0, 4, 0, 4));
        opts.addView(UI.switchRow(c, "Start automatically", "Resume streaming whenever the app opens", Store.autoStream(), (b, on) -> Store.setAutoStream(on)));
        col.addView(opts);

        ScrollView sv = new ScrollView(c);
        sv.addView(col);
        sv.setOnTouchListener((v, e) -> {
            name.clearFocus();
            return false;
        });
        return sv;
    }

    private void toggle() {
        if (CameraService.running) {
            CameraService.stop(a);
            Net.MAIN.postDelayed(this::refresh, 300);
            return;
        }
        if (a.checkSelfPermission(Manifest.permission.CAMERA) == PackageManager.PERMISSION_GRANTED) begin();
        else a.requestPermissions(new String[]{Manifest.permission.CAMERA}, MainActivity.REQ_CAM);
    }

    void onCameraPermission(boolean ok) {
        if (ok) begin();
        else Toast.makeText(a, "Camera permission is needed to stream.", Toast.LENGTH_LONG).show();
    }

    private void begin() {
        Store.setDeviceName(Store.deviceName());
        CameraService.start(a);
        Net.MAIN.postDelayed(this::refresh, 600);
    }

    private void refresh() {
        if (state == null) return;
        boolean run = CameraService.running;
        toggle.setText(run ? "Stop streaming" : "Start streaming");
        toggle.setBackground(UI.shape(run ? UI.RED : UI.ACCENT, 12, 0));
        toggle.setTextColor(run ? 0xFFFFFFFF : 0xFF06121A);
        if (!run) {
            state.setText(CameraService.status.startsWith("Camera error") ? "Camera problem" : "Not streaming");
            stats.setText(CameraService.status.startsWith("Camera error") ? CameraService.status : "Tap Start to use this phone as camera '" + Store.deviceName() + "'.");
            preview.setVisibility(View.GONE);
            preview.stopPlay();
            local.setVisibility(View.GONE);
            localCap.setVisibility(View.GONE);
            aiCap.setVisibility(View.GONE);
            return;
        }
        local.setVisibility(View.VISIBLE);
        localCap.setVisibility(View.VISIBLE);
        boolean ok = "Streaming".equals(CameraService.status);
        state.setText(ok ? "Streaming live" : CameraService.status);
        stats.setText(ok ? String.format("%.1f fps  |  %d KB/s  |  %d frames sent  |  as '%s'", CameraService.fps, CameraService.kbps, CameraService.frames, Store.deviceName())
                : "Retrying automatically...");
        // show what the AI sees of this phone (the server draws boxes and zones)
        JSONObject s = Hub.state;
        boolean known = false;
        JSONArray cams = s == null ? null : s.optJSONArray("cameras");
        for (int i = 0; cams != null && i < cams.length(); i++) if (Store.deviceName().equals(cams.optJSONObject(i).optString("name"))) known = true;
        if (known) {
            preview.setVisibility(View.VISIBLE);
            aiCap.setVisibility(View.VISIBLE);
            preview.play("/video/" + Net.enc(Store.deviceName()), 1);
        }
    }

    @Override
    void onShow() {
        ticking = true;
        h.post(tick);
        h.post(live);
    }

    @Override
    void onHide() {
        ticking = false;
        h.removeCallbacks(tick);
        h.removeCallbacks(live);
        if (preview != null) preview.stopPlay();
    }
}
