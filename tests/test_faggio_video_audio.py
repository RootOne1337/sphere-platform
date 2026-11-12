from fractions import Fraction

import av
import numpy as np

from scripts.pilot.browser_route_lab.render_faggio_video import CLOCK, VIDEO_RATE, SilentAacTrack


def test_silent_aac_preserves_an_irregular_video_timeline(tmp_path):
    output = tmp_path / 'report.mp4'
    timestamps = [0, 3147, 8118, 12863, 17033]
    end = timestamps[-1] * CLOCK + Fraction(1, VIDEO_RATE)
    with av.open(str(output), 'w', options={'movflags': '+faststart'}) as target:
        video = target.add_stream('libx264', rate=VIDEO_RATE)
        video.width, video.height, video.pix_fmt = 64, 64, 'yuv420p'
        video.codec_context.time_base = CLOCK
        audio = SilentAacTrack(target)
        for pts in timestamps:
            frame = av.VideoFrame.from_ndarray(np.zeros((64, 64, 3), dtype=np.uint8), format='bgr24')
            frame.pts, frame.time_base = pts, CLOCK
            for packet in video.encode(frame):
                target.mux(packet)
            audio.write_until(pts * CLOCK)
        for packet in video.encode():
            target.mux(packet)
        audio.write_until(end, final=True)

    with av.open(str(output)) as source:
        assert [frame.pts * frame.time_base for frame in source.decode(video=0)] == [t * CLOCK for t in timestamps]
    with av.open(str(output)) as source:
        stream = source.streams.audio[0]
        assert stream.codec_context.name == 'aac'
        assert stream.start_time == 0
        assert stream.duration == round(end * stream.rate)
        frames = list(source.decode(stream))
        assert sum(frame.samples for frame in frames) >= stream.duration
        assert all(not np.any(frame.to_ndarray()) for frame in frames)
