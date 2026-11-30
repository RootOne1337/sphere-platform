from concurrent.futures import Future
from unittest.mock import Mock, patch
import math

import numpy as np

from scripts.pilot.world_map_lab.world_walk_trip import WalkTrip, project_walk_actor


def test_rejected_destination_waits_for_new_origin_or_retry_budget():
    road = Mock()
    road.levels.return_value = [0]
    trip = WalkTrip(road, [10, 0, 0], Mock())
    trip.find_path = Mock(return_value=("walk_surface_unconfirmed", None, (), None, ()))
    eye = np.array([1., 2., 1.55])
    assert trip.initial_path(eye, 1., {})["reason"] == "walk_surface_unconfirmed"
    assert trip.initial_path(eye + [.02, 0., 0.], 5., {})["reason"] == "walk_surface_unconfirmed"
    assert trip.find_path.call_count == 1
    trip.initial_path(eye + [.5, 0., 0.], 6., {})
    assert trip.find_path.call_count == 2
    trip.initial_path(eye + [.5, 0., 0.], 27., {})
    assert trip.find_path.call_count == 3
    trip.reset_visual_continuity()
    assert trip.failed_origin is None


def test_third_person_turn_preserves_ground_position():
    road = Mock()
    road.levels.return_value = [8.55]
    left = dict(eye=[-2607.468, 1995.285, 10.842], heading=0.011, pitch=-0.291,
                focalAt640=340, supports=248)
    right = dict(left, eye=[-2607.084, 1993.79, 10.858], heading=0.561)
    standing = project_walk_actor(road, left, (0.5, 0.945))
    turning = project_walk_actor(road, right, (0.5, 0.945))
    assert standing["cameraEye"] == left["eye"]
    assert math.dist(standing["eye"][:2], turning["eye"][:2]) < 0.2
    road.levels.return_value = [8.5, 8.6]
    assert project_walk_actor(road, right, (0.5, 0.945)) is None


def test_camera_ray_retries_floor_height_at_pavement_edge():
    road = Mock()
    road.levels.side_effect = lambda x, y, **kwargs: [8.625] if y < 2005.92 else []
    side = dict(eye=[-2704.045, 2003.296, 10.635], heading=2.15736,
                pitch=-0.15423, focalAt640=340, supports=124)
    projected = project_walk_actor(road, side, (0.5, 0.945))
    assert road.levels.call_count == 2
    assert projected["eye"][1] < 2005.92


def test_walking_frame_clock_requires_two_fresh_frames_after_rewind():
    road = Mock()
    road.levels.return_value = [0]
    trip = WalkTrip(road, [10, 0, 0], Mock())
    trip.last_media_time = 30
    previous = trip.previous = object()

    assert not trip.accept_frame_clock(30, 100)
    assert not trip.accept_frame_clock(29.95, 100.1)
    assert trip.accept_frame_clock(30.1, 100.2)
    assert trip.previous is previous

    assert not trip.accept_frame_clock(2, 101)
    assert not trip.accept_frame_clock(2, 101.05)
    assert trip.previous is previous
    assert trip.accept_frame_clock(2.1, 101.15)
    assert trip.previous is None


def test_walk_trip_reacquires_and_requires_stable_arrival():
    road = Mock()
    road.levels.return_value = [0]
    surface = Mock()
    surface.sweep_route.return_value = True
    goal = [10, 0, 0]

    def pose(x, heading=0):
        return {"eye": [x, 0, 1.6], "heading": heading, "supports": 32}

    def plan_route(_, stops, mode, __, *, surface):
        assert all(type(value) in (int, float) for stop in stops for value in stop)
        assert (mode, surface) == ("walk", "crossings")
        return {"status": "complete", "legs": [{"path": [[0, 0, 0], [5, 0, 0], goal]}]}

    for _ in range(2):
        trip = WalkTrip(road, goal, surface)
        with patch("scripts.pilot.world_map_lab.world_walk_trip.plan", side_effect=plan_route):
            assert trip.decide(pose(0, 1), 1)["reason"] == "confirming_position"
            assert trip.decide(pose(0, 1), 1.2)["path"][-1] == goal
            aligned = trip.decide(pose(0, 1), 1.4)
            assert aligned["lookRadians"] == -1 and aligned["stick"] == [0, 0]
            assert trip.decide(None, 1.6)["stick"] == [0, 0]
            assert trip.decide(pose(0), 1.8)["reason"] == "confirming_position"
            assert trip.decide(pose(0), 2)["stick"][1] < 0
            assert trip.decide(pose(9.8), 2.2)["reason"] == "confirming_position"
            assert trip.decide(pose(9.8), 2.4)["reason"] == "stopping"
            assert trip.decide(pose(9.8), 2.9)["reason"] == "arrived"


