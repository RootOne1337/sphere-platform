"""Compare visual route replays across verified time-of-day and weather conditions."""

import argparse
import hashlib
import json
import math
import re
from collections import Counter, defaultdict
from pathlib import Path

from scripts.pilot.atomic_json import write_json
from scripts.pilot.browser_route_lab.faggio_report_style import COLORS, apply
from scripts.pilot.browser_route_lab.score_faggio_repeats import TeacherPath, number, run_summary

SCENARIO_ID = re.compile(r't(\d{2})(\d{2})-w(\d{2})(?:-[a-z0-9-]+)?')
TERMINAL_OUTCOMES = {'finished', 'lost', 'no_pose', 'heading', 'stopped', 'damage'}
OUTCOMES = {
    'finished': ('Финиш', '#167052'),
    'lost': ('Потеря позы', '#99431d'),
    'no_pose': ('Без позы', '#85344c'),
    'heading': ('Угол поворота', '#92601c'),
    'stopped': ('Остановка', '#785626'),
    'damage': ('Повреждение', '#9a3333'),
    'invalid': ('Условия не подтверждены', '#484461'),
    'execution_error': ('Ошибка запуска', '#484461'),
    'running': ('В процессе', '#264560'),
    'pending': ('Ожидает запуска', '#172638'),
    'deferred': ('Отложен', '#2e3545'),
}


