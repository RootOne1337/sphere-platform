package com.sphereplatform.pilot.brqa;

import android.app.UiAutomation;
import android.graphics.Bitmap;
import android.os.SystemClock;
import android.view.InputDevice;
import android.view.MotionEvent;
import java.io.IOException;

/**
 * Test-only two-contact controller. No arbitrary coordinates, menu, rental or ignition.
 * Pause, stop, focus loss and timeout all release both pointers.
 */
final class Pedals {
    private static final int STICK = 0;
    private static final int PEDAL = 1;
    private static final int CX = 288;
    private static final int CY = 873;
    private final boolean[] held = new boolean[2];
    private final int[] ids = {0, 1};
    private final int[] order = {STICK, PEDAL};
    private final int[] ring = new int[ThrottleGuard.SIZE * ThrottleGuard.SIZE];
    private final ThrottleGuard throttle = new ThrottleGuard();
    private final int[] wheelPixels = new int[StickOrigin.SIZE * StickOrigin.SIZE];
    private int steeringFrames;
    private int centredFrames;
    private int newSticks;
    private boolean releaseError;
    private int suppressed;
    private final int[] x = {CX, 0};
    private final int[] y = {CY, 955};
    private long down;
    private long since;
    private int pedal;
    private final int[] argb = new int[150 * 120];
    final byte[] digits = new byte[80 * 40];

    private int light(Bitmap b, int left, int top, int w, int h) {
        b.getPixels(argb, 0, w, left, top, w, h);
        int n = 0;
        for (int i = 0; i < w*h; i++) {
            int c = argb[i];
            if ((c & 255) > 226 && (c >> 8 & 255) > 226 && (c >> 16 & 255) > 226) n++;
        }
        return n;
    }

    synchronized boolean checkGas(Bitmap b) {
        b.getPixels(ring, 0, ThrottleGuard.SIZE, ThrottleGuard.LEFT, ThrottleGuard.TOP,
                ThrottleGuard.SIZE, ThrottleGuard.SIZE);
        boolean active = ThrottleGuard.active(ring);
        throttle.observe(SystemClock.elapsedRealtime(), active);
        return active;
    }

    boolean fault() { return throttle.fault(); }
    boolean usedGas() { return throttle.used(); }
    boolean releaseError() { return releaseError; }
    int suppressed() { return suppressed; }
    int steeringFrames() { return steeringFrames; }
    int centredFrames() { return centredFrames; }
    int newSticks() { return newSticks; }
    int starts() { return throttle.starts(); }
    int dark() { return throttle.dark(); }
    long longestLit() { return throttle.longestLit(); }
    int relights() { return throttle.relights(); }
    int darkBeforeRelight() { return throttle.priorDark(); }
    long relitAfterMs() { return throttle.relitAfterMs(); }
    String faultType() { return throttle.faultType(); }

    synchronized void observe(Bitmap b) throws IOException {
        int gas = light(b,1764,900,54,104);
        int brake = light(b,1522,907,124,94);
        int wheel = light(b,1750,642,95,116);
        if (gas < 2250 || gas > 4720 || brake < 2880 || brake > 6300
                || wheel < 630 || wheel > 2240) throw new IOException("pedal_layout");
        checkGas(b);
        if (fault()) throw new IOException(usedGas() ? "gas_stuck" : "gas_already_on");
        if (held[STICK]) {
            int n = StickOrigin.SIZE;
            b.getPixels(wheelPixels, 0, n, CX - n/2, CY - n/2, n, n);
            steeringFrames++;
            if (StickOrigin.centred(wheelPixels)) centredFrames++;
        }
        b.getPixels(argb, 0, 80, 920, 930, 80, 40);
        int n = 0;
        for (int i = 0; i < digits.length; i++) {
            int c = argb[i];
            int a = ((c >> 16 & 255) * 77 + (c >> 8 & 255) * 150
                    + (c & 255) * 29 + 128) >> 8;
            digits[i] = (byte)a;
            if (a > 233) n++;
        }
        if (n < 90 || n > 1600) throw new IOException("no_gauge");
    }

    private int count() { return (held[0] ? 1 : 0) + (held[1] ? 1 : 0); }

