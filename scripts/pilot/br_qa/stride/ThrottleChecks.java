package com.sphereplatform.pilot.brqa;

import java.io.DataInputStream;
import java.io.EOFException;
import java.io.IOException;

/** JVM-only, excluded from the instrument. Optionally pipe native ARGB ring crops. */
public final class ThrottleChecks {
    private static void check(boolean value) {
        if (!value) throw new AssertionError("incorrect gas state");
    }

    public static void main(String[] args) throws IOException {
        ThrottleGuard ok = new ThrottleGuard();
        ok.observe(0, false);
        ok.set(20, true);
        ok.observe(180, true);
        check(!ok.blockGas());
        ok.set(210, false);
        ok.observe(324, true);
        check(ok.blockGas() && !ok.fault());
        ok.observe(470, false);
        check(!ok.blockGas() && !ok.fault() && ok.used());
        ok.observe(580, false);
        check(ok.starts() == 1 && ok.dark() == 1 && ok.longestLit() == 114);
        ok.set(600, true);
        ok.set(700, true);
        ok.set(793, false);
        ok.set(820, false);
        ok.observe(922, false);
        check(ok.starts() == 2 && ok.dark() == 2 && ok.longestLit() == 114);

        ThrottleGuard stuck = new ThrottleGuard();
        stuck.set(0, true);
        stuck.set(128, false);
        stuck.observe(235, true);
        stuck.observe(338, true);
        check(stuck.blockGas() && !stuck.fault());
        stuck.observe(452, true);
        check(stuck.fault());
        check(stuck.starts() == 1 && stuck.dark() == 0 && stuck.longestLit() == 324);
        stuck.observe(550, false);
        check(stuck.blockGas() && stuck.fault());

        ThrottleGuard pre = new ThrottleGuard();
        pre.observe(101, true);
        pre.observe(465, true);
        check(pre.fault() && !pre.used());
        check(pre.starts() == 0 && pre.dark() == 0 && pre.longestLit() == 0);

        if (args.length == 0) return;
        DataInputStream in = new DataInputStream(System.in);
        int[] rgb = new int[ThrottleGuard.SIZE * ThrottleGuard.SIZE];
        while (true) {
            try { rgb[0] = in.readInt(); } catch (EOFException done) { break; }
            for (int i = 1; i < rgb.length; i++) rgb[i] = in.readInt();
            System.out.print(ThrottleGuard.active(rgb) ? '1' : '0');
        }
    }
}
