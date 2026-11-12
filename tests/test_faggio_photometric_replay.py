from pathlib import Path
from types import SimpleNamespace

import numpy as np

from scripts.pilot.browser_route_lab.replay_faggio_photometric import (
    SEQUENCE_VARIANTS,
    _sequence_admission,
)


def sample(sequence, milliseconds, *, raw=True, fast=True, age=220, position=0, error=0):
    row = dict(sequence=sequence, sourceBrowserMs=milliseconds, pose=dict(source_rgb_sha256=str(sequence)))
    proposal = (np.array([position, 0., 0.]), np.eye(3))
    score = dict(xyError=error, yawErrorDeg=0, sameRenderFrame=True)
    results = {profile: dict(estimatedDecisionAgeMs=age, score=score) for profile in SEQUENCE_VARIANTS}
    proposals = dict(zip(SEQUENCE_VARIANTS, (proposal if raw else None, proposal if fast else None), strict=True))
    return Path('archive'), row, results, proposals


def replay(samples, *, alternate=True, negative=False):
    solver = SimpleNamespace(_nearest=lambda center: (0, center[0], 0), _motion_limit=lambda *_: 1)
    return _sequence_admission(samples, solver, np, 5, alternate=alternate, negative=negative)


def test_recovery_uses_three_fresh_frames_from_the_next_profile_and_keeps_it_while_consistent():
    samples = [sample(1, 0, raw=False), sample(2, 100, raw=False), sample(3, 240, raw=False),
               sample(4, 480, raw=False), sample(5, 720, raw=False), sample(6, 960, raw=False)]
    report = replay(samples)
    assert report['counts'] == dict(pose_not_verified=1, busyFrameSkipped=1, confirming=2, confirmed=2,
                                   confirmedAccurate=2)
    assert report['observationIntervalP95Ms'] == 240
    assert report['confirmedIntervalP95Ms'] == 240
    assert [(event['sequence'], event['profile']) for event in report['confirmedEvents']] == [
        (5, 'raw_75_shortlist'), (6, 'raw_75_shortlist')]
    assert not replay(samples, alternate=False)['confirmedEvents']


def test_late_frame_gap_and_discontinuity_each_reset_confirmation():
    samples = [sample(1, 0), sample(2, 250), sample(3, 500, age=260), sample(4, 1100), sample(5, 1350),
               sample(6, 1600, position=3), sample(7, 1850), sample(8, 2100), sample(9, 2350)]
    report = replay(samples)
    assert report['counts']['decision_age'] == 1
    assert report['counts']['observation_gap'] == 1
    assert report['counts']['pose_discontinuity'] == 1
    assert [event['sequence'] for event in report['confirmedEvents']] == [9]


def test_independent_truth_counts_a_confirmed_wrong_pose_and_an_off_map_pose():
    samples = [sample(1, 0), sample(2, 250), sample(3, 500, error=7)]
    assert replay(samples)['counts']['confirmedWrong'] == 1
    samples[-1] = sample(3, 500)
    assert replay(samples, negative=True)['counts']['confirmedWrong'] == 1
