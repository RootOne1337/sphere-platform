package com.sphereplatform.pilot.brqa;

/**
 * Test-only observation of the joystick circle at the requested neutral point.
 * The white thumb may be displaced even if the whole control moved with it.
 * Count support on an annulus independently of the thumb. No input decisions.
 */
final class StickOrigin {
    static final int SIZE = 302;
    static final int DWELL_MS = 72;
    private static final int N = 36;
    private static final int[][] INDEX = new int[N][17];

    static {
        for (int i = 0; i < N; i++) {
            double angle = 2 * Math.PI * (i + 0.25) / N;
            for (int j = 0; j < 17; j++) {
                int x = SIZE / 2 + (int) Math.round((129 + j) * Math.cos(angle));
                int y = SIZE / 2 + (int) Math.round((129 + j) * Math.sin(angle));
                INDEX[i][j] = y * SIZE + x;
            }
        }
    }

    static boolean centred(int[] pixels) {
        if (pixels.length != SIZE * SIZE) throw new IllegalArgumentException("stick_crop");
        int support = 0;
        for (int i = 0; i < N; i++) {
            int edge = 0;
            int adjacent = 0;
            for (int j = 0; j < 17; j++) {
                int rgb = pixels[INDEX[i][j]];
                int luma = (77 * (rgb >> 16 & 255) + 150 * (rgb >> 8 & 255)
                        + 29 * (rgb & 255)) >> 8;
                if (5 <= j && j <= 10) edge = Math.max(edge, luma);
                if (j < 3 || j >= 14) adjacent = Math.max(adjacent, luma);
            }
            if (edge > adjacent + 33) support++;
        }
        return support >= 26;
    }
}
