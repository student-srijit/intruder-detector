package com.intruderguard.app;

import android.content.Context;
import android.content.Intent;
import android.view.View;
import android.widget.HorizontalScrollView;
import android.widget.ImageView;
import android.widget.LinearLayout;
import android.widget.TextView;

import org.json.JSONArray;
import org.json.JSONObject;

class AlertsScreen extends Screen {
    private LinearLayout list, filters;
    private TextView summary;
    private int filter;          // 0 alerted, 1 filtered by AI, 2 all
    private String sig = "";
    private JSONArray last;

    AlertsScreen(MainActivity a) { super(a); }

    /** One event as a card: snapshot, what/where/when, severity and the AI's verdict. */
    static View card(MainActivity a, JSONObject ev) {
        LinearLayout row = UI.hbox(a);
        row.setBackground(UI.shape(UI.PANEL, 14, UI.LINE));
        row.setPadding(UI.dp(10), UI.dp(10), UI.dp(10), UI.dp(10));
        ImageView img = new ImageView(a);
        img.setScaleType(ImageView.ScaleType.CENTER_CROP);
        img.setBackground(UI.shape(0xFF05080B, 10, 0));
        img.setClipToOutline(true);
        String snap = ev.optString("snapshot", "");
        if (!snap.isEmpty() && !"null".equals(snap)) Net.loadInto(img, snap);
        row.addView(img, UI.lp(84, 84, 0, 0, 12, 0));

        LinearLayout t = UI.vbox(a);
        LinearLayout top = UI.hbox(a);
        top.addView(UI.tv(a, UI.typeLabel(ev.optString("type")), 15, UI.TXT, true), UI.weight(1, 0, 0, 6, 0));
        top.addView(UI.chip(a, UI.sevText(ev), UI.sevColor(ev)));
        t.addView(top);
        String cam = ev.optString("camera", ""), zone = ev.optString("zone", "");
        String where = (cam.isEmpty() ? "" : cam) + (zone.isEmpty() || "null".equals(zone) ? "" : "  |  " + zone);
        t.addView(UI.tv(a, where + (where.isEmpty() ? "" : "  |  ") + UI.day(ev.optString("ts")) + " " + UI.when(ev.optString("ts")), 12, UI.MUTED, false));
        String ai = ev.optString("ai_description", "");
        if (!ai.isEmpty() && !"null".equals(ai)) {
            TextView d = UI.tv(a, "AI: " + ai, 12.5f, UI.TXT, false);
            d.setMaxLines(2);
            d.setEllipsize(android.text.TextUtils.TruncateAt.END);
            t.addView(d, UI.lp(UI.MATCH, UI.WRAP, 0, 3, 0, 0));
        }
        String rv = ev.optString("review", "");
        if ("real".equals(rv) || "false_alarm".equals(rv))
            t.addView(UI.chip(a, "real".equals(rv) ? "Marked real" : "Marked false alarm", "real".equals(rv) ? UI.RED : UI.GREEN), UI.lp(UI.WRAP, UI.WRAP, 0, 4, 0, 0));
        else if (!ev.optBoolean("alerted"))
            t.addView(UI.chip(a, "Filtered by AI: no alert sent", UI.MUTED), UI.lp(UI.WRAP, UI.WRAP, 0, 4, 0, 0));
        row.addView(t, UI.weight(1, 0, 0, 0, 0));
        row.setOnClickListener(v -> a.startActivity(new Intent(a, DetailActivity.class).putExtra("ev", ev.toString())));
        return row;
    }

    @Override
    View build() {
        Context c = a;
        LinearLayout col = UI.vbox(c);
        filters = UI.hbox(c);
        filters.setPadding(UI.dp(16), UI.dp(2), UI.dp(16), UI.dp(8));
        HorizontalScrollView hs = new HorizontalScrollView(c);
        hs.setHorizontalScrollBarEnabled(false);
        hs.addView(filters);
        col.addView(hs);
        summary = UI.tv(c, "", 12, UI.MUTED, false);
        summary.setPadding(UI.dp(16), 0, UI.dp(16), UI.dp(8));
        col.addView(summary);
        list = UI.vbox(c);
        list.setPadding(UI.dp(16), 0, UI.dp(16), UI.dp(16));
        android.widget.ScrollView sv = new android.widget.ScrollView(c);
        sv.addView(list);
        col.addView(sv, new LinearLayout.LayoutParams(UI.MATCH, 0, 1));
        drawFilters();
        return col;
    }

    private void drawFilters() {
        filters.removeAllViews();
        String[] names = {"Alerts sent", "Filtered by AI", "Everything"};
        for (int i = 0; i < 3; i++) {
            final int idx = i;
            TextView ch = UI.chip(a, names[i], i == filter ? UI.ACCENT : UI.MUTED);
            ch.setTextSize(13);
            ch.setPadding(UI.dp(14), UI.dp(7), UI.dp(14), UI.dp(7));
            ch.setOnClickListener(v -> {
                filter = idx;
                sig = "";
                drawFilters();
                if (last != null) render(last);
            });
            filters.addView(ch, UI.lp(UI.WRAP, UI.WRAP, 0, 0, 8, 0));
        }
    }

    @Override
    void onState(JSONObject s) {
        last = s.optJSONArray("events");
        if (list != null && last != null) render(last);
    }

    private void render(JSONArray evs) {
        StringBuilder g = new StringBuilder().append(filter);
        for (int i = 0; i < evs.length(); i++) g.append(evs.optJSONObject(i).optLong("id")).append(evs.optJSONObject(i).optString("review"));
        if (g.toString().equals(sig)) return;
        sig = g.toString();
        list.removeAllViews();
        int n = 0;
        for (int i = 0; i < evs.length(); i++) {
            JSONObject e = evs.optJSONObject(i);
            boolean al = e.optBoolean("alerted");
            if ((filter == 0 && !al) || (filter == 1 && al)) continue;
            list.addView(card(a, e), UI.lp(UI.MATCH, UI.WRAP, 0, 0, 0, 8));
            n++;
        }
        if (n == 0) list.addView(UI.tv(a, filter == 1 ? "Nothing has been filtered out yet." : "No alerts yet. This list updates live.", 14, UI.MUTED, false), UI.lp(UI.MATCH, UI.WRAP, 0, 24, 0, 0));
        summary.setText(n + " shown  |  the AI checks each rule hit and only alerts you about real threats");
    }
}
