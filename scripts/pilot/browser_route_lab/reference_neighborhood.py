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


class _ReferenceNeighborhoodSolve(ReferenceLKLocalizer):
    MAX_CANDIDATES = 8

    def __init__(self, *args, **kwargs):
        self._reference_hint = self._gradient_ranks = None
        super().__init__(*args, **kwargs)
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
        if not 0 < age <= 2.:
            return [], age
        return list(range(max(0, segment - 2), min(len(self._tiny), segment + 3))), age

    def _solve(self, *_unused):
        began = time.perf_counter()
        scores = self.np.mean((self._tiny - self._thumbnail(self._gray)) ** 2, axis=1)
        ranked = list(map(int, self.np.argsort(scores, kind="stable")[:4]))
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
                count, verified = evaluate_reference(self, self._gray, at)
                retained.append(count)
                if verified is not None:
                    proposals.append(verified[:4])

        measure(candidates)
        # A miss can be a shortlist error even when the next reference has
        # enough geometry. Never retry through ambiguity between verified poses.
        retry = None
        if not proposals and len(candidates) < self.MAX_CANDIDATES and len(ranked) == 4:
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
