"""The real-video HTTP acceptance tool cannot overwrite or repeat an intent."""
import pytest
from scripts.pilot import check_route_first_run as first_run


def test_first_run_proof_covers_the_fused_engine_and_native_reference_policy():
    # A result produced before a solver/track/export policy edit cannot serve
    # as first-run evidence for that edited implementation.
    assert {
        'scripts/pilot/route_fused_recovery.py',
        'scripts/pilot/route_native_track_policy.py',
        'scripts/pilot/route_intrinsics_prior.py',
        'scripts/pilot/route_native_landmarks.py',
    } <= set(first_run.RECIPE)
    assert len(first_run.RECIPE) == len(set(first_run.RECIPE))


def test_first_run_receipt_distinguishes_default_and_experimental_recipes(monkeypatch):
    monkeypatch.delenv('SPHERE_EXPERIMENTAL_FUSED_RECOVERY', raising=False)
    assert first_run.recipe_options() == {'experimental_fused_recovery': False}
    monkeypatch.setenv('SPHERE_EXPERIMENTAL_FUSED_RECOVERY', '1')
    assert first_run.recipe_options() == {'experimental_fused_recovery': True}
    monkeypatch.setenv('SPHERE_EXPERIMENTAL_FUSED_RECOVERY', 'true')
    assert first_run.recipe_options() == {'experimental_fused_recovery': False}


def setup_scope(tmp_path,monkeypatch):
    monkeypatch.setattr(first_run,'ROOT',tmp_path)
    monkeypatch.setattr(first_run,'collect',lambda _:pytest.fail('preflight must precede resource work'))
    worker=tmp_path/'worker.exe';worker.touch()
    pilot=tmp_path/'.local-pilot';pilot.mkdir()
    return worker,pilot


def test_existing_first_run_result_is_never_reused_or_overwritten(tmp_path,monkeypatch):
    worker,pilot=setup_scope(tmp_path,monkeypatch)
    output=pilot/'saved';output.mkdir();(output/'intent.json').write_bytes(b'preserved')
    with pytest.raises(ValueError,match='first_run_exclusive_local_scope'):
        first_run.run(tmp_path/'source',output,worker)
    assert (output/'intent.json').read_bytes()==b'preserved'


def test_output_outside_local_pilot_is_refused_before_directory_creation(tmp_path,monkeypatch):
    worker,_=setup_scope(tmp_path,monkeypatch);output=tmp_path/'outside'
    with pytest.raises(ValueError,match='first_run_exclusive_local_scope'):
        first_run.run(tmp_path/'source',output,worker)
    assert not output.exists()


def test_partial_capture_does_not_start_a_server_or_create_an_intent(tmp_path,monkeypatch):
    worker,pilot=setup_scope(tmp_path,monkeypatch)
    source=tmp_path/'source';source.mkdir();(source/'video.h264').write_bytes(b'partial')
    output=pilot/'attempt'
    with pytest.raises(ValueError,match='first_run_source_files'):
        first_run.run(source,output,worker)
    assert not output.exists() and (source/'video.h264').read_bytes()==b'partial'


@pytest.mark.parametrize('worker_exiting', [False, True])
def test_quality_rejection_is_preserved_instead_of_becoming_cancelled(tmp_path, worker_exiting):
    from types import SimpleNamespace
    job=tmp_path/'job';job.mkdir();(job/'state.json').write_text('{"phase":"sparse_complete"}')
    navigation=job/'navigation';navigation.mkdir()
    state=b'{"phase":"rejected","error":"route_map_has_unobserved_sections"}'
    (navigation/'state.json').write_bytes(state)
    jobs=SimpleNamespace(navigation=SimpleNamespace(current=lambda _:navigation,preparing=lambda _:worker_exiting))
    first_run.stop_unfinished(jobs,job)
    assert not (job/'CANCEL').exists() and not (navigation/'CANCEL').exists()
    assert (navigation/'state.json').read_bytes()==state


def test_only_owned_unfinished_tasks_receive_cooperative_cancellation(tmp_path):
    from types import SimpleNamespace
    job=tmp_path/'job';job.mkdir();(job/'state.json').write_text('{"phase":"features"}')
    jobs=SimpleNamespace(navigation=SimpleNamespace(current=lambda _:None))
    first_run.stop_unfinished(jobs,job)
    assert (job/'CANCEL').is_file()


@pytest.mark.parametrize(('phase', 'navigation', 'failed'), [
    ('sparse_complete', {'phase': 'pending_auto_prepare'}, False),
    ('sparse_complete', {'phase': 'not_prepared', 'error': None}, False),
    ('sparse_complete', {'phase': 'not_prepared', 'error': 'resource_guard'}, True),
    ('partial_scene', {'phase': 'not_prepared'}, True),
    ('sparse_complete', {'phase': 'rejected', 'error': 'route_map_has_unobserved_sections'}, True),
])
def test_first_run_distinguishes_pending_preparation_from_terminal_refusal(phase, navigation, failed):
    assert first_run.preparation_failed({'phase': phase, 'navigation': navigation}) is failed
