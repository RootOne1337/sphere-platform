"""Compare localization variants on the exact receiver frames around a drive loss."""

from __future__ import annotations

import argparse
import hashlib
import json
import math
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor
from contextlib import ExitStack, closing
from pathlib import Path
from time import perf_counter
from uuid import uuid4

from scripts.pilot.atomic_json import write_json
from scripts.pilot.browser_route_lab.audit_control_timeline import latency, summary
from scripts.pilot.browser_route_lab.follow_world import render_camera_for_frame

VARIANTS = ("baseline", "early-refresh", "one-frame-bridge", "two-frame-bridge",
            "seeded-refresh", "epipolar", "pooled-neighbors")


def select_case(drive, sequence, before, after):
    rows = drive["observations"]
    center = next((row for row in rows if row["sequence"] == sequence), None)
    if center is None:
        raise ValueError(f"Observation {sequence} is absent")
    if not all(math.isfinite(value) and 0 < value <= 30 for value in (before, after)):
        raise ValueError("Window padding must be between 0 and 30 seconds")
    low, high = center["seconds"] - before, center["seconds"] + after
    selected = [row for row in rows if low <= row["seconds"] <= high]
    # A fresh observer may only use a contiguous span in a single map window.
    same = [row for row in selected if row["window"] == center["window"]]
    if not center.get("frame") or not any(row.get("frame") and row["seconds"] < center["seconds"] for row in same):
        raise ValueError(f"Exact incident and warm-up frames are required for {sequence}")
    if not any(row.get("frame") and row["seconds"] > center["seconds"] for row in same):
        raise ValueError(f"Exact frames after {sequence} are required")
    return same, len(selected) - len(same)


def frame_path(receipt, row):
    name = row["frame"]
    if name != f"frames/{row['sequence']:06d}.jpg":
        raise ValueError("Unexpected receiver frame path")
    path = (receipt.parent / name).resolve(strict=True)
    if path.parent != receipt.parent / "frames":
        raise ValueError("Receiver frame escapes run directory")
    return path


def native_spec(drive, window, bank):
    from scripts.pilot.browser_route_lab.audit_drive_poses import read_bound

    job = drive["windowMaps"][window]["job"]
    native, = [row for row in drive["referenceLKMaps"] if row["job"] == job]
    if bank is None:
        return Path(native["route"]), native["sha256"], native
    path, sha = Path(bank[1]), bank[2]
    recorded = read_bound(Path(native["route"]), native["sha256"])
    candidate = read_bound(path, sha)
    keys = ("source_capture_sha256", "source_geometry_sha256", "profile", "intrinsics",
            "camera_trace", "source_seconds", "source_frame_indices", "reference_rgb_sha256")
    if any(recorded[key] != candidate[key] for key in keys):
        raise ValueError("Alternate bank must use the recorded frame, source and geometry bindings")
    return path, sha, native


def merge_neighbor_measurements(point_sets, np):
    """Merge same-XYZ observations only when their measured pixels agree."""
    grouped = defaultdict(list)
    for world, image in point_sets:
        for xyz, pixel in zip(world, image, strict=True):
            grouped[tuple(xyz)].append(pixel)
    world, image = [], []
    for xyz, pixels in grouped.items():
        center = np.median(pixels, axis=0)
        if np.max(np.linalg.norm(pixels - center, axis=1)) <= 2:
            world.append(xyz)
            image.append(center)
    return np.asarray(world, dtype=float).reshape(-1, 3), np.asarray(image, dtype=float).reshape(-1, 2)


