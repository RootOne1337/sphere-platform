"""Bounded global SfM on a copy of already verified learned observations.

This candidate never extracts features or writes the incremental database. The
caller supplies the same geometry evaluator and baseline rank used by the
incremental path; native completion alone cannot authorize adoption.
"""
from __future__ import annotations

import json
import math
import site
import sqlite3
import sys
import time
from contextlib import closing
from pathlib import Path

from scripts.pilot.atomic_json import write_json
from scripts.pilot.learned_route_features import SOURCE, WEIGHTS
from scripts.pilot.route_geometry_selection import candidate_rank

MAX_SECONDS = 120
ASSESSMENT_RESERVE_SECONDS = 30
MIN_NATIVE_SECONDS = 30
MAX_DATABASE_BYTES = 384 * 1024**2
MAX_OUTLIER_TRACK_FRACTION = .005
METHOD = 'learned_verified_database_global_fallback_v1'


def _regular(path, root, maximum):
    path, root = Path(path), Path(root)
    if not path.resolve().is_relative_to(root.resolve()):
        raise ValueError('learned_global_source_path')
    for part in (path, *path.parents):
        if part.is_symlink() or part.is_junction():
            raise ValueError('learned_global_source_link')
        if part == root:
            break
    if not path.is_file() or not 0 < path.stat().st_size <= maximum:
        raise ValueError('learned_global_source_file')


def _database_signature(database, names, check):
    """Read only: check the verified observation namespace before copying it."""
    with closing(sqlite3.connect(database.resolve().as_uri() + '?mode=ro', uri=True)) as db:
        db.execute('PRAGMA query_only=ON')
        if db.execute('PRAGMA quick_check').fetchone() != ('ok',):
            raise ValueError('learned_global_database_integrity')
        images = db.execute('SELECT image_id,name FROM images ORDER BY image_id').fetchall()
        if len(images) != len(names) or {row[1] for row in images} != names:
            raise ValueError('learned_global_database_images')
        points = dict(db.execute('SELECT image_id,rows FROM keypoints'))
        descriptors = {identity: (rows, cols) for identity, rows, cols in
                       db.execute('SELECT image_id,rows,cols FROM descriptors')}
        if (set(points) != {row[0] for row in images} or set(descriptors) != set(points)
                or any(type(count) is not int or not 15 <= count <= 1024
                       or descriptors[identity] != (count, 128) for identity, count in points.items())):
            raise ValueError('learned_global_database_features')
        pairs, observations = db.execute(
            'SELECT COUNT(*),COALESCE(SUM(rows),0) FROM two_view_geometries WHERE config>0 AND rows>=15'
        ).fetchone()
        if not 1 <= pairs <= 1200 or not 15 <= observations <= 1_200_000:
            raise ValueError('learned_global_database_unverified')
        check()
    return dict(images=images, keypoints=sorted(points.items()),
                verified_pairs=pairs, verified_observations=observations)


def _audit_with_track_pruning(model, check):
    import numpy as np

    from scripts.pilot.route_native_track_policy import (
        NativeTrackMeasuredSupportError,
        audit_native_model,
        measurement_signature,
    )

    try:
        return audit_native_model(model, check=check), []
    except NativeTrackMeasuredSupportError as error:
        diagnostic = error.diagnostic
        limits = diagnostic['thresholds']
        measured = diagnostic['actual_reprojection_px']
        if (diagnostic['cameras_below_minimum'] or measured['mean'] > limits['mean_px']
                or measured['p95'] > limits['p95_px'] or measured['maximum'] <= limits['maximum_px']):
            raise
        rejected = set()
        for identity in model.reg_image_ids():
            check()
            image = model.images[identity]
            rows = [point for point in image.points2D if point.has_point3D()]
            ids = [point.point3D_id for point in rows]
            xyz = np.asarray([model.points3D[i].xyz for i in ids])
            pose = image.cam_from_world().matrix()
            camera = model.cameras[image.camera_id]
            projected = (xyz @ pose[:, :3].T + pose[:, 3]) @ camera.calibration_matrix().T
            pixels = projected[:, :2] / projected[:, 2:3]
            residuals = np.linalg.norm(pixels - np.asarray([point.xy for point in rows]), axis=1)
            rejected.update(int(i) for i, residual in zip(ids, residuals, strict=True)
                            if residual > limits['maximum_px'])
            if len(rejected) > len(model.points3D) * MAX_OUTLIER_TRACK_FRACTION:
                raise
        if not rejected:
            raise

    before = measurement_signature(model, check=check)
    for identity in sorted(rejected):
        model.delete_point3D(identity)
    retained = {identity: value for identity, value in before['xyz'].items() if identity not in rejected}
    if measurement_signature(model, check=check) != dict(before, xyz=retained):
        raise ValueError('measured_outlier_pruning_changed_geometry')
    model.update_point_3d_errors()
    return audit_native_model(model, check=check), sorted(rejected)


