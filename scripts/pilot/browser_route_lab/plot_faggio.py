"""Draw a measured Faggio drive against the viewer's native road graph."""

import argparse
import json
from pathlib import Path

import matplotlib

matplotlib.use('Agg')
import matplotlib.pyplot as plt
from matplotlib.collections import LineCollection
from matplotlib.ticker import MaxNLocator
import numpy as np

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


def draw(road_file, teacher_folder, drive_file, output):
    graph = RoadGraph(road_file)
    lane = np.array(read(teacher_folder / 'teacher-road-plan.json')['lanePath'])
    drive = read(drive_file)
    if drive['phase'] in {'setup', 'running'}:
        raise ValueError('Wait for the final drive receipt')
    rows = drive['observations']
    if not rows:
        raise ValueError('The drive has no measured observations to plot')
    taught = positions(read(teacher_folder / 'teacher-progress.json')['steps'])
    visual = positions(read(Path(drive['reference']) / 'teacher-progress.json')['steps'])
    actual = positions(rows)
    actual_xy = actual[np.isfinite(actual).all(axis=1)]
    if not len(actual_xy):
        raise ValueError('The drive has no rounded map positions to plot')
    origin = np.repeat(np.arange(len(graph.xyz)), np.diff(graph.first))
    pairs = np.unique(np.sort(np.column_stack((origin, graph.to)), axis=1), axis=0)
    links = graph.xyz[pairs, :2]
    time = np.array([row['seconds'] for row in rows])
    age = np.array([row['sourceAgeMs'] for row in rows])
    speed = np.array([row['kmh'] for row in rows], float)
    target = np.array([row['plan']['targetSpeedKmh'] for row in rows], float)
    supports = np.array([row['pose']['inliers'] for row in rows])
    localized = np.array([row['pose']['state'] == 'localized' for row in rows])
    deviation = nearest_distances(actual, visual)
    progress = np.array([row['plan']['progressFraction'] for row in rows], float)
    started = any(event['action'] == 'down' and event['key'] == 'KeyW' for event in drive['inputs'])
    successful = drive['phase'] == 'vehicle_camera_trace_end_confirmed'
    distance = float(np.nansum(np.linalg.norm(np.diff(actual, axis=0), axis=1)))

    colors = dict(background='#09111f', panel='#101c2c', ink='#e8f0fb', muted='#a1b4c9',
                  grid='#2c4058', road='#53718e', lane='#6e90bb', teacher='#36c5e0',
                  visual='#a6aafc', actual='#52e5ab', stop='#ffad73')
    plt.rcParams.update({'font.family': 'DejaVu Sans', 'text.color': colors['ink'],
                         'axes.labelcolor': colors['muted'], 'xtick.color': colors['muted'],
                         'ytick.color': colors['muted'], 'axes.edgecolor': colors['grid'],
                         'axes.titlecolor': colors['ink'], 'grid.color': colors['grid']})
    fig = plt.figure(figsize=(18, 12), facecolor=colors['background'])
    fig.text(.055, .95, 'SPHERE LAB    /    GTA SAN ANDREAS    /    EAST BEACH', color=colors['teacher'], fontsize=13)
    fig.text(.055, .912, 'Faggio  /  контрольный заезд в ясный полдень', fontsize=25, weight='bold')
    fig.text(.055, .883, '12:00 · погода 0 · фара выключена · положение по видео, скорость из симулятора',
             color=colors['muted'], fontsize=13)
    state_color = colors['actual'] if successful else colors['stop']
    fig.text(.945, .936, 'МАРШРУТ ЗАВЕРШЁН' if successful else ('ЧАСТИЧНЫЙ ПРОХОД' if started else 'ГАЗ НЕ ПОДАН'),
             ha='right', color=state_color, fontsize=12, weight='bold')
    fig.text(.945, .909, f'{np.count_nonzero(localized)} / {len(rows)} поз  ·  p95 кадра {np.percentile(age, 95):.0f} мс',
             ha='right', color=colors['muted'], fontsize=11)
    grid = fig.add_gridspec(3, 2, left=.065, right=.95, top=.837, bottom=.091,
                            width_ratios=[1.2, 1], hspace=.54, wspace=.24)

    def panel(spec, title):
        ax = fig.add_subplot(spec, facecolor=colors['panel'])
        ax.set_title(title, loc='left', pad=10, fontsize=13, weight='bold')
        ax.grid(alpha=.37, zorder=0)
        ax.tick_params(labelsize=9)
        return ax

    def map_panel(ax, bounds, *, detail=False):
        lo, hi = bounds
        mask = ((links.max(axis=1) >= lo) & (links.min(axis=1) <= hi)).all(axis=1)
        ax.add_collection(LineCollection(links[mask], colors=colors['road'], alpha=.49, linewidths=.85))
        nodes = graph.xyz[:, :2]
        show = ((nodes >= lo) & (nodes <= hi)).all(axis=1)
        ax.scatter(*nodes[show].T, c=colors['road'], alpha=.47, s=4, linewidths=0, zorder=2)
        ax.plot(*lane.T, color=colors['lane'], lw=1, linestyle=':', label='Полоса дорожного графа', zorder=3)
        ax.plot(*taught.T, color=colors['teacher'], lw=1.2, alpha=.78, label='Эталон 5:03', zorder=4)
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
        ax.set_aspect('equal', adjustable='box')
        ax.xaxis.set_major_locator(MaxNLocator(7, integer=True))
        ax.yaxis.set_major_locator(MaxNLocator(6, integer=True))
        if not detail:
            ax.set_ylabel('Y · единицы карты')
            ax.legend(loc='lower left', facecolor=colors['background'], edgecolor=colors['grid'], fontsize=9)

    all_paths = np.vstack((lane, visual, actual_xy))
    map_panel(panel(grid[:2, 0], '01    Дорожный граф и траектории'),
              (all_paths.min(axis=0) - 35, all_paths.max(axis=0) + 35))
    pad = np.maximum(22, 65 - np.ptp(actual_xy, axis=0) / 2)
    map_panel(panel(grid[2, 0], '02    Участок контрольного заезда'),
              (actual_xy.min(axis=0) - pad, actual_xy.max(axis=0) + pad), detail=True)

    ax = panel(grid[0, 1], '03    Скорость и команды')
    ax.plot(time, target, color=colors['teacher'], lw=1.3, ls='--', label='Цель')
    ax.plot(time, speed, color=colors['actual'], lw=1.6, label='Измерено')
    gas = [row['seconds'] for row in rows if 'KeyW' in row['keys']]
    ax.plot(gas, np.zeros(len(gas)), '|', color=colors['actual'], label='Газ удерживается')
    ax.set(ylabel='км/ч', ylim=(-1, None))
    ax.legend(loc='upper left', facecolor=colors['background'], edgecolor=colors['grid'], fontsize=9)
    if drive.get('steeringPolicy', '').startswith('analog_'):
        twin = ax.twinx()
        twin.plot(time, [row['requestedAnalogSteering'] for row in rows], color=colors['visual'], alpha=.65, lw=1)
        twin.set(ylabel='Ось руля', ylim=(-1.02, 1.02))
        twin.yaxis.label.set_color(colors['visual'])
        twin.tick_params(axis='y', colors=colors['visual'], labelsize=9)

    ax = panel(grid[1, 1], '04    Свежесть и число опор')
    ax.plot(time, age, color=colors['teacher'], lw=1.15)
    ax.axhline(250, ls='--', lw=1, color=colors['stop'])
    ax.set(ylabel='Возраст кадра, мс', ylim=(0, max(270, float(max(age)) * 1.06)))
    twin = ax.twinx()
    twin.plot(time, supports, color=colors['visual'], lw=1, alpha=.75)
    twin.set_ylabel('Опоры', color=colors['visual'])
    twin.tick_params(axis='y', colors=colors['visual'], labelsize=9)

    ax = panel(grid[2, 1], '05    Прогресс и отклонение')
    ax.plot(time, progress * 100, color=colors['actual'], lw=1.55)
    ax.set(xlabel='Время прогона, с', ylabel='Прогресс записи, %', ylim=(0, 100))
    twin = ax.twinx()
    twin.plot(time, deviation, color=colors['stop'], lw=1.1)
    twin.set_ylim(0, max(1., float(np.nanmax(deviation)) * 1.12))
    twin.set_ylabel('До эталона, ед. карты', color=colors['stop'])
    twin.tick_params(axis='y', colors=colors['stop'], labelsize=9)
    fig.text(.055, .043, f'Граф viewer roads.bin · {len(graph.xyz):,} узлов / {len(graph.to):,} направленных связей'
             f'    |    Длина хода по округлённым координатам {distance:.1f} ед.    |    Итог: {drive["phase"]}',
             color=colors['muted'], fontsize=10)
    fig.savefig(output, dpi=150, facecolor=fig.get_facecolor())
    plt.close(fig)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('roads', 'teacher', 'drive', 'output'):
        parser.add_argument(f'--{name}', type=Path, required=True)
    args = parser.parse_args()
    draw(args.roads, args.teacher, args.drive, args.output)


if __name__ == '__main__':
    main()
