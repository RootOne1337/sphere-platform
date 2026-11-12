"""Lab-only adjacent-image tracking of measured native reference landmarks.

Every flow observation solves absolute current-image PnP against fixed native
XYZ. The bounded refresh experiment permits adjacent-frame solves after an
independent reference miss. The independent reference age continues to advance.
"""

import hashlib
import math
import time

from motor_worker.route_confirmation import _BoundedConfirmationMixin
from motor_worker.route_localization import trace_step_scale
from motor_worker.route_reference_lk import FAMILY
from motor_worker.route_tracking import AnchoredRouteLocalizer
from scripts.pilot.browser_route_lab.reference_neighborhood import _ReferenceNeighborhoodSolve

REFERENCE_TEMPORAL_POLICY = "lab_native_reference_current_rgb_anchors512_periodic_refresh_v1"
REFRESH_BRIDGE_POLICY = "lab_native_reference_single_adjacent_miss_bridge_v1"
TWO_FRAME_REFRESH_BRIDGE_POLICY = "lab_native_reference_two_adjacent_miss_bridge_v1"
SEEDED_REFRESH_POLICY = "lab_native_novel_reference_replenishment_v1"
DISTINCT_SUPPORT_POLICY = "lab_reacquisition_exact_xyz_pixel_dedup_v1"
MIDPOINT_POLICY = "lab_source_midpoint_current_pnp_v1"


