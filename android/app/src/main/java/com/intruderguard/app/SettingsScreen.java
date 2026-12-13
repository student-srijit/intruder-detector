package com.intruderguard.app;

import android.content.Context;
import android.content.Intent;
import android.view.View;
import android.widget.EditText;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.TextView;
import android.widget.Toast;

import org.json.JSONObject;

class SettingsScreen extends Screen {
    private TextView serverTv, serverState;

    SettingsScreen(MainActivity a) { super(a); }

    private LinearLayout section(Context c, LinearLayout col, String title) {
        col.addView(UI.tv(c, title, 13, UI.ACCENT, true), UI.lp(UI.MATCH, UI.WRAP, 4, 6, 0, 6));
        LinearLayout card = UI.card(c);
        col.addView(card, UI.lp(UI.MATCH, UI.WRAP, 0, 0, 0, 12));
        return card;
    }

    @Override
    View build() {
        Context c = a;
        LinearLayout col = UI.vbox(c);
        col.setPadding(UI.dp(16), UI.dp(4), UI.dp(16), UI.dp(24));

        LinearLayout srv = section(c, col, "SERVER");
        serverTv = UI.tv(c, Store.server().replaceAll("^https?://", ""), 16, UI.TXT, true);
        srv.addView(serverTv);
        serverState = UI.tv(c, "", 12, UI.MUTED, false);
        srv.addView(serverState, UI.lp(UI.MATCH, UI.WRAP, 0, 2, 0, 10));
        LinearLayout btns = UI.hbox(c);
        btns.addView(UI.ghost(c, "Test connection", v -> test()), UI.weight(1, 0, 0, 6, 0));
        btns.addView(UI.ghost(c, "Change server", v -> a.showConnect()), UI.weight(1, 6, 0, 0, 0));
        srv.addView(btns, UI.lp(UI.MATCH, 46));
        srv.addView(UI.ghost(c, "Open full web console", v -> a.startActivity(new Intent(a, ConsoleActivity.class))), UI.lp(UI.MATCH, 46, 0, 8, 0, 0));

        LinearLayout nt = section(c, col, "ALERTS");
        nt.addView(UI.switchRow(c, "Alert notifications", "A push notification with the snapshot when the AI confirms a threat", Store.notifyOn(), (b, on) -> Store.setNotifyOn(on)));
        nt.addView(UI.divider(c));
        nt.addView(UI.switchRow(c, "High severity only", "Skip medium and low alerts", Store.highOnly(), (b, on) -> Store.setHighOnly(on)));
        nt.addView(UI.divider(c));
        nt.addView(UI.switchRow(c, "Keep watching in the background", "Alerts keep arriving after you close the app (shows a small status notification)", Store.background(), (b, on) -> {
            Store.setBackground(on);
            if (on) WatchService.start(a);
            else WatchService.stop(a);
        }));

        LinearLayout adv = section(c, col, "ADVANCED");
        adv.addView(UI.tv(c, "Pairing key", 13, UI.MUTED, false));
        adv.addView(UI.tv(c, "Fetched automatically from the server. Only enter one if the host started it with --strict-pair.", 12, UI.MUTED, false), UI.lp(UI.MATCH, UI.WRAP, 0, 0, 0, 6));
        EditText key = new EditText(c);
        key.setText(Store.key());
        key.setHint("automatic");
        key.setSingleLine(true);
        key.setTextColor(UI.TXT);
        key.setHintTextColor(UI.MUTED);
        key.setBackground(UI.shape(UI.PANEL2, 10, UI.LINE));
        key.setPadding(UI.dp(12), UI.dp(10), UI.dp(12), UI.dp(10));
        key.setOnFocusChangeListener((v, f) -> {
            if (!f && !key.getText().toString().trim().isEmpty()) Store.setKey(key.getText().toString().trim());
        });
        adv.addView(key);

        LinearLayout about = section(c, col, "ABOUT");
        about.addView(UI.tv(c, "Intruder Guard 2.0", 15, UI.TXT, true));
        about.addView(UI.tv(c, "YOLO person detection and tracking, zone / loiter / after-hours rules, and an AI check that filters false alarms before you are bothered. This app watches the cameras, delivers alerts, and can turn the phone itself into a camera.", 12.5f, UI.MUTED, false), UI.lp(UI.MATCH, UI.WRAP, 0, 4, 0, 0));

        ScrollView sv = new ScrollView(c);
        sv.addView(col);
        return sv;
    }

    @Override
    void onShow() {
        if (serverTv != null) serverTv.setText(Store.server().replaceAll("^https?://", ""));
        paint();
    }

    @Override
    void onState(JSONObject s) { paint(); }

    private void paint() {
        if (serverState == null) return;
        serverState.setText(Hub.connected ? "Connected  |  " + Hub.summary() : "Not reachable right now: retrying automatically");
        serverState.setTextColor(Hub.connected ? UI.GREEN : UI.AMBER);
    }

    private void test() {
        serverState.setText("Testing...");
        Net.async(() -> Net.isServer(Store.server(), 6000), (ok, err) -> {
            Toast.makeText(a, Boolean.TRUE.equals(ok) ? "Server reachable" : "Cannot reach the server", Toast.LENGTH_SHORT).show();
            paint();
        });
    }
}
