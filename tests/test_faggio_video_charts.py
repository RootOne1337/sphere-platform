import numpy as np

from scripts.pilot.browser_route_lab.faggio_video_charts import FaggioVideoCharts


def observation(decision_ms, value):
    return {
        'decisionBrowserMs': decision_ms,
        'sourceAgeMs': value * 3,
        'referenceProgressFraction': value / 100,
        'plan': {'speedAccepted': True, 'observedVisualPace': value, 'targetVisualPace': 20},
        'pose': {'state': 'localized', 'inliers': value * 2, 'cross_track_units': value / 100},
        'browserAcknowledgement': {
            'analog': {'latchedSteeringAxis': value / 100, 'smoothedPedalState': -value / 100},
        },
    }


def test_timelines_reveal_decisions_at_their_recorded_browser_time():
    first = observation(2000, 10)
    settings = {'browser_start_ms': 1000, 'duration_seconds': 5, 'width': 420, 'height': 172}
    charts = FaggioVideoCharts([first, observation(2400, 30)], **settings)
    alternative = FaggioVideoCharts([first, observation(2400, 15)], **settings)

    def render(timeline, now):
        canvas = np.empty((172, 1260, 3), np.uint8)
        timeline.draw(canvas, [(0, 0), (420, 0), (840, 0)], browser_ms=now)
        return canvas

    before = render(charts, 2399.9)
    np.testing.assert_array_equal(before, render(alternative, 2399.9))
    current = render(charts, 2400)
    comparison = render(alternative, 2400)
    for left in (0, 420, 840):
        assert not np.array_equal(current[:, left:left + 420], comparison[:, left:left + 420])
    np.testing.assert_array_equal(before, render(charts, 2399.9))
