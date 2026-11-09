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

When the pinned learned matcher completed geometric verification before a failure, run `python -m scripts.pilot.browser_route_lab.recover_window --source <existing-job> --job <new-job>` with the same lab interpreter. This retries global optimization from a verified copy of those measurements and runs the normal sparse and runtime-map checks.
