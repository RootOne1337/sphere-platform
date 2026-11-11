"""Opt-in lab retrieval of nearby measured reference images after a native pose.

A recent own pose only selects up to five extra reference images. Every pose
still comes from current-image bidirectional LK, absolute PnP and the ordinary
ambiguity, spatial, temporal, freshness and confirmation gates.
"""

import time

from motor_worker.route_confirmation import _BoundedConfirmationMixin
from motor_worker.route_reference_lk import FAMILY, ReferenceLKLocalizer
from scripts.pilot.check_route_coarse_retrieval import evaluate_reference

REFERENCE_NEIGHBORHOOD_POLICY = "lab_native_global3_own_pose_neighbors5_2seconds_v1"


class _ReferenceNeighborhoodSolve(ReferenceLKLocalizer):
    def __init__(self, *args, **kwargs):
        self._reference_hint = None
        super().__init__(*args, **kwargs)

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
        global_candidates = list(map(int, self.np.argsort(scores, kind="stable")[:3]))
        nearby, hint_age = self._local_candidates()
        candidates = list(dict.fromkeys([*global_candidates, *nearby]))
        self.last_diagnostic.update(
            method="measured_reference_lk", queryFamily=FAMILY,
            referenceSearchPolicy=REFERENCE_NEIGHBORHOOD_POLICY,
            globalReferenceIndices=global_candidates, localReferenceIndices=nearby,
            candidateReferenceIndices=candidates, referenceHintAgeSeconds=hint_age,
            coarseSearchMs=(time.perf_counter() - began) * 1000,
        )
        proposals, retained = [], []
        began = time.perf_counter()
        for at in candidates:
            count, verified = evaluate_reference(self, self._gray, at)
            retained.append(count)
            if verified is not None:
                proposals.append(verified[:4])
        self.last_diagnostic.update(
            flowRetainedByCandidate=retained, verifiedCandidateCount=len(proposals),
            candidateMatchPnPMs=(time.perf_counter() - began) * 1000,
        )
        return self._rank_proposals(proposals) if proposals else None

    def close(self):
        self._reference_hint = None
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
