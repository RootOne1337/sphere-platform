"""Compare independently measured pose errors from browser-lab drive audits."""

import argparse
from pathlib import Path

from scripts.pilot.browser_route_lab.audit_drive_poses import read_bound
from scripts.pilot.browser_route_lab.faggio_report_style import COLORS, apply, heading


def plot(audits, output):
    import matplotlib

    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    from matplotlib.lines import Line2D

    apply(plt)
    fig, axes = plt.subplots(len(audits), 1, figsize=(14.5, 3.1 + 2.1 * len(audits)),
                             squeeze=False, sharex=True, sharey=True, facecolor=COLORS['background'])
    fig.subplots_adjust(left=.085, right=.944, top=.78, bottom=.12, hspace=.57)
    heading(fig, 'ПОЗЫ', 'Где локализатор ошибся в положении',
            'Каждая точка — свежая поза, по которой контроллер разрешил следовать маршруту')
    handles = [
        Line2D([], [], marker='o', linestyle='', color=COLORS['actual'], label='В пределах порога'),
        Line2D([], [], marker='o', linestyle='', color=COLORS['stop'], label='Выше порога'),
        Line2D([], [], marker='o', linestyle='', color=COLORS['muted'], label='Погрешность выравнивания выше порога'),
        Line2D([], [], linestyle='--', color=COLORS['teacher'], label='Порог аудита'),
    ]
    fig.legend(handles=handles, loc='upper left', bbox_to_anchor=(.055, .856), ncol=4, frameon=False, fontsize=10)
    for (label, report), ax in zip(audits, axes[:, 0], strict=True):
        if report.get('schema') != 'sphere-browser-drive-pose-audit-v1':
            raise ValueError('Expected pose audit JSON')
        budget = report['errorBudgetMapUnits']
        ax.set_facecolor(COLORS['panel'])
        ax.set_title(f'{label}  /  порог {budget:g} ед.', loc='left', fontweight='bold', fontsize=12, pad=8)
        ax.set_ylabel('Ошибка XY\nед. карты', fontsize=10)
        ax.grid(alpha=.5)
        ax.axhline(budget, color=COLORS['teacher'], alpha=.6, lw=1, ls='--')
        for window in report['windows']:
            points = [row for row in window['positions'] if row['following']]
            qualified = window['calibrationWithinBudget']
            colors = [COLORS['muted'] if not qualified else (
                COLORS['stop'] if row['errorMapUnits'] > budget else COLORS['actual']) for row in points]
            ax.scatter([row['wallSeconds'] for row in points], [row['errorMapUnits'] for row in points],
                       c=colors, s=8, linewidths=0, alpha=.8, zorder=3)
        ax.set_ylim(bottom=0)
    axes[-1, 0].set_xlabel('Время с начала живого заезда, с', fontsize=10)
    fig.text(.055, .032, 'Координаты получены после команды из тестового стенда. Оси X и Y используют единицы игры.',
             color=COLORS['muted'], fontsize=10)
    fig.savefig(output, dpi=150)
    plt.close(fig)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--audit', nargs=2, action='append', metavar=('LABEL', 'FILE'), required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    if not 1 <= len(args.audit) <= 4 or args.output.exists() or args.output.suffix.lower() != '.png':
        parser.error('Supply one to four audits and a new PNG output path')
    plot([(label, read_bound(Path(path))) for label, path in args.audit], args.output)


if __name__ == '__main__':
    main()
