"""Audit finalized condition-matrix receipts without launching a browser."""

import argparse
import hashlib
import json
from collections import Counter, defaultdict
from pathlib import Path
from statistics import median

from scripts.pilot.atomic_json import write_json
from scripts.pilot.browser_route_lab.faggio_condition_matrix_report import TERMINAL_OUTCOMES
from scripts.pilot.browser_route_lab.faggio_report_style import COLORS, apply, heading

EARLY_SECONDS = 18
FRESHNESS_LIMIT_MS = 250
TIME_BANDS = ((0, 6), (6, 15), (15, EARLY_SECONDS))


def read_cohort(cohort):
    path = Path(cohort['report'])
    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != cohort['reportSha256']:
        raise ValueError(f'Cohort report hash mismatch: {path}')
    return {row['scenario']['id']: row for row in json.loads(data)['runs']}


def read_receipt(entry, cohort, capture_sha256):
    path = Path(entry['receipt'])
    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != entry['receiptSha256']:
        raise ValueError(f'Receipt hash mismatch: {path}')
    run = json.loads(data)
    scene = run['conditions']
    if (run['completeEvidence'] is not True or run['sourceUnchanged'] is not True
            or run['runtimeUnchanged'] is not True or run['coordinatesUsedForControl'] is not False
            or run['referenceCaptureSha256'] != capture_sha256
            or scene['originalSha256'] != cohort['originalSha256']
            or scene['patchedSha256'] != cohort['patchedSha256']
            or any(scene[key] != entry['conditions'][key] for key in ('actualStart', 'actualFinish'))
            or run['phase'] != entry['phase'] or not run['observations']):
        raise ValueError(f'Receipt provenance mismatch: {path}')
    return run


def inspect(run):
    observations = run['observations']
    last_pose = next((row for row in reversed(observations) if row['pose']['state'] == 'localized'), None)
    last_eligible = next((i for i in range(len(observations) - 1, -1, -1)
                          if observations[i]['controlDecision']['eligible']), -1)
    tail = observations[last_eligible + 1:]
    first = tail[0] if tail else None
    searches = [(row, row.get('diagnostic') or {}) for row in tail if row['pose']['state'] == 'unknown']
    descriptor = [(row, diagnostic) for row, diagnostic in searches if diagnostic.get('method') == 'descriptor_pnp']
    fresh = [diagnostic for row, diagnostic in descriptor if 0 <= row['sourceAgeMs'] < FRESHNESS_LIMIT_MS]
    features = [item['queryFeatures'] for item in fresh if isinstance(item.get('queryFeatures'), int)]
    return dict(
        lastPoseSeconds=last_pose['referenceSeconds'] if last_pose else None,
        lastPoseXY=last_pose['at'] if last_pose else None,
        blockAfterLastEligible=first['controlDecision']['blockedBy'] if first else None,
        planAfterLastEligible=first['plan']['reason'] if first else None,
        frameAgeAfterLastEligibleMs=first['sourceAgeMs'] if first else None,
        methodAfterLastEligible=(first.get('diagnostic') or {}).get('method') if first else None,
        unknownDescriptorFrames=len(descriptor),
        freshUnknownDescriptorFrames=len(fresh),
        freshUnknownDescriptorFramesWithoutVerifiedPose=sum(item.get('verifiedCandidateCount') == 0 for item in fresh),
        medianFreshQueryFeatures=median(features) if features else None,
    )


