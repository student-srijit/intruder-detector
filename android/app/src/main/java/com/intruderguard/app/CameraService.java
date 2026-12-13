package com.intruderguard.app;

import android.app.Notification;
import android.app.PendingIntent;
import android.app.Service;
import android.content.Context;
import android.content.Intent;
import android.content.pm.ServiceInfo;
import android.graphics.Bitmap;
import android.graphics.BitmapFactory;
import android.graphics.ImageFormat;
import android.graphics.Matrix;
import android.graphics.Rect;
import android.graphics.SurfaceTexture;
import android.graphics.YuvImage;
import android.hardware.Camera;
import android.os.Build;
import android.os.IBinder;
import android.os.PowerManager;
import android.view.Surface;
import android.view.WindowManager;

import java.io.ByteArrayOutputStream;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;

/**
 * Streams this phone's camera to the server as a camera of its own. Runs as a foreground service, so it keeps
 * going with the screen off or the app in the background (a phone on a shelf becomes a CCTV camera).
 */
public class CameraService extends Service implements Camera.PreviewCallback {
    static final String STOP = "com.intruderguard.app.STOP_CAMERA";
    private static final int ID = 42;
    static volatile boolean running;
    static volatile String status = "Stopped";
    static volatile float fps;
    static volatile Bitmap lastFrame;          // what this phone's camera sees right now (upright), for the on-screen preview
    static volatile int luma = -1;             // 0..255 average brightness of the last frame: ~0 means covered / no light / no data
    private long lastLocal;
    static volatile int kbps;
    static volatile long frames;

    private Camera cam;
    private SurfaceTexture tex;
    private int camId, pw, ph, minGap, jpegQ;
    private volatile boolean sending;
    private long lastSent, winStart;
    private int winFrames, winBytes;
    private PowerManager.WakeLock wl;
    private final ExecutorService worker = Executors.newSingleThreadExecutor();

    static void start(Context c) {
        Intent i = new Intent(c, CameraService.class);
        if (Build.VERSION.SDK_INT >= 26) c.startForegroundService(i);
        else c.startService(i);
    }

    static void stop(Context c) { c.stopService(new Intent(c, CameraService.class)); }

    private Notification note() {
        PendingIntent stop = PendingIntent.getService(this, 9, new Intent(this, CameraService.class).setAction(STOP),
                PendingIntent.FLAG_UPDATE_CURRENT | PendingIntent.FLAG_IMMUTABLE);
        return Notifier.builder(this, GuardApp.CH_STATUS)
                .setSmallIcon(android.R.drawable.ic_menu_camera)
                .setContentTitle("This phone is a camera")
                .setContentText("Streaming as '" + Store.deviceName() + "'")
                .setOngoing(true)
                .setContentIntent(Notifier.open(this, 6))
                .addAction(new Notification.Action.Builder(null, "Stop", stop).build())
                .build();
    }

    @Override
    public int onStartCommand(Intent intent, int flags, int startId) {
        if (intent != null && STOP.equals(intent.getAction())) {
            stopSelf();
            return START_NOT_STICKY;
        }
        Notification n = note();
        if (Build.VERSION.SDK_INT >= 29) startForeground(ID, n, ServiceInfo.FOREGROUND_SERVICE_TYPE_CAMERA);
        else startForeground(ID, n);
        if (!running) open();
        return START_NOT_STICKY;
    }

