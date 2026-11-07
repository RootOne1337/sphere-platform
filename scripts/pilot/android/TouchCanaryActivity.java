package com.sphereplatform.audit.touchinput;

import android.app.Activity;
import android.os.Bundle;
import android.os.SystemClock;
import android.util.AtomicFile;
import android.view.MotionEvent;
import android.view.View;
import android.widget.TextView;
import org.json.JSONArray;
import org.json.JSONException;
import org.json.JSONObject;
import java.io.File;
import java.io.FileOutputStream;
import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.util.ArrayDeque;

/** Disposable receiver proving View delivery independently of injector acknowledgements. */
public final class TouchCanaryActivity extends Activity {
    private static final String MULTI_TOUCH_NONCE = "multiTouchNonce";
    private static final int MAX_EVENTS = 32;
    private int down, move, up, cancel;
    private long firstDownAt, lastMoveAt, terminalAt;
    private float x, y;
    private TextView label;
    private String nonce;
    private long startedAt;
    private AtomicFile multiTouchFile;
    private final ContactState contacts = new ContactState();
    private final ArrayDeque<JSONObject> events = new ArrayDeque<>(MAX_EVENTS);
    private int totalEvents, invalidEvents;

    @Override public void onCreate(Bundle saved) {
        super.onCreate(saved);
        if (getIntent().hasExtra(MULTI_TOUCH_NONCE)) {
            nonce = getIntent().getStringExtra(MULTI_TOUCH_NONCE);
            if (!validNonce(nonce)) { finish(); return; }
            startedAt = SystemClock.uptimeMillis();
            multiTouchFile = new AtomicFile(new File(getFilesDir(), "latest-multitouch.json"));
        }
        label = new TextView(this);
        label.setTextSize(22);
        label.setTextColor(0xffe2e8f0);
        label.setBackgroundColor(0xff0f172a);
        label.setPadding(24, 24, 24, 24);
        label.setOnTouchListener((View view, MotionEvent event) -> {
            if (multiTouchFile != null) { recordMultiTouch(event); return true; }
            switch (event.getActionMasked()) {
                case MotionEvent.ACTION_DOWN: down++; firstDownAt = SystemClock.uptimeMillis(); break;
                case MotionEvent.ACTION_MOVE: move++; lastMoveAt = SystemClock.uptimeMillis(); break;
                case MotionEvent.ACTION_UP: up++; terminalAt = SystemClock.uptimeMillis(); break;
                case MotionEvent.ACTION_CANCEL: cancel++; terminalAt = SystemClock.uptimeMillis(); break;
                default: return true;
            }
            x = event.getX(); y = event.getY(); persist(); return true;
        });
        setContentView(label);
        if (multiTouchFile != null) persistMultiTouch();
        else persist();
    }

    static boolean validNonce(String value) {
        return value != null && value.length() == 32 && value.matches("[a-f0-9]{32}");
    }

    private void recordMultiTouch(MotionEvent event) {
        long receivedAt = SystemClock.uptimeMillis();
        int action = event.getActionMasked(), index = event.getActionIndex(), count = event.getPointerCount();
        int[] ids = new int[Math.min(count, ContactState.MAX_POINTERS)];
        try {
            JSONArray pointers = new JSONArray();
            boolean valid = count == ids.length;
            for (int i = 0; i < ids.length; i++) {
                ids[i] = event.getPointerId(i);
                float px = event.getX(i), py = event.getY(i);
                valid &= Float.isFinite(px) && Float.isFinite(py);
                pointers.put(new JSONObject().put("id", ids[i])
                        .put("x", Float.isFinite(px) ? (Object) px : JSONObject.NULL)
                        .put("y", Float.isFinite(py) ? (Object) py : JSONObject.NULL));
            }
            valid = valid && contacts.apply(action, index, ids);
            if (!valid) invalidEvents++;
            JSONObject row = new JSONObject().put("ordinal", ++totalEvents)
                    .put("action", action).put("actionIndex", index).put("pointerCount", count)
                    .put("pointers", pointers).put("downTimeUptimeMs", event.getDownTime())
                    .put("eventTimeUptimeMs", event.getEventTime()).put("receivedUptimeMs", receivedAt)
                    .put("valid", valid);
            if (events.size() == MAX_EVENTS) events.removeFirst();
            events.addLast(row);
            persistMultiTouch();
        } catch (JSONException failure) { throw new IllegalStateException("canary_state_unavailable", failure); }
    }

