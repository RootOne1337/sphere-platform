# Faggio: native lighting, headlights and bounded video capture

Evidence collected on Windows, 2026-11-09 Asia/Yekaterinburg. This extends the [browser lab audit](../2026-11-08/GTA-SA-BROWSER-ROUTE-LAB.md). It does not change the preferred `skuter1` geometry or install a production control policy.

## Reproducible scene conditions

The public solo viewer rejected `/settime` and `/setweather`. Its native rendering code derives an automatically advancing game clock from wall time. Comparing runs made several minutes apart therefore did not fix either scene time or weather.

The isolated lab intercepts one inspected renderer chunk in its own headless browser context. The renderer still handles geometry, textures, timecycle, fog, shadows, camera and vehicle physics. The lab patches the day/weather getters and adds a read-only vehicle-light diagnostic. The original eight-case run used `1159.addb215db3e90bbb.js` with SHA-256 `a3a47661e4212c67efe03ae6d2a79bd96ffa29db20cd4370ce8a2e2afe871241`. The site replaced it during the repeat and the first attempt stopped before recording. The inspected replacement `7812.aad4caa9bf7d272d.js` with SHA-256 `90f59148876653f2b4a58d81def940fc5d26f203092088135a589598bf6837d2` is pinned independently. The vendor files stay in the ignored local pilot directory.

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

The eastward correction in `faggio-five-minute-day-clear-off-v2` was wrong: the last decoded frame shows the scooter on the sidewalk near `(2778,-1916)`, before losing its mounted vehicle around 66 s. That interrupted `.part` file is not an accepted capture. The next teaching path moves west toward the road at `x=2770`; it requires another actual drive before acceptance.

The isolated `faggio-day-clear-off-teacher-v5-reconstruction-v3` first pass restored 147/222 cameras, 14,191 points and 0.706 px mean reprojection error, starting at 23.752 s. The coverage and endpoint checks rejected it. The experimental global fused recovery subsequently failed with native exit code `3221226505` after 174.937 s during iterative retriangulation. It sampled a peak process allocation of 702,922,752 bytes. The native exit's underlying cause remains unverified.

The learned fallback registered **222/222 cameras** and **15,927 points** at mean reprojection error **0.767 px**, covering 0–67.039 s. Preparation produced a 4,096-landmark runtime map. Same-video replay excluded its reference frames and returned 490 fresh localized poses across 507 responses. Source age p95 was 177 ms. A miss at 41.087 s triggered a wait, and localization recovered at 41.537 s. The walk planner stopped at 41.837 s when observed displacement was 0.2884 route units against a 0.2623 limit. Its heading check passed. This was playback of saved video with the walk planner.

The same eight stills were then queried against the daytime map via `check_lighting --frames <matrix> --navigation <attempt> --output <new-json>`. Clear night produced 79 verified PnP inliers with lights off and 67 with lights on. Day fog produced 92 and 82. Both night fog stills had zero admitted candidates despite 43 and 47 RANSAC inliers. The respective horizontal support spans were 84 and 81 px against the 96 px minimum. A gamma-0.6 query variant increased the span and yielded 46 and 48 inliers under the existing gate.

The same gamma variant failed on a separate recording. `faggio-night-fog-off-teacher-v8` contains 1,611 frames over 67.123 s at 23:00, fog 9 and headlights off, verified at both ends. The day map confirmed 2 of 336 sampled frames on the independent tape, both before 0.81 s. Gamma-0.6 confirmed 0 of 336. The exact same JPEG frames fed both variants at 5 Hz under a simulated source clock. Compute p95 was 154 ms and 196 ms respectively. Position and speed from the teacher were excluded from localization. This comparison includes separate driving and viewer builds as well as lighting. The gamma variant remains experimental.

The westward correction kept the scooter on the intended road at the former sidewalk location in `faggio-night-fog-off-teacher-v7`. It fell off during the subsequent turn, at about 73 s. The interrupted capture saved a screenshot, 1,768 indexed frames and a hashed 37,233,775-byte `.part` file with the original vehicle-loss reason. The adapter records a distinct incomplete receipt. It drains queued packets separately from awaiting the encoder and preserves the driving error if writing the report fails. The teacher attempts to release every held key even when one release fails.

