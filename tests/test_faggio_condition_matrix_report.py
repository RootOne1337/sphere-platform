import hashlib
import json

from scripts.pilot.browser_route_lab.faggio_condition_matrix_report import (
    _outcome,
    _terminal_diagnostics,
    score,
)


def _write(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value), encoding='utf-8')


def test_counts_cross_condition_replays_only_when_scene_and_source_match(tmp_path):
    teacher, runs = tmp_path / 'teacher', tmp_path / 'runs'
    capture = teacher / 'capture.json'
    video = b'fixed teacher'
    _write(capture, dict(videoSha256=hashlib.sha256(video).hexdigest(), frames=[
        dict(timestampUs=index * 1_000_000, shareUrl=f'https://example.com/?at={index},0,0&to=3,0,0')
        for index in range(4)
    ]))
    (teacher / 'video.h264').write_bytes(video)
    scenarios = [dict(id=name, hour=hour, weatherId=weather, headlights=False)
                 for name, hour, weather in [('t1200-w00', 12, 0), ('t0630-w09', 6.5, 9), ('t2030-w09', 20.5, 9),
                                             ('t0000-w00', 0, 0), ('t0900-w00', 9, 0), ('t1500-w00', 15, 0)]]
    plan = tmp_path / 'plan.json'
    _write(plan, dict(scenarios=scenarios))

    def receipt(scenario, *, pose='localized', finish=True, runtime='current'):
        desired = {key: value for key, value in scenario.items() if key != 'id'}
        weather = desired['weatherId']
        actual = dict(minute=int(desired['hour'] * 60), weather=dict(set=weather, to=weather, shift=1), headlights=False)
        rows = [dict(seconds=index, sequence=index + 1, at=[index, 0], pose={'state': pose},
                     plan=dict(phase='following', speedAccepted=True), referenceSeconds=index,
                     referenceProgressFraction=index / 3, sourceAgeMs=30., health=1000) for index in range(4)]
        return dict(
            schema='sphere-browser-faggio-closed-loop-v1', completeEvidence=True,
            phase='vehicle_camera_trace_end_confirmed' if finish else 'startup_confirmation_timeout',
            referenceCaptureSha256=hashlib.sha256(capture.read_bytes()).hexdigest(), referenceUnchanged=True,
            windowMaps=[dict(sourceHashes={'route.json': 'fixed'}, sourceUnchanged=True)], sourceUnchanged=True,
            runtimeHashes={'follow.py': runtime}, runtimeUnchanged=True, observations=rows, coordinatesUsedForControl=False,
            controlInputs={'videoOnly': True}, conditions=dict(requested=desired, actualStart=actual, actualFinish=dict(actual),
                originalSha256='original', patchedSha256='patched', cameraGeometryModified=False, physicsModified=False),
        )

    baseline = tmp_path / 'baseline.json'
    _write(baseline, receipt(scenarios[0], runtime='old wrapper'))
    _write(runs / 't1200-w00' / 'progress.json', receipt(scenarios[0]))
    _write(runs / 't0630-w09' / 'progress.json', receipt(scenarios[1], pose='unknown', finish=False))
    drift = receipt(scenarios[2])
    drift['conditions']['actualFinish']['minute'] = 1200
    _write(runs / 't2030-w09' / 'progress.json', drift)
    _write(runs / 't1500-w00' / 'progress.json', receipt(scenarios[5], runtime='changed'))
    _write(runs / '_launcher' / 'state.json', dict(parallelism=2, scenarios={
        't0000-w00': dict(status='execution_error', exitCode=1), 't0900-w00': dict(status='deferred'),
    }))

    report = score(teacher, runs, plan=plan, baseline=baseline, route='East Beach')
    assert report['route'] == 'East Beach'
    assert report['totals'] == dict(planned=6, verified=2, finished=1, statuses={
        'finished': 1, 'no_pose': 1, 'invalid': 2, 'execution_error': 1, 'deferred': 1,
    })
    assert report['parallelism'] == 2
    assert report['runs'][1]['summary']['provenance']['teacherSceneMatches'] is False
    assert report['runs'][2]['checks']['stableFinish'] is False
    assert report['runs'][5]['mismatches'] == ['runtimeHashes']


def test_timeout_with_localized_poses_and_heading_veto_is_reported_separately():
    summary = dict(health={'dropped': False}, phase='vehicle_relocalization_timeout', terminalSuccess=False,
                   poseStates={'localized': 3})
    observations = [dict(seconds=second, pose={'state': 'localized'}, plan={'reason': reason})
                    for second, reason in [(0, 'earlier'), (20, 'vehicle_heading_outside_pursuit_cone'),
                                           (21, 'vehicle_heading_outside_pursuit_cone'),
                                           (22, 'vehicle_relocalization_timeout')]]
    diagnostics = _terminal_diagnostics(observations)
    assert _outcome(summary, diagnostics) == 'heading'
    assert 'earlier' not in diagnostics['controlReasonsLast15Seconds']
