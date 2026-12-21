# Changelog

This file preserves recorded changes and historical release notes for
**Sphere Platform**. It is incomplete for later work; consult Git history and
the [documentation catalogue](docs/README.md) for changes not listed here.
The layout draws on [Keep a Changelog](https://keepachangelog.com/en/1.0.0/);
version headings alone do not establish that an artifact was released or deployed.

## 2026-12-21 · Sphere Navigation 0.22.0

- Preserved the [offline laboratory](labs/navigation/README.md), recorded measurements and
  [experiment register](labs/navigation/records/INDEX.md). The platform and Android versions are unchanged.
- Added [offline evidence checks](scripts/check_navigation_evidence.py) for paired visual searches,
  replay of Android recordings, completed journeys and the night tracking failure.
- Documented [publication, verification and retention](docs/operations/NAVIGATION-LAB.md).
  Autonomous travel in the live Android client remains unverified.

---

## [Unreleased] — updated 2026-09-28 (PR #19)

This section is a snapshot updated on the stated date, not a complete inventory
of later commits, a live installation status, or proof of a production deployment
or OTA publication. Claims below about deployment and outstanding work are scoped
to their recorded observations. See the [recorded state](docs/operations/CURRENT-STATE.md)
for separate source, artifact, catalog, installed-device, and runtime evidence.

- AUD-152: monitoring source no longer fabricates CPU/RAM trends or health for
  unprobed components. Unavailable data is labelled explicitly and failed
  metrics collection degrades the page. Backend monitoring tests (52), frontend
  tests (41 suites / 306 tests), type-check and Ruff passed locally; GitHub CI
  passed at `b562864`. This has not been deployed. [Evidence and gaps](docs/audits/2026-09-28/INFRASTRUCTURE-MONITORING-TRUTHFUL-TELEMETRY.md).
- Documentation now distinguishes Android source `1.2.34/10234` from the
  private `1.2.34-dev/10234` canary artifact, OTA catalog publication and
  versions actually reported by devices. Operator-visible video on one remote
  browser canary is recorded, without claiming route attribution, FPS or fleet
  acceptance. [Current state](docs/operations/CURRENT-STATE.md) · [Canary record](docs/audits/2026-09-27/TUNA-REMOTE-STREAM-CANARY.md).
- Frontend dependency remediation: Next.js and `eslint-config-next` are pinned
  to `15.5.26`, PostCSS to `8.5.28`, and the lockfile resolves Handlebars to
  `4.7.9`. Local frontend `npm audit` reports zero findings; Jest and type-check
  pass. PR CI passed on `5c9e56c`, including Linux standalone entrypoint check;
  Preview deploy was skipped. This remains source-only until deployment is
  independently confirmed. The local Windows build still reports a standalone
  tracing copy warning; details and advisory scope are in the
  [dependency security report](docs/audits/2026-09-28/FRONTEND-DEPENDENCY-SECURITY.md).
  GitHub's push response separately reported 145 Dependabot alerts on default
  branch `main`; this frontend-only branch audit does not clear them.

### Historical audit entries recorded 2026-09-24

The entries below preserve their original audit-time facts and candidate
versions. They are not the current installed APK, active OTA catalog, or
production rollout status.

Изменения находятся в draft PR; это не опубликованный production release.
Полный перечень предыдущих audit fixes, доказательства и residual risks:
[audit report](docs/audits/2026-09-05/AUDIT-REPORT.md).

- AUD-167: backend now recognizes both legal Annex-B H.264 start-code lengths in
  Sphere wire frames and preserves the wire keyframe flag for queue priority.
  Before the fix, a reproducible stale 3-byte IDR was classified as `UNKNOWN` and
  evicted by the 200 ms queue policy; after the fix, 83 focused backend stream
  regressions pass. This source fix is not deployed, and the exact remote packet
  prefix has not been captured, so remote video acceptance remains open.
  [Evidence and residual risk](docs/audits/2026-09-24/H264-ANNEXB-QUEUE-CLASSIFICATION.md).

- AUD-165: APK checks for updates at app startup and on the first authenticated
  management connection per service lifetime, with network constraints, unique
  WorkManager work, retry backoff and up to two minutes of jitter. The existing
  six-hour check remains the fallback. Candidate version is 1.2.19-dev / 10219;
  it is not published to either the common OTA channel or a remote fleet. Both
  Android flavor suites pass (639 tests each; one enterprise skip).
  [OTA reliability architecture and acceptance gates](docs/architecture/ANDROID-OTA-RELIABILITY.md).

- AUD-166: the OTA catalog/artifact directory no longer defaults to ephemeral
  `/tmp`; local pilot and production use a project-scoped persistent Docker volume,
  while full development points to its mounted update directory. Compose
  regressions first failed because the effective local/production configurations
  omitted the path and persistent mount, then passed after the fix. This survives
  backend container recreation in the same Compose project; it does not yet provide
  a transactional multi-replica catalog or an independent off-host artifact mirror.
  [OTA reliability architecture](docs/architecture/ANDROID-OTA-RELIABILITY.md).

- AUD-162: terminal `401` from Android device-token refresh no longer falls
  back to the rejected access token. The APK durably clears only the rejected
  credential pair, preserves device ID, clone binding and management routes, and
  lets the existing enrollment guard issue a fresh registration. Network errors
  and `5xx` keep the transient fallback. The regression first failed against the
  old behavior, then passed for `401`, policy/ingress `403`, and a failed local
  preference commit. Candidate version is 1.2.14 / 10214; remote rollout is not claimed.
  [Live evidence and remaining stream boundary](docs/audits/2026-09-24/REMOTE-RECONNECT-INCIDENT.md).

### Audit / documentation

- AUD-161: the Android ImageReader callback could discard the first screen buffer
  while `VirtualDisplay` was being created because capture was marked active only
  after creation returned. A stationary first screen could then leave a viewer with
  codec configuration but no picture slices. Capture is now active before display
  creation, stale-session checks remain in place, and startup failures release the
  partially initialized capture. The regression is reproduced before the fix and
  passes in both Android flavors. APK version is 1.2.13-dev / 10213; no signed APK,
  OTA publication, or remote-device acceptance is claimed yet.
  [Evidence and residual risk](docs/audits/2026-09-23/ANDROID-INITIAL-FRAME-RACE.md).

- AUD-160: `UPDATE_CONFIG` can now atomically set a primary and fallback management
  route, then reconnect only that agent after its command-completion receipt has had
  750 ms to enter the WebSocket queue. An explicit route change bypasses the ordinary
  five-second reconnect debounce; unchanged routes do not tear down a live session.
  This enables a single-device ingress A/B without changing the fleet-wide discovery
  document. APK candidate version is 1.2.12-dev / 10212; build, OTA publication, and
  remote acceptance remain separate gates.
  [Evidence and residual risk](docs/audits/2026-09-23/REMOTE-INGRESS-FAILOVER.md).

- AUD-145 / F32-34: clone identity v2 for x86 emulators now requires the VM serial
  and fails closed when it is missing; it does not fall back to cloneable MAC/Android ID
  or request root. Backend upgrades the legacy registration
  once, splits later clones idempotently, and rejects stale v1 re-registration;
  APK persists the new binding only after server acknowledgment. Android unit suites
  and focused backend tests passed locally. A 32-clone PostgreSQL regression is
  added but still requires CI; APK 1.2.11-dev / 10211 is a local package/signature
  verified candidate only. Backend-first pilot rollout, remote serial uniqueness,
  and first decoded stream frame remain unverified.
  [Evidence and residual risks](docs/audits/2026-09-20/CLONE-BINDING-V2.md).

- AUD-144 / F32-33: OTA body transfers now get one bounded retry after an I/O
  interruption, with an HTTP/1.1 fallback and partial-file truncation before retry.
  APK digest validation remains mandatory before install. New recovery tests first
  reproduced failure before the fix, then passed for dev and enterprise flavors.
  Candidate version is 1.2.10 / 10210 so installed 1.2.9 agents can receive it;
  both local debug flavors and CI APK build passed, and all PR checks passed on
  `2cb4a9d`; debug artifacts are not a published OTA catalog entry or remote rollout.
  TLS/provider reachability and delivery to the 20 remote clones remain unaccepted.
  [Evidence and limits](docs/audits/2026-09-20/OTA-TRANSPORT-RETRY.md).

- F32-28: добавлен явно включаемый super_admin канал доставки одного APK старым
  копиям с истёкшим access и потерянным refresh. Подписанное разрешение ограничено
  устройством, организацией, digest и одним часом; не открывает командный канал.
  70 регрессий прошли, оба локальных canary обновлены до 1.2.9 через OTA.
  Отдельная приёмка удалённой группы ещё требуется.

- APK 1.2.9: перед командным подключением проверяет привязку виртуальной карты
  и повторно регистрирует скопированную identity; credentials и binding сохраняются
  атомарно. Изменение модели/Android ID не меняет уже выбранную VM-привязку.
  Сборка-кандидат требует backend с поддержкой instance_binding; доставка и
  удалённая приёмка фиксируются в F32-28.

- F32-28: подтверждено слияние 20 удалённых копий APK в один device_id с
  непрерывным вытеснением WS и отсутствием видеокадров. Backend разделяет
  регистрацию по шаблону и instance_binding, сохраняя одну старую карточку;
  добавлены API и конкурентные PostgreSQL/RLS регрессии. Native rollout пока
  не завершён; [доказательства и ограничения](docs/audits/2026-09-20/CLONE-IDENTITY.md).

- Исправлен выбор главной страницы GitHub: служебный `.github/README.md`
  перекрывал корневой README. Guide переименован; readme API до fix возвращал
  `.github/README.md`, после — `README.md`. Главная расширена до обзора продукта:
  карта системы, компоненты, связь/OTA APK, жизненный цикл заданий, веб/видео,
  первый запуск, readiness, каталог и FAQ. Исторические вводные Android/Web/
  architecture guides отделены от актуальной приёмки.

- Переработан вход в репозиторий: SVG-обложка, README с подтверждённым состоянием,
  каталог документации, roadmap, support и правила актуальности. Обновлены формы
  bugs/performance/docs/features/questions, PR template, CODEOWNERS и политики
  участия/безопасности. Удалены фиктивные контакты, версии поддержки и SLA;
  исправлены команды первого запуска. Открытые Fleet32 gaps сохранены явно.


- [Fleet32 preflight](docs/audits/2026-09-20/FLEET32-PREFLIGHT.md): 27 prioritized
  operational findings and acceptance gaps across backend, database, Android,
  streaming/UI, VPN and deployment. Seven isolated backend probes reproduce open
  defects; the active browser decoder is exercised with a stalled codec double.
  Retained diagnostic sources, sanitized evidence, fix contracts and 32/64 load
  gates are included. This checkpoint changes no runtime code and claims no fleet
  capacity or eight-hour pass.

### Security / runtime

- AUD-143 / F32-32: отдельный Redis runtime probe воспроизвёл OOM (`exit 137`,
  `OOMKilled=true`) при одновременных SET/AOF rewrite/BGSAVE на потолке 1536 MiB.
  Source Compose поднят до 2048 MiB при прежнем dataset 512 MiB; regression требует
  4× baseline. Три CI probes прошли AOF rewrite, BGSAVE и restart без OOM; 6,531–
  6,532 keys и marker сохранились. Observed cgroup peaks — 1.49, 1.84 и 2.00 GiB
  (один достиг потолка).
  Это не доказывает spare headroom для streams; pilot rollout ещё не выполнялся.
  [Evidence, причина и остаточные риски](docs/audits/2026-09-20/REDIS-PERSISTENCE-HEADROOM.md).

- AUD-139 / F32-09: разделён Redis dataset budget 512 MiB и container budget
  1536 MiB. До fix воспроизведён OOM; после пройдены eviction, RDB/AOF, persistence
  и restart на изолированном Redis. Pilot limit обновлён без restart. Запас при
  production pressure и профиль на 32 устройствах ещё не приняты.
  [Evidence и ограничения](docs/audits/2026-09-20/REDIS-MEMORY.md).

- AUD-138 / F32-06: ограничены decode queue и работа активного H264 decoder;
  stale callbacks закрываются, перегрузка/ошибка восстанавливает синхронизацию.
  Frontend `9924eb1` установлен: два живых потока вернулись после restart backend
  без F5, capture освобождён после просмотра. Это не приёмка 32 viewers.
  [Regression и native evidence](docs/audits/2026-09-20/DECODER-RECOVERY.md).


- AUD-137 / F32-01/25: watchdog discovers overdue work under runtime RLS and
  persists timeout stop intent for ASSIGNED/RUNNING instead of releasing the
  device on a timer. Only undispatched QUEUED expires locally. Durable cancellation
  is retried by the dispatcher; a terminal cancelled APK receipt records TIMEOUT
  once, successful completion wins, and unknown outcome retains the execution fence.
  Handle missing-start RUNNING, filter healthy rows before locks, bound discovery
  and tenant transactions. Expose nullable timeout_requested_at and a pending
  deadline label in the UI. Four before failures; 22 new runtime/migration and
  all 239 frontend tests pass. Source only; coordinated APK/native rollout required.
  [Evidence, migration/grant and residual risks](docs/audits/2026-09-20/WATCHDOG-STOP-RECOVERY.md).

- AUD-136 / F32-25: discover scheduled work under a non-owner RLS role and commit
  each firing in its own tenant-bound transaction. Roll back child/receipt/cancel
  writes on failure, retain committed identity after lost responses and process
  other schedules independently. Defer online-only firing on missing/failed Redis,
  batch presence reads, repair the conflict SQL expression and advance skipped
  interval slots into the future. Runtime tick relies on SQL task delivery.
  Seven pre-fix failures; 86 related tests pass, including terminated PostgreSQL
  connection, SQL timeout, commit failure, competing workers and two tenants.
  Source only; migration/grant and native rollout remain required.
  [Evidence and limits](docs/audits/2026-09-20/SCHEDULER-RUNTIME.md).

- AUD-135 / F32-25: restore task assignment and persisted cancellation under
  non-owner RLS through explicitly granted UUID discovery and tenant-bound sessions.
  Always register the worker, refresh Redis/publisher dependencies each tick,
  rotate bounded pages past offline devices and cap assignment sends/SQL discovery.
  Remove obsolete startup Redis KEYS/requeue recovery; PostgreSQL owns intent.
  Three pre-fix failures; 101 related tests pass, including two tenants/workers,
  lost commit/transport replies, real SQL timeout and offline-first pagination.
  Source only; migration/grant and native rollout required. Scheduler RLS is addressed by AUD-136.
  [Evidence, rollout and limits](docs/audits/2026-09-20/TASK-DISPATCH-RLS.md).

- AUD-134: persist nested pipeline waiting/deadline and release parent execution
  slots atomically with child identity. Wake only actionable parents, retain the
  same child across replacement/commit-ACK loss, support WAITING pause/cancel and
  preserve deadlines. Record wait_resumed separately and include waiting in step
  duration. Roll back failed handler SQL before reloading the generation fence.
  Baseline starvation and five regressions failed before the fix; 87 related
  tests and the original ten-parent probe pass. Source only; compound loop/parallel,
  global quotas and native fleet acceptance remain open.
  [Evidence, migration and limits](docs/audits/2026-09-20/PIPELINE-NESTED-WAIT.md).

- AUD-133 / F32-25: restore pipeline startup, cancellation and lease renewal under
  non-owner RLS roles. Explicitly granted, bounded ID discovery is followed by
  tenant-bound sessions for claims, steps, recovery and heartbeat. Preserve
  generation fencing and register committed claims before the next tenant's SQL.
  Three baseline failures precede 76 passing related tests, including actual
  non-owner worker OS kill, two-tenant pool reuse and migration ACL/data checks.
  Source only; runtime grants, other workers and native acceptance remain open.
  [Evidence, affected files and rollout](docs/audits/2026-09-20/PIPELINE-RLS.md).

- AUD-132: persist batch targets, pinned script version, stable Task IDs and
  wave cursor before HTTP 202. Admit one due wave per batch with atomic SQL
  receipts/progress, cancellation fencing and bounded startup polling. Retain
  saved delay after lost commit ACK; scoped RLS processing uses an explicitly
  granted due-ID lookup. Actual worker OS-kill and migration tests pass.
  [Evidence, rollout and limits](docs/audits/2026-09-20/BATCH-RECOVERY.md).
  Source only; separate pipeline RLS bootstrap defect F32-25 is addressed by
  AUD-133 above. Native acceptance remains open.

- AUD-131: persist pipeline owner/generation leases and atomic step/child checkpoints.
  Recover safe waits using the same child identity, preserve deadlines, fence stale
  workers and pause unconfirmed external effects for review instead of blind replay.
  Wire executor shutdown and expose recovery state in orchestration UI. Five SQL
  baseline failures plus one missing-shutdown-hook failure precede 120 related
  backend tests; 234 frontend tests pass. Includes actual isolated worker OS kill.
  Source only; nested capacity, durable batch and native fleet acceptance remain open.
  [Evidence, migration and residual risks](docs/audits/2026-09-20/PIPELINE-RECOVERY.md).

- AUD-130: bound pipeline claims to free executor slots, serialize concurrent polls
  and fence admission during stop. Nine baseline failures precede ten passing real
  PostgreSQL regressions; three further one-slot-pool/idle-timeout tests verify the
  wait-transaction release introduced in AUD-129. Ten runs is a per-worker limit;
  cluster/device quotas, nested capacity and crash recovery remain open. Source only.
  [Evidence and residual risks](docs/audits/2026-09-20/PIPELINE-ADMISSION.md).

- AUD-129: persist task/pipeline cancellation before delivery, retry targeted stop
  after worker/network recovery, fence late EXECUTE_DAG in the Android journal,
  wait for native child/nested results and display cancellation pending in the UI.
  ASSIGNED/RUNNING stop now returns HTTP202, superseding AUD-128's temporary 503
  contract. Source only; native rollout and root-process termination remain gates.
  [Evidence and residual risks](docs/audits/2026-09-20/DURABLE-CANCELLATION.md).

- AUD-128 (historical, superseded by AUD-129): reject unavailable or unconfirmed RUNNING-task stop publication with
  HTTP503; preserve SQL state and device lock, bound the publish wait and avoid
  automatic retries. Eight before failures precede 26 passing related tests.
  Successful publication is still not physical stop confirmation; durable cancel
  reconciliation remains open. Source change only, not yet deployed.

- AUD-121: prefixed interactive RPC identities keep shell/logcat/reboot replies
  out of durable Task lookup without suppressing unknown-task warnings. Six
  failing real-service regressions precede the fix; 52 related tests pass.
  Installed eacf692: the same 12 native calls go from 12 false warnings to zero,
  while two 13-node DAGs preserve native results, database completion and APK PIDs.
  [Evidence and non-durable RPC limits](docs/audits/2026-09-05/INTERACTIVE-RESULT-IDENTITY.md).

- AUD-120: server-side task history search, filtering, pagination and whole-result
  status counts replace the newest-100 slice. Active tasks and pipelines query
  real state; priority no longer invents a CRON origin, and the editor button
  opens the existing builder. 10 API/7 UI baseline failures; 81 backend/218 frontend
  tests pass. Deployed 03b161e: eight pages/190 tasks, old-task search, live pipeline
  appearance/removal and both APK command responses accepted.
  [Contract and residual risks](docs/audits/2026-09-05/TASK-HISTORY.md).

- AUD-119/124: APK1.2.7 keeps compact acknowledged receipts without consuming the
  pending-command buffer and clears retry/circuit debt after validated recovery.
  Failing capacity/ACK-write/repeated-outage regressions precede the fixes. Native
  migration512+2,048, two-device OTA, repeated network faults and six capture/stop
  cycles passed. [Release evidence](docs/audits/2026-09-05/ANDROID-RECONNECT-DEBT.md).
- AUD-122/123: scoped unhealthy-connector recovery with durable cooldown; browser
  exponential retry, normal-close recovery, silence deadline and timer cleanup.
  Actual browser streams return after scoped network faults. Independent ingress,
  a full night and fleet capacity remain open. [Matrix](docs/audits/2026-09-05/NETWORK-RECOVERY-NATIVE.md).

- AUD-114: retain Device Stream cards across online/offline transitions, expose
  connection status, hide stale video and preserve the operator's Start/Stop intent.
  Three baseline component cases fail; all 201 frontend tests and type checking pass.
  [Evidence](docs/audits/2026-09-05/STREAM-DEVICE-PRESENCE.md).

- AUD-113: prevent a healthy static screen from restarting capture every Redis
  request timeout. Use bounded Pub/Sub polling without disconnecting on idle;
  preserve recovery after actual socket loss. Real-service baseline reproduces
  unsolicited restart after 5 s; 212 related regressions pass after the fix.
  [Evidence](docs/audits/2026-09-05/STREAM-IDLE-RECOVERY.md).

- AUD-112: reproduce native APK SIGSEGV during image copy and concurrent capture
  teardown on both Androids. Serialize lifecycle, protect acquired-image lifetime,
  reject obsolete callbacks and always unlock the encoder canvas. Two baseline
  races fail; all four capture regressions and 560 full JVM tests now pass.
  Both owned Android 9 agents received 1.2.5 through OTA; 10 native capture
  cycles, screen motion, overlapping viewers and automatic stop preserve PIDs.
  Installed hashes match; no new crash records after OTA in the observed window.
  [Crash report](docs/audits/2026-09-05/ANDROID-CAPTURE-LIFECYCLE.md).

- AUD-111: route binary frames and viewer controls between workers, guard cleanup
  by session, recover subscriptions/capture and stop only after the last viewer.
  Four failing runtime scenarios now pass; 211 combined regressions. Native
  baseline: both viewers receive zero frames in 15 s despite live APK commands.
  [Transport and acceptance scope](docs/audits/2026-09-05/STREAM-VIDEO-ROUTING.md).

- AUD-110: bind the verified viewer tenant before PostgreSQL RLS lookup. A valid
  login previously failed to enter streaming on the restricted runtime role.
  Real PostgreSQL regression accepts own device and rejects foreign device.
  [Reproduction](docs/audits/2026-09-05/STREAM-VIEWER-RLS.md).

- AUD-109: bound every video queue by 50 frames and 8 MiB, including repeated
  keyframes; replace polling with Event wait and correct drop accounting.
  Critical-only baseline retained 200 frames; count/byte/oversize regressions pass.
  [Evidence and limits](docs/audits/2026-09-05/VIDEO-QUEUE-BOUNDS.md).

- AUD-108: route REST stream start/stop/keyframe through the live PubSub
  channel instead of a worker-local socket map. Preserve tenant/RBAC checks,
  reject unavailable transport with 503 and never queue interactive controls.
  Real Redis/HTTP regression: 18 cases, 206 combined tests pass; native baseline
  has 8 false offline replies in 24 requests. After scoped backend deployment,
  24/24 keyframe requests and real Android projection start/stop on both devices
  pass without manual permissions. OTA catalog/hash and old deployment preserved.
  Video/lifecycle routing remains open; APK stays 1.2.4.
- AUD-107: serialize concurrent OTA attempts, use unique staging files, cancel
  blocked HTTP calls, and remove partial/orphaned APKs after failure or process
  replacement. Real service regression: 9/9; full JVM: 556 tests in 41 suites.
  Both Androids self-install 1.2.4 / 10204 via the server (10.266 / 9.844 s to
  commands). Native truncated response now leaves no file; two acknowledged
  overlapping commands produce one download before replacement (10.453 s).
  Post-OTA reboot recovers in 21.094 s. Twelve final commands and both installed
  hashes pass; signed variants each pass 70 selected tests. LATEST advances to
  fdd26c5 after acceptance; previous 10203 release is retained.
- Native OTA acceptance: both Android 9 devices self-install published 1.2.3-dev
  from the authenticated server using their own su; no ADB install/manual UI,
  commands return in 6.641 / 10.125 s. Post-OTA reboot returns in 22.000 s.
  Preserve identities/cache; verify 12/12 commands, journals and APK hashes.
  Catalog/artifact survive backend replacement. LATEST advances to a1a40ff;
  periodic work is enqueued, but the full six-hour interval was not waited.
- AUD-106: preserve the public Host through the remote pilot gateway so managed
  OTA URLs do not point Android at localhost. Reproduce with actual Nginx on an
  isolated network, reload only the new gateway, and verify latest metadata
  through the real tunnel followed by 12/12 device commands.
- AUD-105: serve published APK artifacts to authenticated device JWTs from an
  operator-staged immutable store. Verify staged SHA/size before registration,
  reject missing/unpublished files and construct managed URLs on the current
  ingress host. Two failing baseline cases become 56 passing HTTP/runtime tests.
- AUD-104: retry OTA metadata HTTP/refresh failures instead of delaying for the
  next six-hour period, read the recovered route after refresh, propagate
  cancellation and skip stale versions. Nine regressions fail before; all 14
  worker cases and 547 full JVM tests pass. Version 10203 / 1.2.3 prepares the
  next candidate; complete server-to-APK delivery is still under acceptance.
- AUD-103 native acceptance: both Android 9 devices restart APK themselves after
  reboot (20.859 / 25.375 s to command); process kill recovers in 5.453 s. No
  host app launch, station watchdog disabled, IDs/cache retained, 12/12 commands
  and real logs pass. LATEST advances to 8d93e48 / 1.2.2-dev after acceptance.
  Full 533 JVM tests and all source CI checks pass; OTA remains unaccepted.
- AUD-103: add a native persisted Android recovery job independent of boot
  broadcasts and WorkManager rescheduling. A real Android 9 reboot left the
  enrolled APK absent/offline throughout 240 seconds with the Windows watchdog
  disabled. Preserve successors before service activation and retry scheduler
  failures; version advances to 10202 / 1.2.2.
  [Evidence and acceptance status](docs/audits/2026-09-05/ANDROID-BOOT-RECOVERY.md).

- AUD-102: prepare and verify this APK's `PROJECT_MEDIA` app-op through its own
  authorized root process before requesting a fresh capture token. Bound the root
  wait, keep it off the UI thread and retain normal consent when root is unavailable.
  Native Android 9 before-fix reproduces a blocking consent dialog; after-fix
  capture starts on both devices after an app-op reset, without a manual click.
  8 regressions, 523 full JVM tests and 37 tests per signed flavor pass. APK
  `ce26a9e`, version 10201 / 1.2.1-dev, is accepted on both pilot devices; ADB
  rollout is explicitly distinct from the still unverified OTA self-install.
  [Acceptance status and remaining OTA/streaming work](docs/audits/2026-09-05/ANDROID-UNATTENDED-CAPABILITIES.md).

- AUD-101: run Windows publisher/NAT tasks directly with `pythonw.exe` and suppress
  console creation in publisher child commands. Migrate only exact owned actions,
  comparing account SIDs. Both pilot tasks pass; 97 related tests pass, including
  native no-console probes. [Evidence](docs/audits/2026-09-05/WINDOWS-BACKGROUND-WINDOWS.md).

- AUD-100: read persistent APK log tails using byte offsets and one UTF-8 byte
  budget across rotations. Bound a request to 256 KiB and coordinate reads with
  the writer. Installed APK returned HTTP 200 with an empty tail from a 540035-byte
  UTF-8 fixture. Replace replica tests with the actual production tree:
  6 failures before, 10 tests pass after; full dev suite 515 passed. Signed APK
  `9618a57` is accepted on both pilot emulators: automatic in-place upgrade
  reconnect in 7.828/8.406 s, Unicode tail returns the marker and 100 lines,
  then 12/12 commands pass. Latest pilot artifact is updated after acceptance.
  [Evidence, rollout status and limits](docs/audits/2026-09-05/APK-UTF8-LOG-TAIL.md).

- AUD-99 follow-up: install a scoped Windows station watchdog for pilot indices
  0/1. Confirm missing NAT twice, persist a five-minute retry cooldown before any
  mutation, serialize repair across workers and reject shared VM networks.
  **56 tests pass** on Windows. Native scheduled recovery restores the second
  NAT automatically in 106.91 s; real APK command in 108.12 s after fault,
  then 12/12 commands with both APK PIDs and the first NAT preserved.
  [Acceptance, resource measurements and limits](docs/audits/2026-09-05/LDPLAYER-AUTOMATIC-RECOVERY.md).

- AUD-99: restore the second local LDPlayer's missing NAT service without
  reinstalling its APK. Add a scoped Windows diagnostic/repair tool and 15 tests;
  preserve other networks and verify process identity before repairing orphan DHCP.
  Both APKs now execute commands; a repeated fault recovers the second in 6.08 s
  after repair, then 12/12 commands pass. Automatic supervision follows above.
  [Evidence and runbook](docs/audits/2026-09-05/LDPLAYER-NAT-INCIDENT.md).

- AUD-98: device diagnostics in Sphere mode request the APK's persistent journal
  instead of a fixed logcat tag allowlist. Preserve the viewer response and full
  system logcat mode. Native output changed from two headers to 100 app log lines;
  three before failures and 17 passing tests. No APK update is required.
  [Evidence and limits](docs/audits/2026-09-05/DEVICE-DIAGNOSTICS-SOURCE.md).

- AUD-97: retry complete Redis subscriptions after a failed recovery attempt in
  device command and browser event listeners. Previously a first/partial subscribe
  failure could strand existing clients indefinitely. Six before failures; 77
  adjacent/regression tests pass. Native 30-second Redis outage recovered real
  commands with the same APK process and WebSocket session.
  [Evidence and limits](docs/audits/2026-09-05/REDIS-SUBSCRIPTION-RECOVERY.md).

- AUD-96: scoped host publisher automatically signs and publishes changed Quick
  Tunnel routes, renews near expiry and repairs the public mirror after failures.
  Journal/CAS and process locking preserve versions after request/response loss.
  Windows scheduled task on the new pilot passed native restart → publication →
  APK echo without manual config/reconnect; 50 publisher/signer tests pass.
  [Evidence and deployment limits](docs/audits/2026-09-05/AUTOMATIC-DISCOVERY-PUBLICATION.md).

- Native signed discovery acceptance on `f61cd5a` (final equivalent APK `0f1410e`): GitHub supplies a new
  route while the old connector/config mirror is unavailable; actual echo and
  return migration pass with the same PID/device identity and zero enrollments.
  Final APK install/hash, signed v7 cache and real echo were checked separately.
  Killing only its process recovered automatically to a real echo in 7.2 s,
  with the same identity/cache and zero new registrations.
  [Evidence](docs/audits/2026-09-05/SIGNED-DISCOVERY-NATIVE.md). Single emulator,
  temporary same-provider ingress; permanent fallback and multi-day renewal acceptance remain open.

- AUD-95 remains open: GitHub publication/freshness can delay address migration
  for several minutes. Remove the minute-query experiment after native acceptance
  did not demonstrate improvement; retain standard HTTP cache revalidation and
  signed durable routes. [Evidence and rollout gates](docs/audits/2026-09-05/DISCOVERY-CDN-FRESHNESS.md).

- AUD-94: mutable discovery GETs request HTTP cache revalidation. A real cached
  signed v1 hid published v2 in the failing before-case; 522 Android regressions
  pass after the fix. CDN propagation is still not an instantaneous SLA.
  [Evidence](docs/audits/2026-09-05/DISCOVERY-HTTP-CACHE.md).

- Android signed discovery (opt-in): up to three public HTTPS sources, fixed RSA
  signature verification, installation/version/freshness checks and AtomicFile
  cached routes/version floor. Initial enrollment can follow a newly signed route
  without baking the management URL. Add offline signer and cross-language vector.
  521 devDebug JVM tests and 21 signer tests pass. Permanent ingress and automated
  document renewal remain open. [Contract](docs/architecture/ANDROID-SIGNED-DISCOVERY.md).

- AUD-93: setup and background enrollment use the key bound to the selected
  discovery result. Remove later HTTP key lookups and unrestricted UI baked-key
  fallback, preventing a route from one response from receiving a key from another.
  Before regression failed; both worker paths now preserve retry without registering.
  [Evidence](docs/audits/2026-09-05/ENROLLMENT-DISCOVERY-SNAPSHOT.md).

- AUD-92: interactive shell/logcat/reboot reach the worker owning the Android
  WebSocket through Redis. Subscribe acknowledgement precedes command publication;
  offline interactive actions are not deferred. Reboot timeout reports unknown
  outcome instead of success. Three reproduced cross-worker failures; 15 targeted
  cases pass. [Evidence](docs/audits/2026-09-05/INTERACTIVE-COMMAND-ROUTING.md).

- AUD-91: foreground auto-enrollment and background workers share the initial
  enrollment gate and reuse issued identity. Duplicate app/package-replaced
  scheduling keeps the pending WorkManager attempt. The setup screen observes
  background completion and reports automatic retry for transient failures.
  Reproduced on an installed APK; 29 targeted cases, including five new regressions,
  pass. [Root cause and limits](docs/audits/2026-09-05/ENROLLMENT-CONCURRENCY.md).

- AUD-90: routes-only public discovery retains the APK's locally provisioned
  enrollment key for its explicitly baked primary/fallback pair. Unrelated
  origins do not receive it. Add `SPHERE_FALLBACK_SERVER_URL` build provisioning.
  One failing before-case plus a negative control; complete devDebug JVM suite
  after AUD-89/90: 493 passed, no failures/errors/skips.

- AUD-89: initial Android registration tries the configured alternate after
  transport failure, HTTP 408 or 5xx. One successful response commits identity;
  cancellation, persistence failures, 401/403 and 429 do not trigger an extra
  enrollment. Three failing before-cases; 63 targeted regressions pass after.
  [Evidence and remaining risks](docs/audits/2026-09-05/CONNECTION-RECOVERY.md).

- AUD-78: исправлен bootstrap первого пользователя и enrollment key: отсутствующие
  DB imports, разная организация admin/device, потерянные credentials в launcher
  и ложный успех после ошибки. Bash использует общий Python CLI; ошибки прерывают
  bootstrap. 23 новых checks: реальные SQL/login/register/device-read и процессы
  PowerShell/Bash. Полный запуск Compose/APK/VPN ещё не подтверждён.

- AUD-77: registration сохраняет UUID/tokens/routes одним проверяемым commit,
  сериализуется с refresh и отклоняет ответы после изменения identity/маршрутов.
  Неуспешная запись возвращает ошибку и восстанавливает память; невалидные
  credentials/expiry не принимаются. 20 новых regressions; **485 JVM tests**.
  Initial server response loss и аппаратная durability остаются открытыми.

- AUD-76: первичная registration теперь отменяет конкретный HTTP Call при stop,
  ограничивает запрос 10 s и success body 64 KiB до parse. Late cancelled callback
  не записывает credentials; error status не ждёт body. Worker timeout остаётся
  retryable и освобождает общую блокировку. 15 новых regressions, **465 JVM tests**.
  Initial response loss остаётся открытым; единый commit добавлен в AUD-77.

- AUD-75: фоновые workers регистрируют supplied bootstrap key до запуска агента,
  учитывают generated config flag/null и используют общую блокировку. Повторный
  запуск с сохранённой identity не выполняет новую registration rotation; transient
  failures остаются retryable. WS перечитывает назначенный ID и отклоняет старый ACK.
  24 новых JVM regressions; **450 tests / 33 suites**. Initial response loss и OS/fleet/resource measurements остаются открытыми;
  локальный registration commit добавлен в AUD-77.

- AUD-74: APK сохраняет основной/резервный адрес одной установки и перебирает их
  для WS и refresh без GitHub. Новый адрес выбирается по device-bound `auth_ok`;
  discovery сохраняет кандидатов без разрыва рабочего соединения. LAN registration
  сохраняет request URL; fallback проходит через MDM, JSON, публичный API и
  генератор, а APK принимает его `enrollment_api_key`. 27 новых JVM и пять Python
  regressions, включая три SQL/ASGI cases. **426 Android tests**; реальные OS/network
  и capacity drills ещё требуются. [Контракт](docs/architecture/ANDROID-SAVED-ROUTES.md).

- AUD-73: APK discovery больше не отправляет device JWT как API-ключ, ограничивает
  HTTP десятью секундами и body 64 KiB до разбора. Watchdog объединяет проверки,
  отменяет их при stop и не применяет response после локальной смены адреса.
  Baseline: 9 failures / 4 controls; 21 новая Android regression, 399 JVM tests
  проходят. Два SQL/ASGI cases подтверждают старый 401 и публичный 200 с той же
  device identity. [Контракт и ограничения](docs/architecture/ANDROID-DISCOVERY-RECOVERY.md).

- AUD-72: APK становится connected после подтверждения device ID сервером, а не
  сразу после открытия WS. Silent auth ограничен дедлайном, поздние callbacks
  завершённого сеанса не включают канал и не доставляют команды. 16 новых JVM и
  восемь SQL/ASGI cases; 378 Android tests. [Обновить backend раньше APK](docs/architecture/ANDROID-CONNECTION-PROTOCOL.md).
- AUD-71: зависший APK refresh больше не удерживает очередь после HTTP-дедлайна;
  stop отменяет конкретный OkHttp Call, поздний body не меняет credentials.
  Pending ID остаётся для recovery; восемь новых regressions, 362 JVM tests проходят.
  Предел HTTP не является SLA ожидания mutex/диска или подтверждением Android OS recovery.
- AUD-69: device refresh с сохранённым operation UUID восстанавливает тот же
  token-преемник после lost commit/HTTP response; row locks, expiry и re-enrollment
  сохраняют отзыв и одну ротацию. Новая миграция `20260910_device_refresh_retry`.
  24 новых SQL/ASGI regressions; [rollout contract](docs/security/device-refresh-recovery.md).
- AUD-70: APK сохраняет refresh intent до HTTP и повторяет его после восстановления;
  поздний response не перезаписывает re-enrollment/clear. Семь новых JVM cases,
  354 Android tests проходят; реальные OS/network drills остаются открытыми.

- AUD-68: development startup прекращается при native Docker/config/build/up error;
  Compose ждёт readiness по service identity, API/frontend получили health probes.
  17 новых subprocess/config regressions; missing env требует заполнения перед запуском.
  [Startup contract](docs/operations/STARTUP.md) описывает границы проверки.

- AUD-67: APK clean server close использует retry delay; equal jitter распределяет
  fleet reconnect по окнам 1–2 s до 15–30 s. Три новых runtime-policy tests,
  347 Android JVM cases проходят; реальная ёмкость парка не заявляется.
- AUD-66: неизвестные PC commands возвращают failed с причиной, сохраняя command ID;
  ложный completed/null без исполнения устранён. Три новых Redis regressions,
  95 связанных cases проходят. Для поддержки новой операции нужен новый клиент.
- AUD-65: PC session наблюдает sender и receiver, очищает state при auth failure/
  cancel и reconnect при send failure. Stop прерывает circuit/backoff; clean close
  не создаёт tight reconnect loop, timeouts не копят Event.wait. Девять новых
  lifecycle cases, 91 PC test проходят; реальная сеть/OS и durable delivery открыты.
- AUD-64: PC success/error ответы содержат command_result; backend принимает старые
  untyped terminal replies. Исправлена доказанная потеря результатов до Redis channel.
  10 новых cases связывают dispatcher, handler и настоящий Redis subscriber; durable
  delivery и OS execution остаются открытыми; unknown commands исправлены в AUD-66.
- AUD-63: PC-agent использует общий API-key bootstrap и связывает fresh registration
  Session с authenticated tenant. 12 non-owner SQL/Redis cases проверяют connection/
  registration, key revoke wait, SQL abort/retry и cache failure. PC guide приведён
  к реальным settings, endpoint и dispatch-командам; OS/ADB/load не объявлены проверенными.
- AUD-62: user login/refresh/logout и MFA определяют tenant до RLS lookup;
  добавлены закрытые SQL org-only resolvers и MFA v2 server-side user/org state.
  34 новых non-owner cases проверяют HTTP chain, SQL revoke, concurrent consumers,
  function security и SQL abort/recovery. Нужны новые EXECUTE grants; legacy MFA
  challenges требуют повторного password step при согласованном cutover workers.
- AUD-61: post-auth Android progress, task receipts/results и device events связывают
  каждую новую SQL Session с authenticated tenant. Исправлены скрытые под RLS задачи,
  отсутствующий result_ack и отклонённые event INSERT. 15 non-owner ASGI regressions
  проверяют commit-before-ACK, replay, конкурентный учёт и SQL abort/recovery.
- AUD-60: API-key auth блокирует и обновляет key snapshot до проверки active/expiry/
  permissions; concurrent enrollment не принимает уже закоммиченные revoke/expiry
  или удаление device:register. Три реальных SQL lock-wait regressions сохранены.
- AUD-59: Android WS аутентифицирует principal до target-device SELECT; agent JWT
  проверяет подписанную организацию и связывает Session. 16 ASGI/PG/Redis cases
  проверяют reconnect, HTTP logs/OTA и enrollment → refresh → WS с runtime ролью.
- AUD-58: opaque enrollment API-key/device-refresh tenant discovery работает под
  non-owner PostgreSQL credentials через две ограниченные lookup-функции; 18 runtime
  cases, explicit grants и rollback описаны в device-credential-bootstrap guide.
- AUD-57: user JWT связывает tenant до SQL lookup; пользователь сверяется по id и org_id.
  Старый токен не действует после переноса в другую организацию; invalid UUID/purpose
  отклоняются. 22 ASGI/PG/Redis cases проверяют runtime-роль, конкурентность, права,
  device write и audit. Login/refresh/MFA/API-key bootstrap и полный RLS rollout открыты.
- AUD-56: фоновая HTTP audit-сессия привязывается к tenant до INSERT, чтобы RLS
  не терял журнал после успешной операции. Шесть ASGI/PostgreSQL regressions;
  durable audit retry/outbox остаётся открытым.

- AUD-55: tenant binding теперь сохраняется в Session после commit/rollback/recovery;
  смена tenant внутри Session и первая привязка в savepoint запрещены. 16 новых
  PostgreSQL tests используют отдельные LOGIN credentials и пул из одного соединения.

- AUD-14: production startup отклоняет PostgreSQL owner/member, privileged roles,
  TRUNCATE и отсутствующий RLS/policies; 10 новых PostgreSQL regressions.
- AUD-54: Alembic `20260908_tenant_policies` устанавливает tenant policies всех
  28 таблиц, защищает оба конца M2M и append-only audit. 25 full-schema runtime-role
  checks и четыре migration/operator-policy checks; четыре CI inventory checks.
- Общий backend/PC/production/deployment прогон: 1334 passed, coverage 69,31%,
  включая 453 PostgreSQL/Redis cases; без load suite и listening APK/API.

### Migration / deployment constraints

Полный переход приложения на non-owner runtime credentials остаётся заблокирован
до исправления auth/bootstrap/jobs и transaction context. Старые ручные RLS SQL
entry points явно отклоняются; downgrade tenant-policy revision запрещён.
[Runbook](docs/security/postgresql-rls.md) описывает условия перехода и ограничения.
Production и внешняя инфраструктура не изменялись.

## [4.7.0] — 2026-03-10  <!-- feat: Game Accounts, Event System, Pipeline Settings -->

### Краткое описание
Масштабное обновление платформы: 5 новых доменных модулей (Game Accounts, Event Triggers,
Pipeline Settings, Account Sessions, Device Events), полная перестройка документации,
оптимизация всех существующих сервисов и фронтенда.

### Добавлено

#### Backend — 5 новых API-модулей
- **Game Accounts** (`/api/v1/game-accounts`): CRUD для игровых аккаунтов с автогенерацией никнеймов
- **Event Triggers** (`/api/v1/event-triggers`): конфигурируемые правила реагирования на события
- **Pipeline Settings** (`/api/v1/pipeline-settings`): хранение пользовательских настроек пайплайнов
- **Account Sessions** (`/api/v1/account-sessions`): трекинг активных сессий аккаунтов на устройствах
- **Device Events** (`/api/v1/device-events`): логирование событий жизненного цикла устройств

#### Backend — новые сервисы
- `event_reactor.py`: реактивная обработка событий по триггерам
- `orchestration_engine.py`: координатор оркестрации пайплайнов
- `nick_generator.py`: генерация случайных никнеймов
- `task_heartbeat_watchdog.py`: фоновый watchdog для зависших задач
- `orchestration_loop.py`: периодический тик оркестрации

#### Frontend — 5 новых страниц
- `/accounts` — управление игровыми аккаунтами
- `/events` — таймлайн событий устройств
- `/sessions` — мониторинг сессий аккаунтов
- `/event-triggers` — конфигурация триггеров автоматизации
- `/pipeline-settings` — редактор настроек пайплайнов

#### Frontend — новые хуки и компоненты
- `useGameAccounts`, `useDeviceEvents`, `useAccountSessions`, `useEventTriggers`, `usePipelineSettings`
- UI: `Switch`, `Textarea`

#### Database
- 5 новых Alembic-миграций (20260301–20260309)
- Модели: `GameAccount`, `EventTrigger`, `PipelineSettings`, `AccountSession`, `DeviceEvent`

#### Tests
- `test_event_triggers_api.py`: интеграционные тесты Event Triggers API
- `test_pipeline_toggle.py`: тесты переключения пайплайнов
- `test_event_reactor.py`: юнит-тесты реактивной обработки событий
- `useEventTriggers.test.ts`: тесты фронтенд-хука триггеров

#### Scripts
- `seed_farming_dags.py`, `seed_game_accounts.py`: сиды для фарминга
- `check_progress.py`, `validate_dag.py`, `update_dag_db.py`: утилиты

### Изменено

#### Backend
- `batches/router.py`: оптимизация bulk-операций
- `devices/router.py`: курсорная пагинация, расширенная фильтрация
- `pipelines/router.py`: отслеживание статуса выполнения
- `tasks/router.py`: исправления пагинации, фильтрация по статусу
- `ws/android/router.py`: hardening WebSocket-обработчиков
- `device_service.py`: производительность запросов, трекинг подключений
- `pipeline_service.py`, `step_handlers.py`: улучшения выполнения шагов
- `scheduler_engine.py`: guards от конкурентного выполнения
- `task_queue.py`, `task_service.py`: state machine hardening
- `event_publisher.py`: throttled broadcasting событий
- `rbac.py`: новые permissions для 5 API-модулей

#### Frontend
- Все страницы дашборда обновлены (audit, devices, fleet, orchestration, stream, tasks, vpn)
- `NOCSidebar`: навигация для 5 новых страниц
- `FleetMatrix`, `MultiStreamGrid`, `AuditDrawer`: оптимизация рендеринга
- `useStreamStore`: reconnection state
- `useBatches`, `useDevices`, `useTasks`: пагинация и abort controller

#### Android
- `CommandDispatcher.kt`: потокобезопасная маршрутизация команд
- `DagRunner.kt`: восстановление после ошибок, timeout для шагов
- `ScriptCacheManager.kt`: инвалидация кеша, лимиты размера
- `FrameThrottle.kt`: adaptive frame rate throttling
- `StreamingManagerImpl.kt`: reconnection, исправление утечек памяти
- Deploy-скрипты для farm, LDPlayer, Waydroid

#### Infrastructure
- Docker Compose: зависимости сервисов и health checks
- Tunnel: конфигурация Serveo SSH-туннеля
- Agent config: обновление dev-окружения

### Документация
- Все документы обновлены до v4.7.0
- `api-reference.md`: добавлены 9 новых API-групп
- `architecture.md`: 12 новых модулей в таблице компонентов, 9 маршрутов фронтенда
- `web-ui-guide.md`: 5 новых секций страниц (21-25)
- `configuration.md`: секция Orchestration & Event System env vars
- `deployment.md`: секция Background Tasks
- `.gitignore`: расширен для tmp_*.json, dag_reg*.json, data/, reports/
- Удалены мусорные файлы из docs/

---

## [Unreleased]

---

## [4.6.2] — 2026-03-05  <!-- PERF: Android APK Performance Optimization -->

### Краткое описание
Комплексная оптимизация производительности Android APK — снижение потребления CPU,
RAM и GC pressure при работающем DAG-скрипте и стриме одновременно.

### Оптимизации

#### `StreamingManagerImpl.kt` — Bitmap reuse + resource leak fix
- **Bitmap кеширование**: переиспользование одного Bitmap-буфера вместо alloc+recycle
  на КАЖДЫЙ кадр. До: 30 аллокаций/GC в секунду (720×1280×4 = 3.5MB × 30 = 105MB/с
  GC pressure). После: 1 аллокация на сессию стрима.
- **Индивидуальный try-catch в stopInternal()**: каждый ресурс (VirtualDisplay, ImageReader,
  HandlerThread, Encoder) освобождается независимо. До: если release() одного бросал
  исключение, остальные утекали (5-10MB на сессию).

#### `DagRunner.kt` — memory caps + routing cycle protection
- **MAX_LOOP_LOGS = 200**: лимит записей в loop iterLogs. До: 1000 iter × 10 body nodes
  = 10 000 entries → мегабайтный JSON → OOM при serialize на 512MB хипе.
- **MAX_ROUTING_HOPS = 1000**: защита от бесконечного цикла on_success/on_failure.
  До: node_A → node_B → node_A = ∞ цикл, 100% CPU до globalTimeout.
- **MAX_LOG_OUTPUT_CHARS = 2048**: truncation output в node_logs. До: http_request body
  256KB × 50 нод = 12.8MB в финальном result JSON.

#### `ScriptCacheManager.kt` — atomic write
- **Один apply() вместо двух** при LRU eviction. До: remove().apply() + putString().apply()
  = 2 AES-GCM шифрования через EncryptedSharedPreferences + crash между ними → orphaned data.
  После: одна криптозапись, атомарная и в 2× быстрее.

#### `FrameThrottle.kt` — pre-computed threshold
- **Long-арифметика вместо Float**: `frameDurationNs * 4L / 5L` вместо `frameDurationNs * 0.8`.
  Исключена Long→Double конвертация в горячем пути MediaCodec callback (30 fps).

---

## [4.6.1] — 2026-03-05  <!-- TZ-04 Watchdog: Scheduler Task Lock Fix -->

### Краткое описание
Устранена критическая ошибка: планировщик создавал задачи каждые 20 минут
(счётчик `total_runs` рос до 57+), но устройства выполняли только **первую** задачу.
Виновник — Redis-лок `task_running:{device_id}` (TTL=3600s) не освобождался при отключении
WebSocket-агента. Все последующие тики планировщика создавали задачи, dispatch возвращал
`None` ("устройство занято"). Исправлено сквозным комплексом из 4 файлов + 9 тестов.

### Исправлено (критично)

#### `backend/tasks/task_heartbeat_watchdog.py` — новый файл
- **Heartbeat watchdog** — фоновый цикл каждые 60с освобождает зависшие задачи
- RUNNING: зависла если `started_at + timeout_seconds + STALE_BUFFER_SECONDS < NOW()`
  (по умолчанию: 5 мин таймаут + 5 мин буфер = 10 минут)
- QUEUED/ASSIGNED: зависла если `created_at + QUEUED_STALE_MINUTES < NOW()`
  (по умолчанию: 60 минут)
- После `db.commit()` → Redis: `mark_completed` (RUNNING, освобождает running lock),
  `cancel_task` (QUEUED, удаляет из ZSet)
- Агрегация `TaskBatch.failed`, финализация статуса batch (FAILED / PARTIAL / COMPLETED)
- `FOR UPDATE SKIP LOCKED` для safe multi-instance
- Новые ENV: `TASK_STALE_BUFFER_SECONDS` (default=300), `TASK_QUEUED_STALE_MINUTES` (default=60)

#### `backend/services/task_queue.py`
- Добавлен метод `release_device_lock(device_id)` — освобождает running lock
  без знания `task_id` (нужно при WS disconnect)

#### `backend/api/ws/android/router.py`
- При WS disconnect (`finally`, `if removed`) немедленно вызывается
  `TaskQueue.release_device_lock(device_id)` — устройство возвращается в пул
  не дожидаясь watchdog-а или истечения TTL=3600s

#### `backend/services/scheduler/scheduler_engine.py`
- `_has_running_tasks`: добавлен фильтр `Task.created_at > stale_cutoff`
  (зависшие задачи старше 30 мин не блокируют новый тик, константа `_CONFLICT_STALE_MINUTES=30`)
- `_create_script_tasks`: в `input_params` добавляются метки `_source=scheduler`
  и `_schedule_id` для трейсинга и дебаггинга

#### `backend/main.py`
- Импорт `backend.tasks.task_heartbeat_watchdog` регистрирует watchdog
  в lifespan registry при старте приложения

### Тесты

#### `tests/orchestrator/test_task_watchdog.py` — 9 тестов (новый файл)
| Тест | Сценарий |
|------|----------|
| W-1 | RUNNING задача (20 мин, threshold=10 мин) → TIMEOUT |
| W-2 | RUNNING задача (2 мин, threshold=10 мин) → не трогаем |
| W-3 | QUEUED задача (90 мин, порог=60 мин) → TIMEOUT |
| W-4 | QUEUED задача (5 мин, порог=60 мин) → не трогаем |
| W-5 | `batch.failed` инкрементируется при таймауте задачи |
| W-6 | Batch финализируется → FAILED когда все задачи провалились |
| W-7 | `_has_running_tasks` возвращает `False` для задач >30 мин (stale filter) |
| W-8 | `release_device_lock` вызывает `redis.delete` на правильный ключ |
| W-9 | `release_device_lock` idempotent при отсутствии ключа |

### Технические детали

**Порядок операций в watchdog (намеренный):**
1. `SELECT ... FOR UPDATE SKIP LOCKED` — атомарный захват строк
2. Обновление статусов задач + агрегация batch в памяти
3. `db.commit()` — БД как источник истины
4. Redis cleanup (`DEL running key` / `ZREM queue`) — только после успешного commit

Если Redis cleanup упадёт — задача уже `TIMEOUT` в БД, следующий цикл watchdog
пропустит её (неактивный статус), Redis lock истечёт через max(TTL=3600s).

---

## [4.6.0] — 2026-03-04

### Краткое описание
Синтетическое нагрузочное тестирование (фреймворк + 1 024 виртуальных агента на реальном
бэкенде — FA 100%), пагинация до 5 000 записей на страницу (backend + frontend + OpenAPI),
Android Agent hardening (wsLock, CPU delta debounce, encoder callback guard).
9 атомарных коммитов в PR #17.

---

### Добавлено

#### Нагрузочный фреймворк — `tests/load/` (33 файла, 6 030 строк)
- **VirtualAgent** — полный FSM: CREATED → REGISTERING → CONNECTING → ONLINE → EXECUTING → DEAD
- **AgentPool** — ramp-up с anti-stampede jitter, Fleet Availability мониторинг
- **Orchestrator** — YAML-конфигурации сценариев, пошаговое исполнение
- **MockServer** — полная эмуляция REST + WS Sphere Platform (FastAPI + websockets)
- **MessageFactory** — 12 типов WS-сообщений (auth, ping, telemetry, task, vpn, stream)
- **MetricsCollector** — HdrHistogram latency (p50/p95/p99), счётчики, gauges, JSON-экспорт
- **ReportGenerator** — HTML-отчёт с Chart.js графиками
- **H.264 NAL-эмулятор** — SPS/PPS/IDR генерация для стриминг-тестов

#### 6 бизнес-сценариев
- **S1** DeviceRegistration — массовая регистрация с дедупликацией
- **S3** TaskExecution — DAG-исполнение с прогрессом
- **S4** VpnEnrollment — VPN peer provisioning
- **S5** VideoStreaming — H.264 binary frames
- **S6** ReconnectStorm — массовые reconnect под нагрузкой
- **Mixed** — комбинированный сценарий

#### 4 YAML-конфигурации нагрузки
- `scenario_quick.yml` — 32 → 128 агентов
- `scenario_scalability.yml` — 32 → 10 000 агентов
- `scenario_soak.yml` — 512 × 30 мин
- `scenario_spike.yml` — 64 → 1 024 → 64

#### Тестовые сьюты — 68 тестов
- 30 юнит-тестов ядра (IdentityFactory, MetricsCollector, MessageFactory, CriteriaEvaluator)
- 10 интеграционных тестов (REST + WS через MockServer)
- 17 E2E тестов (mock-загрузка 256 → 512 → 1 024 агентов, FA 100%)
- 11 тестов реального бэкенда (1 024 агента + 639 DAG-задач)

#### Нагрузочный тест реального бэкенда — 1 024 агента
- REST регистрация 1 024 устройств — 100% успех
- WebSocket подключение + first-message auth — 100%
- 639 DAG-задач исполнены параллельно — 0 ошибок
- Fleet Availability = **100%** при 1 024 онлайн-агентах

#### Документация нагрузочного тестирования
- `docs/load-test/01-ARCHITECTURE.md` — архитектура фреймворка
- `docs/load-test/02-SCENARIOS.md` — описание сценариев
- `docs/load-test/03-METRICS-AND-CRITERIA.md` — метрики и критерии pass/fail
- `docs/load-test/04-EXECUTION-REPORT.md` — отчёт о прогонах

### Улучшено

#### Backend — Пагинация до 5 000 записей
- `per_page` max увеличен с 200 до 5 000 (все list-эндпоинты)
- OpenAPI спецификация обновлена

#### Frontend — Пагинация 5 000
- `page_size=5000` в 5 компонентах: DevicesPage, GroupsPage, ScriptsPage,
  TasksPage, FleetManagementPage
- Axios lock для предотвращения параллельных запросов при быстрой навигации

#### Backend — API Key приоритет
- При наличии и Bearer JWT, и `X-API-Key` — API-ключ имеет приоритет
- Формат ключа: `sphr_{env}_{64hex}` (256-bit энтропия)

### Исправлено

| # | Компонент | Проблема | Решение |
|---|-----------|----------|---------|
| 1 | Backend | `per_page` ограничен 200 — frontend не мог загрузить весь список | Увеличен до 5 000 |
| 2 | Frontend | Параллельные запросы при быстрой навигации | Axios lock |
| 3 | Android | WebSocket race condition при отправке из нескольких потоков | `wsLock` (ReentrantLock) |
| 4 | Android | CPU usage скачки из-за частого опроса | CPU delta debounce (игнорировать <3%) |
| 5 | Android | Шторм reconnect событий | Debounce 5с для reconnect |
| 6 | Android | MediaCodec callback на disposed encoder | Guard `isEncoding` перед обращением |
| 7 | Infra | CRLF line endings в Docker entrypoint.sh (exec format error) | Конвертация LF |

---

### Deployment Notes

**Новые зависимости (нагрузочные тесты):**
```bash
pip install websockets aiohttp hdrhistogram pyyaml jinja2
```

**Запуск нагрузочных тестов:**
```bash
# Юнит + интеграционные + mock-загрузка
pytest tests/load/ -v

# Реальный бэкенд (требует Docker stack)
pytest tests/load/test_real_backend.py -v --tb=short
```

**APK:** Пересобрать после merge: `cd android && ./gradlew assembleDevDebug`

---

## [4.5.0] — 2026-03-02

### Краткое описание
WebSocket стабильность и H264 стриминг hardening: неблокирующий disconnect,
SPS/PPS/IDR кэширование для мгновенного воспроизведения, persistent WebCodecs декодер,
Serveo SSH tunnel (замена Cloudflare Quick Tunnel), интеллектуальное определение
зависших задач (stale task detection по статусу устройства), Android agent dynamic
server URL через ConfigWatchdog. 10 атомарных коммитов.

---

### Добавлено

#### Backend — SPS/PPS/IDR кэширование в StreamBridge
- `stream_bridge.py`: кэширует последние SPS/PPS NAL-юниты и IDR-фрейм
- При подключении нового viewer мгновенно отправляет кэшированные параметры —
  инициализация декодера без ожидания следующего keyframe (до 10с ранее)
- Логирование первого фрейма и каждого 100-го для мониторинга потока

#### Backend — Viewer keepalive ping 10с
- `stream/router.py`: WebSocket ping каждые 10с для viewer'ов
- Предотвращает idle timeout на reverse-proxy (Serveo, Cloudflare, nginx)

#### Backend — Интеллектуальная stale-task защита
- `task_service.py`: двухуровневое определение зависших задач вместо жёсткого 409:
  1. **Устройство оффлайн** — агент отключился → задача автоматически `TIMEOUT`
  2. **Абсолютный предохранитель 24ч** — защита от забытых задач при баге агента
- Легитимные длительные скрипты (часы) НЕ прерываются при онлайн-устройстве
- Загрузка полного объекта Task для записи нового статуса и причины таймаута

#### Infrastructure — Serveo SSH Tunnel (замена Cloudflare Quick Tunnel)
- `infrastructure/tunnel/Dockerfile`: Alpine 3.19 + openssh-client (без autossh)
- `infrastructure/tunnel/entrypoint.sh`: ssh -N reconnect loop,
  ServerAliveInterval=30, ExitOnForwardFailure=yes, 5с между реконнектами
- `docker-compose.tunnel.yml`: конфигурация tunnel-сервиса с env-переменными
- Домен: `sphere.serveousercontent.com` (зарегистрирован через console.serveo.net)
- **Причина замены:** Cloudflare дропал idle WebSocket через 5-50с,
  ломая H264 стриминг и команды агента

#### Frontend — Persistent WebCodecs H264 декодер
- `DeviceStream.tsx`: персистентный декодер не пересоздаётся при reconnect WS
- `H264Decoder.ts`: полная реализация WebCodecs декодера с автодетекцией SPS/PPS,
  canvas 2D fallback, статистикой fps/frames, graceful error recovery

#### Android — AutoEnrollmentWorker + деплой-скрипты для ферм
- `AutoEnrollmentWorker.kt`: фоновая авторегистрация через WorkManager
- `android/scripts/`: deploy-farm.sh, deploy-ldplayer.bat, deploy-waydroid.sh,
  install-init-script.sh, install-system-app.sh

### Улучшено

#### Backend — Неблокирующий WebSocket disconnect
- `connection_manager.py`: `ws.close()` через `asyncio.wait_for` с таймаутом 3с
- `send_to_device`/`send_bytes_to_device` не вызывают `disconnect()` при ошибке —
  логируют и возвращают `False`, предотвращая каскадный разрыв соединения
- `heartbeat.py`: отказ ping не убивает heartbeat loop — ожидает следующий цикл

#### Backend — Android WS router graceful handling
- Receive loop обрабатывает `WebSocketDisconnect` и `asyncio.CancelledError` штатно
- Keepalive noop-фрейм каждые 10с для reverse-proxy idle timeout

#### Frontend — Aggressive reconnect 500ms
- `DeviceStream.tsx`: минимальная задержка при разрыве WS для быстрого восстановления

#### Android — Динамический server URL
- `AppModule.kt`: DI использует `ConfigWatchdog` вместо `BuildConfig.SERVER_URL`
- `ConfigWatchdog.kt`: периодическая проверка config из GitHub Raw
- `SphereWebSocketClient.kt`: graceful reconnect при смене сервера

### Исправлено

| # | Компонент | Проблема | Решение |
|---|-----------|----------|---------|
| 1 | Backend | Viewer disconnect убивал WS-соединение агента (race condition) | Неблокирующий send + отдельный disconnect flow |
| 2 | Backend | Heartbeat ping failure убивал heartbeat loop навсегда | Ловим исключение, ждём следующий цикл |
| 3 | Backend | H264 стрим: чёрный экран при подключении viewer | SPS/PPS/IDR кэширование в StreamBridge |
| 4 | Backend | POST /tasks 409 Conflict при зависшей задаче | Stale detection: оффлайн-устройство → auto-timeout |
| 5 | Infra | Cloudflare дропал idle WS через 5-50с | Замена на Serveo SSH tunnel |
| 6 | Frontend | Декодер пересоздавался при каждом reconnect (мерцание) | Persistent WebCodecs инстанс |
| 7 | Android | Смена tunnel-провайдера требовала пересборки APK | Dynamic server URL через ConfigWatchdog |

---

### Deployment Notes

**Tunnel переключение:**
```bash
# Остановить Cloudflare (если используется)
docker compose -f docker-compose.tunnel.yml down

# Положить SSH-ключ
mkdir -p infrastructure/tunnel/keys
ssh-keygen -t ed25519 -f infrastructure/tunnel/keys/id_ed25519 -N ""
# Зарегистрировать ключ: https://console.serveo.net

# Запустить Serveo tunnel
docker compose -f docker-compose.tunnel.yml up -d
```

**Переменные окружения (.env):**
```bash
SERVER_PUBLIC_URL=https://sphere.serveousercontent.com
CORS_EXTRA_ORIGINS=https://sphere.serveousercontent.com
```

**Agent config (sphere-agent-config repo):**
```json
{ "server_url": "https://sphere.serveousercontent.com" }
```

**APK:** Не требуется пересборка — ConfigWatchdog подхватит новый URL автоматически.

---

## [4.4.0] — 2026-03-01

### Краткое описание
Device Inspector полная интеграция с API (6 кнопок → реальные команды через WS),
страница Оркестрация (Pipeline/Runs/Schedules), Tasks page glass-morphism редизайн,
GridSparkline SVG перформанс-оптимизация, MultiStreamGrid реальный H.264 стриминг,
Android Agent hardening (Android 12+ ForegroundService fix), H264Decoder keyframe fix.
9 атомарных коммитов.

---

### Добавлено

#### Backend — POST /devices/{id}/reboot Endpoint
- Новый REST endpoint для управления перезагрузкой устройства через WebSocket Command Manager
- Timeout-fallback: устройство может перезагрузиться до ACK (3с grace period)
- Проверка наличия WS-соединения; 404 если устройство не найдено, 503 если агент оффлайн

#### Frontend — Device Inspector (все 6 кнопок через API)
- **Stream**: WebSocket `/ws/stream/{id}` → H.264 DeviceStream (реальный видеопоток)
- **Terminal**: `POST /devices/{id}/shell` → Shell API (adbActions.shell)
- **Logcat**: `POST /devices/{id}/logcat` → UPLOAD_LOGCAT → logcatCollector
- **Reboot**: `POST /devices/{id}/reboot` → REBOOT с confirm-dialog
- **Run Script**: `RunScriptTab.tsx` — многострочный редактор (Ctrl+Enter, Tab, copy-to-clipboard)
- **Screenshot**: `GET /devices/{id}/screenshot` → локальное сохранение на устройство
- Toast-уведомления (sonner), Loading-спиннеры, disabled при offline, цветовая индикация ошибок

#### Frontend — Страница Оркестрация (/orchestration)
- 3 таба с live polling (5-8 сек): Pipelines, Pipeline Runs, Schedules
- Pipeline: таблица шаблонов + раскрывающийся DAG-граф шагов с цветовой маркировкой типов
- Runs: управление в реалтайме (Pause/Cancel/Resume) + лог шагов с таймингами и ошибками
- Schedules: CRON/INTERVAL/ONE-SHOT визуализация, toggle вкл/выкл, Fire Now
- 6 статистических карточек (Pipelines, Active Runs, Completed, Failed, Success Rate, Schedules Active)
- NOCSidebar: пункт навигации Orchestration добавлен

#### Frontend — Tasks [id] Page Редизайн (Enterprise Glass-Morphism 2026)
- Live Telemetry для running задач: неоновая пульсация, анимированный прогресс-бар, elapsed time
- MetricCard: отображение current_node, количества циклов и узлов
- Live Feed: поток логов с группировкой повторов (Repeated Nx), sticky-интерфейс сбоку
- Execution Timeline: вертикальная лента с иконками операций (🚀, 📸, 👆)
- Рендер скриншотов из screenshot_key с zoom-hover эффектом
- input_params в терминально-подобном блоке, результаты под складным UI
- Градиентные фоны (Cyan/Emerald/Red) по статусу задачи

#### Frontend — MultiStreamGrid — Реальный H.264 Стриминг
- Кнопка START/STOP BROADCAST для управления вещанием
- DeviceStream компонент при broadcastActive=true (реальный WS H.264 поток)
- Ready/Offline состояния вместо заглушки TCP/UDP
- Экономия ресурсов: стримы не открываются автоматически при 1К+ устройствах

### Улучшено

#### Frontend — GridSparkline SVG (Перформанс 10с → мгновенно)
- Замена Recharts ResponsiveContainer на нативный SVG `<polyline>` с `React.memo`
- Устранение 400+ ResizeObserver + recursivelyTraversePassiveMountEffects при 200+ устройствах
- Ликвидация варнингов width(-1) height(-1)

### Исправлено

| # | Компонент | Проблема | Решение |
|---|-----------|----------|---------|
| 1 | Android | ForegroundServiceStartNotAllowedException (Android 12+) | try-catch в BootReceiver.kt + ServiceWatchdog.kt |
| 2 | Android | Агент ждал 10 обрывов перед проверкой конфига | forceCheck при первом обрыве WS (onCircuitBreakerOpen) |
| 3 | Frontend | H264Decoder: «key frame required after configure()» | needsKeyFrame флаг + поиск последнего IDR в pendingFrames |
| 4 | Frontend | MultiStreamGrid: TCP/UDP заглушка вместо стрима | Интеграция DeviceStream с broadcastActive toggle |
| 5 | Infra | nginx proxy с host.docker.internal (DNS resolution fail) | Возврат на Docker DNS имена (backend:8000, frontend:3000) |
| 6 | Infra | Frontend Docker контейнер на порту 3002 | Унификация на порт 3000 (nginx.dev.conf + docker-compose.full.yml) |
| 7 | Frontend | Auth guard редиректил на /login | DEV_SKIP_AUTH = true в providers.tsx |

---

### Deployment Notes

**APK:** Пересобрать после merge: `cd android && ./gradlew assembleDevDebug`

**Новые файлы:**
```
frontend/app/(dashboard)/orchestration/page.tsx
frontend/src/features/devices/RunScriptTab.tsx
```

**Docker:** Frontend контейнер теперь на порту 3000 (был 3002).

---

## [4.3.0] — 2026-03-01

### Краткое описание
Enterprise-hardening: Android Agent watchdog-механизмы (100% uptime + remote config),
full-stack UI правки 16 страниц дашборда, backend monitoring реальные метрики,
nginx read-only filesystem fix. 14 атомарных коммитов.

---

### Добавлено

#### Android Agent — ConfigWatchdog (Remote Config Polling)
- **`ConfigWatchdog.kt`** — новый @Singleton компонент, периодический опрос `CONFIG_URL`
  (GitHub Raw endpoint) через `ZeroTouchProvisioner.fetchServerConfig()`
- Стандартный интервал: **5 минут** (WS подключён) / **60 секунд** (WS отключён)
- Минимальный интервал: 30 секунд (защита от rate-limiting)
- При обнаружении смены `server_url`: атомарное обновление `AuthTokenStore` +
  немедленный `forceReconnectNow()` для переподключения к новому серверу
- `forceCheck()` — синхронная проверка по вызову от circuit breaker
- Graceful shutdown через `stop()` в `SphereAgentService.onDestroy()`

#### Android Agent — ServiceWatchdog (AlarmManager Keepalive)
- **`ServiceWatchdog.kt`** — BroadcastReceiver + AlarmManager (ELAPSED_REALTIME_WAKEUP)
- Перезапуск `SphereAgentService` каждые 5 минут если процесс убит
- `enrolled` флаг в SharedPreferences — запуск ТОЛЬКО после enrollment
- Тройная защита от kill: **BootReceiver + START_STICKY + AlarmManager**
- Покрывает aggressive battery optimization (Xiaomi, Huawei, Samsung OEM)

#### Android Agent — Circuit Breaker → Config Hook
- `SphereWebSocketClient.onCircuitBreakerOpen` callback
- При 10+ подряд ошибок → немедленная проверка конфига из Git
- Связка: WS failures → ConfigWatchdog.forceCheck() → новый server_url → reconnect

#### Android Agent — Lifecycle Integration (6 точек входа)
- `SphereAgentService.onCreate()`: ConfigWatchdog coroutine + ServiceWatchdog alarm
- `BootReceiver.onReceive()`: enrollment check + watchdog scheduling
- `SphereApp.onCreate()`: watchdog scheduling при старте Application
- `SetupActivity.launchAgent()`: markEnrolled + schedule при enrollment
- `AndroidManifest.xml`: ServiceWatchdog receiver registration

#### Backend — Monitoring Router
- `GET /monitoring/metrics` — агрегированные метрики (CPU, RAM, Redis, сеть)
- `GET /monitoring/nodes` — топология кластера (backend-сервисы как ноды)
- Интеграция с Redis для live-метрик + fallback на psutil/os

#### Frontend — Enterprise Settings Page
- Полная переработка: Profile, Security (MFA), API Keys, Team Management
- Responsive tabbed layout в стиле NOC dark palette

### Исправлено

| # | Компонент | Проблема | Решение |
|---|-----------|----------|---------|
| 1 | Backend | DEV_SKIP_AUTH не читался из .env | Ленивая функция `_is_dev_skip_auth()` через pydantic Settings |
| 2 | Backend | openapi.json ломался на Windows (кодировка) | `encoding="utf-8"` при записи |
| 3 | Backend | /audit-logs prefix не совпадал с frontend | Переименован в /audit/logs |
| 4 | Backend | FastAPI warning при DELETE 204 | `response_model=None` для pipelines/schedules |
| 5 | Frontend | 9 страниц дашборда с заглушками | Подключены к реальным API эндпоинтам |
| 6 | Frontend | DeviceStream теряло frames | Рефакторинг WebCodecs декодера |
| 7 | Frontend | Theme switching не работал | Интеграция `next-themes` |
| 8 | Frontend | devices per_page=1000 | Оптимизировано до 200 |
| 9 | Frontend | Feature-модули (11 компонентов) на mock данных | Интегрированы с live API |
| 10 | Infra | nginx 'upstream not found' с read-only FS | Переход на resolver + переменные |
| 11 | Infra | docker-compose не пробрасывал env | Добавлены переменные в docker-compose.full.yml |

---

### Deployment Notes

**Новые файлы Android Agent:**
```
android/app/src/main/kotlin/com/sphereplatform/agent/service/ConfigWatchdog.kt
android/app/src/main/kotlin/com/sphereplatform/agent/service/ServiceWatchdog.kt
```

**APK:** Пересобрать после merge: `cd android && ./gradlew assembleDevDebug`

**Новые зависимости frontend:**
```bash
cd frontend && npm install next-themes
```

---

## [4.2.0] — 2026-02-28

### Краткое описание
TZ-12 Pipeline Orchestrator + Cron Scheduler — полная реализация серверного оркестратора
для цепочек скриптов с 9 типами step-обработчиков и DB-backed планировщика расписаний.
23 атомарных коммита в ветке `feature/tz12-orchestrator-scheduler-2026-02-28`, PR #6.

---

### Добавлено

#### TZ-12 — Pipeline Orchestrator Engine (SPLIT-4)
- **ORM-модели:** `Pipeline`, `PipelineRun`, `PipelineBatch` с полным lifecycle (draft → active → archived)
- **Pydantic-схемы:** `PipelineCreate`, `PipelineUpdate`, `PipelineResponse`, `PipelineRunResponse` с валидаторами
- **PipelineService:** CRUD + клонирование + управление версиями пайплайнов
- **PipelineExecutor:** Движок исполнения — обход шагов графа с персистенцией состояния в `PipelineRun`
- **9 StepHandler-ов:**
  - `run_script` — запуск DAG-скрипта на устройстве
  - `run_pipeline` — вложенный запуск другого пайплайна
  - `http_request` — HTTP-вызов внешних API
  - `condition` — условная логика (if/else по выражению)
  - `delay` — задержка выполнения
  - `parallel` — параллельное исполнение подшагов
  - `set_variable` — установка переменных контекста
  - `notify` — отправка уведомлений (webhook, email)
  - `approval` — ручное подтверждение оператором
- **REST API (12 эндпоинтов):** CRUD пайплайнов, execute, stop, runs list, run detail, clone

#### TZ-12 — Cron Scheduler (SPLIT-5)
- **ORM-модели:** `Schedule`, `ScheduleExecution` с конфликт-политиками (skip/queue)
- **Pydantic-схемы:** `ScheduleCreate`, `ScheduleUpdate`, `ScheduleResponse`, `ScheduleExecutionResponse`
- **ScheduleService:** CRUD + валидация cron-выражений + расчёт следующих N запусков
- **SchedulerEngine:** Фоновый движок — проверяет расписания раз в 60с, `FOR UPDATE SKIP LOCKED`
- **REST API (8 эндпоинтов):** CRUD расписаний, toggle enable/disable, history, dry-run
- **Зависимости:** `croniter` (cron-парсер), `pytz` (таймзоны)

#### TZ-12 — Спецификации
- `TZ-12-Orchestrator/SPLIT-1-Script-Lifecycle.md` — жизненный цикл скриптов
- `TZ-12-Orchestrator/SPLIT-2-Script-Caching.md` — кэширование и версионирование
- `TZ-12-Orchestrator/SPLIT-3-Agent-Event-Model.md` — модель событий агента
- `TZ-12-Orchestrator/SPLIT-4-Orchestrator-Engine.md` — ядро оркестратора
- `TZ-12-Orchestrator/SPLIT-5-Scheduling-System.md` — система расписаний

#### База данных
- Alembic-миграция `20260224`: 5 таблиц (`pipelines`, `pipeline_runs`, `pipeline_batches`, `schedules`, `schedule_executions`), 4 enum-типа, RLS-политики

#### RBAC
- Разрешения `pipeline:read`, `pipeline:write`, `pipeline:execute`, `schedule:read`, `schedule:write`
- Интеграция в RBAC-матрицу для всех ролей

#### Тестирование
- **27 unit-тестов** для PipelineService, StepHandlers (9 типов), ScheduleService
- Итого: **779 тестов PASSED** (было 743 → 758 → 779), ruff 0 ошибок, mypy 0 ошибок

#### Frontend
- Обновление UI-компонентов: Dashboard, Tasks, Audit, VPN, Monitoring, Fleet
- NOCSidebar и GlobalCommandPalette — переработка навигации
- ThemeProvider, shadcn/ui компоненты — обновления
- Script Builder и streaming модули — улучшения

#### Android Agent
- DagRunner.kt: аудит и 14 исправлений
- AdbActionExecutor, DeviceStatusProvider — обновления

---

### Исправлено

| # | Компонент | Проблема | Решение |
|---|-----------|----------|---------|
| 1 | Auth | `_DEV_SKIP_AUTH = True` хардкод — авторизация полностью отключена | Восстановлена проверка через env `DEV_SKIP_AUTH` |
| 2 | Devices | `send_to_device()` async без await — команды shell/logcat не отправлялись | Добавлен `await` (реальный production баг) |
| 3 | Cache | `TTL_OFFLINE = 120` вместо `3600` — offline-статусы устаревали через 2 мин | Исправлено на 3600с согласно документации |
| 4 | Scheduler | `DeviceLiveStatus.get("online")` — Pydantic модель не dict | Исправлено на `status.status == "online"` |
| 5 | Orchestrator | `isinstance(res, Exception)` — не сужает union-тип для mypy | Исправлено на `isinstance(res, BaseException)` |
| 6 | Lint | 33 ruff-ошибки (I001, F401, E402, W293) в 15+ файлах | Авто-фикс + ручное исправление |
| 7 | Mypy | 6 ошибок типизации (unused-coroutine, union-attr, attr-defined) | Все исправлены |
| 8 | Tests | 21 тест провален из-за DEV_SKIP_AUTH bypass | Все 21 починены |
| 9 | Tests | `AsyncMock` делал `.scalars().all()` корутиной | Использован `MagicMock` для синхронных цепочек |
| 10 | DAG Schema | union types → generic action model | Рефакторинг для упрощения |

---

### Deployment Notes

**Новые зависимости:**
```bash
pip install croniter pytz
```

**Новые переменные окружения:**

| Variable | Required | Default | Description |
|----------|----------|---------|-------------|
| `DEV_SKIP_AUTH` | Нет | `""` (отключено) | `true` для отключения JWT-проверки в dev-режиме |

**Миграции:**
```bash
docker compose exec backend alembic upgrade head
# Создаёт 5 таблиц: pipelines, pipeline_runs, pipeline_batches, schedules, schedule_executions
```

**Docker-образы:** пересобрать backend после merge.

---

## [4.1.0] — 2026-02-25

### Краткое описание
TZ-12 Agent Discovery & Auto-Registration, DAG v6/v7 performance, расширение фронтенда задач, enterprise-тесты.
18+ коммитов на ветке `feature/dag-v6-task-execution-2025-02-25`, интегрировано через PR #4 → main → PR #5 → develop.

---

### Добавлено

#### TZ-12 — Agent Discovery & Auto-Registration
- `agent-config/` — конфигурационный репозиторий: JSON Schema v1, 3 окружения (dev, staging, production), batch-генератор
- `GET /api/v1/config/agent` — soft-auth эндпоинт конфигурации агента (отдаёт `ServerConfig` без обязательной авторизации)
- `POST /api/v1/devices/register` — идемпотентная авторегистрация устройств по fingerprint (JSONB-поиск)
- `DeviceRegistrationService` — авто-нейминг, генерация JWT-токенов, дедупликация по fingerprint
- `CloneDetector.kt` — clone-safe SHA-256 composite fingerprint (7 компонентов, безопасен для LDPlayer-клонов)
- `DeviceRegistrationClient.kt` — HTTP-клиент авторегистрации с авто-сохранением токенов
- `ZeroTouchProvisioner` source #6 — HTTP Config Endpoint
- `SetupActivity` — интеграция авторегистрации с legacy fallback

#### DAG v6/v7 — Движок автоматизации
- DAG v6: reactive smart scan, XPath-элементы, watchdog-оптимизация (`152d146`)
- DAG v7: устранение 3-минутных зависаний, оптимизация таймингов (`48e5081`)
- Расширен DAG-движок Android: `cancelRequested`, `increment_variable`, `find_first_element`, `tap_first_visible`
- `CANCEL_DAG` обработчик в `CommandDispatcher`

#### Backend — Task Execution
- Поля прогресса на модели Task: `cycles`, `started_at` (`0b99c35`)
- Эндпоинты `/progress`, `/live-logs`, `/stop` для задач (`6271665`)
- WebSocket progress handler для live execution logs (`bc9c996`)
- Расширен `TaskService`: dispatch `CANCEL_DAG`, bulk operations (`65ea409`)
- Улучшения WebSocket layer и middleware (`b0ff6ef`)

#### Frontend — Task Management UI
- `useTasks` расширен: `TaskProgress` с циклами + `useTaskLiveLogs` (`2f652cf`)
- Live Execution Dashboard — страница деталей задачи (`adaba59`)
- `RunScriptModal` + улучшены страницы Scripts и Tasks (`8efae3e`)
- OpenAPI 3.1 спецификация обновлена (`b95a907`)

#### Тестирование
- 17 тестов Agent Discovery (config endpoint + device register) (`4ab3eb3`)
- Enterprise-тесты: WS handlers, VPN health loop, n8n integration, user management, OTA updates (`609740f`)
- Service-layer unit-тесты, покрытие ≥ 70% (`5c5b05b`)
- Итого: **743 теста PASSED** (ruff 0 ошибок, mypy 0 ошибок)

---

### Исправлено

| # | Компонент | Проблема | Решение |
|---|-----------|----------|---------|
| 1 | Tests | SQLite не поддерживает ARRAY-тип | `SQLiteArrayType` bind/result processor (`e3722e8`) |
| 2 | Scripts | ruff E741 + import sorting в dev-скриптах | ruff auto-fix 23 ошибки → 0 (`e3c8ddd`) |
| 3 | CI | lint (ruff + mypy) и падающие тесты | Комплексное исправление (`177a961`) |
| 4 | Frontend | WebSocket URL определение в `useFleetEvents` | Исправлено (`2c562af`) |
| 5 | Android | Документация `LuaEngine` — ctx доступен как Lua-таблица | Исправлено (`a123404`) |
| 6 | CI | `PYTHONPATH`, alembic config path, gradlew +x | Серия фиксов (`befea81`, `a5b5692`, `425ec2d`) |
| 7 | Backend | `vpn_peers.status` отсутствовал в базовой миграции | Добавлен в baseline (`b25b49d`) |

---

### Deployment Notes

Новых обязательных переменных окружения нет.
Docker-образы: пересобрать backend и Android APK после merge.

```bash
# Пересборка backend
docker compose build backend

# Миграции (если обновлялись)
docker compose exec backend alembic upgrade head
```

---

## [4.0.0] — 2026-02-23

### Summary
Initial v4.0.0 platform release: full TZ-00 … TZ-11 implementation integrated into `develop`.
255 files changed, 25 779 insertions, 119 deletions across all subsystems.

---

### Added

#### TZ-00 — Infrastructure & CI/CD
- Docker Compose stack: `docker-compose.yml` + `docker-compose.full.yml` + `docker-compose.override.yml`
- Traefik reverse-proxy, nginx, PostgreSQL 15, Redis 7, Prometheus + Grafana
- GitHub Actions workflows: `ci-backend.yml`, `ci-android.yml`, `deploy-staging.yml`
- Pre-commit hooks (ruff, mypy, detect-secrets, commitlint)
- `scripts/generate_secrets.py` — one-shot `.env` secrets generator
- `scripts/create_admin.py` — idempotent super-admin bootstrapper
- `CODEOWNERS` and branch-protection rules

#### TZ-01 — Auth Service
- JWT access + refresh token pair (HS256) with 15-min access / 7-day refresh TTL
- TOTP-based MFA (`/auth/mfa/setup`, `/auth/mfa/verify`)
- RBAC: 7 roles — `super_admin`, `org_admin`, `operator`, `developer`, `viewer`, `api_key`, `pc_agent` — with PostgreSQL RLS enforcement
- API Key management (`/api-keys` CRUD)
- Audit log with RLS policies

#### TZ-02 — Device Registry
- Device CRUD with pagination and filtering
- Groups & Tags sub-resource
- Device status caching via Redis (`ONLINE/OFFLINE/BUSY/ERROR`)
- Bulk actions: assign group, add tag, change status
- Discovery endpoint — real WS RPC to PC Agent (`discover_adb` command)

#### TZ-03 — WebSocket Layer
- `ConnectionManager` with per-device fan-out
- Redis Pub/Sub router for cross-process messaging
- Backpressure: slow-consumer detection and disconnect
- Heartbeat: ping/pong with configurable TTL
- Typed event schema (`device.connected`, `device.status`, `stream.frame`, etc.)

#### TZ-04 — Script Engine
- DAG schema: nodes (action/condition/delay/loop), edges, validation
- Script CRUD (`/scripts`)
- Celery task queue with Redis broker
- Wave/batch execution: fan-out to device groups
- Progress API with SSE stream

#### TZ-05 — H.264 Streaming (Android)
- `MediaProjection` + `MediaCodec` encoder pipeline
- NAL unit framing over WebSocket binary
- Frame-drop policy under backpressure
- `WebCodecs`-based frontend decoder

#### TZ-06 — VPN / AmneziaWG
- `AWGConfigGenerator` — per-device WireGuard config
- IP pool manager with lease/release
- Self-healing monitor: reconnect on tunnel loss
- Kill-switch: iptables `SPHERE_KILLSWITCH` chain (Android side)
- REST API: `/vpn/peers`, `/vpn/pool/stats`, `/vpn/health`

#### TZ-07 — Android Agent
- Full Hilt DI architecture (`SphereApp` + WorkManager)
- WebSocket client with reconnect and binary frame handling
- Command handler: `adb_exec`, `screenshot`, `stream_start/stop`, `vpn_connect/disconnect`
- Live `SphereWebSocketClientLive` adapter wiring streaming module to real WS
- `KillSwitchManager` — iptables VPN kill-switch

#### TZ-08 — PC Agent
- `agent/` package: ADB bridge, topology discovery, telemetry, LDPlayer manager
- WebSocket client with JWT auth and command dispatch
- `pc-agent/main.py` launcher shim → `agent.main`

#### TZ-09 — n8n Integration
- Custom n8n node package (`n8n-nodes/`)
- Nodes: `SphereDevice`, `SphereScript`, `SphereEventTrigger`, `SphereDevicePool`
- OAuth2 + API Key credential types

#### TZ-10 — Web Frontend (Next.js 15)
- App Router layout with sidebar navigation
- Pages: Dashboard analytics, Devices, Groups, Scripts (DAG builder), VPN, Streaming, Settings
- `useDevices`, `useFleetStats`, `usePoolStats`, `useVpnHealth` hooks
- Auth loop fix: raw axios in `useInitAuth` to avoid interceptor recursion

#### TZ-11 — Monitoring
- Prometheus metrics middleware (request count, latency, active WS connections)
- Grafana dashboard provisioning
- Structured JSON logging (structlog)
- Health endpoints: `/health`, `/vpn/health`

---

### Fixed

| # | Component | Issue | Fix |
|---|-----------|-------|-----|
| 1 | Backend | VPN `/vpn/peers` returned 403 for super_admin | Replaced `require_role` with `require_permission("vpn:read")` |
| 2 | Backend | `GET /devices` 500 — `invalid input value for enum device_status_enum: ONLINE` | Added `values_callable=lambda x: [e.value for e in x]` to `DeviceStatus` column |
| 3 | Backend | Discovery service always returned `[]` | Real WS RPC via `PubSubRouter.send_command_wait_result("discover_adb")` |
| 4 | Backend | Missing `/vpn/health` endpoint | Added endpoint |
| 5 | Backend | `vpn_peers.status` column missing | `ALTER TABLE vpn_peers ADD COLUMN IF NOT EXISTS status VARCHAR(20) NOT NULL DEFAULT 'assigned'` |
| 6 | Frontend | `scripts.map is not a function` | Handle paginated `{items,total}` response: `data.items ?? []` |
| 7 | Frontend | Auth infinite redirect loop on token refresh | Raw `axios.post('/auth/refresh')` in `useInitAuth` bypasses interceptor |
| 8 | Frontend | `useDevices` passed `page_size`, backend expects `per_page` | Param renamed in hook |
| 9 | Android | `SphereVpnManager.connect()` was a TODO stub | Full wg-quick integration with exponential backoff and Mutex safety |
| 10 | Android | `StreamingModule` bound no-op WS stub — frames discarded | Bind `SphereWebSocketClientLive` adapter |
| 11 | Android | Duplicate `@HiltAndroidApp` class caused build failure | Cleared `SphereApplication.kt` — canonical app is `SphereApp.kt` |
| 12 | PC Agent | `pc-agent/main.py` was `asyncio.sleep(0)` stub | Launcher shim: `from agent.main import main; asyncio.run(main())` |

---

### Deployment Notes

```sql
-- Run once before deploying this release:
ALTER TABLE vpn_peers ADD COLUMN IF NOT EXISTS status VARCHAR(20) NOT NULL DEFAULT 'assigned';
```

Environment variables — no new required vars in this release.
Docker images — rebuild all services after merge (`docker compose build`).

---

## Previous releases

Earlier branch integration is recorded in Git history. The former merge log and walkthrough artifacts are not present in this checkout.

[4.1.0]: https://github.com/RootOne1337/sphere-platform/compare/v4.0.0...v4.1.0
[4.0.0]: https://github.com/RootOne1337/sphere-platform/releases/tag/v4.0.0

### Audit continuation — Bash Compose invocation (AUD-79)

- Use arrays for both full-deploy Compose overlays and preserve argument boundaries
  with the shipped newline/tab IFS; repair all ten command sites.
- Four failing-before regressions keep real initialization/options. All 37 deployment
  cases pass; full-stack/env-file/migration/APK/VPN acceptance remains open.

### Audit continuation — Windows Compose environment (AUD-80)

- Select generated `.env.local` before `.env`, with explicit absolute env/YAML paths
  in full-deploy and explicit env in normal start-dev config/build/up. Preserve
  process overrides; reject missing installation env instead of using ambient config.
- Seven new regressions; baseline five failures and twelve controls, then all 44
  deployment cases pass. Real Compose rendering uses synthetic files without services.

### Audit continuation — packaged bootstrap commands (AUD-81)

- Ship the administrator and enrollment CLIs in the production backend image.
- Add a mandatory image CI job with four independent stdlib runtime probes:
  two CLI validation paths, packaged Alembic head and non-root/read-only behavior.
  Baseline missing-file/module failures and corrected test-parser evidence retained.

### Audit continuation — full-deploy phase ordering (AUD-82)

- Wait for PostgreSQL/Redis before one-off migrations/admin/enrollment; start the
  application stack only after all succeed. Remove host migration fallback.
- Add production backend/frontend readiness probes and use Compose project health
  instead of fixed container names/host ports and a misleading success banner.
- 21 new regression cases; 21 baseline failures and 7 controls, then 65 deployment
  cases pass. Full daemon/SQL rollout and incompatible rolling migrations remain open.

### Audit continuation — startup enrollment identity (AUD-83)

- Share configured enrollment validation/SQL serialization between the CLI and dev
  startup. Select the operator organization explicitly; forward its slug in Compose.
- Prevent duplicate-key worker startup failures and accidental legacy-key creation.
  Report configuration/key conflicts without silently reactivating credentials or
  taking the development API down; preserve strict explicit CLI failures.
- 19 new startup regression cases and two Compose cases; 11 baseline failures /
  3 controls, followed by the complete 1466-case local suite.

### Audit continuation — existing installation credentials (AUD-84)

- Keep an existing `.env` when `.env.local` is absent during full-deploy, including
  headless/skip-secrets. Avoid silently shadowing retained credentials with a new file.
- Preserve local-file precedence and fresh generation; ten new cases exercise both
  shells. Four baseline failures / six controls; all 77 deployment cases pass.
- Actual database password rotation and persistent-volume recovery remain separate.

### Audit continuation — idempotent administrator bootstrap (AUD-85)

- Full-deploy uses create-only admin provisioning; existing credentials/role/MFA
  remain intact. Explicit direct CLI update remains available for intentional reset.
- Serialize concurrent organization/user bootstrap; report created/existing only
  after commit. Reject unknown or ambiguous outcome instead of presenting a candidate.
- Present newly committed credentials before enrollment; preserve the Bash credential
  record on retries. Fourteen SQL/shell/login cases and eight deployment cases added;
  9 baseline failures / 4 controls, then all 1498 local tests pass.

### Audit validation — packaged SQL bootstrap and process restart

- Retain a reproducible probe of the built backend image with fresh disposable SQL,
  real CLI/bootstrap/app lifecycle, login/device visibility and repeat in a new process.
- Add it to mandatory image CI separately from the four no-network probes and pytest.
  No new runtime defect claimed; full Compose/browser/APK/VPN acceptance remains open.
- Archive all four successful first-attempt CI runs for AUD-85 (`08338d3`, 1498 tests).

### Audit continuation — fresh full-deploy configuration (AUD-86)

- Default an absent/empty DEV_SKIP_AUTH to false in the full overlay, preventing
  Settings import failure with generated configuration. Keep strict backend parsing
  and the production overlay's forced false.
- Reproduce two failures / six controls through the real generator/Compose/Settings
  path; retain eight regression cases. All 93 deployment tests pass locally.

### Audit continuation — PostgreSQL initialization user (AUD-87)

- Remove hardcoded sphere ownership from the n8n database created by init.sql;
  use the configured entrypoint user's default ownership on fresh clusters.
- Reproduce PostgreSQL exit 3 for a custom POSTGRES_USER; retain two real container
  regressions for initial state and restart with preserved data. Both pass locally.
- Add mandatory CI coverage and document partially initialized volume limits;
  no existing data, password, role or application migration is modified.
