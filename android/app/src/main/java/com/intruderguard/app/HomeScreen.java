package com.intruderguard.app;

import android.content.Context;
import android.content.Intent;
import android.view.Gravity;
import android.view.View;
import android.widget.FrameLayout;
import android.widget.HorizontalScrollView;
import android.widget.ImageView;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.TextView;

import org.json.JSONArray;
import org.json.JSONObject;

import java.util.ArrayList;
import java.util.List;

class HomeScreen extends Screen {
    private TextView heroTitle, heroSub;
    private LinearLayout heroCard;
    private TextView[] tileNum = new TextView[4];
    private LinearLayout strip, recent, chips;
    private String camSig = "", evSig = "";
    private final List<MjpegView> live = new ArrayList<>();

    HomeScreen(MainActivity a) { super(a); }

    private LinearLayout approvalCard;
    private TextView approvalTv;

    private LinearLayout tile(Context c, int idx, String label, int color) {
        LinearLayout t = UI.card(c);
        tileNum[idx] = UI.tv(c, "-", 26, color, true);
        t.addView(tileNum[idx]);
        t.addView(UI.tv(c, label, 12, UI.MUTED, false));
        return t;
    }

    @Override
    View build() {
        Context c = a;
        LinearLayout col = UI.vbox(c);
        col.setPadding(UI.dp(16), UI.dp(4), UI.dp(16), UI.dp(20));

        approvalCard = UI.card(c);                                   // owner only: people waiting to join
        approvalCard.setBackground(UI.shape(UI.alpha(UI.AMBER, 30), 16, UI.alpha(UI.AMBER, 120)));
        approvalTv = UI.tv(c, "", 14, UI.TXT, true);
        approvalCard.addView(approvalTv);
        approvalCard.addView(UI.tv(c, "Tap to review and approve", 12, UI.MUTED, false));
        approvalCard.setOnClickListener(v -> a.select(4));
        approvalCard.setVisibility(View.GONE);
        col.addView(approvalCard, UI.lp(UI.MATCH, UI.WRAP, 0, 0, 0, 12));

        heroCard = UI.card(c);
        LinearLayout hero = UI.hbox(c);
        ImageView shield = UI.icon(c, R.drawable.ic_shield, UI.GREEN, 44);
        hero.addView(shield, UI.lp(44, 44, 0, 0, 14, 0));
        LinearLayout ht = UI.vbox(c);
        heroTitle = UI.tv(c, "Connecting...", 20, UI.TXT, true);
        heroSub = UI.tv(c, "", 13, UI.MUTED, false);
        ht.addView(heroTitle);
        ht.addView(heroSub);
        hero.addView(ht, UI.weight(1, 0, 0, 0, 0));
        heroCard.addView(hero);
        chips = UI.hbox(c);
        HorizontalScrollView cs = new HorizontalScrollView(c);
        cs.setHorizontalScrollBarEnabled(false);
        cs.addView(chips);
        heroCard.addView(cs, UI.lp(UI.MATCH, UI.WRAP, 0, 12, 0, 0));
        col.addView(heroCard, UI.lp(UI.MATCH, UI.WRAP, 0, 0, 0, 12));

        LinearLayout r1 = UI.hbox(c), r2 = UI.hbox(c);
        r1.addView(tile(c, 0, "Events flagged", UI.TXT), UI.weight(1, 0, 0, 6, 0));
        r1.addView(tile(c, 1, "Alerts sent to you", UI.RED), UI.weight(1, 6, 0, 0, 0));
        r2.addView(tile(c, 2, "Filtered out by AI", UI.GREEN), UI.weight(1, 0, 0, 6, 0));
        r2.addView(tile(c, 3, "Cameras online", UI.ACCENT), UI.weight(1, 6, 0, 0, 0));
        col.addView(r1, UI.lp(UI.MATCH, UI.WRAP, 0, 0, 0, 12));
        col.addView(r2, UI.lp(UI.MATCH, UI.WRAP, 0, 0, 0, 16));

        LinearLayout h1 = UI.hbox(c);
        h1.addView(UI.tv(c, "Live cameras", 16, UI.TXT, true), UI.weight(1, 0, 0, 0, 0));
        TextView all = UI.tv(c, "See all", 13, UI.ACCENT, true);
        all.setOnClickListener(v -> a.select(2));
        h1.addView(all);
        col.addView(h1, UI.lp(UI.MATCH, UI.WRAP, 0, 0, 0, 8));
        strip = UI.hbox(c);
        HorizontalScrollView hs = new HorizontalScrollView(c);
        hs.setHorizontalScrollBarEnabled(false);
        hs.addView(strip);
        col.addView(hs, UI.lp(UI.MATCH, UI.WRAP, 0, 0, 0, 16));

        LinearLayout h2 = UI.hbox(c);
        h2.addView(UI.tv(c, "Recent alerts", 16, UI.TXT, true), UI.weight(1, 0, 0, 0, 0));
        TextView more = UI.tv(c, "See all", 13, UI.ACCENT, true);
        more.setOnClickListener(v -> a.select(1));
        h2.addView(more);
        col.addView(h2, UI.lp(UI.MATCH, UI.WRAP, 0, 0, 0, 8));
        recent = UI.vbox(c);
        col.addView(recent);

        ScrollView sv = new ScrollView(c);
        sv.addView(col);
        return sv;
    }