def test_walk_keeps_going_after_overshooting_the_curb_on_verified_pavement():
    road = Mock()
    road.levels.return_value = [0]
    surface = Mock()
    surface.sweep_route.return_value = True
    surface.step_supported.return_value = True
    trip = WalkTrip(road, [10, 0, 0], surface)
    entry = np.array([[0, 0, 0], [.65, 0, 0]])
    path = np.array([*entry, [10, 0, 0]])
    trip.find_path = Mock(return_value=("planning_walk", path, (), entry, ()))
    trip.initial_path(np.array([0., 0., 1.55]), 1., {})
    pose = dict(eye=[1.2, 0, 1.55], heading=0.)
    trip.decide(pose, 1.2)
    command = trip.decide(pose, 1.4)
    assert trip.entry is None
    assert command["reason"] == "walking" and command["stick"][1] < 0


def test_walk_keeps_processing_poses_while_planning_and_discards_a_stale_start():
    road, executor = Mock(), Mock()
    road.levels.return_value = [0]
    first, second = Future(), Future()
    executor.submit.side_effect = [first, second]
    trip = WalkTrip(road, [10, 0, 0], Mock(), plan_executor=executor)

    def pose(x):
        return {"eye": [x, 0, 1.55], "heading": 0, "supports": 32}

    trip.decide(pose(0), 1.0)
    waiting = trip.decide(pose(0), 1.2)
    assert waiting["reason"] == "planning_walk" and waiting["stick"] == [0.0, 0.0]
    assert trip.decide(pose(0.25), 1.4)["pose"] == pose(0.25)
    assert executor.submit.call_count == 1
    first.set_result(("planning_walk", np.array([[0, 0, 0], [10, 0, 0]]), (), None, ()))
    stale = trip.decide(pose(0.65), 1.6)
    assert "path" not in stale and trip.path is None
    trip.decide(pose(0.65), 1.8)
    second.set_result(("planning_walk", np.array([[0.65, 0, 0], [10, 0, 0]]), (), None, ()))
    accepted = trip.decide(pose(0.65), 2.0)
    assert accepted["path"][0] == [0.65, 0, 0]
    assert accepted["remaining"] == 9.35


def test_shortens_the_aim_when_the_walk_mesh_blocks_a_corner_cut():
    road = Mock()
    road.levels.return_value = [0]
    surface = Mock()
    surface.sweep_route.return_value = True
    surface.step_supported.side_effect = lambda start, finish: finish[1] < 0.01
    goal = [4, 1, 0]
    walk = WalkTrip(road, goal, surface)
    pose = {"eye": [0, 0, 1.6], "heading": 0, "supports": 32}
    route = [[0, 0, 0], [0.5, 0, 0], [0.5, 1, 0], goal]
    with patch("scripts.pilot.world_map_lab.world_walk_trip.plan",
               return_value={"status": "complete", "legs": [{"path": route}]}):
        walk.decide(pose, 1)
        walk.decide(pose, 1.2)
        command = walk.decide(pose, 1.4)
    assert surface.step_supported.call_count == 4
    assert command["reason"] == "walking"
    assert abs(command["stick"][0]) < 1e-6 and command["stick"][1] < 0


def test_walk_slows_for_a_bend_closer_than_the_standard_lookahead():
    road = Mock()
    road.levels.return_value = [0]
    surface = Mock()
    surface.sweep_route.return_value = True
    surface.step_supported.side_effect = lambda start, finish: math.dist(start, finish) <= 0.18
    goal = [4, 1, 0]
    trip = WalkTrip(road, goal, surface)
    pose = {"eye": [0, 0, 1.55], "heading": 0, "supports": 32}
    path = [[0, 0, 0], [0.17, 0, 0], [0.17, 1, 0], goal]
    with patch("scripts.pilot.world_map_lab.world_walk_trip.plan",
               return_value={"status": "complete", "legs": [{"path": path}]}):
        trip.decide(pose, 1)
        trip.decide(pose, 1.2)
        command = trip.decide(pose, 1.4)
    assert command["reason"] == "walking"
    assert abs(command["stick"][0]) < 1e-6 and -0.15 < command["stick"][1] < 0


