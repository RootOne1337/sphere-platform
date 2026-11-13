"""Draw Faggio observation timelines on the browser clock of the recording."""

import os
from dataclasses import dataclass
from functools import lru_cache
from math import ceil, isfinite
from pathlib import Path

import cv2 as cv
import numpy as np
from PIL import Image, ImageDraw, ImageFont

from scripts.pilot.browser_route_lab.faggio_report_style import COLORS


def _bgr(name):
    color = COLORS[name].lstrip('#')
    return tuple(bytes.fromhex(color)[::-1])


@lru_cache
def _font(size, *, bold=False):
    filename = 'segoeuib.ttf' if bold else 'segoeui.ttf'
    windows_font = Path(os.environ.get('WINDIR', 'C:/Windows')) / 'Fonts' / filename
    if windows_font.is_file():
        return ImageFont.truetype(str(windows_font), size)
    fallback = 'DejaVuSans-Bold.ttf' if bold else 'DejaVuSans.ttf'
    return ImageFont.truetype(fallback, size)


def _number(value):
    return f'{value:g}'.replace('.', ',')


def _upper_limit(values, normal):
    maximum = max((value for value in values if value is not None and isfinite(value)), default=0)
    return max(normal, ceil(maximum / normal) * normal)


def applied_commands(row):
    acknowledgement = (row.get('browserAcknowledgement') or {}).get('analog') or {}
    steering = acknowledgement.get('latchedSteeringAxis', row.get('requestedAnalogSteering'))
    pedal = acknowledgement.get('smoothedPedalState', row.get('appliedAnalogPedal'))
    if pedal is None and row.get('requestedAnalogPedal') is None:
        keys = set(row.get('keys', ()))
        pedal = -1 if keys & {'KeyS', 'Space'} else int('KeyW' in keys)
    return steering, pedal


@dataclass(frozen=True)
class _Series:
    label: str
    color: str
    values: list
    side: int = 0


class _TimelinePanel:
    def __init__(self, width, height, duration, decision_seconds, title, axes, series, *, threshold=None):
        self.duration = duration
        self.width, self.height = width, height
        self.left, self.right = 46, width - 48
        self.top = round(height * .26)
        self.bottom = height - max(51, round(height * .22))
        self.base = self._make_base(title, axes, series, threshold)
        self.raster = self.base.copy()
        self.traces = []
        for item in series:
            _, low, high, _ = axes[item.side]
            points = [None if value is None or not isfinite(value) else (self.time_x(seconds), self.value_y(value, low, high))
                      for seconds, value in zip(decision_seconds, item.values)]
            self.traces.append((_bgr(item.color), points))
        self.decision_seconds = decision_seconds
        self.visible = 0

    def time_x(self, seconds):
        return round(self.left + (self.right - self.left) * np.clip(seconds / self.duration, 0, 1))

    def value_y(self, value, low, high):
        return round(self.bottom - (self.bottom - self.top) * np.clip((value - low) / (high - low), 0, 1))

    def _make_base(self, title, axes, series, threshold):
        image = Image.new('RGB', (self.width, self.height), _bgr('panel')[::-1])
        draw = ImageDraw.Draw(image)
        ink, muted, grid = (COLORS[name] for name in ('ink', 'muted', 'grid'))
        title_font = _font(max(16, round(self.height * .087)), bold=True)
        small = _font(max(12, round(self.height * .057)))
        draw.rounded_rectangle((0, 0, self.width - 1, self.height - 1), radius=8, outline=grid)
        draw.text((14, 10), title, font=title_font, fill=ink, anchor='lt')
        draw.rectangle((self.left, self.top, self.right, self.bottom), fill=COLORS['background'], outline=grid)

        for side, (label, low, high, color) in enumerate(axes):
            is_right = side == 1
            label_x = self.right if is_right else self.left
            tick_x = self.right + 7 if is_right else self.left - 7
            draw.text((label_x, self.top - 8), label, font=small, fill=COLORS[color],
                      anchor='rb' if is_right else 'lb')
            for tick in np.linspace(low, high, 5):
                y = self.value_y(tick, low, high)
                if not is_right:
                    draw.line((self.left, y, self.right, y), fill=grid)
                draw.text((tick_x, y), _number(tick), font=small, fill=COLORS[color],
                          anchor='lm' if is_right else 'rm')

        desired = self.duration / 5
        intervals = (.1, .25, .5, 1, 2, 5, 10, 15, 20, 30, 45, 60, 90, 120, 180, 300)
        step = next((value for value in intervals if value >= desired), ceil(desired / 300) * 300)
        for seconds in np.arange(0, self.duration + .000001, step):
            x = self.time_x(seconds)
            draw.line((x, self.top, x, self.bottom), fill=grid)
            draw.text((x, self.bottom + 7), _number(seconds), font=small, fill=muted, anchor='mt')
        draw.text((self.right + 14, self.bottom + 7), 'с', font=small, fill=muted, anchor='lt')

        legend = [(item.label, item.color, False) for item in series]
        if threshold is not None:
            value, label, color = threshold
            y = self.value_y(value, *axes[0][1:3])
            for x in range(self.left + 1, self.right, 10):
                draw.line((x, y, min(x + 4, self.right), y), fill=COLORS[color])
            legend.append((label, color, True))

        widths = [22 + draw.textlength(label, font=small) for label, _, _ in legend]
        gap = min(23, (self.width - 28 - sum(widths)) / max(1, len(legend) - 1))
        x, y = 15, self.height - round(self.height * .076) - 5
        for (label, color, dashed), width in zip(legend, widths):
            if dashed:
                draw.line((x, y, x + 5, y), fill=COLORS[color], width=2)
                draw.line((x + 9, y, x + 14, y), fill=COLORS[color], width=2)
            else:
                draw.line((x, y, x + 14, y), fill=COLORS[color], width=2)
            draw.text((x + 20, y), label, font=small, fill=ink, anchor='lm')
            x += width + gap
        return cv.cvtColor(np.asarray(image), cv.COLOR_RGB2BGR)

    def draw(self, canvas, placement, elapsed, visible):
        if visible < self.visible:
            self.raster[:] = self.base
            self.visible = 0
        for index in range(self.visible, visible):
            continuous = index > 0 and self.decision_seconds[index] - self.decision_seconds[index - 1] <= .5
            for color, points in self.traces:
                point = points[index]
                if point is None:
                    continue
                previous = points[index - 1] if continuous else None
                if previous is None:
                    cv.circle(self.raster, point, 1, color, -1, cv.LINE_AA)
                else:
                    cv.line(self.raster, previous, point, color, 1, cv.LINE_AA)
        self.visible = visible
        x, y = placement
        region = canvas[y:y + self.height, x:x + self.width]
        region[:] = self.raster
        cursor_x = self.time_x(elapsed)
        cursor = np.array([(cursor_x - 4, self.top - 4), (cursor_x + 4, self.top - 4),
                           (cursor_x, self.top + 1)], np.int32)
        cv.fillConvexPoly(region, cursor, _bgr('muted'), cv.LINE_AA)
        cv.line(region, (cursor_x, self.bottom - 4), (cursor_x, self.bottom + 2), _bgr('muted'), 1, cv.LINE_AA)


