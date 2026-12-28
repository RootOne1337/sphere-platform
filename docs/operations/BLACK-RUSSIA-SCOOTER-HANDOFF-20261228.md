# Internal scooter checkpoints • 28 December 2026

A controller could settle within 2.4 m **along the polyline** and still miss an intermediate checkpoint in the plane. Two examples stopped at 2.415 m and 2.406 m from the target. An internal checkpoint has a known continuation. A terminal stop does not.

`splice_preview` is an opt-in geometry operation. Supply the next reviewed vehicle fragment only at a through checkpoint. It copies at most one metre of real samples from that fragment for control. It does not change the goal, the measured error, the 2.4 m acceptance bound, or the release checks. It rejects a gap, reverse direction, early kink over 22 degrees or over-budget geometry. Never use a preview to extend a terminal, parking target, mandatory stop, or an unreviewed route.

## Paired offline test

Fifteen route variants × three synthetic radar sizes × three independent timing seeds per size. Each pair used the same route, initial error, time model and input noise. Both the settled simulated position and the two radar checks must be within 2.4 m of the original checkpoint. The initial prior has a small offset. The feedback loop reads rendered minimap pixels and rounded speed. The plant uses calibrated delays and grade. It does not model real traffic, UI, missing speed readings or the complete game physics.

| Radar | Seeds | Previous pass | 0.85 m preview | Previous p95 error | New p95 error |
| --- | --- | ---: | ---: | ---: | ---: |
| 117 px | 22, 63, 77 | 43/45 | 45/45 | 2.347 m | 1.545 m |
| 156 px | 22, 94, 133 | 44/45 | 45/45 | 2.316 m | 1.504 m |
| 234 px | 22, 134, 51 | 43/45 | 45/45 | 2.249 m | 1.589 m |

Across these 135 pairs median error fell from 1.649 to 1.025 m. Maximum error fell from 2.479 to 1.737 m. Peak speed remained 29.37 km/h and maximum lateral error remained 1.71 m. These are first checkpoints. A later stop on a full 156 px replay still failed at 2.425 m. A full live route, client rendering at lower resolution and end-to-end arrival require separate validation.

Local inputs remain in the private lab. No client textures, positions, video, access tokens or account identifiers are distributed with this change.