def _qualify_model(model, output, label, native, deadline, check):
    """Drop unsupported whole tracks, refine fixed K, then audit real pixels."""
    import pycolmap as p

    from scripts.pilot.route_native_track_policy import (
        filter_whole_tracks,
        measurement_signature,
    )

    before = filter_whole_tracks(model, check=check)
    policy_path = output / (label + '-track-policy.json')
    write_json(policy_path, dict(before_ba=before, after_ba=None, audit=None,
                                status='fixed_k_ba_pending'))
    if model.num_points3D() < 300:
        raise ValueError('native_track_points_insufficient')
    signature = measurement_signature(model, check=check)
    filtered, adjusted = output / (label + '-filtered'), output / (label + '-ba')
    filtered.mkdir()
    model.write(filtered)
    remaining = deadline - time.monotonic()
    if remaining < 30:
        raise RuntimeError('learned_global_insufficient_ba_budget')
    site_paths = list(dict.fromkeys([str(native.ROOT), *site.getsitepackages(),
                    *(value for value in sys.path if value and Path(value).name == 'site-packages')]))
    bootstrap = ('import sys;sys.path[:0]=' + repr(site_paths)
                 + ';from scripts.pilot.route_native_track_policy import bundle_adjust;'
                 + 'bundle_adjust(sys.argv[1],sys.argv[2])')
    receipt = native.run_native([Path(getattr(sys, '_base_executable', sys.executable)),
                                '-c', bootstrap, filtered, adjusted],
                               output, label + '-fixed-k-ba', min(60, remaining), check)
    check()
    for name in ('cameras', 'images', 'points3D', 'frames', 'rigs'):
        _regular(adjusted / (name + '.bin'), output, MAX_DATABASE_BYTES)
    model = p.Reconstruction(adjusted)
    after_signature = measurement_signature(model, check=check)
    if after_signature['cameras'] != signature['cameras']:
        raise ValueError('native_track_ba_changed_intrinsics')
    def pixels(value):
        return {identity: (row[0], row[1], row[3])
                for identity, row in value['images'].items()}
    if pixels(after_signature) != pixels(signature):
        raise ValueError('native_track_ba_changed_pixels')
    after = filter_whole_tracks(model, check=check)
    write_json(policy_path, dict(before_ba=before, after_ba=after, audit=None,
                                status='strict_audit_pending'))
    model.update_point_3d_errors()
    audit, removed_outliers = _audit_with_track_pruning(model, check)
    write_json(policy_path, dict(before_ba=before, after_ba=after, audit=audit,
                                removed_reprojection_outlier_tracks=removed_outliers,
                                status='strict_audit_complete'))
    return model, dict(before_ba_removed=before['removed_count'],
                       after_ba_removed=after['removed_count'], audit=audit, native_ba=receipt,
                       reprojection_outlier_tracks_removed=len(removed_outliers))