class FaggioVideoCharts:
    """Reveal each observation when its recorded decision reaches the video clock."""

    def __init__(self, rows, *, browser_start_ms, duration_seconds, width=590, height=244, visual_pace=True):
        if width < 420 or height < 172 or not isfinite(duration_seconds) or duration_seconds <= 0:
            raise ValueError('The timeline requires positive duration and panels at least 420×172')
        self.browser_start_ms = browser_start_ms
        self.decision_ms = np.array([row['decisionBrowserMs'] for row in rows], dtype=float)
        if not np.isfinite(self.decision_ms).all() or np.any(np.diff(self.decision_ms) <= 0):
            raise ValueError('Timeline decisions must be finite and increasing')
        seconds = (self.decision_ms - browser_start_ms) / 1000

        steering, pedal = map(list, zip(*(applied_commands(row) for row in rows))) if rows else ([], [])
        if visual_pace:
            pace = [row['plan'].get('observedVisualPace') if row['plan'].get('speedAccepted') else None for row in rows]
            target = [row['plan'].get('targetVisualPace') for row in rows]
        else:
            pace = [row.get('kmh') for row in rows]
            target = [row['plan'].get('targetSpeedKmh') for row in rows]
        age = [row.get('sourceAgeMs') for row in rows]
        poses = [row['pose'] for row in rows]
        supports = [pose['inliers'] if pose['state'] == 'localized' else 0 for pose in poses]
        deviation = [pose.get('cross_track_units') if pose['state'] == 'localized' else None for pose in poses]
        progress = [row.get('referenceProgressFraction', row['plan'].get('progressFraction')) for row in rows]
        percent = [None if value is None else 100 * value for value in progress]

        def panel(title, axes, series, **options):
            return _TimelinePanel(width, height, duration_seconds, seconds, title, axes, series, **options)

        pace_unit = 'Темп, отн. ед.' if visual_pace else 'Скорость, км/ч'
        pace_legend = 'Темп из видео' if visual_pace else 'Скорость'
        motion = panel('Темп и команды' if visual_pace else 'Скорость и команды',
                       [(pace_unit, 0, _upper_limit(pace + target, 40), 'actual'), ('Ввод, ±1', -1, 1, 'visual')],
                       [_Series(pace_legend, 'actual', pace), _Series('Цель', 'teacher', target),
                        _Series('Руль', 'visual', steering, 1), _Series('Педаль', 'stop', pedal, 1)])
        localization = panel('Задержка и опоры',
                             [('Возраст, мс', 0, _upper_limit(age, 400), 'teacher'),
                              ('Число опор', 0, _upper_limit(supports, 300), 'visual')],
                             [_Series('Возраст кадра', 'teacher', age), _Series('Опоры подтвержд. позы', 'visual', supports)],
                             threshold=(250, 'Порог 250 мс', 'stop'))
        route_axes = [('Прогресс, %', 0, 100, 'actual')]
        route_series = [_Series('Прогресс по записи', 'actual', percent)]
        if any(value is not None and isfinite(value) for value in deviation):
            route_axes.append(('Ед. локальной карты', 0, _upper_limit(deviation, .4), 'stop'))
            route_series.append(_Series('Отклонение от трассы поз', 'stop', deviation, 1))
        route = panel('Прогресс и отклонение' if len(route_axes) > 1 else 'Прогресс по маршруту', route_axes, route_series)
        self.panels = motion, localization, route

    def draw(self, canvas, placements, *, browser_ms):
        """Composite BGR panels at three (x, y) locations in the output frame."""
        elapsed = (browser_ms - self.browser_start_ms) / 1000
        visible = int(np.searchsorted(self.decision_ms, browser_ms, side='right'))
        for panel, placement in zip(self.panels, placements, strict=True):
            panel.draw(canvas, placement, elapsed, visible)