def summarize(matrix_path):
    raw_matrix = matrix_path.read_bytes()
    matrix = json.loads(raw_matrix)
    if matrix['schema'] != 'sphere-faggio-reconciled-renderer-matrix-v1':
        raise ValueError('Expected the reconciled matrix with renderer cohorts')
    cohort_rows = {build: read_cohort(cohort) for build, cohort in matrix['cohorts'].items()}
    attempts, condition_rows = [], []
    by_time, by_weather = defaultdict(Counter), defaultdict(Counter)
    seen_receipts, seen_scenarios = set(), set()
    for row in matrix['rows']:
        scenario = row['scenario']
        if scenario['id'] in seen_scenarios:
            raise ValueError(f'Duplicate condition: {scenario["id"]}')
        seen_scenarios.add(scenario['id'])
        outcomes = {}
        for build, entry in row['results'].items():
            if entry.get('verified') is not True:
                continue
            if entry['status'] not in TERMINAL_OUTCOMES or entry['receiptSha256'] in seen_receipts:
                raise ValueError(f'Expected a unique terminal receipt: {scenario["id"]} / {build}')
            original = cohort_rows[build].get(scenario['id'], {})
            if original.get('scenario') != scenario or any(
                original.get(key) != entry.get(key)
                for key in ('status', 'phase', 'receiptSha256', 'lastLocalized', 'checks')
            ):
                raise ValueError(f'Cohort result mismatch: {scenario["id"]} / {build}')
            seen_receipts.add(entry['receiptSha256'])
            run = read_receipt(entry, matrix['cohorts'][build], matrix['teacher']['captureSha256'])
            evidence = inspect(run)
            if evidence['lastPoseSeconds'] != (entry.get('lastLocalized') or {}).get('referenceSeconds'):
                raise ValueError(f'Last localized position mismatch: {scenario["id"]} / {build}')
            outcomes[build] = entry['status']
            attempts.append(dict(scenario=scenario['id'], time=scenario['timeLabel'], weather=scenario['weatherLabel'],
                                 build=build, status=entry['status'], receipt=entry['receipt'],
                                 receiptSha256=entry['receiptSha256'], **evidence))
        finished = 'finished' in outcomes.values()
        condition_rows.append(dict(scenario=scenario, outcomes=outcomes, everFinished=finished))
        for group, label in ((by_time, scenario['timeLabel']), (by_weather, scenario['weatherLabel'])):
            group[label].update(planned=1, verified=bool(outcomes), everFinished=finished)
    if (len(condition_rows) != matrix['planned']
            or sum(bool(row['outcomes']) for row in condition_rows) != matrix['verifiedAtLeastOnce']
            or any(sum(row['build'] == build for row in attempts) != cohort['verified']
                   for build, cohort in matrix['cohorts'].items())):
        raise ValueError('Condition coverage does not match the reconciled matrix')
    stopped = [row for row in attempts if row['status'] != 'finished']
    early = [row for row in stopped if row['lastPoseSeconds'] is not None
             and 0 <= row['lastPoseSeconds'] < EARLY_SECONDS]
    return dict(
        schema='sphere-faggio-failure-correlations-v1', route=matrix['route'], matrix=str(matrix_path),
        matrixSha256=hashlib.sha256(raw_matrix).hexdigest(),
        referenceDurationSeconds=matrix['teacher']['durationSeconds'],
        verifiedConditions=matrix['verifiedAtLeastOnce'], plannedConditions=matrix['planned'],
        outcomes=Counter(row['status'] for row in attempts),
        byTime=dict(sorted(by_time.items())), byWeather=dict(by_weather),
        cohortOutcomes={build: Counter(row['status'] for row in attempts if row['build'] == build)
                        for build in matrix['cohorts']},
        early=dict(
            beforeReferenceSeconds=EARLY_SECONDS, count=len(early),
            bands=[dict(start=low, end=high, count=sum(low <= row['lastPoseSeconds'] < high for row in early))
                   for low, high in TIME_BANDS],
            blockAfterLastEligible=Counter(row['blockAfterLastEligible'] or 'none' for row in early),
            planBlockReasons=Counter(
                row['planAfterLastEligible'] for row in early if row['blockAfterLastEligible'] == 'plan'),
            freshnessLimitMs=FRESHNESS_LIMIT_MS,
            freshUnknownDescriptorFrames=sum(row['freshUnknownDescriptorFrames'] for row in early),
            freshUnknownDescriptorFramesWithoutVerifiedPose=sum(
                row['freshUnknownDescriptorFramesWithoutVerifiedPose'] for row in early),
        ),
        conditions=condition_rows, attempts=attempts,
    )


