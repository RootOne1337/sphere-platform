package com.sphereplatform.pilot.brqa;

import android.app.Instrumentation;
import android.app.UiAutomation;
import android.content.pm.PackageInfo;
import android.graphics.Bitmap;
import android.os.Bundle;
import android.os.SystemClock;
import android.view.accessibility.AccessibilityNodeInfo;
import java.io.BufferedInputStream;

/**
 * Test-only, manually invoked observer of a single version of the foreground game. No input
 * dispatch, services, permissions, saved images, identity data or network.
 */
@SuppressWarnings("deprecation")
public final class Observer extends Instrumentation {
    private static final String GAME = "com.br.top";

    private boolean locateMap;

    private static final class Sample {
        String state;
        MapLocator.Estimate estimate;

        Sample(String state) {
            this.state = state;
        }
    }

    @Override
    public void onCreate(Bundle args) {
        super.onCreate(args);
        locateMap = args != null && "map".equals(args.getString("mode"));
        start();
    }

    private static boolean gameFocused(UiAutomation ui) {
        AccessibilityNodeInfo active = ui.getRootInActiveWindow();
        if (active == null) return false;
        try {
            return GAME.contentEquals(String.valueOf(active.getPackageName()));
        } finally {
            active.recycle();
        }
    }

    private static boolean ready(UiAutomation ui) {
        // Binding UiAutomation and delivering the current root are asynchronous.
        // Wait just for a missing root. Another package ends this check immediately.
        long limit = SystemClock.elapsedRealtime() + 650;
        do {
            AccessibilityNodeInfo root = ui.getRootInActiveWindow();
            if (root != null) {
                try {
                    return GAME.contentEquals(String.valueOf(root.getPackageName()));
                } finally {
                    root.recycle();
                }
            }
            SystemClock.sleep(35);
        } while (SystemClock.elapsedRealtime() < limit);
        return false;
    }

    private static Sample sample(UiAutomation ui, ScreenBank bank, MapLocator locator) {
        if (!gameFocused(ui)) return new Sample("wrong_window");
        Bitmap bitmap = ui.takeScreenshot();
        if (bitmap == null) return new Sample("no_frame");
        try {
            if (bitmap.getWidth() != 1920 || bitmap.getHeight() != 1080)
                return new Sample("wrong_resolution");
            if (!gameFocused(ui)) return new Sample("wrong_window");
            String state =
                    bank.classify(
                            (x, y, w, h, dst) -> {
                                bitmap.getPixels(dst, 0, w, x, y, w, h);
                                for (int j = 0; j < w * h; j++) {
                                    int c = dst[j];
                                    dst[j] =
                                            ((c >> 16 & 255) * 77
                                                            + (c >> 8 & 255) * 150
                                                            + (c & 255) * 29
                                                            + 128)
                                                    >> 8;
                                }
                            });
            Sample s = new Sample(state);
            if (locator != null && state.equals("map")) {
                s.estimate =
                        locator.locate(
                                (y, h, argb) -> bitmap.getPixels(argb, 0, 1920, 0, y, 1920, h));
            }
            return s;
        } finally {
            bitmap.recycle();
        }
    }

    @Override
    public void onStart() {
        Bundle result = new Bundle();
        long t0 = SystemClock.elapsedRealtime();
        String state = "unverified";
        try {
            PackageInfo info = getContext().getPackageManager().getPackageInfo(GAME, 0);
            if (info.versionCode != 1641 || !"16.124.0".equals(info.versionName)) {
                state = "wrong_build";
            } else {
                ScreenBank bank;
                try (BufferedInputStream src =
                        new BufferedInputStream(getContext().getAssets().open("samples.brv"))) {
                    bank = new ScreenBank(src);
                }
                UiAutomation ui =
                        getUiAutomation(UiAutomation.FLAG_DONT_SUPPRESS_ACCESSIBILITY_SERVICES);
                if (!ready(ui)) {
                    state = "wrong_window";
                    return;
                }
                MapLocator locator = null;
                if (locateMap) {
                    try (BufferedInputStream src =
                            new BufferedInputStream(
                                    getContext().getAssets().open("locations.brm"))) {
                        locator = new MapLocator(src);
                    }
                }
                long begin = SystemClock.elapsedRealtime();
                Sample first = sample(ui, bank, locator);
                long end = SystemClock.elapsedRealtime();
                if (first.state.startsWith("spawn_") && !"spawn_scrolled".equals(first.state)) {
                    // LDPlayer's short system toast can cover the bottom button.
                    // Wait once. Always require two fresh, unobscured frames.
                    SystemClock.sleep(2220);
                    first = sample(ui, bank, locator);
                }
                SystemClock.sleep(175);
                Sample second = sample(ui, bank, locator);
                state = first.state.equals(second.state) ? second.state : "unstable";
                if (locateMap && state.equals("map")) {
                    if (first.estimate != null
                            && first.estimate.agrees(second.estimate)
                            && gameFocused(ui)) {
                        result.putString("br_xy", second.estimate.report());
                        result.putInt(
                                "br_types", Math.min(first.estimate.types, second.estimate.types));
                        state = "map_estimate";
                    } else {
                        state = "unverified_map";
                    }
                }
                result.putLong("first_frame_ms", end - begin);
            }
        } catch (Exception ignored) {
            state = "observer_error";
        } finally {
            result.putString("br_screen", "[" + state + "]");
            result.putLong("observer_ms", SystemClock.elapsedRealtime() - t0);
            finish(0, result);
        }
    }
}