    @Override
    void onShow() { for (MjpegView m : live) m.play(m.getTag().toString(), 2); }

    @Override
    void onHide() { for (MjpegView m : live) m.stopPlay(); }

    @Override
    void onState(JSONObject s) {
        if (heroTitle == null) return;
        Context c = a;
        int pend = s.optInt("pending_users", 0);
        approvalCard.setVisibility(pend > 0 ? View.VISIBLE : View.GONE);
        approvalTv.setText(pend == 1 ? "1 person is waiting for your approval" : pend + " people are waiting for your approval");
        JSONArray cams = s.optJSONArray("cameras"), evs = s.optJSONArray("events");
        JSONObject t = s.optJSONObject("totals"), sys = s.optJSONObject("system");
        int n = cams == null ? 0 : cams.length(), on = 0;
        for (int i = 0; i < n; i++) if ("online".equals(cams.optJSONObject(i).optString("status"))) on++;
        if (t != null) {
            tileNum[0].setText(String.valueOf(t.optInt("events")));
            tileNum[1].setText(String.valueOf(t.optInt("alerted")));
            tileNum[2].setText(String.valueOf(t.optInt("suppressed")));
        }
        tileNum[3].setText(on + " / " + n);

        int color;
        if (n == 0) {
            heroTitle.setText("No cameras yet");
            heroSub.setText("Add one from the Cameras tab, or stream this phone.");
            color = UI.MUTED;
        } else if (on < n) {
            heroTitle.setText((n - on) + " camera" + (n - on > 1 ? "s" : "") + " offline");
            heroSub.setText("The server is retrying; you'll get a notice when it is back.");
            color = UI.AMBER;
        } else {
            heroTitle.setText("All clear");
            heroSub.setText("Watching " + n + " camera" + (n > 1 ? "s" : "") + " around the clock.");
            color = UI.GREEN;
        }
        ((ImageView) ((LinearLayout) heroCard.getChildAt(0)).getChildAt(0)).setColorFilter(color);

        chips.removeAllViews();
        if (sys != null) {
            chips.addView(UI.chip(c, sys.optBoolean("groq") ? "AI filter on" : "AI filter off", sys.optBoolean("groq") ? UI.GREEN : UI.MUTED), UI.lp(UI.WRAP, UI.WRAP, 0, 0, 6, 0));
            chips.addView(UI.chip(c, sys.optBoolean("telegram") ? "Telegram on" : "Telegram off", sys.optBoolean("telegram") ? UI.GREEN : UI.MUTED), UI.lp(UI.WRAP, UI.WRAP, 0, 0, 6, 0));
            chips.addView(UI.chip(c, ("" + sys.optString("device")).startsWith("cuda") ? "GPU" : "CPU", UI.ACCENT), UI.lp(UI.WRAP, UI.WRAP, 0, 0, 6, 0));
            chips.addView(UI.chip(c, s.optBoolean("public") ? "Cloud" : "Local network", UI.ACCENT));
        }

        // live strip: rebuilt only when the camera list changes
        StringBuilder sig = new StringBuilder();
        for (int i = 0; i < n; i++) sig.append(cams.optJSONObject(i).optString("name")).append(',');
        if (!sig.toString().equals(camSig)) {
            camSig = sig.toString();
            for (MjpegView m : live) m.stopPlay();
            live.clear();
            strip.removeAllViews();
            for (int i = 0; i < Math.min(n, 4); i++) {
                final String name = cams.optJSONObject(i).optString("name");
                FrameLayout f = new FrameLayout(c);
                f.setBackground(UI.shape(UI.PANEL, 14, UI.LINE));
                MjpegView m = new MjpegView(c);
                m.setTag("/video/" + Net.enc(name));
                f.addView(m, new FrameLayout.LayoutParams(UI.MATCH, UI.MATCH));
                TextView nm = UI.tv(c, name, 11, 0xFFFFFFFF, true);
                nm.setBackground(UI.shape(0x99000000, 8, 0));
                nm.setPadding(UI.dp(8), UI.dp(3), UI.dp(8), UI.dp(3));
                nm.setSingleLine(true);
                f.addView(nm, new FrameLayout.LayoutParams(UI.WRAP, UI.WRAP, Gravity.BOTTOM | Gravity.START));
                f.setOnClickListener(v -> LiveActivity.open(a, name));
                strip.addView(f, UI.lp(220, 124, 0, 0, 10, 0));
                live.add(m);
            }
            onShow();
        }

        // recent alerts (only alerted events), rebuilt only when they change
        StringBuilder es = new StringBuilder();
        List<JSONObject> list = new ArrayList<>();
        for (int i = 0; evs != null && i < evs.length() && list.size() < 4; i++) {
            JSONObject e = evs.optJSONObject(i);
            if (e.optBoolean("alerted")) {
                list.add(e);
                es.append(e.optLong("id")).append(e.optString("review")).append(',');
            }
        }
        if (!es.toString().equals(evSig)) {
            evSig = es.toString();
            recent.removeAllViews();
            if (list.isEmpty()) recent.addView(UI.tv(c, "No alerts yet. When someone enters a restricted zone you'll see it here and get a notification.", 13, UI.MUTED, false));
            for (JSONObject e : list) recent.addView(AlertsScreen.card(a, e), UI.lp(UI.MATCH, UI.WRAP, 0, 0, 0, 8));
        }
    }
}
