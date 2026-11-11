"""Camera-trace corridor correction for the isolated browser driving lab."""

import math
from dataclasses import dataclass


@dataclass(frozen=True)
class CorridorControl:
    steering: float
    heading_preview: float
    target_pace: float | None
    cross_track_steps: float | None
    correction: float
    coast_only: bool


def adjust_corridor_control(driver, pose, *, pursuit, heading_preview, target_pace):
    """Rejoin the observed path using the current camera pose and trace tangent."""
    steering = max(-1., min(1., pursuit + heading_preview))
    unchanged = CorridorControl(steering, heading_preview, target_pace, None, 0., False)
    if (pose.state != 'localized' or target_pace is None or target_pace <= .25
            or pose.cross_track_units is None or pose.cross_track_units <= .5 * driver.step):
        return unchanged

    np = driver.np
    progress = pose.progress_units
    start = driver._point_at_arc(max(0., progress - driver.step))
    finish = driver._point_at_arc(min(driver.total, progress + driver.step))
    nearest = driver._point_at_arc(progress)
    rotation = np.asarray(pose.rotation, dtype=float).reshape(3, 3)
    tangent = (rotation @ (finish - start))[[0, 2]]
    # A tangent nearly sideways to the camera is a poor recovery cue.
    tangent_length = float(np.linalg.norm(tangent))
    if tangent_length < .01 * driver.step or tangent[1] <= .5 * tangent_length:
        return unchanged
    tangent /= tangent_length
    to_trace = (rotation @ (nearest - np.asarray(pose.center)))[[0, 2]]
    lateral = float(to_trace[0] * tangent[1] - to_trace[1] * tangent[0])
    cross_track_steps = abs(lateral) / driver.step
    weight = max(0., min(1., cross_track_steps - .5))

    # The tangent and lateral offset jointly describe a rejoin direction. The
    # tangent term tapers correction once the camera already points that way.
    heading = math.atan2(float(tangent[0]), float(tangent[1]))
    rejoin = heading + math.atan2(lateral, 3. * driver.step)
    target_steering = max(-.62, min(.62, 1.2 * rejoin))
    direction = math.copysign(1., lateral)
    toward_trace = direction * steering
    rejoin_strength = max(0., min(1., direction * target_steering / .08))
    already_correcting = max(0., min(1., toward_trace / .08))
    weight *= rejoin_strength * (1. - already_correcting)
    if not weight:
        return CorridorControl(steering, heading_preview, target_pace, cross_track_steps, 0., False)

    # Give the rejoin cue precedence when the existing command increases the
    # departure, then restore normal pursuit as it turns back toward the line.
    outward = max(0., min(1., -toward_trace / .10))
    steering_weight = min(1., weight * (1. + 3. * outward))
    correction = max(-.24, min(.24, steering_weight * (target_steering - pursuit)))
    adjusted_pursuit = pursuit + correction
    if heading_preview * target_steering < 0:
        heading_preview *= max(0., 1. - 2. * steering_weight)
    adjusted_steering = max(-1., min(1., adjusted_pursuit + heading_preview))
    return CorridorControl(adjusted_steering, heading_preview, target_pace * (1. - .35 * weight),
                           cross_track_steps, correction, True)
