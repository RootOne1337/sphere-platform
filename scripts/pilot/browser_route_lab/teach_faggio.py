"""Record a native scooter reference with an explicitly coordinate-assisted teacher.

This generates teaching footage, not a result of visual autonomous navigation.
Only the recorded pixels are fed into reconstruction and subsequent localization.
"""

import argparse
import json
import math
import sys
from pathlib import Path

import numpy as np

from scripts.pilot.atomic_json import write_json
from scripts.pilot.browser_route_lab import capture_world as lab

LOCAL_PILOT = Path(__file__).resolve().parents[3] / '.local-pilot'
PATH = np.array([
    (2826, -1617), (2826, -1641), (2824, -1649), (2820, -1655), (2815, -1658),
    (2807, -1658), (2663, -1658), (2654, -1659), (2648, -1663), (2645, -1671),
    (2645, -1817), (2648, -1838), (2655, -1856), (2666, -1871), (2685, -1882), (2705, -1888),
    (2758, -1888), (2768, -1890), (2771, -1896), (2770, -1906), (2770, -1965),
    (2769, -1977), (2764, -1984), (2755, -1988), (2746, -1989), (2576, -1989), (2569, -1985),
    (2567, -1980), (2567, -1674), (2571, -1664), (2580, -1658), (2808, -1658),
    (2817, -1655), (2823, -1648), (2826, -1638), (2826, -1617),
], float)


def heading_vector(radians):
    # The viewer's native vehicle diagnostic is atan2(map_forward_y, map_forward_x).
    return np.array([math.cos(radians), math.sin(radians)])


def angle(first, second):
    return math.atan2(float(first[0] * second[1] - first[1] * second[0]), float(first @ second))


