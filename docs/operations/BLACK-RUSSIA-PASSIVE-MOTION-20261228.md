# Passive motion models

The two models estimate game motion on the host. They have no device integration, boot sequence, map archive, live service or input connection. Their unit tests use numerical examples.

* `black_russia_scooter_physics` keeps separate delays for throttle, release, brake, steering and travel. Supply speed in HUD km/h, time in seconds, angle in degrees, XY in game metres and local grade as rise over run. When anchoring at a measurement, seed with the recent command history in chronological order. Discard history after a teleport or external intervention.
* `black_russia_walk_physics` uses degrees in the range from −21 to 21 for active commands. Divide stored hundredths by 100. Zero means forward and None means release. Reanchor at trustworthy measurements. Break the series on missing samples.
* The models omit collisions, impassable terrain, other players, server events and menu delays. Static surface reviews and live controls remain separate.

## Evidence

On seven held out scooter records, the 2,045 overlapping windows near one second had mean XY distance errors of 0.599 m with straight extrapolation, 0.427 m with local dynamics and 0.248 m with dynamics and recorded grade. Grade coverage was incomplete on two rides. These windows share observations. The errors measure agreement with reconstructed logs.

For walking, the corresponding held out sample had 20 legs. Across 62 windows near one second, median XY error was 0.082 m with a 90th percentile of 0.252 m. On complete or gap-truncated legs the median was 0.334 m with a 90th percentile of 0.836 m.

Keep short-horizon replay error separate from long-trip success. A route completing a mock drive can still have an inaccessible entrance. The origin, heading, road envelope and door trigger each need independent evidence.