def _scenario(raw):
    name, hour, weather = raw['id'], raw['hour'], raw['weatherId']
    headlights = raw.get('headlights', False)
    if (not isinstance(name, str) or not SCENARIO_ID.fullmatch(name)
            or not number(hour) or not 0 <= hour < 24 or type(weather) is not int
            or not 0 <= weather <= 99 or type(headlights) is not bool):
        raise ValueError(f'Invalid condition matrix scenario: {raw}')
    minute = math.floor(hour * 60)
    code_hour, code_minute, code_weather = map(int, SCENARIO_ID.fullmatch(name).groups())
    if (code_hour, code_minute, code_weather) != (minute // 60, minute % 60, weather):
        raise ValueError(f'Scenario ID does not match hour and weather: {name}')
    return dict(raw, headlights=headlights, minute=minute)


def _scenarios(runs, plan):
    if plan is not None:
        scenarios = [_scenario(item) for item in json.loads(plan.read_bytes())['scenarios']]
    else:
        scenarios = []
        for path in sorted(runs.iterdir()):
            if path.is_dir() and (match := SCENARIO_ID.fullmatch(path.name)):
                hour, minute, weather = map(int, match.groups())
                scenarios.append(_scenario(dict(id=path.name, hour=(hour * 60 + minute) / 60, weatherId=weather)))
    if not scenarios or len({case['id'] for case in scenarios}) != len(scenarios):
        raise ValueError('Expected a nonempty condition matrix with distinct scenario IDs')
    return scenarios


def _same_scene(actual, scenario):
    if not isinstance(actual, dict) or not isinstance(actual.get('weather'), dict):
        return False
    weather = actual['weather']
    return (actual.get('minute') == scenario['minute'] and actual.get('headlights') is scenario['headlights']
            and weather.get('set') == weather.get('to') == scenario['weatherId'] and weather.get('shift') == 1)


def _verified_source(proof):
    return (all(proof[key] is True for key in ('teacherCaptureMatches', 'referenceUnchanged', 'sourceUnchanged',
                                               'runtimeUnchanged', 'windowsUnchanged', 'videoOnly'))
            and proof['coordinatesUsedForControl'] is False and bool(proof['runtimeHashes'])
            and bool(proof['windowSourceHashes']) and all(proof['windowSourceHashes']))


def _fingerprint(proof):
    scene = proof['conditions']
    return dict(orderedMaps=proof['windowSourceHashes'], fixedSettings=proof['fixedSettings'],
                controlPolicies=proof['controlPolicies'], renderer=scene['originalSha256'])


def _outcome(result, diagnostics):
    if result['health']['dropped'] or result['phase'] == 'damage_or_vehicle_lost':
        return 'damage'
    if result['terminalSuccess']:
        return 'finished'
    if not result['poseStates'].get('localized'):
        return 'no_pose'
    if result['phase'] == 'vehicle_relocalization_timeout':
        reasons = diagnostics['controlReasonsLast15Seconds']
        if 2 * reasons.get('vehicle_heading_outside_pursuit_cone', 0) > sum(reasons.values()):
            return 'heading'
        return 'lost'
    return 'stopped'


def _read_case(case, directory, teacher, launch):
    record = dict(scenario=case, status='pending')
    path = directory / 'progress.json'
    if launch:
        record['launch'] = launch
        match launch.get('status'):
            case 'execution_error' | 'deferred' | 'running':
                record['status'] = launch['status']
    if not path.is_file():
        if launch and launch.get('status') in ('finished', 'route_stopped'):
            record.update(status='execution_error', failure='Launcher completed without a run receipt')
        return record
    raw = path.read_bytes()
    record.update(receipt=str(path), receiptSha256=hashlib.sha256(raw).hexdigest())
    try:
        run = json.loads(raw)
    except (json.JSONDecodeError, UnicodeDecodeError) as error:
        record.update(status='invalid', failure=str(error))
        return record
    record.update(phase=run.get('phase'), failure=run.get('failure'))
    if run.get('completeEvidence') is not True or record['phase'] in ('setup', 'running'):
        if record['status'] == 'pending':
            record['status'] = 'running'
        return record
    if record['phase'] == 'error' or record['failure']:
        record['status'] = 'execution_error'
        return record
    summary = run_summary(run, teacher)
    proof = summary['provenance']
    scene = proof['conditions']
    desired = {key: case[key] for key in ('hour', 'weatherId', 'headlights')}
    record.update(summary=summary, checks=dict(
        source=_verified_source(proof),
        requested=scene['requested'] == desired,
        stableStart=_same_scene(scene['actualStart'], case),
        stableFinish=_same_scene(scene['actualEnd'], case),
        renderer=bool(scene['originalSha256']) and bool(scene['patchedSha256'])
        and scene['cameraGeometryModified'] is False and scene['physicsModified'] is False,
    ))
    last_pose = next((row for row in reversed(run['observations']) if row['pose']['state'] == 'localized'), None)
    if last_pose:
        record['lastLocalized'] = {key: last_pose.get(key) for key in (
            'seconds', 'referenceSeconds', 'referenceProgressFraction', 'at', 'window')}
    record['terminalDiagnostics'] = _terminal_diagnostics(run['observations'])
    record['status'] = _outcome(summary, record['terminalDiagnostics']) if all(record['checks'].values()) else 'invalid'
    return record


def _terminal_diagnostics(observations):
    last_valid = next((i for i in range(len(observations) - 1, -1, -1)
                       if observations[i]['pose']['state'] == 'localized'), -1)
    methods, rejected = Counter(), Counter()
    candidates = []
    terminal_seconds = observations[-1]['seconds'] if observations else 0
    reasons = Counter(row['plan']['reason'] for row in observations
                      if row['seconds'] >= terminal_seconds - 15 and (row.get('plan') or {}).get('reason'))
    for row in observations[last_valid + 1:]:
        diagnostic = row.get('diagnostic') or {}
        if method := diagnostic.get('method'):
            methods[method] += 1
        rejected.update(diagnostic.get('geometryRejectCounts') or {})
        inliers = diagnostic.get('descriptorBestRansacInliers')
        if number(inliers):
            candidates.append(inliers)
    return dict(observationsAfterLastPose=len(observations) - last_valid - 1, methods=dict(methods),
                geometryRejections=dict(rejected), bestRansacInliers=max(candidates, default=None),
                controlReasonsLast15Seconds=dict(reasons))


def score(teacher_directory, runs, *, plan=None, baseline=None, route='Commerce → Downtown'):
    teacher = TeacherPath(teacher_directory)
    runs = runs.resolve()
    state_path = runs / '_launcher' / 'state.json'
    state = json.loads(state_path.read_bytes()) if state_path.is_file() else {}
    launches = state.get('scenarios', {})
    items = [_read_case(case, runs / case['id'], teacher, launches.get(case['id']))
             for case in _scenarios(runs, plan)]
    if baseline is not None:
        path = baseline / 'progress.json' if baseline.is_dir() else baseline
        anchor = run_summary(json.loads(path.read_bytes()), teacher)['provenance']
        if not _verified_source(anchor):
            raise ValueError('Baseline is not a verified replay of the reference capture')
    else:
        anchor = next((item['summary']['provenance'] for item in items if item['status'] in TERMINAL_OUTCOMES), None)
    expected = _fingerprint(anchor) if anchor is not None else None
    runtime = None
    for item in items:
        if item['status'] not in TERMINAL_OUTCOMES:
            continue
        proof = item['summary']['provenance']
        item['mismatches'] = [key for key, value in _fingerprint(proof).items() if expected[key] != value]
        if not item['mismatches']:
            if runtime is None:
                runtime = proof['runtimeHashes']
            elif runtime != proof['runtimeHashes']:
                item['mismatches'].append('runtimeHashes')
        if item['mismatches']:
            item['status'] = 'invalid'

    counts = Counter(item['status'] for item in items)
    verified = sum(counts[outcome] for outcome in TERMINAL_OUTCOMES)
    return dict(schema='sphere-browser-faggio-condition-matrix-v1', route=route,
                parallelism=state.get('parallelism'),
                teacher=dict(capture=str(teacher.directory / 'capture.json'), captureSha256=teacher.sha256,
                             videoSha256=teacher.video_sha256, durationSeconds=teacher.duration),
                baseline=str(baseline) if baseline else None,
                totals=dict(planned=len(items), verified=verified, finished=counts['finished'],
                            statuses=dict(counts)), runs=items)


def _cell_label(items):
    counts = Counter(item['status'] for item in items)
    verified = sum(counts[outcome] for outcome in TERMINAL_OUTCOMES)
    if len(items) > 1:
        return f'{counts["finished"]}/{verified}\nфинишей', items[0]['status'] if len(counts) == 1 else 'invalid'
    item, = items
    outcome = item['status']
    title = 'Условия' if outcome == 'invalid' else OUTCOMES[outcome][0]
    if summary := item.get('summary'):
        if outcome == 'finished' and summary['durationSeconds'] is not None:
            title += f'\n{summary["durationSeconds"]:.1f} с'
        elif outcome in TERMINAL_OUTCOMES and summary['reference']['maxFraction'] is not None:
            title += f'\n{100 * summary["reference"]["maxFraction"]:.0f}%'
    return title, outcome


def plot(report, output):
    import matplotlib

    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    from matplotlib.patches import Patch, Rectangle

    apply(plt)
    cells = defaultdict(list)
    weather_labels, hours = {}, set()
    for item in report['runs']:
        case = item['scenario']
        minute, weather = case['minute'], case['weatherId']
        hours.add(minute)
        weather_labels[weather] = case.get('weatherLabel') or f'ID {weather:02d}'
        cells[minute, weather].append(item)
    hours, weathers = sorted(hours), sorted(weather_labels)
    totals = report['totals']
    width, height = max(10, 3 + 1.65 * len(hours)), max(5.6, 3.35 + .66 * len(weathers))
    fig = plt.figure(figsize=(width, height), facecolor=COLORS['background'])
    fig.text(.05, 1 - .36 / height, f'SPHERE LAB  /  GTA SAN ANDREAS  /  {report["route"].upper()}',
             fontsize=11, weight='bold', color=COLORS['teacher'])
    fig.text(.05, 1 - .86 / height, 'Маршрут при разной погоде и освещении', fontsize=22, weight='bold')
    fig.text(.05, 1 - 1.20 / height, f'Финиши {totals["finished"]}  ·  Проверено {totals["verified"]}  '
             f'·  План {totals["planned"]}', color=COLORS['muted'], fontsize=12)
    left, bottom, top = 2.5 / width, 1.45 / height, 1 - 1.90 / height
    ax = fig.add_axes((left, bottom, .965 - left, top - bottom), facecolor=COLORS['background'])
    for row, weather in enumerate(weathers):
        for col, minute in enumerate(hours):
            if (minute, weather) not in cells:
                title, color = '—', COLORS['panel']
            else:
                title, outcome = _cell_label(cells[minute, weather])
                color = OUTCOMES[outcome][1]
            ax.add_patch(Rectangle((col + .025, row + .05), .95, .9, color=color))
            ax.text(col + .5, row + .5, title, ha='center', va='center', fontsize=9, color=COLORS['ink'])
    ax.set(xlim=(0, len(hours)), ylim=(len(weathers), 0))
    ax.set_xticks([col + .5 for col in range(len(hours))], [f'{minute // 60:02d}:{minute % 60:02d}' for minute in hours])
    ax.set_yticks([row + .5 for row in range(len(weathers))], [weather_labels[weather] for weather in weathers])
    ax.tick_params(length=0, pad=8, labeltop=True, labelbottom=False)
    for spine in ax.spines.values():
        spine.set_visible(False)
    seen = {item['status'] for item in report['runs']}
    legend = [Patch(color=color, label=label) for key, (label, color) in OUTCOMES.items() if key in seen]
    fig.legend(handles=legend, loc='lower left', bbox_to_anchor=(.044, .52 / height),
               frameon=False, ncols=min(4, len(legend)), fontsize=9)
    fig.text(.05, .29 / height, 'На остановке указан прогресс по записи. Прочерк обозначает незапланированное сочетание.',
             color=COLORS['muted'], fontsize=9)
    fig.savefig(output, dpi=130, facecolor=fig.get_facecolor())
    plt.close(fig)


def plot_metrics(report, output):
    import matplotlib

    matplotlib.use('Agg')
    import matplotlib.pyplot as plt

    items = [item for item in report['runs'] if item['status'] in TERMINAL_OUTCOMES]
    if not items:
        return
    apply(plt)
    rows = []
    for item in sorted(items, key=lambda item: (item['scenario']['weatherId'], item['scenario']['minute'])):
        case, summary = item['scenario'], item['summary']
        label = f'{case["minute"] // 60:02d}:{case["minute"] % 60:02d}  ·  {case.get("weatherLabel") or case["weatherId"]}'
        poses = summary['poseStates'].get('localized', 0)
        outages = summary['poseLoss']
        rows.append((label, OUTCOMES[item['status']][1], (
            100 * poses / summary['observations'] if summary['observations'] else None,
            outages['durationSeconds']['max'] or 0. if poses else None,
            summary['path']['afterMotionDeviationMapUnits']['p95'],
            summary['path']['endpointErrorMapUnits'],
        )))
    height = max(4.8, .32 * len(rows) + 2.5)
    fig, axes = plt.subplots(1, 4, figsize=(14, height), sharey=True, facecolor=COLORS['background'])
    fig.subplots_adjust(left=.16, right=.96, bottom=.65 / height, top=1 - 1.48 / height, wspace=.34)
    fig.text(.04, 1 - .35 / height, f'SPHERE LAB  /  {report["route"].upper()}',
             fontsize=11, weight='bold', color=COLORS['teacher'])
    fig.text(.04, 1 - .82 / height, 'Локализация и отклонение от маршрута', fontsize=20, weight='bold')
    fig.text(.04, .18 / height, 'Прочерк обозначает недоступный замер. Отклонение и расстояние даны в единицах карты GTA SA.',
             fontsize=9, color=COLORS['muted'])
    panels = [('Подтверждённые позы', '%'), ('Потеря позы · максимум', 'с'),
              ('Отклонение · p95', 'ед.'), ('До финиша при остановке', 'ед.')]
    for i, (ax, (name, unit)) in enumerate(zip(axes, panels, strict=True)):
        ax.set_facecolor(COLORS['panel'])
        ax.set_title(name, fontsize=10, loc='left', pad=9)
        ax.set_axisbelow(True)
        ax.grid(axis='x', alpha=.7)
        ax.set_ylim(len(rows) - .5, -.5)
        ax.set_yticks(range(len(rows)), [row[0] for row in rows])
        ax.tick_params(axis='y', length=0, labelsize=8)
        ax.tick_params(axis='x', labelsize=8)
        maximum = max((row[2][i] or 0. for row in rows), default=0.)
        ax.set_xlim(0., max(1., maximum * 1.34))
        for y, (_, color, values) in enumerate(rows):
            value = values[i]
            if value is not None:
                ax.barh(y, value, height=.56, color=color)
            label = '—' if value is None else f'{value:.0f} {unit}' if unit == '%' else f'{value:.2f} {unit}'
            ax.annotate(label, xy=(value or 0., y), xytext=(4, 0), textcoords='offset points',
                        va='center', color=COLORS['ink'], fontsize=8)
    fig.savefig(output, dpi=130, facecolor=fig.get_facecolor())
    plt.close(fig)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--teacher', type=Path, required=True)
    parser.add_argument('--runs', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True, help='JSON summary with a matching PNG')
    parser.add_argument('--plan', type=Path)
    parser.add_argument('--baseline', type=Path)
    parser.add_argument('--route', default='Commerce → Downtown', help='route name used by both charts')
    args = parser.parse_args()
    report = score(args.teacher, args.runs, plan=args.plan, baseline=args.baseline, route=args.route)
    plot(report, args.output.with_suffix('.png'))
    plot_metrics(report, args.output.with_name(f'{args.output.stem}-metrics.png'))
    write_json(args.output, report)


if __name__ == '__main__':
    main()
