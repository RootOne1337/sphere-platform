"""Render a synchronized road map and telemetry beside an archived Faggio drive."""

import math

import cv2 as cv
import numpy as np

from scripts.pilot.browser_route_lab.faggio_report_style import COLORS
from scripts.pilot.browser_route_lab.faggio_video_charts import FaggioVideoCharts, applied_commands

WIDTH, HEIGHT = 1920, 1200
VIDEO_X, VIDEO_Y, VIDEO_WIDTH, VIDEO_HEIGHT = 32, 164, 1216, 684


def bgr(name):
    return tuple(bytes.fromhex(COLORS[name][1:])[::-1])


BACKGROUND, PANEL, INK, MUTED, GRID, ROAD, ROUTE, ACTUAL, STOP = map(
    bgr, ('background', 'panel', 'ink', 'muted', 'grid', 'road', 'teacher', 'actual', 'stop'))
WEATHER_LABELS = {0: 'ясно', 1: 'солнечно', 3: 'смог', 4: 'облачно', 8: 'гроза', 9: 'туман',
                  16: 'дождь', 19: 'песчаная буря'}


def environment_caption(conditions):
    minute = conditions.get('minute')
    weather = conditions.get('weather', {}).get('set')
    lights = conditions.get('headlights')
    if minute is None or weather is None:
        return 'Положение и темп из видео'
    label = WEATHER_LABELS.get(weather, f'погода {weather:02}')
    lamp = ' · фара включена' if lights is True else ' · фара выключена' if lights is False else ''
    return f'{minute // 60:02}:{minute % 60:02} · {label}{lamp}'


def _number(canvas, value, xy, color=INK, scale=.6):
    cv.putText(canvas, value, xy, cv.FONT_HERSHEY_SIMPLEX, scale, color, 1, cv.LINE_AA)


def _trace(canvas, xy, color, width=2):
    if len(xy) >= 2:
        cv.polylines(canvas, [xy], False, color, width, cv.LINE_AA)


def _command_bar(canvas, x, y, value, negative, positive):
    cv.line(canvas, (x, y), (x + 168, y), GRID, 5, cv.LINE_AA)
    middle = x + 84
    if value is not None and math.isfinite(value):
        end = middle + round(84 * min(1., max(-1., value)))
        cv.line(canvas, (middle, y), (end, y), negative if value < 0 else positive, 5, cv.LINE_AA)
    cv.line(canvas, (middle, y - 4), (middle, y + 4), MUTED, 1, cv.LINE_AA)


class _RoadView:
    def __init__(self, graph_edges, reference, actual, center, minimum_span, size):
        self.width, self.height = size
        self.base = np.full((self.height, self.width, 3), BACKGROUND, np.uint8)
        for x in range(20, self.width, 32):
            cv.line(self.base, (x, 0), (x, self.height - 1), GRID, 1)
        for y in range(20, self.height, 32):
            cv.line(self.base, (0, y), (self.width - 1, y), GRID, 1)
        scale = min((self.width - 54) / minimum_span[0], (self.height - 48) / minimum_span[1])

        def project(points):
            screen = (points - center) * (scale, -scale) + (self.width / 2, self.height / 2)
            return np.rint(screen).astype(np.int32)

        self.actual = project(actual)
        reference = project(reference)
        bounds = (0, 0, self.width, self.height)
        # Drop road links entirely on one side before clipping the remainder.
        edges = project(graph_edges)
        for axis, limit in enumerate(size):
            coords = edges[:, :, axis]
            edges = edges[(coords.max(axis=1) >= 0) & (coords.min(axis=1) < limit)]
        for first, last in edges:
            visible, first, last = cv.clipLine(bounds, tuple(first), tuple(last))
            if visible:
                cv.line(self.base, first, last, ROAD, 1, cv.LINE_AA)
        _trace(self.base, reference, ROUTE, 2)
        for first, last in zip(reference[::95], reference[22::95]):
            if np.linalg.norm(last - first) >= 6:
                cv.arrowedLine(self.base, tuple(first), tuple(last), ROUTE, 2, cv.LINE_AA, tipLength=.3)
        cv.circle(self.base, tuple(reference[0]), 5, INK, 1, cv.LINE_AA)
        cv.drawMarker(self.base, tuple(reference[-1]), ROUTE, cv.MARKER_TILTED_CROSS, 12, 2, cv.LINE_AA)

    def frame(self, upto, closed):
        result = self.base.copy()
        if upto >= 0:
            _trace(result, self.actual[:upto + 1], ACTUAL, 3)
            point = tuple(self.actual[upto])
            if closed:
                cv.drawMarker(result, point, STOP, cv.MARKER_CROSS, 13, 2, cv.LINE_AA)
            else:
                cv.circle(result, point, 7, PANEL, -1, cv.LINE_AA)
                cv.circle(result, point, 5, ACTUAL, -1, cv.LINE_AA)
        return result


