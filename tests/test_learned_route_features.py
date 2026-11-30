"""A partial or altered tool delivery cannot silently execute or fetch weights."""

import pytest

from scripts.pilot.learned_route_features import available, validate_assets, verify_pairs


def test_sharp_masked_overlay_cannot_spend_the_world_feature_quota():
    cv2=pytest.importorskip('cv2');np=pytest.importorskip('numpy')
    from scripts.pilot.learned_route_features import extract_masked_sift
    rng=np.random.default_rng(42)
    rgb=rng.integers(0,256,(600,1000),dtype=np.uint8)
    # High contrast excluded area versus weaker texture in the observed world.
    rgb[420:]=rng.integers(100,145,(180,1000),dtype=np.uint8)
    mask=np.zeros_like(rgb);mask[430:]=255
    before=rgb.copy()
    old,_=cv2.SIFT_create(nfeatures=1024,contrastThreshold=.0066667,edgeThreshold=10).detectAndCompute(rgb,mask)
    points,descriptors=extract_masked_sift(rgb,mask,1024)
    assert len(points)>max(40,len(old)*4)
    assert len(points)<=1024 and descriptors.shape==(len(points),128)
    assert all(mask[round(point.pt[1]),round(point.pt[0])]>0 for point in points)
    np.testing.assert_array_equal(rgb,before)


def test_invalid_matching_device_and_budget_fail_before_importing_optional_runtime(tmp_path):
    from scripts.pilot.learned_route_features import extract_and_match,load_matcher
    with pytest.raises(ValueError,match='feature_budget'):
        extract_and_match(tmp_path,tmp_path,tmp_path/'db',None,None,None,max_features=True)
    with pytest.raises(ValueError,match='matching_device'):
        load_matcher(tmp_path,device='other')


@pytest.mark.parametrize('value', [True, False, 0, -0.1, 1.01, float('nan'), float('inf'), 10**500, '0.15', None])
def test_invalid_memory_fraction_fails_before_loading_model(tmp_path, value):
    from scripts.pilot.learned_route_features import extract_and_match,load_matcher
    with pytest.raises(ValueError,match='memory_fraction'):
        extract_and_match(tmp_path,tmp_path,tmp_path/'db',None,None,None,memory_fraction=value)
    with pytest.raises(ValueError,match='memory_fraction'):
        load_matcher(tmp_path,memory_fraction=value)


@pytest.mark.parametrize(('device','fraction'), [('cuda',.15),('cuda',.65),('cpu',.15)])
def test_loader_applies_selected_gpu_cap_before_constructing_model(tmp_path, monkeypatch, device, fraction):
    import sys
    from types import SimpleNamespace
    from scripts.pilot import learned_route_features as learned
    calls=[]
    model=SimpleNamespace(confidence_thresholds=object())
    model.eval=lambda:model
    model.load_state_dict=lambda *_args,**_kwargs:calls.append('weights')
    model.to=lambda target:calls.append(('device',target))
    def construct(**_kwargs):calls.append('construct');return model
    module=SimpleNamespace(LightGlue=construct)
    monkeypatch.setattr(learned,'validate_assets',lambda root:(root,root/'model.pth'))
    monkeypatch.setattr(learned.importlib.util,'spec_from_file_location',lambda *args:SimpleNamespace(loader=SimpleNamespace(exec_module=lambda _:None)))
    monkeypatch.setattr(learned.importlib.util,'module_from_spec',lambda _:module)
    monkeypatch.setitem(sys.modules,'torch',SimpleNamespace(
        cuda=SimpleNamespace(is_available=lambda:True,set_per_process_memory_fraction=lambda value:calls.append(('cap',value))),
        set_num_threads=lambda _:None,manual_seed=lambda _:None,load=lambda *args,**kwargs:{}))
    assert learned.load_matcher(tmp_path,memory_fraction=fraction,device=device) is model
    assert ('cap',fraction) in calls if device=='cuda' else not any(isinstance(c,tuple) and c[0]=='cap' for c in calls)
    if device=='cuda':assert calls.index(('cap',fraction)) < calls.index('construct')
    assert calls[-1]==('device',device)


def test_loader_does_not_construct_model_when_gpu_cap_is_rejected(tmp_path, monkeypatch):
    import sys
    from types import SimpleNamespace
    from scripts.pilot import learned_route_features as learned
    monkeypatch.setattr(learned,'validate_assets',lambda root:(root,root/'model.pth'))
    def refuse(_value):raise RuntimeError('allocator_cap_unavailable')
    monkeypatch.setitem(sys.modules,'torch',SimpleNamespace(cuda=SimpleNamespace(
        is_available=lambda:True,set_per_process_memory_fraction=refuse),
        set_num_threads=lambda _:None,manual_seed=lambda _:None))
    monkeypatch.setattr(learned.importlib.util,'spec_from_file_location',lambda *args:pytest.fail('model must not load'))
    with pytest.raises(RuntimeError,match='allocator_cap_unavailable'):
        learned.load_matcher(tmp_path,memory_fraction=.15,device='cuda')