def test_walk_resumes_on_a_matching_fresh_fix_after_one_missed_frame():
    road = Mock()
    road.levels.return_value = [0]
    surface = Mock()
    goal = [10, 0, 0]
    trip = WalkTrip(road, goal, surface)

    def pose(x):
        return {"eye": [x, 0, 1.55], "heading": 0, "supports": 32}

    route = {"status": "complete", "legs": [{"path": [[0, 0, 0], goal]}]}
    with patch("scripts.pilot.world_map_lab.world_walk_trip.plan", return_value=route):
        assert trip.decide(pose(0), 0.8)["reason"] == "confirming_position"
        assert trip.decide(None, 1.0)["stick"] == [0.0, 0.0]
        assert trip.decide(pose(0), 1.2)["reason"] == "planning_walk"
        assert trip.decide(None, 1.3)["stick"] == [0.0, 0.0]
        assert trip.decide(pose(0.21), 1.8)["reason"] == "walking"
        assert trip.decide(None, 2.0)["stick"] == [0.0, 0.0]
        assert trip.decide(pose(0.9), 2.4)["reason"] == "confirming_position"
        assert trip.decide(None, 3.8)["stick"] == [0.0, 0.0]
        assert trip.decide(pose(0.9), 4.0)["reason"] == "confirming_position"


def test_walk_follows_the_current_leg_when_a_later_segment_passes_the_start():
    road = Mock()
    road.levels.return_value = [0]
    surface = Mock()
    route = [[0, 0, 0], [10, 0, 0], [10, 10, 0], [0, 10, 0], [0, 0.25, 0]]
    trip = WalkTrip(road, route[-1], surface)
    fix = {"eye": [0.15, 0.3, 1.55], "heading": 0, "supports": 60}
    with patch("scripts.pilot.world_map_lab.world_walk_trip.plan",
               return_value={"status": "complete", "legs": [{"path": route}]}):
        trip.decide(fix, 1.0)
        trip.decide(fix, 1.2)
        trip.decide(None, 1.4)
        resumed = trip.decide(fix, 1.6)
    assert resumed["reason"] == "walking"
    assert resumed["remaining"] > 35
    assert resumed["stick"][1] < 0


def test_broad_search_does_not_block_the_frames_after_a_fresh_fix():
    road = Mock()
    road.levels.return_value = [0]
    trip = WalkTrip(road, [10, 0, 0], Mock())
    assert trip.broad_search_due(100, 10)
    trip.last_visual_fix = 10, [0, 0, 1.55], 0
    assert not trip.broad_search_due(100.2, 10.2)
    assert trip.broad_search_due(100.4, 10.4)
    trip.next_search = 101.6
    assert not trip.broad_search_due(101.0, 11)
    assert trip.broad_search_due(101.6, 11.6)


def test_standstill_with_a_fresh_pose_attempts_a_new_direction():
    road = Mock()
    road.levels.return_value = [0]
    surface = Mock()
    surface.sweep_route.return_value = True
    surface.step_supported.return_value = True
    goal = [10, 0, 0]
    walk = WalkTrip(road, goal, surface)
    pose = {"eye": [0, 0, 1.6], "heading": 0, "supports": 32}
    result = {"status": "complete", "legs": [{"path": [[0, 0, 0], goal]}]}
    with patch("scripts.pilot.world_map_lab.world_walk_trip.plan", return_value=result):
        walk.decide(pose, 1)
        walk.decide(pose, 1.2)
        assert walk.decide(pose, 1.4)["reason"] == "walking"
        recovery = walk.decide(pose, 2.4)
        while_turning = walk.decide(pose, 3.4)
    assert recovery["reason"] == "walk_aligning"
    assert recovery["lookRadians"] < -0.5 and recovery["stick"] == [0.0, 0.0]
    assert while_turning["reason"] == "walk_aligning"
    assert while_turning["lookRadians"] == recovery["lookRadians"]