class _ReferenceTemporalSolve(_ReferenceNeighborhoodSolve):
    MAX_REFERENCE_AGE = .8
    MAX_ADJACENT_AGE = .25
    MAX_SEEDED_AGE = .8
    MAX_ANCHORS = 512
    MAX_REFRESH_BRIDGE_ATTEMPTS = 1
    ALLOW_REFRESH_BRIDGE = False
    ALLOW_SEEDED_REFRESH = False

    def __init__(self, *args, midpoints=None, **kwargs):
        super().__init__(*args, **kwargs)
        self._midpoints = midpoints
        self._last_midpoint_attempt = None
        if midpoints is not None:
            self.verification_policy += ':' + MIDPOINT_POLICY
        self._anchors = self.xyz = None
        self._anchor_localized = False
        self._anchor_received = self._reference_at = None
        self._refresh_bridge_attempts = 0
        self._seeded_refresh_attempted = False
        self._seeded_at = self._reference_world = None
        self._temporal_frame = self._staged_anchors = None

    def _clear_anchors(self):
        self._anchors = self.xyz = None
        self._anchor_localized = False
        self._anchor_received = self._reference_at = None
        self._refresh_bridge_attempts = 0
        self._seeded_refresh_attempted = False
        self._seeded_at = self._reference_world = None

    def _stage_solution(self, solved, *, reference_refresh):
        if solved is None or solved[2] < 24:
            return False
        winner = next((row for row in self._verified_current
                       if row[0][0] is solved[0] and row[0][1] is solved[1]), None)
        if winner is not None:
            self._staged_anchors = winner[1], winner[2], self._gray, reference_refresh
        return winner is not None

    def _measure_flow(self):
        began = time.perf_counter()
        solved = AnchoredRouteLocalizer._flow(self)
        self.last_diagnostic['flowPnPMs'] = (time.perf_counter() - began) * 1000
        return solved

    def _replenish_anchors(self, flow):
        from scripts.pilot.browser_route_lab.reference_seeded_refresh import (
            measure_seeded_reference_refresh,
        )

        self._seeded_refresh_attempted = True
        began = time.perf_counter()
        result = measure_seeded_reference_refresh(
            self, self._gray, self.xyz[flow[4]], flow[5], excluded_world=self._reference_world,
            fresh=lambda: self._fresh(self._temporal_frame),
        )
        self.last_diagnostic.update(seededRefreshAttempted=True, seededRefreshMs=(time.perf_counter() - began) * 1000)
        if result is None or result.solution[2] <= flow[2]:
            return None
        solved = self._verify_correspondences(result.world, result.pixels)
        if solved is None or solved[2] <= flow[2] or not self._stage_solution(solved, reference_refresh=False):
            return None
        self.last_diagnostic.update(method='native_reference_seeded_refresh', verifiedCandidateCount=1,
                                    seededReferenceIndices=result.reference_indices,
                                    seededNovelInliers=result.novel_inliers, seededFlowHeldOut=result.seed_held,
                                    seededReferenceHeldOut=result.reference_held)
        return solved[:4]

    def _measure_midpoint(self, flow=None):
        if (self._midpoints is None or self.previous is None or self._reference_hint is None
                or not 0 < self.last_received - self._reference_hint[1] <= .5
                or not self._fresh(self._temporal_frame)):
            return None
        near = self._nearest(flow[0]) if flow is not None else None
        progress = near[1] if near is not None else self.previous[2]
        seconds = float(self.np.interp(progress, self.cumulative, self.reference_times))
        index = self._midpoints.candidate(seconds)
        if index is None:
            return None
        prior = self._last_midpoint_attempt
        if flow is not None and prior is not None and prior[0] == index and self.last_received - prior[1] < .25:
            return None
        self._last_midpoint_attempt = index, self.last_received
        began = time.perf_counter()
        retained, result = self._midpoints.measure(self, self._gray, index)
        self.last_diagnostic.update(midpointSourceIndex=self._midpoints.source_indices[index],
                                    midpointRetained=retained, midpointMs=(time.perf_counter() - began) * 1000)
        if result is None or not self._fresh(self._temporal_frame):
            return None
        solved, held = result
        if flow is not None:
            step = trace_step_scale(self.lengths)
            angle_limit = 1 + 2 * math.cos(math.radians(8))
            if (self.np.linalg.norm(solved[0] - flow[0]) > .75 * step
                    or self.np.trace(solved[1] @ flow[1].T) < angle_limit):
                return None
            solved = self._midpoints.merge(self, flow, solved)
            if (solved is None or self.np.linalg.norm(solved[0] - flow[0]) > .75 * step
                    or self.np.trace(solved[1] @ flow[1].T) < angle_limit):
                return None
        if not self._stage_solution(solved, reference_refresh=True):
            return None
        self.last_diagnostic.update(method='native_reference_midpoint', midpointHeldOut=held,
                                    verifiedCandidateCount=1)
        return solved[:4]

    def _solve(self, *_unused):
        at = self._temporal_frame.received_at
        reference_age = None if self._reference_at is None else at - self._reference_at
        dt = None if self._anchor_received is None else at - self._anchor_received
        adjacent = (self._anchors is not None and self._anchor_localized
                    and dt is not None and 0 < dt <= self.MAX_ADJACENT_AGE
                    and reference_age is not None and reference_age > 0)
        seeded_age = None if self._seeded_at is None else at - self._seeded_at
        recent_seeded = seeded_age is not None and 0 < seeded_age < self.MAX_SEEDED_AGE
        may_track = adjacent and (reference_age < self.MAX_REFERENCE_AGE or recent_seeded)
        self.last_diagnostic.update(
            temporalPolicy=REFERENCE_TEMPORAL_POLICY, queryFamily=FAMILY,
            temporalAnchorCount=0 if self.xyz is None else len(self.xyz),
            temporalAnchorLocalized=self._anchor_localized,
            temporalPriorConfirmationCount=self.confirmations,
            temporalAnchorAgeSeconds=dt, referenceAgeSeconds=reference_age,
            referenceRefreshRequired=not may_track,
        )
        if may_track:
            solved = self._measure_flow()
            if solved is not None and solved[2] >= 24:
                if solved[2] < 48:
                    midpoint = self._measure_midpoint(solved)
                    if midpoint is not None:
                        return midpoint
                if (self.ALLOW_SEEDED_REFRESH and not self._seeded_refresh_attempted
                        and solved[2] >= 32
                        and (solved[2] < 48 or reference_age >= .75 * self.MAX_REFERENCE_AGE)):
                    refreshed = self._replenish_anchors(solved)
                    if refreshed is not None:
                        return refreshed
                self.last_diagnostic.update(method='native_reference_temporal_flow', verifiedCandidateCount=1)
                self._stage_solution(solved, reference_refresh=False)
                return solved[:4]
            self.last_diagnostic['temporalFlowFailed'] = True
            # This discarded branch cannot be the selected pose. Reserve the
            # owner's bounded eight verification slots for the reference pass.
            self._verified_current.clear()
        # Reference candidates compete before any adjacent-frame fallback.
        solved = super()._solve()
        reference_candidates = self.last_diagnostic.get('verifiedCandidateCount')
        if solved is None and reference_candidates == 0:
            midpoint = self._measure_midpoint()
            if midpoint is not None:
                return midpoint
        if (self.ALLOW_REFRESH_BRIDGE and solved is None and reference_candidates == 0
                and adjacent and self._refresh_bridge_attempts < self.MAX_REFRESH_BRIDGE_ATTEMPTS
                and self.MAX_REFERENCE_AGE <= reference_age <= self.MAX_REFERENCE_AGE + self.MAX_ADJACENT_AGE
                and self._fresh(self._temporal_frame)):
            self._refresh_bridge_attempts += 1
            self.last_diagnostic.update(referenceRefreshBridgeAttempted=True,
                                        referenceRefreshBridgeAttempt=self._refresh_bridge_attempts)
            flow = self._measure_flow()
            if self._stage_solution(flow, reference_refresh=False):
                self.last_diagnostic.update(method='native_reference_refresh_bridge', verifiedCandidateCount=1,
                                            referenceRefreshVerifiedCandidateCount=reference_candidates)
                return flow[:4]
        self._stage_solution(solved, reference_refresh=True)
        return solved

    def close(self):
        self._clear_anchors()
        self._midpoints = self._last_midpoint_attempt = None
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
        if self.ALLOW_REFRESH_BRIDGE:
            self.verification_policy += ':' + (TWO_FRAME_REFRESH_BRIDGE_POLICY
                                                if self.MAX_REFRESH_BRIDGE_ATTEMPTS == 2 else REFRESH_BRIDGE_POLICY)
        if self.ALLOW_SEEDED_REFRESH:
            self.verification_policy += ':' + SEEDED_REFRESH_POLICY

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
                    self._refresh_bridge_attempts = 0
                    self._seeded_refresh_attempted = False
                    self._seeded_at = None
                    self._reference_world = world if self.ALLOW_SEEDED_REFRESH else None
                if self.last_diagnostic.get('method') == 'native_reference_seeded_refresh':
                    self._seeded_at = frame.received_at
                    self.last_diagnostic['seededRefreshAccepted'] = True
                if self.last_diagnostic.get('method') == 'native_reference_refresh_bridge':
                    self.last_diagnostic['referenceRefreshBridgeAccepted'] = True
                if self.last_diagnostic.get('method') == 'native_reference_midpoint':
                    self.last_diagnostic['midpointAccepted'] = True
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
