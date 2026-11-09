# Faggio visual replay in clear daylight

The [five-minute reference](GTA-SA-FAGGIO-CONDITIONS.md#vehicle-reference-capture-and-remaining-failures) contains 7,268 frames over 303.044 seconds at 12:00, clear weather 0 and headlights off. The teacher used the native traffic road graph and completed two laps before starting a third. The separate 67.039-second recording `faggio-day-clear-off-teacher-v5` supplied the prepared visual map for the live experiments below. Both recordings share the departure and first bends. Their routes diverge near the southern approach.

## Live test boundary

The browser lab mounts a new Faggio, hides its HUD and captures fresh 960×540 frames from the renderer. Sphere estimates camera pose from the frames against a hash-bound copy of the 222-camera sparse map. The viewer supplies live speed because the lab HUD is hidden. The same reference recording's sampled speed supplies the target. Rounded coordinates are logged after each control decision and the native road graph is read by the plotter. The viewer's damage signal can abort the test. The experiment uses actual viewer physics with no Android actions.

Three independent current-image poses are required. Each new motion decision must fit within 250 ms of source age. The keyboard and analog steering leases expire in the browser. The graph reports the conservative age at the command decision, not a measured Android latency. An analog axis uses the viewer's native gamepad input path. The test initially keeps the ordinary keyboard gas and brake controls.

The public viewer replaced its renderer with `1286.1196a301f33654d8.js`, SHA-256 `ea70e976fec6429914ee3f2442cec3e2a2cf7ebe1cbcd5eaa7a87d6f4e70d7ae`. The previous renderer was absent from the network responses, so its launch stopped before observations. The compatible local runtime reported OpenCV 4.13.0 and matched the feature extractor fingerprint in the sparse map. OpenCV 4.11.0 correctly failed the feature-runtime check before opening a browser.

## Observed failure sequence

| Run | Control and confirmation change | Localized / observations | Maximum progress | Observed result |
| --- | --- | ---: | ---: | --- |
| `v3` | Existing sparse tracker, stationary view | 0 / 474 | 0% | 440 byte-identical RGB repeats. Individual PnP candidates had up to 151 inliers. No gas. |
| `v4` | Small native pitch changes while stationary | 0 / 624 | 0% | Distinct current views produced supports. The near-zero translation envelope rejected pose jitter between some consecutive estimates. No gas. |
| `v5` | Verified subpixel translation consistency and bounded three-of-five confirmation | 90 / 129 | 4.4% | First gas decision at 0.41 s. Drove 30.8 map units. The pursuit cone rejected the target at the first bend. |
| `v6` | Analog steering with a longer steering-only preview | 116 / 138 | 4.7% | Drove 29.4 units. The planner still evaluated the nearer target for heading admission. At the stop it lay about 67° away, while a one-second target was about 26° away. |
| `v7` | One 1.25-second target for admission and steering | 222 / 270 | 7.5% | Entered the bend and drove 57.3 units. The native steering input saturated at the previous .35 axis setting and the scooter left the allowed corridor. Source-age p95 was 203 ms. |
| `v8` | Native steering gain 2.4, 25 km/h target cap, same 1.25-second preview | 629 / 652 | 99.24% | Drove 626.9 map units in 131.0 s. The final safety stop occurred beside the pole visible in the final screenshot, at `(2776,-1977)` in the last recorded observation. No arrival was granted. |

Progress is relative to the 67-second visual map. Distance is summed between distinct rounded map positions and includes steering deviations. These measurements report only the browser lab. The 5-minute road-based reference is shown for context on the overview map.

In `v8`, the p95 distance to the measured reference was 1.00 map unit and the maximum was 1.39. Both traces use rounded viewer coordinates. Source-age p95 was 211 ms and seven observations reached 250 ms or more. The speed target was capped at 25 km/h and instantaneous observed speed reached 29 km/h. The keyboard lease expired 56 times, so the speed trace still shows substantial oscillation. The abort records a change in the vehicle state without the terminal health value. The final screenshot shows the pole directly in the vehicle's path. The source recording ends at `(2776,-1979)` while still travelling at 28 km/h in its last sampled telemetry, so this reference does not provide a clean stopping maneuver.

The new preview is an explicit opt-in with a .25–1.5 s bound. The default vehicle path retains its existing speed-dependent horizon. The heading cone, route corridor, current-pose and speed requirements still apply. The preview uses only the route and verified pose. See the original [Pure Pursuit implementation report](https://www.ri.cmu.edu/publication_view.html?pub_id=278) and [OpenCV PnP documentation](https://docs.opencv.org/4.12.0/d9/d0c/group__calib3d.html) for the geometric principles.

## Reports from each replay

With both report inputs, the runner writes `reports.json`, `road-graph.png` and, when at least two observations have archived frames, `landmarks.png` and `landmarks.json`. The overview contains the native road graph, a close-up of the end, speed and commands, frame age and supports, progress and deviation from the active reference. The bound road graph has 28,991 nodes and 59,620 directed links. The map key and speed legend use their own layout space. The numbered map markers point to the same observations as the landmark sheet.

The runner keeps up to 48 JPEGs per replay, covering the start, diagnostic failures and intervals of confirmed progress. The landmark sheet verifies the decoded RGB hash against the drive receipt and distinguishes stored matches from a later independent recheck. It selects frames from the receipt and can be regenerated without driving again. For `v8`, the individual correspondences are from the recheck. At 22.7 s the frame was already 352 ms old and the live decision had zero accepted supports. A separate recheck of the same image found 93 inliers across the frame.

### Why individual objects have few supports

The region report uses polygons marked during review and counts the features detected in the frame, unique pairs from the best verified candidate's search, and final PnP inliers. The projection counts compare the native and compact maps in the same three nearby reference views. They count projected map points, including possible occlusions, rather than matches.

| Region | Detected → paired → inliers | Native → compact projections |
| --- | ---: | ---: |
| Palm crown at the start | 287 → 6 → 6 | 54 → 9 |
| Palm trunk and base | 59 → 3 → 3 | 18 → 6 |
| Right facade at the start | 633 → 43 → 38 | 176 → 47 |
| Blue arena arches at the first turn | 156 → 5 → 4 | 27 → 17 |
| Arena behind the fence | 752 → 2 → 1 | 211 → 16 |
| Tree near the first turn | 203 → 77 → 76 | 105 → 95 |
| Saints Boulevard sign | 273 → 4 → 4 | 120 → 4 |
| Left facade in frame 03 | 48 → 0 → 0 | 1 → 0 |
| Lamp in frame 03 | 44 → 1 → 0 | 17 → 3 |

The tested map already has few tracks on the left facade. Compact export further thins out the sign, the palm and the region behind the fence. The arch region still has compact landmarks but yields few descriptor pairs. Most pairs already established on the arches pass PnP, so lowering the pose threshold would leave the main deficit unresolved. The next comparison needs to measure whether a different export distribution improves support and pose continuity on independent frames without raising matching latency or false starts.

## Reproduce in the isolated browser lab

Use a Python environment with Playwright, OpenCV matching the prepared map, and the local Sphere runtime dependencies. Run the plotter with Matplotlib. Keep the inspected vendor assets, recording, reconstruction and results in the ignored local pilot directory.

```powershell
$lab = '.local-pilot/gta-sa-textured-assets-20261107-v1/browser-lab'
$run = "$lab/runs/faggio-visual-day-repeat"
$record = "$lab/runs/faggio-day-clear-off-teacher-v5"
$job = "$lab/runs/faggio-day-clear-off-teacher-v5-reconstruction-v3/.local-pilot/reconstruction-jobs/browser-recording"
python -m scripts.pilot.browser_route_lab.follow_faggio --job $job --record $record --output $run `
  --renderer "$lab/public-world-client-ea70e976fec6.js" --seconds 180 --speed-cap 25 `
  --analog --lookahead 1.25 --steering-gain 2.4 `
  --report-roads "$lab/roads-3e5bee197f05.bin" --report-teacher "$lab/runs/faggio-road-graph-day-5min-v1"
```

`--parent-record` allows the first hash-bound slice to reuse its parent's spawn and speed timeline, restricted to that slice. Moving between maps and validating a single uninterrupted five-minute replay remain open.
