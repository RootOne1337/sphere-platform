"""Visible provenance for game evidence, without changing the source frames.

A saved screenshot has a file timestamp. Older videos have an approximate
wall time obtained from the file end and the *decoded* frame timestamp.
Only an explicitly supplied capture clock may label a live frame. Android
uptime and host epoch seconds have different origins.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from numbers import Real

import cv2
import numpy as np


def _seconds(value):
    if isinstance(value, bool) or not isinstance(value, Real) or not math.isfinite(value):
        raise ValueError("invalid_time")
    return float(value)


def _clock(epoch, offset_minutes):
    if type(offset_minutes) is not int or abs(offset_minutes) > 14 * 60:
        raise ValueError("invalid_offset")
    offset = timezone(timedelta(minutes=offset_minutes))
    try:
        stamp = datetime.fromtimestamp(_seconds(epoch), tz=offset)
    except (OSError, OverflowError) as err:
        raise ValueError("invalid_epoch") from err
    return (
        stamp.strftime("%d.%m.%Y %H:%M:%S")
        + " UTC"
        + stamp.strftime("%z")[:3]
        + ":"
        + stamp.strftime("%z")[3:]
    )


@dataclass(frozen=True)
class Caption:
    source: str
    time: str

    def append(self, bgr):
        """Add two rows below the preview rather than covering game controls."""
        if (
            not isinstance(bgr, np.ndarray)
            or bgr.dtype != np.uint8
            or bgr.ndim != 3
            or bgr.shape[2] != 3
            or bgr.shape[0] == 0
        ):
            raise ValueError("bad_frame")
        w = bgr.shape[1]
        if w < 254:
            raise ValueError("narrow_preview")
        lines = (self.source, self.time)
        if any(not t or len(t) > 80 or not t.isascii() or not t.isprintable() for t in lines):
            raise ValueError("invalid_caption")
        widths = [cv2.getTextSize(t, cv2.FONT_HERSHEY_SIMPLEX, 1, 1)[0][0] for t in lines]
        scale = min(0.65, (w - 18) / max(widths))
        if scale < 0.305:
            raise ValueError("narrow_preview")
        pitch = math.ceil(22 * scale + 9)
        panel = np.full((2 * pitch + 4, w, 3), (32, 27, 22), np.uint8)
        for i, t in enumerate(lines):
            cv2.putText(
                panel,
                t,
                (8, (i + 1) * pitch - 3),
                cv2.FONT_HERSHEY_SIMPLEX,
                scale,
                (186, 220, 250) if i == 0 else (238, 242, 242),
                1,
                cv2.LINE_AA,
            )
        return np.vstack((bgr, panel))


def saved(label, *, mtime, offset_minutes):
    """Report the time of writing, without asserting a capture time."""
    return Caption(f"{label}  /  PNG saved", _clock(mtime, offset_minutes))


def movie(label, *, mtime, offset_minutes, frame_seconds, duration, started_at=None):
    """Use a frame position relative to the beginning of the media stream."""
    frame = _seconds(frame_seconds)
    if frame < 0:
        raise ValueError("invalid_frame_time")
    if duration is not None:
        length = _seconds(duration)
        if length <= 0 or frame > length:
            raise ValueError("invalid_duration")
    first = f"{label}  /  MP4 +{frame:.2f}s"
    if started_at is not None:
        return Caption(first, _clock(_seconds(started_at) + frame, offset_minutes))
    if duration is None:
        return Caption(first, "Wall time unknown")
    return Caption(first, "~" + _clock(_seconds(mtime) - length + frame, offset_minutes))
