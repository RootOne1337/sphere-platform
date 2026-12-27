package com.sphereplatform.pilot.brqa;

/**
 * Test-only feedback from the accelerator ring on a native 1920 x 1080 screenshot.
 * A delivered pointer UP alone is not proof that the game released the pedal.
 */
final class ThrottleGuard {
    static final int SIZE = 173;
    static final int LEFT = 1705;
    static final int TOP = 865;
    private static final long GRACE_MS = 260;
    private long offAt = -1;
    private int positive;
    private boolean lit;
    private boolean commanded;
    private boolean used;
    private boolean stuck;
    // Counts describe the QA commands and the first native dark sample after
    // release. They never authorize a gesture or override the trip threshold.
    private int starts;
    private int dark;
    private long longestLit;
    private boolean awaitingDark;
    // The first dark frame and any later uncommanded activation are
    // different observations. Keep both even if a trip terminates the trace.
    private int relights;
    private long relitAt = -1;
    private int darkRun;
    private int priorDark;
    private boolean relitEpisode;
    private boolean faultRelit;

    static boolean active(int[] crop) {
        if (crop.length != SIZE * SIZE) throw new IllegalArgumentException("ring_size");
        int tl = 0, tr = 0, bl = 0, br = 0;
        for (int i = 0; i < crop.length; i++) {
            int x = i % SIZE - 86;
            int y = i / SIZE - 86;
            int d = x * x + y * y;
            if (d < 81 * 81 || d > 85 * 85) continue;
            int c = crop[i];
            int g = (c >>> 8) & 255;
            if (g <= 95 || g - (c & 255) <= 12 || g - ((c >>> 16) & 255) <= 15) continue;
            if (y < 0) {
                if (x < 0) tl++; else tr++;
            } else {
                if (x < 0) bl++; else br++;
            }
        }
        return tl >= 75 && tr >= 75 && bl >= 75 && br >= 75 && tl + tr + bl + br >= 520;
    }

    void set(long now, boolean gas) {
        if (commanded == gas) return;
        commanded = gas;
        darkRun = 0;
        relitEpisode = false;
        if (gas) {
            used = true;
            starts++;
        }
        awaitingDark = !gas;
        offAt = gas ? -1 : now;
        positive = 0;
    }

    void observe(long now, boolean green) {
        if (used && !commanded && offAt >= 0) {
            if (!green) {
                if (darkRun < Integer.MAX_VALUE) darkRun++;
                relitEpisode = false;
            } else if (!lit && darkRun > 0) {
                relights++;
                relitAt = Math.max(0, now - offAt);
                priorDark = darkRun;
                relitEpisode = true;
                darkRun = 0;
            }
        }
        lit = green;
        if (awaitingDark) {
            if (green) longestLit = Math.max(longestLit, now - offAt);
            else { dark++; awaitingDark = false; }
        }
        if (commanded || !green) {
            positive = 0;
            return;
        }
        if (offAt < 0) offAt = now;
        if (++positive >= 2 && now - offAt >= GRACE_MS) {
            if (!stuck) faultRelit = relitEpisode;
            stuck = true;
        }
    }

    boolean blockGas() { return stuck || (lit && !commanded); }
    boolean fault() { return stuck; }
    boolean used() { return used; }
    int starts() { return starts; }
    int dark() { return dark; }
    long longestLit() { return longestLit; }
    int relights() { return relights; }
    int priorDark() { return priorDark; }
    long relitAfterMs() { return Math.max(0, relitAt); }
    String faultType() {
        if (!stuck) return "none";
        if (!used) return "initial";
        return faultRelit ? "relit" : "tail";
    }
}