    private void emit(UiAutomation ui, int action, int which) throws IOException {
        final int n = count();
        MotionEvent.PointerProperties[] props = new MotionEvent.PointerProperties[n];
        MotionEvent.PointerCoords[] coords = new MotionEvent.PointerCoords[n];
        for (int slot = 0, a = 0; slot < 2; slot++) {
            int i = order[slot];
            if (!held[i]) continue;
            MotionEvent.PointerProperties p = new MotionEvent.PointerProperties();
            p.id = ids[i];
            p.toolType = MotionEvent.TOOL_TYPE_FINGER;
            MotionEvent.PointerCoords c = new MotionEvent.PointerCoords();
            c.x = x[i]; c.y = y[i]; c.size = .1f;
            int kind = action & MotionEvent.ACTION_MASK;
            boolean up = kind == MotionEvent.ACTION_UP || kind == MotionEvent.ACTION_POINTER_UP;
            c.pressure = (up && which == i) || kind == MotionEvent.ACTION_CANCEL ? 0f : 1f;
            props[a] = p; coords[a] = c;
            if (i == which && (action == MotionEvent.ACTION_POINTER_DOWN
                    || action == MotionEvent.ACTION_POINTER_UP))
                action |= (a << MotionEvent.ACTION_POINTER_INDEX_SHIFT);
            a++;
        }
        MotionEvent ev = MotionEvent.obtain(down, SystemClock.uptimeMillis(), action, n,
            props, coords, 0, 0, 1, 1, 0, 0, InputDevice.SOURCE_TOUCHSCREEN, 0);
        try {
            if (!ui.injectInputEvent(ev, true)) throw new IOException("contact");
        } finally { ev.recycle(); }
    }

    private void press(UiAutomation ui, int i) throws IOException {
        if (held[i]) return;
        if (count() == 0) {
            down = SystemClock.uptimeMillis();
            order[0] = i;
            order[1] = 1-i;
            ids[i] = 0;
        } else {
            // Append the new contact. Preserve the active pointer's index and ID.
            order[0] = 1-i;
            order[1] = i;
            ids[i] = 1 - ids[1-i];
        }
        held[i] = true;
        emit(ui, count() == 1 ? MotionEvent.ACTION_DOWN : MotionEvent.ACTION_POINTER_DOWN, i);
    }

    private void lift(UiAutomation ui, int i) throws IOException {
        if (!held[i]) return;
        emit(ui, count() == 1 ? MotionEvent.ACTION_UP : MotionEvent.ACTION_POINTER_UP, i);
        held[i] = false;
        if (i == PEDAL) throttle.set(SystemClock.elapsedRealtime(), false);
    }

    void set(UiAutomation ui, int code, java.util.function.BooleanSupplier valid) throws IOException {
        int power = code < -500 ? -1 : (code > 500 ? 1 : 0);
        int steer = code - 1000 * power;
        if (Math.abs(steer) > 100) throw new IOException("ride_range");
        if (power > 0 && throttle.blockGas()) {
            suppressed++;
            power = 0;
        }
        if (!ContactOrder.valid(held[STICK], held[PEDAL], order[0] == PEDAL))
            throw new IOException("contact_order");
        // Finish the old gesture before a change of power. The pedal always
        // starts its own gesture and will receive a full ACTION_UP, including
        // when steering continues through the transition.
        if (ContactOrder.restartStick(held[STICK], pedal, power)) lift(ui, STICK);
        if (power != pedal) {
            lift(ui, PEDAL);
            pedal = 0;
            if (power != 0) {
                if (count() != 0) throw new IOException("contact_order");
                x[PEDAL] = power > 0 ? 1787 : 1582;
                throttle.set(SystemClock.elapsedRealtime(), power > 0);
                press(ui, PEDAL);
                since = SystemClock.elapsedRealtime();
                pedal = power;
            }
        }
        if (steer != 0) {
            if (!held[STICK]) {
                x[STICK] = CX;
                press(ui, STICK);
                // The in-game joystick sets its origin at the first displayed
                // position. Give DOWN its own sample before the initial MOVE.
                newSticks++;
                SystemClock.sleep(StickOrigin.DWELL_MS);
                if (!valid.getAsBoolean()) throw new IOException("stale_stick");
            }
            x[STICK] = CX + Math.round(steer * 1.80f);
            emit(ui, MotionEvent.ACTION_MOVE, -1);
        } else {
            lift(ui, STICK);
        }
        if (pedal != 0 && SystemClock.elapsedRealtime()-since > (pedal > 0 ? 840 : 475))
            throw new IOException("continuous_pedal");
    }

    synchronized void release(UiAutomation ui) {
        try {
            lift(ui, order[1]);
            lift(ui, order[0]);
        } catch (Exception e) {
            releaseError = true;
            try { if (count() > 0) emit(ui, MotionEvent.ACTION_CANCEL, -1); }
            catch (Exception ignored) { /* Session closed. */ }
        } finally {
            throttle.set(SystemClock.elapsedRealtime(), false);
            held[0] = held[1] = false;
            pedal = 0;
        }
    }
}
