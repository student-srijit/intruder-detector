package com.intruderguard.app;

import android.app.Activity;
import android.app.AlertDialog;
import android.widget.EditText;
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
    private JSONArray zones = new JSONArray();
    private String recMode = "events";
    private boolean canRecord = true;
    private JSONObject normal = new JSONObject();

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

        LinearLayout bottom = UI.vbox(this);
        bottom.setPadding(UI.dp(16), UI.dp(12), UI.dp(16), UI.dp(16));
        bottom.setBackgroundColor(0x99000000);
        LinearLayout r1 = UI.hbox(this), r2 = UI.hbox(this);
        r1.addView(UI.ghost(this, "Night mode", v -> toggleNight()), UI.weight(1, 0, 0, 4, 0));
        r1.addView(UI.ghost(this, "Footage", v -> footageDialog()), UI.weight(1, 4, 0, 4, 0));
        r1.addView(UI.ghost(this, "AI zones", v -> aiZoneDialog()), UI.weight(1, 4, 0, 0, 0));
        r2.addView(UI.ghost(this, "Draw (console)", v -> startActivity(new Intent(this, ConsoleActivity.class))), UI.weight(1, 0, 0, 4, 0));
        r2.addView(UI.ghost(this, "Clear zones", v -> clearZones()), UI.weight(1, 4, 0, 4, 0));
        r2.addView(UI.ghost(this, "Learn normal", v -> normalDialog()), UI.weight(1, 4, 0, 0, 0));
        bottom.addView(r1, UI.lp(UI.MATCH, 48));
        bottom.addView(r2, UI.lp(UI.MATCH, 48, 0, 8, 0, 0));
        f.addView(bottom, new FrameLayout.LayoutParams(UI.MATCH, UI.WRAP, Gravity.BOTTOM));
        setContentView(f);
    }

    private void toggleNight() {
        Net.async(() -> Net.post("/api/night", new JSONObject().put("camera", name).put("on", !night)), (ok, err) -> {
            if (err != null) Toast.makeText(this, err.startsWith("read-only") ? "Only the host console can change this." : err, Toast.LENGTH_LONG).show();
            else Toast.makeText(this, !night ? "Night mode on: any person is an alert" : "Night mode off", Toast.LENGTH_SHORT).show();
        });
    }

    private void toast(String m) { Toast.makeText(this, m, Toast.LENGTH_LONG).show(); }

    private String fail(String err) { return err.startsWith("read-only") || err.contains("403") ? "Only the owner or an admin can change this." : err; }

    /** Tell the AI which area to protect; it draws the boundary on the live picture; you keep it or undo it. */
    private void aiZoneDialog() {
        LinearLayout box = UI.vbox(this);
        box.setPadding(UI.dp(20), UI.dp(8), UI.dp(20), 0);
        EditText in = new EditText(this);
        in.setHint("e.g. the door on the left, around the safe");
        in.setSingleLine(true);
        box.addView(in);
        box.addView(UI.tv(this, "Leave it empty and press \"Find areas\" and the AI looks for doors, safes, counters and server racks by itself.", 12, 0xFF666666, false), UI.lp(UI.MATCH, UI.WRAP, 0, 8, 0, 0));
        new AlertDialog.Builder(this).setTitle("Tell the AI the restricted area").setView(box)
                .setPositiveButton("Outline it", (d, w) -> runAiZone(in.getText().toString().trim()))
                .setNeutralButton("Find areas", (d, w) -> runAiZone(""))
                .setNegativeButton("Cancel", null).show();
    }

    private void runAiZone(String desc) {
        info.setText("The AI is outlining the area...");
        final JSONArray before = zones;
        Net.async(() -> Net.post("/api/zones/ai", new JSONObject().put("camera", name).put("description", desc).put("kind", "restricted"), 70000), (res, err) -> {
            if (err != null) { toast(fail(err)); return; }
            JSONArray found = res.optJSONArray("zones");
            if (found == null || found.length() == 0) { toast("The AI could not find that area. Describe it differently, or draw it on the console."); return; }
            try {
                JSONArray merged = new JSONArray();
                java.util.HashSet<String> have = new java.util.HashSet<>();
                for (int i = 0; i < before.length(); i++) { merged.put(before.getJSONObject(i)); have.add(before.getJSONObject(i).optString("name")); }
                StringBuilder names = new StringBuilder();
                for (int i = 0; i < found.length(); i++) {
                    JSONObject z = found.getJSONObject(i);
                    String n = z.optString("name"); int k = 2;
                    while (have.contains(n)) n = z.optString("name") + "_" + k++;
                    have.add(n);
                    merged.put(new JSONObject().put("name", n).put("kind", z.optString("kind", "restricted")).put("polygon", z.getJSONArray("polygon")));
                    names.append("\u2022 ").append(n.replace('_', ' ')).append(z.optString("reason").isEmpty() ? "" : " - " + z.optString("reason")).append("\n");
                }
                final String summary = names.toString().trim();
                Net.async(() -> Net.post("/api/zones", new JSONObject().put("camera", name).put("zones", merged)), (ok, e2) -> {
                    if (e2 != null) { toast(fail(e2)); return; }
                    new AlertDialog.Builder(this).setTitle("Zone drawn by the AI").setMessage(summary + "\n\nLook at the red outline on the picture. Is it right?")
                            .setPositiveButton("Keep", null)
                            .setNegativeButton("Undo", (d, w) -> Net.async(() -> Net.post("/api/zones", new JSONObject().put("camera", name).put("zones", before)), (o, e3) -> { }))
                            .setCancelable(false).show();
                });
            } catch (Exception e) { toast("Unexpected answer from the AI."); }
        });
    }

    private void clearZones() {
        new AlertDialog.Builder(this).setTitle("Remove all zones of this camera?").setMessage("Nothing will count as restricted until you mark an area again.")
                .setPositiveButton("Remove", (d, w) -> Net.async(() -> Net.post("/api/zones", new JSONObject().put("camera", name).put("zones", new JSONArray())), (ok, err) -> {
                    if (err != null) toast(fail(err)); else Toast.makeText(this, "Zones removed", Toast.LENGTH_SHORT).show();
                })).setNegativeButton("Cancel", null).show();
    }

    private String normalText() {
        String st = normal.optString("state", "off");
        if ("armed".equals(st)) return "Armed: it knows what is normal here and flags unusual locations, running" + (normal.optBoolean("time_model") ? " and unusual times." : " (unusual times need 24 h of learning).");
        if ("learning".equals(st)) return normal.optBoolean("waiting_for_people") ? "Learning: time is up, but it has seen too few people yet." : "Learning " + Math.round(normal.optDouble("progress") * 100) + "%. Let people move around as usual; nothing unusual is flagged until it is armed.";
        return "Not learning. Teach it what is normal and it flags everything that is not, with no zones.";
    }

    /** The camera learns its own normal (where, when, how fast people move) and then flags what does not fit. */
    private void normalDialog() {
        final String[] labels = {"Learn for 5 minutes (demo)", "Learn for 1 hour", "Learn for 24 hours (recommended)", "Learn for 1 week", "Arm now with what it has seen", "Forget everything"};
        final double[] mins = {5, 60, 1440, 10080, 0, 0};
        final String[] acts = {"learn", "learn", "learn", "learn", "stop", "reset"};
        new AlertDialog.Builder(this).setTitle("Learn normal").setMessage(normalText()).setItems(labels, (d, w) ->
                Net.async(() -> Net.post("/api/baseline", new JSONObject().put("camera", name).put("action", acts[w]).put("minutes", mins[w])), (ok, err) -> {
                    if (err != null) toast(fail(err)); else Toast.makeText(this, labels[w], Toast.LENGTH_SHORT).show();
                })).setNegativeButton("Close", null).show();
    }

    private void footageDialog() {
        if (!canRecord) { toast("Recording needs ffmpeg on the server (it is not installed there)."); return; }
        final String[] modes = {"events", "continuous", "off"};
        String[] labels = {"Incidents only (a clip before and after every alert)", "Record all the time (kept for a few days)", "Off"};
        int cur = 0;
        for (int i = 0; i < modes.length; i++) if (modes[i].equals(recMode)) cur = i;
        new AlertDialog.Builder(this).setTitle("Store video footage").setSingleChoiceItems(labels, cur, (d, which) -> {
            d.dismiss();
            Net.async(() -> Net.post("/api/record", new JSONObject().put("camera", name).put("mode", modes[which])), (ok, err) -> {
                if (err != null) toast(fail(err)); else Toast.makeText(this, "Footage: " + labels[which], Toast.LENGTH_SHORT).show();
            });
        }).setNeutralButton("Saved recordings", (d, w) -> recordingsDialog()).setNegativeButton("Close", null).show();
    }

    private void recordingsDialog() {
        Net.async(() -> Net.json("/api/footage?camera=" + Net.enc(name)), (res, err) -> {
            if (err != null) { toast(fail(err)); return; }
            JSONArray segs = res.optJSONArray("segments"), clips = res.optJSONArray("clips");
            java.util.ArrayList<String> labels = new java.util.ArrayList<>(), urls = new java.util.ArrayList<>();
            for (int i = 0; clips != null && i < clips.length(); i++) {
                JSONObject c = clips.optJSONObject(i);
                labels.add("Incident  " + c.optString("ts").replace('T', ' ') + "  " + UI.typeLabel(c.optString("type")));
                urls.add(c.optString("url"));
            }
            for (int i = 0; segs != null && i < segs.length() && i < 15; i++) {
                JSONObject g = segs.optJSONObject(i);
                String st = g.optString("start");
                labels.add("Recording  " + (st.length() >= 15 ? st.substring(0, 4) + "-" + st.substring(4, 6) + "-" + st.substring(6, 8) + " " + st.substring(9, 11) + ":" + st.substring(11, 13) : st) + "  (" + g.optDouble("mb") + " MB)");
                urls.add(g.optString("url"));
            }
            if (labels.isEmpty()) { toast("No saved footage yet."); return; }
            new AlertDialog.Builder(this).setTitle("Saved footage").setItems(labels.toArray(new String[0]), (d, w) -> VideoActivity.open(this, urls.get(w)))
                    .setNegativeButton("Close", null).show();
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
            zones = c.optJSONArray("zones") != null ? c.optJSONArray("zones") : new JSONArray();
            recMode = c.optString("record", "events");
            canRecord = c.optBoolean("can_record", true);
            normal = c.optJSONObject("normal") != null ? c.optJSONObject("normal") : new JSONObject();
            info.setText(c.optString("status") + "  |  " + c.optDouble("fps") + " fps  |  " + c.optInt("people") + " people" + (night ? "  |  night mode" : "")
                    + ("armed".equals(normal.optString("state")) ? "  |  normal: armed" : "learning".equals(normal.optString("state")) ? "  |  learning " + Math.round(normal.optDouble("progress") * 100) + "%" : ""));
        }
    }

    @Override
    public void onConnection(boolean ok) { if (!ok) info.setText("Reconnecting..."); }
}
