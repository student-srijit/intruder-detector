package com.intruderguard.app;

import android.app.Activity;
import android.content.Context;
import android.content.Intent;
import android.net.Uri;
import android.view.Gravity;
import android.view.WindowManager;
import android.widget.FrameLayout;
import android.widget.MediaController;
import android.widget.TextView;
import android.widget.VideoView;

/** Plays an evidence clip or a saved recording from the server (signed-in link, with seek controls). */
public class VideoActivity extends Activity {
    static void open(Context c, String path) { c.startActivity(new Intent(c, VideoActivity.class).putExtra("path", path)); }

    @Override
    protected void onCreate(android.os.Bundle b) {
        super.onCreate(b);
        getWindow().addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
        getWindow().setStatusBarColor(0xFF000000);
        getWindow().setNavigationBarColor(0xFF000000);
        FrameLayout f = new FrameLayout(this);
        f.setBackgroundColor(0xFF000000);
        VideoView vv = new VideoView(this);
        f.addView(vv, new FrameLayout.LayoutParams(UI.MATCH, UI.MATCH, Gravity.CENTER));
        TextView msg = UI.tv(this, "Loading the evidence clip...", 14, 0xFFCCCCCC, false);
        f.addView(msg, new FrameLayout.LayoutParams(UI.WRAP, UI.WRAP, Gravity.CENTER));
        setContentView(f);
        MediaController mc = new MediaController(this);
        mc.setAnchorView(vv);
        vv.setMediaController(mc);
        vv.setVideoURI(Uri.parse(Net.url(getIntent().getStringExtra("path"))));
        vv.setOnPreparedListener(m -> { msg.setVisibility(android.view.View.GONE); vv.start(); });
        vv.setOnErrorListener((m, w, e) -> { msg.setText("Could not play this clip."); msg.setVisibility(android.view.View.VISIBLE); return true; });
    }
}