def make_localizer(variant, drive, route, clock, *, midpoints=None):
    from types import SimpleNamespace

    from scripts.pilot.browser_route_lab.reference_neighborhood import _ReferenceNeighborhoodSolve
    from scripts.pilot.browser_route_lab.reference_seeded_refresh import _measure_partition
    from scripts.pilot.browser_route_lab.reference_temporal import ReferenceTemporalLocalizer
    from scripts.pilot.check_route_coarse_retrieval import evaluate_reference

    class ExtraRecovery(_ReferenceNeighborhoodSolve):
        def _measure_reference(self, index):
            if variant != "pooled-neighbors":
                return super()._measure_reference(index)

            def verify(world, pixels):
                self.measured[index] = (world, pixels)
                return self._verify_correspondences(world, pixels)

            return evaluate_reference(self, self._gray, index, verify=verify)

        def _pooled_proposals(self):
            hubs = sorted(self.measured, key=lambda i: (-len(self.measured[i][0]), i))[:3]
            groups = {tuple(i for i in sorted(self.measured) if abs(i - hub) <= 1) for hub in hubs}
            verifier = SimpleNamespace(cv=self.cv, np=self.np, K=self.K,
                                       last_diagnostic={}, _record_geometry_rejection=lambda _reason: None)
            for group in sorted(groups):
                if len(group) < 2:
                    continue
                world, pixels = merge_neighbor_measurements([self.measured[i] for i in group], self.np)
                yield world, pixels, _measure_partition(self, verifier, world, pixels)

        def _epipolar_proposals(self):
            xyz = self._cache.arrays["xyz"]
            for ids, pixels in self.epipolar.measure(self._gray):
                yield xyz[ids], pixels.astype(float), True

        def _solve(self, *_unused):
            self.measured = {}
            solved = super()._solve()
            if (solved is not None or self.last_diagnostic.get("verifiedCandidateCount") != 0
                    or self.clock() - self._temporal_frame.received_at > .125):
                return solved
            began = perf_counter()
            measurements, proposals = [], []
            candidates = self._pooled_proposals() if variant == "pooled-neighbors" else self._epipolar_proposals()
            for world, pixels, holdout in candidates:
                if not self._fresh(self._temporal_frame):
                    break
                measurements.append(dict(matches=len(world), heldOut=None if not holdout or holdout is True else holdout[1]))
                if len(world) >= 24 and holdout:
                    verified = self._verify_correspondences(world, pixels)
                    if verified is not None:
                        proposals.append(verified)
            self.last_diagnostic.update(extraMeasurements=measurements, extraVerified=len(proposals),
                                        extraMs=(perf_counter() - began) * 1000)
            if proposals:
                self.last_diagnostic.update(method=variant, verifiedCandidateCount=len(proposals))
                winner = self._rank_proposals(proposals)
                return None if winner is None else winner[:4]
            return None

    class ExtendedTemporal(ReferenceTemporalLocalizer, ExtraRecovery):
        pass

    # Each variant toggles one mechanism against the receipt's temporal settings.
    base = ExtendedTemporal if variant in {"epipolar", "pooled-neighbors"} else ReferenceTemporalLocalizer

    class Localizer(base):
        MAX_REFERENCE_AGE = .8 if variant == "early-refresh" else drive["referenceRefreshSeconds"]
        REQUIRE_DISTINCT_SUPPORT = drive.get("referenceDistinctSupport", False)
        CHECK_LOSS_REFERENCE = drive.get("referenceLossContext", False)
        CHECK_START_AMBIGUITY = drive.get("startupReferenceAmbiguityCheck", False)
        ALLOW_REFRESH_BRIDGE = drive.get("boundedReferenceRefresh", False) or variant in {
            "one-frame-bridge", "two-frame-bridge"}
        MAX_REFRESH_BRIDGE_ATTEMPTS = 2 if (variant == "two-frame-bridge" or (
            variant != "one-frame-bridge" and drive.get("twoFrameReferenceRefresh", False))) else 1
        ALLOW_SEEDED_REFRESH = drive.get("replenishReferenceAnchors", False) or variant == "seeded-refresh"

    owner = Localizer(route, capture_epoch=str(uuid4()), episode_id=str(uuid4()), goal_revision=str(uuid4()),
                      clock=clock, midpoints=midpoints)
    try:
        if variant == "epipolar":
            from scripts.pilot.route_epipolar_proposals import EpipolarProposals

            owner.epipolar = EpipolarProposals(owner._cache.arrays)
    except BaseException:
        owner.close()
        raise
    return owner


