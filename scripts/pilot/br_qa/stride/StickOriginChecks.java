package com.sphereplatform.pilot.brqa;

/** JVM-only checks for native-size, translated and truncated digital controls. */
public final class StickOriginChecks {
    private static void test(int dx, int thickness, int limit, boolean expected) {
        int n = StickOrigin.SIZE;
        int[] pixels = new int[n * n];
        for (int i = 0; i < pixels.length; i++) {
            int x = i % n - n / 2;
            int y = i / n - n / 2;
            boolean bright = Math.abs(Math.hypot(x - dx, y) - 137) <= thickness && y < limit;
            if (Math.hypot(x + 78, y) < 31) bright = true;
            pixels[i] = bright ? 0xffeeeeee : 0xff606060;
        }
        if (StickOrigin.centred(pixels) != expected) throw new AssertionError("wheel origin");
    }

    public static void main(String[] args) {
        test(0, 1, 150, true);
        test(-2, 1, 150, true);
        test(-33, 2, 150, false);
        test(-109, 2, 150, false);
        test(32, 2, 150, false);
        test(0, 2, 12, false);
        test(0, 18, 150, false);
        System.out.println("stick origin checks=7 ok");
    }
}
