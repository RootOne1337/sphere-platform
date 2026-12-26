# Mine walking surface · 26 December 2026

The calibrated floor uses contact height. An avatar coordinate is above the floor. Always bind the avatar to the expected level before starting. The XY planner deliberately rejects maps with stacked layers. See [room checkpoints](BLACK-RUSSIA-ROOM-FIX-20261226.md) for the separate position check.

## How to use it

```python
from scripts.pilot.black_russia_mine_floor import MineFloor

floor = MineFloor(walk_map, closed=confirmed_temporary_obstacles)
start_node = floor.locate(avatar_xyz)
proposal = floor.step(avatar_xyz[:2], measured_marker_xy)
```

Closures are pairs of a local XY centre and a radius in metres. They affect the current planner instance only. Confirm a persistent obstacle before changing the underlying graph. The walk map remains read-only. Proposals are for one short leg, with no device interaction. A separate observer must confirm the same task on current frames, verify a plausible heading and check progress after each movement.

Directed Dijkstra search favours wider aisles and respects missing edges. The closest support at the target must be reachable. For each proposal the straight segment is sampled at intervals of at most 5 cm. Every cell transition needs a valid edge. The nominal clearance minimum is 0.50 m. A starting point with 0.36 m of space can only move outward, reaching normal clearance in less than 0.78 m. Such a first move is capped at 2.65 m. The ranking of validated chords includes a reserve near the end of the move to avoid starting the next one beside a cart. Tight corners can still lead to an explicit refusal.

## Repeated perturbation test

Six ordered pairs cover three observed ore areas and one delivery zone in both directions. Each rollout reached the approach if its last position was within 2 m. The experiment stops on a failed support, gap, link or length check. Reaching an approach does not confirm the action in the game.

| Independent displacement per axis | Trials | Initial plan | With stride reserve |
|---|---:|---:|---:|
| None, measured centres | 6 | 6 | 6 |
| 0.20 m | 240 | 113 | 240 |
| 0.40 m | 240 | 64 | 200 |
| 0.65 m | 240 | 31 | 97 |

The table is a second set of random draws, separate from the 120 cases per level used to select the ranking. Each pair gets 40 independent seeds per non-zero level. NumPy's default generator receives the sequence (26010997, origin index, target index, trial index, rounded standard deviation in centimetres). Noisy trials begin at a sampled support within 0.66 m, with at least 0.50 m clearance at ore or 0.36 m at the conveyor. The simulator perturbs each new endpoint by independent Gaussian XY noise before checking the actual chord. It tells the planner the resulting position for the next step. Each run has at most 15 steps.

At 0.40 m the new plan stopped 26 times for a narrow chord, 11 for lost support and 3 for a closed link. The calculation took about 11 ms per proposal at the median on this host. This experiment measures geometric tolerance only. It excludes camera errors, temporary players, marker visibility, the time to collect frames, and crossing a trigger. The route addresses real obstructions, including a lamp near the north loading aisle. The revised path around it still requires a new live visit.
