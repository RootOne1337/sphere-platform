# Faggio visual replay in clear daylight

The [five-minute reference](GTA-SA-FAGGIO-CONDITIONS.md#vehicle-reference-capture-and-remaining-failures) contains 7,268 frames over 303.044 seconds at 12:00, clear weather 0 and headlights off. The teacher used the native traffic road graph and completed two laps before starting a third. The separate 67.039-second recording `faggio-day-clear-off-teacher-v5` supplied the prepared visual map for the live experiments below. Both recordings share the departure and first bends. Their routes diverge near the southern approach.

## Live test boundary

The browser lab mounts a new Faggio, hides its HUD and captures fresh 960×540 frames from the renderer. Sphere estimates camera pose from the frames against a hash-bound copy of the 222-camera sparse map. The viewer supplies live speed because the lab HUD is hidden. The same reference recording's sampled speed supplies the target. Rounded coordinates are logged after each control decision and the native road graph is read by the plotter. The viewer's damage signal can abort the test. The experiment uses actual viewer physics with no Android actions.

The reconstruction input contains the original H.264, the measured frame index, and a single idle closure event. The route builder receives none of the teacher's steering, position or speed samples, the minimap, or the road graph. During a drive, live frames determine pose and the camera trace supplies the steering target. The vehicle controller also checks speed before issuing input and uses it in its low-speed rejoin logic. Pedal control reads the live simulator speed and the reference speed sampled at the visually localized source position. The lab initializes the spawn from the scenario and reads health for emergency stops. It reads rounded world coordinates after the decision for evaluation. The SfM trajectory has no calibrated conversion to km/h. A closed-loop video-only trial requires disconnecting both speed feeds and estimating relative speed from fresh visual poses.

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

## First window of the five-minute reference

The first bitstream window spans 0–69.973 s and contains 1,674 frames. The initial work on `C:` stopped at the disk-space guard. The reconstruction and sparse export now measure the volume that actually holds their output. The host-wide physical-memory and commit checks still apply. A CPU-only retry on `D:` restored 139/230 cameras and missed the first 30.103 s. Learned recovery could not create hard links on that exFAT volume. The same input on the NTFS volume `G:` restored 230/230 selected cameras and 15,655 native points with a mean reprojection error of 0.703 px. The prepared localization map contains 4,096 landmarks. Its state is ready for camera-trace localization and carries `executionQualified: false`.

The 5 Hz closed-loop replay `faggio-visual-road-segment01-v1` used that map and ended with `vehicle_camera_trace_end_confirmed`. The first confirmed pose and first held throttle appear at 2.29 s. The run travelled 527.47 map units in 161.84 s, reached 99.94% geometric progress and ended with 0 km/h and health 1,000. Its last measured location was `(2734,-1892)`, two map units from the last sampled reference location. There were 783 confirmed poses in 807 observations, with a p95 source age of 205 ms, 5 observations at or over 250 ms, and a p95 deviation from the trace of 1.00 map unit. The browser logged 80 input releases on reply timeout. The report files were generated directly by the replay runner. Four sampled panels displayed the original solver's inlier coordinates from the live run. The rejected opening frame used a separate recheck and displayed 159 verified matches.

The 8 Hz repeat used the same map, renderer, weather, speed cap, steering gain, lookahead and freshness limit. It reached 99.90% progress after 177.17 s and stopped sending input with `vehicle_motion_without_route_progress`. The last measured position was `(2732,-1892)` with health 1,000 and a reported speed of 7 km/h, so the run did not meet the arrival condition. It confirmed 1,308 of 1,328 poses. Source-age p95 was 196 ms, the browser-side interval between applied decisions had a p95 of 263 ms, and p95 deviation was again 1.00 map unit. Reply-timeout releases fell from 80 to 53 while ordinary throttle releases rose from 109 to 184. These runs do not support making 8 Hz the default.

Near the end of the repeat, the requested brake stayed active as displayed speed fell from 10 to 1 km/h and climbed back to 9. The reported position subsequently moved back along the route and the controller raised the target from 0 to 25 km/h. The viewer exposes rounded absolute speed, and its `KeyS` input also feeds negative longitudinal demand. Signed speed was not recorded in this run.

### Continuous footage and analog input

Two further runs used the same 69.973-second reference window, 5 Hz query cadence, 1.25-second pursuit preview and 25 km/h target cap. The separate native handbrake supplied the final stop in both.

| Measured result | Keyboard throttle | Analog trigger |
| --- | ---: | ---: |
| Time to confirmed stop | 168.29 s | 99.43 s |
| Median observed speed | 9.5 km/h | 21.5 km/h |
| Qualified following samples at ≤1 km/h after 30 s | 100 / 664 | 6 / 335 |
| Within ±5 km/h of a positive target in that interval | 35.2% | 79.6% |
| Samples above 25 km/h across the run | 16 / 834 | 129 / 492 |
| Maximum reported speed | 30 km/h | 30 km/h |
| Deviation from the recorded trace, p95 / maximum | 1 / 3 map units | 1 / 4 map units |
| Final speed / scooter health | 0 km/h / 1000 | 0 km/h / 1000 |

The analog drive `faggio-visual-road-segment01-video-v3-analog` supplied 2,405 indexed canvas frames covering 100.54 seconds. The annotated copy displays the route in map coordinates, recent projected 3D inliers on the original canvas and a short optical-flow continuation between measured frames. It displays no points across 166 frames without synchronized overlay evidence. The compositor rechecks 46 archived query frames against their live RGB hashes. The video hash and source freshness are recorded separately. The map deviation uses rounded simulator positions sampled after decisions, so its units and precision are those of the viewer.

The follow-up `faggio-visual-road-segment01-video-v5-speed-cap` tested the analog cap logic after the public viewer delivered a new inspected client. The prior client pin stopped the preceding attempt before it sent input. At confirmed 12:00, clear weather and headlights off, the follow-up reached the same endpoint at 0 km/h and health 1000 after 101.28 seconds. Median speed was 21 km/h, p95 speed was 27 km/h, and peak speed was 29 km/h. There were 86/502 samples above 25 km/h and 1/341 following samples at or below 1 km/h after the first 30 seconds. The p95/maximum deviation remained 1/4 map units. Source age p95 was 218 ms with six samples at or above 250 ms. This is a comparison of actual behavior across two renderer revisions.

The optional `--coast-first` trial fades throttle near the cap and uses a short coast band for small speed overruns. A sustained overrun of 350 ms, an overrun of at least 3 km/h, or a drop in the upcoming route speed still triggers braking. The freshness gate and terminal handbrake use the same checks. On the v5 telemetry, the trial requested 49 braking samples instead of 127 and 25 direct throttle-to-brake or brake-to-throttle transitions instead of 117. Those values use a 0.09 demand threshold and fixed observations from v5. Closed-loop speed and arrival require a new drive.

On renderer `4880.04aae2e3abae391f.js` the first trial stayed at the spawn. The solver found up to 185 inliers, but 14 solves exceeded the 250 ms frame budget and only eight images remained usable for confirmation. The next trial starts acquisition with the usual three competing global neighborhoods and widens to eight after six seconds if necessary. It qualified the first pose at 0.41 s and completed the first window at 0 km/h and health 1000. The coast-first v8 result took 107.59 s. Direct pedal reversals fell from 117 to 25, brake episodes from 71 to 24, and maximum deviation from four to three map units. Deviation p95 remained one map unit. Observed speed reached 29 km/h. Speed at or below 1 km/h occurred in 13 positive-target following samples after 30 s, compared with one in v5. The different renderer and active host workloads limit attribution to the pedal policy.

### Whole-recording handoff

The five slices retain the parent H.264 bitstream and original frame identities. Adjacent windows must share at least nine identical decoded camera frames spanning five seconds. A similarity transform uses camera orientations and centers and is checked on every third view held out from the fit. Live handoff requires fresh paired poses on two distinct RGB frames, independent controller confirmation, agreement on source time, and compatible centers and viewing directions. The controller continues with one browser and one pedal state. The simulator supplies speed, and ground-truth coordinates are collected for evaluation. Reaching the end of the overlap without agreement releases input and identifies the missed handoff.

Live status publishes a bounded receipt. Serializing 2,460 rows built from measured drive observations took 370 ms in a local diagnostic, above the 250 ms lease. Full observations and integrity hashes are emitted at termination. The Windows resource guard still limits processing. One run of the second window reached native video tracking, then stopped at 90.17% commit with 10.68 GiB physical RAM available. A later run recovered 119/215 cameras in its first pass, missing 27.203 seconds at the start. LightGlue finished verifying 1,056 pairs, and the resulting incremental model retained 144/215 cameras. The resource guard stopped the learned stage at 90.10% commit. Neither partial geometry covers the first handoff.

After the learned process exited and commit pressure fell, a separate CPU global reconstruction reused a verified copy of its correspondence database. It recovered all 215 views and 17,440 points with a 0.587 px mean reprojection error. A new job passed sparse sealing and the ordinary runtime localization-map gate. The first overlap has 14 identical source views from 59.556 to 69.456 seconds. Across the five held-out views, center error p95 was 0.116 reference steps and orientation error p95 was 0.107°. On 68 independently captured frames from the live analog drive, both maps localized 63 frames and the handoff gate passed on 53. The paired solver and controller took 229 ms at p95 during this offline test. It sent zero input actions and excludes the browser round trip. Shared same-frame descriptor extraction was added after the measurement to reduce the cost of competing checks.

Window three recovered 215/215 cameras with 20,103 native points and a ready runtime map. The full overlap with window two failed the center-error gate at 1.588 reference steps p95. The single predetermined late interval, 123.712–129.045 s, passed with 0.285 reference steps and 0.406° p95 on five held-out views. The holdout assignment stays fixed between the two attempts. The live gate can use only the qualified interval.

An offline replay of 29 source frames excluded from both reconstructions confirmed 27 paired poses and verified the second handoff. The paired solver and controllers took 189 ms at p95, excluding browser transport. The input came from the parent recording and this check sent zero movement actions.

The fourth window initially stopped at 90.05% Windows commit with 11.50 GiB physical RAM available. It had already verified 1,062 image pairs. The separate global retry registered 219 views and passed support, mean and p95 requirements. A maximum reprojection error of 9.387 px failed the 8 px limit. On the saved fixed-intrinsics model, removing the three whole tracks containing these residuals retained all 219 views and 17,902 landmarks. The second audit measured a 6.313 px maximum, 2.136 px p95, and at least 88 independent observations within 4 px per view. The fallback permits this pass only for isolated maximum-error failures and limits removal to 0.5% of tracks. It verifies that camera poses, intrinsics, image coordinates and retained 3D positions are identical and reruns the original audit.

Rebuilding the fourth window with that fallback passed the reprojection audit, then independently failed the camera-motion audit. Its first interval travelled 3.58 arbitrary units in 0.217 s while the median interval travelled about 0.008 units. Two seekable replacement slices cover 177.583–222.970 and 211.386–247.540 s of the same parent bitstream. The first replacement registered all 236 cameras, produced 21,991 landmarks and passed the map gate. Its overlap with window three passed on three held-out shared views, with center error p95 of 0.041 reference steps and orientation error p95 of 0.123°. The separate fifth window registered all 239 cameras and 15,751 landmarks and passed the map gate.

The direct handoff between the replacement slices failed at 26.39 reference steps and 21.47° p95. The intermediate slice from 194.968 to 227.955 s registered all 186 cameras with 17,286 landmarks. It passed the handoff to the later replacement at 0.77 steps and 0.48°, while its handoff from the original first replacement failed. Both attempts stopped before browser movement. After a full-overlap geometry disagreement, the audit can now consider the first or last fixed 5.5 seconds. Each candidate must still pass the original frame-count, duration, error and held-out checks. The two fixed edge checks also rejected the direct handoff between the first replacement slices.

The revised edge check extends a sparse edge only until it contains nine identical views and spans at least five seconds, capped at nine seconds. This qualified the earlier handoff to the intermediate slice using nine views over 6.584 s, including three held-out views. The p95 errors were 0.018 reference steps and 0.105°. With that interval, all six handoffs qualified for live testing over the original 303.044 s recording.

### Completed five-minute reference

The browser replay `faggio-visual-road-full-day-v4` completed all seven maps in a single drive, confirming six live handoffs at source times 60.216, 124.938, 183.799, 196.776, 212.110 and 238.283 s. It reached the visually confirmed final interval at 302.877/303.044 s and stopped at 0 km/h after 461.755 s. Final health was 1000. The observed end was one map unit from the last sampled teaching position. Distance from the recorded path was one unit at p95 and two at maximum, calculated from rounded coordinates after the commands. No coordinates entered the decisions.

The solver confirmed 2,251 of 2,289 live observations. Frame age p95 was 206 ms. Median observed speed was 19 km/h and peak speed was 30 km/h. The coast-first controller measured 258 samples over the 25 km/h target cap and 44 positive-target following samples at or below 1 km/h after the first 30 seconds. Source footage and all seven prepared maps retained their original hashes. The full raw video contains 11,100 frames. This result covers the clear-noon browser scenario and the declared simulator speed feeds.

### Separately recorded route

Seed `1521915279` chose destination node `9854` from six direction-compatible candidates after the verified departure. The first five graph edges were shared with the original route. The route includes 26 new nodes, and the teacher stopped with zero speed after covering 532 of 534 planned map units. The source is a first-person Faggio recording without HUD, with 2,038 frames covering 85.092 s. The renderer measured clear weather, 12:00 and headlights off at both ends.

The first two maps shared eight exact source frames, short of the nine required by the overlap check. A single-map retry registered 215/215 cameras, with 16,912 native points and mean reprojection error of 0.655 px. The 4,096-landmark live map covers the full source interval. The public renderer changed during preparation. An attempt with the former pin sent zero inputs, and the retry used the new inspected revision with the same measured weather, time and lights. The browser and reference used different renderer builds.

The first drive of this route stopped on an uphill segment at 36.62% spatial progress and source time 31.21 s. It was still localized with 246 inliers and health 1000. The raw speed preview repeatedly returned 1.7–2.8 km/h in this segment. The opt-in `--smooth-recorded-speed` applies a 900 ms median in source time, which lifted the minimum preview to 7.8 km/h around this dip while preserving the recorded stationary finish. In the next run an independent failure occurred after three observations. Subtracting the browser-reported frame age from the host request start could make sequential images appear out of order when browser RPC scheduling varied. Pose timestamps now derive from the browser capture clock with a host-monotonic origin. The separate 250 ms freshness gate remains in force.

With the corrected timestamps and median reference, the 5 Hz repeat stopped at 37.00% with 271 inliers. The frames on the hill were fresh. The synchronous descriptor recheck still created gaps of roughly 340 ms between commands and dropped the applied pedal to zero on subsequent polls. At 8 Hz, with the same map, controller and 250 ms cutoff, the next repeat climbed the hill and stopped at the verified finish after 112.292 s. Final observed speed was zero, health was 1000 and the ending position was 1.41 units from the teacher's last rounded sample. The measured spatial progress was 99.71%, and the controller separately confirmed arrival in the terminal interval at source time 83.242 s.

The successful 8 Hz run confirmed 808 of 829 poses and measured 200 ms frame-age p95. Distance from the teacher polyline was 1.00 map unit at p95 and 1.34 at maximum. There were still 97 gaps of at least 250 ms between decisions, 73 readings above the 25 km/h target cap, and 21 following samples at or below 1 km/h with a positive target after the first 30 seconds. The comparison covers this route and these runs. The report and video display the measured fraction separately from the verified finish, and the analog graph displays applied pedal value and decision gaps.

### Video-only pace measurement

The offline check fitted a constant 3D velocity to the latest three to five accepted camera positions in the saved live run. It required at least 370 ms of history and allowed at most 830 ms, excluding poses at 250 ms of age or older. A map transition, lost pose, or gap over 450 ms reset the fit. Each map's normalization used the median camera displacement per second in the moving part of its reconstructed reference. The moving intervals were those above 12% of the reference's 90th-percentile speed. The fit and normalization consumed geometry and timestamps only.

After estimation, comparison with simulator telemetry across 2,212 observations gave Pearson correlation 0.794, with a range of 0.742–0.848 across the seven maps. The normalized estimate was 0.167 at median and 0.409 at p95 for the 45 readings at or below 1 km/h. For the 1,733 readings at or above 10 km/h, the estimate was 0.749 at median and 1.001 at p95. The final three zero-speed readings still returned estimates of 0.139, 0.086 and 0.029. The fit is useful evidence for relative pace and still responds late at a stop. It did not control the pedals in this experiment.

### Closed-loop replay with visual pace

The single-map `--visual-pace-limit` mode applies throttle and braking using the displacement of the live localized camera and the timed reconstructed reference trace. A short causal fit estimates live pace. The reference uses a time median and a preview of slower motion ahead. Both use the same unknown reconstruction scale, which cancels in the ratio. The median moving reference interval is 20 relative units. That number is not a speed in km/h. Identical images add no evidence. A brief duplicate preserves prior fit samples without casting a pose vote or supplying a new pace estimate.

The initial attempt timed out while waiting for independent images on a stationary scene. The next trial reached the verified finish at zero observed km/h in 114.716 s. The third trial used an isolated copy containing only the original H.264 and its capture index. It raised the relative pace cap from 24 to 28, drove to the verified finish in 107.879 s, and also stopped at zero. The camera map, source video and controller hashes were stable during both trials. Spawn coordinates were supplied to the test harness. No coordinates, HUD, map UI, recorded speed file, live speed, or damage signal entered the control decisions. Post-command diagnostics logged the simulator state to measure the result. This mode is currently limited to one complete map in the solo browser lab.

Near the mandatory descriptor refresh, the `--refresh-headroom` scheduler requests frames earlier. It does not extend the 250 ms input gate. The browser also checks the age of the source observation immediately before applying the command. On the same held-out route, the earlier native-speed replay had 97 inter-command intervals of at least 250 ms and 270 ms p95. The visual pace runs had nine and ten such intervals with 216 ms and 211 ms p95, respectively. These measurements include both timing and controller changes. The higher-pace visual run still had 42 braking episodes and 33 direct requested pedal reversals at a 0.09 command threshold. Its deviation from the rounded teacher polyline was one map unit at p95 and 1.41 maximum. Video overlays now distinguish measured inliers from optical-flow interpolation and display the relative pace, steering and applied pedal.

### Braking while following a moving target

At 7.26 s in the fast visual run, the viewer measured zero km/h with a positive target and continuous pursuit still active. The pedal was still applying brake while the pose-derived pace estimate caught up. A forecast-only trial took 115.26 s and requested 48 brake episodes, compared with 42 in the prior trial. It was dropped.

The visual `--coast-first` mode trims throttle for small overspeed and uses a limited brake request for large or sustained overspeed. It bounds the moving brake request to 220 ms of decision time, waits for the response before braking again, and releases the native brake trigger promptly when demand becomes neutral or positive. Steering keeps its own input axis. The existing finish brake and pose freshness gate still apply. The same source recording, map, and relative cap of 28 were used for comparison.

The first coast-first run on the inspected `4858.86faa776867e1362.js` renderer reached the finish in 98.597 s. Simulator measurements after each decision gave median 20 and peak 44 km/h, a stopped finish, and full vehicle health. The archived old-controller run reached the finish in 107.879 s with median 17 and peak 41 km/h. The new run requested 21 braking episodes and two direct signed pedal reversals versus 42 and 33. Between 3% and 98% of progress it entered the at-or-below-2 km/h band six times versus 20. A matched old-controller run on the new renderer stopped at 7.13%. The first pursuit rejection followed a period without fresh qualified input. The current pose still had 56 inliers, but the target was 61.9° off-axis, above the existing 60° limit.

A coast-first repeat on the new renderer timed out at startup. The stationary scene produced repeated images after one camera probe sweep. Several distinct frames had 158–184 inliers, but did not produce the required current localized pose and confirmation history together. The visual mode now permits up to three bounded stationary sweeps, with the same angular travel per sweep. It gives repeated images no vote and withholds motion while confirmation is pending.

The next coast-first run reached the verified endpoint in 99.695 s with zero final km/h, full vehicle health and raw progress of 99.85%. The median and peak simulator speeds were 20 and 41 km/h. It requested 23 brake episodes, made no direct requested brake-to-throttle or throttle-to-brake reversal, and entered the mid-route low-speed band nine times. The route deviation was one map unit at p95 and two maximum. The browser capture-to-command time was 56.75 ms at median and 195 ms at p95, with three replies rejected by the browser age check. The run used 14 camera probes, so it completed without exercising an additional sweep. The unit test verifies the three-sweep limit and return to the original camera offset.

The rendered video can show the inspected GTA SA road graph behind the teacher path and measured bot position. Render with `--report-roads` and `--report-teacher` together. The overlay binds the teacher capture receipt to the run and records the hashes of the graph and teacher trace. The map and simulator km/h readout are produced after the run from report data. The view through the camera continues to show source-bound landmarks and the projected path.

To qualify a faster coastal route, first capture an independent clear-noon reference that contains a sustained straight segment and an exit turn. Evaluate speed before the turn, slowdowns to near zero, cross-track deviation, frame-to-command p95, and finish against a matched run. The 86 s city reference is insufficient to qualify 60–100 km/h. The reference speed profile can be constrained ahead of turns with a backward pass over curvature and available deceleration, as in [Heilmeier et al.](https://doi.org/10.1080/00423114.2019.1631455). A physical speed estimate from an arbitrary monocular recording needs a metric scale cue or calibration, as described by [Clement, Kelly and Barfoot](https://arxiv.org/abs/1707.08989).

### Two-minute East Coast highway stress reference

The new route starts on the northbound East Beach coastal road, continues past the exposed coastal bend and across the bridge, and ends on the inland continuation. The first full-gas teacher run stopped after 56.25 s with a 5.50-unit departure from the lane trace. The next run used the viewer's native position and more steering preview in the teacher. It held the native accelerator from the first second to the end of the timed capture.

The resulting reference contains 2,868 first-person canvas frames with HUD hidden, from 0 to 120.077728 s. The viewer confirmed 12:00, clear weather and headlights off at both ends. No world asset request failed. The teacher travelled 3,398 map units, with a median of 106 km/h, a peak of 122 km/h, and 80.7 s at or above 100 km/h. Final vehicle health was 1,000. The source MP4 copies the original H.264 packets and its decoded presentation timestamps match the capture index.

The `--coast-full-throttle` teacher uses the native road graph and telemetry to produce the source video. The separate `--full-throttle-stress` replay uses the reconstructed map and fresh camera frames for movement. It holds native full gas for an admitted moving plan and releases it on localization or freshness rejection. The existing terminal brake remains in force. The teacher's measurements are used to check the result after replay.

The full CPU reconstruction selected 205 views. Video tracks supplied 1,504 pairs, of which 1,479 survived geometric verification. Incremental reconstruction split the recording into four components. The largest covered 50.45–84.66 s with 60 views and 7,899 landmarks. The learned matcher verified 948 pairs. Its global mapper registered all 205 views with a maximum interval of 0.785 s. The motion audit still found reversals and jumps. Seven views had fewer than the required 15 distinct observations within 4 px, with a minimum of three. Weak spans included 10.95 s, 19.04–19.59 s, and 85.07–89.24 s. These results remained outside runtime admission.

The fused video-track and SIFT-LightGlue candidate had 205 of 205 cameras, 22,620 points, and a mean projection error of 0.646 px. The native audit counted at least 17 distinct observations per camera within 4 px. The route gate flagged direction reversals at 39.20 and 39.84 s. A separate comparison with the simulator trace showed a larger shape error. A single rigid alignment with scale fitted 164 timestamp-matched cameras and measured p95 error of 574 map units on the other 41. Simulator data entered only this report. A bidirectional LK check on the two flagged images found 13 held-out correspondences per image, below the existing minimum of 15, so it did not authorize a pose replacement. No full highway map was admitted.

The initial 20.952 s was prepared as a separate, hash-bound slice of the same H.264 recording. It passed the sparse and runtime-map checks with 54 of 54 cameras and 4,808 sparse points. The visual full-throttle replay uses the parent recording for the spawn and environment. Its pace and endpoint checks use the bound slice. The first run reached 82 km/h with 77 localized observations out of 142 and a p95 distance of 1.02 map units from the recorded trajectory. The last confirmed source time was 9.52 s, corresponding to 26.30% of the slice's path length. The run released the gas and ended in a relocalization timeout after 27.32 s, with full vehicle health. A refresh at peak speed produced 56 tentative inliers, but the answer was already 329 ms old. Before the final loss, confirmed support fell to 25, and later relocalization attempts frequently exceeded 250 ms. Browser capture-to-decision p95 was 399 ms while the separate mapping experiment was active. That timing should be compared with a repeat on an idle host.

The next successful browser startup used the inspected `9737.c81ad6ccfd85b371.js` renderer. It reached 94 km/h and 15.86 s of source time, or 58.31% of the slice's path length. It stopped 335 map units from the spawn by straight-line distance. It localized 132 of 222 observations with a capture-to-decision p95 of 217 ms and p95 deviation of 2.77 map units from the recorded line. Vehicle health stayed at 1,000. The changed renderer and reduced background load both limit attribution for the latency difference. Two intervening attempts failed before capture because of DNS and a renderer-version mismatch.

The same geometry checks on saved frames from the second drive distinguished preliminary RANSAC support from usable 2D-to-3D support after refinement. One sample had 31 preliminary inliers and no verified candidate. A stricter descriptor match ratio of 0.68 versus 0.75 yielded four versus two pose proposals on seven saved frames near the loss. Both ratios yielded eight proposals on eight moving frames and zero on eight unrelated city frames. These individual proposals do not count as a moving session's confirmation. The browser lab exposes the stricter ratio only as an opt-in full-throttle experiment.

The first live run with ratio 0.68 used the same renderer and map. It reached 95 km/h and localized 158 of 167 observations at 188 ms capture-to-decision p95. At 14.97 s the simulator stopped reporting a scooter. The video shows the rider on the median. The runner continued processing visible landmarks and held gas after the ejection until its progress timeout. The full-throttle harness now clears native input when the simulator reports loss of the vehicle. Vehicle presence is an emergency stop signal for this experiment. It cannot affect the computed steering, pace, route or localization.

The guard verification run used the same 0.68 ratio, renderer and map. It reached 101 km/h, localized 123 of 126 observations, and measured 201 ms capture-to-decision p95. The last localized frame matched source time 14.60 s. At 14.55 s of live time the next observation reported the vehicle missing. The browser retained no keys and the receipt terminated as `damage_or_vehicle_lost`. The v4 and v6 results isolate two different failure modes on the same short map. The slower v4 run lost pose confirmation. The v6 run held localization until it departed the lane and lost the vehicle. Neither validates the high-speed controller on the full recording.

### Overlapping highway maps and steering preview

The `--heading-preview` experiment adds a bounded steering correction from the next recorded camera headings to the live pursuit command. It requires the analog full-throttle browser experiment and a source-bound rotation for every reference. A confirmed fresh live pose and the ordinary control gates remain required. On the 20.952 s map, repeat v8 reached 78 km/h and source time 18.092 s with no vehicle loss, then stopped on localization timeout. Run v9 used a denser 30.954 s map. It reached 96 km/h and source time 18.362 s, with 173 of 294 poses localized, 195 ms capture-to-decision p95, and 5.43 map units p95 from the recorded line. It also ended on localization timeout with full vehicle health. A new map and a new steering policy prevent attribution to a single change.

The v9 frame report separates feature detection, candidate matches and accepted pose. At 14.827 s of live time, the original run used descriptor ratio 0.68 and reported zero accepted supports. Independent rechecking at 0.75 yielded a 48-inlier proposal on the exact archived JPEG. At 22.572 s, the detector produced 1,982 features and the best candidate had 20 tentative RANSAC inliers. None of ten focal and descriptor configurations verified that archived frame. Ten frames sampled independently from the continuous capture over 22.57–27.57 s also gave zero accepted proposals at two descriptor ratios and three focal scales. Eight unrelated city frames gave zero proposals in the JPEG comparison. These measurements distinguish intermittent rejection from a sustained shortage of usable correspondences. The offline proposals cannot trigger movement.

The sealed highway recording was sliced without re-encoding at source IDR frames. Each window used the same parent-time grid of 250 ms, including both actual boundary frames. Four of the initial six windows passed sparse reconstruction and map preparation. The second lost its first 5.334 s and showed speed outliers. The fourth lost its last 1.62 s. Fixed-focus remapping of the second window recovered all 126 cameras with both tested priors, but it still had 14 and 10 camera reversals. The fixed-focus fourth window recovered 126 cameras and retained one reversal. All three candidates remained rejected. [COLMAP fixed-intrinsics procedure](https://colmap.github.io/faq.html#fix-intrinsics)

Two shorter replacements left enough overlap with both neighbours. They used the same video and unchanged quality checks.

| Map | Source time, s | Views | Sparse points |
| --- | ---: | ---: | ---: |
| 01 | 0.000–30.954 | 125/125 | 11,940 |
| 02 | 23.785–43.954 | 82/82 | 6,315 |
| 03 | 36.954–67.923 | 126/126 | 14,510 |
| 04 | 55.455–84.491 | 118/118 | 15,802 |
| 05 | 73.756–104.743 | 125/125 | 13,996 |
| 06 | 92.208–120.078 | 114/114 | 13,327 |

All five transitions passed the identical-frame audit. Each used 28–50 common images, with 9–17 held out of its similarity fit. Center p95 ranged from 0.114 to 0.339 reference steps, and orientation p95 from 0.197° to 1.604°. The joined map covers the full recording, but scale and accumulated shape error remain separate checks. After a global similarity fit using 393 matched camera times, 98 held-out times yielded horizontal error of 22.4 map units at median, 77.8 at p95, and 116.6 maximum against the teaching trace. Simulator coordinates were used solely in that report.

The full-throttle runner now binds all windows to the parent capture and estimates pace separately from each map's camera displacements. It skips the teacher's speed trace. The first full-chain browser attempt v10 reached 107 km/h, confirmed 209 of 220 poses at 196 ms capture-to-decision p95, and stopped at source time 26.550 s with no live handoffs. It recovered a 61-inlier pose 1.76 s after its last qualified gas command, then the vehicle controller rejected the displacement from its last accepted progress. The browser experiment can now give a pending transition 750 ms of neutral time after a progress or pose discontinuity inside a verified overlap. The next map must still produce two fresh jointly verified frames and its own qualified motion plan. Other terminal reasons and the ordinary production controller retain their existing behavior.

Run v11 lost its position before the first overlap at source time 18.306 s and reached 95 km/h. It did not exercise the new transition hold. Offline verification of the v10 overlap found 55 and 42 inliers on the incoming map for two frames at 24.829 and 25.014 s of live time where the outgoing map gave zero. The two independent proposals use frames from the captured live video sampled within 50 ms of the original JPEG timestamps. They do not prove a live transition. The stress runner now begins evaluating the incoming map up to one source second before the audited overlap. It still accepts a transition only inside that overlap. Run v12 reached 94 km/h and stopped on a progress discontinuity at source time 14.907 s. Neither repeat reached the interval needed to validate the new handoff in motion. The fastest verified browser sample is 107 km/h and the farthest confirmed source time is 26.550 s. Full autonomous highway completion remains open.

Local receipts live under `G:/SphereRouteLab/gta-sa-faggio`. The primary windows are in `east-coast-full-throttle-windows-v1`, the shorter replacements and full overlap audit are in `east-coast-full-throttle-bridges-v1`, and the continuous-video diagnostic is `highway-chain-v10-handoff-offline.json`. Reproduction uses `highway-window-grid-probe-v1.py` and `highway-bridge-probe-v1.py` in the pinned reconstruction runtime. These are isolated lab recipes with the optional image review index omitted. The viewer replays use `faggio-east-coast-full-throttle-v2` as the sealed parent and the bound first slice plus five `--next-job` arguments, with `--analog --analog-pedals --end-handbrake --visual-pace-limit 30 --full-throttle-stress --strict-descriptor-ratio --heading-preview --refresh-headroom --observation-hz 8 --lookahead 1.25 --steering-gain 2.4 --record-drive`.

### Weak visual support at highway speed

The optical-flow tracker could return 20–23 verified landmarks while the vehicle controller required 24. The full-throttle lab now retries descriptor matching on that same frame when flow falls below the controller's minimum. The shared localizer keeps its existing default minimum of 20. The relative pace estimator retains recent verified samples across a brief soft miss, but emits pace only when a fresh pose passes verification. Stale frames and hard discontinuities clear the history.

On four archived JPEGs from runs v9–v12, the retry produced 86, 101, 129 and 105 verified landmarks from 23, 23, 22 and 21 respectively. The RGB hashes matched the original observations, and the map and descriptor ratio stayed fixed. The two pose estimates differed by at most 0.0083 internal map units and 0.39°. Standalone descriptor processing took 101–111 ms on these four frames.

| Browser run | Peak speed, km/h | Latest localized source time, s | Localized observations | Frame age p95, ms | Live handoffs | End state |
| --- | ---: | ---: | ---: | ---: | ---: | --- |
| Control at `37914b5f`, current renderer and workspace loader | 97 | 18.419 | 139 / 170 | 224 | 0 | Progress discontinuity |
| v14, weak-flow retry and pace history | 97 | 20.676 | 163 / 197 | 203 | 0 | Progress discontinuity |
| v16, full throttle with the seven-map chain | 101 | 16.357 | 134 / 137 | 204 | 1 | Vehicle lost at median |
| v18, visual pace and coast-first with the seven-map chain | 68 | 15.898 | 214 / 336 | 240 | 1 | Relocalization timeout |

The control and v14 used the same six maps, source recording and renderer chunk `3370.ab1c6b1dbe2802ae.js`. In v14 the retry kept gas applied on two observed frames with 20 → 113 and 23 → 27 verified landmarks. The third retry yielded 21 from 23 and the controller coasted. These single live repeats give an observed comparison. The exact-JPEG recheck isolates the matching change on the sampled frames.

The full-throttle lab now allows a four-second window for measured forward recovery. The usual two-second limit remains in the vehicle controller. After a gap, the lab requires fresh pose votes, recent measured progress, a position within the recorded displacement envelope, and the existing corridor limits. Replaying saved observations reproduced the old stop reasons. The longer window changed the stop into neutral waiting on v12 and v14, where the gap exceeded 3.8 s. It did not restore movement from the available observations.

Two new maps from the original H.264 recording move the first transition earlier. The opening covers 0.000–20.952 s with 85 of 85 views and 8,738 sparse points. The coastal curve covers 10.285–31.955 s with 88 of 88 views and 6,029 points. The seven-map chain passed all six overlap checks. The first pair shared 42 frames, with position p95 of 0.396 reference steps and orientation p95 of 2.215°. On 17 held-out frames from the v14 loss, 3 matched the coastal map with at least 24 verified landmarks and the expected source time, compared with 1 on the earlier map. The independent teaching trace was used to assess the proposed times after matching.

The external viewer replaced the chunk again before v15. The run stopped before emitting input. Run v16 pinned the newly inspected chunk `3317.e2814b5ce71361e9.js` and confirmed clear noon with headlights off at the start. It switched maps at 11.193 s of source time and 10.821 s of live time, at 96 km/h. Both maps matched the same live frame within 2.42 ms of reference time and 2.173° of orientation. The final accepted pose had 29 landmarks. The stress profile still held full throttle even when the relative-pace controller requested coast, and the continuous capture shows the scooter striking a palm on the median. Native vehicle presence triggered the emergency stop.

The viewer served both inspected chunks across browser sessions. A replay may register additional exact hashes with `--renderer-fallback`. The receipt records the delivered file and hash. If zero or multiple pinned files load, the test stops before sending input. A controlled comparison across runs needs the same delivered build.

The windowed runner also accepts the existing analog visual pace controller. V18 ran with `--coast-first --visual-pace-limit 16` and without `--full-throttle-stress`. Sixteen is a relative camera-displacement limit. The 68 km/h peak was read by the simulator for reporting after the input decision. V18 switched maps at 11.733 s of source time and ended with full vehicle health after 46.66 s of live time. The pace change avoided a collision on this repeat, but the renderer delivered `3370.ab1c6b1dbe2802ae.js`, and the scooter stopped earlier along the recording than v16. The result does not isolate the effect of pacing on collision risk. The first two rejected frames after the last localized pose had 128 and 138 tentative matches, with 48 and 64 preliminary PnP inliers. All three proposals in each frame failed the post-refinement support check. After that pose, 54 frames had no verified proposal, 12 went stale during localization, 9 were repeats, and 3 provided only provisional poses. The two-minute drive remains incomplete.

The exact-frame receipt is `G:/SphereRouteLab/gta-sa-faggio/highway-weak-flow-exact-jpeg-v1.json`. The new map receipts are in `east-coast-full-throttle-opening-v1`, including `overlap-all.json` and `v14-held-out-frames.json`. Runs v14 and v16 each have a continuous drive capture and an annotated MP4 under their corresponding `faggio-east-coast-full-throttle-chain-replay-v*` folder. V18 artifacts are in `faggio-east-coast-paced-chain-replay-v18`.

### Shared focal length and recovery after coasting

The opening, coastal curve and bridge maps estimated focal lengths of 513.15, 689.81 and 440.75 px from windows of the same recording. The lab reoptimized the measured curve and bridge observations at the opening's focal length, then filtered residuals above 3 px and weak triangulations. The resulting candidates kept 88/88 and 82/82 registered views. Their mean reprojection errors were 0.667 and 0.622 px. The parent H.264 and prior artifacts were retained. [COLMAP intrinsics procedure](https://colmap.github.io/faq.html#fix-intrinsics)

All six adjacent overlaps qualified. At the first handoff the held-out orientation p95 dropped from 2.215° to 0.202° and position p95 from 0.396 to 0.214 reference steps. At the second handoff those metrics dropped from 4.161° to 0.258° and from 0.388 to 0.038 steps. In a separate report-only alignment to the teaching trace, the curve's held-out transverse error p95 dropped from 8.02 to 4.08 map units. The bridge's local transverse error grew from 0.49 to 1.47 units. The overlap results and independent trajectory error measure different properties.

On 39 RGB frames from v18 before and during loss, the fixed-focus curve produced 30 geometrically verified proposals at the expected source time, up from 22. It also produced proposals on six of ten stopped samples. Several of these were identical images and cannot count as separate confirmation votes. On 14 negative samples from later parts of the highway neither version produced a proposal. Reciprocal descriptor filtering only raised the curve result from 22 to 24. Native reference optical flow recovered four additional frames from a different failed run, but by itself yielded 11 of the 39 v18 frames. The laboratory replay used the same descriptor solver throughout this comparison.

| Run | Settings | Latest localized source time, s | Peak speed, km/h | End state |
| --- | --- | ---: | ---: | --- |
| v18 | Previous maps, 1.25 s steering preview | 15.898 | 68 | Relocalization timeout |
| v19 | Previous maps, 0.85 s steering preview | 9.619 | 59 | Relocalization timeout |
| v20 | Shared focal length for curve and bridge, 1.25 s steering preview | 20.280 | 77 | Progress discontinuity after coasting |
| v21 | v20 maps, five-second coast recovery window | 18.754 | 78 | Relocalization timeout |
| v22 | v21 policy, stationary pitch probe and additional curve map | 24.482 | 72 | Relocalization timeout |
| v23 | One longer opening map through 30.95 s, v22 recovery policy | 18.714 | 72 | Relocalization timeout |
| v24 | v20 map chain, v22 recovery policy | 23.878 | 77 | Relocalization timeout |
| v25 | v24 maps, paired votes allowed from the first audited frame | 24.797 | 73 | Relocalization timeout |
| v26 | v25 maps and handoff, relative pace limit 12 instead of 16 | 18.709 | 65 | Relocalization timeout |
| v27 | v25 maps, geometric votes counted while the next controller confirms | 24.792 | 76 | Relocalization timeout after two live handoffs |

These runs used renderer chunk `3370.ab1c6b1dbe2802ae.js`. V20 switched maps at source time 12.077 s with 0.169° orientation disagreement. It passed the previous collision site and stopped undamaged. The last drive-qualified position was at source time 18.710 s. After 4.334 s without drive qualification, the visual localizer returned a fresh 33-inlier position. The advance was 0.873 local units versus a measured forward bound of 1.160. The two-second controller limit rejected it before testing the distance. In the replay of the same observations, five seconds let that frame cast the first new vote and kept the pedals neutral while waiting for further evidence. The windowed visual lab applies the five-second limit with the existing distance, fresh-pose and independent-vote checks.

V22 resumed driving across a 3.944 s gap between qualified observations near 19 s of the source. It stopped undamaged at 64.178 s of live time with 314 of 483 localized observations and frame age p95 of 199 ms. The laboratory allows the existing bounded pitch probe during recovery after two consecutive low-change intervals on fresh background images with neutral controls. Four recovery nudges were applied after the final loss. They did not recover the pose. In the last 15 s, 65 unknown observations reported post-refinement support as the sole geometry rejection and 13 reported degenerate image support as the sole rejection.

The added curve map covers 17.668–36.920 s with 79 of 79 cameras and 5,777 sparse points. Its overlap with the previous map qualifies only from 26.502 to 31.753 s. The early overlap failed orientation agreement, so this map could not take over at the v22 stop. On 17 moving frames extracted from the v22 capture, the original fixed-focus curve gave 7 proposals near the independent teaching trace. The additional curve gave 4, the bridge 6 and the longer opening map 10. On 16 stopped frames those counts were 1, 0, 0 and 0. On 14 frames from elsewhere on the highway all four gave zero proposals. These are single-frame geometry results scored with the report-only simulator trace. V23 shows the longer map's higher count on v22 frames did not translate to a longer live run.

V25 took the first handoff at source time 10.552 s. Around the second handoff, both trackers returned localized positions on four consecutive fresh observations between live times 72.907 and 73.350 s. Their source-time estimates differed by 0.021–0.036 s. The incoming controller was ready only on the fourth pair. The old gate began accumulating geometric votes at that moment, and the outgoing tracker then lost the pose. This receipt did not record the per-pair transformed position and orientation residuals, so timing agreement alone cannot establish that the second handoff would have qualified. The updated gate counts fresh, geometrically consistent common poses while the incoming controller establishes pace. The transfer still requires a ready plan on the current frame. The receipt now records both residuals for each evaluated common pose.

V27 transferred at source times 10.577 and 24.610 s. The second transfer had a position difference of 0.050 local units and an orientation difference of 1.534°. The scooter retained full health and stopped at 92.55 s of live time. The receipt contains 372 localized observations out of 651 with a frame-age p95 of 217 ms. The independent trace gives a p95 distance to the recording of 4.57 map units. The continuous capture contains 2,245 frames and matches its SHA-256. Control used the canvas and reconstructed camera trace. Road-graph coordinates and simulator speed appear only in setup and diagnostics. The report leaves visual pace blank when the controller has no accepted measurement.

On the final part of v27, the incoming map stopped verifying positions again. The terminal JPEG had 81 tentative matches and a maximum of 29 preliminary RANSAC inliers. Refinement and support checks accepted zero proposals. The offline bridge comparison reused the same decoded frames and geometric checks. Descriptor ratio 0.62 increased the moving-frame count from 13/20 to 16/20 versus 0.68 and still returned 0/19 while stopped. Ratio 0.58 recovered 2/19 stopped frames and 14/20 moving frames. All four variants rejected 14 unrelated frames. These counts are individual proposals, so the results do not establish stable recovery or support changing the live threshold.

Receipts are in `G:/SphereRouteLab/gta-sa-faggio/east-coast-full-throttle-common-focal-v3`. The matching and controller comparisons are `holdout.json`, `highway-v20-coast-replay-5s.json`, `highway-v22-overlap-holdout-v1.json` and `highway-v27-bridge-descriptor-holdout-v1.json`. Browser receipts and continuous captures are in `faggio-east-coast-paced-chain-replay-v19` through `faggio-east-coast-paced-chain-replay-v27`. A whole-route result requires a live arrival in the last window, full source binding, continuous capture and an independent trace check against the recorded trajectory. The last localized time alone is insufficient. The highway has not passed this check.

### Reference-image recovery and preserved tracking experiments

The v27 stop remained within 0.274 map units of the independent teaching trace. Its bridge runtime map already retained all 3,874 rebuilt landmarks. Raising the export quota would not add missing correspondences. A pose-guided descriptor-growth probe changed the moving-frame count from 13/20 to 14/20 and recovered 0/19 stopped images. These probes did not justify a map replacement.

The measured native Reference-LK export preserves per-view observations from the same reconstruction, source images, camera trace and intrinsics. The bridge export contains 82 views, 6,076 landmarks and 26,528 observations. On a separate 151-frame sequential replay of v27, the native solver qualified 87 images against the report-only teaching trace, compared with 21 for the anchored descriptor solver. After the scooter stopped, the counts were 67/105 and 0/105. Native computation p95 was 39.65 ms. Both retained the current-image PnP and temporal checks. Fourteen unrelated frames produced zero accepted proposals in the separate comparison. These measurements concern the saved drive images.

Replacing every map with Reference-LK reduced early-route coverage. On saved v29 images, the sparse opening map qualified all 31 distinct stopped images and native Reference-LK qualified one. A native-first descriptor fallback also failed its comparison on the bridge. It qualified 83/151 sequential images versus native-only 87/151, with zero wrong-time qualified outputs. Two descriptor poses with 76 and 63 inliers disagreed with subsequent native poses and restarted confirmation. The rejected helper and its tests were archived with that experiment and removed from the runner.

| Browser trial | Matching selection | Latest localized source time | Live time to stop | Localized observations | Frame age p95 | Peak diagnostic speed | Live handoffs |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| v28 | Sparse opening and curve, native bridge | 18.726 s | 46.302 s | 243/358 | 205 ms | 78 km/h | 1 |
| v29 | Native opening, curve and bridge | 11.031 s | 30.168 s | 97/239 | 123 ms | 70 km/h | 0 |
| v30 | Sparse opening and curve, native bridge | 21.378 s | 56.763 s | 273/441 | 198 ms | 77 km/h | 1 |
| v31 | Sparse with refresh-anchor retention, native bridge and later maps | 26.053 s | 75.613 s | 322/546 | 215 ms | 77 km/h | 1 |
| v32 | Sparse refresh at 3.2 s, native bridge with neighbouring retrieval | 20.452 s | 38.413 s | 276/341 | 210 ms | 78 km/h | 1 |
| v33 | Native reference images and neighbouring retrieval on every map | 21.569 s | 61.940 s | 265/484 | 151 ms | 78 km/h | 1 |
| v34 | Adjacent-image tracking of verified native landmarks | 21.116 s | 49.102 s | 225/386 | 139 ms | 75 km/h | 1 |
| v35 | Adjacent-image tracking with confirmed anchor ownership | 22.221 s | 48.649 s | 231/385 | 119 ms | 78 km/h | 1 |
| v36 | One extra reference check after an empty geometry shortlist | 16.983 s | 26.496 s | 153/210 | 125 ms | 78 km/h | 1 |
| v37 | Seven-second controller recovery window with the same distance envelope | 21.284 s | 53.013 s | 236/418 | 122 ms | 78 km/h | 1 |
| v38 | Gradient fallback within eight reference checks | 20.709 s | 47.812 s | 220/379 | 128 ms | 78 km/h | 1 |
| v39 | Gradient fallback and a lower visual pace cap of 12 | 23.033 s | 58.985 s | 285/465 | 137 ms | 63 km/h | 1 |
| v40 | Pace cap 12 and a 1.6 s reference refresh | 24.161 s | 68.804 s | 308/541 | 138 ms | 63 km/h | 1 |
| v41 | Sparse opening and curve, native bridge and later maps, visual pace cap 16 | 26.167 s | 92.398 s | 380/736 | 185 ms | 76 km/h | 2 |

V32 and v36 stopped on a controller progress discontinuity after a visual gap. The other listed runs ended on relocalization timeout. All retained full scooter health. Each receipt confirmed unchanged source maps and runtime files. The runner loads only the active and next native cache, prewarms the next cache away from the input loop, and closes the outgoing cache after transfer.

The v31 archive includes the exact JPEGs processed for the last ten observations and last ten qualified observations. From v35 the terminal window retains up to 128 observations. They are written after input release. The bounded archive permits replay with the same worker RGB and capture timestamps. During overlap, the receipt also records the incoming localizer's candidate and rejection diagnostics.

At the v31 stop, the correct bridge reference views ranked 31st and 51st in the global thumbnail retrieval. The top-three search therefore omitted them. A separate experiment adds at most five neighbouring references around this solver's own previously localized view, alongside all three global candidates. This context selects images for measurement. It cannot provide a current pose, vote or input permission. In the 205-frame v31 replay, the initial comparison qualified 110 images versus three for global-only retrieval. The neighbouring search qualified 101/121 stopped images and sustained 67 consecutive qualifying observations over 8.25 s. Repeating with a two-second expiry and the actual laboratory helper preserved every pose outcome. Its measured computation p95 was 71.43 ms. The maximum used hint age was 1.083 s. Fourteen unrelated frames produced zero geometry proposals after the same history. Unit checks also cover cross-capture retirement, future images, competing geometry and a 23-inlier pose that cannot create the retrieval hint.

A separate 94-frame v31 comparison tested descriptor refresh intervals of 0.8, 1.6 and 3.2 seconds while requiring fresh absolute map-anchor PnP on every image. Qualified counts were 35, 36 and 56. The gain occurred after the scooter stopped, and did not establish improved moving accuracy. All variants qualified 15 images within 0.5 s of the independent source-time estimate. Sixteen unrelated frames were rejected by every variant. Retaining old anchors during a successful descriptor refresh changed the counts to 34, 35 and 55, so that implementation was archived and removed from the pending core changes. V32 did not establish a live improvement from the longer descriptor interval.

An independent v29 opening replay used 100 frames over live time 10–30 s, beginning with an empty observation history. Native neighbouring retrieval qualified 26/100 images versus global-only 10/100, and 5/75 stopped images versus 1/75. Its last qualified source time was 11.206 s. Fourteen unrelated images returned zero proposals. V33 subsequently passed the first live handoff at source time 11.042 s, then lost native reference correspondences on the curve.

V34 transported up to 512 already verified native landmarks between adjacent live images and solved absolute current-image PnP against their fixed 3D coordinates. Reference verification remains mandatory after 0.8 s. A failed reference refresh clears the tracked anchors. The v34 live receipt exposed a state error after two missed observations. A newly confirmed pose had three votes, but the oldest vote dropped out before the next solve. The old implementation then refused to track that confirmed image. V35 binds tracking permission to the immediately preceding accepted anchor image. It used temporal flow for 187 observations, including one with two prior votes. The active confirmation rule remains three distinct verified images in five slots.

V35 lost localization at live time 33.563 s and rolled to rest in its lane. The post-input diagnostic position stayed within 0.40 map units of the teacher trace at sampled points during the loss. An exhaustive diagnostic on 23 selected post-loss JPEGs found strict geometry on 19. The earliest successful sampled image came at 35.863 s. Each success used reference 51, which ranked fourth by thumbnail distance and was omitted from the live shortlist. A replay of all 128 exact worker JPEGs with the original v35 code reproduced zero localized observations after the loss. Evaluating one additional reference only when the original candidates produce no verified proposal raised this to 72/121, with zero qualified estimates outside the 1.25 s report-time tolerance. The first recovered confirmed pose used 32 inliers on sequence 871. Unchanged PnP and confirmation gates still evaluate the added candidate. On a smaller 24-image comparison, pooling adjacent references improved 19/24 to 20/24 and increased computation p95 from 85 to 116 ms. The pooling experiment remains offline.

V36 stopped earlier, at source time 16.983 s. Its third current-image pose vote had 77 inliers, but arrived 5.867 s after the last pose that authorized input. The scooter had already coasted to 0 km/h. The recorded centre displacement of 0.976 map-scale units exceeded the ordinary 0.827-unit step gate and remained inside the measured 1.160-unit forward reach. A controller-only replay reproduced the rejection with the five-second allowance. Seven and eight seconds both admitted the recovered image as the first of three required movement votes while keeping pedals neutral. The chained browser experiment now uses seven seconds. The original distance envelope, time-of-frame and vote gates still apply. A separate attempt to enrich temporal anchor sets from neighboring views added one valid image to the v35 checkpoint and lost one at the v36 checkpoint. It was not selected for live use.

V37 resumed following twice after a localization loss, then stopped after the third. The last input-authorizing image used 40 inliers. The following mandatory reference refresh produced a geometrically verified candidate whose estimated movement exceeded the local motion envelope. Only four provisional poses and zero localized poses followed before timeout. On the 128 exact worker frames, the existing rank-four search confirmed zero of the 121 frames after the live loss. Ranking masked unsigned gradients only after an empty geometry search confirmed 26, with a longest streak of nine and no qualified result outside the report-time tolerance. Computation p95 was 119 ms on one CPU thread. Extending the last-view hint to 15 s confirmed zero. The gradient fallback uses up to three additional distinct views within the same eight-candidate budget. Each candidate uses the existing geometric, motion and current-evidence checks.

V38 ran the gradient fallback on 91 observations and localized on none of those observations. In the exact stopped-image sweep, all 88 references together provided four valid geometric proposals on 12 distinct worker images. The four successful images used the same reference, which ranked seventh to eleventh by thumbnail and 24th to 26th by gradient distance. For seven of the remaining eight images, the same reference retained 45–49 LK tracks and failed the required image-space spread. V39 reduced the visual pace cap from 16 to 12 and got farther. Its final views 48–49 were already present in the candidate list. The verified pose gate rejected their correspondence sets. Wider retrieval alone does not repair that loss.

An exact 26-image v37 checkpoint replay compared the 0.8 s native refresh with 1.6 and 2.4 s under the same current-image PnP and motion checks. It recovered 6/26 versus 14/26 for either longer interval. The first four extra localized poses used 40, 38, 29 and 24 inliers. The next image had only 21 surviving tracks. The 1.6 s interval is exposed as an opt-in browser comparison. V40 passed source time 24.0 s, the start of the second audited overlap. Both localizers then lost geometry, so the second transfer did not occur. Its receipt retained full scooter health and unchanged sources and runtime.

The causal search with two additional forward reference indices localized once on 121 exact v38 post-loss frames and zero times with 24 inliers on 120 v39 holdout frames. The tested [XFeat model](https://arxiv.org/abs/2404.19174), sampled at the existing native landmark pixels, verified zero poses across 33 exact worker images and six outside-window controls. This all-view CPU implementation took 338 ms at p95. The existing epipolar provider produced six geometric poses versus two for the native search across a separate 12-image sample. Both rejected six negative images. Its standalone p95 was 172 ms. Three of five additive poses would have exceeded 250 ms with serial fallback after the native search, before transport overhead. These single-frame comparisons do not qualify a control-path change.

A separate sequential v39 check switched to epipolar measurement after two missed observations, without running native retrieval on the same frame. It confirmed 30/80 exact images after loss, versus 0/80 for the native search, with an estimated ingress-to-decision p95 of 247 ms and three stale images rejected. The first confirmation came 0.75 s after the last live following image. It was followed by six confirmed images. This experiment measured the localizer and excluded the browser apply round trip.

V41 completed the second transfer with 0.131 reference units of position difference and 3.504° of orientation difference. It issued throttle again after two stops in the bridge window. It ended at zero speed and health 1000. The last input-authorizing pose estimated 26.167 s of source progress. The nearest sample on the independent teacher trace was 25.043 s, with a 1.59-unit lateral distance at that observation. This discrepancy limits the use of estimated progress as a travel metric. The continuous recording contains 2,240 video frames and matches its SHA-256. The health receipt records no damage or vehicle loss. It does not measure every physical contact.

An exhaustive sweep of 82 bridge references on eight distinct exact v41 stopped images gave zero poses with at least 24 inliers. One reference produced 21–23 inliers near the independent teacher time on three frames. Another produced 22–23 inliers about 2.7 s ahead on three frames. Lowering the support floor would make both hypotheses eligible. The v39 epipolar switch did not transfer to this bridge. In 64 consecutive post-loss v41 observations, native tracking qualified one and the epipolar switch qualified zero. With archived ingress estimates their p95 ages were 241 and 255 ms respectively.

An appearance-bank experiment added only measured intermediate H.264 source images with original native XYZ. Twenty-one of 22 images passed disjoint landmark holdout and bracketed-route checks. In the current production-shaped eight-candidate lab policy, the extra images improved v38 moving-loss localization from 6/48 to 10/48, produced zero additional qualified poses for v39 or v40, and recovered no stopped tail. All opening controls remained rejected. The sidecar remains an offline experiment.

On the bridge, 18 measured midpoints passed source geometry checks. Reserving up to two fallback slots for midpoints near the last own pose increased v41 post-loss localization from 1/119 to 54/119 at a ±1.25 s report tolerance. At ±0.5 s both produced zero. The added confirmations systematically led the teacher trace by 1.00–1.17 s. Co-visible pooling selected an even farther alias on 13/16 checked post-loss frames. Neither experiment was enabled for movement.

A separate report-only alignment used 55 original video-clock viewer positions to align the sealed bridge cameras. It measured a 4.22-map-unit p95 residual on 27 held-out source positions. The last drive-authorizing pose was 31.60 map units from the independent live viewer position after this alignment. The first large forward error had already appeared on a direct reference resection after a stop, and subsequent absolute temporal PnP followed that branch. The live map transfer and lower frame latency do not establish longitudinal position accuracy. The geometry comparison is saved as `highway-v41-bridge-independent-alignment-v1.json`.

Evidence recipes and JSON reports are under `G:/SphereRouteLab/gta-sa-faggio`. The relevant names include `highway-v31-bridge-native-hint-real-helper-v1.json`, `v35-exact-oracle-v1.json`, `highway-v35-exact-native-rank4-ab-v1.json`, `highway-v35-curve-adjacent-pooling-ab-v1.json`, `highway-v36-controller-coast-replay-v1.json`, `highway-v37-exact-native-recovery-ab-v1.json`, `highway-v37-curve-reference-refresh-ab-v1.json`, `highway-v38-exact-rest-reference-sweep-v1.json`, `highway-v38-v39-xfeat-landmark-descriptors-v1.json`, `highway-v38-v39-epipolar-proposals-ab-v1.json` and `highway-v39-sequential-epipolar-switch-ab-v1.json`. Browser captures and receipts are in `faggio-east-coast-paced-chain-replay-v28` through `faggio-east-coast-paced-chain-replay-v41`. The original 120.077728 s highway recording still requires a complete collision-free live pass.

### Independent pose scoring across routes

`audit_drive_poses` scores the camera center of each localized observation against the rounded viewer position logged after the command. It binds the original video, its frame index, the map pinned in the run receipt and the observation's map and frame identity. It fits the similarity on two thirds of the source cameras and scores the remaining third before using the alignment to compare live poses. A reported following position also requires the browser freshness interval and the recorded controller's following decision. This measures decision evidence at the observed position. Coordinates can be rounded and delayed by the viewer. The five-unit threshold below applies to the audit. The solver receives no viewer coordinates and the test does not set a runtime tolerance.

| Archived drive | Source coverage and finish | Alignment held-out p95 | Following XY error p95 | Following observations above 5 map units |
| --- | --- | ---: | ---: | ---: |
| City v3, seed `1521915279` | 85.092 s source, confirmed finish at 107.879 s of replay | 2.47 | 2.46 | 0/994 |
| City v9, same independent source | Confirmed finish at 99.695 s of replay | 2.47 | 2.44 | 0/881 |
| Highway v41, bridge window | Original 120.078 s source, replay ended at 92.398 s wall time | 4.22 | 32.02 | 19/19 |

Highway opening and coastal curve have alignment p95 errors of 14.56 and 6.32 map units on their held-out teacher positions. The report displays those estimates with a separate color and does not use them to assess the five-unit threshold. The city runs are an independent route control with the sparse tracker. They predate the native evidence change below.

Generate the JSON and its figure from the lab's existing run folders.

```powershell
python -m scripts.pilot.browser_route_lab.audit_drive_poses --teacher $teacher --run $run --error-budget 5 --output $audit
python -m scripts.pilot.browser_route_lab.plot_drive_pose_audit --audit "Run" $audit --output $figure
```

The figure accepts repeated `--audit LABEL FILE` arguments for comparison. The measured results are `highway-v41-absolute-pose-audit-v1.json`, `city-v3-absolute-pose-audit-v1.json`, `city-v9-absolute-pose-audit-v1.json` and `highway-city-absolute-pose-comparison-v2.png`.

### Repeated measured support after visual loss

Six RGB-distinct observations at the end of v41 had exactly the same 33 world-to-image inlier pairs from one native reference. Two of those observations authorized throttle at a 31.60-map-unit error. Repeating three distinct RGB hashes confirmed that pose without adding any different geometric measurements. A separate dispersion check found that a simple screen coverage threshold also removes good city observations.

The lab option `--reference-distinct-support` with `--reference-temporal` withholds a pose vote during acquisition when it repeats an exact set of XYZ and pixel pairs in the existing five-slot, one-second window. It compares the measured pairs regardless of order. Unknown or expired evidence still leaves movement unconfirmed. The option uses the existing confirmation budget and is disabled by default.

The exact JPEG replay `highway-v41-exact-distinct-support-observe-ab-v1.json` started both localizers at archived unknown observations and passed nine consecutive RGB-verified worker images, sequences 1827–1851, through `observe()`. The baseline reproduced nine original states, inlier counts and pose outputs, including four localized observations. The option produced zero localized observations and no more than one vote at a time. This replay did not send input. Eight earlier high-error movement observations on this bridge used varying inlier pairs, so exact deduplication does not address that failure. Next test wider independent geometry or verified displacement across a gap. Similar appearance and consistent reprojection can recur at distinct locations, as studied by [Zaffar et al.](https://openaccess.thecvf.com/content/CVPR2024/papers/Zaffar_On_the_Estimation_of_Image-matching_Uncertainty_in_Visual_Place_Recognition_CVPR_2024_paper.pdf).

The strict native export rejected the archived city model with `component_merge_duplicate_image_observation`. The existing whole-track filter removed 4,409 tracks containing repeated image observations and 1,293 with fewer than three views from an isolated copy. The result kept all 215 source cameras, the original intrinsics and every retained XYZ and image measurement. The unchanged export audit measured 59,732 reciprocal observations and 2.04 px p95 reprojection error. The city map previously used in live trials was preserved. The derivative is a diagnostic cache under `city-v9-native-reference-lk-filtered-v1`.

Both native policies replayed 12 exact city v9 JPEGs in three temporally adjacent groups, including the eight-frame startup. Both produced the same poses and votes and confirmed the same startup frame with 234 inliers and an independent XY error of 2.30 map units. The option withheld no votes. The two shorter groups contained two frames each. They cannot establish three confirmations from a reset, so this checks startup on a separate route and leaves full city traversal and positive post-loss recovery unverified. The report is `city-v9-native-reference-lk-filtered-v1/exact-city-observe-ab.json`.

### Candidate recall at the earlier highway loss

The last strongly supported position before the earlier jump selected segment 5. Its reference fell outside the existing two-second retrieval hint by the time of reacquisition. On exact worker image 1627, the usual three gray references produced a pose about 31 map units from the independent position. Adding the last localized reference as a fourth candidate produced a separate 38-inlier pose about 9 map units away. The existing ambiguity rule withheld both poses. The same one-slot check withheld the candidate on four aligned H.264 frames near the initial wrong acquisition. Those frames are recompressed proxies. Exact worker image 1630 still returned the original wrong branch. The median cost of the native reference measurements rose from 38.0 to 46.8 ms with one OpenCV thread across six comparisons. The measurement excludes ingress and actuation.

The extra reference is a possible retrieval cue after loss. Neither the age of the old hint nor support for either branch currently establishes reacquisition. The comparison remains report-only in `highway-v41-frozen-reference-shadow-v1.json`.

The same per-image comparison on 36 exact city frames kept all 33 qualified poses within five map units of the independent position, including three frames after observation gaps. Their prior segments came from the original sparse run and their gaps were shorter than on the highway. For 16 city frames with an active fourth candidate and a baseline pose, median LK/PnP time rose from 39.0 to 53.3 ms. The positive control is `city-v9-frozen-reference-shadow-control-v1.json`.

The experimental `--reference-loss-context` mode now runs that comparison in the native temporal localizer. During reacquisition, when the latest confirmed reference is older than two seconds and at most five seconds old, it may contribute one additional current-image PnP check. The normal global shortlist runs first. The additional view can expose a conflict with an otherwise unambiguous result. It cannot supply the winning pose. The eight-view cap and the existing frame and vote rules still apply.

The replay `highway-v41-city-v9-bounded-loss-reference-observe-ab-v1.json` exercised both options through the actual localizer. With exact JPEGs for observations 1627–1648, the extra view vetoed the first fit. Both cold-start branches stayed below three votes. A second sequence used time-aligned H.264 proxies before the first exact JPEG, then the same exact JPEGs. The baseline returned ten localized poses about 32 map units from the observed position. The extra check detected five conflicts and returned zero localized poses. An incorrect preliminary fit at observation 1630 still passed. The original JPEGs for observations 1615, 1618 and 1621 are unavailable, so the beginning of that recovery has only proxy evidence.

For the later exact nine-frame highway sequence, the old reference had expired. The previous deduplication option retained the same result, zero localized poses with the two options together versus four in the baseline. The city control used 40 exact JPEGs and a deliberately aged 3.5-second hint. It exercised 16 added checks and reproduced the same states and poses on all 40 frames. Original city hint ages were below one second. The replays fix the observation clock and establish no live deadline or traversal result. Both options remain lab switches.

### New browser drive with both recovery checks

Run v42 stopped before input after the public viewer replaced its renderer. The
verified replacement `2989.6de03664fa990c16.js` has SHA-256
`7fa5c3c8615e894662e21e6f55a64616e070931bd4ed2556f0a0af39deb75be0`.
The local browser patch retained the existing lighting getters and read-only
headlight diagnostic. Run v43 confirmed 12:00, clear weather and headlights off.
Its command used the v41 map chain and visual pace cap with both
`--reference-distinct-support` and `--reference-loss-context` enabled.

The scooter switched to the bridge map at 91.69 s of drive time and reached
24.889 s of the 120.078 s recording. It stopped on relocalization timeout at
109.23 s, at 0 km/h and health 1000. Source-age p95 was 214 ms. The receipt
binds the source video and runtime. Browser coordinates were recorded after each
decision for evaluation. The controller estimated position and pace from video.

On the bridge all 17 poses that allowed motion exceeded the five-unit XY audit
budget. Their p95 was 14.00 map units. The v41 comparison was 32.02 units across
19 such poses. Run v43 drove a different trajectory with a newer renderer. Its
older-reference conflict check ran zero times and its duplicate-support check
withheld zero votes. These results do not attribute the observed difference to
either experimental check. The opening and curve map alignments still had
held-out p95 errors above five units.

An exhaustive offline sweep used eight hash-verified worker JPEGs spanning the
last confirmed bridge pose, the loss and the stop. Across all 82 native reference
views, the last confirmed image (sequence 2254) reproduced 34 inliers on its
existing reference. Each of the next seven images produced zero verified poses.
The compact RootSIFT map produced 46–75 inliers on those same eight images across
descriptor ratios 0.62, 0.68 and 0.74, with 6.13–8.84 map units of XY error after
alignment. This fallback has usable correspondences but still misses the audit
budget. It was evaluated offline and did not send input. Candidate expansion or
descriptor ratio alone has not recovered a qualified bridge pose in this sample.

Evidence under `G:/SphereRouteLab/gta-sa-faggio` includes
`highway-v43-absolute-pose-audit-v1.json`, `highway-v41-v43-pose-comparison-v1.png`,
`highway-v43-exact-loss-reference-sweep-v1.json` and
`highway-v43-exact-loss-rootsift-v1.json`. The original continuous video and
receipt are in `faggio-east-coast-paced-chain-replay-v43`.

### Capacity screen at 5 observations per second per stream

The city v9 live receipt contains 785 successful map-anchored flow calls. The recorded median for flow and PnP is 3.33 ms across 790 attempts. There are 143 descriptor passes. Their SIFT extraction takes 70.21 ms at median and 91.56 ms at p95, and candidate matching and PnP take 14.37 ms at median. These are wall times in the original single-browser run.

The concurrent replay uses a 6.4-second interval from the city's archived H.264, sampled at 5 Hz and re-encoded to JPEG before timing. Independent trackers share one read-only map in one process. Each stream supplies only its latest waiting image. The Ryzen 7 7700 process is limited to four logical CPUs and uses at most four workers with one OpenCV thread each. Each measured case offers five seconds of frames, applies the existing 250 ms frame-age limit and excludes the browser, emulators, transport and reconstruction. Pre-roll consists of 5–8 prior frames, with 0/3/5 trackers already localized at the measurement boundary.

| Simulated streams | Offered images | Fresh localized | Discarded before solve | P95 age from JPEG ready | Peak process private memory |
| ---: | ---: | ---: | ---: | ---: | ---: |
| 1 | 25 | 18 | 0 | 201 ms | 247 MiB |
| 10 | 250 | 6 | 137 | 529 ms | 606 MiB |
| 20 | 500 | 6 | 324 | 522 ms | 697 MiB |

A repeat with 12–15 pre-roll observations per tracker produced 22/2/2 fresh localized observations and 202/555/521 ms p95 age. The exact-JPEG stress case with re-clocked archive gaps exercised descriptor search instead of flow and qualified no poses. Both continuous replays are short and share the same map. They establish a bottleneck in the tested four-CPU worker setup, with long descriptor passes and stale frames reducing effective tracking throughput. Full workstation sizing needs sustained runs with distinct routes, real streams, an emulator load and simultaneous reacquisition. The reports and recipes are `city-v9-continuous-proxy-capacity-20261111-v1.{json,py}`, `city-v9-continuous-proxy-capacity-20261111-v2.{json,py}` and `city-v9-latest-frame-capacity-20261111-v1.{json,py}`.

A matched comparison under the same workload used the filtered native cache for reference LK, 1.6-second refresh and exact support deduplication. The two variants received the same sampled camera images, pre-roll, 5 Hz per-stream cadence and CPU limits. Frame age includes queue time and is measured on completed observations. Peak private bytes include the test process and its map.

| Streams | Sparse fresh localized | Native fresh localized | Sparse/native p95 age | Sparse/native private peak |
| ---: | ---: | ---: | ---: | ---: |
| 1 | 22/25 | 19/25 | 201/107 ms | 252/241 MiB |
| 10 | 2/250 | 151/250 | 537/267 ms | 591/296 MiB |
| 20 | 2/500 | 32/500 | 513/287 ms | 748/329 MiB |

At ten streams the native variant produced 2.95 fresh localized positions per second per stream on average. At twenty it produced 0.30. Its largest observed position error was 3.40 map units, compared with the same post-run viewer positions after independent alignment. On the 18 observations accepted by both variants at one stream, the median native-minus-sparse error was −0.02 map units and the maximum increase was 1.14. There were two comparable accepts at each higher load. The single-stream result trades three confirmations for faster responses in this sample. The trial changes both the localization family and its refresh policy. It leaves sustained multi-route capacity and end-to-end latency unverified. Use `city-v9-native-proxy-capacity-20261111-v1.py` with `sparse` or `native` and compare the corresponding JSON files.

## Highway steering and recovery checks

The v43 receipt contains nine following observations where the scaled live pursuit
requested at least 0.10 steering in one direction and the addition of the
recorded heading preview reversed the command. At sequence 2254 the scaled
pursuit was +0.140 and the preview was −0.158. The lab now reduces opposing
preview continuously as live pursuit grows, with full preview retained for
aligned corrections. The v45 windowed experiment also limits positive analog
pedal demand from 0.30 at the 24-inlier floor to 1.0 at 48 inliers. Input still
requires a fresh, accepted pose and speed plan. The cap leaves braking unchanged.

| Run | Maximum input-authorizing source position | Terminal state | Browser age p95 |
| --- | ---: | --- | ---: |
| v43 | 24.889 s | Relocalization timed out on the bridge | 214 ms |
| v44 | 19.978 s | Relocalization timed out on the coastal curve | 240 ms |
| v45 | 24.741 s | Progress discontinuity after loss on the bridge | 212 ms |
| v47 | 22.468 s | Relocalization timed out on the coastal curve | 190 ms |

The recordings used the same pinned renderer at 12:00 with clear weather and
headlights off. V44 first tested attenuation of both aligned and opposing
preview. V45 tested attenuation of opposing preview and the positive pedal cap.
Neither receipt contained a reversal of a live pursuit request of magnitude
0.10 or higher. The v45 terminal pose reported 27.589 s, with the actual scooter
closest to source 24.744 s at a 1.69-unit lateral distance. Its inferred XY
position was off by 80.29 map units. The controller rejected the jump before
input. All 17 v45 bridge poses that authorized following exceeded the 5-unit
audit budget, with a p95 error of 13.72 units.

At the v44 stop, the measured Reference-LK index on the same coastal-curve
geometry confirmed 76/76 exact archived images in a continuous replay, with
73 within the XY budget. Cold replays beginning at sequences 1163 and 1172
reached three votes after 0.346 and 0.359 s, at 1.98 and 3.66 units of XY error.
Adding the original descriptor solver's full age to the new solve missed the
250 ms budget. The lab can prewarm an explicitly bound Reference-LK cache and
give it the next fresh observation after repeated geometry misses and a
stationary image check. Each solver acquires its own confirmation history.
The controller preserves its progress and canonical source binding across the
switch. V46 exposed a binding error in the first implementation and was
excluded from comparison because the lab source changed during the run.
V47 switched after sequence 972 and resumed movement at sequence 988. It
produced 75 localized observations after the switch and 41 following plans
before the next loss. The independent audit accepted 28 of those 41 positions
within 5 map units. Their p95 error was 14.41 units. This confirms a live
recovery of input and leaves localization accuracy and continuous completion
unresolved. Replaying the original sparse solver on 64 distinct v47 images
after the switch produced zero poses within the audit budget. The live
Reference-LK path qualified six of those same frames. Neither qualified any
of the 24 distinct frames sampled from the tail. Switching back to the
original solver does not resolve the observed final loss.

On the bridge, an image-only offline sweep split exact descriptor matches into
three folds before PnP. It ranked focal candidates by withheld reprojection
support. Post-run viewer coordinates scored the selected estimate. The 5-unit
budget passed on 8/8 v41 frames, 7/8 v43 frames and 12/12 later v45 frames.
The seven v44 curve frames produced zero within-budget poses in this sweep.
Three of four independent city control images qualified with the original
focal length, and eight highway images tested on the city map produced no
accepted hypotheses. The wider sweep took 338–370 ms at p95 on the sampled v41
and v43 bridge frames. It remains an offline diagnostic.

A source-video check withheld 45 original frames that were absent from the
reconstruction, across the first and later parts of the bridge, the curve and
the city control. All four groups independently selected the original focal
length by withheld reprojection support. A fixed change at map preparation
would therefore conflict with the source observations. The bridge candidate
needs to be estimated from live pixels and qualified against fresh support.
Reducing the focal sweep to a fixed factor and three candidates lowered p95
to 211–231 ms before browser overhead. At the 24-inlier and 5-unit thresholds,
the strongest tested fixed options covered 3/8 v41, 8/8 v43 and 7/12 v45.
No one fixed setting matched the wider offline comparison.

Receipts and recipes are in `G:/SphereRouteLab/gta-sa-faggio`. The focal
comparisons are `highway-v43-query-focal-holdout-v1.json`,
`highway-v45-query-focal-holdout-v1.json` and
`highway-bridge-focal-holdout-v1.png`. The preparation and latency checks
are `highway-source-video-focal-check-v1.json` and
`highway-bridge-fixed-query-focal-latency-v1.json`. The fallback comparison is
`highway-v47-curve-sparse-counterfactual-v1.json`. The v44, v45 and v47 pose
audits and continuous browser videos are retained. The 120.078-second route
still requires arrival in the final window with an independent trace check.

### Reachable pose candidates and focal recovery

Three consecutive v45 bridge images voted for the same wrong section. The
candidate displacement was 2.9–3.1 times the forward-coast envelope from the
last control-qualified pose. The browser lab now has an opt-in
`--constrain-pose-candidates` check. It uses the existing controller envelope
before ranking measured candidates or admitting confirmation votes. This check
does not move the anchor or authorize input. A newly acquired overlap window
still searches its map without the active window's progress constraint.

The exact v45 JPEG replay reproduced all three false votes with the original
policy. With the new check, all three were rejected before voting. The replay
found no accurate candidate on those three images. The replay and decoded-frame
hashes are in `highway-v45-motion-envelope-replay-v1.json`.

| Live browser run | Last progress in the source | p95 frame age | Vehicle health | Outcome |
| --- | ---: | ---: | ---: | --- |
| v49 with the candidate check | 18.777 s | 219 ms | 1,000 | Localization timed out on the coastal curve |
| v50 with the check and curve Reference-LK fallback configured | 14.034 s | 250 ms | 1,000 | Localization timed out before the fallback switched |

Neither run reached the bridge or recorded a candidate rejection by the new
check. They establish a separate failure before the bridge. The v50 log also
contains 51 unconfirmed visual-speed plans in the curve window. Extending the
history interval in a replay recovered some estimates and also admitted an
unreliable estimate after a gap, so the live interval stays at its prior value.

The v50 stop exposed a separate scheduling bug. A partial confirmation or a
duplicate image reset the consecutive-miss counter. The original switch failed
all three observed stationary checks even though the vehicle remained neutral.
The revised switch retains up to eight distinct fresh loss or incomplete pose
observations over 1.5 seconds of neutral waiting. A duplicate image cannot
add evidence. Switching still requires measured stationarity, released controls
and a fresh image. The alternate starts its own confirmation on the next frame.
The eligibility replay passed all three recorded checks at sequences 965,
1032 and 1134 (`highway-v50-recovery-eligibility-replay-v1.json`). It evaluates
the switch condition using the existing capture and does not simulate movement.

Live v51 switched after sequence 1129 and resumed at 1145. It produced 21
following plans after the switch and reached 21.750 s of the 120.078 s source
(18.11%). Its p95 frame age was 212 ms, vehicle health remained 1,000, and
the source and runtime hashes were unchanged. The independent XY proxy put
11 of the 21 following poses within 5 map units, with p95 error 14.41 units.
The held-out alignment on this window has its own p95 error of 6.32 map units.
After the last following plan, 97 of the next 120 observations produced no
verified candidate. The vehicle remained near the recorded curve through the
timeout. These results verify live switching and renewed input, while the
position error and the second loss still prevent route acceptance.

A replay that fit the live focal length and pose on one set of 2D–3D matches
and checked reprojection on disjoint image tiles produced 8/8 v47 tail poses
within 5 map units. Fixed-focal replays that added intermediate reference
images produced 0/8. Using the estimated focal length as a prior on the next
seven images, LK and a new absolute PnP solve passed 7/7 in 2.6–3.4 ms per
image. This is the time for the subsequent tracking step on archived images.
It excludes initial focal search, browser delivery and input. The scooter was
stationary during these samples. The adaptive approach also passed 8/8 v41,
7/7 post-loss v43 and 12/12 later v45 bridge images, and 0/12 v49 curve
images. On four v44 controls the fixed-focal native tracker passed 4/4 and
the adaptive approach passed 0/4. This supports evaluating both methods on
fresh frames with separate evidence and preserving the original map geometry.
The adaptive approach remains outside the live control path.

On 17 saved v51 frames, the adaptive replay reached the 5-unit XY budget on
11/17, including all five sampled while the scooter coasted after the last
input. The same solver with fixed focal length reached the budget on 0/17.
Its p95 compute time was 195 ms on two OpenCV threads, before browser transfer
and input. This experiment has no timing or control admission authority.

The comparisons are in `highway-query-focal-refine-disjoint-v6-1.0-2t.json`,
`highway-v47-v44-adaptive-focal-flow-v1.json`,
`highway-v49-query-focal-and-negative-v1.json`,
`highway-visual-pace-replay-v1.json` and
`highway-v51-tail-disjoint-adaptive-focal-v1.json`. The v49–v51 independent pose
audits and command recipes and the v51 road graph are retained in the lab
directory. The corresponding browser run folders retain their full captures.

### Preparation boundaries and a repeatable focal experiment

The highway teacher uses the GTA road graph to produce the recording. Its
route coordinates and inputs are absent from the reconstruction job. The
route of the replay comes from camera poses reconstructed from H.264. The
seven windows, two shorter replacements, and the selection of caches and
shared calibration for the curve and bridge were laboratory choices. The
normal web path automatically prepares a single compact map. Automatic
window choice, fallback reconstruction, overlap acceptance and cache creation
as one product for a long recording still need end-to-end implementation.

The seven v51 jobs have `mask: none` for reconstruction. Each compact live
profile has full-frame ROI and the legacy watermark exclusion in the bottom
2.5%, with the standard feature-mask erosion at its boundaries. No semantic
road mask is applied. The points come from trackable image patches. Long
straight stretches of repetitive pavement, far structures and open water
offer weak translation evidence. Store old 3D landmarks with their visibility
and use them to propose where to search when the view overlaps again. Current
image measurements are needed to verify the proposed pose. ORB-SLAM3 uses
covisible views to reuse map evidence across time. A monocular teach-and-repeat
system also demonstrated local ground geometry as an additional constraint,
under a known camera-to-vehicle relationship and a model for surface uncertainty.
Road edges can constrain heading and lateral offset. Repeated edges on a
straight road offer little evidence of progress along it. An inferred edge
would therefore complement local landmark tracking and the recorded turn
preview. The live experiments here still use the camera trace for preview.
[ORB-SLAM3](https://arxiv.org/abs/2007.11898) · [Local ground planarity](https://arxiv.org/abs/1707.08989)

The opt-in `replay_query_focal` module reuses the existing exact descriptor
matching and current-image absolute LK/PnP. It compares fixed and estimated
query calibration on disjoint image tiles. The focus estimate and the 3D
coordinates stay separate. The calibration is carried only as a prior to
re-estimate pose from a newer archived image with a different decoded RGB
digest, within the same capture and map window. Simulator XY is used to score
results and is absent from fitting and ranking. This is an offline experiment.
The algorithm fits pose and focus with bounded nonlinear refinement. Minimal
PnPf solvers are a separate option for reducing the initial cost.
[Pose and focal-length estimation](https://www.cv-foundation.org/openaccess/content_cvpr_2014/html/Zheng_A_General_and_2014_CVPR_paper.html)

| Source | Seed poses within 5 units, fixed / adaptive | Immediate successor within 5 units, fixed / adaptive |
| --- | ---: | ---: |
| v51 second loss and controls | 0/17 / 11/17 | 0/15 / 9/15 |
| v47 stationary tail | 0/8 / 8/8 | 0/7 / 7/7 |
| v44 controls | 0/4 / 0/4 | 2/2 / 0/2 |

The fixed seed uses the compact descriptor proposals. The successor A/B
uses identical seed anchors and changes only the query calibration. The
independent viewer alignment has a p95 of 6.32 units on these curve samples.
On two v51 replays the reusable script measured 229–243 ms p95 for the warm
initial search and 4.36–4.87 ms p95 for adaptive LK/PnP on the next frame. The
first seed also included one-time initialization and took about 701 ms. A separate stricter
chronological replay on moving v51 seeds used disjoint landmark IDs during
successor checks. It passed the XY budget on 29/30 overlapping transitions
across 18 distinct images, with p95 update compute of 7.98 ms. The same
disjoint reprojection check passed 5/5 v44 transitions with biased poses.
Evaluate the two calibration hypotheses with independent scene evidence and
motion history before live use. The late v51 adaptive positions can also lie
behind a previously biased reported source time. Skipping that check or
forcing progress forward would mask the mismatch.

Measure cold relocalization separately from ordinary tracking. A reusable
live design can budget recovery off the control path and bound per-session
searches while fresh frames use the cheaper local tracker. This iteration
has no multi-window CPU, memory or end-to-end command latency measurement.
The receipts are `highway-v44-reusable-focal-replay-v1.json`,
`highway-v47-reusable-focal-replay-v1.json`,
`highway-v51-reusable-focal-replay-v2.json`, and
`highway-v51-adaptive-anchor-continuation-v2.json`.

## Reproduce in the isolated browser lab

Use a Python environment with Playwright, OpenCV matching the prepared map, and the local Sphere runtime dependencies. Run the plotter with Matplotlib. Keep the inspected vendor assets, recording, reconstruction and results in the ignored local pilot directory.

```powershell
$lab = '.local-pilot/gta-sa-textured-assets-20261107-v1/browser-lab'
$run = "$lab/runs/faggio-visual-day-repeat"
$record = "$lab/runs/faggio-day-clear-off-teacher-v5"
$job = "$lab/runs/faggio-day-clear-off-teacher-v5-reconstruction-v3/.local-pilot/reconstruction-jobs/browser-recording"
python -m scripts.pilot.browser_route_lab.follow_faggio --job $job --record $record --output $run `
  --renderer "$lab/public-world-client-ab77632364d3.js" --seconds 180 --speed-cap 25 `
  --analog --lookahead 1.25 --steering-gain 2.4 `
  --report-roads "$lab/roads-3e5bee197f05.bin" --report-teacher "$lab/runs/faggio-road-graph-day-5min-v1"
```

`--parent-record` binds a slice to the original spawn and speed timeline. Use `--analog-pedals --end-handbrake --record-drive` for the native trigger and original canvas capture. `--observation-hz 8` selects the faster request cadence for controlled comparisons. Repeat `--next-job` for each following window to require the full source interval and pass all overlap checks before driving. Validate the finished run from the saved receipt and continuous capture before commissioning a new independent route.

For a checkpoint trial, use the same verified chain with `--visual-pace-limit`, `--camera-diagnostic` and `--lab-start-frame N`, where `N` is an interior zero-based frame index in the parent recording. Use a fresh output directory for each trial. The laboratory uses the recorded viewpoint to place the scooter and choose the initial map window. The controller starts a new episode and acquires its pose from the live image. The receipt records the requested placement and the camera after mounting. Compare these with the first recognized position and report any skipped distance separately from driven coverage.

When the pinned learned matcher completed geometric verification before a failure, run `python -m scripts.pilot.browser_route_lab.recover_window --source <existing-job> --job <new-job>` with the same lab interpreter. This retries global optimization from a verified copy of those measurements and runs the normal sparse and runtime-map checks.

In the lab environment with SciPy installed, replay query calibration on a
finished run. Repeat `--sequence` to select archived observations explicitly,
or omit it to sample up to 64 from that window. Give the report a new path.

```powershell
python -m scripts.pilot.browser_route_lab.replay_query_focal `
  --run <finished-run-directory> --window 1 --sequence 1251 --output <new-report.json>
```
