"""The HTTP replay harness keeps teach frames out of held-out queries."""
import hashlib
import json
from types import SimpleNamespace

import pytest

from scripts.pilot import check_route_control_replay as replay


@pytest.mark.parametrize('kind',['outside','existing','unknown_case','too_long'])
def test_invalid_scope_stops_before_resource_work_or_recording_reads(tmp_path,monkeypatch,kind):
    monkeypatch.setattr(replay,'ROOT',tmp_path)
    monkeypatch.setattr(replay,'collect',lambda _:pytest.fail('scope must be checked first'))
    output=tmp_path/'.local-pilot'/'run';output.parent.mkdir()
    options={}
    if kind=='outside':output=tmp_path/'outside'
    if kind=='existing':output.mkdir();(output/'intent.json').write_text('preserved')
    if kind=='unknown_case':options['cases']=('arbitrary_input',)
    if kind=='too_long':options['seconds']=600
    with pytest.raises(ValueError,match='scope_or_quota'):
        replay.run(tmp_path/'source',tmp_path/'query',output,**options)
    if kind=='existing':assert (output/'intent.json').read_text()=='preserved'
    else:assert not output.exists()


@pytest.mark.parametrize('video,relation,error',[
    (b'teach-video','same_video_heldout','control_replay_insufficient_queries'),
    (b'different-video','different_video_unlabelled','query_frame_reached_encoder'),
])
def test_control_replay_filters_reference_frames_by_video_bytes(tmp_path,monkeypatch,video,relation,error):
    from motor_worker import browser_teach
    from motor_worker.route_localization import SparseRoute

    pilot=tmp_path/'.local-pilot'
    source=pilot/'source'
    query=pilot/'query'
    output=pilot/'output'
    active='a'*32
    nav=source/'navigation'/active
    nav.mkdir(parents=True)
    (nav.parent/'active.json').write_text(json.dumps({'id':active}))
    (nav/'receipt.json').write_text(json.dumps({'sha256':'b'*64}))
    (nav/'state.json').write_text(json.dumps({'phase':'ready'}))

    def capture(root,identity,data):
        root.mkdir()
        manifest=json.dumps({'id':identity}).encode()
        (root/'manifest.json').write_bytes(manifest)
        (root/'video.h264').write_bytes(data)
        return SimpleNamespace(root=root,manifest={'id':identity},geometry=(1920,1080),
                               originals={'manifest.json':manifest})

    reference=capture(source/'input','teach',b'teach-video')
    query_capture=capture(query,'different-id',video)
    route=SimpleNamespace(source_capture_sha256=hashlib.sha256(reference.originals['manifest.json']).hexdigest(),
                          source_frame_indices=(3,))

    class EncoderSentinel:
        def to_ndarray(self, *, format):
            raise ValueError('query_frame_reached_encoder')

    repo=replay.ROOT
    digest=replay.digest

    def fixture_digest(path):
        if path.is_relative_to(pilot):
            return digest(path)
        return digest(repo/path.relative_to(tmp_path))

    monkeypatch.setattr(replay,'ROOT',tmp_path)
    monkeypatch.setattr(replay,'digest',fixture_digest)
    monkeypatch.setattr(replay,'collect',lambda _:None)
    monkeypatch.setattr(replay,'evaluate',lambda *_args,**_kwargs:[])
    monkeypatch.setattr(replay,'snapshot',lambda *_args:None)
    monkeypatch.setattr(SparseRoute,'load',lambda *_args,**_kwargs:route)
    captures={reference.root:reference,query:query_capture}
    monkeypatch.setattr(browser_teach,'validate_browser',captures.__getitem__)
    monkeypatch.setattr(browser_teach,'decoded_browser',lambda _:[({'relative_ticks_90k':90000,'index':3},EncoderSentinel())])

    with pytest.raises(ValueError,match=error):
        replay.run(source,query,output,cases=('baseline',),seconds=5)
    provenance=json.loads((output/'intent.json').read_bytes())['query']
    assert provenance['relation']==relation
    assert provenance['queryVideoSha256']==hashlib.sha256(video).hexdigest()
    assert provenance['independentGameplayConfirmed'] is False