def plot(report, path):
    import matplotlib

    matplotlib.use('Agg')
    import matplotlib.pyplot as plt

    apply(plt)
    fig = plt.figure(figsize=(14, 9), facecolor=COLORS['background'])
    verified, planned = report['verifiedConditions'], report['plannedConditions']
    total = len(report['attempts'])
    finishes = sum(row['everFinished'] for row in report['conditions'])
    heading(fig, 'ПО УСЛОВИЯМ', 'Где прерывается заезд',
            f'{verified}/{planned} условий · {total} заездов · {finishes} условий с подтверждённым финишем',
            location=report['route'].upper())
    hours = fig.add_axes((.08, .58, .42, .225), facecolor=COLORS['panel'])
    weather = fig.add_axes((.65, .58, .29, .225), facecolor=COLORS['panel'])
    stops = fig.add_axes((.08, .27, .86, .22), facecolor=COLORS['panel'])
    hours.set_title('Условия с финишем по времени суток', loc='left', pad=10, fontsize=13)
    labels = list(report['byTime'])
    values = [report['byTime'][label]['everFinished'] for label in labels]
    bars = hours.bar(labels, values, color=COLORS['actual'], width=.62)
    hours.bar_label(bars, color=COLORS['ink'], padding=3)
    hours.set(ylim=(0, max(group['planned'] for group in report['byTime'].values()) + .7))
    hours.grid(axis='y', alpha=.5)
    weather.set_title('Условия с финишем по погоде', loc='left', pad=10, fontsize=13)
    weather_items = sorted(report['byWeather'].items(), key=lambda pair: pair[1]['everFinished'])
    bars = weather.barh([label for label, _ in weather_items],
                        [group['everFinished'] for _, group in weather_items], color=COLORS['teacher'], height=.62)
    weather.bar_label(bars, color=COLORS['ink'], padding=4, fontsize=9)
    weather.set(xlim=(0, max(group['planned'] for _, group in weather_items) + .5))
    weather.grid(axis='x', alpha=.5)
    failure_times = [row['lastPoseSeconds'] for row in report['attempts']
                     if row['status'] != 'finished' and row['lastPoseSeconds'] is not None]
    stops.set_title('Где зафиксирована последняя поза перед остановкой', loc='left', pad=10, fontsize=13)
    stops.axvspan(0, EARLY_SECONDS, alpha=.15, color=COLORS['stop'], ec=None)
    stops.hist(failure_times, bins=range(0, max(126, int(max(failure_times, default=0)) + 5), 3),
               color=COLORS['stop'], rwidth=.85)
    stops.set(xlim=(0, report['referenceDurationSeconds']), xlabel='Время в исходной записи, с',
              ylabel='Заезды')
    stops.grid(axis='y', alpha=.5)
    for axis in (hours, weather, stops):
        axis.set_axisbelow(True)
        axis.tick_params(length=0, labelsize=9)
    early = report['early']
    fig.text(.08, .162, f'В {early["count"]} прерванных заездах последняя поза была до {EARLY_SECONDS} с записи',
             fontsize=14, weight='bold', color=COLORS['stop'])
    fig.text(.08, .126, 'Первые три диапазона · ' + '   /   '.join(
        f'{band["start"]}–{band["end"]} с: {band["count"]}' for band in early['bands']),
        fontsize=11)
    fig.text(.08, .076, 'Повторные заезды на других сборках показаны отдельно в распределении остановок.',
             fontsize=10, color=COLORS['muted'])
    fig.text(.08, .051, 'Время на графике оценивает локализатор по опорной записи.',
             fontsize=10, color=COLORS['muted'])
    temporary = path.with_suffix('.tmp.png')
    fig.savefig(temporary, dpi=140)
    plt.close(fig)
    temporary.replace(path)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--matrix', required=True, type=Path)
    parser.add_argument('--output', required=True, type=Path)
    args = parser.parse_args()
    report = summarize(args.matrix)
    write_json(args.output, report)
    plot(report, args.output.with_suffix('.png'))


if __name__ == '__main__':
    main()
