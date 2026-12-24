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

    void observe(Bitmap b) throws IOException {
        int gas = light(b,1764,900,54,104);
        int brake = light(b,1522,907,124,94);
        int wheel = light(b,1750,642,95,116);
        if (gas < 2250 || gas > 4720 || brake < 2880 || brake > 6300
                || wheel < 630 || wheel > 2240) throw new IOException("pedal_layout");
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
        for (int i = 0, a = 0; i < 2; i++) {
            if (!held[i]) continue;
            MotionEvent.PointerProperties p = new MotionEvent.PointerProperties();
            p.id = i;
            p.toolType = MotionEvent.TOOL_TYPE_FINGER;
            MotionEvent.PointerCoords c = new MotionEvent.PointerCoords();
            c.x = x[i]; c.y = y[i]; c.pressure = 1; c.size = .1f;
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
        if (count() == 0) down = SystemClock.uptimeMillis();
        held[i] = true;
        emit(ui, count() == 1 ? MotionEvent.ACTION_DOWN : MotionEvent.ACTION_POINTER_DOWN, i);
    }

    private void lift(UiAutomation ui, int i) throws IOException {
        if (!held[i]) return;
        emit(ui, count() == 1 ? MotionEvent.ACTION_UP : MotionEvent.ACTION_POINTER_UP, i);
        held[i] = false;
    }

    void set(UiAutomation ui, int code) throws IOException {
        int power = code < -500 ? -1 : (code > 500 ? 1 : 0);
        int steer = code - 1000 * power;
        if (Math.abs(steer) > 100) throw new IOException("ride_range");
        if (power != pedal) {
            lift(ui, PEDAL);
            pedal = 0;
        }
        if (steer != 0) {
            if (!held[STICK]) {
                x[STICK] = CX;
                press(ui, STICK);
                SystemClock.sleep(12);
            }
            x[STICK] = CX + Math.round(steer * 1.80f);
            emit(ui, MotionEvent.ACTION_MOVE, -1);
        } else {
            lift(ui, STICK);
        }
        if (power != 0 && pedal == 0) {
            x[PEDAL] = power > 0 ? 1787 : 1582;
            press(ui, PEDAL);
            since = SystemClock.elapsedRealtime();
            pedal = power;
        }
        if (pedal != 0 && SystemClock.elapsedRealtime()-since > (pedal > 0 ? 840 : 475))
            throw new IOException("continuous_pedal");
    }

    void release(UiAutomation ui) {
        try {
            lift(ui, PEDAL);
            lift(ui, STICK);
        } catch (Exception e) {
            try { if (count() > 0) emit(ui, MotionEvent.ACTION_CANCEL, -1); }
            catch (Exception ignored) { /* Session closed. */ }
        } finally { held[0] = held[1] = false; pedal = 0; }
    }
}
