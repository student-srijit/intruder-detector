package com.intruderguard.app;

import org.json.JSONObject;

import java.util.List;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicReference;

/**
 * Finds the Intruder Guard service with no typing: the address built into the app, then the public "directory"
 * file that always points at the live service (so a changed link never needs an app update), then the local network.
 */
final class Backend {
    /** Returns a working server URL and remembers it, or null. Call off the main thread. */
    static String resolveBlocking(boolean allowLan) {
        String cur = Store.server();
        if (!cur.isEmpty() && Net.isServer(cur, 5000)) return cur;
        String def = Store.normalize(UI.app.getString(R.string.default_server));
        if (!def.isEmpty() && Net.isServer(def, 6000)) return def;
        String dir = UI.app.getString(R.string.directory_url);
        if (!dir.isEmpty()) {
            try {
                Net.Resp r = Net.request("GET", dir + "?nocache=" + System.currentTimeMillis(), null, null, null, 7000);
                if (r.code == 200) {
                    String u = Store.normalize(new JSONObject(r.body).optString("url", ""));
                    if (!u.isEmpty() && Net.isServer(u, 8000)) return u;
                }
            } catch (Exception ignored) {
            }
        }
        if (!allowLan) return null;
        AtomicReference<String> hit = new AtomicReference<>();
        CountDownLatch done = new CountDownLatch(1);
        Discovery.scan((List<String> list) -> {
            if (!list.isEmpty()) hit.set(list.get(0));
            done.countDown();
        });
        try {
            done.await(30, TimeUnit.SECONDS);
        } catch (InterruptedException ignored) {
        }
        return hit.get();
    }
}
