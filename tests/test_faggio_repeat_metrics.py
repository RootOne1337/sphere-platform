import hashlib
import json

import pytest

from scripts.pilot.browser_route_lab.score_faggio_repeats import score


def save(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value), encoding='utf-8')
    return path


@pytest.fixture
def benchmark(tmp_path):
    conditions = dict(requested={'hour': 12}, originalSha256='client', actualStart={'minute': 720},
                      actualEnd={'minute': 720})
    video = b'synthetic teacher video'
    teacher = save(tmp_path / 'teacher' / 'capture.json', dict(
        frames=[dict(timestampUs=i * 1_000_000, shareUrl=f'https://example.com/?at={i * 10},0,0&to=100,0,0')
                for i in range(11)], conditions=conditions, videoSha256=hashlib.sha256(video).hexdigest(),
    ))
    (teacher.parent / 'video.h264').write_bytes(video)
    rows = []
    for index, (x, pose, pedal, steering) in enumerate([
        (0, 'unknown', 0., 0.), (0, 'localized', 0., 0.),
        (20, 'localized', .3, .2), (21, 'localized', .3, 0.), (22, 'localized', 0., -.2),
        (23, 'unknown', 0., 0.), (24, 'unknown', -.2, 0.), (25, 'confirming', 0., 0.),
        (96, 'localized', 0., .2), (100, 'localized', 0., 0.), (100, 'unknown', 0., 0.),
    ]):
        axis = (.84 * steering + (.16 if steering > 0 else -.16)) if steering else 0.
        rows.append(dict(seconds=index / 10, sequence=index + 1, at=[x, 1.], pose={'state': pose},
                         plan={'phase': 'following', 'speedAccepted': True}, health=1000 if index < 7 else 990,
                         appliedAnalogPedal=pedal, requestedAnalogSteering=.8, sourceAgeMs=10. * index,
                         referenceSeconds=x / 10, referenceProgressFraction=x / 100,
                         browserAcknowledgement={'analog': {'latchedSteeringAxis': axis, 'pointerLocked': True}}))
    run = dict(schema='sphere-browser-faggio-closed-loop-v1', completeEvidence=True,
               phase='vehicle_camera_trace_end_confirmed', conditions=conditions, observationHz=8,
               reference=str(teacher.parent), observations=rows, coordinatesUsedForControl=False,
               inputs=[dict(key='Space', action='down'), dict(key='Space', action='up')],
               windowMaps=[dict(sourceHashes={'route.json': 'map'}, sourceUnchanged=True)],
               controlInputs={'videoOnly': True}, sourceUnchanged=True, runtimeUnchanged=True,
               runtimeHashes={'follow_faggio.py': 'old'}, smoothVisualDrive=False)
    return teacher, run


def test_scores_native_feedback_teacher_geometry_and_pose_loss(benchmark, tmp_path):
    teacher, run = benchmark
    receipt = save(tmp_path / 'run' / 'progress.json', run)
    measured = score(teacher.parent, [receipt.parent])['runs'][0]

    assert measured['terminalSuccess'] is True
    assert measured['health'] == dict(samples=11, first=1000, minimum=990, last=990, dropped=True)
    assert measured['reference']['timeTo95Seconds'] == .8
    assert measured['frameAgeMs']['p95'] == pytest.approx(95.)
    assert measured['path']['timeTo95Seconds'] == .8
    assert measured['path']['endpointErrorMapUnits'] == 1.
    assert measured['path']['qualifiedDeviationMapUnits']['p95'] == 1.
    assert measured['pedals']['analogTransitions'] == 4
    assert measured['pedals']['keyboardEventsByType'] == {'Space:down': 1, 'Space:up': 1}
    assert measured['poseLoss']['count'] == 2
    assert measured['poseLoss']['totalObservedSeconds'] == pytest.approx(.2)
    assert measured['poseLoss']['episodes'][-1]['rightCensored'] is True
    assert measured['steering']['teacherStraight']['reversals'] == 1
    assert measured['steering']['teacherStraight']['samplesBySource'] == {'browser_analog_ack': 3}
    assert measured['steering']['teacherStraight']['absoluteSampleDelta']['p95'] == pytest.approx(.2)


