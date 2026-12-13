package com.intruderguard.app;

import android.app.Notification;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.content.Context;
import android.content.Intent;
import android.graphics.Bitmap;
import android.os.Build;

import org.json.JSONObject;

final class Notifier {
    static PendingIntent open(Context c, int req) {
        Intent i = new Intent(c, MainActivity.class).setFlags(Intent.FLAG_ACTIVITY_NEW_TASK | Intent.FLAG_ACTIVITY_CLEAR_TOP)
                .putExtra("tab", 1);
        return PendingIntent.getActivity(c, req, i, PendingIntent.FLAG_UPDATE_CURRENT | PendingIntent.FLAG_IMMUTABLE);
    }

    /** "<name> wants to join": tapping it opens Settings (tab 4) where the owner approves. */
    static void joinRequest(Context c, JSONObject u) {
        try {
            if (Build.VERSION.SDK_INT >= 33 && c.checkSelfPermission("android.permission.POST_NOTIFICATIONS")
                    != android.content.pm.PackageManager.PERMISSION_GRANTED) return;
            NotificationManager nm = (NotificationManager) c.getSystemService(Context.NOTIFICATION_SERVICE);
            Intent i = new Intent(c, MainActivity.class).setFlags(Intent.FLAG_ACTIVITY_NEW_TASK | Intent.FLAG_ACTIVITY_CLEAR_TOP)
                    .putExtra("tab", 4);
            PendingIntent pi = PendingIntent.getActivity(c, 5000 + u.optInt("id"), i, PendingIntent.FLAG_UPDATE_CURRENT | PendingIntent.FLAG_IMMUTABLE);
            Notification.Builder b = builder(c, GuardApp.CH_REQUESTS)
                    .setSmallIcon(android.R.drawable.ic_menu_myplaces)
                    .setContentTitle(u.optString("name") + " wants to join")
                    .setContentText(u.optString("email") + "  |  tap to review and approve")
                    .setContentIntent(pi)
                    .setAutoCancel(true)
                    .setPriority(Notification.PRIORITY_HIGH);
            nm.notify(5000 + u.optInt("id"), b.build());
        } catch (Exception ignored) {
        }
    }

    static Notification.Builder builder(Context c, String channel) {
        return Build.VERSION.SDK_INT >= 26 ? new Notification.Builder(c, channel) : new Notification.Builder(c);
    }

    static void alert(Context c, JSONObject ev) {
        try {
            NotificationManager nm = (NotificationManager) c.getSystemService(Context.NOTIFICATION_SERVICE);
            if (Build.VERSION.SDK_INT >= 33 && c.checkSelfPermission("android.permission.POST_NOTIFICATIONS")
                    != android.content.pm.PackageManager.PERMISSION_GRANTED) return;
            String cam = ev.optString("camera", "");
            String title = UI.typeLabel(ev.optString("type")) + (cam.isEmpty() ? "" : "  |  " + cam);
            String text = ev.optString("details", "");
            String ai = ev.optString("ai_description", "");
            Notification.Builder b = builder(c, GuardApp.CH_ALERTS)
                    .setSmallIcon(android.R.drawable.ic_dialog_alert)
                    .setContentTitle(title)
                    .setContentText(text)
                    .setSubText(UI.sevText(ev) + "  " + UI.when(ev.optString("ts")))
                    .setColor(UI.sevColor(ev))
                    .setContentIntent(open(c, (int) ev.optLong("id")))
                    .setAutoCancel(true)
                    .setPriority(Notification.PRIORITY_HIGH)
                    .setCategory(Notification.CATEGORY_ALARM);
            String snap = ev.optString("snapshot", "");
            Bitmap bm = null;
            if (!snap.isEmpty() && !"null".equals(snap)) {
                try {
                    bm = Net.bitmap(Net.url(snap));
                } catch (Exception ignored) {
                }
            }
            if (bm != null) {
                b.setLargeIcon(bm);
                b.setStyle(new Notification.BigPictureStyle().bigPicture(bm).setSummaryText(ai.isEmpty() ? text : "AI: " + ai));
            } else {
                b.setStyle(new Notification.BigTextStyle().bigText(ai.isEmpty() ? text : text + "\nAI: " + ai));
            }
            nm.notify((int) ev.optLong("id") + 1000, b.build());
        } catch (Exception ignored) {
        }
    }
}