def score_position(row, center, rotation, alignment, np, tracker=None):
    exact = "renderCameraForFrame" in row
    if exact:
        render = render_camera_for_frame(
            row["renderCameraForFrame"], sequence=row["sequence"],
            timestamp_us=row["timing"]["frameTimestampUs"], browser_ms=row["sourceBrowserMs"],
        )
        if render is None:
            raise ValueError("Renderer pose does not belong to the scored frame")
    else:
        render = row.get("renderCameraAtReceipt")
        if not render or not 0 <= row["sourceBrowserMs"] - render["renderAtMs"] <= 25:
            return None
    linear, translation, proof = alignment
    if proof["p95MapUnits"] > 5:
        return None
    x, height, z = render["position"]
    qx, qy, qz, qw = render["quaternion"]
    forward = linear @ np.asarray(rotation).reshape(3, 3)[2]
    if np.linalg.norm(forward[:2]) <= 1e-8:
        return None
    expected_yaw = math.atan2(-2 * (qx * qz + qy * qw), 1 - 2 * (qx**2 + qy**2))
    yaw = math.degrees(math.atan2(forward[0], forward[1]) - expected_yaw)
    truth = np.asarray([x, -z, height])
    score = dict(xyError=float(np.linalg.norm((linear @ center + translation - truth)[:2])),
                 yawErrorDeg=abs((yaw + 180) % 360 - 180))
    if tracker is not None:
        score["sameRenderFrame"] = exact
        expected = tracker._nearest(np.linalg.solve(linear, truth - translation))
        estimated = tracker._nearest(np.asarray(center))
        if expected is not None and estimated is not None:
            expected_seconds, estimated_seconds = np.interp(
                [expected[1], estimated[1]], tracker.cumulative, tracker.reference_times)
            score["signedSourceProgressErrorSeconds"] = float(estimated_seconds - expected_seconds)
    return score


