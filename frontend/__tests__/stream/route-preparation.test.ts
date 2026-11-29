import {cameraMotionRequiresReview,prepareRoute,preparationError,preparationQuotaReached,resourceFindingsDetail,routeCoverageLabel,routeReadinessIssue} from '@/src/features/stream/routePreparation';

test('reports the saved commit refusal without presenting it as current RAM',()=>{
  const issue=routeReadinessIssue({phase:'failed',error:'resource_guard',resource_findings:['commit_headroom_low']},{phase:'not_prepared'});
  expect(issue).toContain('виртуальной памяти Windows (commit)');
  expect(issue).toContain('не текущий замер');
});
test('resource details safely handle absent, repeated, unknown, and malformed values',()=>{
  expect(resourceFindingsDetail(undefined)).toBe('');
  expect(resourceFindingsDetail([])).toBe('');
  const detail=resourceFindingsDetail(['commit_headroom_low','commit_headroom_low','__proto__','private-code']);
  expect(detail.match(/виртуальной памяти Windows \(commit\)/g)).toHaveLength(1);
  expect(detail).toContain('Не все причины');
  expect(detail).not.toContain('private-code');
  expect(detail).not.toContain('__proto__');
  expect(resourceFindingsDetail({code:'commit_headroom_low'})).toContain('не удалось расшифровать');
});
import {reconstructionRequest,ReconstructionResponseError} from '@/src/features/stream/reconstructionClient';
jest.mock('@/src/features/stream/reconstructionClient',()=>({...jest.requireActual('@/src/features/stream/reconstructionClient'),reconstructionRequest:jest.fn()}));

const job={id:'a'.repeat(32),key:'b'.repeat(64)},scope='c'.repeat(32),clip='d'.repeat(32);
beforeEach(()=>{sessionStorage.clear();jest.clearAllMocks();Object.defineProperty(crypto,'randomUUID',{configurable:true,value:()=> 'eeeeeeee-eeee-eeee-eeee-eeeeeeeeeeee'});});

test('an already attempted reconstruction explains the failure instead of requesting another preparation',()=>{
  const source={phase:'sparse_complete',sparse_available:true,quality:{registered:88,selected:99,coverage:88/99,points:11188,mean_reprojection_px:1.14}};
  const issue=routeReadinessIssue(source,{phase:'failed',error:'route_camera_motion_requires_review'});
  expect(issue).toContain('Автоматическая подготовка остановлена');expect(issue).toContain('88 из 99');
  expect(issue).not.toMatch(/Сначала подготовьте/);
  expect(routeReadinessIssue(source,{phase:'preparing'})).toContain('обрабатывается автоматически');
  expect(routeReadinessIssue(source,{phase:'ready'})).toBeNull();
});

test('unknown preparation outcome is reconciled with the same intent',async()=>{
  jest.mocked(reconstructionRequest).mockRejectedValueOnce(Error('network_result_unknown'))
    .mockResolvedValueOnce({json:async()=>({phase:'ready'})} as Response);
  await expect(prepareRoute(job,scope,clip)).rejects.toThrow('network_result_unknown');
  await expect(prepareRoute(job,scope,clip)).resolves.toEqual({phase:'ready'});
  const calls=jest.mocked(reconstructionRequest).mock.calls;
  expect(calls).toHaveLength(2);
  expect(JSON.parse(String(calls[0][2]?.body))).toEqual(JSON.parse(String(calls[1][2]?.body)));
  expect(sessionStorage.length).toBe(0);
});

test('preparing retained geometry binds the optional alternative and keeps an unknown outcome idempotent',async()=>{
  jest.mocked(reconstructionRequest).mockRejectedValueOnce(Error('lost_response'))
    .mockResolvedValueOnce({json:async()=>({phase:'features'})} as Response);
  await expect(prepareRoute(job,scope,clip,'retained-173')).rejects.toThrow('lost_response');
  await prepareRoute(job,scope,clip,'retained-173');
  const calls=jest.mocked(reconstructionRequest).mock.calls;
  expect(calls.map(call=>call[0])).toEqual([`/jobs/${job.id}/navigation/prepare`,`/jobs/${job.id}/navigation/prepare`]);
  const body=JSON.parse(String(calls[0][2]?.body));
  expect(body).toEqual({id:'e'.repeat(32),alternativeId:'retained-173'});
  expect(JSON.parse(String(calls[1][2]?.body))).toEqual(body);
  expect(sessionStorage.length).toBe(1);
});

