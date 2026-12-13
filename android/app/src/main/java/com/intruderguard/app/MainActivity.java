package com.intruderguard.app;

import android.Manifest;
import android.app.Activity;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.graphics.Color;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.view.Gravity;
import android.view.View;
import android.view.WindowManager;
import android.widget.FrameLayout;
import android.widget.ImageView;
import android.widget.LinearLayout;
import android.widget.TextView;
import android.widget.Toast;

import org.json.JSONObject;

/** Single-activity shell: first-run connect screen, then Home / Alerts / Cameras / This phone / Settings. */
public class MainActivity extends Activity implements Hub.Listener {
    static final int REQ_CAM = 7, REQ_NOTIF = 8;
    private static final int[] ICONS = {R.drawable.ic_home, R.drawable.ic_bell, R.drawable.ic_video, R.drawable.ic_phone, R.drawable.ic_tune};
    private static final String[] LABELS = {"Home", "Alerts", "Cameras", "This phone", "Settings"};

    private Screen[] screens;
    private ImageView[] navIcons;
    private TextView[] navLabels;
    private FrameLayout content;
    private TextView connChip;
    private ConnectScreen connect;
    private AuthScreen auth;
    private int cur = -1;
    private boolean inMain;

    @Override
    protected void onCreate(Bundle b) {
        super.onCreate(b);
        getWindow().setStatusBarColor(UI.BG);
        getWindow().setNavigationBarColor(UI.PANEL);
        if (!openLink(getIntent())) {
            if (Store.ready()) showMain(getIntent().getIntExtra("tab", 0));
            else showAuth();
        }
    }

    @Override
    protected void onNewIntent(Intent i) {
        super.onNewIntent(i);
        setIntent(i);
        if (!openLink(i) && inMain) select(i.getIntExtra("tab", cur < 0 ? 0 : cur));
    }

    /** intruderguard://connect?url=... (from the console page or a chat message) connects with no typing. */
    private boolean openLink(Intent i) {
        Uri d = i == null ? null : i.getData();
        if (d == null) return false;
        String url = Store.normalize(d.toString());
        if (url.isEmpty()) return false;
        showConnect();
        connect.connectTo(url);
        return true;
    }

    // ------------------------------------------------------------------ sign in
    void showAuth() {
        pauseMain();
        inMain = false;
        connect = null;
        auth = new AuthScreen(this);
        setContentView(auth.build());
        auth.onShow();
    }

    // ------------------------------------------------------------------ manual connection (IT admins only)
    void showConnect() {
        pauseMain();
        inMain = false;
        auth = null;
        connect = new ConnectScreen(this);
        setContentView(connect.build());
        connect.onShow();
    }

