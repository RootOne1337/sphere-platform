package com.sphereplatform.pilot.brqa;

import android.app.Instrumentation;
import android.app.UiAutomation;
import android.content.pm.PackageInfo;
import android.graphics.Bitmap;
import android.net.LocalServerSocket;
import android.net.LocalSocket;
import android.os.Bundle;
import android.os.SystemClock;
import android.view.InputDevice;
import android.view.MotionEvent;
import android.view.accessibility.AccessibilityNodeInfo;
import java.io.BufferedInputStream;
import java.io.DataInputStream;
import java.io.DataOutputStream;
import java.io.IOException;
import java.util.concurrent.atomic.AtomicBoolean;

/**
 * Developer test only, on one connected emulator. The Android test process
 * exits when the trial ends. No network permissions, boot receivers, service,
 * keyboard, arbitrary gesture support, game launch, camera or login control.
 */
@SuppressWarnings("deprecation")
public final class Stride extends Instrumentation {
    private static final String GAME = "com.br.top";
    private static final int SIDE = 234;
    private static final int MAX_MS = 140000;
    private static final int WAIT_MS = 1050;
    private static final int MAGIC = 0x42525333;
    private static final int WIDTH = 1280;
    private final int[] scan = new int[WIDTH];
    private final int[] brightness = new int[WIDTH];
    private final byte[] columns = new byte[3 * WIDTH];
    private volatile LocalSocket active;
    private final int[] argb = new int[SIDE * SIDE];
    private final byte[] bgr = new byte[SIDE * SIDE * 3];
    private final AtomicBoolean finished = new AtomicBoolean();
    private volatile long deadline;
    private volatile boolean abort;
    private long down;
    private int x;
    private int y;
    private UiAutomation ui;
    private ScreenBank bank;
    private String label;
    private boolean enabled;
    private Pedals pedals;
    // Only the explicit, foreground road trial includes a downsampled central
    // road view. No API for arbitrary crops. Reuse the two buffers per launch.
    private static final class Road {
        final byte[] bgr = new byte[544 * 320 * 3];
        final int[] rgba = new int[1088 * 640];

        void capture(Bitmap source) {
            source.getPixels(rgba, 0, 1088, 416, 272, 1088, 640);
            int k = 0;
            for (int y = 0; y < 640; y += 2) {
                for (int i = y * 1088; i < (y + 1) * 1088; i += 2) {
                    int a = rgba[i], b = rgba[i + 1], c = rgba[i + 1088], d = rgba[i + 1089];
                    for (int bit = 0; bit <= 16; bit += 8) {
                        int sum = ((a >>> bit) & 255) + ((b >>> bit) & 255)
                                + ((c >>> bit) & 255) + ((d >>> bit) & 255);
                        bgr[k++] = (byte)((sum + 2) >>> 2);
                    }
                }
            }
        }
    }

    private Road road;
    private int reports;
    private int updates;

    @Override public void onCreate(Bundle args) {
        super.onCreate(args);
        if (args != null) {
            label = args.getString("trial");
            String op = args.getString("operation");
            if ("road_probe".equals(op) || "road".equals(op)) road = new Road();
            enabled = "walk".equals(op) || "ride".equals(op) || "road".equals(op);
            if ("ride".equals(op) || "ride_probe".equals(op) || road != null) pedals = new Pedals();
        }
        start();
    }

    private boolean focused() {
        AccessibilityNodeInfo window = ui.getRootInActiveWindow();
        if (window == null) return false;
        try {
            return GAME.contentEquals(String.valueOf(window.getPackageName()));
        } finally {
            window.recycle();
        }
    }

    // Reduce 14 scanlines above the avatar into edge counts and mean
    // luminance. This profile contains no scene pixels or text.
    private void profile(Bitmap frame) {
        java.util.Arrays.fill(columns, (byte)0);
        java.util.Arrays.fill(brightness, 0);
        for (int row = 0; row < 14; row++) {
            frame.getPixels(scan, 0, WIDTH, 320, 267 + 12 * row, WIDTH, 1);
            for (int i = 0; i < WIDTH; i++) {
                int c = scan[i];
                scan[i] = ((c >> 16 & 255) * 77 + (c >> 8 & 255) * 150
                        + (c & 255) * 29 + 128) >> 8;
                brightness[i] += scan[i];
            }
            for (int i = 2; i < WIDTH - 2; i++) {
                int slope = scan[i + 2] + scan[i + 1] - scan[i - 2] - scan[i - 1];
                if (slope < -44) columns[i]++;
                if (slope > 44) columns[i + WIDTH]++;
            }
        }
        for (int i = 0; i < WIDTH; i++) columns[i + WIDTH * 2] = (byte)(brightness[i] / 14);
    }

