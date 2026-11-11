"""Bounded map-anchored optical flow; no prediction or input authority.

Between descriptor checks, track only previously verified map landmarks and solve
absolute PnP again on the current RGB. Forward/backward LK and the base geometry,
age, corridor, ambiguity and discontinuity checks all remain necessary. A failed
mandatory global check cannot be bypassed by optical flow. Map geometry is fixed.
"""

from __future__ import annotations

import math
import time

from motor_worker.protocol import ProtocolError
from motor_worker.route_localization import (
    SIZE,
    RouteLocalizer,
    extract_gray_features,
    prepare_feature_gray,
    trace_step_scale,
)


class AnchoredRouteLocalizer(RouteLocalizer):
    """Current-image sparse-map tracking for the local API and offline probes.

    Initial/recovery confirmation uses three descriptor-based observations.
    Anchors expire after 0.8 s without a successful descriptor check, even if LK
    looks consistent. Nothing extrapolates through a gap or full occlusion.
    """

    MAX_DESCRIPTOR_AGE = .8
    MAX_ANCHORS = 256
    MIN_FLOW_INLIERS = 20
    REFRESH_WEAK_FLOW = False
    MIN_EARLY_REFRESH_AGE = .5
    SPATIAL_RESCUE_RADIUS = 0

    def __init__(self, *args, recovery_candidate_limit=None, **kwargs):
        super().__init__(*args, **kwargs)
        if (recovery_candidate_limit is not None
                and (type(recovery_candidate_limit) is not int or not self.candidate_limit <= recovery_candidate_limit <= 8)):
            raise ProtocolError('invalid_route_recovery_candidate_limit')
        self.recovery_candidate_limit = recovery_candidate_limit or self.candidate_limit
        self._anchors = None
        self._gray = None
        self._solution = None
        self._frame = None
        self._descriptor_at = None
        self._early_refresh_attempted = False
        self.last_diagnostic = {}
        self._recovery_hint = None

    def _recent_reference_candidate(self):
        recent=super()._recent_reference_candidate()
        if recent is not None:return recent
        if self._recovery_hint is None or self.last_received is None:return None
        index,at=self._recovery_hint
        # Retrieval hint only: still competes with global current-image PnP.
        # It cannot supply a pose, break an ambiguity or authorize movement.
        if 0<self.last_received-at<=2.:
            self.last_diagnostic['recoveryHintReference']=index
            return index
        return None

    def _features(self, frame):
        began = time.perf_counter()
        self._gray = prepare_feature_gray(frame)
        self.last_diagnostic['featurePreparationMs'] = (time.perf_counter()-began)*1000
        # Descriptor extraction is deferred until a global check is necessary.
        return (), ()

    def _extract(self):
        began = time.perf_counter()
        result = extract_gray_features(self._gray, self.mask)
        self.last_diagnostic['featureExtractionMs'] = (time.perf_counter()-began)*1000
        return result

    def _solve_descriptors(self, *, allow_spatial_rescue=False):
        # A similar facade may crowd the correct place out of the three-vote
        # shortlist at acquisition. Widen retrieval only while unconfirmed;
        # exact matches, competing PnP and all current-image gates stay intact.
        regular = self.candidate_limit
        # After a short delivery gap we still have a bounded retrieval hint.
        # Search the normal global shortlist PLUS that local candidate first;
        # widening to eight on every confirmation was slower than the live
        # frame budget and could repeatedly erase otherwise valid solutions.
        recent=self._recent_reference_candidate()
        limit = self.recovery_candidate_limit if self.confirmations < 3 and recent is None else regular
        self.last_diagnostic['descriptorCandidates'] = limit
        try:
            self.candidate_limit = limit
            pixels, descriptors = self._extract()
            solved = RouteLocalizer._solve(self, pixels, descriptors)
        finally:
            self.candidate_limit = regular
        if (not allow_spatial_rescue or solved is not None
                or self.last_diagnostic.get('verifiedCandidateCount') != 0
                or not self.last_diagnostic.get('geometryRejectCounts', {}).get('image_support_degenerate')
                or (reference := RouteLocalizer._recent_reference_candidate(self)) is None):
            return solved
        radius = self.SPATIAL_RESCUE_RADIUS
        indices = self.np.flatnonzero(self.visibility[max(0, reference-radius):reference+radius+1].any(axis=0))
        began = time.perf_counter()
        solved = self._solve_subset(pixels, descriptors, indices)
        self.last_diagnostic.update(spatialRescueReference=reference, spatialRescueLandmarks=len(indices),
                                    spatialRescuePnPMs=(time.perf_counter()-began)*1000,
                                    spatialRescueVerified=solved is not None)
        return solved

    def _flow(self):
        cv, np = self.cv, self.np
        old_gray, old_pixels, ids = self._anchors
        options = dict(winSize=(21, 21), maxLevel=3,
                       criteria=(cv.TERM_CRITERIA_EPS | cv.TERM_CRITERIA_COUNT, 30, .01))
        forward, status, error = cv.calcOpticalFlowPyrLK(old_gray, self._gray, old_pixels, None, **options)
        if forward is None or status is None or error is None:
            return None
        if not np.isfinite(forward).all():
            return None
        backward, back_status, _ = cv.calcOpticalFlowPyrLK(self._gray, old_gray, forward, None, **options)
        if backward is None or back_status is None:
            return None
        points = forward.reshape(-1, 2)
        discrepancy = np.linalg.norm(backward.reshape(-1, 2)-old_pixels.reshape(-1, 2), axis=1)
        inside = ((points[:, 0] >= 0) & (points[:, 0] < SIZE[0])
                  & (points[:, 1] >= 0) & (points[:, 1] < SIZE[1]))
        allowed = np.zeros(len(points), bool)
        xy = np.rint(points[inside]).astype(int)
        xy = np.minimum(xy, np.array(SIZE)-1)
        allowed[inside] = self.mask[xy[:, 1], xy[:, 0]] != 0
        keep = ((status.reshape(-1) == 1) & (back_status.reshape(-1) == 1)
                & np.isfinite(discrepancy) & (discrepancy <= 1.)
                & np.isfinite(error.reshape(-1)) & (error.reshape(-1) <= 12.) & allowed)
        self.last_diagnostic.update(flowCandidates=len(ids), flowRetained=int(keep.sum()))
        if int(keep.sum()) < 24:
            return None
        ids, points = ids[keep], points[keep].astype(np.float64)
        verified = self._verify_correspondences(self.xyz[ids], points)
        if verified is None:
            return None
        center, rotation, count, error, mask = verified
        return center, rotation, count, error, ids[mask], points[mask]

    def _solve(self, *_unused):
        age = (None if self._descriptor_at is None
               else self._frame.received_at-self._descriptor_at)
        may_track = (self._anchors is not None and self.confirmations >= 3
                     and age is not None and 0 < age < self.MAX_DESCRIPTOR_AGE)
        self.last_diagnostic.update(descriptorAgeSeconds=age, mandatoryGlobalCheck=not may_track)
        began = time.perf_counter()
        solved = self._flow() if may_track else None
        if may_track:
            self.last_diagnostic['flowPnPMs'] = (time.perf_counter()-began)*1000
        if solved is not None and solved[2] < self.MIN_FLOW_INLIERS:
            self.last_diagnostic['flowBelowRequiredInliers'] = solved[2]
            solved = None
        if solved is not None:
            self.last_diagnostic["method"] = "map_anchored_flow"
            if (self.REFRESH_WEAK_FLOW and not self._early_refresh_attempted and age >= self.MIN_EARLY_REFRESH_AGE
                    and solved[2] < 2 * self.MIN_FLOW_INLIERS):
                self._early_refresh_attempted = True
                refreshed = self._solve_descriptors()
                use_refresh = bool(refreshed is not None and refreshed[2] > solved[2]
                                   and self.np.linalg.norm(refreshed[0] - solved[0]) <= trace_step_scale(self.lengths)
                                   and self.np.trace(refreshed[1] @ solved[1].T) >= 1 + 2 * math.cos(math.radians(8.)))
                self.last_diagnostic["weakFlowRefreshAccepted"] = use_refresh
                if use_refresh:
                    self.last_diagnostic["method"] = "descriptor_pnp"
                    solved = refreshed
        else:
            self.last_diagnostic["method"] = "descriptor_pnp"
            if may_track and self.SPATIAL_RESCUE_RADIUS:
                solved = self._solve_descriptors(allow_spatial_rescue=True)
            else:
                solved = self._solve_descriptors()
        self._solution = solved
        return solved

    def observe(self, frame, *, episode_id, goal_revision, scene):
        self._frame, self._solution, self._gray = frame, None, None
        self.last_diagnostic = dict(method="not_attempted")
        try:
            pose = super().observe(frame, episode_id=episode_id, goal_revision=goal_revision, scene=scene)
            if pose.state=='localized':self._recovery_hint=(pose.segment,frame.received_at)
            elif self.retired or scene!='active':self._recovery_hint=None
            if pose.state in {"confirming", "localized"} and self._solution is not None:
                ids, pixels = self._solution[4:]
                # Bounded storage: one gray image plus existing map landmark IDs.
                selected = self.np.linspace(0, len(ids)-1, min(len(ids), self.MAX_ANCHORS), dtype=int)
                self._anchors = (self._gray, pixels[selected].astype(self.np.float32).reshape(-1, 1, 2),
                                 ids[selected].copy())
                if self.last_diagnostic["method"] == "descriptor_pnp":
                    self._descriptor_at = frame.received_at
                    self._early_refresh_attempted = False
            else:
                self._anchors, self._descriptor_at = None, None
            self.last_diagnostic["state"] = pose.state
            return pose
        except Exception:
            self._recovery_hint=None
            self._anchors, self._descriptor_at = None, None
            self.confirmations, self.previous = 0, None
            self.recent_confirmed_sources.clear()
            raise
        finally:
            self._frame, self._solution, self._gray = None, None, None