def run_variant(receipt_path, receipt_sha, sequence, before, after, variant, bank, midpoint_bank=None,
                alignment_window=None):
    from scripts.pilot.route_cpu_runtime import initialize_route_cpu_runtime
    initialize_route_cpu_runtime()
    import cv2 as cv
    import numpy as np

    from motor_worker.policy import PolicyFrame
    from motor_worker.route_reference_lk import ReferenceLKRoute
    from scripts.pilot.browser_route_lab.audit_drive_poses import (
        fit_viewer_alignment,
        map_source,
        read_bound,
    )
    from scripts.pilot.browser_route_lab.capture_world import read_share
    from scripts.pilot.browser_route_lab.follow_world import file_sha

    cv.setNumThreads(1)
    receipt_path = Path(receipt_path)
    drive = read_bound(receipt_path, receipt_sha)
    rows, clipped = select_case(drive, sequence, before, after)
    window = rows[0]["window"]
    path, sha, original = native_spec(drive, window, bank)
    capture_path = Path(drive["reference"]) / "capture.json"
    capture_sha = file_sha(capture_path)
    binding, _, references = map_source(drive["windowMaps"][window], read_bound(capture_path, capture_sha),
                                        capture_sha, original)
    source_trace = np.asarray(binding["camera_trace"])
    reference_positions = np.asarray([read_share(row["shareUrl"])["at"] for row in references])
    if alignment_window is not None:
        low, high = alignment_window
        source_seconds = np.asarray([row["timestampUs"] / 1e6 for row in references])
        inside = (low <= source_seconds) & (source_seconds <= high)
        source_trace, reference_positions = source_trace[inside], reference_positions[inside]
    alignment = fit_viewer_alignment(source_trace, reference_positions)
    results = []
    simulated_start = measured_start = worker_free = 0.

    def clock():
        return simulated_start + perf_counter() - measured_start

    with ExitStack() as resources:
        route = resources.enter_context(closing(ReferenceLKRoute.load(path, sha256=sha)))
        midpoints = None
        if variant == "midpoints":
            from motor_worker.browser_teach import validate_browser
            from scripts.pilot.browser_route_lab.reference_midpoints import ReferenceMidpoints

            directory, receipt_hash = midpoint_bank
            source = validate_browser(Path(drive["windowMaps"][window]["job"]) / "input")
            midpoints = ReferenceMidpoints.load(Path(directory), receipt_hash, source_capture_sha256=capture_sha,
                                                native_route_sha256=sha, source=source, native=route)
        tracker = resources.enter_context(closing(make_localizer(variant, drive, route, clock, midpoints=midpoints)))
        for row in rows:
            entry = dict(sequence=row["sequence"], wallSeconds=row["seconds"], recordedState=row["pose"]["state"],
                         recordedEligible=row["controlDecision"]["eligible"], recordedMethod=row["diagnostic"].get("method"))
            results.append(entry)
            if not row.get("frame"):
                entry.update(state="missing", reason="exact_receiver_frame_not_archived")
                continue
            timing = row["timing"]["activeObservation"]
            if timing["window"] != window:
                entry.update(state="skipped", reason="frame_processed_by_a_different_window")
                continue
            jpeg = frame_path(receipt_path, row).read_bytes()
            image = cv.imdecode(np.frombuffer(jpeg, np.uint8), cv.IMREAD_COLOR)
            width, height = row["pose"]["geometry"]
            if image is None or image.shape != (height, width, 3):
                raise ValueError(f"Unexpected receiver frame size at {row['sequence']}")
            rgb = cv.cvtColor(image, cv.COLOR_BGR2RGB).tobytes()
            rgb_sha = hashlib.sha256(rgb).hexdigest()
            if rgb_sha != row["pose"]["source_rgb_sha256"]:
                raise ValueError(f"Receiver RGB digest mismatch at {row['sequence']}")
            source_age = max(0., row["sourceAgeMs"] - timing["localizationMs"]) / 1000
            at = row["pose"]["received_at"]
            simulated_start = max(at + source_age, worker_free)
            measured_start = perf_counter()
            pose = tracker.observe(PolicyFrame(tracker.epoch, row["sequence"], at, width, height, rgb),
                                   episode_id=tracker.episode, goal_revision=tracker.goal, scene="active")
            service = perf_counter() - measured_start
            worker_free = simulated_start + service
            diagnostic = tracker.last_diagnostic
            entry.update(state=pose.state, reason=pose.reason, inliers=pose.inliers, method=diagnostic.get("method"),
                         serviceMs=service * 1000, simulatedAgeMs=(worker_free-at)*1000, rgbSha256=rgb_sha,
                         jpegSha256=hashlib.sha256(jpeg).hexdigest(),
                         evidence={key: diagnostic[key] for key in (
                             "candidateReferenceIndices", "flowRetainedByCandidate", "geometryRejectCounts",
                             "referenceRefreshRequired", "referenceRefreshBridgeAccepted", "seededRefreshAccepted",
                             "midpointSourceIndex", "midpointRetained", "midpointAccepted", "midpointMs",
                             "extraMeasurements", "extraVerified", "extraMs") if key in diagnostic})
            if pose.state == "localized":
                entry["score"] = score_position(row, pose.center, pose.rotation, alignment, np, tracker)

    localized = [row for row in results if row["state"] == "localized"]
    accurate = [row for row in localized if row.get("score") and row["score"]["xyError"] <= 5
                and row["score"]["yawErrorDeg"] <= 10 and row["simulatedAgeMs"] <= 250]
    post = [row for row in accurate if row["sequence"] >= sequence]
    return dict(variant=variant, bank=bank[0] if bank else "recorded", mapSha256=sha,
                midpointReceiptSha256=midpoint_bank[1] if midpoints is not None else None,
                referenceAssetSha256=route.cache_sha256, window=window, lossSequence=sequence,
                outsideWindow=clipped, alignment=alignment[2], alignmentWindow=alignment_window, observations=results,
                states=dict(Counter(row["state"] for row in results)),
                service=latency(row.get("serviceMs") for row in results),
                localizedAfterLoss=sum(row["sequence"] >= sequence for row in localized),
                independentlyScored=sum(row.get("score") is not None for row in localized),
                accurateFreshLocalized=len(accurate), accurateFreshAfterLoss=len(post),
                firstAccurateFreshAfterLoss=None if not post else post[0]["sequence"],
                opencv=cv.__version__, opencvThreads=cv.getNumThreads())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--receipt", required=True, type=Path)
    parser.add_argument("--sequence", type=int, action="append", help="Incident receiver sequence, repeatable")
    parser.add_argument("--before", type=float, default=5.)
    parser.add_argument("--after", type=float, default=5.)
    parser.add_argument("--variant", action="append", choices=(*VARIANTS, "midpoints"))
    parser.add_argument("--bank", action="append", nargs=3, metavar=("NAME", "ROUTE", "SHA256"))
    parser.add_argument("--midpoint-bank", nargs=2, metavar=("DIRECTORY", "RECEIPT_SHA256"),
                        help="add a comparison using a source-bound bank of intermediate frames")
    parser.add_argument("--alignment-window", nargs=2, type=float, metavar=("START", "END"),
                        help="fit the offline evaluation transform only on this original-video interval")
    parser.add_argument("--workers", type=int, choices=range(1, 5), default=2)
    parser.add_argument("--output", required=True, type=Path, help="New result directory")
    args = parser.parse_args()
    receipt = args.receipt.resolve(strict=True)
    raw = receipt.read_bytes()
    drive = json.loads(raw)
    original = summary(drive)
    if drive.get("referenceTemporal") is not True:
        parser.error("This replay matrix requires a temporal Reference LK drive receipt")
    sequences = args.sequence
    if not sequences and original["finalLossOfAuthority"]:
        sequences = [original["finalLossOfAuthority"]["sequence"]]
    if not sequences:
        parser.error("Specify an incident sequence for a drive without a final loss")
    variants = args.variant or (VARIANTS + ("midpoints",) if args.midpoint_bank else VARIANTS)
    if ("midpoints" in variants) != bool(args.midpoint_bank):
        parser.error("The midpoints variant requires exactly one --midpoint-bank")
    if args.alignment_window is not None:
        low, high = args.alignment_window
        if not all(math.isfinite(t) for t in (low, high)) or not 0 <= low < high:
            parser.error("Alignment window must have finite, increasing source times")
    names = ["recorded", *(bank[0] for bank in args.bank or [])]
    if (len(set(names)) != len(names) or len(set(sequences)) != len(sequences)
            or len(set(variants)) != len(variants)):
        parser.error("Bank names, sequences and variants must be unique")
    sha = hashlib.sha256(raw).hexdigest()
    tasks = [(str(receipt), sha, seq, args.before, args.after, variant, bank, args.midpoint_bank,
              args.alignment_window)
             for seq in sequences for bank in [None, *(args.bank or [])] for variant in variants]
    args.output.mkdir(parents=True, exist_ok=False)
    if args.workers == 1:
        results = [run_variant(*task) for task in tasks]
    else:
        with ProcessPoolExecutor(max_workers=args.workers) as pool:
            pending = [pool.submit(run_variant, *task) for task in tasks]
            results = [item.result() for item in pending]
    write_json(args.output / "matrix.json", dict(schema="sphere-browser-loss-replay-matrix-v1", receiptSha256=sha,
               reportOnly=True, workers=args.workers, beforeSeconds=args.before, afterSeconds=args.after,
               limits=["Archived frame coverage only", "Cold start per case",
                       "No follower motion-envelope veto, pace, input or closed-loop outcome",
                       "Parallel timing includes host contention", "Camera truth is joined only after solving"],
               results=results))
    print(json.dumps([{key: value for key, value in item.items() if key != "observations"} for item in results],
                     indent=2, ensure_ascii=False, allow_nan=False))


if __name__ == "__main__":
    main()
