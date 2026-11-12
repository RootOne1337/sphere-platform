"""Draw a measured Faggio drive against the viewer's native road graph."""

import argparse
import json
from pathlib import Path

import matplotlib

matplotlib.use('Agg')
import matplotlib.pyplot as plt
import numpy as np
from matplotlib.collections import LineCollection
from matplotlib.ticker import MaxNLocator

from scripts.pilot.browser_route_lab.faggio_report_style import COLORS as colors
from scripts.pilot.browser_route_lab.faggio_report_style import apply, heading
from scripts.pilot.browser_route_lab.follow_world import file_sha
from scripts.pilot.browser_route_lab.road_graph import RoadGraph


def read(path):
    return json.loads(path.read_bytes())


def positions(rows):
    return np.array([row['at'] or [np.nan, np.nan] for row in rows], float)


def nearest_distances(query, path):
    starts, edges = path[:-1], np.diff(path, axis=0)
    lengths = np.einsum('ij,ij->i', edges, edges)
    keep = lengths > 0
    starts, edges, lengths = starts[keep], edges[keep], lengths[keep]
    result = np.full(len(query), np.nan)
    if len(edges):
        for i, point in enumerate(query):
            if np.isfinite(point).all():
                delta = point - starts
                fraction = np.clip(np.sum(delta * edges, axis=1) / lengths, 0, 1)
                result[i] = np.linalg.norm(delta - fraction[:, None] * edges, axis=1).min()
    return result


