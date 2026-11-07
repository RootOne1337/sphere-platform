import hashlib
import io

import pytest
from PIL import Image

from scripts.pilot.check_vehicle_async_assist import AssistMailbox


def test_mailbox_caps_frames_and_fences_time_and_session():
    now = 1.
    mailbox = AssistMailbox(clock=lambda: now)
    original = ('session-1', 'epoch-1', 'map')
    replacement = ('session-2', 'epoch-2', 'map')

    def jpeg(shade):
        data = io.BytesIO()
        Image.new('L', (960, 540), color=shade).save(data, format='JPEG')
        raw = data.getvalue()
        return hashlib.sha256(raw).hexdigest(), raw

    mailbox.start(original, deadline=5.)
    frames = {sequence: jpeg(sequence * 15) for sequence in range(1, 7)}
    for sequence, (digest, raw) in frames.items():
        mailbox.put(original, sequence, digest, raw)

    count, size, evicted = mailbox.counts()
    assert (count, evicted) == (4, 2)
    assert size == sum(len(raw) for _, raw in list(frames.values())[-4:])
    assert mailbox.snapshot(original, after=3, before=6) == tuple((i, frames[i][0]) for i in (4, 5))
    frozen = mailbox.freeze(original, after=3, before=6)
    assert tuple((row.sequence, row.jpeg) for row in mailbox.consume(frozen)) == tuple(
        (i, frames[i][1]) for i in (4, 5))
    mailbox.start(original, deadline=5.)
    with pytest.raises(ValueError, match='assist_sequence_not_increasing'):
        mailbox.put(original, 3, *frames[3])

    now += mailbox.max_age
    assert not mailbox.snapshot(original, after=0, before=20)
    assert not mailbox.consume(frozen)
    with pytest.raises(ValueError, match='assist_repeated_jpeg'):
        mailbox.put(original, 7, *frames[6])
    mailbox.start(replacement, deadline=2.)
    with pytest.raises(ValueError, match='assist_session_not_bound'):
        mailbox.put(original, 7, *jpeg(110))
    mailbox.put(replacement, 1, *frames[1])
    assert mailbox.snapshot(replacement, after=0, before=2) == ((1, frames[1][0]),)
    other = mailbox.freeze(replacement, after=0, before=2)
    mailbox.start(original, deadline=4.)
    assert not mailbox.consume(other)
    mailbox.start(replacement, deadline=2.)
    now = 2.
    assert not mailbox.snapshot(replacement, after=0, before=2)
    with pytest.raises(ValueError, match='assist_session_not_bound'):
        mailbox.put(replacement, 2, *frames[2])

    mailbox.stop()
    assert mailbox.counts() == (0, 0, 0)
