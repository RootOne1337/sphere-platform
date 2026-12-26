# Indoor coordinate checkpoints · 26 December 2026

A stationary checkpoint is useful for calibration, recovery after a lost marker and a floor change. Normal movement uses image observations. The room reader consumes frames on demand and has no access to the device or the chat input.

## What it verifies

1. Build a local profile from a trusted header and an independently checked reference from the current room session. Supply the measured XYZ limits for the avatar, including the offset above the floor.
2. Locate the most recent response. Decode four fixed-precision numbers under several brightness thresholds. A second contrast curve handles light ceilings. Each accepted digit still needs an absolute score and a margin over alternatives.
3. Match the interior layout, its digit and the full local world suffix. A short matching prefix is insufficient. A world change invalidates this profile.
4. Check the XYZ envelope and the heading. Limit volumes to one measured area. A confirmed XYZ is a calibration observation. Camera yaw and walkable floor height require separate checks.
5. For live use, require a pre-request history frame, verified stationary context, and two independent matching responses spaced 80 ms to 3 s apart. An unreadable old result, a repeated coordinate or an unexpected frame fails closed. The stationarity signal must come from the same session and should include a static scenery check indoors.

```python
from scripts.pilot.black_russia_coordinates import Reader
from scripts.pilot.black_russia_room_fix import RoomReader, Volume

profile = RoomReader(Reader(verified_outdoor_reference),
                     Volume(avatar_xyz_low, avatar_xyz_high),
                     verified_room_reference)
anchor = profile.pair(previous, first, second, gap=elapsed,
                      stationary=verified_stationary)
```

All inputs are private 1920 × 1080 BGR arrays. The existing exterior reader retains its original height limits and requires the outdoor suffix. A request still needs the shared cooldown, an empty input line and a verified literal. No polling, persistent world identifiers or additional command path are added here.

## Evidence and limits

A local replay used two responses at each of 12 mine positions and four hospital positions. All 16 pairs yielded equal provisional readings. The outdoor reader rejected all 16. The median for two provisional reads was 93 ms, the 95th percentile 105 ms on this workstation, excluding capture and decoding PNG files. The references come from these sessions. This is a regression set, with neither independent ground truth for all digits nor a measurement of live response freshness.

The corridor approach, two hinged doors and the outside transition are covered separately in [the ward route](BLACK-RUSSIA-WARD-ROUTE-20261226.md). The XYZ volume and the world suffix alone do not prove arrival, obstacle clearance or job completion.
