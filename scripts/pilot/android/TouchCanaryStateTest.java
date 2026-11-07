package com.sphereplatform.audit.touchinput;

import android.view.MotionEvent;

/** Standalone JVM check. No Android runtime or device is needed. */
public final class TouchCanaryStateTest {
    private static void check(boolean result) {
        if (!result) throw new AssertionError("unexpected touch canary state");
    }

    private static void edge(TouchCanaryActivity.ContactState state, int action, int index, int expected, int... ids) {
        check(state.apply(action, index, ids));
        check(state.activeMask == expected);
    }

    public static void main(String[] args) {
        check(TouchCanaryActivity.validNonce("0123456789abcdef0123456789abcdef"));
        check(!TouchCanaryActivity.validNonce(null));
        check(!TouchCanaryActivity.validNonce("0123456789ABCDEF0123456789ABCDEF"));
        check(!TouchCanaryActivity.validNonce("0123456789abcdef0123456789abcdef\n"));

        TouchCanaryActivity.ContactState state = new TouchCanaryActivity.ContactState();
        edge(state, MotionEvent.ACTION_DOWN, 0, 1, 0);
        edge(state, MotionEvent.ACTION_POINTER_DOWN, 1, 3, 0, 1);
        edge(state, MotionEvent.ACTION_MOVE, 0, 3, 1, 0);
        check(!state.apply(MotionEvent.ACTION_POINTER_UP, 2, new int[]{0, 1}));
        check(!state.apply(MotionEvent.ACTION_MOVE, 0, new int[]{0, 0}));
        check(!state.apply(MotionEvent.ACTION_UP, 0, new int[]{1}));
        edge(state, MotionEvent.ACTION_POINTER_UP, 0, 2, 0, 1);
        edge(state, MotionEvent.ACTION_MOVE, 0, 2, 1);
        edge(state, MotionEvent.ACTION_UP, 0, 0, 1);

        edge(state, MotionEvent.ACTION_DOWN, 0, 1, 0);
        edge(state, MotionEvent.ACTION_POINTER_DOWN, 0, 5, 2, 0);
        edge(state, MotionEvent.ACTION_POINTER_DOWN, 2, 7, 2, 0, 1);
        check(!state.apply(MotionEvent.ACTION_POINTER_DOWN, 3, new int[]{2, 0, 1, 3}));
        check(!state.apply(MotionEvent.ACTION_CANCEL, 0, new int[]{2, 0}));
        edge(state, MotionEvent.ACTION_CANCEL, 0, 0, 2, 0, 1);
        check(state.peakPointerCount == 3);
        check(!state.apply(MotionEvent.ACTION_UP, 0, new int[]{1}));
        edge(state, MotionEvent.ACTION_DOWN, 0, 1, 0);
        edge(state, MotionEvent.ACTION_UP, 0, 0, 0);
        System.out.println("Touch canary state checks passed");
    }
}
