"""Opt-in lab retrieval of nearby measured reference images after a native pose.

A recent own pose only selects up to five extra reference images. Every pose
still comes from current-image bidirectional LK, absolute PnP and the ordinary
ambiguity, spatial, temporal, freshness and confirmation gates.
"""

import time

from motor_worker.route_confirmation import _BoundedConfirmationMixin
from motor_worker.route_reference_lk import FAMILY, ReferenceLKLocalizer
from scripts.pilot.check_route_coarse_retrieval import evaluate_reference
from scripts.pilot.route_epipolar_proposals import GradientRanks

REFERENCE_NEIGHBORHOOD_POLICY = "lab_native_global3_neighbors5_rank4_gradient3_budget8_v3"
LOSS_REFERENCE_POLICY = "lab_native_loss_reference_conflict_2to5s_v1"
START_AMBIGUITY_POLICY = "lab_native_narrow_start_support_check_v1"


class _ReferenceNeighborhoodSolve(ReferenceLKLocalizer):
    MAX_CANDIDATES = 8
    CHECK_LOSS_REFERENCE = False
    CHECK_START_AMBIGUITY = False
    STARTUP_NARROW_SPAN_FRACTION = .20
    NEIGHBOR_HINT_SECONDS = 2.
    LOSS_REFERENCE_SECONDS = 5.

    def __init__(self, *args, **kwargs):
        self._reference_hint = self._gradient_ranks = None
        super().__init__(*args, **kwargs)
        if self.CHECK_LOSS_REFERENCE:
            self.verification_policy += ':' + LOSS_REFERENCE_POLICY
        if self.CHECK_START_AMBIGUITY:
            self.verification_policy += ':' + START_AMBIGUITY_POLICY
        try:
            self._gradient_ranks = GradientRanks(self._cache.arrays['grays'], self.mask)
        except BaseException:
            self.close()
            raise

    def _local_candidates(self):
        if self._reference_hint is None or self.last_received is None or self.retired:
            return [], None
        segment, observed_at = self._reference_hint
        age = self.last_received - observed_at
        if not 0 < age <= self.NEIGHBOR_HINT_SECONDS:
            return [], age
        return list(range(max(0, segment - 2), min(len(self._tiny), segment + 3))), age

    def _measure_reference(self, index):
        return evaluate_reference(self, self._gray, index)

    def _solve(self, *_unused):
        began = time.perf_counter()
        scores = self.np.mean((self._tiny - self._thumbnail(self._gray)) ** 2, axis=1)
        checking_start = self.CHECK_START_AMBIGUITY and self._reference_hint is None and self.confirmations < 3
        rank_limit = self.MAX_CANDIDATES if checking_start else 4
        ranked = list(map(int, self.np.argsort(scores, kind="stable")[:rank_limit]))
        global_candidates = ranked[:3]
        nearby, hint_age = self._local_candidates()
        candidates = list(dict.fromkeys([*global_candidates, *nearby]))
        self.last_diagnostic.update(
            method="measured_reference_lk", queryFamily=FAMILY,
            referenceSearchPolicy=REFERENCE_NEIGHBORHOOD_POLICY,
            globalReferenceIndices=global_candidates, localReferenceIndices=nearby,
            referenceHintAgeSeconds=hint_age,
            coarseSearchMs=(time.perf_counter() - began) * 1000,
        )
        proposals, retained = [], []
        began = time.perf_counter()

        def measure(indices):
            for at in indices:
                count, verified = self._measure_reference(at)
                retained.append(count)
                if verified is not None:
                    proposals.append(verified[:4])

        measure(candidates)
        if checking_start and proposals and (leading := self._rank_proposals(proposals)) is not None:
            pixels = next((points for proposal, _, points in self._verified_current
                           if proposal[0] is leading[0] and proposal[1] is leading[1]), None)
            if pixels is not None:
                span = float(self.np.ptp(pixels[:, 0]) / self._gray.shape[1])
                self.last_diagnostic['startupReferenceHorizontalSpan'] = span
                if span < self.STARTUP_NARROW_SPAN_FRACTION:
                    start_alternatives = [at for at in ranked if at not in candidates][
                        :self.MAX_CANDIDATES - len(candidates)]
                    candidates.extend(start_alternatives)
                    measure(start_alternatives)
                    self.last_diagnostic['startupAlternativeReferenceIndices'] = start_alternatives
        loss_reference, loss_conflict = None, False
        winner = None
        if (self.CHECK_LOSS_REFERENCE and self.confirmations < 3 and hint_age is not None
                and self.NEIGHBOR_HINT_SECONDS < hint_age <= self.LOSS_REFERENCE_SECONDS
                and len(candidates) < self.MAX_CANDIDATES and proposals):
            previous_index = self._reference_hint[0]
            if previous_index not in candidates and (winner := self._rank_proposals(proposals)) is not None:
                # Use the previous segment to select a source image. Only its
                # measured current-image geometry may block the provisional fit.
                loss_reference = previous_index
                candidates.append(loss_reference)
                previous_count = len(proposals)
                measure([loss_reference])
                if len(proposals) > previous_count:
                    loss_conflict = self._rank_proposals([winner, proposals[-1]]) is None
                self.last_diagnostic.update(lossReferencePolicy=LOSS_REFERENCE_POLICY,
                                            lossReferenceIndex=loss_reference,
                                            lossReferenceConflict=loss_conflict)
        # A miss can be a shortlist error even when the next reference has
        # enough geometry. Never retry through ambiguity between verified poses.
        retry = None
        if not proposals and len(candidates) < self.MAX_CANDIDATES and len(ranked) >= 4:
            if ranked[3] not in candidates:
                retry = ranked[3]
                candidates.append(retry)
                measure([retry])
        gradient = []
        remaining = self.MAX_CANDIDATES - len(candidates)
        if not proposals and remaining:
            gradient = [int(at) for at in self._gradient_ranks.rank(self._gray)
                        if at not in candidates][:min(3, remaining)]
            measure(gradient)
        self.last_diagnostic.update(
            candidateReferenceIndices=candidates + gradient, retryReferenceIndex=retry,
            gradientReferenceIndices=gradient,
            flowRetainedByCandidate=retained, verifiedCandidateCount=len(proposals),
            candidateMatchPnPMs=(time.perf_counter() - began) * 1000,
        )
        if loss_reference is not None:
            return None if loss_conflict else winner
        return self._rank_proposals(proposals) if proposals else None

    def close(self):
        self._reference_hint = None
        self._gradient_ranks = None
        super().close()


class ReferenceNeighborhoodLocalizer(_BoundedConfirmationMixin, _ReferenceNeighborhoodSolve):
    """One frame/confirmation owner; global lookup remains active on every solve."""

    verification_policy = _BoundedConfirmationMixin.verification_policy + ":" + REFERENCE_NEIGHBORHOOD_POLICY

    def observe(self, frame, *, episode_id, goal_revision, scene):
        try:
            pose = super().observe(frame, episode_id=episode_id, goal_revision=goal_revision, scene=scene)
        except BaseException:
            self._reference_hint = None
            raise
        if (pose.state == "localized" and pose.inliers >= 24 and not self.retired
                and scene == "active" and self._fresh(frame)):
            self._reference_hint = pose.segment, pose.received_at
        elif (self.retired or scene != "active" or not self._fresh(frame)
              or pose.reason == "route_scene_geometry_or_age_unqualified"):
            self._reference_hint = None
        return pose