    private void open() {
        try {
            int want = Store.facing() == 1 ? Camera.CameraInfo.CAMERA_FACING_FRONT : Camera.CameraInfo.CAMERA_FACING_BACK;
            camId = 0;
            Camera.CameraInfo info = new Camera.CameraInfo();
            for (int i = 0; i < Camera.getNumberOfCameras(); i++) {
                Camera.getCameraInfo(i, info);
                if (info.facing == want) {
                    camId = i;
                    break;
                }
            }
            int maxW, fpsCap;
            switch (Store.quality()) {
                case 0: maxW = 480; jpegQ = 50; fpsCap = 6; break;
                case 2: maxW = 960; jpegQ = 70; fpsCap = 10; break;
                default: maxW = 640; jpegQ = 60; fpsCap = 8;
            }
            minGap = 1000 / fpsCap;
            cam = Camera.open(camId);
            Camera.Parameters p = cam.getParameters();
            Camera.Size best = null;
            for (Camera.Size s : p.getSupportedPreviewSizes())
                if (s.width <= maxW && (best == null || s.width > best.width)) best = s;
            if (best != null) p.setPreviewSize(best.width, best.height);
            p.setPreviewFormat(ImageFormat.NV21);
            if (p.getSupportedFocusModes().contains(Camera.Parameters.FOCUS_MODE_CONTINUOUS_VIDEO))
                p.setFocusMode(Camera.Parameters.FOCUS_MODE_CONTINUOUS_VIDEO);
            cam.setParameters(p);
            pw = p.getPreviewSize().width;
            ph = p.getPreviewSize().height;
            tex = new SurfaceTexture(10);                     // no on-screen preview needed: the server shows it back
            cam.setPreviewTexture(tex);
            cam.setPreviewCallback(this);
            cam.startPreview();
            PowerManager pm = (PowerManager) getSystemService(POWER_SERVICE);
            wl = pm.newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, "intruderguard:camera");
            wl.acquire();
            running = true;
            frames = 0;
            winStart = System.currentTimeMillis();
            status = "Starting...";
        } catch (Exception e) {
            status = "Camera error: " + e.getMessage();
            stopSelf();
        }
    }

    /** Clockwise degrees to turn a raw sensor frame so people are upright. */
    private int rotation() {
        Camera.CameraInfo info = new Camera.CameraInfo();
        Camera.getCameraInfo(camId, info);
        int deg = 0;
        switch (((WindowManager) getSystemService(WINDOW_SERVICE)).getDefaultDisplay().getRotation()) {
            case Surface.ROTATION_90: deg = 90; break;
            case Surface.ROTATION_180: deg = 180; break;
            case Surface.ROTATION_270: deg = 270; break;
            default: deg = 0;
        }
        return info.facing == Camera.CameraInfo.CAMERA_FACING_FRONT ? (info.orientation + deg) % 360 : (info.orientation - deg + 360) % 360;
    }

    @Override
    public void onPreviewFrame(byte[] data, Camera c) {
        long now = System.currentTimeMillis();
        if (!running || sending || now - lastSent < minGap || Store.server().isEmpty()) return;   // never queue frames up
        lastSent = now;
        sending = true;
        final int rot = rotation(), w = pw, h = ph;
        worker.execute(() -> {
            try {
                ByteArrayOutputStream bos = new ByteArrayOutputStream();
                new YuvImage(data, ImageFormat.NV21, w, h, null).compressToJpeg(new Rect(0, 0, w, h), jpegQ, bos);
                byte[] jpg = bos.toByteArray();
                long ln = System.currentTimeMillis();
                if (ln - lastLocal > 200) {                       // local preview, independent of the network
                    lastLocal = ln;
                    long sum = 0;
                    int n = 0;
                    for (int i = 0; i < w * h && i < data.length; i += 97) {
                        sum += data[i] & 0xFF;
                        n++;
                    }
                    luma = n == 0 ? -1 : (int) (sum / n);
                    BitmapFactory.Options o = new BitmapFactory.Options();
                    o.inSampleSize = 2;
                    Bitmap b = BitmapFactory.decodeByteArray(jpg, 0, jpg.length, o);
                    if (b != null) {
                        Matrix m = new Matrix();
                        m.postRotate(rot);
                        lastFrame = Bitmap.createBitmap(b, 0, 0, b.getWidth(), b.getHeight(), m, true);
                    }
                }
                String[] err = new String[1];
                int code = Net.push(jpg, rot, err);
                if (code == 200) {
                    frames++;
                    winFrames++;
                    winBytes += jpg.length;
                    long t = System.currentTimeMillis();
                    if (t - winStart >= 2000) {
                        fps = winFrames * 1000f / (t - winStart);
                        kbps = (int) (winBytes / 1024f * 1000f / (t - winStart));
                        winStart = t;
                        winFrames = 0;
                        winBytes = 0;
                    }
                    status = "Streaming";
                } else {
                    fps = 0;
                    status = code == 0 ? "Waiting for the server..." : (err[0] == null ? "Server said HTTP " + code : err[0]);
                    try {
                        Thread.sleep(1500);                   // back off while the server is away
                    } catch (InterruptedException ignored) {
                    }
                }
            } catch (Exception e) {
                status = "Error: " + e.getMessage();
            } finally {
                sending = false;
            }
        });
    }

    @Override
    public void onDestroy() {
        running = false;
        lastFrame = null;
        luma = -1;
        status = "Stopped";
        fps = 0;
        try {
            if (cam != null) {
                cam.setPreviewCallback(null);
                cam.stopPreview();
                cam.release();
            }
        } catch (Exception ignored) {
        }
        cam = null;
        if (tex != null) tex.release();
        if (wl != null && wl.isHeld()) wl.release();
        worker.shutdownNow();
        super.onDestroy();
    }

    @Override
    public IBinder onBind(Intent intent) { return null; }
}
