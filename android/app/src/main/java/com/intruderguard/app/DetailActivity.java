package com.intruderguard.app;

import android.app.Activity;
import android.app.DownloadManager;
import android.net.Uri;
import android.os.Environment;
import android.os.Bundle;
import android.view.View;
import android.widget.ImageView;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.TextView;
import android.widget.Toast;

import org.json.JSONObject;

/** One alert: big snapshot, what the rules saw, what the AI concluded, and Real / False alarm feedback. */
public class DetailActivity extends Activity {
    private JSONObject ev;
    private LinearLayout buttons;

    @Override
    protected void onCreate(Bundle b) {
        super.onCreate(b);
        getWindow().setStatusBarColor(UI.BG);
        getWindow().setNavigationBarColor(UI.BG);
        try {
            ev = new JSONObject(getIntent().getStringExtra("ev"));
        } catch (Exception e) {
            finish();
            return;
        }
        LinearLayout col = UI.vbox(this);
        col.setBackgroundColor(UI.BG);
        LinearLayout bar = UI.hbox(this);
        bar.setPadding(UI.dp(8), UI.dp(8), UI.dp(16), UI.dp(8));
        ImageView back = UI.icon(this, R.drawable.ic_back, UI.TXT, 28);
        back.setPadding(UI.dp(8), UI.dp(8), UI.dp(8), UI.dp(8));
        back.setOnClickListener(v -> finish());
        bar.addView(back, UI.lp(44, 44));
        bar.addView(UI.tv(this, UI.typeLabel(ev.optString("type")), 18, UI.TXT, true), UI.weight(1, 4, 0, 0, 0));
        bar.addView(UI.chip(this, UI.sevText(ev), UI.sevColor(ev)));
        col.addView(bar);

        LinearLayout body = UI.vbox(this);
        body.setPadding(UI.dp(16), 0, UI.dp(16), UI.dp(24));
        ImageView img = new ImageView(this);
        img.setAdjustViewBounds(true);
        img.setScaleType(ImageView.ScaleType.FIT_CENTER);
        img.setBackground(UI.shape(0xFF05080B, 14, UI.LINE));
        String snap = ev.optString("snapshot", "");
        if (!snap.isEmpty() && !"null".equals(snap)) {
            Net.loadInto(img, snap);
            body.addView(img, UI.lp(UI.MATCH, UI.WRAP, 0, 0, 0, 12));
        }

        LinearLayout info = UI.card(this);
        row(info, "Camera", ev.optString("camera", "-"));
        String zone = ev.optString("zone", "");
        if (!zone.isEmpty() && !"null".equals(zone)) row(info, "Zone", zone);
        row(info, "Time", UI.day(ev.optString("ts")) + "  " + UI.when(ev.optString("ts")));
        row(info, "Rule saw", ev.optString("details", "-"));
        row(info, "Alert", ev.optBoolean("alerted") ? "Sent to you" : "Filtered out by AI (no alert)");
        body.addView(info, UI.lp(UI.MATCH, UI.WRAP, 0, 0, 0, 12));

        String ai = ev.optString("ai_description", "");
        if (!ai.isEmpty() && !"null".equals(ai)) {
            LinearLayout aiCard = UI.card(this);
            aiCard.addView(UI.tv(this, "AI assessment", 13, UI.ACCENT, true));
            aiCard.addView(UI.tv(this, ai, 15, UI.TXT, false), UI.lp(UI.MATCH, UI.WRAP, 0, 4, 0, 0));
            body.addView(aiCard, UI.lp(UI.MATCH, UI.WRAP, 0, 0, 0, 12));
        }

        String clip = ev.optString("clip", ""), report = ev.optString("report", "");
        boolean hasClip = !clip.isEmpty() && !"null".equals(clip), hasReport = !report.isEmpty() && !"null".equals(report);
        if (hasClip || hasReport) {
            LinearLayout ev2 = UI.hbox(this);
            if (hasClip) ev2.addView(UI.ghost(this, "Watch the clip", v -> VideoActivity.open(this, clip)), UI.weight(1, 0, 0, hasReport ? 6 : 0, 0));
            if (hasReport) ev2.addView(UI.ghost(this, "Incident report (PDF)", v -> downloadReport(report)), UI.weight(1, hasClip ? 6 : 0, 0, 0, 0));
            body.addView(ev2, UI.lp(UI.MATCH, 50, 0, 0, 0, 12));
        }

        body.addView(UI.tv(this, "Was this right?", 14, UI.MUTED, false), UI.lp(UI.MATCH, UI.WRAP, 0, 4, 0, 6));
        buttons = UI.hbox(this);
        buttons.addView(UI.ghost(this, "Real threat", v -> review("real")), UI.weight(1, 0, 0, 6, 0));
        buttons.addView(UI.ghost(this, "False alarm", v -> review("false_alarm")), UI.weight(1, 6, 0, 0, 0));
        body.addView(buttons, UI.lp(UI.MATCH, 50));
        ScrollView sv = new ScrollView(this);
        sv.addView(body);
        col.addView(sv, new LinearLayout.LayoutParams(UI.MATCH, 0, 1));
        setContentView(col);
    }

    /** The PDF report is downloaded by Android's download manager; tapping the "download complete" notification opens it. */
    private void downloadReport(String path) {
        try {
            String file = "incident_" + ev.optLong("id") + ".pdf";
            DownloadManager.Request r = new DownloadManager.Request(Uri.parse(Net.url(path)))
                    .setTitle("Incident report #" + ev.optLong("id")).setMimeType("application/pdf")
                    .setNotificationVisibility(DownloadManager.Request.VISIBILITY_VISIBLE_NOTIFY_COMPLETED);
            if (android.os.Build.VERSION.SDK_INT >= 29) r.setDestinationInExternalPublicDir(Environment.DIRECTORY_DOWNLOADS, "IntruderGuard/" + file);
            else r.setDestinationInExternalFilesDir(this, Environment.DIRECTORY_DOWNLOADS, file);
            ((DownloadManager) getSystemService(DOWNLOAD_SERVICE)).enqueue(r);
            Toast.makeText(this, "Downloading the report... tap the notification to open it.", Toast.LENGTH_LONG).show();
        } catch (Exception e) {
            Toast.makeText(this, "Could not download the report: " + e.getMessage(), Toast.LENGTH_LONG).show();
        }
    }

    private void row(LinearLayout parent, String k, String v) {
        LinearLayout r = UI.hbox(this);
        r.setPadding(0, UI.dp(5), 0, UI.dp(5));
        TextView kt = UI.tv(this, k, 13, UI.MUTED, false);
        r.addView(kt, UI.lp(86, UI.WRAP));
        r.addView(UI.tv(this, v, 14, UI.TXT, false), UI.weight(1, 0, 0, 0, 0));
        parent.addView(r);
    }

    private void review(String r) {
        Net.async(() -> Net.post("/api/review", new JSONObject().put("id", ev.optLong("id")).put("review", r)), (ok, err) -> {
            if (err != null) Toast.makeText(this, err.startsWith("read-only") ? "Feedback can only be given on the host console." : err, Toast.LENGTH_LONG).show();
            else {
                Toast.makeText(this, "Thanks, saved.", Toast.LENGTH_SHORT).show();
                Hub.pollNow();
                finish();
            }
        });
    }
}