def test_walk_does_not_turn_back_toward_a_passed_short_aim():
    road, surface = Mock(), Mock()
    road.levels.return_value = [0.0]
    surface.sweep_route.return_value = True
    surface.step_supported.return_value = True
    goal = [10.0, 0.0, 0.0]
    walk = WalkTrip(road, goal, surface)
    result = {"status": "complete", "legs": [{"path": [[0, 0, 0], goal]}]}
    with patch("scripts.pilot.world_map_lab.world_walk_trip.plan", return_value=result):
        pose = {"eye": [1.25, 0.12, 1.55], "heading": 0.0}
        walk.decide(pose, 1.0)
        walk.decide(pose, 1.2)
        walk.forward_target = (1.25, np.array([1.42, -0.2, 0.0]))
        decision = walk.decide({**pose, "eye": [1.55, 0.12, 1.55]}, 1.4)
    assert decision["reason"] == "walking"
    assert decision["aim"][0] - 1.55 > 1
    assert abs(decision["headingError"]) < .15


def test_slow_turn_does_not_request_a_side_step_or_forget_the_route_after_a_gap():
    road, surface = Mock(), Mock()
    road.levels.return_value = [0]
    surface.sweep_route.return_value = True
    surface.step_supported.return_value = True
    goal = [10, 0, 0]
    trip = WalkTrip(road, goal, surface)
    route = {"status": "complete", "legs": [{"path": [[0, 0, 0], goal]}]}

    def pose(heading):
        return {"eye": [0, 0, 1.55], "heading": heading, "supports": 32}

    with patch("scripts.pilot.world_map_lab.world_walk_trip.plan", return_value=route) as planner:
        trip.decide(pose(1.2), 1)
        trip.decide(pose(1.2), 1.2)
        for index in range(1, 9):
            reply = trip.decide(pose(1.2-index*.10), 1.2+index*.5)
            assert reply["reason"] == "walk_aligning"
            assert -.01 < reply["lookRadians"] + 1.2 - index*.10 < .01
        trip.reset_visual_continuity()
        assert trip.decide(pose(0.1), 28)["reason"] == "confirming_position"
        resumed = trip.decide(pose(0.1), 28.2)
    assert resumed["reason"] == "walking" and resumed["stick"][1] < 0
    assert resumed["path"][-1] == goal and planner.call_count == 1


def test_first_large_turn_waits_for_stronger_current_frame_without_losing_path():
    road = Mock()
    road.levels.return_value = [0]
    trip = WalkTrip(road, [10,0,0], Mock())
    mesh = dict(failed=None, attempts=12)
    route = [[0,0,0], [10,0,0]]
    request = dict(reason="walk_aligning", pose=dict(supports=26), path=route,
                   lookRadians=1.2, stick=[0.,0.])
    for tick in (1,8,19):
        res = trip.prepare_initial_turn(request, mesh, 100+tick, tick)
        assert res["reason"] == "confirming_position" and res["path"] is route
        assert res["lookRadians"] == 0 and res["stick"] == [0,0] and trip.progress_at == tick
    strong = dict(request, pose=dict(supports=418))
    assert trip.prepare_initial_turn(strong, mesh, 121, 21) is strong
    assert trip.prepare_initial_turn(request, mesh, 122, 22) is request
    fallback = WalkTrip(road, [10,0,0], Mock())
    assert fallback.prepare_initial_turn(request, mesh, 10, 10)["lookRadians"] == 0
    assert fallback.prepare_initial_turn(request, mesh, 32.1, 32.1) is request


def test_walk_replans_once_when_turns_do_not_advance_the_route():
    road, surface = Mock(), Mock()
    road.levels.return_value = [0]
    surface.sweep_route.return_value = True
    surface.step_supported.return_value = True
    goal = [10, 0, 0]
    trip = WalkTrip(road, goal, surface)
    pose = {"eye": [0, 0, 1.55], "heading": 1.0}
    route = {"status": "complete", "legs": [{"path": [[0, 0, 0], goal]}]}
    with patch("scripts.pilot.world_map_lab.world_walk_trip.plan", return_value=route) as planner:
        replies = [trip.decide(pose, t / 2) for t in range(1, 50)]
    replans = [r for r in replies if r["reason"] == "planning_walk" and r.get("path") == []]
    assert len(replans) == 1 and replans[0]["stick"] == [0.0, 0.0]
    assert replies[-1]["reason"] == "no_motion" and replies[-1]["stick"] == [0.0, 0.0]
    assert planner.call_count == 2