    private void capture() throws IOException {
        if (!focused()) throw new IOException("focus");
        Bitmap b = ui.takeScreenshot();
        if (b == null) throw new IOException("capture");
        try {
            if (b.getWidth() != 1920 || b.getHeight() != 1080 || !focused())
                throw new IOException("display");
            String state = bank.classify((left, top, width, height, out) -> {
                b.getPixels(out, 0, width, left, top, width, height);
                for (int i = 0; i < width * height; i++) {
                    int c = out[i];
                    out[i] = ((c >> 16 & 255) * 77 + (c >> 8 & 255) * 150
                              + (c & 255) * 29 + 128) >> 8;
                }
            });
            if (pedals != null) {
                if (!"unknown".equals(state) && !"world_hud".equals(state))
                    throw new IOException("ride_overlay");
                pedals.observe(b);
                if (road != null) road.capture(b);
            } else if (!"world_hud".equals(state)) throw new IOException("hud");
            profile(b);
            b.getPixels(argb, 0, SIDE, 43, 43, SIDE, SIDE);
            for (int i = 0, k = 0; i < argb.length; i++) {
                int c = argb[i];
                bgr[k++] = (byte)c;
                bgr[k++] = (byte)(c >> 8);
                bgr[k++] = (byte)(c >> 16);
            }
        } finally {
            b.recycle();
        }
    }

    private void touch(int action, int px, int py) throws IOException {
        MotionEvent e = MotionEvent.obtain(down, SystemClock.uptimeMillis(), action, px, py, 0);
        e.setSource(InputDevice.SOURCE_TOUCHSCREEN);
        try {
            if (!ui.injectInputEvent(e, true)) throw new IOException("input");
            x = px;
            y = py;
        } finally {
            e.recycle();
        }
    }

    private synchronized void steer(int centidegrees, long captured) throws IOException {
        if (abort || !enabled || Math.abs(centidegrees) > 3200 || !focused()
                || SystemClock.elapsedRealtime() >= deadline) throw new IOException("steer");
        if (pedals != null) {
            pedals.set(ui, centidegrees, () -> {
                if (abort || !focused()) return false;
                long now = SystemClock.elapsedRealtime();
                return !abort && now < deadline && now - captured <= 375;
            });
            updates++;
            return;
        }
        if (down == 0) {
            down = SystemClock.uptimeMillis();
            touch(MotionEvent.ACTION_DOWN, 296, 850);
            SystemClock.sleep(24);
        }
        double a = Math.toRadians(centidegrees / 100.);
        touch(MotionEvent.ACTION_MOVE, 296 - (int)Math.round(182 * Math.sin(a)),
                850 - (int)Math.round(182 * Math.cos(a)));
        updates++;
    }

    private synchronized void release() {
        if (pedals != null) pedals.release(ui);
        if (down == 0) return;
        try { touch(MotionEvent.ACTION_UP, x, y); }
        catch (Exception ignore) {
            try { touch(MotionEvent.ACTION_CANCEL, x, y); }
            catch (Exception alsoIgnore) { /* automation may already be detached */ }
        } finally { down = 0; }
    }

