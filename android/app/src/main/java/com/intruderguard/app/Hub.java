package com.intruderguard.app;

import android.content.Context;

import org.json.JSONArray;
import org.json.JSONObject;

import java.util.concurrent.CopyOnWriteArrayList;
import java.util.concurrent.Executors;
import java.util.concurrent.ScheduledExecutorService;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicInteger;

/**
 * One place that polls the server (/api/state), tells the screens, raises notifications for new alerts and
 * reconnects by itself: if the server vanishes it keeps retrying, and on a home network it re-finds the
 * laptop when its IP changed.
 */
final class Hub {
    interface Listener {
        void onState(JSONObject s);
        void onConnection(boolean ok);
    }

    static final CopyOnWriteArrayList<Listener> LISTENERS = new CopyOnWriteArrayList<>();
    static volatile JSONObject state;
    static volatile boolean connected;
    static volatile Runnable authLost;                 // set by MainActivity: session expired / revoked -> show sign-in
    private static volatile int fails;
    private static final AtomicInteger users = new AtomicInteger();
    private static ScheduledExecutorService ses;
    private static boolean baselined;
    private static boolean rescanning;

    /** Call from every screen/service that needs live data. Polling stops when nobody needs it. */
    static synchronized void retain() {
        if (users.getAndIncrement() == 0) {
            ses = Executors.newSingleThreadScheduledExecutor();
            baselined = false;
            ses.schedule(Hub::poll, 0, TimeUnit.MILLISECONDS);
        }
    }

    static synchronized void release() {
        if (users.decrementAndGet() <= 0) {
            users.set(0);
            if (ses != null) ses.shutdownNow();
            ses = null;
        }
    }

    static void pollNow() {
        ScheduledExecutorService s = ses;
        if (s != null) s.execute(Hub::pollSafe);
    }

    private static void pollSafe() {
        try {
            doPoll();
        } catch (Throwable ignored) {
        }
    }

    private static void poll() {
        pollSafe();
        ScheduledExecutorService s = ses;
        if (s != null && !s.isShutdown()) {
            try {
                s.schedule(Hub::poll, CameraService.running || LISTENERS.size() > 0 ? 1500 : 3500, TimeUnit.MILLISECONDS);
            } catch (Exception ignored) {
            }
        }
    }

    private static void doPoll() {
        if (!Store.ready()) return;
        try {
            JSONObject s = Net.json("/api/state");
            fails = 0;
            state = s;
            handleEvents(s);
            handlePending(s);
            if (!connected) {
                connected = true;
                fireConn(true);
            }
            fireState(s);
        } catch (Exception e) {
            if ("HTTP 401".equals(e.getMessage())) {          // signed out remotely or session expired
                Store.signOut();
                state = null;
                Runnable r = authLost;
                if (r != null) Net.MAIN.post(r);
                return;
            }
            fails++;
            if (fails >= 2 && connected) {
                connected = false;
                fireConn(false);
            }
            if (fails == 6 || (fails > 6 && fails % 30 == 0)) {   // backend moved (new tunnel link / new laptop IP)? find it again by itself
                String found = Backend.resolveBlocking(false);
                if (found != null && !found.equals(Store.server())) {
                    Store.setServer(found);
                    fails = 0;
                } else if (Store.server().startsWith("http://")) rescan();
            }
        }
    }

    private static void fireState(JSONObject s) {
        Net.MAIN.post(() -> {
            for (Listener l : LISTENERS) l.onState(s);
        });
    }

    private static void fireConn(boolean ok) {
        Net.MAIN.post(() -> {
            for (Listener l : LISTENERS) l.onConnection(ok);
        });
    }

    /** New "alerted" events since last time -> notification. Never floods on first connect. */
    private static void handleEvents(JSONObject s) {
        JSONArray evs = s.optJSONArray("events");
        if (evs == null) return;
        long max = 0;
        for (int i = 0; i < evs.length(); i++) max = Math.max(max, evs.optJSONObject(i).optLong("id"));
        long last = Store.lastEvent();
        if (!baselined) {
            baselined = true;
            if (last == 0 || max < last) {                // fresh install, or the server's event list was reset
                Store.setLastEvent(max);
                return;
            }
        }
        int sent = 0;
        for (int i = evs.length() - 1; i >= 0; i--) {   // oldest first
            JSONObject ev = evs.optJSONObject(i);
            long id = ev.optLong("id");
            if (id <= last) continue;
            last = Math.max(last, id);
            if (!ev.optBoolean("alerted") || !Store.notifyOn()) continue;
            if (Store.highOnly() && !"high".equals(ev.optString("ai_threat", ev.optString("severity")))) continue;
            if (++sent <= 3) Notifier.alert(UI.app, ev);
        }
        Store.setLastEvent(Math.max(last, max));
    }

    /** Owner only: a notification for every new "wants to join" request (works with the app closed, via the background watcher). */
    private static void handlePending(JSONObject s) {
        JSONArray pend = s.optJSONArray("pending");
        if (pend == null || !Store.notifyOn()) return;
        long last = Store.lastPending(), max = last;
        for (int i = 0; i < pend.length(); i++) {
            JSONObject u = pend.optJSONObject(i);
            long id = u.optLong("id");
            if (id > last) Notifier.joinRequest(UI.app, u);
            max = Math.max(max, id);
        }
        if (max != last) Store.setLastPending(max);
    }

    private static void rescan() {
        if (rescanning) return;
        rescanning = true;
        String old = Store.server();
        Discovery.scan(found -> {
            rescanning = false;
            if (found.size() == 1 && old.equals(Store.server()) && !found.get(0).equals(old)) {
                Store.setServer(found.get(0));
                fails = 0;
            }
        });
    }

    static int cameraCount() {
        JSONObject s = state;
        return s == null || s.optJSONArray("cameras") == null ? 0 : s.optJSONArray("cameras").length();
    }

    static String summary() {
        JSONObject s = state;
        if (s == null) return "Connecting...";
        JSONArray cams = s.optJSONArray("cameras");
        int on = 0, n = cams == null ? 0 : cams.length();
        for (int i = 0; i < n; i++) if ("online".equals(cams.optJSONObject(i).optString("status"))) on++;
        JSONObject t = s.optJSONObject("totals");
        return on + "/" + n + " cameras online  |  " + (t == null ? 0 : t.optInt("alerted")) + " alerts";
    }
}