@pytest.mark.parametrize(('device','fraction','expected'), [('cuda',.15,.15),('cuda',.65,.65),('cpu',.15,None)])
def test_feature_receipt_reports_actual_allocator_fraction(tmp_path, monkeypatch, device, fraction, expected):
    import contextlib
    import json
    import sys
    from types import SimpleNamespace
    np=pytest.importorskip('numpy'); cv2=pytest.importorskip('cv2')
    from scripts.pilot import learned_route_features as learned
    seen=[]
    class Tensor:
        def __init__(self, value):self.value=value
        def __getitem__(self, key):return Tensor(self.value[key])
        def to(self, _device):return self
        def cpu(self):return self
        def numpy(self):return self.value
    matcher=lambda data:{'matches':[Tensor(np.empty((0,2),dtype='uint32'))]}
    def load(root, *, memory_fraction, device):
        seen.append((memory_fraction,device));return matcher
    monkeypatch.setattr(learned,'load_matcher',load)
    monkeypatch.setattr(learned,'verify_pairs',lambda *args,**kwargs:None)
    monkeypatch.setattr(learned,'extract_masked_sift',lambda *args:(
        [SimpleNamespace(pt=(2.,2.),size=1.,angle=0.) for _ in range(15)],np.ones((15,128),dtype='float32')))
    monkeypatch.setattr(cv2,'imread',lambda *args:np.ones((8,8),dtype='uint8'))
    class Database:
        def __enter__(self):return self
        def __exit__(self,*args):pass
        def close(self):pass
        def read_all_images(self):return [SimpleNamespace(name=f'{i:08}.png',image_id=i+1) for i in range(10)]
        def write_keypoints(self,*args):pass
        def write_descriptors(self,*args):pass
        def write_matches(self,*args):pass
    monkeypatch.setitem(sys.modules,'pycolmap',SimpleNamespace(Database=SimpleNamespace(open=lambda _:Database()),
        import_images=lambda *args,**kwargs:None,CameraMode=SimpleNamespace(SINGLE=1),
        FeatureDescriptors=lambda *args:None,FeatureExtractorType=SimpleNamespace(SIFT=1)))
    monkeypatch.setitem(sys.modules,'torch',SimpleNamespace(__version__='fake',from_numpy=Tensor,
        inference_mode=contextlib.nullcontext,cuda=SimpleNamespace(empty_cache=lambda:None)))
    report=learned.extract_and_match(tmp_path,tmp_path,tmp_path/'db',None,None,lambda:None,
                                    device=device,memory_fraction=fraction,max_features=1024)
    assert seen==[(fraction,device)]
    assert report['gpu_memory_fraction']==expected
    assert json.loads((tmp_path/'features.json').read_text())['gpu_memory_fraction']==expected


def test_missing_optional_delivery_is_detected_without_importing_torch(tmp_path):
    assert not available(tmp_path)
    with pytest.raises(RuntimeError, match='weights_mismatch'):
        validate_assets(tmp_path)


def test_damaged_checkpoint_is_refused_before_source_execution(tmp_path):
    tools = tmp_path / '.local-pilot/reconstruction-tools'
    script = tools / 'lightglue/lightglue/lightglue.py'
    script.parent.mkdir(parents=True)
    script.write_text('raise AssertionError("must never run")')
    weights = tools / 'lightglue-models/hub/checkpoints/sift_lightglue_v0-1_arxiv.pth'
    weights.parent.mkdir(parents=True)
    weights.write_bytes(b'not-an-official-checkpoint')
    assert available(tmp_path)
    with pytest.raises(RuntimeError, match='weights_mismatch'):
        validate_assets(tmp_path)


def test_native_pair_verifier_receives_supported_parallelism_and_cancellation(tmp_path, monkeypatch):
    import sys
    from types import SimpleNamespace

    token = object()
    calls = []

    def native_contract(database, pair_file, *, options, cancellation_token):
        # The real COLMAP boundary rejects nested parallel RANSAC before work.
        if options.ransac.num_threads != 1:
            raise ValueError('Parallel RANSAC is not supported inside multi-threaded matching')
        assert cancellation_token is token
        assert options.filter_stationary_matches is True
        calls.append((database, pair_file))

    monkeypatch.setitem(sys.modules, 'pycolmap', SimpleNamespace(
        TwoViewGeometryOptions=lambda: SimpleNamespace(ransac=SimpleNamespace(num_threads=4)),
        verify_matches=native_contract))
    verify_pairs(tmp_path / 'database.db', tmp_path / 'pairs.txt', token,filter_stationary=True)
    assert calls == [(tmp_path / 'database.db', tmp_path / 'pairs.txt')]
