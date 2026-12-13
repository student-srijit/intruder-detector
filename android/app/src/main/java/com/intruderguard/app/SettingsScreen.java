package com.intruderguard.app;

import android.content.Context;
import android.content.Intent;
import android.view.View;
import android.widget.EditText;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.TextView;
import android.widget.Toast;

import android.app.AlertDialog;
import android.text.InputType;

import org.json.JSONArray;
import org.json.JSONObject;

class SettingsScreen extends Screen {
    private TextView serverTv, serverState;
    private LinearLayout teamBox;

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

        if (!Store.token().isEmpty()) {
            LinearLayout acc = section(c, col, "ACCOUNT");
            LinearLayout who = UI.hbox(c);
            LinearLayout wt = UI.vbox(c);
            wt.addView(UI.tv(c, Store.userName(), 17, UI.TXT, true));
            wt.addView(UI.tv(c, Store.userEmail(), 12.5f, UI.MUTED, false));
            who.addView(wt, UI.weight(1, 0, 0, 0, 0));
            who.addView(UI.chip(c, Store.userRole().toUpperCase(), UI.ACCENT));
            acc.addView(who);
            LinearLayout ab = UI.hbox(c);
            ab.addView(UI.ghost(c, "Change password", v -> changePassword()), UI.weight(1, 0, 0, 6, 0));
            ab.addView(UI.ghost(c, "Sign out", v -> signOut()), UI.weight(1, 6, 0, 0, 0));
            acc.addView(ab, UI.lp(UI.MATCH, 46, 0, 12, 0, 0));
        }

        LinearLayout srv = section(c, col, "SERVICE");
        serverState = UI.tv(c, "", 14, UI.MUTED, false);
        srv.addView(serverState, UI.lp(UI.MATCH, UI.WRAP, 0, 0, 0, 10));
        LinearLayout btns = UI.hbox(c);
        btns.addView(UI.ghost(c, "Test connection", v -> test()), UI.weight(1, 0, 0, 6, 0));
        btns.addView(UI.ghost(c, "Open web console", v -> a.startActivity(new Intent(a, ConsoleActivity.class))), UI.weight(1, 6, 0, 0, 0));
        srv.addView(btns, UI.lp(UI.MATCH, 46));

        if ("owner".equals(Store.userRole())) {
            teamBox = section(c, col, "TEAM");
            loadTeam();
        }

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
        serverTv = UI.tv(c, "Service address: " + Store.server().replaceAll("^https?://", ""), 12, UI.MUTED, false);
        adv.addView(serverTv, UI.lp(UI.MATCH, UI.WRAP, 0, 0, 0, 6));
        adv.addView(UI.ghost(c, "Use a different server", v -> a.showConnect()), UI.lp(UI.MATCH, 44, 0, 0, 0, 12));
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
        if (teamBox != null) loadTeam();
        if (serverTv != null) serverTv.setText("Service address: " + Store.server().replaceAll("^https?://", ""));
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

    private void signOut() {
        Net.async(() -> Net.post("/api/auth/logout", new JSONObject()), (r, e) -> { });
        WatchService.stop(a);
        CameraService.stop(a);
        Hub.state = null;
        Store.signOut();
        a.showAuth();
    }

    private void changePassword() {
        LinearLayout box = UI.vbox(a);
        box.setPadding(UI.dp(20), UI.dp(8), UI.dp(20), 0);
        EditText old = new EditText(a), nw = new EditText(a);
        old.setHint("Current password");
        nw.setHint("New password (8+ characters)");
        old.setInputType(InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_PASSWORD);
        nw.setInputType(InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_PASSWORD);
        box.addView(old);
        box.addView(nw);
        new AlertDialog.Builder(a).setTitle("Change password").setView(box)
                .setPositiveButton("Save", (d, w) -> Net.async(() -> {
                    JSONObject b = new JSONObject();
                    b.put("old", old.getText().toString());
                    b.put("new", nw.getText().toString());
                    return Net.post("/api/auth/password", b);
                }, (r, e) -> Toast.makeText(a, e == null ? "Password changed" : e, Toast.LENGTH_LONG).show()))
                .setNegativeButton("Cancel", null).show();
    }

    private void loadTeam() {
        teamBox.removeAllViews();
        teamBox.addView(UI.tv(a, "Loading...", 13, UI.MUTED, false));
        Net.async(() -> Net.json("/api/users"), (j, e) -> {
            teamBox.removeAllViews();
            if (e != null || j == null) {
                teamBox.addView(UI.tv(a, e == null ? "Could not load" : e, 13, UI.AMBER, false));
                return;
            }
            JSONArray us = j.optJSONArray("users");
            for (int i = 0; us != null && i < us.length(); i++) {
                JSONObject u = us.optJSONObject(i);
                if (i > 0) teamBox.addView(UI.divider(a));
                LinearLayout row = UI.hbox(a);
                row.setPadding(0, UI.dp(4), 0, UI.dp(4));
                LinearLayout t = UI.vbox(a);
                t.addView(UI.tv(a, u.optString("name"), 15, UI.TXT, false));
                t.addView(UI.tv(a, u.optString("email"), 12, UI.MUTED, false));
                row.addView(t, UI.weight(1, 0, 0, 0, 0));
                String role = u.optString("role");
                boolean pending = "pending".equals(u.optString("status"));
                row.addView(pending ? UI.chip(a, "WAITING", UI.AMBER)
                        : UI.chip(a, role.toUpperCase(), "owner".equals(role) ? UI.ACCENT : "admin".equals(role) ? UI.GREEN : UI.MUTED));
                if (!"owner".equals(role)) row.setOnClickListener(v -> manageUser(u));
                teamBox.addView(row);
            }
            teamBox.addView(UI.tv(a, "People sign up in the app with their work email. Tap someone to change their role.", 11.5f, UI.MUTED, false), UI.lp(UI.MATCH, UI.WRAP, 0, 8, 0, 0));
        });
    }

    private void manageUser(JSONObject u) {
        boolean pending = "pending".equals(u.optString("status"));
        String[] items = pending ? new String[]{"Approve (as viewer)", "Reject request"}
                : new String[]{"Make admin (can edit cameras and zones)", "Make viewer (watch only)", "Remove from team"};
        new AlertDialog.Builder(a).setTitle(u.optString("name") + (pending ? " wants to join" : "")).setItems(items, (d, which) -> Net.async(() -> {
            JSONObject b = new JSONObject();
            b.put("id", u.optInt("id"));
            if (pending) return Net.post(which == 0 ? "/api/users/approve" : "/api/users/remove", b);
            if (which == 2) return Net.post("/api/users/remove", b);
            b.put("role", which == 0 ? "admin" : "viewer");
            return Net.post("/api/users/role", b);
        }, (r, e) -> {
            if (e != null) Toast.makeText(a, e, Toast.LENGTH_LONG).show();
            loadTeam();
        })).show();
    }
}
