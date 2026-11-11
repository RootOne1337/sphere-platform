"""Lab-only adjacent-image tracking of measured native reference landmarks.

Every flow observation solves absolute current-image PnP against fixed native
XYZ. Flow never renews the last reference check, bypasses a failed mandatory
refresh, or publishes a prior pose through missing/rejected observations.
"""

import hashlib
import time

from motor_worker.route_confirmation import _BoundedConfirmationMixin
from motor_worker.route_reference_lk import FAMILY
from motor_worker.route_tracking import AnchoredRouteLocalizer
from scripts.pilot.browser_route_lab.reference_neighborhood import _ReferenceNeighborhoodSolve

REFERENCE_TEMPORAL_POLICY = "lab_native_reference_current_rgb_anchors512_periodic_refresh_v1"
DISTINCT_SUPPORT_POLICY = "lab_reacquisition_exact_xyz_pixel_dedup_v1"


class _ReferenceTemporalSolve(_ReferenceNeighborhoodSolve):
    MAX_REFERENCE_AGE = .8
    MAX_ANCHORS = 512

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._anchors = self.xyz = None
        self._anchor_localized = False
        self._anchor_received = self._reference_at = None
        self._temporal_frame = self._staged_anchors = None

    def _clear_anchors(self):
        self._anchors = self.xyz = None
        self._anchor_localized = False
        self._anchor_received = self._reference_at = None

    def _stage_solution(self, solved, *, reference_refresh):
        if solved is None or solved[2] < 24:
            return
        winner = next((row for row in self._verified_current
                       if row[0][0] is solved[0] and row[0][1] is solved[1]), None)
        if winner is not None:
            self._staged_anchors = winner[1], winner[2], self._gray, reference_refresh

    def _solve(self, *_unused):
        at = self._temporal_frame.received_at
        reference_age = None if self._reference_at is None else at - self._reference_at
        dt = None if self._anchor_received is None else at - self._anchor_received
        may_track = (self._anchors is not None and self._anchor_localized
                     and dt is not None and 0 < dt <= .25
                     and reference_age is not None and 0 < reference_age < self.MAX_REFERENCE_AGE)
        self.last_diagnostic.update(
            temporalPolicy=REFERENCE_TEMPORAL_POLICY, queryFamily=FAMILY,
            temporalAnchorCount=0 if self.xyz is None else len(self.xyz),
            temporalAnchorLocalized=self._anchor_localized,
            temporalPriorConfirmationCount=self.confirmations,
            temporalAnchorAgeSeconds=dt, referenceAgeSeconds=reference_age,
            referenceRefreshRequired=not may_track,
        )
        if may_track:
            began = time.perf_counter()
            solved = AnchoredRouteLocalizer._flow(self)
            self.last_diagnostic['flowPnPMs'] = (time.perf_counter() - began) * 1000
            if solved is not None and solved[2] >= 24:
                self.last_diagnostic.update(method='native_reference_temporal_flow', verifiedCandidateCount=1)
                self._stage_solution(solved, reference_refresh=False)
                return solved[:4]
            self.last_diagnostic['temporalFlowFailed'] = True
            # This discarded branch cannot be the selected pose. Reserve the
            # owner's bounded eight verification slots for the reference pass.
            self._verified_current.clear()
        # Reference candidates still compete together. An expired reference
        # check or ambiguous native result cannot fall back to old anchors.
        solved = super()._solve()
        self._stage_solution(solved, reference_refresh=True)
        return solved

    def close(self):
        self._clear_anchors()
        self._temporal_frame = self._staged_anchors = None
        super().close()


class ReferenceTemporalLocalizer(_BoundedConfirmationMixin, _ReferenceTemporalSolve):
    """One current RGB, one PnP winner and one bounded confirmation owner."""

    verification_policy = _BoundedConfirmationMixin.verification_policy + ':' + REFERENCE_TEMPORAL_POLICY
    REQUIRE_DISTINCT_SUPPORT = False

    def __init__(self, *args, **kwargs):
        self._support_by_sequence = {}
        self._current_support = None
        super().__init__(*args, **kwargs)
        if self.REQUIRE_DISTINCT_SUPPORT:
            self.verification_policy += ':' + DISTINCT_SUPPORT_POLICY

    def _solve(self, *args):
        solved = super()._solve(*args)
        if not self.REQUIRE_DISTINCT_SUPPORT or solved is None:
            return solved
        for proposal, world, pixels in self._verified_current:
            if proposal[0] is solved[0] and proposal[1] is solved[1]:
                pairs = self.np.column_stack((world, pixels)).astype('<f8', copy=False)
                pairs[pairs == 0] = 0  # Canonicalize signed zero before hashing.
                ordered = pairs[self.np.lexsort(pairs.T[::-1])]
                self._current_support = hashlib.sha256(ordered.tobytes()).digest()
                break
        duplicate = self._current_support is not None and any(
            self._support_by_sequence.get(slot[1]) == self._current_support for slot in self._confirmation.votes)
        waiting = self.confirmations < 3
        withheld = waiting and (duplicate or self._current_support is None)
        self.last_diagnostic.update(distinctSupportPolicy=DISTINCT_SUPPORT_POLICY,
                                    exactSupportSha256=(self._current_support.hex()
                                                        if self._current_support is not None else None),
                                    exactSupportRepeated=duplicate, exactSupportVoteWithheld=withheld)
        # A changed image can retain the exact same matched measurements. Keep
        # it neutral during acquisition instead of giving it a new pose vote.
        return None if withheld else solved

    def observe(self, frame, *, episode_id, goal_revision, scene):
        self._temporal_frame, self._staged_anchors = frame, None
        self._current_support = None
        try:
            pose = super().observe(frame, episode_id=episode_id, goal_revision=goal_revision, scene=scene)
            if self.REQUIRE_DISTINCT_SUPPORT:
                if pose.state in {'confirming', 'localized'} and self._current_support is not None:
                    self._support_by_sequence[frame.receiver_sequence] = self._current_support
                self._support_by_sequence = {slot[1]: self._support_by_sequence[slot[1]]
                                             for slot in self._confirmation.votes
                                             if slot[1] in self._support_by_sequence}
            fresh = self._fresh(frame) and not self.retired and scene == 'active'
            if pose.state in {'confirming', 'localized'} and fresh and self._staged_anchors is not None:
                world, pixels, gray, reference_refresh = self._staged_anchors
                selected = self.np.linspace(0, len(world) - 1, min(len(world), self.MAX_ANCHORS), dtype=int)
                self.xyz = world[selected].copy()
                self.xyz.setflags(write=False)
                image = pixels[selected].astype(self.np.float32).reshape(-1, 1, 2)
                self._anchors = gray, image, self.np.arange(len(self.xyz))
                self._anchor_localized = pose.state == 'localized'
                self._anchor_received = frame.received_at
                if reference_refresh:
                    self._reference_at = frame.received_at
            else:
                self._clear_anchors()
            if pose.state == 'localized' and pose.inliers >= 24 and fresh:
                self._reference_hint = pose.segment, pose.received_at
            elif (self.retired or scene != 'active' or not fresh
                  or pose.reason == 'route_scene_geometry_or_age_unqualified'):
                self._reference_hint = None
            return pose
        except BaseException:
            self._clear_anchors()
            self._reference_hint = None
            self._support_by_sequence.clear()
            raise
        finally:
            self._temporal_frame = self._staged_anchors = self._gray = None
            self._current_support = None

    def close(self):
        self._support_by_sequence.clear()
        super().close()