def test_next_leg_can_reattach_to_a_reached_stop_with_a_verified_connector():
    road, surface = Mock(), Mock()
    road.levels.return_value = [0.0]
    surface.crossings_on.return_value = []
    surface.step_supported.return_value = True
    trip = WalkTrip.from_stops(road, [[1.0, 0.0, 0.0], [4.0, 0.0, 0.0]], surface)
    trip.stop_index = 1
    eye = np.array([1.16, 0.0, 1.55])
    goal = [4.0, 0.0, 0.0]
    with patch("scripts.pilot.world_map_lab.world_walk_trip.plan", side_effect=[
        {"status": "surface_unconfirmed"},
        {"status": "complete", "legs": [{"path": [[1.0, 0.0, 0.0], goal]}]},
    ]) as planner:
        reason, path, _, entry, _ = trip.find_path(eye, goal)
    assert reason == "planning_walk"
    assert path[0].tolist() == [1.16, 0.0, 0.0]
    assert path[-1].tolist() == goal
    assert entry[-1].tolist() == [1.0, 0.0, 0.0]
    assert planner.call_count == 2


def test_verified_shoulder_is_used_after_paved_routes_are_exhausted():
    road, surface = Mock(), Mock()
    road.material_overlay = "reviewed-map-overlay"
    road.levels.return_value = [0.]
    surface.step_supported.return_value = True
    surface.sweep_route.side_effect = lambda a, b, c, e, *, shoulders: bool(shoulders)
    goal = [10., 0., 0.]
    trip = WalkTrip(road, goal, surface)
    shoulder = [[1., 0., 0.], [3., 0., 0.]]
    road.query.side_effect = [
        {"status": "surface_unconfirmed"},
        {"status": "complete", "path": [[0., 0., 0.], goal], "shoulders": [
            {"entry": shoulder[0], "exit": shoulder[1], "path": shoulder},
        ]},
    ]
    pose = {"eye": [0., 0., 1.55], "heading": 0.}
    trip.decide(pose, 1.)
    assert trip.decide(pose, 1.2)["reason"] == "planning_walk"
    assert [call.kwargs["surface"] for call in road.query.call_args_list] == [
        "crossings", "sidewalk_or_shoulder",
    ]
    assert trip.decide(pose, 1.4)["reason"] == "walking"
    assert trip.shoulders[0].tolist() == shoulder
    surface.step_supported.assert_called()


def test_verified_camera_progress_does_not_trip_stalled_walking():
    road, surface = Mock(), Mock()
    road.levels.return_value = [0.]
    goal = [10., 0., 0.]
    road.query.return_value = {"status": "complete", "path": [[0., 0., 0.], goal]}
    trip = WalkTrip(road, goal, surface)
    pose = {"eye": [0., 0., 1.55], "heading": 2.8}
    trip.decide(pose, 1.)
    assert trip.decide(pose, 1.2)["reason"] == "planning_walk"
    for i in range(18):
        step = trip.decide(dict(pose, heading=2.8 - i * .15), 1.4 + i * .85)
        assert step["reason"] == "walk_aligning"
        assert step["stick"] == [0., 0.]
    assert trip.decide(dict(pose, heading=.10), 17.)["reason"] == "walking"
    assert road.query.call_count == 1


