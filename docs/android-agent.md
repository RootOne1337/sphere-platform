# Android Agent

**23 декабря 2026 · Sphere Agent 1.3.8 / 10308.** [Показ после перезагрузки и обновление](operations/ANDROID-AGENT-1.3.8.md) · [Результаты проверок](operations/ANDROID-AGENT-1.3.8-QA.md) · [Как определить состояние игры](operations/BLACK-RUSSIA-UI-20261223.md). Просмотр зависит от версии Android и сохранённого выбора пользователя. Автозапуск агента проверяется отдельно.

**23 декабря 2026 · Sphere Agent 1.3.7 / 10307.** [Порядок запуска и проверки VPN](operations/ANDROID-AGENT-1.3.7.md) · [Результаты тестов](operations/ANDROID-AGENT-1.3.7-QA.md) · [Архив 1.3.6](operations/ANDROID-AGENT-1.3.6.md). Для LDPlayer используется сборка devDebug. Исторические результаты ниже относятся к указанным в них версиям.

**Исторический адресный canary, 22 октября 2026:** APK **1.2.85-dev / 10285** был
установлен на PH010/PH011/PH025/PH030: completed OTA и независимый SHA подтверждены на каждом в этом срезе.
17 offline не обновлены, обычный Android-канал сохранён. Полный Android CI прошёл
1277 тестов на debug-вариант, 0 failures/errors, 1 skip. Настроенный APK собран
в GitHub, передан зашифрованным и переподписан локально с сохранением payload.
Guard plan 4 прошёл на PH011 17 HTTP-ответов с локальным AWG1 peer, pause/resume,
crash isolation и явную очистку. Внешний WG даёт нестабильные повторные TCP/DNS;
его причина, мобильность, IPv6, нагрузка и production executor остаются открытыми.
[Поставка APK85](audits/2026-10-22/VPN-APK85-CLOUD-AND-ADDRESSED-DELIVERY.md) ·
[Конечный физический опыт](audits/2026-10-22/VPN-APK85-MAIN-CANARY.md) ·
[Физический опыт APK84](audits/2026-10-22/VPN-APK84-MAIN-CANARY.md) ·
[Поставка APK84](audits/2026-10-22/VPN-APK84-PH011-DELIVERY.md) ·
[Реестр наблюдений UI/API и устройств](operations/STATUS-REGISTRY.json).

Если локальная память не допускает Android build, проверен отдельный ручной
[путь облачной упаковки](operations/ANDROID-CLOUD-PILOT.md): полный CI остаётся
обязательным, настроенный APK выгружается только зашифрованным, подпись выполняется
локально. Проверки доставки не заменяют OTA и физический VPN pilot.

**Историческая установка, 12 октября:** UI/API `ed9d54d0`, пилотный APK
**1.2.60-dev / 10260**. Установленный SHA и completed OTA ранее проверены на
15 устройствах. Свежий срез после установки API: 14 онлайн сообщают10260,
семь офлайн; их свежая установка не подтверждается этим срезом.
Прямые видео и native DOWN/MOVE/UP PH010 повторно проверены на3015 и Tuna.
Удалённая PH025, физическая смена сети, совместный ввод и задержка картинки
остаются открытыми. [Установка и границы](audits/2026-10-12/APK-DOWNLOAD-AND-LOGIN.md) ·
[WORK-STATUS](operations/WORK-STATUS.md).

Для ручной установки войдите в веб → «Обновления» → «Скачать последний APK».
По умолчанию выбран `Android · пилот dev`; сервер выбирает последнюю опубликованную
версию именно этого канала при нажатии. Есть прогресс и отмена скачивания,
рядом ссылка на официальный LDPlayer. Скачивание не означает установку в эмулятор.
В срезе 22 октября обычный Android/dev канал не был продвинут и оставался 10209;
это не подтверждение его текущей версии. Плановая OTA проверяет свой канал; адресная установка и подтверждение результата описаны в
[OTA guide](operations/OTA-ADDRESSED-UPDATES.md).
UI hierarchy использует root `uiautomator dump`/XML/XPath, отдельный Appium
UiAutomator2 server не встроен. Разделы с прежними APK ниже — история своих дат.

> **Дополнение 4 октября 2026, после reboot и rollout в 17:14 UTC:** APK остаётся
> 1.2.44-dev / 10244. Новый API/UI c1a6e79 добавляет корреляцию RPC/этапов PNG
> через существующий Android APK и сервер. Remote 504 на display_before сохранён;
> отдельный recovery PNG 200 подтверждён hash chain и полным декодированием.
> Длительная утечка ОЗУ не аттестована. [Аудит хоста и RPC](audits/2026-10-04/HOST-RESOURCE-PRESSURE-AND-RPC-DIAGNOSTICS.md).

**Исторический follow-up: 4 октября 2026, 10:06 UTC+5. API/UI9716348**, APK10244 unchanged.
[Native PNG, управление и manual Android profile](audits/2026-10-04/DEVICE-CONTROL-AND-NATIVE-CAPTURE.md).
1117 frontend / 140 API cases в образах, schema178/140. PH025/PH010 original PNG accepted;
Android/server/file hashes matched. 14 online в конечном UI readback; первый remote504
и seven code1005 disconnects сохранены. Human native download/keyboard, UA2/nonroot,
full visual/latency/load/soak OPEN; original ledger34/7 не изменён.

