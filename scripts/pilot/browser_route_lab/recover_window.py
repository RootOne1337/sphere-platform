"""Retry a laboratory route window from its verified correspondence cache."""

import argparse
import json
import shutil
from pathlib import Path

from motor_worker.browser_teach import validate_browser
from scripts.pilot.atomic_json import write_json
from scripts.pilot.browser_route_lab.pipeline import file_sha, prepare_navigation
from scripts.pilot.reconstruct_route import (
    finish_sparse,
    initialize_reconstruction_tools,
    model_assessment,
)
from scripts.pilot.route_learned_global_recovery import recover_global
from scripts.pilot.route_reconstruction_resources import findings, profile
from scripts.pilot.route_resource_monitor import TaskResourceMonitor


def read(path):
    return json.loads(path.read_bytes())


def recover(source, job):
    if any(path.is_symlink() or path.is_junction() for path in (source, job, *source.parents, *job.parents)):
        raise ValueError('Linked job paths are unsupported')
    source, job = source.resolve(strict=True), job.resolve()
    if source == job or job.is_relative_to(source) or source.is_relative_to(job):
        raise ValueError('Use a separate local job for this laboratory recovery')
    control = read(source / 'control.json')
    if (control.get('scope') != 'isolated-browser-reconstruction' or control.get('route_only') is not True
            or control.get('mask') != 'none' or control.get('physicalActions') != 0):
        raise ValueError('Expected an isolated browser reconstruction')
    capture = validate_browser(source / 'input')
    if not isinstance(capture.manifest['diagnosticSource'].get('captureSlice'), dict):
        raise ValueError('Expected a slice bound to the original browser recording')
    learned = source / 'prepared/learned-recovery'
    assessment = read(learned / 'result.json')
    index = read(learned / 'reconstruction-input.json')
    if (assessment['source_manifest_sha256'] != file_sha(source / 'input/manifest.json')
            or index['source_manifest_sha256'] != assessment['source_manifest_sha256']):
        raise ValueError('Verified observations do not bind to the original capture')
    job.mkdir(parents=True, exist_ok=False)
    with TaskResourceMonitor(job) as monitor:
        budget = profile(source, route_only=True)

        def check():
            sample = monitor.sample()
            refused = findings(sample, budget)
            if refused:
                write_json(job / 'resource-refusal.json', dict(snapshot=sample, findings=refused, profile=budget))
                raise RuntimeError('resource_guard_' + '_'.join(refused))

        check()
        (job / 'input').mkdir()
        for name, raw in capture.originals.items():
            (job / 'input' / name).write_bytes(raw)
        shutil.copyfile(source / 'input/video.h264', job / 'input/video.h264')
        validate_browser(job / 'input')
        write_json(job / 'control.json', control)
        prepared = job / 'prepared'
        prepared.mkdir()
        for name in ('features.json', 'database.db', 'reconstruction-input.json'):
            shutil.copyfile(learned / name, prepared / name)
        (prepared / 'images').mkdir()
        for row in index['images']:
            name = Path(row['image']).name
            shutil.copyfile(learned / 'images' / name, prepared / 'images' / name)

        selected = assessment['selected']
        start, end = (capture.frames[i]['relative_ticks_90k'] / 90000 for i in (0, -1))
        initialize_reconstruction_tools()
        model, receipt = recover_global(prepared, assessment['baseline'], selected, start, end,
                                        remaining_seconds=160, check=check, evaluate=model_assessment,
                                        assessment_check=check)
        if model is None or not receipt['accepted']:
            raise RuntimeError(receipt['reason'])
        geometry, quality = model_assessment(model, prepared, selected, start, end, check=check)
        if not quality['route_admissible']:
            raise RuntimeError('Recovery failed its final camera quality check')
        write_json(job / 'geometry.json', geometry)
        write_json(job / 'quality.json', dict(
            registered=quality['registered'], selected=selected, coverage=quality['coverage'],
            points=quality['points'], mean_reprojection_px=quality['reprojection_px'], components=1,
            conditioning=quality['conditioning'], intrinsics_condition=quality['intrinsics_condition'],
            selection=quality, laboratory_candidate='reverified_learned_global_cpu_after_resource_stop'))
        sparse = prepared / 'sparse/0'
        sparse.mkdir(parents=True)
        model.write(sparse)
        check()
        finish_sparse(job, prepared, geometry, quality, 'none', None, 5000, route_only=True)
    return prepare_navigation(job)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source', required=True, type=Path)
    parser.add_argument('--job', required=True, type=Path)
    args = parser.parse_args()
    print(recover(args.source.absolute(), args.job.absolute()), flush=True)


if __name__ == '__main__':
    main()
