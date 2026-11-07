"""A duplicate video must not inflate independent repeat-pass evidence."""
import hashlib
import json
from types import SimpleNamespace

import pytest

from scripts.pilot.check_route_full_replay import query_provenance,observation_timing
from scripts.pilot.check_vehicle_http_replay import browser_segment_frames, browser_tape_frames


def test_observation_expires_at_browser_cutoff():
    assert not observation_timing(10., 10.1, 10.249)['queryExpired']
    assert observation_timing(10., 10.1, 10.25)['queryExpired']


def capture(tmp_path, name, *, identity, video=b'original', geometry=(1920,1080)):
    root=tmp_path/name;root.mkdir();(root/'video.h264').write_bytes(video)
    (root/'manifest.json').write_text(identity)
    return SimpleNamespace(root=root,geometry=geometry,manifest={'id':identity})


def test_renamed_copied_video_keeps_reference_exclusion_and_is_not_independent(tmp_path):
    first=capture(tmp_path,'reference',identity='one')
    duplicate=capture(tmp_path,'renamed',identity='two')
    report,excluded=query_provenance(first,duplicate,[3,7,10])
    assert excluded=={3,7,10}
    assert report['relation']=='same_video_heldout'
    assert report['distinctCaptureFiles'] is False
    assert report['independentGameplayConfirmed'] is False


def test_other_video_uses_all_query_indices_but_does_not_invent_same_route_truth(tmp_path):
    first=capture(tmp_path,'reference',identity='one')
    other=capture(tmp_path,'other',identity='two',video=b'other recording')
    report,excluded=query_provenance(first,other,[3,7,10])
    assert excluded==set()
    assert report['distinctCaptureFiles'] is True
    assert report['sameRouteVerified'] is False
    assert report['independentGameplayConfirmed'] is False


def test_reused_capture_id_or_stretched_query_cannot_be_compared_silently(tmp_path):
    first=capture(tmp_path,'reference',identity='one')
    edited=capture(tmp_path,'edited',identity='one',video=b'changed')
    with pytest.raises(ValueError,match='capture_id_reused'):
        query_provenance(first,edited,[3])
    portrait=capture(tmp_path,'portrait',identity='two',video=b'portrait',geometry=(1080,1920))
    with pytest.raises(ValueError,match='aspect_mismatch'):
        query_provenance(first,portrait,[3])


def test_a_fast_http_reply_cannot_hide_an_expired_encoded_query():
    timing=observation_timing(10.,10.1,10.3)
    assert timing['replyMs']==pytest.approx(200)
    assert timing['queryAgeMs']==pytest.approx(300)
    assert timing['queryExpired'] is True
    with pytest.raises(ValueError,match='clock_invalid'):
        observation_timing(10.,9.9,10.1)


def test_a_late_presentation_cannot_hide_an_expired_source_frame():
    timing = observation_timing(10.08, 10.12, 10.25, scheduled_at=10.)
    assert timing['presentationLagMs'] == pytest.approx(80)
    assert timing['queryAgeMs'] == pytest.approx(170)
    assert timing['queryExpired'] is False
    assert timing['sourceAgeMs'] == pytest.approx(250)
    assert timing['sourceExpired'] is True
    with pytest.raises(ValueError, match='clock_invalid'):
        observation_timing(10., 10.1, 10.2, scheduled_at=10.05)


@pytest.mark.parametrize('fault', [None, 'sha', 'timestamp', 'remux'])
def test_browser_tape_binds_exact_bytes_and_source_timestamp(tmp_path, fault):
    video_sha, mp4_sha = '1' * 64, '2' * 64
    source = SimpleNamespace(geometry=(1920, 1080), frames=[{'index': 3, 'relative_ticks_90k': 3030}],
                             originals={'manifest.json': b'manifest', 'frames.jsonl': b'journal'})
    jpeg = b'\xff\xd8\xff\xd9'
    tape = dict(schema='sphere-recorded-browser-jpeg-tape-v1', physicalActions=0,
                capture='playback_video_frame_callback', realWebRTC=False, geometry=list(source.geometry),
                mp4Sha256=mp4_sha, rows=[dict(ticks90k=3030, bytes=len(jpeg),
                                              sha256=hashlib.sha256(jpeg).hexdigest())])
    remux = dict(schema='sphere-lossless-mp4-export-v1', reencoded=False, frames=1,
                 source_video_sha256=video_sha, mp4_sha256=mp4_sha,
                 source_manifest_sha256=hashlib.sha256(source.originals['manifest.json']).hexdigest(),
                 source_frames_sha256=hashlib.sha256(source.originals['frames.jsonl']).hexdigest(),
                 pixels_identical=True, original_timestamps_preserved=True)
    if fault == 'sha':
        tape['rows'][0]['sha256'] = '0' * 64
    if fault == 'timestamp':
        tape['rows'][0]['ticks90k'] = 3031
    if fault == 'remux':
        remux['source_video_sha256'] = '3' * 64
    (tmp_path / '3030.jpg').write_bytes(jpeg)
    (tmp_path / 'result.json').write_text(json.dumps(tape))
    receipt = tmp_path / 'remux.json'
    receipt.write_text(json.dumps(remux))
    if fault:
        with pytest.raises(ValueError, match='vehicle_replay_browser_tape_'):
            browser_tape_frames(tmp_path, receipt, source, video_sha)
    else:
        assert list(browser_tape_frames(tmp_path, receipt, source, video_sha)) == [(source.frames[0], jpeg)]


@pytest.mark.parametrize('second_tick', [12000, 6000, 3000])
def test_browser_segments_share_original_clock_and_reject_overlap(tmp_path, second_tick):
    video_sha, mp4_sha = '1' * 64, '2' * 64
    frames = [{'index': i, 'relative_ticks_90k': ticks}
              for i, ticks in enumerate((3000, 6000, 12000))]
    source = SimpleNamespace(geometry=(1920, 1080), frames=frames,
                             originals={'manifest.json': b'manifest', 'frames.jsonl': b'journal'})
    remux = dict(schema='sphere-lossless-mp4-export-v1', reencoded=False, frames=len(frames),
                 source_video_sha256=video_sha, mp4_sha256=mp4_sha,
                 source_manifest_sha256=hashlib.sha256(source.originals['manifest.json']).hexdigest(),
                 source_frames_sha256=hashlib.sha256(source.originals['frames.jsonl']).hexdigest(),
                 pixels_identical=True, original_timestamps_preserved=True)
    receipt = tmp_path / 'remux.json'
    receipt.write_text(json.dumps(remux))
    windows = []
    jpeg = b'\xff\xd8\xff\xd9'
    for window, ticks in enumerate((6000, second_tick)):
        directory = tmp_path / str(window)
        directory.mkdir()
        (directory / f'{ticks}.jpg').write_bytes(jpeg)
        tape = dict(schema='sphere-recorded-browser-jpeg-tape-v1', physicalActions=0,
                    capture='playback_video_frame_callback', realWebRTC=False,
                    geometry=list(source.geometry), mp4Sha256=mp4_sha,
                    rows=[dict(ticks90k=ticks, bytes=len(jpeg), sha256=hashlib.sha256(jpeg).hexdigest())])
        (directory / 'result.json').write_text(json.dumps(tape))
        windows.append(directory)
    if second_tick == 12000:
        assert list(browser_segment_frames(windows, receipt, source, video_sha)) == [(frames[1], jpeg), (frames[2], jpeg)]
    else:
        with pytest.raises(ValueError, match='vehicle_replay_browser_segment_order'):
            browser_segment_frames(windows, receipt, source, video_sha)