test('preparation intents are isolated by job and geometry source, while legacy payload stays unchanged',async()=>{
  let count=0;Object.defineProperty(crypto,'randomUUID',{configurable:true,value:()=> `${++count}`.padStart(32,'0')});
  jest.mocked(reconstructionRequest).mockResolvedValue({json:async()=>({phase:'features'})} as Response);
  await prepareRoute(job,scope,clip);await prepareRoute(job,scope,clip,'retained-173');
  await prepareRoute({...job,id:'f'.repeat(32)},scope,clip,'retained-173');
  const bodies=jest.mocked(reconstructionRequest).mock.calls.map(call=>JSON.parse(String(call[2]?.body)));
  expect(Object.keys(bodies[0])).toEqual(['id']);
  expect(new Set(bodies.map(body=>body.id)).size).toBe(3);
  expect(sessionStorage.length).toBe(3);
});

test.each(['../model','retained/173','A'.repeat(49),''])('invalid geometry source %s never reaches the processor',async alternative=>{
  await expect(prepareRoute(job,scope,clip,alternative)).rejects.toThrow('route_geometry_source_invalid');
  expect(reconstructionRequest).not.toHaveBeenCalled();expect(sessionStorage.length).toBe(0);
});

test('a confirmed memory refusal is not presented as an unknown execution',()=>{
  expect(preparationError(new ReconstructionResponseError(409,'resource_guard'))).toMatch(/Ресурсная проверка запроса/);
  expect(preparationError(Error('network_result_unknown'))).toMatch(/Ответ не подтверждён/);
});

test('a historical reconstruction refusal does not claim RAM is low now or grant a ready map',()=>{
  const source={phase:'failed',error:'resource_guard'};
  const issue=routeReadinessIssue(source,{phase:'not_prepared'});
  expect(issue).toContain('Подготовка выбранной попытки');
  expect(issue).not.toMatch(/предыдущ|прежний/);
  expect(issue).toContain('не текущий замер свободной ОЗУ');
  expect(issue).toContain('Карта управления этой попытки не создана');
  expect(routeReadinessIssue(source,{phase:'ready'})).toBeNull();
});

test('partial source coverage displays measured ranges without claiming interpolated cameras',()=>{
  expect(routeCoverageLabel({cameras:54,landmarks:1236,camera_trace_only:true,last_seconds:28.258,
    source_coverage:{recording_start_seconds:0,recording_end_seconds:33.258,uncovered_start_seconds:0,uncovered_end_seconds:5,endpoints_observed:false},
    map_support:{all_reference_neighborhoods_supported:true,unobserved_intervals:[{start_seconds:10.807,end_seconds:12.341}]}}))
    .toBe('54 восстановленных ракурсов · карта до 28.26 с из 33.26 с записи · разрывы: 10.81–12.34 с');
  expect(routeCoverageLabel(undefined)).toBeNull();
});
test('only the worker confirmed quota rejection blocks another attempt',()=>{
  expect(preparationQuotaReached(new ReconstructionResponseError(409,'route_preparation_attempt_quota'))).toBe(true);
  expect(preparationQuotaReached(new ReconstructionResponseError(500,'route_preparation_attempt_quota'))).toBe(false);
  expect(preparationError(new ReconstructionResponseError(500,'route_preparation_attempt_quota'))).toMatch(/Ответ не подтверждён/);
});
test('manual preparation mirrors the stricter temporal gate even without a summary warning',()=>{
  expect(cameraMotionRequiresReview({warning:null,rapid_reversals:1,speed_outliers:0})).toBe(true);
  expect(cameraMotionRequiresReview({warning:null,rapid_reversals:0,speed_outliers:1})).toBe(true);
  expect(cameraMotionRequiresReview({warning:null,rapid_reversals:0,speed_outliers:0})).toBe(false);
});