def test_missing_step_on_verified_shoulder_keeps_route_for_next_fix():
    road, surface = Mock(), Mock()
    road.levels.side_effect = lambda x, y, **kwargs: [0.] if x in (0., 5.) else []
    road.material_overlay = "reviewed-map-overlay"
    surface.ground_support.return_value.on_mesh = True
    surface.step_supported.return_value = True
    surface.sweep_route.return_value = False
    goal = [5., 0., 0.]
    trip = WalkTrip(road, goal, surface)
    road.query.side_effect = [
        {"status": "surface_unconfirmed"},
        {"status": "complete", "path": [[0., 0., 0.], goal], "shoulders": [
            {"entry": [2., 0., 0.], "exit": [3., 0., 0.], "path": [[2., 0., 0.], [3., 0., 0.]]},
        ]},
    ]
    trip.initial_path(np.array([0., 0., 1.55]), 1., {})
    pose = {"eye": [2.5, .6, 1.55], "heading": 0.}
    trip.decide(pose, 1.2)
    step = trip.decide(pose, 1.4)
    assert step["reason"] == "walk_clearance_unknown" and step["stick"] == [0., 0.]
    assert trip.path is not None and trip.shoulders
    surface.sweep_route.return_value = True
    step = trip.decide(dict(pose, eye=[2.5, 0., 1.55]), 1.6)
    assert step["reason"] == "walking"
    assert road.query.call_count == 2


def test_walk_corner_recovery_validates_a_side_step_and_the_exit():
    road, surface = Mock(), Mock()
    road.levels.return_value = [0.0]
    surface.sweep_route.return_value = True
    surface.ground_support.return_value.on_mesh = True
    goal = [10.0, 0.0, 0.0]
    trip = WalkTrip(road, goal, surface)
    pose = {"eye": [0, 0, 1.55], "heading": 0.0}

    def supported(a, b):
        if a[1] < -0.1:
            return b[0] > 0.5
        return b[1] < -0.1 and math.dist(a, b) < 0.26

    surface.step_supported.side_effect = supported
    result = {"status": "complete", "legs": [{"path": [[0, 0, 0], goal]}]}
    with patch("scripts.pilot.world_map_lab.world_walk_trip.plan", return_value=result):
        replies = [trip.decide(pose, t / 2) for t in range(1, 10)]
    assert replies[2]["reason"] == "walk_clearance_unknown"
    assert replies[-1]["reason"] == "walk_aligning"
    assert replies[-1]["lookRadians"] < -1.0
    assert supported(trip.recovery_waypoint, [1.05, 0.0, 0.0])


def test_walk_itinerary_plans_each_leg_from_a_fresh_pose_and_finishes_once():
    road = Mock()
    road.levels.side_effect = lambda x, y, **_: [] if x == 1.2 else [0]
    surface = Mock()
    walk = WalkTrip.from_stops(road, [[2, 0, 0], [4, 0, 0]], surface)

    def pose(x):
        return {"eye": [x, 0, 1.55], "heading": 0, "supports": 32}

    def plan_route(_, stops, mode, __, *, surface):
        assert (mode, surface) == ("walk", "crossings")
        return {"status": "complete", "legs": [{"path": stops}]}

    with patch("scripts.pilot.world_map_lab.world_walk_trip.plan", side_effect=plan_route) as planner:
        assert walk.decide(None, 0.5)["reason"] == "position_unknown"
        planner.assert_not_called()
        assert walk.decide(pose(-3), 1)["reason"] == "confirming_position"
        first = walk.decide(pose(-3), 1.2)
        assert first["stopIndex"] == 0 and first["path"] == [[-3, 0, 0], [2, 0, 0]]
        walk.decide(pose(1.2), 1.6)
        assert walk.decide(pose(1.2), 1.8)["reason"] == "walking"
        walk.decide(pose(1.8), 2)
        assert walk.decide(pose(1.8), 2.2)["reason"] == "stopping"
        advance = walk.decide(pose(1.8), 2.7)
        assert advance["reason"] == "planning_walk" and advance["stopIndex"] == 1
        assert advance["path"] == [] and advance["stick"] == [0.0, 0.0]
        assert walk.decide(None, 2.9)["reason"] == "position_unknown"
        assert walk.decide(pose(1.7), 3.1)["reason"] == "confirming_position"
        second = walk.decide(pose(1.7), 3.3)
        assert second["path"] == [[1.7, 0, 0], [4, 0, 0]]
        walk.decide(pose(3.9), 3.7)
        assert walk.decide(pose(3.9), 3.9)["reason"] == "stopping"
        assert walk.decide(pose(3.9), 4.35)["reason"] == "arrived"
        assert walk.decide(None, 4.55)["reason"] == "arrived"
        assert planner.call_count == 2