> **Историческое наблюдение этапа XPath: 4 октября 2026, 05:55 UTC+5.** 14 доступных Android на
> **1.2.44-dev / 10244**, APK source ad34c12; 5 offline вне приёмки. Canary44 managed,
> normal/android-dev10209; stable promotion не принят. APK в этом этапе не менялся.
> API 9274e50 / UI 84750e3: root UI Automator/XPath через существующий APK SHELL;
> PH010 45 / PH025 49 узлов, 960×540, cleanup confirmed. Автоматическое чтение только
> в активном видимом инспекторе, 5 с после ответа, один запрос; при ошибке пауза.
> Полный сервер UIAutomator2 и nonroot путь пока не встроены. Canvas/game может
> раскрывать лишь поверхность. Нет host ADB/PC Agent; выбор не отправляет tap.
> Дерево/video независимы; lease 30 с с начала запроса; raw XML не публикуется в лог.
> UI readback сохранил 14 online/epochs в 7 срезах; ранее API gate 14→13/PH015 FAILED.
> [Контракт и пределы](audits/2026-10-04/UI-HIERARCHY-INSPECTOR.md) ·
> [APK44 native rollout](audits/2026-10-03/OTA-SIGNER-COMPATIBILITY.md) ·
> [Каноническое состояние](operations/CURRENT-STATE.md). Browser/latency/soak OPEN.

> **Состояние на 1 октября 2026:** source **1.2.40 / 10240**, APK source 68155c1.
> Configured debug planar=true/GPU=false, прежний pilot signer/package.
> SHA256 `c612fba1e4a537ab1a0d9951e520bbd4063c3548308a4ebc31b72b59fa735a70`.
> Один addressed OTA PH010 и remote PH025 completed, installed 10240 и
> recovered_after_process_restart=true; свежая online version подтверждена.
> Configured Dev/Enterprise: **783 tests каждый, 782 passed / 1 skipped**,
> zero failures/errors, обе собраны. Code CI 8d64ca4 success всех трёх слоёв.
> Default planar/GPU=false, normal/global OTA и GitHub latest aliases не
> продвигались. Это pilot canary, не production-signed release или fleet rollout.
> [Codec lifecycle fix](audits/2026-10-01/ENCODER-CALLBACK-OWNERSHIP.md) ·
> [Artifact/OTA/native evidence](audits/2026-10-01/CALLBACK-LIFECYCLE-CANARY.md) ·
> [Текущее состояние](operations/CURRENT-STATE.md).

> **Исторический native trial 10240:** PH010 — 299 pictures/10 s, native 960×540;
> PH025 — 5 Hz, first picture 9.844 s, startup-окно 4 pictures/10 s, следующее 21/10 s.
> Свежий post-encoding heartbeat получен; поздний read содержит старый snapshot.
> Browser draw/input latency и Android 14+ projection recovery ещё не приняты.
> Независимый decode 462/462 относится к предыдущей 10239, не к новому APK.
> [Методика и ограничения](operations/CODEC-INPUT-CANARY.md) ·
> [Release gates](audits/2026-09-28/ANDROID-RELEASE-READINESS.md).

> **Web follow-up:** UI 8f615c6 на 3015 привязывает APK diagnostics к device/auth
> session, ограничивает polls и обновляет snapshot age между ответами. Сохраняет
> [static-screen input](operations/STATIC-STREAM-INPUT.md) и
> [Back/Home/Recents/Menu](operations/ANDROID-NAVIGATION.md) через существующий
> root-dependent command contract. Frontend **73 suites / 582 tests**.
> Browser visual review blocked URL policy; native receipt не является
> измерением input-to-visible latency.

### Исторический pilot snapshot — 14 сентября 2026

Signed APK **`343c6e8`, 1.2.5-dev / 10205** is
installed on both owned Android 9 devices through authenticated server OTA and
the APK's own `su`, with no ADB install/manual permissions or app launcher.
It fixes a native SIGSEGV caused by frame copying racing with capture teardown.
Ten native lifecycle cycles (6 + 4), screen motion, overlapping viewers and
automatic projection stop pass with unchanged PIDs. Installed hashes match;
no new crash entries appeared after OTA in the observed logs. Full JVM suite:
560 tests; signed dev/enterprise: 74 selected tests each.

The new backend `fa099aa` also fixes unsolicited capture restarts every Redis
read timeout on a static display: 75 s of paired viewing preserves both PIDs,
24/24 commands, online presence and one start per device. These are short pilot
regressions, not a farming soak, universal Android guarantee or fleet capacity.
[Current artifact](operations/LOCAL-PILOT.md) · [Capture lifecycle evidence](audits/2026-09-05/ANDROID-CAPTURE-LIFECYCLE.md) ·
[Idle recovery](audits/2026-09-05/STREAM-IDLE-RECOVERY.md).

Earlier 1.2.4 trials verified interrupted/overlapping OTA cleanup and autonomous
Android reboot recovery in 21.094 s. Those results remain tied to that revision;
they are not claimed as a repeated reboot drill on 1.2.5.
[OTA recovery](audits/2026-09-05/ANDROID-OTA-RECOVERY.md) · [Boot recovery](audits/2026-09-05/ANDROID-BOOT-RECOVERY.md).

Developer and operator guide, checked against the audit branch on **11 September
2026**. The audit is ongoing; production readiness and compatibility with every
Android device have not been established. Findings, reproduction evidence and
remaining blockers are in the [audit report](audits/2026-09-05/AUDIT-REPORT.md).

For the separate Windows installation started on 12 September, use the
[local pilot handoff](operations/LOCAL-PILOT.md). Its dev debug APK has a separate
application ID, local enrollment key and discovery URL; normal dev/enterprise
artifacts are not configured for that isolated installation.

## 1. Overview

The Kotlin APK connects managed devices to Sphere Platform, executes DAGs and
input commands, captures screens and manages WireGuard-compatible tunnels.
The long-lived agent channel uses Android's declared `specialUse` foreground
service subtype; screen capture has a separate `mediaProjection` service.
WorkManager's short recovery work still uses `dataSync` and remains subject to
Android execution quotas. Watchdogs and foreground declarations are recovery
mechanisms, not an uptime guarantee.