    private void serve() throws IOException {
        long end = SystemClock.elapsedRealtime() + MAX_MS;
        deadline = SystemClock.elapsedRealtime() + 5500;
        try (LocalServerSocket server = new LocalServerSocket("sphere-path-" + label)) {
            Thread watch = new Thread(() -> {
                while (!finished.get()) {
                    long t = SystemClock.elapsedRealtime();
                    if (t >= deadline || t >= end) {
                        abort = true;
                        release();
                        LocalSocket current = active;
                        if (current != null) {
                            try { current.close(); } catch (IOException ignore) {}
                        }
                        try { server.close(); } catch (IOException ignore) {}
                        break;
                    }
                    SystemClock.sleep(20);
                }
            }, "trial-deadline");
            watch.setDaemon(true);
            watch.start();
            try (LocalSocket peer = server.accept()) {
                active = peer;
                int owner = peer.getPeerCredentials().getUid();
                if (owner != 2000 && owner != 0) throw new IOException("adb_only");
                peer.setSoTimeout(WAIT_MS);
                DataInputStream in = new DataInputStream(peer.getInputStream());
                DataOutputStream out = new DataOutputStream(peer.getOutputStream());
                int magic = road == null ? MAGIC : 0x42525334;
                if (in.readInt() != magic || !label.equals(in.readUTF())) throw new IOException("trial");
                long ready = SystemClock.elapsedRealtime() + 600;
                while (!focused() && SystemClock.elapsedRealtime() < ready) SystemClock.sleep(30);
                boolean moving = false;
                for (int id = 0; id < 1450 && !abort; id++) {
                    long ts = SystemClock.elapsedRealtime();
                    capture();
                    if (abort || !focused()) throw new IOException("stale");
                    out.writeInt(id);
                    out.writeLong(ts);
                    out.write(bgr);
                    out.write(columns);
                    if (pedals != null) out.write(pedals.digits);
                    if (road != null) out.write(road.bgr);
                    out.flush();
                    reports++;
                    if (in.readInt() != id) throw new IOException("order");
                    int cmd = in.readShort();
                    int interval = in.readUnsignedShort();
                    if (interval < (pedals == null ? 170 : 72) ||
                            interval > (pedals == null ? 500 : 260)) throw new IOException("cadence");
                    if (cmd == 32767) return;
                    long now = SystemClock.elapsedRealtime();
                    if (abort || now - ts > (pedals == null ? 850 : 375)) throw new IOException("timeout");
                    if (cmd != 32766) {
                        if (id < 1) throw new IOException("need_pair");
                        steer(cmd, ts);
                        moving = true;
                    } else if (moving) {
                        throw new IOException("missing_feedback");
                    }
                    deadline = Math.min(now + (pedals == null ? WAIT_MS : 470), end);
                    // Dwell consumes the current period. Leave rendering time
                    // after the first MOVE without extending every control tick.
                    long nap = pedals == null ? ts + interval - now
                            : Math.max(32, ts + interval - SystemClock.elapsedRealtime());
                    if (nap > 0) SystemClock.sleep(nap);
                }
                throw new IOException("limit");
            } finally {
                active = null;
                finished.set(true);
                release();
            }
        }
    }

    // Do not call a trial released until two new frames show a neutral pedal.
    // This also runs after peer failure, missing OCR, and the deadline watchdog.
    private String verifyGas() {
        if (pedals == null || !enabled || !pedals.usedGas()) return "unused";
        if (pedals.fault()) return "stuck";
        int clear = 0;
        try {
            for (int i = 0; i < 5; i++) {
                SystemClock.sleep(82);
                if (!focused()) return "unverified";
                Bitmap frame = ui.takeScreenshot();
                if (frame == null) return "unverified";
                try {
                    if (frame.getWidth() != 1920 || frame.getHeight() != 1080 || !focused())
                        return "unverified";
                    if (pedals.checkGas(frame)) clear = 0;
                    else clear++;
                } finally {
                    frame.recycle();
                }
                if (pedals.fault()) return "stuck";
                if (clear >= 2) return "off";
            }
        } catch (RuntimeException unavailable) {
            return "unverified";
        }
        return "unverified";
    }

    @Override public void onStart() {
        Bundle result = new Bundle();
        String status = "stopped";
        try {
            if (label == null || !label.matches("[a-f0-9]{32}")) throw new IOException("trial_id");
            PackageInfo info = getContext().getPackageManager().getPackageInfo(GAME, 0);
            if (!GameBuild.accepts(info.versionCode, info.versionName))
                throw new IOException("version");
            try (BufferedInputStream stream =
                    new BufferedInputStream(getContext().getAssets().open("samples.brv"))) {
                bank = new ScreenBank(stream);
            }
            ui = getUiAutomation(UiAutomation.FLAG_DONT_SUPPRESS_ACCESSIBILITY_SERVICES);
            serve();
            status = "released";
        } catch (Exception e) {
            String message = e.getMessage();
            status = message != null && message.matches("[a-z_]{1,24}") ? message : "closed";
        } finally {
            finished.set(true);
            release();
            if (pedals != null) {
                String gas = verifyGas();
                if ("stuck".equals(gas)) status = "gas_stuck";
                else if (pedals.releaseError()) status = "release_error";
                else if ("unverified".equals(gas) && "released".equals(status)) status = "gas_unverified";
                result.putString("gas_state", gas);
                result.putInt("gas_inhibited", pedals.suppressed());
                result.putInt("gas_starts", pedals.starts());
                result.putInt("gas_dark", pedals.dark());
                result.putLong("gas_tail_ms", pedals.longestLit());
                result.putInt("gas_relights", pedals.relights());
                result.putInt("gas_before_relit", pedals.darkBeforeRelight());
                result.putLong("gas_relit_ms", pedals.relitAfterMs());
                result.putString("gas_fault", pedals.faultType());
                result.putInt("stick_starts", pedals.newSticks());
                result.putInt("stick_seen", pedals.steeringFrames());
                result.putInt("stick_centre", pedals.centredFrames());
            }
            result.putString("trial_state", status);
            result.putInt("frames", reports);
            result.putInt("moves", updates);
            finish(0, result);
        }
    }
}
