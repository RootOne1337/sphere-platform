"""Lab-only adjacent-image tracking of measured native reference landmarks.

Every flow observation solves absolute current-image PnP against fixed native
XYZ. Flow never renews the last reference check, bypasses a failed mandatory
refresh, or publishes a prior pose through missing/rejected observations.
"""

import time

from motor_worker.route_confirmation import _BoundedConfirmationMixin
from motor_worker.route_reference_lk import FAMILY
from motor_worker.route_tracking import AnchoredRouteLocalizer
from scripts.pilot.browser_route_lab.reference_neighborhood import _ReferenceNeighborhoodSolve

REFERENCE_TEMPORAL_POLICY = "lab_native_reference_current_rgb_anchors512_periodic_refresh_v1"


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

    def observe(self, frame, *, episode_id, goal_revision, scene):
        self._temporal_frame, self._staged_anchors = frame, None
        try:
            pose = super().observe(frame, episode_id=episode_id, goal_revision=goal_revision, scene=scene)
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
            raise
        finally:
            self._temporal_frame = self._staged_anchors = self._gray = None
