package com.intruderguard.app;

import java.net.Inet4Address;
import java.net.InetAddress;
import java.net.InetSocketAddress;
import java.net.NetworkInterface;
import java.net.Socket;
import java.util.ArrayList;
import java.util.Collections;
import java.util.Enumeration;
import java.util.List;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.TimeUnit;

/** Finds Intruder Guard servers on the same Wi-Fi: scans the local /24 for the console ports and asks /api/info. */
final class Discovery {
    interface Done { void found(List<String> servers); }

    private static final int[] PORTS = {8000, 7860, 8080};

    static void scan(Done done) {
        new Thread(() -> {
            List<String> out = Collections.synchronizedList(new ArrayList<>());
            ExecutorService pool = Executors.newFixedThreadPool(64);
            List<String> hosts = new ArrayList<>();
            hosts.add("10.0.2.2");                               // Android emulator -> host machine
            try {
                for (Enumeration<NetworkInterface> e = NetworkInterface.getNetworkInterfaces(); e.hasMoreElements(); ) {
                    NetworkInterface ni = e.nextElement();
                    if (!ni.isUp() || ni.isLoopback()) continue;
                    for (Enumeration<InetAddress> a = ni.getInetAddresses(); a.hasMoreElements(); ) {
                        InetAddress ia = a.nextElement();
                        if (!(ia instanceof Inet4Address) || !ia.isSiteLocalAddress()) continue;
                        String ip = ia.getHostAddress();
                        String prefix = ip.substring(0, ip.lastIndexOf('.') + 1);
                        for (int i = 1; i < 255; i++) hosts.add(prefix + i);
                    }
                }
            } catch (Exception ignored) {
            }
            CountDownLatch latch = new CountDownLatch(hosts.size() * PORTS.length);
            for (String h : hosts) {
                for (int port : PORTS) {
                    pool.execute(() -> {
                        try (Socket s = new Socket()) {
                            s.connect(new InetSocketAddress(h, port), 350);
                            String base = "http://" + h + ":" + port;
                            if (Net.isServer(base, 1500) && !out.contains(base)) out.add(base);
                        } catch (Exception ignored) {
                        } finally {
                            latch.countDown();
                        }
                    });
                }
            }
            try {
                latch.await(25, TimeUnit.SECONDS);
            } catch (InterruptedException ignored) {
            }
            pool.shutdownNow();
            List<String> res = new ArrayList<>(out);
            Net.MAIN.post(() -> done.found(res));
        }, "discovery").start();
    }
}
