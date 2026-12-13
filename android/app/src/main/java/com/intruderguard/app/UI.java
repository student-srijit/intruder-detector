package com.intruderguard.app;

import android.content.Context;
import android.graphics.Typeface;
import android.graphics.drawable.GradientDrawable;
import android.view.Gravity;
import android.view.View;
import android.widget.Button;
import android.widget.CompoundButton;
import android.widget.ImageView;
import android.widget.LinearLayout;
import android.widget.Switch;
import android.widget.TextView;

import org.json.JSONObject;

/** Tiny view toolkit + palette (same colours as the web console). */
final class UI {
    static final int BG = 0xFF0B0F14, PANEL = 0xFF131A22, PANEL2 = 0xFF18212B, LINE = 0xFF243140, TXT = 0xFFE6EDF3,
            MUTED = 0xFF8B98A5, ACCENT = 0xFF4CC2FF, RED = 0xFFFF6B6B, AMBER = 0xFFFFB84D, GREEN = 0xFF4CD38A;
    static Context app;
    static final int MATCH = -1, WRAP = -2;

    static int dp(float v) { return Math.round(v * app.getResources().getDisplayMetrics().density); }
    static int alpha(int color, int a) { return (color & 0x00FFFFFF) | (a << 24); }

    static GradientDrawable shape(int fill, float radiusDp, int stroke) {
        GradientDrawable g = new GradientDrawable();
        g.setColor(fill);
        g.setCornerRadius(dp(radiusDp));
        if (stroke != 0) g.setStroke(dp(1), stroke);
        return g;
    }

    static LinearLayout.LayoutParams lp(int w, int h, float l, float t, float r, float b) {
        LinearLayout.LayoutParams p = new LinearLayout.LayoutParams(w > 0 ? dp(w) : w, h > 0 ? dp(h) : h);
        p.setMargins(dp(l), dp(t), dp(r), dp(b));
        return p;
    }
    static LinearLayout.LayoutParams lp(int w, int h) { return lp(w, h, 0, 0, 0, 0); }
    static LinearLayout.LayoutParams weight(float w, float l, float t, float r, float b) {
        LinearLayout.LayoutParams p = lp(0, WRAP, l, t, r, b);
        p.weight = w;
        return p;
    }

    static TextView tv(Context c, String t, float sp, int color, boolean bold) {
        TextView v = new TextView(c);
        v.setText(t);
        v.setTextSize(sp);
        v.setTextColor(color);
        if (bold) v.setTypeface(Typeface.DEFAULT_BOLD);
        return v;
    }

    static LinearLayout vbox(Context c) {
        LinearLayout l = new LinearLayout(c);
        l.setOrientation(LinearLayout.VERTICAL);
        return l;
    }

    static LinearLayout hbox(Context c) {
        LinearLayout l = new LinearLayout(c);
        l.setOrientation(LinearLayout.HORIZONTAL);
        l.setGravity(Gravity.CENTER_VERTICAL);
        return l;
    }

    static LinearLayout card(Context c) {
        LinearLayout l = vbox(c);
        l.setBackground(shape(PANEL, 16, LINE));
        l.setPadding(dp(14), dp(14), dp(14), dp(14));
        return l;
    }

    static TextView chip(Context c, String t, int color) {
        TextView v = tv(c, t, 11, color, true);
        v.setBackground(shape(alpha(color, 36), 20, alpha(color, 90)));
        v.setPadding(dp(10), dp(4), dp(10), dp(4));
        v.setSingleLine(true);
        return v;
    }

    static Button primary(Context c, String t, View.OnClickListener l) {
        Button b = new Button(c);
        b.setText(t);
        b.setAllCaps(false);
        b.setTextColor(0xFF06121A);
        b.setTypeface(Typeface.DEFAULT_BOLD);
        b.setBackground(shape(ACCENT, 12, 0));
        b.setStateListAnimator(null);
        b.setOnClickListener(l);
        return b;
    }

    static Button ghost(Context c, String t, View.OnClickListener l) {
        Button b = new Button(c);
        b.setText(t);
        b.setAllCaps(false);
        b.setTextColor(TXT);
        b.setBackground(shape(PANEL2, 12, LINE));
        b.setStateListAnimator(null);
        b.setOnClickListener(l);
        return b;
    }

    static View space(Context c, int h) {
        View v = new View(c);
        v.setLayoutParams(lp(MATCH, h));
        return v;
    }

    static View divider(Context c) {
        View v = new View(c);
        v.setBackgroundColor(LINE);
        v.setLayoutParams(lp(MATCH, 1, 0, 8, 0, 8));
        return v;
    }

    static LinearLayout switchRow(Context c, String title, String sub, boolean on, CompoundButton.OnCheckedChangeListener l) {
        LinearLayout row = hbox(c);
        row.setPadding(0, dp(8), 0, dp(8));
        LinearLayout txt = vbox(c);
        txt.addView(tv(c, title, 15, TXT, false));
        if (sub != null) txt.addView(tv(c, sub, 12, MUTED, false));
        row.addView(txt, weight(1, 0, 0, 8, 0));
        Switch s = new Switch(c);
        s.setChecked(on);
        s.setOnCheckedChangeListener(l);
        row.addView(s);
        return row;
    }

    static ImageView icon(Context c, int res, int tint, int sizeDp) {
        ImageView v = new ImageView(c);
        v.setImageResource(res);
        v.setColorFilter(tint);
        v.setLayoutParams(lp(sizeDp, sizeDp));
        return v;
    }

    // ---------- event helpers ----------
    static String typeLabel(String t) {
        switch (t == null ? "" : t) {
            case "restricted_zone": return "Restricted-zone entry";
            case "loitering": return "Loitering";
            case "after_hours": return "After-hours presence";
            case "possible_fall": return "Possible fall";
            case "unknown_person": return "Unknown person";
            case "unusual_location": return "Unusual location";
            case "unusual_time": return "Unusual time of day";
            case "unusual_speed": return "Running / fast movement";
            default: return t == null ? "Event" : t.replace('_', ' ');
        }
    }

    static int sevColor(JSONObject ev) {
        String lvl = ev.optString("ai_threat", "");
        if (lvl.isEmpty() || "null".equals(lvl)) lvl = ev.optString("severity", "");
        switch (lvl) {
            case "high": return RED;
            case "medium": return AMBER;
            default: return GREEN;
        }
    }

    static String sevText(JSONObject ev) {
        String lvl = ev.optString("ai_threat", "");
        if (lvl.isEmpty() || "null".equals(lvl)) lvl = ev.optString("severity", "low");
        return lvl.toUpperCase();
    }

    /** "2026-12-13T19:02:59" -> "19:02:59" */
    static String when(String ts) {
        if (ts == null) return "";
        int i = ts.indexOf('T');
        return i >= 0 ? ts.substring(i + 1, Math.min(ts.length(), i + 9)) : ts;
    }
    static String day(String ts) { return ts == null || ts.length() < 10 ? "" : ts.substring(5, 10); }
}
