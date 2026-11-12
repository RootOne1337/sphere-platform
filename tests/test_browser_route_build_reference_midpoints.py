"""Source binding and observation identity for measured midpoint views."""

import hashlib
from types import SimpleNamespace

import numpy as np
import pytest

from scripts.pilot.browser_route_lab.build_reference_midpoints import (
    _unique_observations,
    _verify_source_packets,
    select_midpoints,
)


def test_midpoint_uses_source_time_between_measured_frames():
    source = (0, 4, 7)
    timestamps = (0, 1, 2, 7, 10, 12, 18, 20)
    assert select_midpoints(source, timestamps, [1, 0]) == {3: (0, 1), 5: (1, 2)}


@pytest.mark.parametrize('left_views', [[], [0, 0], [-1], [2], [0, 1]])
def test_rejects_invalid_or_missing_intermediate_pairs(left_views):
    with pytest.raises(ValueError):
        select_midpoints((0, 2, 3), (0, 2, 4, 6), left_views)


def test_native_id_conflicts_and_colliding_pixels_are_excluded():
    groups = {
        1: [(10, np.array([10.1, 10.1]), 1.), (11, np.array([10.2, 10.2]), 2.)],
        2: [(20, np.array([20., 20.]), 1.), (21, np.array([22., 20.]), 2.)],
        3: [(30, np.array([30.1, 30.1]), 2.)],
        4: [(40, np.array([30.2, 30.2]), 1.)],
        5: [(50, np.array([50.1, 50.1]), .5)],
    }
    matches, conflicts = _unique_observations(groups)
    assert conflicts == 1
    assert [(native, row) for native, row, _, _ in matches] == [(5, 50), (1, 10)]


def test_window_packet_has_to_match_the_bound_parent_video(tmp_path):
    source = tmp_path / 'video.h264'
    packets = (b'opening', b'window', b'next')
    source.write_bytes(b''.join(packets))
    parent = dict(
        frames=[dict(bytes=len(packet), key=index < 2, timestampUs=index * 40000)
                for index, packet in enumerate(packets)],
        videoSha256=hashlib.sha256(source.read_bytes()).hexdigest(),
    )
    window = SimpleNamespace(first=1, last=2)
    frames = [dict(bytes=len(packet), key=index == 0, relative_ticks_90k=index * 3600,
                   sha256=hashlib.sha256(packet).hexdigest())
              for index, packet in enumerate(packets[1:])]
    capture = SimpleNamespace(frames=frames)
    _verify_source_packets(source, parent, window, capture)
    frames[1]['sha256'] = hashlib.sha256(b'fake').hexdigest()
    with pytest.raises(ValueError, match='packet does not match'):
        _verify_source_packets(source, parent, window, capture)