def draw(road_file, teacher_folder, drive_file, output, landmarks=None, *, location='EAST BEACH'):
    graph = RoadGraph(road_file)
    lane = np.array(read(teacher_folder / 'teacher-road-plan.json')['lanePath'])
    drive = read(drive_file)
    if drive['phase'] in {'setup', 'running'}:
        raise ValueError('Wait for the final drive receipt')
    rows = drive['observations']
    if not rows:
        raise ValueError('The drive has no measured observations to plot')
    visual_only = drive.get('controlInputs', {}).get('videoOnly', False)
    full_throttle = drive.get('pedalPolicy') == 'keyboard_visual_full_throttle_stress'
    if visual_only and file_sha(teacher_folder / 'capture.json') != file_sha(Path(drive['reference']) / 'capture.json'):
        raise ValueError('The road report must use the recording bound to this drive')
    teacher_steps = read(teacher_folder / 'teacher-progress.json')['steps']
    taught = positions(teacher_steps)
    minutes, seconds = divmod(round(teacher_steps[-1]['seconds']), 60)
    reference = teacher_steps if visual_only else read(Path(drive['reference']) / 'teacher-progress.json')['steps']
    window_end = drive.get('referenceEndSeconds')
    if window_end is not None:
        reference = [row for row in reference if row['seconds'] <= window_end]
    visual = positions(reference)
    actual = positions(rows)
    actual_xy = actual[np.isfinite(actual).all(axis=1)]
    if not len(actual_xy):
        raise ValueError('The drive has no rounded map positions to plot')
    origin = np.repeat(np.arange(len(graph.xyz)), np.diff(graph.first))
    pairs = np.unique(np.sort(np.column_stack((origin, graph.to)), axis=1), axis=0)
    links = graph.xyz[pairs, :2]
    time = np.array([row['seconds'] for row in rows])
    age = np.array([row['sourceAgeMs'] for row in rows])
    visual_speed = visual_only and not full_throttle
    if visual_speed:
        speed = np.array([row['plan'].get('observedVisualPace') if row['plan'].get('speedAccepted') else None
                          for row in rows], float)
    else:
        speed = np.array([row['kmh'] for row in rows], float)
    target = np.array([row['plan'].get('targetVisualPace' if visual_only else 'targetSpeedKmh')
                       for row in rows], float)
    supports = np.array([row['pose']['inliers'] for row in rows])
    localized = np.array([row['pose']['state'] == 'localized' for row in rows])
    deviation = nearest_distances(actual, visual)
    progress = np.array([row.get('referenceProgressFraction', row['plan']['progressFraction']) for row in rows], float)
    analog_pedals = drive.get('pedalPolicy', '').startswith('analog_')
    gas = [row['seconds'] for row in rows if 'KeyW' in row['keys'] or (row.get('appliedAnalogPedal') or 0) > 0]
    started = bool(gas) or any(event['action'] == 'down' and event['key'] == 'KeyW' for event in drive['inputs'])
    successful = drive['phase'] == 'vehicle_camera_trace_end_confirmed'
    distance = float(np.nansum(np.linalg.norm(np.diff(actual, axis=0), axis=1)))
    markers = []
    if landmarks is not None:
        archive = read(landmarks)
        by_sequence = {row['sequence']: row for row in rows}
        for index, mark in enumerate(archive['observations'], 1):
            row = by_sequence[mark['sequence']]
            if row['frame'] != mark['frame'] or row['pose']['source_rgb_sha256'] != mark['rgbSha256']:
                raise ValueError('The landmark report belongs to a different drive')
            if row['at'] is not None:
                markers.append((index, mark['label'], row['at']))
    handoffs = drive.get('handoffs') or []
    if handoffs:
        positions_by_sequence = {row['sequence']: row['at'] for row in rows}
        for event in handoffs:
            point = positions_by_sequence.get(event['sequence'])
            if point is not None:
                markers.append((event['window'], f'Переход на карту {event["window"] + 1}', point))

    apply(plt)
    fig = plt.figure(figsize=(18, 12), facecolor=colors['background'])
    feedback = 'положение и темп по видео' if visual_only else 'положение по видео, скорость из симулятора'
    subtitle = f'12:00 · ясно · фара выключена · {feedback}'
    if window_end is not None:
        subtitle += f' · окно записи 0–{window_end:.1f} с'
    title = 'Faggio  /  шоссе на полном газу' if full_throttle else 'Faggio  /  контрольный заезд в ясный полдень'
    heading(fig, '01', title, subtitle, location=location)
    state_color = colors['actual'] if successful else colors['stop']
    status = 'ЧАСТИЧНЫЙ ПРОХОД' if started else 'ГАЗ НЕ ПОДАН'
    if successful:
        status = 'ОКНО ЗАПИСИ ПРОЙДЕНО' if window_end is not None else 'МАРШРУТ ЗАВЕРШЁН'
    fig.text(.945, .936, status,
             ha='right', color=state_color, fontsize=12, weight='bold')
    fig.text(.945, .909, f'{np.count_nonzero(localized)} / {len(rows)} поз  ·  p95 кадра {np.percentile(age, 95):.0f} мс',
             ha='right', color=colors['muted'], fontsize=11)
    for index, (value, label) in enumerate((
        (f'{np.nanmax(np.r_[0, progress])*100:.2f}%',
         'МАКС. ПРОГРЕСС ПО ОКНУ' if window_end is not None else 'МАКС. ПРОГРЕСС ПО ЗАПИСИ'),
        (f'{distance:.1f} ед.', 'ДЛИНА ФАКТИЧЕСКОГО ХОДА'),
        (f'{time[-1]:.1f} с', 'ДЛИТЕЛЬНОСТЬ ПРОГОНА'),
        (f'{np.nanpercentile(deviation, 95):.2f} ед.', 'ОТКЛОНЕНИЕ ОТ ЗАПИСИ · P95'),
    )):
        x = .055 + index * .235
        fig.text(x, .825, value, color=colors['actual'], weight='bold', fontsize=17)
        fig.text(x, .801, label, color=colors['muted'], fontsize=9, weight='bold')
    grid = fig.add_gridspec(3, 2, left=.065, right=.94, top=.731, bottom=.101,
                            width_ratios=[1.2, 1], hspace=.66, wspace=.24)

    def panel(spec, title):
        ax = fig.add_subplot(spec, facecolor=colors['panel'])
        ax.set_title(title, loc='left', pad=10, fontsize=13, weight='bold')
        ax.grid(alpha=.37, zorder=0)
        ax.tick_params(labelsize=9)
        return ax

    def map_panel(ax, bounds, *, detail=False):
        lo, hi = bounds
        mask = ((links.max(axis=1) >= lo) & (links.min(axis=1) <= hi)).all(axis=1)
        ax.add_collection(LineCollection(links[mask], colors=colors['road'], alpha=.49, linewidths=.85,
                                         label='Дорожный граф GTA SA'))
        nodes = graph.xyz[:, :2]
        show = ((nodes >= lo) & (nodes <= hi)).all(axis=1)
        ax.scatter(*nodes[show].T, c=colors['road'], alpha=.47, s=4, linewidths=0, zorder=2)
        ax.plot(*lane.T, color=colors['lane'], lw=1, linestyle=':', label='Полоса дорожного графа', zorder=3)
        ax.plot(*taught.T, color=colors['teacher'], lw=1.2, alpha=.78,
                label=f'Эталон · {minutes} мин {seconds:02} с', zorder=4)
        ax.plot(*visual.T, color=colors['visual'], lw=1.6, linestyle='--', label='Запись для локализации', zorder=5)
        ax.plot(*actual.T, color=colors['actual'], lw=2.5, label='Ход бота', zorder=6)
        ax.scatter(*actual_xy[0], c=colors['actual'], ec=colors['background'], s=68, zorder=7, marker='o')
        ax.scatter(*actual_xy[-1], c=state_color, ec=colors['background'], s=85, zorder=8, marker='X')
        arrows = set()
        for index in range(8, len(lane) - 3, 16):
            a, b = lane[index], lane[index + 3]
            cell = tuple(np.floor(a / 28))
            if cell not in arrows and ((a >= lo) & (b >= lo) & (a <= hi) & (b <= hi)).all():
                arrows.add(cell)
                ax.annotate('', xy=b, xytext=a,
                            arrowprops=dict(arrowstyle='-|>', color=colors['teacher'], lw=.9))
        ax.set(xlim=(lo[0], hi[0]), ylim=(lo[1], hi[1]), xlabel='X · единицы карты')
        ax.set_aspect('equal', adjustable='box', anchor='W')
        ax.xaxis.set_major_locator(MaxNLocator(4 if not detail else 6, integer=True))
        ax.yaxis.set_major_locator(MaxNLocator(6, integer=True))
        if not detail:
            ax.set_ylabel('Y · единицы карты')
            ax.annotate('Старт', actual_xy[0], xytext=(-10, 12), textcoords='offset points',
                        ha='right', color=colors['actual'], fontsize=9, weight='bold')

    all_paths = np.vstack((lane, visual, actual_xy))
    map_grid = grid[:2, 0].subgridspec(1, 2, width_ratios=(1.44, 1), wspace=.12)
    overview = panel(map_grid[0], '01    Дорожный граф и траектории')
    map_panel(overview,
              (all_paths.min(axis=0) - 35, all_paths.max(axis=0) + 35))
    key = fig.add_subplot(map_grid[1])
    key.set_axis_off()
    handles, labels = overview.get_legend_handles_labels()
    key.legend(handles, labels, loc='upper left', bbox_to_anchor=(0, 1), frameon=False,
               title='УСЛОВНЫЕ ОБОЗНАЧЕНИЯ', labelspacing=.65, fontsize=10, title_fontsize=9, borderaxespad=0)
    overview.apply_aspect()
    placed = []
    offsets = [(7, 7), (7, -13), (-13, 7), (-13, -13), (22, 7), (7, 22)]
    for index, _, point in markers:
        position = overview.transData.transform(point) * 72 / fig.dpi
        offset = offsets[0]
        if any(np.linalg.norm(position + offset - used) < 16 for used in placed):
            offset = max(offsets, key=lambda delta: min(np.linalg.norm(position + delta - used) for used in placed))
        placed.append(position + offset)
        overview.annotate(str(index), point, xytext=offset, textcoords='offset points',
                          color=colors['background'], fontsize=8, weight='bold', ha='center', va='center',
                          bbox=dict(boxstyle='circle,pad=.21', fc=colors['actual'], ec=colors['background']),
                          arrowprops=dict(arrowstyle='-', color=colors['actual'], lw=.7, shrinkA=1, shrinkB=1))
    if markers:
        label = 'ПЕРЕХОДЫ МЕЖДУ КАРТАМИ' if handoffs else 'КАДРЫ ИЗ ОТЧЁТА 02'
        key.text(0, .66, label, color=colors['teacher'], fontsize=9, weight='bold')
        for index, label, _ in markers:
            key.text(0, .66 - index * .054, f'{index:02}   {label}', color=colors['ink'], fontsize=9)
    finish = actual_xy[-1]
    detail = panel(grid[2, 0], '02    Место завершения заезда')
    map_panel(detail,
              (finish - [38, 23], finish + [38, 23]), detail=True)
    detail.annotate('Финиш подтверждён' if successful else 'Остановка', finish, xytext=(12, 11),
                    textcoords='offset points', color=state_color, fontsize=10, weight='bold')

    ax = panel(grid[0, 1], '03    Темп и команды' if visual_speed else '03    Скорость и команды')
    timeouts = sum(event['reason'] == 'reply_timeout' for event in drive['inputs'])
    label = f'Отпускания клавиш по таймауту · {timeouts}'
    if analog_pedals:
        decision_ms = np.array([row.get('decisionBrowserMs', np.nan) for row in rows], float)
        timeouts = np.count_nonzero(np.diff(decision_ms) >= 250)
        label = f'Интервалы между командами ≥250 мс · {timeouts}'
    ax.text(1, 1.07, label, transform=ax.transAxes,
            ha='right', va='bottom', color=colors['stop'] if timeouts else colors['muted'], fontsize=9)
    if not full_throttle:
        ax.plot(time, target, color=colors['teacher'], lw=1.3, ls='--', label='Цель')
    ax.plot(time, speed, color=colors['actual'], lw=1.6,
            label='Замер симулятора' if full_throttle else 'Измерено')
    if not analog_pedals:
        ax.plot(gas, np.zeros(len(gas)), '|', color=colors['actual'], label='Газ удерживается')
    ax.set(ylabel='Темп · отн. ед.' if visual_speed else 'км/ч', ylim=(-1, None))
    handles, labels = ax.get_legend_handles_labels()
    if drive.get('steeringPolicy', '').startswith('analog_'):
        twin = ax.twinx()
        handle, = twin.plot(time, [row['requestedAnalogSteering'] for row in rows], color=colors['visual'],
                            alpha=.65, lw=1)
        handles.append(handle)
        labels.append('Руль')
        if analog_pedals:
            handle, = twin.plot(time, [row['appliedAnalogPedal'] for row in rows], color=colors['stop'], lw=1.)
            handles.append(handle)
            labels.append('Педаль')
        twin.set(ylabel='Ввод ±1' if analog_pedals else 'Ось руля', ylim=(-1.02, 1.02))
        twin.yaxis.label.set_color(colors['visual'])
        twin.tick_params(axis='y', colors=colors['visual'], labelsize=9)
    ax.legend(handles, labels, loc='upper left', bbox_to_anchor=(0, -.16), ncol=len(labels), frameon=False,
              fontsize=9, handlelength=1.5, columnspacing=1.3, borderaxespad=0)

    ax = panel(grid[1, 1], '04    Свежесть и число опор')
    ax.plot(time, age, color=colors['teacher'], lw=1.15)
    ax.axhline(250, ls='--', lw=1, color=colors['stop'])
    ax.text(1, 1.07, 'Порог ввода · 250 мс', transform=ax.transAxes,
            ha='right', va='bottom', color=colors['stop'], fontsize=9)
    ax.set(ylabel='Возраст кадра, мс', ylim=(0, max(270, float(max(age)) * 1.06)))
    ax.yaxis.label.set_color(colors['teacher'])
    twin = ax.twinx()
    twin.plot(time, supports, color=colors['visual'], lw=1, alpha=.75)
    twin.set_ylabel('Опоры', color=colors['visual'])
    twin.tick_params(axis='y', colors=colors['visual'], labelsize=9)

    ax = panel(grid[2, 1], '05    Прогресс и отклонение')
    ax.plot(time, progress * 100, color=colors['actual'], lw=1.55)
    for event in handoffs:
        ax.axvline(event['seconds'], ls=':', lw=1, color=colors['visual'])
    ax.set(xlabel='Время прогона, с',
           ylabel='Прогресс окна, %' if window_end is not None else 'Прогресс записи, %', ylim=(0, 100))
    ax.yaxis.label.set_color(colors['actual'])
    twin = ax.twinx()
    twin.plot(time, deviation, color=colors['stop'], lw=1.1)
    twin.set_ylim(0, max(1., float(np.nanmax(deviation)) * 1.12))
    twin.set_ylabel('До эталона, ед. карты', color=colors['stop'])
    twin.tick_params(axis='y', colors=colors['stop'], labelsize=9)
    reason = {'damage_or_vehicle_lost': 'Сработала защита по состоянию скутера',
              'vehicle_relocalization_timeout': 'Контроллер остановился после ожидания позиции',
              'time_limit': 'Истёк лимит времени', 'startup_confirmation_timeout': 'Поза для старта не подтвердилась',
              'next_window_handoff_unconfirmed': 'Переход на следующую карту не подтверждён',
              'vehicle_motion_without_route_progress': 'Защита сработала при движении без прогресса',
              'vehicle_camera_trace_end_confirmed': 'Конец записи подтверждён'}
    fig.text(.055, .052, f'Дорожный граф · {len(graph.xyz):,} узлов · {len(graph.to):,} направленных связей',
             color=colors['muted'], fontsize=10)
    finish_reason = reason.get(drive['phase'], drive['phase'])
    if (drive['phase'] == 'vehicle_relocalization_timeout' and len(rows) >= 2
            and rows[-2]['plan']['reason'] == 'vehicle_heading_outside_pursuit_cone'):
        finish_reason = 'Тайм-аут · целевая точка вне допустимого угла'
    fig.text(.94, .052, finish_reason, ha='right', color=state_color, fontsize=10)
    fig.savefig(output, dpi=150, facecolor=fig.get_facecolor())
    plt.close(fig)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('roads', 'teacher', 'drive', 'output'):
        parser.add_argument(f'--{name}', type=Path, required=True)
    parser.add_argument('--landmarks-report', type=Path)
    parser.add_argument('--location', default='EAST BEACH')
    args = parser.parse_args()
    draw(args.roads, args.teacher, args.drive, args.output, args.landmarks_report, location=args.location)


