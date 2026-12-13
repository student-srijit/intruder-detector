package com.intruderguard.app;

import android.content.Context;
import android.graphics.Bitmap;
import android.graphics.BitmapFactory;
import android.widget.ImageView;

import java.io.BufferedInputStream;
import java.io.DataInputStream;
import java.io.IOException;
import java.io.InputStream;
import java.net.HttpURLConnection;
import java.net.URL;

/** Shows the server's live annotated video (multipart MJPEG) and reconnects by itself. */
class MjpegView extends ImageView {
    private volatile boolean run;
    private Thread thread;
    private String path;
    private int sample = 1;

    MjpegView(Context c) {
        super(c);
        setScaleType(ScaleType.CENTER_CROP);
        setBackgroundColor(0xFF05080B);
    }

    void play(String path, int sample) {
        if (run && path.equals(this.path)) return;
        stopPlay();
        this.path = path;
        this.sample = sample;
        run = true;
        thread = new Thread(this::loop, "mjpeg");
        thread.setDaemon(true);
        thread.start();
    }

    void stopPlay() {
        run = false;
        path = null;
        if (thread != null) thread.interrupt();
        thread = null;
    }

    @Override
    protected void onDetachedFromWindow() {
        stopPlay();
        super.onDetachedFromWindow();
    }

    private static String line(InputStream in) throws IOException {
        StringBuilder sb = new StringBuilder();
        int ch;
        while ((ch = in.read()) != -1) {
            if (ch == '\n') return sb.toString().trim();
            sb.append((char) ch);
            if (sb.length() > 512) throw new IOException("bad stream");
        }
        return null;
    }

    private void loop() {
        final String my = path;
        while (run && my != null && my.equals(path)) {
            HttpURLConnection c = null;
            try {
                c = (HttpURLConnection) new URL(Store.server() + my).openConnection();
                c.setConnectTimeout(6000);
                c.setReadTimeout(10000);
                DataInputStream in = new DataInputStream(new BufferedInputStream(c.getInputStream(), 1 << 16));
                int len = -1;
                while (run) {
                    String l = line(in);
                    if (l == null) break;
                    if (l.isEmpty()) {
                        if (len > 0) {
                            byte[] buf = new byte[len];
                            in.readFully(buf);
                            BitmapFactory.Options o = new BitmapFactory.Options();
                            o.inSampleSize = sample;
                            final Bitmap bm = BitmapFactory.decodeByteArray(buf, 0, len, o);
                            len = -1;
                            if (bm != null) Net.MAIN.post(() -> setImageBitmap(bm));
                        }
                        continue;
                    }
                    if (l.toLowerCase().startsWith("content-length:")) len = Integer.parseInt(l.substring(15).trim());
                }
            } catch (Exception ignored) {
            } finally {
                if (c != null) c.disconnect();
            }
            try {
                Thread.sleep(1500);
            } catch (InterruptedException e) {
                return;
            }
        }
    }
}
