import {reconstructionRequest,ReconstructionResponseError,type NavigationState,type ReconstructionJob,type ReconstructionState} from './reconstructionClient';

const idPattern=/^[0-9a-f]{32}$/;
const alternativePattern=/^[a-z0-9][a-z0-9-]{0,47}$/;
const terminal=new Set(['ready','failed','rejected','cancelled']);
const phaseLabels:Record<string,string>={not_prepared:'не подготовлена',pending_auto_prepare:'ожидается подготовка',preparing:'подготовка',features:'поиск ориентиров',awaiting_qualification:'проверка узнавания',ready:'готова к проверке',failed:'ошибка подготовки',rejected:'не прошла проверку',cancelled:'отменена'};
const errorLabels:Record<string,string>={route_preparation_interrupted:'обработка прервалась при остановке сервиса',route_preparation_not_started:'автоматический запуск не подтверждён',route_camera_motion_requires_review:'траекторию камеры нужно проверить',camera_intrinsics_degenerate:'некорректные параметры восстановленной камеры',route_preparation_attempt_quota:'исчерпан лимит попыток подготовки этой сцены',route_map_has_unobserved_sections:'не хватает ориентиров на части пути',resource_guard:'ресурсная проверка этой попытки не пройдена; это не текущий замер ОЗУ'};
Object.assign(errorLabels,{sparse_receipt_invalid:'не подтверждена квитанция геометрии',sparse_source_changed:'файлы геометрии изменились после подготовки',sparse_source_missing_or_symlink:'файлы геометрии недоступны или перемещены',sparse_quality_gate_failed:'камеры не прошли проверку качества'});
errorLabels.route_feature_runtime_mismatch='ориентиры подготовлены другой версией обработчика; подготовьте их заново из сохранённой записи';
errorLabels.route_alternative_native_missing='для этой схемы ещё не подключены сохранённые измерения камер и ориентиров';
errorLabels.route_reference_lk_unqualified='карта построена; проверка узнавания новых кадров ещё не подтверждена';
errorLabels.route_reference_lk_invalid='измерения карты или их привязка не прошли проверку';
for(const code of ['route_alternative_native_binding','route_alternative_native_changed','route_alternative_native_layout','route_alternative_native_evidence','route_alternative_geometry_not_admitted'])errorLabels[code]='исходные измерения выбранной схемы не прошли проверку';
for(const code of ['route_preparation_source_changed','route_preparation_intent_source_changed'])errorLabels[code]='привязка карты к выбранной геометрии изменилась';
export const navigationPhaseLabel=(phase:string|null|undefined)=>phase?(phaseLabels[phase]??'состояние уточняется'):'не прочитана';
export const navigationErrorLabel=(code:string)=>errorLabels[code]??'причину можно проверить в диагностике';
const resourceFindingLabels:Record<string,string>={commit_headroom_low:'не хватило запаса выделенной виртуальной памяти Windows (commit)',ram_headroom_low:'не хватило доступной физической ОЗУ',disk_headroom_low:'не хватило свободного места на диске',memory_measurement_unavailable:'замер ОЗУ недоступен',commit_measurement_unavailable:'замер commit недоступен',disk_measurement_unavailable:'замер свободного места недоступен',volume_health_unavailable:'проверка тома недоступна',volume_not_ready:'том не готов',unsupported_host:'платформа не поддерживается'};
/** Saved reason codes are evidence from the attempt, never a current measurement. */
export function resourceFindingsDetail(codes:unknown):string {
  if(codes==null)return '';
  if(!Array.isArray(codes))return ' Причину ресурсной проверки не удалось расшифровать.';
  const labels:string[]=[];let unknown=codes.length>32;
  for(const code of codes.slice(0,32)){
    if(typeof code==='string'&&Object.prototype.hasOwnProperty.call(resourceFindingLabels,code)){
      const label=resourceFindingLabels[code];if(!labels.includes(label))labels.push(label);
    }else unknown=true;
  }
  return `${labels.length?` Во время обработки зафиксировано: ${labels.join('; ')}.`:''}${unknown?' Не все причины ресурсной проверки удалось расшифровать.':''}`;
}
export function routeReadinessIssue(source:ReconstructionState|null,assets:NavigationState|null):string|null {
  if(assets?.phase==='ready')return null;
  if(!assets)return 'Проверяем состояние обработки выбранной записи…';
  if(assets.phase==='awaiting_qualification')return 'Карта построена. Проверка узнавания новых кадров ещё не подтверждена; движение не запускается.';
  if(['pending_auto_prepare','preparing','features'].includes(assets.phase))return 'Запись обрабатывается автоматически. Карта ориентиров ещё строится.';
  if(source?.phase==='failed'&&source.error==='resource_guard'){
    return `Подготовка выбранной попытки остановлена ресурсной проверкой.${resourceFindingsDetail(source.resource_findings)} Это сохранённый результат проверки, а не текущий замер свободной ОЗУ или commit. Карта управления этой попытки не создана. Если схема сохранена, она доступна для просмотра. Исходное видео сохранено. Откройте «Библиотека», чтобы проверить или подготовить отдельную попытку.`;
  }
  const quality=source?.quality,coverage=quality?` Восстановлено ${quality.registered} из ${quality.selected} ракурсов.`:'';
  if(assets.error==='route_camera_motion_requires_review'||cameraMotionRequiresReview(source?.camera_motion))return `Автоматическая подготовка остановлена: восстановленная траектория содержит подозрительные скачки.${coverage} Исходное видео сохранено; требуется восстановление геометрии, а не повторное нажатие подготовки.`;
  if(assets.error)return `Карта не готова: ${navigationErrorLabel(assets.error)}.${coverage} Исходное видео сохранено.`;
  if(source&&!source.dense_available&&!source.sparse_available)return 'Восстановление камер ещё не завершено или завершилось ошибкой. Проверьте состояние обработки записи.';
  return 'Для записи ещё не запущена подготовка ориентиров.';
}
export function routeCoverageLabel(summary:NavigationState['summary']):string|null {
  if(!summary)return null;
  const coverage=summary.source_coverage,last=summary.last_seconds;
  const finite=(v:unknown):v is number=>typeof v==='number'&&Number.isFinite(v)&&v>=0&&v<=600;
  const parts:string[]=[];
  if(Number.isInteger(summary.cameras)&&summary.cameras>0)parts.push(`${summary.cameras} восстановленных ракурсов`);
  if(finite(last)&&finite(coverage?.recording_end_seconds))parts.push(`карта до ${last.toFixed(2)} с из ${coverage.recording_end_seconds.toFixed(2)} с записи`);
  const gaps=summary.map_support?.unobserved_intervals?.filter(g=>finite(g.start_seconds)&&finite(g.end_seconds)&&g.end_seconds>g.start_seconds)??[];
  if(gaps.length)parts.push(`разрывы: ${gaps.slice(0,3).map(g=>`${g.start_seconds.toFixed(2)}–${g.end_seconds.toFixed(2)} с`).join(', ')}${gaps.length>3?'…':''}`);
  return parts.length?parts.join(' · '):null;
}
/** Preparation rejects even one temporal reversal; mirror that stricter gate. */
export function cameraMotionRequiresReview(motion:{warning:string|null;rapid_reversals?:number;speed_outliers?:number}|null|undefined):boolean {
  return !!motion&&(!!motion.warning||(motion.rapid_reversals??0)>0||(motion.speed_outliers??0)>0);
}
/** A confirmed quota rejection cannot be fixed by submitting another intent. */
export const preparationQuotaReached=(error:unknown)=>error instanceof ReconstructionResponseError&&error.status===409&&error.message==='route_preparation_attempt_quota';

