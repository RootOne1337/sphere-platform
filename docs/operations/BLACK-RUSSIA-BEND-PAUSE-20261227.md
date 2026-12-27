# A stopped scooter on a bend

Updated 2026-12-27. Foreground QA, with the local detector and wait mode enabled.

In a recorded departure a rider saw two people ahead. A planned turn would eventually have taken the scooter away from them. The instantaneous heading still pointed towards them. The controller coasted at 10 km/h, braked at 9 km/h, read zero and closed the trial. A turn of 31 degrees exceeded the normal straight-road pause limit.

## Decision

Keep the brake. At an independently measured zero after the first low-speed brake, allow a short stationary check when heading, previous steering, visual fix, lateral error and camera view agree. The check is confined to the observed portion of the bend. Its 3.95 second deadline never restarts. An interruption, change of pose, untrusted speed or loss of the road latch ends the trial.

All raw hazard boxes on the turning side and a central buffer on the other side can reset the clear interval. Five clear observations covering at least 620 ms are necessary. Both controls stay neutral on the qualifying observation. The next measurement must confirm a clear view before normal steering and pedal decisions can run. Remaining route, target speed, current hazard decisions and the Android watchdog still apply.

## Evidence

- Replayed the decision inputs from 176 recorded road sections with 31,930 frames. Of 69 obstacle endings, only one qualified for this extra neutral observation. It received zero throttle and zero steering at rest. There is no recorded continuation for that case.
- Synthetic left and right tests cover clearance, late re-entry, displacement, changed camera angle, a stale tick, a lost visual fit, an inferred speed and disabled wait mode.
- The full local Black Russia Python test set passed in this revision. A replay cannot show how a real player would move after the recorded stop. Record on-device resumption separately.

Run the focused checks with pytest on `tests/test_black_russia_bend_pause.py`, `tests/test_black_russia_scooter.py` and `tests/test_black_russia_clearance.py`. No personal captures or session information are included.
