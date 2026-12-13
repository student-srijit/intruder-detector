package com.intruderguard.app;

import android.app.Notification;
import android.app.NotificationManager;
import android.app.Service;
import android.content.Context;
import android.content.Intent;
import android.content.pm.ServiceInfo;
import android.os.Build;
import android.os.IBinder;
import android.os.PowerManager;

import org.json.JSONObject;

/** Keeps the app watching (and raising alert notifications) after you leave it. */
public class WatchService extends Service implements Hub.Listener {
    private static final int ID = 41;
    private PowerManager.WakeLock wl;

    static void start(Context c) {
        try {
            Intent i = new Intent(c, WatchService.class);
            if (Build.VERSION.SDK_INT >= 26) c.startForegroundService(i);
            else c.startService(i);
        } catch (Exception ignored) {
        }
    }

    static void stop(Context c) { c.stopService(new Intent(c, WatchService.class)); }

    private Notification note(String text) {
        return Notifier.builder(this, GuardApp.CH_STATUS)
                .setSmallIcon(android.R.drawable.ic_menu_view)
                .setContentTitle("Intruder Guard is watching")
                .setContentText(text)
                .setOngoing(true)
                .setContentIntent(Notifier.open(this, 5))
                .build();
    }

    @Override
    public int onStartCommand(Intent intent, int flags, int startId) {
        Notification n = note(Hub.summary());
        if (Build.VERSION.SDK_INT >= 29) startForeground(ID, n, ServiceInfo.FOREGROUND_SERVICE_TYPE_DATA_SYNC);
        else startForeground(ID, n);
        if (wl == null) {
            PowerManager pm = (PowerManager) getSystemService(POWER_SERVICE);
            wl = pm.newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, "intruderguard:watch");
            wl.setReferenceCounted(false);
            wl.acquire();
            Hub.retain();
            Hub.LISTENERS.add(this);
        }
        return START_STICKY;
    }

    @Override
    public void onState(JSONObject s) {
        ((NotificationManager) getSystemService(NOTIFICATION_SERVICE)).notify(ID, note(Hub.summary()));
    }

    @Override
    public void onConnection(boolean ok) {
        if (!ok) ((NotificationManager) getSystemService(NOTIFICATION_SERVICE)).notify(ID, note("Reconnecting to the server..."));
    }

    @Override
    public void onDestroy() {
        Hub.LISTENERS.remove(this);
        if (wl != null) {
            Hub.release();
            if (wl.isHeld()) wl.release();
            wl = null;
        }
        super.onDestroy();
    }

    @Override
    public IBinder onBind(Intent intent) { return null; }
}