    // ------------------------------------------------------------------ main
    void showMain(int tab) {
        inMain = true;
        screens = new Screen[]{new HomeScreen(this), new AlertsScreen(this), new CamerasScreen(this), new PhoneScreen(this), new SettingsScreen(this)};
        LinearLayout main = UI.vbox(this);
        main.setBackgroundColor(UI.BG);

        LinearLayout bar = UI.hbox(this);
        bar.setPadding(UI.dp(16), UI.dp(10), UI.dp(16), UI.dp(10));
        ImageView logo = new ImageView(this);
        logo.setImageResource(R.drawable.ic_launcher);
        bar.addView(logo, UI.lp(30, 30, 0, 0, 10, 0));
        TextView title = UI.tv(this, "Intruder Guard", 18, UI.TXT, true);
        bar.addView(title, UI.weight(1, 0, 0, 0, 0));
        connChip = UI.chip(this, "Connecting", UI.AMBER);
        bar.addView(connChip);
        main.addView(bar, UI.lp(UI.MATCH, UI.WRAP));

        content = new FrameLayout(this);
        main.addView(content, new LinearLayout.LayoutParams(UI.MATCH, 0, 1));

        View line = new View(this);
        line.setBackgroundColor(UI.LINE);
        main.addView(line, UI.lp(UI.MATCH, 1));
        LinearLayout nav = UI.hbox(this);
        nav.setBackgroundColor(UI.PANEL);
        navIcons = new ImageView[5];
        navLabels = new TextView[5];
        for (int i = 0; i < 5; i++) {
            final int idx = i;
            LinearLayout item = UI.vbox(this);
            item.setGravity(Gravity.CENTER);
            item.setPadding(0, UI.dp(8), 0, UI.dp(8));
            navIcons[i] = UI.icon(this, ICONS[i], UI.MUTED, 24);
            navLabels[i] = UI.tv(this, LABELS[i], 10.5f, UI.MUTED, false);
            navLabels[i].setGravity(Gravity.CENTER);
            item.addView(navIcons[i]);
            item.addView(navLabels[i]);
            item.setOnClickListener(v -> select(idx));
            nav.addView(item, UI.weight(1, 0, 0, 0, 0));
        }
        main.addView(nav, UI.lp(UI.MATCH, UI.WRAP));
        setContentView(main);

        cur = -1;
        select(tab);
        resumeMain();
        if (Build.VERSION.SDK_INT >= 33 && checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS) != PackageManager.PERMISSION_GRANTED)
            requestPermissions(new String[]{Manifest.permission.POST_NOTIFICATIONS}, REQ_NOTIF);
        if (Store.background()) WatchService.start(this);
        if (Store.autoStream() && !CameraService.running && checkSelfPermission(Manifest.permission.CAMERA) == PackageManager.PERMISSION_GRANTED)
            CameraService.start(this);
    }

    void select(int i) {
        if (!inMain || i < 0 || i >= screens.length) return;
        if (cur >= 0) screens[cur].onHide();
        cur = i;
        if (screens[i].root == null) screens[i].root = screens[i].build();
        content.removeAllViews();
        content.addView(screens[i].root, new FrameLayout.LayoutParams(UI.MATCH, UI.MATCH));
        for (int k = 0; k < 5; k++) {
            navIcons[k].setColorFilter(k == i ? UI.ACCENT : UI.MUTED);
            navLabels[k].setTextColor(k == i ? UI.ACCENT : UI.MUTED);
        }
        screens[i].onShow();
        if (Hub.state != null) screens[i].onState(Hub.state);
    }

    private void resumeMain() {
        if (!inMain) return;
        Hub.authLost = this::showAuth;
        Hub.retain();
        Hub.LISTENERS.add(this);
        onConnection(Hub.connected);
        if (cur >= 0) {
            screens[cur].onShow();
            if (Hub.state != null) screens[cur].onState(Hub.state);
        }
    }

    private void pauseMain() {
        if (!inMain) return;
        Hub.LISTENERS.remove(this);
        Hub.release();
        if (cur >= 0) screens[cur].onHide();
    }

    @Override
    protected void onResume() {
        super.onResume();
        if (inMain && !Store.ready()) showAuth();
        else if (inMain && screens != null) resumeMain();
        else if (connect != null) connect.onShow();
        else if (auth != null) auth.onShow();
    }

    @Override
    protected void onPause() {
        if (inMain) pauseMain();
        super.onPause();
    }

    @Override
    public void onState(JSONObject s) {
        if (cur >= 0) screens[cur].onState(s);
    }

    @Override
    public void onConnection(boolean ok) {
        if (connChip == null) return;
        connChip.setText(ok ? "Live" : "Reconnecting");
        int c = ok ? UI.GREEN : UI.AMBER;
        connChip.setTextColor(c);
        connChip.setBackground(UI.shape(UI.alpha(c, 36), 20, UI.alpha(c, 90)));
    }

    @Override
    public void onRequestPermissionsResult(int code, String[] perms, int[] res) {
        boolean ok = res.length > 0 && res[0] == PackageManager.PERMISSION_GRANTED;
        if (code == REQ_CAM && screens != null) ((PhoneScreen) screens[3]).onCameraPermission(ok);
        if (code == REQ_NOTIF && !ok) Toast.makeText(this, "Alerts will only show inside the app", Toast.LENGTH_LONG).show();
    }

    @Override
    public void onBackPressed() {
        if (inMain && cur != 0) select(0);
        else if (!inMain && Store.ready()) showMain(0);
        else super.onBackPressed();
    }
}