def recover_global(folder, baseline_report, selected, source_start, source_end, *,
                   remaining_seconds, check, evaluate, assessment_check=None):
    """Return an improved admissible model or None, with a durable receipt.

    Resource and cancellation failures propagate to the parent watchdog. Other
    failures retain the caller's baseline. Thirty seconds are left outside this
    bounded candidate for final assessment and persistence.
    """
    from scripts.pilot import route_fused_recovery as native

    folder = Path(folder).absolute()
    if (folder.is_symlink() or folder.is_junction() or not folder.is_dir()
            or type(selected) is not int or not 10 <= selected <= 240):
        raise ValueError('learned_global_scope')
    output = folder / 'global-fallback'
    if output.exists() or output.is_symlink():
        raise RuntimeError('learned_global_existing_intent')
    output.mkdir()
    began = time.monotonic()
    report = dict(schema='sphere-learned-global-recovery-v1', method=METHOD,
                  attempted=False, accepted=False, models=[], chosen_model=None,
                  features_reused=True, source_modified=False, physical_actions=0,
                  execution_qualified=False, poses_interpolated=False)
    chosen = None
    protected = {}
    propagate = None
    budget = 0.

    def bounded():
        check()
        if budget and time.monotonic() - began > budget:
            raise RuntimeError('learned_global_timeout')

    try:
        bounded()
        if (type(remaining_seconds) not in (int, float) or not math.isfinite(remaining_seconds)
                or remaining_seconds < MIN_NATIVE_SECONDS + ASSESSMENT_RESERVE_SECONDS):
            report['reason'] = 'learned_global_insufficient_remaining_budget'
            return None, report
        budget = min(MAX_SECONDS, remaining_seconds - ASSESSMENT_RESERVE_SECONDS)
        if budget < MIN_NATIVE_SECONDS + 30:
            report['reason'] = 'learned_global_insufficient_remaining_budget'
            return None, report
        report['maximum_seconds'] = budget
        report['assessment_reserve_seconds'] = ASSESSMENT_RESERVE_SECONDS
        features, database, index = (folder / name for name in
                                    ('features.json', 'database.db', 'reconstruction-input.json'))
        if not features.is_file() or not database.is_file():
            report['reason'] = 'learned_global_verified_database_unavailable'
            return None, report
        for path, maximum in ((features, 65536), (database, MAX_DATABASE_BYTES), (index, 1024**2)):
            _regular(path, folder, maximum)
        declaration = json.loads(features.read_bytes())
        if (declaration.get('method') != 'opencv-rootsift-lightglue'
                or declaration.get('geometric_verification_complete') is not True
                or declaration.get('lightglue_source') != SOURCE
                or declaration.get('weights_sha256') != WEIGHTS
                or declaration.get('views') != selected or declaration.get('max_features') != 1024):
            raise ValueError('learned_global_verified_database_required')
        rows = json.loads(index.read_bytes()).get('images')
        if not isinstance(rows, list) or len(rows) != selected:
            raise ValueError('learned_global_source_images')
        names = {Path(row['image']).name for row in rows}
        if len(names) != selected:
            raise ValueError('learned_global_source_images')
        if not native.COLMAP.is_file():
            report['reason'] = 'learned_global_native_unavailable'
            return None, report
        if (native.COLMAP.is_symlink() or native.COLMAP.is_junction()
                or native._hash(native.COLMAP, bounded) != native.COLMAP_SHA256):
            raise ValueError('learned_global_native_identity_mismatch')
        report['native_binary_sha256'] = native.COLMAP_SHA256
        files = [features, database, index]
        if database.with_name(database.name + '-wal').is_file():
            files.append(database.with_name(database.name + '-wal'))
        for row in rows:
            path = folder / 'images' / Path(row['image']).name
            _regular(path, folder, 8 * 1024**2)
            if native._hash(path, bounded) != row.get('png_sha256'):
                raise ValueError('learned_global_source_image_changed')
            files.append(path)
        protected = {path: native._hash(path, bounded) for path in files}
        report['source_sha256'] = {path.relative_to(folder).as_posix(): value
                                   for path, value in protected.items()}
        signature = _database_signature(database, names, bounded)
        native._database_backup(database, output / 'database.db', check=bounded)
        if _database_signature(output / 'database.db', names, bounded) != signature:
            raise ValueError('learned_global_database_copy_mismatch')
        report['database'] = dict(signature, copied_sha256=native._hash(output / 'database.db', bounded))
        models = output / 'models'
        models.mkdir()
        write_json(output / 'intent.json', dict(schema='sphere-learned-global-intent-v1',
                   method=METHOD, maximum_seconds=budget, selected=selected,
                   existing_features_only=True, cpu_threads=2, child_memory_bytes=1536*1024**2))
        report['attempted'] = True
        native_budget = min(90, budget-(time.monotonic()-began)-30)
        if native_budget < MIN_NATIVE_SECONDS:
            report['reason'] = 'learned_global_insufficient_mapping_budget'
            return None, report
        report['native'] = native.run_native([
            native.COLMAP, 'global_mapper', '--database_path', output / 'database.db',
            '--image_path', folder / 'images', '--output_path', models,
            '--default_random_seed', '17', '--log_target', 'stdout',
            '--GlobalMapper.num_threads', '2', '--GlobalMapper.random_seed', '17',
            '--GlobalMapper.gp_use_gpu', '0', '--GlobalMapper.ba_ceres_use_gpu', '0',
            '--GlobalMapper.ba_refine_focal_length', '1', '--GlobalMapper.refine_sensor_from_rig', '0',
            '--GlobalMapper.track_intra_image_consistency_threshold', '1.0',
            '--GlobalMapper.tri_complete_max_reproj_error', '1.0',
            '--GlobalMapper.tri_merge_max_reproj_error', '1.0'],
            output, 'global-map', native_budget, bounded)
        bounded()
        import pycolmap as p
        candidates = []
        model_paths = sorted(path for path in models.iterdir() if path.is_dir())
        if len(model_paths) > 4:
            raise ValueError('learned_global_model_quota')
        for path in model_paths:
            bounded()
            for name in ('cameras', 'images', 'points3D', 'frames', 'rigs'):
                _regular(path / (name + '.bin'), output, MAX_DATABASE_BYTES)
            identity = 'global/' + path.name
            try:
                model = p.Reconstruction(path)
                model, track_policy = _qualify_model(model, output, 'model-' + path.name,
                                                    native, began+budget, bounded)
                geometry, candidate = evaluate(model, folder, selected, source_start, source_end,
                                               check=assessment_check or bounded)
            except Exception as error:
                # A bad component must not erase an independently qualified
                # one. Shared cancellation, quotas and the deadline are still
                # task-wide; file/scope checks above also remain task-wide.
                bounded()
                reason = str(error)
                if (reason in {'cancelled', 'fused_child_memory_quota',
                               'learned_global_timeout', 'learned_global_insufficient_ba_budget'}
                        or reason.startswith('resource_guard')):
                    raise
                rejected = dict(model=identity, method=METHOD, route_admissible=False,
                                error_type=type(error).__name__)
                if reason.replace('_', '').isalnum() and len(reason) <= 80:
                    rejected['error_code'] = reason
                if hasattr(error, 'diagnostic'):
                    rejected['native_track_failure_diagnostic'] = error.diagnostic
                report['models'].append(rejected)
                continue
            report['models'].append(dict(model=identity, method=METHOD,
                                          track_policy=track_policy, **candidate))
            if geometry is not None:
                write_json(output / ('geometry-' + path.name + '.json'), geometry)
            if (candidate['route_admissible'] and
                    (baseline_report is None or candidate_rank(candidate) > candidate_rank(baseline_report))):
                candidates.append((model, identity, candidate))
        bounded()
        if candidates:
            chosen, identity, _ = max(candidates, key=lambda item: candidate_rank(item[2]))
            target = output / 'model'
            target.mkdir()
            chosen.write(target)
            report['model_sha256'] = {path.name: native._hash(path, bounded)
                                      for path in sorted(target.glob('*.bin'))}
            report.update(accepted=True, chosen_model=identity, reason='complete_observed_route_improved')
        else:
            report['reason'] = 'no_admissible_route_improvement'
    except Exception as error:
        reason = str(error)
        report.update(accepted=False, chosen_model=None, reason='learned_global_inconclusive',
                      error_type=type(error).__name__)
        if reason.replace('_', '').isalnum() and len(reason) <= 80:
            report['error_code'] = reason
        if hasattr(error, 'diagnostic'):
            report['native_track_failure_diagnostic'] = error.diagnostic
        chosen = None
        if reason == 'fused_child_memory_quota':
            reason = 'resource_guard_learned_global_child_memory'
            error = RuntimeError(reason)
        if reason == 'cancelled' or reason.startswith('resource_guard'):
            report['reason'] = reason
            propagate = error
    finally:
        try:
            if any(not path.is_file() or native._hash(path) != value for path, value in protected.items()):
                chosen = None
                report.update(accepted=False, chosen_model=None, source_modified=True,
                              reason='learned_global_source_changed')
        finally:
            report['seconds'] = time.monotonic() - began
            write_json(output / 'result.json', report)
        if propagate is not None:
            raise propagate
    return chosen, report