/** A shared idempotent preparation intent for the scene and direction views. */
export async function prepareRoute(job:ReconstructionJob,scope:string,clip:string,alternativeId?:string):Promise<NavigationState> {
  if(!idPattern.test(scope)||!idPattern.test(clip)||!idPattern.test(job.id))throw Error('route_recording_identity_invalid');
  if(alternativeId!==undefined&&!alternativePattern.test(alternativeId))throw Error('route_geometry_source_invalid');
  const key=`sphere-reconstruction-${scope}-${clip}:route-intent:${job.id}:${alternativeId??'primary'}`;
  const saved=sessionStorage.getItem(key);
  const id=saved&&idPattern.test(saved)?saved:crypto.randomUUID().replaceAll('-','');
  sessionStorage.setItem(key,id);
  const result=await(await reconstructionRequest(`/jobs/${job.id}/navigation/prepare`,job,
    {method:'POST',body:JSON.stringify(alternativeId===undefined?{id}:{id,alternativeId})})).json() as NavigationState;
  if(terminal.has(result.phase)&&sessionStorage.getItem(key)===id)sessionStorage.removeItem(key);
  return result;
}

export function preparationError(error:unknown):string {
  if(error instanceof ReconstructionResponseError) {
    if(error.message==='resource_guard')return 'Ресурсная проверка запроса не пройдена: подготовка не началась. Причиной могут быть ОЗУ, commit, место или недоступное измерение. Исходная запись и сохранённые результаты не изменены.';
    if(error.message==='route_camera_recovery_required')return 'Сохранённая модель пропустила часть записи. Повторный экспорт не восстановит камеры; откройте восстановление из исходного видео.';
    if(preparationQuotaReached(error))return 'Исчерпан лимит попыток для этой сцены. Повторные запуски не исправят ошибку траектории; откройте «Библиотека» для диагностики.';
    if(error.message==='route_camera_motion_requires_review')return 'Траектория камер требует проверки. Откройте «Библиотека»: карта для направления пока не подготовлена.';
    if(error.message==='camera_intrinsics_degenerate')return 'Расчёт дал некорректные параметры камеры. Откройте «Библиотека»; исходная запись сохранена.';
    if(error.message==='one_active_job_only'||error.message==='route_workspace_busy')return 'Другая обработка ещё выполняется. Дождитесь её завершения.';
    if(error.message==='surface_completed_source_required'||error.message==='job_file_unavailable')return 'Камеры и исходная сцена ещё не прошли проверку. Откройте «Библиотека» и проверьте причину.';
    if(error.message==='route_alternative_native_missing')return 'Схема сохранена, но обработчик ещё не подключил её исходные измерения. Повторная запись видео не требуется.';
    if(error.message in errorLabels&&(error.message.startsWith('route_alternative_')||error.message.startsWith('route_reference_lk_')||error.message.startsWith('route_preparation_')&&error.message.endsWith('source_changed')))return navigationErrorLabel(error.message);
  }
  return 'Ответ не подтверждён. Проверьте состояние этого же задания; повторного запуска нет.';
}