The current build declares **minSdk 21**, **targetSdk/compileSdk 35**.
The app-scoped VPN requires API 23+ for Android Keystore and the verified
native provider. The optional privileged operations require a separately
authorized device. Check the [1.3.6 compatibility notes](operations/ANDROID-AGENT-1.3.6.md)
for test scope, enrollment, recovery and release limitations.

## 2. Architecture

| Component | Current responsibility |
| --- | --- |
| `ScreenShareSession` / `ScreenCaptureService` | Coordinate viewer demand, local approval, pause and final stop |
| `SetupActivity` / `AgentDashboard` | Show enrollment or device status when opened manually |
| `InitialAccessActivity` / `InitialAccessPlan` | Offer supported permissions once after enrollment on a new installation |
| `AgentHealth` / `AgentDiagnostics` | Keep eight process-local events and sample diagnostics on demand |
| `BootReceiver` / `BootRecoveryJobService` | Request background recovery without launching the menu |
| `SphereAgentService` | Starts the dispatcher, network monitor, management WS and config watchdog; closes service resources on destruction |
| `DeviceCommandHandler` | Compatibility facade around `CommandDispatcher` |
| `SphereWebSocketClient` | Management connection, target-bound server auth acknowledgement, reconnect and stale-listener fencing |
| `CommandDispatcher` | Command validation, control target matching, ACKs, journal and DAG dispatch |
| `CommandJournal` | Encrypted durable DAG receipts, duplicate replay and terminal-result retention |
| `DagRunner` / `LuaEngine` | Node routing, loops, retries, control checkpoints and Lua actions |
| `AdbActionExecutor` | Root/device actions; ambiguous pipe delivery is surfaced without automatic resend |
| `StreamingManagerImpl` / `ScreenCaptureService` | MediaProjection/MediaCodec screen capture and binary frame transport |
| `ZeroTouchProvisioner` / `DeviceRegistrationClient` | Configuration discovery and backend device registration |
| `AuthTokenStore` | Management origin, device identity and persisted access/refresh credentials |
| `ConfigWatchdog` / `ServiceWatchdog` / workers | Configuration polling and service recovery attempts |
| `SphereVpnManager` / `KillSwitchManager` | Root `wg-quick` and firewall operations |
| `OtaUpdateService` | APK download, SHA-256 validation and installation request |

Hilt modules are `AppModule`, `NetworkModule`, `StreamingModule` and `LuaModule`
in [the DI directory](../android/app/src/main/kotlin/com/sphereplatform/agent/di).
Source under [the agent directory](../android/app/src/main/kotlin/com/sphereplatform/agent)
is authoritative for component contracts.

## 3. Build Instructions

Use JDK 17 and Android SDK platform 35 with the committed **Gradle 8.9 wrapper**.
The candidate catalog pins AGP 8.7.3, Kotlin 1.9.23 and KSP 1.9.23-1.0.19. AGP
8.7 aligns with compileSdk 35 while the project retains its previously working
Kotlin/KSP processor stack. A trial KSP2/Hilt combination failed during code
generation and was removed; the coordinated migration is tracked in the
[release-readiness audit](audits/2026-09-28/ANDROID-RELEASE-READINESS.md).

From `android/`:

```bash
./gradlew --no-daemon :app:assembleEnterpriseDebug
./gradlew --no-daemon :app:testEnterpriseDebugUnitTest
# All debug flavors / all unit-test variants, as used by CI:
./gradlew assembleDebug
./gradlew test
# Release packaging must have a valid managed signer configured.
./gradlew assembleEnterpriseRelease
```

On Windows use `gradlew.bat`. Set `JAVA_HOME` and `ANDROID_HOME` for the chosen
local JDK and SDK. The enterprise debug artifact is:
`app/build/outputs/apk/enterprise/debug/app-enterprise-debug.apk`.

| Variant | Application ID | Provisioning defaults |
| --- | --- | --- |
| Enterprise release | `com.sphereplatform.agent` | Server/device defaults blank; an enrollment key and config URL can be injected explicitly at build time |
| Enterprise debug | `com.sphereplatform.agent.debug` | Same enterprise flavor settings; debug is a distinct installed package |
| Dev debug | `com.sphereplatform.agent.dev.debug` by default | Development server from build configuration; config URL and enrollment key are explicitly supplied, HTTP permitted |

These packages have separate app storage. Installing another flavor is not a
credential/journal migration. Release has shrinking/minification enabled; a
debug test result does not validate release shrinking or release installation.

### Signing for release

[The existing Gradle configuration](../android/app/build.gradle.kts) reads:

- `SPHERE_KEYSTORE_PATH` — path to the managed signing keystore;
- `SPHERE_KEYSTORE_PASSWORD` — keystore password;
- `SPHERE_KEY_ALIAS` — mandatory alias;
- `SPHERE_KEY_PASSWORD` — key password.

Provide all four through a protected release environment/secret manager, then run
`./gradlew :app:assembleEnterpriseRelease`. Release-shaped Gradle tasks now fail
when the keystore is missing instead of emitting an unsigned APK. Keep signing
material out of Git and chat. Before rollout, verify the package, version, SHA-256
and signer against the established production certificate; a different signer
cannot update an already installed package in place.

[Android CI](../.github/workflows/ci-android.yml) runs unit tests/lint and builds
debug plus both signed release smoke variants with a disposable CI-only key. It
uploads debug APKs and test reports only; a CI smoke signature is never a
production-signing identity. The tag [release workflow](../.github/workflows/release.yml)
requires the production keystore and pinned signer fingerprint, and attaches the
verified enterprise APK and SHA-256 checksum. Neither workflow proves installation,
OTA delivery or runtime behavior on a physical/remote device.

