import unittest

from scripts.pilot.route_reactivity import summarize_reactivity, summarize_vehicle_replay_continuity


class ReactivityTests(unittest.TestCase):
    def sample(self, at, **overrides):
        return dict(elapsedMs=at, ageMs=40, computeMs=20, state='following', poseState='localized') | overrides

    def event(self, stage, at, **overrides):
        return dict(stage=stage, at_ms=at, sequence=8, gesture=2, action=2, pointer_id=0) | overrides

    def test_receipt_pairs_only_native_identity_not_source_sequence_or_device_clock(self):
        report = dict(observations=[self.sample(200)], nativeInputs=[
            self.event('submitted', 900), self.event('receipt', 927, outcome='applied', device_uptime_ms=1)])
        result = summarize_reactivity(report)
        self.assertEqual(result['nativeSubmitToAppliedAckMs']['p95'], 27)
        self.assertFalse(result['fullAndroidLatencyKnown'])
        self.assertFalse(result['executionQualified'])

    def test_duplicate_or_missing_submissions_never_create_false_fast_ack(self):
        rows = [self.event('submitted', 900), self.event('submitted', 910),
                self.event('receipt', 927, outcome='applied'),
                self.event('receipt', 940, sequence=9, outcome='applied')]
        result = summarize_reactivity(dict(nativeInputs=rows))
        self.assertEqual(result['nativeSubmitToAppliedAckMs']['count'], 0)
        self.assertEqual(result['nativeReceiptsAmbiguous'], 1)
        self.assertEqual(result['nativeReceiptsUnmatched'], 1)

    def test_tail_or_decimated_coverage_does_not_claim_original_rate(self):
        report = dict(observationCount=200, observations=[self.sample(1000), self.sample(1600)])
        result = summarize_reactivity(report)
        self.assertEqual(result['observationCoverage'], 'incomplete')
        self.assertEqual(result['retainedCorrectionGapMs']['maximum'], 600)
        self.assertFalse(result['correctionCadenceQualified'])

    def test_stale_unknown_waiting_are_not_usable_corrections(self):
        rows = [self.sample(100), {**self.sample(200), 'poseState': 'unknown'},
                {**self.sample(300), 'ageMs': 250}, {**self.sample(400), 'state': 'waiting'}, self.sample(500)]
        result = summarize_reactivity(dict(observationCount=5, observations=rows))
        self.assertEqual(result['freshFollowingCorrections'], 2)
        self.assertEqual(result['retainedCorrectionGapMs']['p95'], 400)
        self.assertEqual(result['sourceFrameToReplyMs']['maximum'], 250)

    def test_missing_counters_are_unknown_and_empty_intervals_are_null(self):
        result = summarize_reactivity({})
        self.assertEqual(result['observationCoverage'], 'unknown')
        self.assertIsNone(result['nativeSubmitToAppliedAckMs']['maximum'])

    def test_negative_nan_or_reordered_clock_rejected(self):
        for rows in ([self.sample(200), self.sample(100)], [{**self.sample(100), 'computeMs': float('nan')}],
                     [{**self.sample(100), 'ageMs': -1}]):
            with self.subTest(rows=rows), self.assertRaises(ValueError):
                summarize_reactivity(dict(observations=rows))

    def test_rejected_input_never_counts_as_applied(self):
        result = summarize_reactivity(dict(nativeInputs=[self.event('submitted', 900),
            self.event('receipt', 940, outcome='expired')]))
        self.assertEqual(result['nativeSubmitToAppliedAckMs']['count'], 0)
        self.assertEqual(result['nativeRejectedOutcomes'], {'expired': 1})