class FaggioVideoReport:
    def __init__(self, drive, capture, graph, reference, labels, *, location):
        self.rows = drive['observations']
        self.decisions = np.asarray([row['decisionBrowserMs'] for row in self.rows])
        self.progress = np.maximum.accumulate([
            row.get('referenceProgressFraction') or 0. for row in self.rows])
        self.visual_pace = drive.get('controlInputs', {}).get('videoOnly', False)
        self.duration = capture['frames'][-1]['timestampUs'] / 1e6
        self.finished = drive['phase'] == 'vehicle_camera_trace_end_confirmed'
        self.cause = {'vehicle_relocalization_timeout': 'Положение не восстановилось'}.get(
            drive['phase'], 'Финиш подтверждён' if self.finished else 'Управление завершено')
        conditions = drive.get('conditions', {}).get('actualStart', {})

        actual = np.asarray([row['at'] for row in self.rows], dtype=float)
        if actual.shape != (len(self.rows), 2) or not np.isfinite(actual).all():
            raise ValueError('The road dashboard requires a finite measured path')
        origin = np.repeat(np.arange(len(graph.xyz)), np.diff(graph.first))
        links = np.unique(np.sort(np.column_stack((origin, graph.to)), axis=1), axis=0)
        edges = graph.xyz[links, :2]
        low, high = np.minimum(reference.min(0), actual.min(0)), np.maximum(reference.max(0), actual.max(0))
        self.overview = _RoadView(edges, reference, actual, (low + high) / 2,
                                  np.maximum(high - low, 1), (580, 284))
        finish_low, finish_high = np.minimum(reference[-1], actual[-1]), np.maximum(reference[-1], actual[-1])
        self.finish = _RoadView(edges, reference, actual, (finish_low + finish_high) / 2,
                                np.maximum(finish_high - finish_low + 10, (45, 28)), (580, 143))

        base = np.full((HEIGHT, WIDTH, 3), BACKGROUND, np.uint8)
        cv.rectangle(base, (1264, 126), (1887, 848), PANEL, -1)
        cv.line(base, (32, 114), (1887, 114), GRID, 1)
        for y in (532, 628):
            cv.line(base, (1286, y), (1865, y), GRID, 1)
        self.base = labels(base, [
            (32, 17, f'SPHERE LAB  /  GTA SAN ANDREAS  /  {location}', 17, ROUTE),
            (32, 46, 'Faggio · контрольный заезд', 36, INK),
            (656, 60, environment_caption(conditions), 17, MUTED),
            (32, 128, 'Игровой экран', 20, INK),
            (352, 133, 'Измеренные опоры', 16, ACTUAL),
            (608, 133, 'Оптический перенос опор', 16, (156, 174, 112)),
            (899, 133, 'Проекция эталона', 16, ROUTE),
            (1286, 144, 'Маршрут и положение', 24, INK),
            (1286, 181, 'Дороги', 16, MUTED), (1398, 181, 'Эталон', 16, ROUTE),
            (1507, 181, 'Ход бота', 16, ACTUAL), (1632, 181, '● Положение', 16, ACTUAL),
            (1286, 509, 'Координаты стенда для отчёта', 15, MUTED),
            (1286, 545, 'Темп / цель · отн. ед.' if self.visual_pace else 'Скорость / цель · км/ч', 16, MUTED),
            (1491, 545, 'Руль', 16, MUTED),
            (1698, 545, 'Тормоз / газ', 16, MUTED),
            (1286, 639, 'Район финиша', 21, INK),
            (1480, 645, '× Финиш записи', 15, ROUTE), (1656, 645, '+ Точка остановки', 15, STOP),
            (32, 860, 'Телеметрия заезда', 21, INK),
            (1286, 822, 'Единицы карты GTA SA', 14, MUTED),
            (32, 1168, 'Запись игрового экрана · исходный темп воспроизведения', 14, MUTED),
        ])
        self.statuses = {
            name: labels(np.full((74, 516, 3), BACKGROUND, np.uint8), [
                (0, 3, title, 21, color), (0, 34, detail, 15, MUTED),
            ]) for name, title, detail, color in (
                ('following', 'УПРАВЛЕНИЕ АКТИВНО', 'Команда подтверждена браузером', ACTUAL),
                ('pose', 'ПОЗА ПОДТВЕРЖДЕНА', 'Управление на паузе', ROUTE),
                ('wait', 'ПОИСК ПОЗЫ', 'Алгоритм ожидает подтверждённые опоры', STOP),
                ('done', 'ФИНИШ ПОДТВЕРЖДЁН', self.cause, ACTUAL),
                ('stop', 'ЧАСТИЧНЫЙ ПРОХОД', self.cause, STOP),
            )
        }
        self.charts = FaggioVideoCharts(self.rows, browser_start_ms=capture['browserStartMs'],
                                        duration_seconds=self.duration, width=608, height=240,
                                        visual_pace=self.visual_pace)

    def _live_values(self, canvas, row):
        plan = row['plan']
        if self.visual_pace:
            pace = plan.get('observedVisualPace') if plan.get('speedAccepted') else None
            target = plan.get('targetVisualPace')
        else:
            pace, target = row.get('kmh'), plan.get('targetSpeedKmh')
        values = ' / '.join('-' if value is None else f'{value:.1f}' for value in (pace, target))
        _number(canvas, values, (1286, 595), INK, .72)
        steering, pedal = applied_commands(row)
        for x, value, negative, positive in ((1491, steering, ROUTE, ROUTE), (1698, pedal, STOP, ACTUAL)):
            color = negative if value is not None and value < 0 else positive
            _number(canvas, '-' if value is None else f'{value:+.2f}', (x, 595), color)
            _command_bar(canvas, x, 611, value, negative, positive)

    def frame(self, video, *, elapsed, browser_ms, point_count, point_kind, closed):
        canvas = self.base.copy()
        canvas[VIDEO_Y:VIDEO_Y + VIDEO_HEIGHT, VIDEO_X:VIDEO_X + VIDEO_WIDTH] = cv.resize(
            video, (VIDEO_WIDTH, VIDEO_HEIGHT), interpolation=cv.INTER_LINEAR)
        upto = int(np.searchsorted(self.decisions, browser_ms, side='right')) - 1
        row = self.rows[upto] if upto >= 0 else None
        if closed:
            upto = len(self.rows) - 1
            status = 'done' if self.finished else 'stop'
        elif row and row['pose']['state'] == 'localized' and 0 <= browser_ms - row['sourceBrowserMs'] < 250:
            acknowledgement = (row.get('browserAcknowledgement') or {}).get('analog') or {}
            active = ((row.get('controlDecision') or {}).get('eligible') and not row.get('rejectedLate')
                      and not row.get('vehicleLost') and acknowledgement.get('pointerLocked')
                      and acknowledgement.get('blockedBy') is None)
            status = 'following' if active else 'pose'
        else:
            status = 'wait'
        canvas[24:98, 1372:1888] = self.statuses[status]
        canvas[218:502, 1286:1866] = self.overview.frame(upto, closed)
        canvas[675:818, 1286:1866] = self.finish.frame(upto, closed)
        self.charts.draw(canvas, placements=[(32, 896), (656, 896), (1280, 896)], browser_ms=browser_ms)
        progress = self.progress[upto] if upto >= 0 else 0.
        _number(canvas, f'{progress * 100:05.2f}%', (1760, 525), ACTUAL, .65)
        if row:
            self._live_values(canvas, row)
        if point_count:
            _number(canvas, f'{point_count}', (1177, 150), ACTUAL if point_kind == 'anchor' else MUTED)
        cv.rectangle(canvas, (32, 1150), (1887, 1154), GRID, -1)
        right = 32 + round(1855 * min(elapsed / self.duration, 1.))
        cv.rectangle(canvas, (32, 1150), (right, 1154), ROUTE, -1)
        _number(canvas, f'{math.floor(elapsed / 60):02}:{elapsed % 60:04.1f} / {self.duration:.1f} s', (1665, 1185))
        return canvas