The source version is defined by [android/version.properties](../android/version.properties)
and read by Gradle; it is not evidence of an installed APK or published channel.
In the 28 September source snapshot the candidate was `1.2.35 / 10235`. At that
point local release packaging was verified with a disposable non-production
certificate after confirming that a release task fails when signing inputs are absent. Those temporary APKs and the
keystore were removed; use only a production-signed artifact with the established
certificate for in-place update. See the dated [release-readiness audit](audits/2026-09-28/ANDROID-RELEASE-READINESS.md)
for exact test/lint counts and the remaining OTA/device gates.

## 4. Configuration

`ZeroTouchProvisioner.discoverConfig()` uses the first accepted source:

1. Managed configuration: `sphere_server_url`, optional `sphere_fallback_server_url`,
   `sphere_api_key`, `sphere_device_id`.
2. `sphere-agent-config.json` in shared external storage, app external files,
   then app internal files, subject to actual storage access.
3. The HTTP configuration endpoint from `BuildConfig.CONFIG_URL`.
4. `BuildConfig.DEFAULT_SERVER_URL` / `DEFAULT_API_KEY` fallbacks, only when signed
   discovery is not configured.

With configured signed discovery, HTTP discovery accepts a verified signed route
set and does **not** fall back to unsigned HTTP or baked defaults when verification
fails. Explicit managed configuration and local files still precede discovery.
Signed or configured bootstrap requires an explicitly injected enrollment key;
see [signed discovery](architecture/ANDROID-SIGNED-DISCOVERY.md) for trust and
build-time constraints.

`SetupActivity` also supports manual setup and the `sphere://enroll` deep link.
`AutoEnrollmentWorker` attempts discovery/registration in the background. Local
files and setup therefore remain supported; no `res/values/config.xml` backend
URL override is used by this configuration chain.

Enterprise and dev `CONFIG_URL` are set explicitly from `SPHERE_CONFIG_URL` at
build time, otherwise blank. Dev's server default may read `SERVER_PUBLIC_URL` from
the root `.env`; configured bootstrap values and enrollment keys are installation-specific.
After AUD-73, HTTP discovery is a cancellable public request: no device credentials,
10-second HTTP deadline and a 64-KiB response bound before parsing. Periodic/forced
watchdog checks share one request; stop and local route changes invalidate its
response. See the [discovery recovery contract](architecture/ANDROID-DISCOVERY-RECOVERY.md)
for lifecycle and configuration; AUD-74 adds the
[saved routes and ACK-gated selection](architecture/ANDROID-SAVED-ROUTES.md).
Distribution/trust of enrollment keys and mutable remote configuration remains
part of the security audit; development defaults are not a production policy.

An illustrative local configuration shape is:

```json
{
  "server_url": "https://management.example",
  "fallback_server_url": "https://management-backup.example",
  "api_key": "<provisioned enrollment credential>",
  "device_id": "<assigned device UUID>"
}
```

Device auto-registration calls `POST /api/v1/devices/register` and persists the
returned device ID, access token and refresh token. Refresh uses
`POST /api/v1/devices/refresh`; the backend binds credentials to an active
device and rotates refresh material. AUD-69/70 add a persisted operation UUID for
recovering a lost response; see the [refresh recovery contract](security/device-refresh-recovery.md). Legacy credentials from before this audit's
migration require re-enrollment. Do not duplicate enrolled app storage across a
fleet: identity and outstanding receipts belong to one device.

## 5. Deployment to Devices

Select an explicit isolated device serial and the intended flavor/package. For a
prepared test device, from `android/` the installation command shape is:

```bash
adb -s <test-device-serial> install -r app/build/outputs/apk/enterprise/debug/app-enterprise-debug.apk
```

This is an operator instruction, not a record of a successful installation in
this audit. The audit did not modify the user's existing emulator. Validate
provisioning, root/other capabilities, notification/background behavior and screen
capture permission for the actual device image. Manifest entries alone do not
prove that privileged installation, log reading or persistent execution works.

Deploy compatible backend workers before enforcing explicit control targets in
the APK. Preserve/migrate credentials and command receipts deliberately. See
[the rollout contract](security/task-control-protocol.md) for mixed-version limits.

In the historical pilot snapshot backend **`1310016`** routed REST start/stop/keyframe
through the owning agent worker. Native start/stop effects passed on both Androids
in that observation; viewer WebSocket/frame relay and stream status then required
cross-worker repair. Those results do not establish the installed state or current
browser video acceptance.
[Server-side report](audits/2026-09-05/STREAM-CONTROL-ROUTING.md).

## 6. OTA Updates

**Pilot status, 13 September:** latest **android/dev 10204 / 1.2.4-dev** is
published; previous 10203 is retained. Both Androids downloaded/self-installed
the latest APK through their own authenticated HTTPS connection and root.
Root must already be authorized for the app itself. The periodic worker is
enqueued on both devices every six hours; the complete natural interval was
not waited during native acceptance. Future builds need explicit artifact and
metadata publication; local LATEST and Git commits alone do not release OTA.
[Native evidence and remaining gates](audits/2026-09-05/ANDROID-OTA-RECOVERY.md).

`OTA_UPDATE` uses `download_url`, `version`, `sha256`, a positive `version_code`
and optional `force`. Before install, current source restricts download to an HTTPS
origin matching a saved management route including port, limits the APK to 200 MiB,
checks its SHA-256 and inspects the actual archive. `OtaApkVerifier` checks package
identity, version name/code, supported minSdk, a version strictly newer than the
installed package and equality of the current signer sets. `force` does not bypass
these verifier checks. The guarded legacy signer fallback is limited to its explicit
v2-only policy. Android's installer remains the final authority; signer rotation is
a separate policy and acceptance, not implied by matching an ancestor certificate.

