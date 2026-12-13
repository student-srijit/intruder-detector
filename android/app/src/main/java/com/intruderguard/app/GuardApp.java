package com.intruderguard.app;

import android.app.Application;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.os.Build;

public class GuardApp extends Application {
    static final String CH_ALERTS = "alerts", CH_STATUS = "status", CH_REQUESTS = "requests";

    @Override
    public void onCreate() {
        super.onCreate();
        UI.app = this;
        Store.init(this);
        if (Build.VERSION.SDK_INT >= 26) {
            NotificationManager nm = getSystemService(NotificationManager.class);
            NotificationChannel a = new NotificationChannel(CH_ALERTS, "Intruder alerts", NotificationManager.IMPORTANCE_HIGH);
            a.setDescription("A person entered a restricted zone, loitered, or was seen after hours");
            a.enableVibration(true);
            nm.createNotificationChannel(a);
            NotificationChannel q = new NotificationChannel(CH_REQUESTS, "Join requests", NotificationManager.IMPORTANCE_HIGH);
            q.setDescription("Someone asked to join your organisation and needs your approval");
            nm.createNotificationChannel(q);
            NotificationChannel s = new NotificationChannel(CH_STATUS, "Monitoring status", NotificationManager.IMPORTANCE_LOW);
            s.setDescription("Shown while the app keeps watching in the background");
            nm.createNotificationChannel(s);
        }
    }
}
