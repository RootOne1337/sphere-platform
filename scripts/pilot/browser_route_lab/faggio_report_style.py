"""Shared design for the browser lab's route and landmark reports."""

COLORS = dict(background='#09111f', panel='#101c2c', ink='#e8f0fb', muted='#a1b4c9',
              grid='#2c4058', road='#53718e', lane='#6e90bb', teacher='#36c5e0',
              visual='#a6aafc', actual='#52e5ab', stop='#ffad73')


def apply(plt):
    plt.rcParams.update({'font.family': 'DejaVu Sans', 'text.color': COLORS['ink'],
                         'axes.labelcolor': COLORS['muted'], 'xtick.color': COLORS['muted'],
                         'ytick.color': COLORS['muted'], 'axes.edgecolor': COLORS['grid'],
                         'axes.titlecolor': COLORS['ink'], 'grid.color': COLORS['grid']})


def heading(fig, page, title, subtitle, *, location='EAST BEACH'):
    fig.text(.055, .955, f'SPHERE LAB   /   ОТЧЁТ {page}   /   GTA SAN ANDREAS · {location}',
             color=COLORS['teacher'], fontsize=12, weight='bold')
    fig.text(.055, .913, title, fontsize=24, weight='bold')
    fig.text(.055, .878, subtitle, color=COLORS['muted'], fontsize=12)
