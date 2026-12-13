package com.intruderguard.app;

import android.content.Context;
import android.content.Intent;
import android.view.Gravity;
import android.view.View;
import android.widget.FrameLayout;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.TextView;

import org.json.JSONArray;
import org.json.JSONObject;

import java.util.ArrayList;
import java.util.HashMap;
import java.util.List;
import java.util.Map;

class CamerasScreen extends Screen {
    private LinearLayout list;
    private String sig = "";
    private final List<MjpegView> live = new ArrayList<>();
    private final Map<String, TextView[]> badges = new HashMap<>();

    CamerasScreen(MainActivity a) { super(a); }

    @Override
    View build() {
        Context c = a;
        LinearLayout col = UI.vbox(c);
        col.setPadding(UI.dp(16), UI.dp(4), UI.dp(16), UI.dp(20));
        LinearLayout head = UI.hbox(c);
        head.addView(UI.tv(c, "Live cameras", 18, UI.TXT, true), UI.weight(1, 0, 0, 0, 0));
        head.addView(UI.ghost(c, "Full console", v -> a.startActivity(new Intent(a, ConsoleActivity.class))), UI.lp(UI.WRAP, 40));
        col.addView(head, UI.lp(UI.MATCH, UI.WRAP, 0, 0, 0, 10));
        list = UI.vbox(c);
        col.addView(list);
        ScrollView sv = new ScrollView(c);
        sv.addView(col);
        return sv;
    }

    @Override
    void onShow() { for (MjpegView m : live) m.play(m.getTag().toString(), 1); }

    @Override
    void onHide() { for (MjpegView m : live) m.stopPlay(); }

    @Override
    void onState(JSONObject s) {
        if (list == null) return;
        JSONArray cams = s.optJSONArray("cameras");
        int n = cams == null ? 0 : cams.length();
        StringBuilder sg = new StringBuilder();
        for (int i = 0; i < n; i++) sg.append(cams.optJSONObject(i).optString("name")).append(',');
        if (!sg.toString().equals(sig)) {
            sig = sg.toString();
            for (MjpegView m : live) m.stopPlay();
            live.clear();
            badges.clear();
            list.removeAllViews();
            if (n == 0) list.addView(UI.tv(a, "No cameras yet.\nOpen \"This phone\" to turn this phone into one, or add a CCTV/RTSP stream from the full console.", 14, UI.MUTED, false), UI.lp(UI.MATCH, UI.WRAP, 0, 24, 0, 0));
            for (int i = 0; i < n; i++) list.addView(cameraCard(cams.optJSONObject(i)), UI.lp(UI.MATCH, UI.WRAP, 0, 0, 0, 14));
            onShow();
        }
        for (int i = 0; i < n; i++) {
            JSONObject c = cams.optJSONObject(i);
            TextView[] b = badges.get(c.optString("name"));
            if (b == null) continue;
            boolean on = "online".equals(c.optString("status"));
            b[0].setText(on ? "LIVE" : c.optString("status").toUpperCase());
            int col = on ? UI.GREEN : UI.AMBER;
            b[0].setTextColor(col);
            b[0].setBackground(UI.shape(UI.alpha(col, 36), 20, UI.alpha(col, 90)));
            b[1].setText(c.optDouble("fps") + " fps  |  " + c.optInt("people") + " people" + (c.optBoolean("night") ? "  |  night" : ""));
        }
    }

    private View cameraCard(JSONObject cam) {
        final String name = cam.optString("name");
        LinearLayout card = UI.vbox(a);
        card.setBackground(UI.shape(UI.PANEL, 16, UI.LINE));
        FrameLayout f = new FrameLayout(a);
        MjpegView m = new MjpegView(a);
        m.setTag("/video/" + Net.enc(name));
        f.addView(m, new FrameLayout.LayoutParams(UI.MATCH, UI.MATCH));
        m.setClipToOutline(true);
        card.addView(f, UI.lp(UI.MATCH, 190));
        live.add(m);
        f.setOnClickListener(v -> LiveActivity.open(a, name));

        LinearLayout foot = UI.hbox(a);
        foot.setPadding(UI.dp(14), UI.dp(10), UI.dp(14), UI.dp(12));
        LinearLayout t = UI.vbox(a);
        t.addView(UI.tv(a, name, 15, UI.TXT, true));
        TextView stats = UI.tv(a, "", 12, UI.MUTED, false);
        t.addView(stats);
        foot.addView(t, UI.weight(1, 0, 0, 0, 0));
        TextView badge = UI.chip(a, "LIVE", UI.GREEN);
        foot.addView(badge);
        card.addView(foot);
        badges.put(name, new TextView[]{badge, stats});
        return card;
    }
}
