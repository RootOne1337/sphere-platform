# Faggio: native lighting, headlights and bounded video capture

Evidence collected on Windows, 2026-11-09 Asia/Yekaterinburg. This extends the [browser lab audit](../2026-11-08/GTA-SA-BROWSER-ROUTE-LAB.md). It does not change the preferred `skuter1` geometry or install a production control policy.

## Reproducible scene conditions

The public solo viewer rejected `/settime` and `/setweather`. Its native rendering code derives an automatically advancing game clock from wall time. Comparing runs made several minutes apart therefore did not fix either scene time or weather.

The isolated lab now intercepts one inspected renderer chunk in its own headless browser context. Only the day/weather getters and a read-only vehicle-light diagnostic are changed. Native geometry, textures, timecycle, fog, shadows, camera and vehicle physics remain in use. The inspected chunk is `1159.addb215db3e90bbb.js`, SHA-256 `a3a47661e4212c67efe03ae6d2a79bd96ffa29db20cd4370ce8a2e2afe871241`. A different hash or changed getter layout rejects the experiment. The vendor JavaScript is retained only in the ignored local pilot directory.

Capture scenarios can request `conditions: {"hour": 12, "weatherId": 0, "headlights": false}`. The clock remains at that minute. Supported test weather IDs are 0 and 9: clear Los Santos and foggy San Fierro in the [primary weather reference](https://open.mp/docs/scripting/resources/weatherid). The receipt records requested conditions, source and patched code hashes, and actual initial/final weather and light states. This is a lab rendering adapter, not an API dependency for navigation in another game.

Native nightfall can switch the headlight on after a light toggle. The adapter therefore waits for the four-second weather transition, then applies the ordinary `L` control if needed and verifies the resulting state. A regression reproduces this ordering failure. HUD and viewer hints are hidden before video capture; the scooter and road remain visible.

## Actual same-viewpoint measurements

`runs/native-conditions-matrix-v1` contains eight native-rendered screenshots with identical rounded camera positions and directions, checked scene settings, image hashes and `matching.json`. This is a second automatic run after the six-case exploratory probe. It is not synthetic image relighting.

The matcher reuses canonical RootSIFT extraction, exact L2 matching with a 0.75 ratio, and homography RANSAC at 3 px with seed 17. All images are center-cropped at the same aspect ratio to 960×540. Only the bottom 70 pixels, containing the rider, are excluded in every case. The day/clear/headlight-off reference contains 1,907 features.

| Query against day / clear / light off | Ratio pairs | Homography inliers |
| --- | ---: | ---: |
| 23:00 / clear / off | 961 | 855 |
| 12:00 / fog / off | 1,253 | 1,233 |
| 23:00 / fog / off | 630 | 598 |
| 12:00 / clear / on | 1,567 | 1,563 |
| 23:00 / clear / on | 813 | 775 |
| 12:00 / fog / on | 1,199 | 1,175 |
| 23:00 / fog / on | 660 | 615 |

Direct headlight-off/on comparisons produced 1,231 inliers at night in clear weather, 1,307 in daylight fog, and 658 in night fog. Thus lighting and headlights did not eliminate image correspondences at this viewpoint. These are 2D image matches, not 3D landmark associations, PnP poses, measured route progress, or vehicle navigation acceptance. They do not establish why `skuter1` reported zero supports in Black Russia.

![Native clear/fog day/night and headlight comparisons](assets/gta-native-lighting-headlights.png)

Reproduce the full eight-case acquisition and comparison with the inspected local renderer cache:

```powershell
python -m scripts.pilot.browser_route_lab.check_lighting --renderer .local-pilot/gta-sa-textured-assets-20261107-v1/browser-lab/public-world-client-20261109.js --output .local-pilot/native-conditions-new
```

## Vehicle reference capture and remaining failures

`teach_faggio.py` records first-person Faggio footage through actual driving keys. Its teacher explicitly uses rounded map coordinates and native vehicle heading/speed. These oracle signals are for generating reference video; they are not fed into the image matcher or claimed as visual autonomy. Forward is kept held while steering changes. An initial heading check rejects reversed body/camera conventions before throttle. A stalled teacher releases controls instead of recording minutes of stationary throttle.

`runs/faggio-east-beach-teacher-v1` saved 67.143 s / 1,602 frames with headlights on and uncontrolled natural lighting. Reconstruction failed `camera_quality_gate_failed`; the selected candidate had 12/239 cameras and 436 points. The diagnostic geometry was not admitted. `runs/faggio-day-clear-off-teacher-v5` saved 67.039 s / 1,606 frames at fixed 12:00, weather 0, headlights off, progressing 624.94 map units along the coordinate-assisted reference with several turns. Its recording is not a successful autonomous replay.

The first longer teacher run stopped after 81.757 s / 1,956 frames against a native lamppost near `(2775,-1978)`. The reference path was moved away from that pole before retry. This is a correction to the teaching script, not an implemented obstacle-avoidance policy. A separate reconstruction attempt was refused with `commit_headroom_low`: 12.29 GB physical RAM available, 84.18 GB committed out of 93.49 GB, just over the 90% commit threshold. Completed browser probes were closed; subsequent heavy capture and reconstruction work is serialized. The threshold was not disabled.

## Capture size and processing bounds

Lab capture/follow scenarios now allow up to 360 seconds, with at most 375 seconds of media including finalization, 9,024 indexed frames, 224 MiB H.264 and an 8 MiB receipt. Encoded chunks are drained during capture; the browser transfer queue is capped at 24 MiB. The adapter parses and hashes H.264 incrementally instead of retaining and joining multiple complete video copies. A recording truncated before its last control stage is rejected.

`split_capture.py` cuts the original bitstream at seekable SPS/PPS/IDR packets, preserving per-frame timestamps, video hashes, parent frame indices and overlapping source intervals. The five-minute partition test covers all 7,201 synthetic timestamps with five windows and at least ten seconds of overlap. On the existing real minute recording, a 30-second window / 5-second overlap produced independently decoded segments of 714, 716 and 386 frames without re-encoding. This is input partitioning only: multi-map handoff and a five-minute visual vehicle replay are not implemented or accepted by this evidence. The flight follower now rejects Faggio recordings rather than treating flight control as scooter driving.

Validation: 147 tests and 23 subtests passed in the focused capture, browser following, HTTP replay, source freshness/provenance, lighting and teaching suites. One pre-existing FastAPI deprecation warning remains.
