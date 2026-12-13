package com.intruderguard.app;

import android.graphics.Bitmap;
import android.graphics.BitmapFactory;
import android.os.Handler;
import android.os.Looper;
import android.util.LruCache;
import android.widget.ImageView;

import org.json.JSONObject;

import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.net.URLEncoder;
import java.util.concurrent.Callable;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;

final class Net {
    static final Handler MAIN = new Handler(Looper.getMainLooper());
    static final ExecutorService IO = Executors.newFixedThreadPool(6);
    private static final LruCache<String, Bitmap> CACHE = new LruCache<>(48);

    interface Cb<T> { void done(T value, String error); }

    static class Resp {
        int code;
        String body;
    }

    static <T> void async(Callable<T> job, Cb<T> cb) {
        IO.execute(() -> {
            T v = null;
            String err = null;
            try {
                v = job.call();
            } catch (Exception e) {
                err = e.getMessage() == null ? e.getClass().getSimpleName() : e.getMessage();
            }
            final T fv = v;
            final String fe = err;
            MAIN.post(() -> cb.done(fv, fe));
        });
    }

    /** A server URL for image/video views, carrying the session token (they cannot send headers). */
    static String url(String path) {
        String t = Store.token();
        return Store.server() + path + (t.isEmpty() ? "" : (path.contains("?") ? "&" : "?") + "t=" + enc(t));
    }

    static String enc(String s) {
        try {
            return URLEncoder.encode(s, "UTF-8");
        } catch (Exception e) {
            return s;
        }
    }

    static Resp request(String method, String url, byte[] body, String ctype, String[] headers, int timeoutMs) throws IOException {
        HttpURLConnection c = (HttpURLConnection) new URL(url).openConnection();
        try {
            c.setRequestMethod(method);
            c.setConnectTimeout(timeoutMs);
            c.setReadTimeout(timeoutMs);
            c.setRequestProperty("User-Agent", "IntruderGuard-Android/3");
            if (!Store.token().isEmpty() && url.startsWith(Store.server())) c.setRequestProperty("Authorization", "Bearer " + Store.token());
            if (headers != null) for (int i = 0; i + 1 < headers.length; i += 2) c.setRequestProperty(headers[i], headers[i + 1]);
            if (body != null) {
                c.setDoOutput(true);
                c.setFixedLengthStreamingMode(body.length);
                if (ctype != null) c.setRequestProperty("Content-Type", ctype);
                try (OutputStream os = c.getOutputStream()) {
                    os.write(body);
                }
            }
            Resp r = new Resp();
            r.code = c.getResponseCode();
            InputStream in = r.code >= 400 ? c.getErrorStream() : c.getInputStream();
            r.body = in == null ? "" : new String(readAll(in), "UTF-8");
            return r;
        } finally {
            c.disconnect();
        }
    }

    static byte[] readAll(InputStream in) throws IOException {
        ByteArrayOutputStream bos = new ByteArrayOutputStream();
        byte[] b = new byte[8192];
        int n;
        while ((n = in.read(b)) > 0) bos.write(b, 0, n);
        return bos.toByteArray();
    }

    static JSONObject json(String base, String path, int timeoutMs) throws Exception {
        Resp r = request("GET", base + path, null, null, null, timeoutMs);
        if (r.code != 200) throw new IOException("HTTP " + r.code);
        return new JSONObject(r.body);
    }

    static JSONObject json(String path) throws Exception { return json(Store.server(), path, 5000); }

    /** POST JSON to the current server. Returns the parsed reply; throws with the server's own error text. */
    static JSONObject post(String path, JSONObject body) throws Exception { return post(path, body, 8000); }

    static JSONObject post(String path, JSONObject body, int timeoutMs) throws Exception {
        Resp r = request("POST", Store.server() + path, body.toString().getBytes("UTF-8"), "application/json", null, timeoutMs);
        JSONObject j;
        try {
            j = new JSONObject(r.body);
        } catch (Exception e) {
            j = new JSONObject();
        }
        if (r.code != 200) throw new IOException(r.code == 401 ? "HTTP 401" : j.optString("error", "HTTP " + r.code));
        return j;
    }

    /** POST JSON to any server, without a session (sign in / sign up). Returns the reply or throws the server's message. */
    static JSONObject postTo(String base, String path, JSONObject body) throws Exception {
        Resp r = request("POST", base + path, body.toString().getBytes("UTF-8"), "application/json", null, 12000);
        JSONObject j;
        try {
            j = new JSONObject(r.body);
        } catch (Exception e) {
            j = new JSONObject();
        }
        if (r.code != 200) throw new IOException(j.optString("error", "Server error (" + r.code + ")"));
        return j;
    }

    /** Is there an Intruder Guard server at this base URL? */
    static boolean isServer(String base, int timeoutMs) {
        try {
            return "intruder-guard".equals(json(base, "/api/info", timeoutMs).optString("app"));
        } catch (Exception e) {
            return false;
        }
    }

    /** Pairing key is fetched automatically, so the user never types one. */
    static String ensureKey(boolean force) {
        String k = Store.key();
        if (!k.isEmpty() && !force) return k;
        try {
            k = json(Store.server(), "/api/pair", 5000).optString("key", "");
            if (!k.isEmpty()) Store.setKey(k);
        } catch (Exception ignored) {
        }
        return Store.key();
    }

    /** Push one camera frame. Returns the HTTP status (0 = unreachable). */
    static int push(byte[] jpg, int rotation, String[] errOut) {
        try {
            String key = ensureKey(false);
            String url = Store.server() + "/api/push/" + enc(Store.deviceName()) + "?key=" + enc(key);
            Resp r = request("POST", url, jpg, "image/jpeg", new String[]{"X-Rotate", String.valueOf(rotation)}, 4000);
            if (r.code == 403) ensureKey(true);                       // key changed (server restarted): re-fetch
            if (r.code != 200) {
                try {
                    errOut[0] = new JSONObject(r.body).optString("error", "HTTP " + r.code);
                } catch (Exception e) {
                    errOut[0] = "HTTP " + r.code;
                }
            }
            return r.code;
        } catch (Exception e) {
            errOut[0] = "Cannot reach the server";
            return 0;
        }
    }

    // ---------- bitmaps ----------
    static Bitmap bitmap(String url) throws IOException {
        Bitmap b = CACHE.get(url);
        if (b != null) return b;
        HttpURLConnection c = (HttpURLConnection) new URL(url).openConnection();
        c.setConnectTimeout(5000);
        c.setReadTimeout(8000);
        try (InputStream in = c.getInputStream()) {
            b = BitmapFactory.decodeStream(in);
        } finally {
            c.disconnect();
        }
        if (b != null) CACHE.put(url, b);
        return b;
    }

    /** Load a server image (snapshot) into a view in the background. */
    static void loadInto(ImageView v, String path) {
        final String url = url(path);
        v.setTag(url);
        Bitmap hit = CACHE.get(url);
        if (hit != null) {
            v.setImageBitmap(hit);
            return;
        }
        v.setImageDrawable(null);
        IO.execute(() -> {
            try {
                Bitmap b = bitmap(url);
                if (b != null) MAIN.post(() -> {
                    if (url.equals(v.getTag())) v.setImageBitmap(b);
                });
            } catch (Exception ignored) {
            }
        });
    }
}
