package com.intruderguard.app;

import android.content.ClipData;
import android.content.ClipboardManager;
import android.content.Context;
import android.view.Gravity;
import android.view.View;
import android.view.inputmethod.EditorInfo;
import android.widget.Button;
import android.widget.EditText;
import android.widget.ImageView;
import android.widget.LinearLayout;
import android.widget.ProgressBar;
import android.widget.ScrollView;
import android.widget.TextView;

import java.util.List;

/**
 * First-run screen, no codes or keys: it looks for the server on your Wi-Fi by itself, offers a link you copied,
 * or takes a pasted link. The server is remembered, so this screen is only ever seen once.
 */
class ConnectScreen extends Screen {
    private LinearLayout found;
    private ProgressBar spin;
    private TextView status;
    private EditText input;
    private String lastClip = "";
    private boolean scanning;

    ConnectScreen(MainActivity a) { super(a); }

    @Override
    View build() {
        Context c = a;
        LinearLayout col = UI.vbox(c);
        col.setPadding(UI.dp(24), UI.dp(48), UI.dp(24), UI.dp(24));
        col.setBackgroundColor(UI.BG);

        ImageView logo = new ImageView(c);
        logo.setImageResource(R.drawable.ic_launcher);
        col.addView(logo, UI.lp(72, 72, 0, 0, 0, 14));
        col.addView(UI.tv(c, "Intruder Guard", 28, UI.TXT, true));
        col.addView(UI.tv(c, "AI that watches the cameras so people don't have to. Connect once and it keeps working.", 14, UI.MUTED, false), UI.lp(UI.MATCH, UI.WRAP, 0, 4, 0, 22));

        LinearLayout scan = UI.card(c);
        LinearLayout head = UI.hbox(c);
        head.addView(UI.tv(c, "Servers on this Wi-Fi", 15, UI.TXT, true), UI.weight(1, 0, 0, 0, 0));
        spin = new ProgressBar(c);
        head.addView(spin, UI.lp(22, 22));
        scan.addView(head);
        status = UI.tv(c, "Looking...", 12, UI.MUTED, false);
        scan.addView(status, UI.lp(UI.MATCH, UI.WRAP, 0, 4, 0, 6));
        found = UI.vbox(c);
        scan.addView(found);
        Button again = UI.ghost(c, "Scan again", v -> scan());
        scan.addView(again, UI.lp(UI.MATCH, 44, 0, 8, 0, 0));
        col.addView(scan, UI.lp(UI.MATCH, UI.WRAP, 0, 0, 0, 14));

        LinearLayout link = UI.card(c);
        link.addView(UI.tv(c, "Or paste a link", 15, UI.TXT, true));
        link.addView(UI.tv(c, "e.g. the https://...trycloudflare.com link shown by the cloud notebook, or 192.168.1.5:8000", 12, UI.MUTED, false), UI.lp(UI.MATCH, UI.WRAP, 0, 2, 0, 8));
        input = new EditText(c);
        input.setSingleLine(true);
        input.setHint("server address or link");
        input.setTextColor(UI.TXT);
        input.setHintTextColor(UI.MUTED);
        input.setBackground(UI.shape(UI.PANEL2, 10, UI.LINE));
        input.setPadding(UI.dp(12), UI.dp(10), UI.dp(12), UI.dp(10));
        input.setImeOptions(EditorInfo.IME_ACTION_GO);
        input.setOnEditorActionListener((v, id, e) -> {
            connectTo(Store.normalize(input.getText().toString()));
            return true;
        });
        link.addView(input, UI.lp(UI.MATCH, UI.WRAP, 0, 0, 0, 8));
        link.addView(UI.primary(c, "Connect", v -> connectTo(Store.normalize(input.getText().toString()))), UI.lp(UI.MATCH, 48));
        col.addView(link, UI.lp(UI.MATCH, UI.WRAP));

        ScrollView sv = new ScrollView(c);
        sv.setBackgroundColor(UI.BG);
        sv.setFillViewport(true);
        sv.addView(col);
        root = sv;
        return sv;
    }

    @Override
    void onShow() {
        if (!scanning && found != null && found.getChildCount() == 0) scan();
        clipboardOffer();
    }

    /** A link you just copied (e.g. from the notebook output) is offered with one tap. */
    private void clipboardOffer() {
        root.postDelayed(() -> {
            try {
                ClipboardManager cm = (ClipboardManager) a.getSystemService(Context.CLIPBOARD_SERVICE);
                ClipData d = cm.getPrimaryClip();
                if (d == null || d.getItemCount() == 0 || d.getItemAt(0).getText() == null) return;
                String raw = d.getItemAt(0).getText().toString();
                String url = raw.matches("(?is).*(https?://|intruderguard://)\\S+.*")
                        ? Store.normalize(raw.replaceAll("(?is).*?((https?://|intruderguard://)\\S+).*", "$1")) : "";
                if (url.isEmpty() || url.equals(lastClip)) return;
                lastClip = url;
                Net.async(() -> Net.isServer(url, 4000), (ok, err) -> {
                    if (Boolean.TRUE.equals(ok)) addFound(url, "Copied link");
                });
            } catch (Exception ignored) {
            }
        }, 400);
    }

    private void scan() {
        scanning = true;
        spin.setVisibility(View.VISIBLE);
        status.setText("Looking on your Wi-Fi...");
        Discovery.scan(list -> {
            scanning = false;
            spin.setVisibility(View.GONE);
            for (String u : list) addFound(u, "On this Wi-Fi");
            status.setText(found.getChildCount() == 0
                    ? "Nothing found. Start the server with: python demo.py --lan  (or paste a link below)."
                    : "Tap a server to connect.");
        });
    }

    private void addFound(String url, String tag) {
        for (int i = 0; i < found.getChildCount(); i++) if (url.equals(found.getChildAt(i).getTag())) return;
        LinearLayout row = UI.hbox(a);
        row.setTag(url);
        row.setBackground(UI.shape(UI.PANEL2, 12, UI.LINE));
        row.setPadding(UI.dp(12), UI.dp(12), UI.dp(12), UI.dp(12));
        LinearLayout t = UI.vbox(a);
        t.addView(UI.tv(a, url.replaceAll("^https?://", ""), 15, UI.TXT, true));
        t.addView(UI.tv(a, tag, 12, UI.MUTED, false));
        row.addView(t, UI.weight(1, 0, 0, 0, 0));
        row.addView(UI.chip(a, "Connect", UI.ACCENT));
        row.setOnClickListener(v -> connectTo(url));
        found.addView(row, UI.lp(UI.MATCH, UI.WRAP, 0, 4, 0, 4));
        status.setText("Tap a server to connect.");
    }

    void connectTo(String url) {
        if (url == null || url.isEmpty()) {
            status.setText("That does not look like an address.");
            return;
        }
        spin.setVisibility(View.VISIBLE);
        status.setText("Connecting to " + url.replaceAll("^https?://", "") + "...");
        Net.async(() -> {
            if (!Net.isServer(url, 8000)) throw new Exception("No Intruder Guard server answered there. Is it running (and shared with --lan)?");
            Store.setServer(url);
            Net.ensureKey(true);
            return true;
        }, (ok, err) -> {
            spin.setVisibility(View.GONE);
            if (err != null) status.setText(err);
            else a.showMain(0);
        });
    }
}