def teacher(output, *, road_plan=None):
    path = road_plan[0] if road_plan else np.vstack((PATH, PATH[1:], PATH[1:]))
    delta = np.diff(path, axis=0)
    lengths = np.linalg.norm(delta, axis=1)
    arc = np.r_[0., np.cumsum(lengths)]

    def at(distance):
        return np.array([np.interp(distance, arc, path[:, axis]) for axis in range(2)])

    def teach(page, scenario, capture_started, on_stage=None):
        held, rows, stages = set(), [], []
        progress, stop_since, stationary_since = 0., None, None
        initial_health = None
        if road_plan:
            from scripts.pilot.browser_route_lab.road_graph import ROAD_GRAPH_SHA256

            write_json(output / 'teacher-road-plan.json', dict(
                roadGraphSha256=ROAD_GRAPH_SHA256, nodes=road_plan[1],
                lanePath=path.tolist(), oracleForTeachingOnly=True))

        def controls(wanted):
            for key in sorted(held - wanted):
                page.keyboard.up(key)
                held.remove(key)
            for key in sorted(wanted - held):
                page.keyboard.down(key)
                held.add(key)

        def clock():
            return (page.evaluate('performance.now()') - capture_started) / 1000

        def save():
            if on_stage:
                on_stage(stages)
            write_json(output / 'teacher-progress.json', dict(
                coordinatesUsedByTeacher=True, vehicleStateUsedByTeacher=True,
                visualAutonomyQualified=False, routeLength=float(arc[-1]), steps=rows))

        start = last_flush = clock()
        before = lab.read_share(page.url)
        limit = sum(stage['seconds'] for stage in scenario['stages']) - 2
        try:
            while (now := clock()) - start < limit:
                pose = lab.read_share(page.url)
                vehicle = page.evaluate('window.__world.state(0).car')
                if not pose or not vehicle:
                    raise ValueError('Reference teacher lost its mounted vehicle or share coordinates')
                health = vehicle.get('health')
                if road_plan:
                    if type(health) not in (int, float) or not math.isfinite(health):
                        raise ValueError('Reference teacher has no native vehicle health reading')
                    if initial_health is None:
                        initial_health = health
                position = np.array(pose['at'][:2])
                forward = heading_vector(vehicle['heading'])
                camera_forward = np.array(pose['to'][:2]) - position
                if not rows and float(forward @ camera_forward / np.linalg.norm(camera_forward)) < .9:
                    raise ValueError('Reference teacher body heading does not agree with initial view')
                speed = vehicle['kmh'] / 3.6
                fractions = np.clip(np.sum((position - path[:-1]) * delta, axis=1) / lengths**2, 0, 1)
                candidates = arc[:-1] + fractions * lengths
                errors = np.linalg.norm(position - (path[:-1] + fractions[:, None] * delta), axis=1)
                errors[(candidates < progress - 10) | (candidates > progress + 32)] = np.inf
                nearest = int(np.argmin(errors))
                if not math.isfinite(errors[nearest]):
                    raise ValueError('Reference teacher left its bounded path neighborhood')
                progress = max(progress, candidates[nearest])
                lookahead = max(6, min(12, 5 + speed * .6)) if road_plan else max(9, min(18, 7 + speed * .6))
                turn = angle(forward, at(progress + lookahead) - position)
                ahead = angle(at(progress + 6) - at(progress), at(progress + 21) - at(progress + 10))
                goal_speed = 7.5 if abs(turn) > .25 or abs(ahead) > .35 else 11.5
                if road_plan:
                    goal_speed = 4.5 if abs(turn) > .2 or abs(ahead) > .28 else 9.
                stationary_since = now if speed < .5 and stationary_since is None else (
                    stationary_since if speed < .5 else None)
                stopped = (progress >= arc[-1] - 6 or errors[nearest] >= 9 or
                           stationary_since is not None and now - stationary_since >= 8)
                wanted = set()
                if now - start > 1.25 and not stopped:
                    if abs(turn) > .10 and (speed > 1 or abs(turn) < .7):
                        wanted.add('a' if turn > 0 else 'd')
                    if speed < goal_speed - .5:
                        wanted.add('w')
                    if speed > goal_speed + (1. if road_plan else 2.):
                        wanted.add('s')
                elif now - start > 1.25:
                    wanted.add('Space')
                    if stop_since is None:
                        stop_since = now
                controls(wanted)
                rows.append(dict(seconds=now, at=position.tolist(), to=pose['to'][:2],
                    progress=float(progress), crossTrack=float(errors[nearest]), speed=speed,
                    turnDegrees=math.degrees(turn), keys=sorted(wanted), stopped=stopped,
                    vehicleHealth=health))
                if road_plan and (health < initial_health or errors[nearest] >= 5
                                  or stationary_since is not None and now - stationary_since >= 8):
                    save()
                    raise ValueError('Reference drive lost health, left its lane corridor, or stalled')
                if now - last_flush >= 1.5:
                    stages.append(dict(stage=dict(label='coordinate teacher, recorded footage'),
                        beginMs=last_flush * 1000, endMs=now * 1000, before=before, after=pose))
                    save()
                    last_flush, before = now, pose
                if stop_since is not None and now - stop_since >= 2:
                    break
                page.wait_for_timeout(150)
        finally:
            original_error = sys.exc_info()[1]
            release_errors = []
            for key in sorted(held):
                try:
                    page.keyboard.up(key)
                except Exception as error:
                    release_errors.append(str(error))
            held.clear()
            if release_errors:
                message = f'Reference teacher could not release controls: {release_errors}'
                if original_error is not None:
                    original_error.add_note(message)
                else:
                    raise RuntimeError(message)
        stages.append(dict(stage=dict(label='coordinate teacher, recorded footage'),
            beginMs=last_flush * 1000, endMs=clock() * 1000, before=before, after=lab.read_share(page.url)))
        save()
        return stages

    return teach


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--renderer', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--seconds', type=int, default=70)
    parser.add_argument('--hour', type=int, choices=(12, 23), default=12)
    parser.add_argument('--weather', type=int, choices=(0, 9), default=0)
    parser.add_argument('--headlights', action='store_true')
    parser.add_argument('--roads', type=Path, help='inspected viewer traffic road graph for lane-based teaching')
    args = parser.parse_args()
    output = args.output.resolve()
    if not output.is_relative_to(LOCAL_PILOT) or not 5 <= args.seconds <= 360:
        parser.error('Use a new local pilot directory and a 5–360 second capture')
    parts, rest = divmod(args.seconds, 10)
    durations = [10.] * parts + ([float(rest)] if rest else [])
    if len(durations) < 3:
        durations = [args.seconds / 3] * 3
    scenario = dict(name='East Beach native Faggio coordinate-assisted reference', view=lab.FAGGIO_VIEW,
        at=[2829, -1616, 12.5], to=[2829, -1636, 12.5],
        conditions=dict(hour=args.hour, weatherId=args.weather, headlights=args.headlights),
        stages=[dict(seconds=duration) for duration in durations])
    previous = lab.play_scenario
    road_plan = None
    if args.roads is not None:
        from scripts.pilot.browser_route_lab.road_graph import RoadGraph

        road_plan = RoadGraph(args.roads).east_beach()
    try:
        lab.play_scenario = teacher(output, road_plan=road_plan)
        lab.record(scenario, output, renderer=args.renderer)
    finally:
        lab.play_scenario = previous


if __name__ == '__main__':
    main()