The viewer uses a directed traffic road graph at `/game/world/roads.bin`. The downloaded graph is 1,329,204 bytes with CRC32 `ff08ddad` and SHA-256 `3e5bee197f05a4c2335889c1d065c9a5a9123b0b95d9224174da29471cdf7839`. Its 28,991 nodes, 59,620 links and lane data let the teacher generate a path through East Beach. `teach_faggio --roads <inspected-file>` uses that path and records the node and lane sequence in the lab receipt. The viewer applies `W` (accelerate), `S` (brake), `A`/`D` (steering) and `Space` (handbrake) through its Faggio physics. The earlier hand-drawn return section targeted a location about 57 units from the nearest graph node. The lane path is used for teaching only. Open.mp supports scripted NPC paths, and MTA exposes analog ped controls to Lua, in their own game runtimes. [Open.mp NPC paths](https://open.mp/docs/scripting/functions/NPC_MoveByPath) · [MTA Lua analog controls](https://wiki.multitheftauto.com/wiki/SetPedAnalogControlState).

The nominal traffic lane in `faggio-road-graph-day-v1` left too little clearance. The scooter hit a pole at the first turn, health dropped to 997 and the teacher stalled. The adjusted plan stays closer to the road center on narrow undivided streets and uses a lower speed at turns. The road teacher now rejects damage, prolonged stalling or a corridor exit. `faggio-road-graph-day-v2` recorded **123.029 s**, **2,947 frames** and **850.85 game units** of progress. Sampled native health stayed at **1000** and the maximum observed distance from the lane plan was **2.57 game units**. This is the vehicle physics result for a timed teaching run.

`faggio-road-graph-day-5min-v1` repeated the same route for **303.044 s** and **2,168.22 game units**, completing two loops and continuing into the third. It verified 12:00, clear weather and headlights off at both ends. Sampled health stayed at 1000 and the maximum observed lane deviation was 2.685 units. The full 168,119,197-byte H.264 file decoded to all 7,268 indexed frames at 960×540, with a maximum indexed gap of 151.316 ms. Its SHA-256 is `a851e5ac3523175626a4f31bdd8b31cb91d33f3646dc7d8c36511c221f8d47bc`.

The first 55 s of the separate `faggio-road-graph-day-v2` recording overlap the earlier daylight map. At fixed 5 Hz the baseline confirmed 235/275 frames, of which 196 completed within 250 ms of compute time. First timely pose was at 2.001 s and last at 54.822 s. The gamma variant confirmed 234/275 with 191 within the compute budget. This ran concurrently with the five-minute browser recording. Together with the night fog result, it establishes that the daylight map can recognize a separate daylight pass and that contrast adjustment did not fix the night fog pass. Five-minute visual navigation remains open.

```powershell
python -m scripts.pilot.browser_route_lab.teach_faggio --renderer <inspected-renderer> --roads <inspected-roads-bin> --output .local-pilot/east-beach-new --seconds 125 --hour 12 --weather 0
```

## Capture size and processing bounds

Lab capture/follow scenarios now allow up to 360 seconds, with at most 375 seconds of media including finalization, 9,024 indexed frames, 224 MiB H.264 and an 8 MiB receipt. Encoded chunks are drained during capture; the browser transfer queue is capped at 24 MiB. The adapter parses and hashes H.264 incrementally instead of retaining and joining multiple complete video copies. A recording truncated before its last control stage is rejected.

`split_capture.py` cuts the original bitstream at seekable SPS/PPS/IDR packets, preserving per-frame timestamps, video hashes, parent frame indices and overlapping source intervals. The five-minute partition test covers all 7,201 synthetic timestamps with five windows and at least ten seconds of overlap. On the existing real minute recording, a 30-second window / 5-second overlap produced independently decoded segments of 714, 716 and 386 frames without re-encoding. This is input partitioning only: multi-map handoff and a five-minute visual vehicle replay are not implemented or accepted by this evidence. The flight follower now rejects Faggio recordings rather than treating flight control as scooter driving.

The actual 303.044 s recording also split into five independently decoded windows: 0–69.97, 59.09–129.04, 118.43–188.42, 177.58–247.54 and 236.87–303.04 s (rounded). Minimum measured overlap was 10.611 s. The parent video's hash was unchanged after splitting.

Validation: 148 tests and 23 subtests passed in the focused capture, browser following, HTTP replay, source freshness/provenance, lighting and teaching suites. One pre-existing FastAPI deprecation warning remains.
