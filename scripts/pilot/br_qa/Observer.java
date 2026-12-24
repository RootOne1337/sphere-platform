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
 * Test-only, manually invoked observer of a single version of the foreground game.
 * No input dispatch, services, permissions, saved images, identity data or network.
 */
@SuppressWarnings("deprecation")
public final class Observer extends Instrumentation {
    private static final String GAME = "com.br.top";

    @Override public void onCreate(Bundle args) {
        super.onCreate(args);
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
        long limit=SystemClock.elapsedRealtime()+650;
        do {
            AccessibilityNodeInfo root=ui.getRootInActiveWindow();
            if (root!=null) {
                try { return GAME.contentEquals(String.valueOf(root.getPackageName())); }
                finally { root.recycle(); }
            }
            SystemClock.sleep(35);
        } while (SystemClock.elapsedRealtime()<limit);
        return false;
    }

    private static String sample(UiAutomation ui, ScreenBank bank) {
        if (!gameFocused(ui)) return "wrong_window";
        Bitmap bitmap=ui.takeScreenshot();
        if (bitmap == null) return "no_frame";
        try {
            if (bitmap.getWidth()!=1920 || bitmap.getHeight()!=1080)
                return "wrong_resolution";
            if (!gameFocused(ui)) return "wrong_window";
            return bank.classify((x,y,w,h,dst) -> {
                bitmap.getPixels(dst,0,w,x,y,w,h);
                for (int j=0;j<w*h;j++) {
                    int c=dst[j];
                    dst[j]=((c>>16 & 255)*77+(c>>8 & 255)*150+(c & 255)*29+128)>>8;
                }
            });
        } finally {
            bitmap.recycle();
        }
    }

    @Override public void onStart() {
        Bundle result=new Bundle();
        long t0=SystemClock.elapsedRealtime();
        String state="unverified";
        try {
            PackageInfo info=getContext().getPackageManager().getPackageInfo(GAME,0);
            if (info.versionCode!=1641 || !"16.124.0".equals(info.versionName)) {
                state="wrong_build";
            } else {
                ScreenBank bank;
                try (BufferedInputStream src=new BufferedInputStream(
                        getContext().getAssets().open("samples.brv"))) {
                    bank=new ScreenBank(src);
                }
                UiAutomation ui=getUiAutomation(UiAutomation.FLAG_DONT_SUPPRESS_ACCESSIBILITY_SERVICES);
                if (!ready(ui)) {
                    state="wrong_window";
                    return;
                }
                long begin=SystemClock.elapsedRealtime();
                String first=sample(ui,bank);
                long end=SystemClock.elapsedRealtime();
                if (first.startsWith("spawn_") && !"spawn_scrolled".equals(first)) {
                    // LDPlayer's short system toast can cover the bottom button.
                    // Wait once. Always require two fresh, unobscured frames.
                    SystemClock.sleep(2220);
                    first=sample(ui,bank);
                }
                SystemClock.sleep(175);
                String second=sample(ui,bank);
                state=first.equals(second) ? second : "unstable";
                result.putLong("first_frame_ms",end-begin);
            }
        } catch (Exception ignored) {
            state="observer_error";
        } finally {
            result.putString("br_screen","["+state+"]");
            result.putLong("observer_ms",SystemClock.elapsedRealtime()-t0);
            finish(0,result);
        }
    }
}
