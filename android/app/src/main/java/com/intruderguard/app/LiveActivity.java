package com.intruderguard.app;

import android.app.Activity;
import android.content.Context;
import android.content.Intent;
import android.view.Gravity;
import android.view.View;
import android.view.WindowManager;
import android.widget.FrameLayout;
import android.widget.ImageView;
import android.widget.LinearLayout;
import android.widget.TextView;
import android.widget.Toast;

import org.json.JSONArray;
import org.json.JSONObject;

/** Full-screen live view of one camera, with the AI boxes and zones drawn on by the server. */
public class LiveActivity extends Activity implements Hub.Listener {
    private String name;
    private MjpegView video;
    private TextView info;
    private boolean night;

    static void open(Context c, String name) { c.startActivity(new Intent(c, LiveActivity.class).putExtra("name", name)); }

    @Override
    protected void onCreate(android.os.Bundle b) {
        super.onCreate(b);
        name = getIntent().getStringExtra("name");
        getWindow().addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
        getWindow().setStatusBarColor(0xFF000000);
        getWindow().setNavigationBarColor(0xFF000000);
        FrameLayout f = new FrameLayout(this);
        f.setBackgroundColor(0xFF000000);
        video = new MjpegView(this);
        video.setScaleType(ImageView.ScaleType.FIT_CENTER);
        f.addView(video, new FrameLayout.LayoutParams(UI.MATCH, UI.MATCH));

        LinearLayout top = UI.hbox(this);
        top.setBackgroundColor(0x99000000);
        top.setPadding(UI.dp(8), UI.dp(8), UI.dp(16), UI.dp(8));
        ImageView back = UI.icon(this, R.drawable.ic_back, 0xFFFFFFFF, 28);
        back.setPadding(UI.dp(8), UI.dp(8), UI.dp(8), UI.dp(8));
        back.setOnClickListener(v -> finish());
        top.addView(back, UI.lp(44, 44));
        LinearLayout t = UI.vbox(this);
        t.addView(UI.tv(this, name, 16, 0xFFFFFFFF, true));
        info = UI.tv(this, "Connecting...", 12, 0xFFCCCCCC, false);
        t.addView(info);
        top.addView(t, UI.weight(1, 6, 0, 0, 0));
        f.addView(top, new FrameLayout.LayoutParams(UI.MATCH, UI.WRAP, Gravity.TOP));

        LinearLayout bottom = UI.hbox(this);
        bottom.setPadding(UI.dp(16), UI.dp(12), UI.dp(16), UI.dp(16));
        bottom.setBackgroundColor(0x99000000);
        bottom.addView(UI.ghost(this, "Night mode", v -> toggleNight()), UI.weight(1, 0, 0, 6, 0));
        bottom.addView(UI.ghost(this, "Draw zones on the console", v -> startActivity(new Intent(this, ConsoleActivity.class))), UI.weight(1, 6, 0, 0, 0));
        f.addView(bottom, new FrameLayout.LayoutParams(UI.MATCH, UI.WRAP, Gravity.BOTTOM));
        setContentView(f);
    }

    private void toggleNight() {
        Net.async(() -> Net.post("/api/night", new JSONObject().put("camera", name).put("on", !night)), (ok, err) -> {
            if (err != null) Toast.makeText(this, err.startsWith("read-only") ? "Only the host console can change this." : err, Toast.LENGTH_LONG).show();
            else Toast.makeText(this, !night ? "Night mode on: any person is an alert" : "Night mode off", Toast.LENGTH_SHORT).show();
        });
    }

    @Override
    protected void onResume() {
        super.onResume();
        Hub.retain();
        Hub.LISTENERS.add(this);
        video.play("/video/" + Net.enc(name), 1);
    }

    @Override
    protected void onPause() {
        video.stopPlay();
        Hub.LISTENERS.remove(this);
        Hub.release();
        super.onPause();
    }

    @Override
    public void onState(JSONObject s) {
        JSONArray cams = s.optJSONArray("cameras");
        for (int i = 0; cams != null && i < cams.length(); i++) {
            JSONObject c = cams.optJSONObject(i);
            if (!name.equals(c.optString("name"))) continue;
            night = c.optBoolean("night");
            info.setText(c.optString("status") + "  |  " + c.optDouble("fps") + " fps  |  " + c.optInt("people") + " people" + (night ? "  |  night mode" : ""));
        }
    }

    @Override
    public void onConnection(boolean ok) { if (!ok) info.setText("Reconnecting..."); }
}