The agent tries root `pm install`, then PackageInstaller when root installation is
unavailable, and verifies installed version or reports that user action is required.
A transport failure during download may retry once over HTTP/1.1; this is not an
automatic repetition of a physical install. Checksum and signer matching do not
alone establish trusted publishing, safe redirects, production rollout or recovery
on every Android version. Interrupted-file cleanup, cancellation and serialized
attempts are described in AUD-107. A command receipt is not proof that the new APK
booted and reconnected; use the [addressed OTA runbook](operations/OTA-ADDRESSED-UPDATES.md)
and fresh evidence from the target.

Source: [OtaUpdateService](../android/app/src/main/kotlin/com/sphereplatform/agent/ota/OtaUpdateService.kt)
[payload](../android/app/src/main/kotlin/com/sphereplatform/agent/ota/OtaUpdatePayload.kt),
and [APK verifier](../android/app/src/main/kotlin/com/sphereplatform/agent/ota/OtaApkVerifier.kt).

## 7. Command Reference

The management endpoint is **`/ws/android/<device_id>`**. After opening the socket,
the APK sends `{"token":"<access token>"}` as its first text message; the token is
not a query parameter. The socket being locally open does not prove completion
of server-side authorization. Reconnect, refresh and server acceptance must be
verified as separate events.

The backend authenticates before loading the target device and binds the verified
organization to each fresh SQL Session used by task progress, start receipts,
terminal results and device events. `result_ack` is sent only after the owned task's
SQL commit. Under runtime RLS credentials, duplicate results after reconnect preserve
the first terminal outcome and do not count the batch twice. See the
[credential/RLS contract](security/device-credential-bootstrap.md) for migration
grants, session boundaries and remaining delivery risks. These server-side ASGI
regressions do not establish APK process/OS behavior or network failover.

Ordinary commands use the following envelope; timestamps here are illustrative
and senders must supply current UTC epoch seconds:

```json
{
  "type": "TAP",
  "command_id": "<command UUID>",
  "signed_at": 1788717000,
  "ttl_seconds": 60,
  "payload": {"x": 10, "y": 20}
}
```

Replies use `type: command_result`, the same `command_id`, and status `received`,
`running`, `completed` or `failed`, with optional `error` and `result`. The old
`command.execute`/`correlation_id`/`data.cmd` examples do not describe this dispatcher.
See [command models](../android/app/src/main/kotlin/com/sphereplatform/agent/commands/model)
and [CommandDispatcher](../android/app/src/main/kotlin/com/sphereplatform/agent/commands/CommandDispatcher.kt)
for exact payload fields. DAG action fields can differ from direct commands
(for example, DAG `key_event.keycode` versus direct `KEY_EVENT.key_code`).

`EXECUTE_DAG` carries `payload.dag` or a cache identity plus a retrievable DAG;
explicit DAG content is authoritative. `payload.timeout_ms` takes precedence over
the DAG timeout. Receipts are persisted before execution; terminal DAG results are
retained until `result_ack` follows the backend PostgreSQL commit. Duplicate
receipts replay the saved outcome. Interrupted execution has an explicit unknown
outcome and is not automatically repeated.

`CANCEL_DAG`, `PAUSE_DAG` and `RESUME_DAG` require `payload.task_id` identifying
the active DAG and a distinct control command ID. Controls are checked before
individual actions/retries, including nested loops. An observed cancel after the
final action gives a failed DAG result. Paused bodies resume or exit on cancel;
node/global timeout budgets keep running. A control ACK records acceptance,
not physical stop. [Full control contract](security/task-control-protocol.md).

The journal has a 512-receipt / 1 MiB cap and rejects new DAGs when full.
Acknowledged receipts are eligible for pruning after seven days from creation;
unacknowledged results remain retained until the backend commit acknowledgement. A loop retains at most 200 diagnostic entries while
continuing its configured actions under explicit iteration/depth/timeout limits.
The receipt and log bounds are not a whole-process memory budget or exactly-once
physical execution guarantee.

Streaming control is handled separately: `start_stream`, `stop_stream`,
`viewer_connected` and `request_keyframe`; live input includes `touch_tap` and
`touch_swipe`. These are not the ordinary command envelope shown above.

## 8. VPN Integration

The optional app-scoped provider uses a separate process and a user-approved
Android VPN service. APK 10301 rejects managed VPN configuration below API 23.
A system grant alone does not establish a tunnel. Verify the provider phase,
a fresh peer handshake, scoped routing and actual data transfer independently.
A retained guard with unknown or inconsistent state needs reconciliation.

`VPN_CONNECT` carries plaintext tunnel configuration in `payload.config` and
optionally `payload.endpoint` for the kill-switch setup. Disconnect/reconnect use
`VPN_DISCONNECT` / `VPN_RECONNECT`. `SphereVpnManager` writes app-private config,
invokes root `wg-quick` and checks the interface. This requires actual root/tool
availability and is not a verified userspace VPN implementation for every phone.

Backend lease allocation, router state and APK tunnel state are separate. The
server command publisher remains a stub on the audited path; SQL/mock-router
success does not establish a device tunnel. Follow the
[VPN lease design and residual risks](audits/2026-09-05/VPN-LEASE-DESIGN.md).

## 9. H.264 Streaming

Open the app from the launcher after a fresh install. Once it is enrolled and
online, the app offers notification access on API 33+, VPN preparation when
supported, an optional local root check and the Android screen sharing prompt.
The prompts are separate and a declined step does not repeat on future launches.
The screen prompt requires enabled notifications. Once sharing is ready, the
launcher closes. Upgrades and background recovery leave the prompts closed.

The site can request video while the agent is online. Without a live projection
session the device shows a dashboard action and, when permitted, a notification.
Open **Screen sharing** locally to request a new session. The agent can respond
to a viewer already waiting on the same connection. Selecting one app in Android
limits the shared content to that app.

