package com.intruderguard.app;

import android.content.Context;
import android.content.SharedPreferences;
import android.net.Uri;
import android.os.Build;

import java.net.URL;

/** All saved settings. The server address is remembered, so the app just keeps working after the first connect. */
final class Store {
    private static SharedPreferences p;

    static void init(Context c) {
        p = c.getSharedPreferences("guard", Context.MODE_PRIVATE);
    }

    static String server() { return p.getString("server", ""); }

    static void setServer(String url) {
        if (!url.equals(server())) p.edit().putString("server", url).remove("key").apply();   // new server: fetch its key again
    }

    // ---- account
    static String token() { return p.getString("token", ""); }
    static String userName() { return p.getString("uname", ""); }
    static String userEmail() { return p.getString("uemail", ""); }
    static String userRole() { return p.getString("urole", ""); }
    static boolean openServer() { return p.getBoolean("open", false); }      // a server that needs no account (local demo)
    static void setSession(String token, String name, String email, String role) {
        p.edit().putString("token", token).putString("uname", name).putString("uemail", email).putString("urole", role).apply();
    }
    static void setOpen(boolean v) { p.edit().putBoolean("open", v).apply(); }
    static void signOut() { p.edit().remove("token").remove("uname").remove("uemail").remove("urole").remove("key").apply(); }
    /** Ready to show the app: a server and either a session or an open server. */
    static boolean ready() { return !server().isEmpty() && (!token().isEmpty() || openServer()); }

    static String key() { return p.getString("key", ""); }
    static void setKey(String k) { p.edit().putString("key", k).apply(); }

    static String deviceName() {
        String n = p.getString("name", "");
        if (n.isEmpty()) {
            n = ("phone-" + Build.MODEL).replaceAll("[^A-Za-z0-9]+", "-").replaceAll("^-+|-+$", "");
            if (n.length() > 24) n = n.substring(0, 24);
        }
        return n;
    }
    static void setDeviceName(String n) { p.edit().putString("name", n.trim().replaceAll("[^A-Za-z0-9._-]+", "-")).apply(); }

    static int facing() { return p.getInt("facing", 0); }                 // 0 back, 1 front
    static void setFacing(int v) { p.edit().putInt("facing", v).apply(); }
    static int quality() { return p.getInt("quality", 1); }               // 0 low, 1 balanced, 2 high
    static void setQuality(int v) { p.edit().putInt("quality", v).apply(); }
    static boolean autoStream() { return p.getBoolean("auto", false); }
    static void setAutoStream(boolean v) { p.edit().putBoolean("auto", v).apply(); }
    static boolean notifyOn() { return p.getBoolean("notify", true); }
    static void setNotifyOn(boolean v) { p.edit().putBoolean("notify", v).apply(); }
    static boolean highOnly() { return p.getBoolean("highonly", false); }
    static void setHighOnly(boolean v) { p.edit().putBoolean("highonly", v).apply(); }
    static boolean background() { return p.getBoolean("bg", true); }
    static void setBackground(boolean v) { p.edit().putBoolean("bg", v).apply(); }
    static long lastPending() { return p.getLong("lastPending", 0); }
    static void setLastPending(long v) { p.edit().putLong("lastPending", v).apply(); }
    static long lastEvent() { return p.getLong("lastEvent", 0); }
    static void setLastEvent(long v) { p.edit().putLong("lastEvent", v).apply(); }

    /** "abc.trycloudflare.com", "192.168.1.5:8000", "https://x.y/z" or an intruderguard:// link -> "https://x.y" / "http://ip:port". */
    static String normalize(String raw) {
        if (raw == null) return "";
        raw = raw.trim();
        if (raw.isEmpty()) return "";
        try {
            if (raw.startsWith("intruderguard://")) {
                String u = Uri.parse(raw).getQueryParameter("url");
                if (u == null) return "";
                raw = u.trim();
            }
            if (!raw.matches("(?i)^https?://.*")) {
                boolean local = raw.matches("^[\\d.]+(:\\d+)?(/.*)?$") || raw.startsWith("localhost") || raw.matches("^[^/]+:\\d+(/.*)?$");
                raw = (local ? "http://" : "https://") + raw;
            }
            URL u = new URL(raw);
            if (u.getHost() == null || u.getHost().isEmpty()) return "";
            return u.getProtocol() + "://" + u.getHost() + (u.getPort() > 0 ? ":" + u.getPort() : "");
        } catch (Exception e) {
            return "";
        }
    }
}
