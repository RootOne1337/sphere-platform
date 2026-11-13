import pytest

from scripts.pilot.browser_route_lab.audit_control_timeline import summary


def observation(sequence, *, phase='following', pose='localized', age=80, reference=1.):
    return dict(sequence=sequence, seconds=sequence / 10, window=0, referenceSeconds=reference,
                pose=dict(state=pose, reason='route_pose_not_verified'),
                plan=dict(phase=phase, speedAccepted=phase == 'following', reason='arrival'),
                sourceAgeMs=age, health=1000, kmh=0)


def receipt(*rows, phase='vehicle_relocalization_timeout', complete=True):
    return dict(schema='sphere-browser-faggio-closed-loop-v1', completeEvidence=complete, phase=phase,
                observations=list(rows), referenceDurationSeconds=12., sourceUnchanged=True,
                runtimeUnchanged=True, controlInputs=dict(videoOnly=True))


def test_legacy_route_loss_excludes_stale_and_unlocalized_progress():
    report = summary(receipt(observation(1, reference=2.), observation(2, age=250, reference=9.),
                             observation(3, pose='unknown', reference=8.)))
    assert report['reachedReferenceSeconds'] == 2.
    assert report['finalLossOfAuthority'] == dict(sequence=2, seconds=.2, stage='host_source_age', reason='host_source_age')
    assert report['stageBlocks'] == dict(host_source_age=1, pose=1)
    assert report['blockReasons'] == dict(host_source_age=1, route_pose_not_verified=1)
    assert report['timing']['browserSourceAge']['samples'] == 0
    assert not report['videoOnlyFinishWithUnchangedInputs']


def test_browser_rejection_excludes_host_authorization_and_keeps_both_clocks():
    row = observation(1)
    row['controlDecision'] = dict(eligible=True, blockedBy=None)
    row['browserAcknowledgement'] = dict(analog=dict(blockedBy='source_age', sourceAgeMs=263))
    report = summary(receipt(row, phase='vehicle_camera_trace_end_confirmed'))
    assert report['stageBlocks'] == {'browser_source_age': 1}
    assert report['reachedReferenceSeconds'] is None
    assert report['timing']['hostSourceAge']['p95Ms'] == 80
    assert report['timing']['browserSourceAge']['p95Ms'] == 263
    assert not report['controllerConfirmedFinish']


def test_confirmed_finish_requires_a_finished_receipt_and_tracks_input_integrity():
    rows = (observation(1), observation(2, phase='arrived'))
    with pytest.raises(ValueError, match='finished'):
        summary(receipt(*rows, complete=False))
    run = receipt(*rows, phase='vehicle_camera_trace_end_confirmed')
    assert summary(run)['videoOnlyFinishWithUnchangedInputs']
    assert summary(run)['finalLossOfAuthority'] is None
    run['runtimeUnchanged'] = False
    assert summary(run)['controllerConfirmedFinish']
    assert not summary(run)['videoOnlyFinishWithUnchangedInputs']


def test_incoming_localization_after_outgoing_loss_is_not_a_handoff():
    waiting = observation(1, pose='unknown', reference=None)
    waiting['incomingWindow'] = dict(window=1, state='localized', referenceSeconds=24.1)
    outside = observation(2, reference=23.95)
    outside['incomingWindow'] = dict(window=1, state='localized', referenceSeconds=24.2)
    accepted = observation(3, reference=24.3)
    accepted['incomingWindow'] = dict(window=1, state='localized', referenceSeconds=24.3)
    run = receipt(waiting, outside, accepted)
    run['mapOverlaps'] = [dict(firstSharedSeconds=24, lastSharedSeconds=31.75)]
    run['handoffs'] = [dict(sequence=3, window=1)]
    assert summary(run)['handoffObservations'] == {
        1: dict(observations=3, incomingLocalized=3, outgoing_not_localized=1,
                outside_shared_interval=1, handoff=1),
    }


def test_signed_recovery_reports_preliminary_support_without_admitting_rejected_pose():
    allowed = observation(1, reference=31.4)
    allowed['diagnostic'] = dict(descriptorBestRansacInliers=300)
    rejected = observation(2, pose='unknown', reference=None)
    rejected['diagnostic'] = dict(
        signedRewindConfirmation='awaiting_second_frame',
        signedRecoveryRejections=[dict(reason='arc_below_recovery_floor')] * 4,
    )
    latched = observation(3, pose='unknown', reference=None)
    latched['diagnostic'] = dict(
        signedRewindConfirmation='two_frames', descriptorBestRansacInliers=260,
        signedRecoveryRejections=[dict(reason='arc_below_recovery_floor')] * 2,
    )
    report = summary(receipt(allowed, rejected, latched))
    recovery = report['signedRecoveryObservations']
    assert report['reachedReferenceSeconds'] == 31.4
    assert report['stageBlocks'] == {'pose': 2}
    assert recovery['affectedFrames'] == 2
    assert recovery['framesByReason'] == {'arc_below_recovery_floor': 2}
    assert recovery['proposalsByReason'] == {'arc_below_recovery_floor': 6}
    assert recovery['confirmations'] == {'awaiting_second_frame': 1, 'two_frames': 1}
    assert recovery['maxDescriptorRansacInliersOnAffectedFrames'] == 260
    assert recovery['firstFrame']['sequence'] == 2
    assert recovery['lastFrame']['controlBlockedBy'] == 'pose'