def test_compares_fixed_settings_without_conflating_controller_changes(benchmark, tmp_path):
    teacher, run = benchmark
    original = save(tmp_path / 'old.json', run)
    modified = save(tmp_path / 'repeat.json', run | dict(
        referenceCaptureSha256=hashlib.sha256(teacher.read_bytes()).hexdigest(),
        smoothVisualDrive=True, straightVisualPace=True, runtimeHashes={'follow_faggio.py': 'new'},
    ))
    changed_hz = save(tmp_path / 'different.json', run | {'observationHz': 5})
    baseline, repeated, different = score(teacher.parent, [original, modified, changed_hz])['runs']

    assert baseline['provenance']['teacherCaptureBinding'] == 'legacy_path_rehashed_at_analysis'
    assert repeated['provenance']['teacherCaptureBinding'] == 'recorded_hash'
    assert repeated['comparison']['fixedConditionComparisonQualified'] is True
    assert repeated['comparison']['controlPolicyDifferences'] == ['smoothVisualDrive', 'straightVisualPace']
    assert repeated['comparison']['runtimeHashDifferences'] == ['follow_faggio.py']
    assert different['comparison']['fixedConditionComparisonQualified'] is False
    assert different['comparison']['fixedDifferences'] == ['fixedSettings.observationHz']


def test_suppresses_independent_geometry_for_unbound_teacher(benchmark, tmp_path):
    teacher, run = benchmark
    receipt = save(tmp_path / 'run.json', run | {'referenceCaptureSha256': 'wrong capture'})
    measured = score(teacher.parent, [receipt])['runs'][0]

    assert measured['comparison']['sameTeacherCapture'] is False
    assert measured['comparison']['fixedConditionComparisonQualified'] is False
    assert measured['path']['independent'] is False
    assert measured['path']['afterMotionDeviationMapUnits']['samples'] == 0
    assert measured['steering']['teacherStraight']['samples'] == 0
    assert measured['steering']['qualified']['samples'] > 0


def test_aggregates_repeats_without_explicit_baseline(benchmark, tmp_path):
    teacher, run = benchmark
    old = save(tmp_path / 'old.json', run)
    repeats = run | dict(smoothVisualDrive=True, runtimeHashes={'follow_faggio.py': 'new'})
    successful = save(tmp_path / 'repeat1.json', repeats)
    failed = save(tmp_path / 'repeat2.json', repeats | {'phase': 'vehicle_relocalization_timeout'})
    report = score(teacher.parent, [successful, failed], baseline=old)
    cohort = report['cohort']

    assert report['baseline'] == str(old)
    assert report['teacher']['videoVerified'] is True
    assert cohort['runCount'] == 2
    assert cohort['terminalSuccessCount'] == 1
    assert cohort['terminalSuccessRate'] == .5
    assert cohort['geometricTimeTo95Seconds'] == dict(samples=2, median=.8, p95=.8, max=.8)
    assert cohort['poseLoss']['episodes'] == 4
    assert cohort['poseLoss']['rightCensoredEpisodes'] == 2
    assert cohort['poseLoss']['maxOutageSecondsPerRun']['p95'] == pytest.approx(.2)
    assert cohort['qualifiedPathDeviationP95MapUnitsPerRun']['p95'] == 1.
    assert cohort['endpointErrorMapUnitsPerRun']['p95'] == 1.
    assert cohort['pedals']['analogStateSamplesByType'] == {'neutral': 16, 'gas': 4, 'brake': 2}
    assert cohort['pedals']['analogTransitions'] == 8
    assert cohort['steering']['teacherStraightVariationPerSecondPerRun']['samples'] == 2
    assert cohort['provenance']['clean'] is True


def test_reports_cohort_provenance_conflicts_and_changed_reference(benchmark, tmp_path):
    teacher, run = benchmark
    second_map = dict(sourceHashes={'route.json': 'second-map'}, sourceUnchanged=True)
    run['windowMaps'].append(second_map)
    anchor = save(tmp_path / 'repeat1.json', run)
    other = save(tmp_path / 'repeat2.json', run | dict(referenceUnchanged=False,
                 windowMaps=list(reversed(run['windowMaps'])), smoothVisualDrive=True,
                 runtimeHashes={'follow_faggio.py': 'different'}))
    report = score(teacher.parent, [anchor, other])
    proof = report['cohort']['provenance']

    assert proof == dict(clean=False, distinctRunReceipts=True, sameOrderedMaps=False,
                         sameController=False, sameRuntime=False, sameScene=True, unchangedInputsVerified=False)
    changed = report['runs'][1]
    assert changed['provenance']['referenceUnchanged'] is False
    assert changed['comparison']['unchangedInputsVerified'] is False
    assert changed['path']['independent'] is False


def test_rejects_teacher_video_if_bytes_differ_from_capture_manifest(benchmark, tmp_path):
    teacher, run = benchmark
    receipt = save(tmp_path / 'repeat.json', run)
    (teacher.parent / 'video.h264').write_bytes(b'different teacher video')

    with pytest.raises(ValueError, match='Teacher video SHA-256 differs'):
        score(teacher.parent, [receipt])