* One visible [projection session](https://developer.android.com/media/grow/media-projection#user_consent)
  supports repeated authorized connections. Several viewers share the same video.
  The server normally waits two seconds after the final viewer disconnects before
  sending a stop if nobody has reconnected.
* A server stop or control connection loss detaches the display surface, releases
  the encoder and updates the notification. A later viewer request can resume
  delivery on that virtual display without a new prompt.
* Revoke access on the dashboard or in the notification to end the session.
  A system stop, process death or reboot requires fresh approval. Tokens stay in memory.

Screen capture runs through `ScreenCaptureRequestActivity`, `ScreenCaptureService`
and `StreamingManagerImpl`, with MediaProjection and MediaCodec. The dispatcher
requests a keyframe when a viewer connects. Presence/pong can work while capture
is broken; test connection and video delivery separately.

On API 21–22, devices that expose only the original Google software AVC encoder
use 224×400 or 400×224. Other devices keep their usual capture geometry.
On Android 9 x86 and x86_64 the agent can keep one drained ImageReader while
the display is detached. It releases the queue when size, format or display
ownership changes or the screen session ends. The notification and Android
privacy indicator can remain visible during a pause. Check the display state and
browser counters to distinguish an approved session from delivered frames.

Isolated viewer and reboot tests cover the [listed configurations](operations/ANDROID-AGENT-1.3.6-QA.md).
Codec backpressure, extended recovery and physical device testing remain open. No verified FPS,
bitrate capacity, per-device RAM/CPU, battery usage or 10–64-emulator host capacity
is established as a general fleet guarantee by this audit. Historical per-device
frame measurements above remain specific to their dated trials. Start the future
load matrix with idle connections, then DAG actions, then selected concurrent streams. Retain per-device and host
measurements plus failure/reconnect timings.

### Stream and crash diagnostics (25 September 2026)

The current source adds Android capture, encoder-surface, MediaCodec output,
intentional FPS-throttle, and local WebSocket-queue counters to the periodic
heartbeat. The authenticated operator endpoint
`GET /api/v1/devices/{id}/stream-diagnostics` returns only the latest validated
snapshot. The configured Redis TTL is 24 hours, not a guarantee that a snapshot
survives Redis loss, eviction or explicit clearing. The API requires online/busy
presence with a heartbeat no older than 75 seconds and a snapshot no older than
75 seconds for `active_report`. With a fresh heartbeat and no snapshot it returns
`not_streaming`; with an old snapshot or stale/missing presence and a snapshot it
returns `stale`; without fresh presence or snapshot it returns `unavailable`.
These are server interpretations of reports, not proof of capture, delivery or
rendering. Version 1 agents remain readable,
but have no capture/surface counters. See the
[evidence, field semantics, and acceptance limits](audits/2026-09-25/ANDROID-STREAM-OBSERVABILITY.md).

`active_report` means the APK reports an active local capture session. It is not
evidence that the server received an IDR/P-frame or that a browser rendered it.
The per-device stream page's opt-in diagnostics panel compares those counters
with browser packet validation, NAL types, WebCodecs submissions/outputs and
canvas callbacks. A shared frame ID and server-side byte/NAL receipt are still
absent; a mismatch narrows the boundary but does not prove which network hop
dropped a particular frame.

The periodic log uploader now includes the persisted uncaught-crash file and
removes only the uploaded unchanged snapshot after a successful response. It
tries the persisted management routes after transport, 404 or 5xx failures and
does not send the same credential to a second route after 401, 403 or 429. Its
complete UTF-8 body is capped at 480 KiB, below the backend's 512 KiB entry
limit; failed uploads retain crash evidence. The Android app log tail and crash
file are bounded on-device. The backend currently keeps daily files for 30 days
and caps each daily file at 50 MiB, but does not enforce a total per-device or
global log-storage quota; treat that as an open capacity/retention risk.

Android `READ_LOGS` is signature/privileged. This APK runs `logcat` as its app
UID and does not elevate that command through `su`; even on a rooted emulator it
does not promise access to native crash, ANR, LMK, system, or other-app buffers.
The APK collects Sphere-visible output and its own Java/Kotlin uncaught-exception
file. Broader buffers need a separately authorized root/MDM collector or
host-side ADB access. See
[Android's permission model](https://developer.android.com/reference/android/Manifest.permission#READ_LOGS).

The agent uses Android receivers, a persisted job, WorkManager and an
inexact alarm for recovery. A stopped package, background restrictions,
Doze or an OEM policy can delay or prevent a restart. Startup does not invoke
the old root setup or grant projection access. A user can request a read-only
root check from the dashboard. Prior device-level changes from older versions
are outside this update.

The local rotating log holds five 512 KiB segments. The separate lifecycle
log is capped at 64 KiB and the crash log at 256 KiB. Queue overflow and
write errors have independent process counters. Common credential fields
are masked before storage and upload. Treat log tails as sensitive even
after filtering. See [retention and diagnostic scope](operations/ANDROID-AGENT-1.3.6.md).

## 10. Troubleshooting

| Symptom | Inspect first |
| --- | --- |
| Registration/refresh rejected | Management origin, active device/tenant binding, credential migration and API response; redact tokens |
| Socket reconnects continuously | Authorization close/failure, DNS/network changes, current config source and generation-specific logs |
| Duplicate DAG appears stuck | Existing active/durable receipt, busy/full journal and pending backend commit acknowledgement |
| Cancel/pause appears ineffective | Target UUID/control receipt, action checkpoint, current root/Lua call and node/global timeouts |
| Task failed after pipe error | Unknown root delivery; reconcile device state before scheduling a new action |
| Device connected but video absent | Check Screen sharing, app and channel notifications, then check viewer demand, service and keyframes |
| VPN SQL row exists but no tunnel | Publisher implementation, router inventory, root/wg-quick and actual device interface |
| OTA command accepted but old version runs | Installed package/flavor, signer, installer outcome and post-update enrollment/reconnect |

Do not clear credentials or command journals as a generic reconnect repair:
this can discard identity and unresolved execution evidence. Diagnostic uploads
can contain sensitive data; removal of raw `typeText` logging does not certify
all Lua, shell, historical or uploaded logs.

## 11. Security Notes

The audit has added device/tenant authorization, refresh rotation, origin-bound
automatic HTTP credentials, durable receipts, control targeting/checkpoints and
root unknown-outcome handling. Scope and residual risk are recorded per finding
in the audit report. Remaining priorities include durable server cancellation,
real RLS roles, provisioning trust, OTA recovery, other log surfaces and full
runtime verification. These controls do not certify every endpoint or dependency.

## 12. Verified audit snapshot

**354 enterprise debug JVM tests passed**, with zero failures/errors/skips across
28 suites. Eleven new regressions first failed before the two loop/control fixes:
log-cap action loss, error handling past the cap, coroutine cancellation, wire
cancel/pause in nested bodies, retry/final-action boundaries and durable replay.
Evidence: [loop before](audits/2026-09-05/evidence/android-loop-before.txt),
[loop after](audits/2026-09-05/evidence/android-loop-after.txt),
[controls before](audits/2026-09-05/evidence/android-control-boundaries-before.txt),
[full suite after](audits/2026-09-05/evidence/android-control-boundaries-after.txt).

The historical combined backend/PC/local-service/deployment snapshot passed **1334 tests**,
with **69.31%** backend coverage. It includes 453 PostgreSQL/Redis cases and
15 new post-auth Android runtime-role cases (AUD-61). JVM/MockWebServer and isolated PostgreSQL/Redis
checks exercise real runtime logic but replace device/network boundaries.

Real APK-to-backend runtime remains incomplete: automatic approval review
rejected starting the isolated local API with `blocked by policy`; no workaround
was used. OS/process death, physical-device behavior and fleet capacity remain
unverified. Track the latest PR checks on the actual revision; a build or unit
suite alone does not close these requirements.


### Fleet reconnect policy (AUD-67 and later source)

The first retry now waits 1–2 seconds with independent equal jitter; exponential
windows cap at 15–30 seconds. Clean server closes also enter a retry window instead
of reconnecting immediately. Stop and forced reconnect retain their existing wake
channel. Current source also opens a 60-second circuit after ten consecutive
transport failures; short authenticated sessions retain retry debt until a
60-second stable transport window, whereas authentication rejection has a separate
path. Forced reconnect can wake the loop. These limits describe retry scheduling,
not command latency or a recovery SLO. Three new tests execute the real client
loop/backoff with socket doubles and virtual time; the suite contained 347 tests at
AUD-67, 354 at AUD-70 and 362 at AUD-71. Older APK builds retain their
old policy until updated. Saved secondary routes were added later in AUD-74 below;
jitter alone is not a backup channel or proof of network failover.


## Refresh recovery after response loss (AUD-69/70)

The APK commits `refresh_rotation_id` on the IO dispatcher before calling refresh.
Retries reuse the persisted UUID and original token. Backend migration
`20260910_device_refresh_retry` retains one operation and returns the same unconsumed
successor without extending its expiry. The token tuple and intent removal share one
preference edit; stale responses cannot overwrite re-enrollment or cleared credentials.

Seven new memory/disk/HTTP-boundary cases pass; the suite at AUD-70 was **354 tests / 28
suites**. This is not a physical process-death/keystore test. Deploy migration and
all backend workers before APK; preserve app data and signing identity. Older
servers do not guarantee response recovery. The feature does not recover an
already-lost legacy rotation, initial enrollment or expired refresh credentials.
The saved-route mechanism added later can retry an uncertain refresh on another
configured route to the same backend installation; see AUD-74 below.

## Refresh deadlines and cancellation (AUD-71)

Refresh now uses asynchronous OkHttp with cancellation wired to that specific Call.
Its own 10-second deadline returns the stored token and releases the refresh mutex
while cancelling HTTP. Parent cancellation propagates to stop the caller. Callback
parsing closes the bounded response body and cannot save credentials; the active
coroutine checks current state before saving. An uncertain operation retains its ID
for recovery on the next attempt. The shared WS client's timeouts are unchanged.

Eight new JVM cases cover a hung request, stop, late body, outer timeout, 64 parallel
callers with one cancelled waiter, and malformed/oversized/incomplete responses.
Initial reproduction: four failures and one passing control; the AUD-71 enterprise
debug snapshot contained **362 tests / 29 suites**. These are real OkHttp calls with synthetic
interceptors/bodies, without sockets or a hardware fleet. Waiting for the mutex and
blocked preference/keystore IO are not bounded by an HTTP deadline. Physical Android
network/OS behavior remains unmeasured; see the
[full recovery contract](security/device-refresh-recovery.md#тайм-аут-и-остановка-refresh-aud-71).

## Confirmed WebSocket authentication (AUD-72)

Transport open now sends only the token. The APK becomes connected and starts result
replay only after `auth_ok` with the current device ID and numeric protocol version
1. The 20-second WS deadline includes waiting for this acknowledgement; a silent
server cannot leave the APK apparently connected. Invalid acknowledgements and
application data arriving before auth do not reach command execution. Auth rejection
invalidates the cached access-token expiry and enters a separate retry path; it does
not guarantee immediate refresh or success. Ended generations are invalidated
before backoff, including late callback races before coroutine cleanup runs.

The backend emits the acknowledgement after identity/tenant/device checks and
before publishing the socket to command producers. It confirms authentication,
not readiness of every dependency or SQL commitment of a task result.

Initial baseline: 10 failures / 2 controls in 12 new JVM cases, 5 failures / 3
controls in eight non-owner SQL/ASGI cases. The AUD-72 Android snapshot adds four
callback/binary regressions: **378 tests / 30 suites** passed. Prior lifecycle tests
now establish server acknowledgement before testing an active channel.

Deploy **all backend workers before APK**, preserving app data and signing identity.
An older backend without `auth_ok` cannot confirm a new APK; it will reconnect on
deadline. [Wire protocol, rollout and evidence](architecture/ANDROID-CONNECTION-PROTOCOL.md).
Saved secondary routes are implemented by AUD-74 below; physical Android sockets
and fleet recovery remain unmeasured.


## 16. Discovery recovery (AUD-73)

The AUD-73 enterprise debug snapshot passed **399 tests / 31 suites**, including
21 new discovery cases. Initial baseline: nine failures / four controls. Public
HTTP, cancellation, single-flight checks, stop/restart and local route revisions
are covered with Robolectric and synthetic transport. AUD-74 extends this with saved
route candidates and ACK-gated selection, below. [Current contract and evidence](architecture/ANDROID-DISCOVERY-RECOVERY.md).

## 17. Saved management routes (AUD-74)

The APK retains primary/fallback URLs and its last selected address. A failed
attempt advances to the next saved route, including token refresh on that route;
neither GitHub nor fresh discovery is required. Selection is accepted only after
the expected device-bound `auth_ok`, before result replay. A config update cannot
disconnect a healthy authenticated socket. Late callbacks and changed local route
revisions cannot promote an obsolete connection.

Configure `fallback_server_url` in provisioning JSON/HTTP config or
`sphere_fallback_server_url` in MDM. Already enrolled agents read route-only MDM or
local files at service start without a bootstrap key. Initial enrollment still
requires a key; local JSON accepts `api_key` or the generator's `enrollment_api_key`.
Successful LAN registration preserves its request address, recording a different
advertised server URL as fallback unless an explicit backup was supplied.

Both addresses must belong to the same installation and credential/task state.
One extra URL does not supply a second backend, database or command protocol.
[Configuration examples, rollout, pinning and persistence limits](architecture/ANDROID-SAVED-ROUTES.md).

The AUD-74 snapshot reports **426 JVM tests / 32 suites**, including **27 new
route regressions**, with isolated HTTP/WS doubles. Three new PostgreSQL/ASGI cases cover optional config and
lost refresh response recovery across origins; two Python cases exercise the real
fleet config generator. These results do not establish physical OS behavior,
network recovery latency, APK resource use or fleet capacity.

## 18. Background enrollment and current device identity (AUD-75)

Both background workers now register a supplied bootstrap key when auto-registration
is enabled or no valid assigned UUID exists. Generated JSON's flag and null fields
are parsed correctly. A shared worker mutex prevents concurrent registration; an
issued identity retries service activation without another registration after a
missing marker or rejected start request. Missing config and transient HTTP failures
remain retryable. WS reads the assigned ID on each attempt and rejects stale-ID ACK.

**450 JVM tests / 33 suites**, including 22 new worker cases and two WS identity
cases, pass. Android service/root and HTTP boundaries are doubles; this is not an
installed APK or SQL smoke. [Behavior, reproduction, rollout and residual risks](architecture/ANDROID-BACKGROUND-ENROLLMENT.md).
Initial response loss, physical disk/keystore persistence, legacy static setup
concurrency and actual OS/fleet/resource behavior remain open.

## 19. Initial registration HTTP recovery (AUD-76)

Registration now has cancellable asynchronous HTTP with a 10-second request budget;
success bodies are limited to 64 KiB before parsing. Non-success status does not wait
for an error body. Late cancelled callbacks cannot write credentials. Worker timeout
returns retry, while parent cancellation propagates and frees the enrollment mutex.

**465 JVM tests / 34 suites**, with 15 new cases. [Contract, evidence and limits](architecture/ANDROID-BACKGROUND-ENROLLMENT.md).
The HTTP bound does not make device/preference IO bounded; AUD-77 adds one checked registration commit.
Lost server commit responses and real installed APK/fleet recovery remain open.

## Registration state recovery (AUD-77)

Real registration now commits UUID, tokens and routes in one checked preference
edit and serializes issuance with refresh across UI/background callers. Local
state changes fence late replies. Disk failure returns an error and restores
previous memory; it cannot undo server-side credential issuance. Legacy static-key
setup remains separate. **485 JVM tests / 35 suites**, including 20 new cases.
[Contract and remaining initial response-loss/OS limits](architecture/ANDROID-BACKGROUND-ENROLLMENT.md).

## Inspected CI artifact for the first pilot (11 September 2026)

The actual `debug-apk` artifact from [Android run 34528723295](https://github.com/RootOne1337/sphere-platform/actions/runs/34528723295)
at `0da40f1` was downloaded and inspected locally with Android SDK build-tools
35.0.0. Both ZIP CRC checks and APK v2 signature verification pass. Version code:
10200; enterprise version 1.2.0, dev 1.2.0-dev.

| Package | Application ID | APK bytes | min/target SDK |
| --- | --- | ---: | --- |
| dev debug | `com.sphereplatform.agent.dev.debug` | 8,353,013 | 26/35 |
| enterprise debug | `com.sphereplatform.agent.debug` | 8,352,977 | 26/35 |

Both artifacts are debuggable, contain 15 DEX files and no packaged `lib/*.so`
entries. These observations do not establish runtime memory, speed, root tooling
or VPN support. [Hashes, signer fingerprints and artifact provenance](audits/2026-09-05/evidence/apk-0da40f1-inspection.json).
This is an inspected debug artifact, not a release or an installed-device proof.

Before a persistent pilot, select one package and a managed signing identity,
verify update compatibility and preserve app data. Changing flavor creates separate
storage. The current PR workflow does not manage release keys or install/update
the APK; CI debug outputs are suitable for development inspection, with update
compatibility still to be checked. The inspected artifact expires on 9 December
2026 under its current retention policy. Later CI runs are separate artifacts.