    private void persistMultiTouch() {
        FileOutputStream file = null;
        try {
            JSONArray activeIds = new JSONArray();
            for (int id = 0; id < Integer.SIZE; id++) {
                if ((contacts.activeMask & (1 << id)) != 0) activeIds.put(id);
            }
            label.setText("Sphere · multi-touch canary\nEVENTS " + totalEvents + "   ACTIVE " + activeIds);
            JSONObject state = new JSONObject().put("nonce", nonce).put("startedUptimeMs", startedAt)
                    .put("activeIds", activeIds).put("peakPointerCount", contacts.peakPointerCount)
                    .put("totalEvents", totalEvents).put("invalidEvents", invalidEvents)
                    .put("droppedEvents", totalEvents - events.size()).put("events", new JSONArray(events));
            file = multiTouchFile.startWrite();
            file.write(state.toString().getBytes(StandardCharsets.UTF_8));
            multiTouchFile.finishWrite(file);
        } catch (JSONException | IOException failure) {
            if (file != null) multiTouchFile.failWrite(file);
            throw new IllegalStateException("canary_state_unavailable", failure);
        }
    }

    static final class ContactState {
        static final int MAX_POINTERS = 3;
        int activeMask, peakPointerCount;

        boolean apply(int action, int index, int[] ids) {
            if (ids.length < 1 || ids.length > MAX_POINTERS || index < 0 || index >= ids.length) return false;
            int observed = 0;
            for (int id : ids) {
                if (id < 0 || id >= Integer.SIZE || (observed & (1 << id)) != 0) return false;
                observed |= 1 << id;
            }
            int changed = 1 << ids[index];
            switch (action) {
                case MotionEvent.ACTION_DOWN:
                    if (activeMask != 0 || ids.length != 1) return false;
                    activeMask = observed;
                    break;
                case MotionEvent.ACTION_POINTER_DOWN:
                    if (activeMask == 0 || (activeMask & changed) != 0 || (observed ^ changed) != activeMask) return false;
                    activeMask = observed;
                    break;
                case MotionEvent.ACTION_POINTER_UP:
                    if (observed != activeMask || ids.length < 2) return false;
                    activeMask ^= changed;
                    break;
                case MotionEvent.ACTION_UP:
                    if (observed != activeMask || ids.length != 1) return false;
                    activeMask = 0;
                    break;
                case MotionEvent.ACTION_CANCEL:
                    if (observed != activeMask) return false;
                    activeMask = 0;
                    break;
                case MotionEvent.ACTION_MOVE:
                    if (observed != activeMask) return false;
                    break;
                default:
                    return false;
            }
            peakPointerCount = Math.max(peakPointerCount, ids.length);
            return true;
        }
    }

    private void persist() {
        label.setText("Sphere · continuous touch canary\nDOWN " + down + "   MOVE " + move
                + "   UP " + up + "   CANCEL " + cancel + "\nx " + x + "   y " + y);
        try {
            JSONObject state = new JSONObject();
            state.put("down", down); state.put("move", move); state.put("up", up); state.put("cancel", cancel);
            state.put("firstDownUptimeMs", firstDownAt); state.put("lastMoveUptimeMs", lastMoveAt);
            state.put("terminalUptimeMs", terminalAt); state.put("x", x); state.put("y", y);
            // One overwritten, <1 KiB fixture. No captured screen, private app data or growing event log.
            try (FileOutputStream file = openFileOutput("latest.json", MODE_PRIVATE)) {
                file.write(state.toString().getBytes("UTF-8"));
            }
        } catch (Exception failure) { throw new IllegalStateException("canary_state_unavailable"); }
    }
}