class VehicleReplayContinuityTests(unittest.TestCase):
    def sample(self, seconds, age, *, phase='following', pose_state='localized', speed=True,
               pedal='throttle', steering=0., progress=.25):
        return dict(seconds=seconds, sourceAgeMs=age, sourceExpired=age >= 250,
                    pose=dict(state=pose_state, segment=4, progress_units=1.),
                    vehicle=dict(phase=phase, reason='example', speedAccepted=speed, pedal=pedal,
                                 steering=steering, progressFraction=progress, maxDecisionAgeMs=450,
                                 maxAnswerHoldMs=350))

    def test_measures_localization_and_control_separately_across_entire_window(self):
        rows = [self.sample(10.125, 100), self.sample(10.250, 75),
                self.sample(10.5, 250), self.sample(10.75, 50, speed=False),
                self.sample(11., 50, pedal='coast'), self.sample(11.25, 50, pedal='coast', steering=.1),
                self.sample(11.5, 25, phase='stopped'), self.sample(11.75, 25), self.sample(12., 25)]
        report = summarize_vehicle_replay_continuity(rows, 10., 12.)
        self.assertEqual(report['localization']['firstTimelyReplyOffsetMs'], 225)
        self.assertEqual(report['localization']['maximumTimelyReplyGapMs'], 475)
        self.assertEqual(report['localization']['lastTimelyReply']['replyOffsetMs'], 1775)
        control = report['optimisticPlanEligibility']
        self.assertEqual(control['startupWithoutEligiblePlanMs'], 225)
        self.assertEqual(control['spanCount'], 2)
        self.assertEqual(control['eligibleDurationMs'], 675)
        self.assertEqual(control['longestEligibleSpanMs'], 450)
        self.assertEqual(control['longestNoEligibleSpanMs'], 625)
        self.assertEqual(control['finalWithoutEligiblePlanMs'], 475)
        self.assertEqual(control['lastEligibleReply']['replyOffsetMs'], 1300)
        self.assertEqual(control['lastEligiblePermitEndsOffsetMs'], 1525)
        self.assertEqual(report['firstTerminalReply']['remainderMs'], 475)

    def test_replacement_and_expired_reply_revoke_at_answer(self):
        rows = [self.sample(0., 20), self.sample(.125, 25), self.sample(.25, 250)]
        report = summarize_vehicle_replay_continuity(rows, 0., 1.)
        self.assertEqual(report['optimisticPlanEligibility']['spanCount'], 1)
        self.assertEqual(report['optimisticPlanEligibility']['eligibleDurationMs'], 480)
        self.assertEqual(report['optimisticPlanEligibility']['lastEligiblePermitEndsOffsetMs'], 500)

    def test_no_valid_plan_or_pose_leaves_whole_window_uncovered(self):
        rows = [self.sample(.125, 250), self.sample(.5, 10, pose_state='confirming')]
        report = summarize_vehicle_replay_continuity(rows, 0., 1.)
        self.assertEqual(report['localization']['maximumTimelyReplyGapMs'], 1000)
        self.assertIsNone(report['localization']['lastTimelyReply'])
        self.assertEqual(report['optimisticPlanEligibility']['eligibleDurationMs'], 0)
        self.assertEqual(report['optimisticPlanEligibility']['startupWithoutEligiblePlanMs'], 1000)
        self.assertEqual(report['optimisticPlanEligibility']['finalWithoutEligiblePlanMs'], 1000)
        self.assertIsNone(report['optimisticPlanEligibility']['lastEligiblePermitEndsOffsetMs'])
        self.assertIsNone(report['firstTerminalReply'])

    def test_late_terminal_reply_has_no_claim_of_browser_stop(self):
        rows = [self.sample(.875, 250, phase='stopped')]
        report = summarize_vehicle_replay_continuity(rows, 0., 1.)
        self.assertFalse(report['firstTerminalReply']['sourceTimely'])
        self.assertEqual(report['firstTerminalReply']['replyOffsetMs'], 1125)
        self.assertEqual(report['firstTerminalReply']['remainderMs'], 0)

    def test_invalid_timing_cannot_produce_continuity(self):
        invalid = ([self.sample(.5, 20), self.sample(.25, 30)],
                   [self.sample(.125, 240), self.sample(.25, 10)],
                   [self.sample(.125, 250) | {'sourceExpired': False}])
        for rows in invalid:
            with self.subTest(rows=rows), self.assertRaisesRegex(ValueError, 'vehicle_replay_continuity_clock'):
                summarize_vehicle_replay_continuity(rows, 0., 1.)