def report_frames(rows):
    """Sample observed milestones with at most one frame per observation."""
    archived = [row for row in rows if row['frame']]
    selected = {}

    def offer(label, row):
        if row is not None:
            selected.setdefault(row['sequence'], (label, row['seconds']))

    confirmed = [row for row in archived if row['pose']['state'] == 'localized']
    first = next((row for row in rows if row['pose']['state'] == 'localized'), None)
    if confirmed:
        offer('Первое подтверждение позы' if confirmed[0] is first else 'Первая сохранённая поза', confirmed[0])
    late = next((row for row in archived if row['sourceAgeMs'] >= 250), None)
    offer('Кадр старше порога', late)
    if late:
        offer('После пропуска кадра', next((row for row in confirmed if row['sequence'] > late['sequence']), None))
    advancing = [row for row in confirmed if row['plan']['progressFraction'] is not None]
    if advancing:
        end = max(row['plan']['progressFraction'] for row in advancing)
        for fraction in (.25, .55):
            offer('На маршруте', min(advancing, key=lambda row: abs(row['plan']['progressFraction'] - end*fraction)))
        offer('Последняя сохранённая поза', advancing[-1])
    elif archived:
        offer('Первый кадр', archived[0])
        offer('Последний сохранённый кадр', archived[-1])
    return sorted(selected.values(), key=lambda item: item[1])


def generate(roads, teacher, output):
    from scripts.pilot.atomic_json import write_json
    from scripts.pilot.browser_route_lab.plot_faggio_matches import make_report

    drive = output / 'progress.json'
    receipt = read(drive)
    rows = receipt['observations']
    files = []
    if rows:
        requests = report_frames(rows) if len(receipt.get('windowMaps', ())) < 2 else []
        landmarks = None
        if len(requests) >= 2:
            frames = output / 'landmarks.png'
            make_report(drive, frames, requests)
            landmarks = frames.with_suffix('.json')
            files.extend([frames.name, landmarks.name])
        if any(row['at'] is not None for row in rows):
            overview = output / 'road-graph.png'
            draw(roads, teacher, drive, overview, landmarks)
            files.append(overview.name)
    write_json(output / 'reports.json', dict(source=drive.name, files=files))


if __name__ == '__main__':
    main()
