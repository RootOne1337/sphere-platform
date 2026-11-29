# Sphere Platform. Сверка изменений и готовности к выпуску

29 ноября 2026 года. Срез для сравнения — последний отчёт предыдущей поставки
`d71a6240`. На начало сверки GitHub PR #19 указывал на `be91e7ed`.
Между этими ревизиями 53 коммита. Проверки ссылаются на конкретный checkout
или действующий контейнер. В продуктовом реестре принято **14 из 50**.
У 28 пунктов частичный результат, у семи открыта реализация, один отложен
на уровне дизайна. [Реестр и критерии](../../operations/STATUS-REGISTRY.json).

## Что пришло после предыдущей поставки

| Область | Результат в исходниках PR | Что осталось проверить |
| --- | --- | --- |
| Записанные маршруты и локализация | Измерение диска на томе задания, проверка геометрии JPEG, квалификация и повторное нахождение положения, подготовка карт записей без HUD, измеренные варианты XFeat и RoMa. Каталог показывает выбранную карту, контрольный кадр и карты новых записей. | Независимые прогоны при смене света, окклюзии и холодном поиске. Отдельно измерить время до уверенной позиции и частоту ошибочного допуска управления. [Route Studio](../../operations/ROUTE-STUDIO.md). |
| Управление транспортом | При краткой потере наблюдения сохраняется последний пригодный контекст. При неподтверждённом выходе с траектории — ожидание. Движение зависит от свежего направления и допуска, газ ограничен. Форсированные варианты для карты и модели имеют отдельные условия. | Повторяемые старт, прямые, повороты, возврат после потери позиции и безопасная остановка на нескольких независимых проездах. |
| Маршруты по карте и пеший режим | Консоль с картой, выбор точки и нескольких остановок, ссылка с центром и назначением, раздельная калибровка стика и камеры. Исправлены пауза между кадрами, поиск из меню, повторное определение позиции и конфликт стика с поворотом камеры. | На установленной версии пройти маршрут с промежуточной точкой. Отдельно подтвердить потерю кадров, возврат управления и завершение контакта при остановке или закрытии вкладки. |
| Поставка UI | Установщик проверяет активный Compose workspace. Допуск тестового сервиса навигации ограничен конфигурацией. Снимки и тесты компонентов обрабатывают CSS modules. | Проверить единый релиз с совпадающими frontend, API и worker. Сверить выданные ресурсы и контракт на обоих входах. |

## Исправления, выделенные из рабочей папки

| Коммит | Подтверждение и причина | Проверка |
| --- | --- | --- |
| `1f1f050a` · Внешний COLMAP | Экспорт принимал текстовый ввод, но из файлов модели хешировал только `*.bin`. Изменение текстовой модели выпадало из проверки. Теперь хешируется один полный набор, включая необязательную пару rigs/frames, а вход повторно проверяется перед записью. Калибровка требует согласованной геометрии исходного изображения. | 17 тестов на Python 3.12 с pycolmap 4.2.1. Проверены текстовые и бинарные наборы, несовпадение размеров, смешанный формат и изменение ввода во время обработки. |
| `249ee407` · Геометрия карты | При 60 001 точке сервер использовал шаг 1, а браузер отвергал геометрию выше 60 000. Четыре проверки падали на исходном алгоритме. Исправлен шаг с округлением вверх, выборка выполняется без полной копии в память. | 11 проверок границ от 0 до 120 001. Сохранены фильтры конечных координат и ошибки репроекции. |
| `1be288c0` · Регрессия тестов декодера | Тесты порядка вызовов заменяли общий checkpoint, но оставляли отдельный checkpoint наблюдения. Он измерял реальные ресурсы машины и останавливал тест при нехватке диска. | Замена зависимости относится к фикстуре. 21 тест прошёл вместе с проверками геометрии. |
| `bb2fe78a` · Причина остановки в вебе | Worker сохраняет коды измерений, но карточка выводила одну общую причину. Теперь различимы ОЗУ, Windows commit, диск и недоступность замера. Отображение привязано к сохранённой попытке. | 88 тестов в четырёх Jest-наборах. Проверены компактный и полный режимы, старый ответ без кодов, повторяющиеся и неизвестные значения. |

Для допуска внешней модели к управлению требуется самостоятельная
квалификация на независимых кадрах.

## Сверка рабочего дерева

Основной checkout имел HEAD `ab5236c6`. Его история расходится с GitHub по
246 локальным и 73 удалённым коммитам от общего предка `9f7f6784`.
Изменённые и неотслеживаемые пути сверены по Git blob с актуальным PR,
локальным HEAD и предыдущими ревизиями поставки. Из 926 путей 364 уже
совпали с GitHub, 33 совпали со старым срезом, 55 отличались от актуальных
файлов, 474 отсутствовали в актуальном дереве. Числа относятся к снимку
до переноса. Для исходников с разницей проверено трёхстороннее применение.

- Старые локальные версии аудита убирали квитанции агента и возвращали
  постраничную загрузку. GitHub уже содержит курсор, фильтр `request:<ID>`,
  связанных инициаторов, Android-итоги и наблюдения завершённых заданий.
  Историческая копия теста пакетов также уступает опубликованной версии.
  [Аудит](../../operations/AUDIT-INVESTIGATION.md) · [Волны пакетов](../2026-11-14/FLEET-GROUPS-BATCH-VALIDATION.md).
- В старом локальном WORK-STATUS было 13 принятых пунктов. На ветке PR их 14.
  Содержимое старого OpenAPI и индекса не переносилось поверх нового.
- Локальные эксперименты с неподвижными парами кадров, learned fallback,
  допусками ресурсов, диагностикой измеренных точек и неопределённостью позы
  требуют совместной сверки с новым pipeline. Эти изменения затрагивают
  отбор ракурсов и могут менять результат подготовки карты. Для переноса
  нужны исходные записи, пороги и сравнение выбранной карты на независимом
  контрольном наборе. Текстовые исторические отчёты и черновики оставлены в
  исходном checkout вместе с исходной историей.
- Экспериментальные отчёты, изображения и рабочие выгрузки из `output/`
  остаются локальными. Часть относится к сентябрю и октябрю. Сводки веба и
  логов от 13–14 ноября в PR содержат более свежие выводы о поставке.

## Установленный пилот

| Наблюдение 29 ноября | Что это подтверждает |
| --- | --- |
| Основные API и frontend `aa248297`, review UI `293de899`. `/health/ready` вернул PostgreSQL и Redis `ok`, вход review-гейта вернул 200. | Действующий экземпляр отвечает. Его версии различаются с концом PR и между web-входами. |
| Схема `20261114_audit_cursor_idx`; миграция `20261114_user_preferences` выше текущей. | Синхронизация внешнего вида проверена на отдельном стенде. Для выкладки требуются миграция и права роли API. [Протокол](../2026-11-14/ACCOUNT-APPEARANCE-SYNC.md). |
| PH025 `online`, APK 10293, `vpn_active=true`, `fresh`. | Статус VPN подтверждён свежим отчётом на момент среза. Бинарная передача 32 КиБ на этом APK подтверждена предыдущей приёмкой. [Файлы и VPN](../2026-11-14/ANDROID-FILES-AND-PH025-VPN.md). |
| `json-file` без `max-size` и `max-file` у PostgreSQL, Redis, nginx, n8n и MinIO. У API и основного web — 20m × 5, у review и public-gateway — 5m × 3. | Пять контейнеров сохраняют старую конфигурацию. Действующий Compose уже задаёт ограничения. [Разбор журналов](../2026-11-13/LOGGING.md). |
| У PostgreSQL установлен healthcheck `pg_isready -U sphere`. В ограниченной выборке за 24 часа 9 182 строки, в последних 1 000 — 938 ошибок об отсутствующей БД. У nginx выборка достигла предела 10 001 строки. Каталог архива Android занимал 279 204 КиБ по `du -sk`. | Дублирующий шум PostgreSQL доказан. Размер архива — моментальный срез, объём Docker-журналов в байтах за сутки не измерялся. Исходный Compose уже указывает `POSTGRES_DB`. |

Использованы только чтение состояния контейнеров, health, схема и
операторский API пилота. Развёртывание и команды устройствам в этот проход
не выполнялись.

## Очередность незакрытых работ

| Порядок | Пункты | Условие закрытия |
| --- | --- | --- |
| 1. Эксплуатация и диагностика | EP-010, EP-028, EP-032, EP-035, EP-040, EP-041, EP-044, EP-047, EP-049, EP-050 | Свести фактические контейнеры с Compose, ограничить шум и измерить байты по источникам за сутки. Подтвердить alert от нарушения до операторского уведомления. На отдельной базе проверить чистую поставку, runtime-роль, восстановление, перечень установленных ревизий, сбой Redis и нагрузку. |
| 2. Безопасное управление и подтверждённый результат | EP-017–020, EP-022, EP-027, EP-029–031 | Сопоставить запуск, отмену, команду агента и итог по одному ID. Проверить переключение видео и ввода, потерю кадра и сессии, доступ к артефактам, время восстановления и отзыв управления. |
| 3. Парк и повседневные действия | EP-036–039, EP-045, EP-048 | Довести группы, локации, Discovery, роли и VPN до матрицы проверок по ролям и нескольким устройствам. Повторить реальные переходы между карточками и горячую смену состояния. Проверить таймауты, отмену и результат по цели. |
| 4. Новые возможности | EP-011–016, EP-021, EP-026, EP-042, EP-043, EP-046 | После выкладки темы расширять профиль на таблицы, видеостену и Studio. Следом запуск неизменяемого черновика, трассировка шагов, проекты и источники данных, каталог действий и AI-предложение с валидацией. |

CHAT-29 принят на PH025 для рабочей папки агента. Произвольные каталоги,
крупные файлы, очередь, возобновление и совместная нагрузка с видео открыты.
CHAT-31 частично принят в четырёх браузерных сессиях на отдельном стенде.
CHAT-32 и CHAT-33 остаются открытыми. Два реальных игровых сценария
регистрации и фарма не входили в эту проверку. Telegram и единый агент
Windows/Linux остаются расширениями по плану. [Состояние требований](../../operations/WORK-STATUS.md).

## Проверки исходников

- Полный веб-прогон на входном `be91e7ed` — 253 набора Jest, 3 441 тест.
  После UI-правки повторены 88 затронутых тестов, TypeScript прошёл на
  исходном и обновлённом дереве.
- Маршруты и подготовка геометрии — 115 тестов и 20 подтестов, включая
  17 проверок экспорта с pycolmap 4.2.1. Два новых Python-файла прошли Ruff.
- Подборка backend, Android-обработчиков, n8n и PC Agent без внешних сервисов —
  388 тестов, 1 243 пропуска. Сгенерированный API совпадает с приложением.
  Статический реестр RLS сопоставлен с 35 таблицами моделей.
- На чистом PostgreSQL 15 применена цепочка Alembic. С PostgreSQL и Redis
  прошли 108 выбранных тестов аудита, истории пакетов, итогов Android,
  профиля внешнего вида, вебхуков и журналов PC Agent. Первые прогоны
  столкнулись с таймаутом соединения при очистке фикстуры и заполнением
  системного диска. Повтор на отдельном томе прошёл без ошибок.
- Проверка документации сверяет её с индексом Git. 66 тестов прошли.
- Полная приёмка на парке, Android release и сквозной проход по актуальному
  worker с устройством остаются открытыми.

### GitHub Actions

Пять коммитов с кодом и сводкой опубликованы в PR #19 до `ad339d92`.
В запущенном для этого SHA workflow Documentation advisory оба задания
завершились `failure` до выделения runner и до выполнения шагов. Аннотации
GitHub указывают блокировку аккаунта из-за биллинга. Локальные 66 тестов
документации прошли. Для зелёного статуса PR требуется повторный запуск
после восстановления GitHub Actions. [Запуск GitHub Actions](https://github.com/RootOne1337/sphere-platform/actions/runs/46282061779).

## Хронология GitHub от d71a6240 до be91e7ed

В таблице дата автора коммита. Порядок определён историей Git. Для изменений,
которые были перенесены из более ранней работы, дата автора предшествует
дате предыдущей поставки.

| Коммит | Дата | Изменение |
| --- | --- | --- |
| `f11616bb` | 2026-11-15 | fix(routes): measure disk admission on the configured job volume |
| `cb8f4b6f` | 2026-11-07 | fix(routes): keep current vehicle pose evidence through transient admission misses |
| `5bece14a` | 2026-11-07 | fix(routes): wait safely for vehicle corridor reentry |
| `00a06aee` | 2026-11-15 | docs(routes): record Node 11 rollout and Scooter 2 qualification |
| `711e2fef` | 2026-11-15 | feat(route-lab): replay sparse routes using bounded pose confirmation |
| `bc06a16b` | 2026-11-15 | fix(route-lab): verify geometry for JPEG replay at receiver size |
| `9196f2d6` | 2026-11-15 | docs(routes): record Scooter 4 startup replay and turn gap |
| `9004e328` | 2026-11-15 | docs(routes): measure Scooter 4 recovery against independent captures |
| `f2be12a3` | 2026-11-15 | fix(routes): admit bounded native map exports and measure the target volume |
| `32f441d7` | 2026-11-15 | docs(routes): record HTTP replay of measured and learned recovery |
| `8c062bae` | 2026-11-15 | feat(routes): enable reviewed XFeat recovery for controlled vehicle tests |
| `ef5d1f82` | 2026-11-15 | fix(routes): auto-prepare qualified maps for new HUDless recordings |
| `f2e6532d` | 2026-11-15 | fix(routes): surface the active qualified vehicle map |
| `285d7eaf` | 2026-11-15 | fix(routes): resume reference following for each new live run |
| `70fb7a39` | 2026-11-15 | feat(routes): pilot HUDless vehicle tempo with bounded gas pulses |
| `3464d3cb` | 2026-11-15 | fix(routes): require a fresh gas decision and recover after pose aliases |
| `d94dfd15` | 2026-11-15 | fix(routes): sustain visual vehicle tempo on confirmed straight sections |
| `7f49e571` | 2026-11-15 | fix(routes): return the reference frame for confirmed vehicle poses |
| `97e43853` | 2026-11-15 | test(routes): verify the timestamp of the browsed source frame |
| `83931772` | 2026-11-16 | fix(routes): sustain visual launch and recover confirmed rollback |
| `2281d106` | 2026-11-16 | fix(routes): look ahead for off-center starts on straight sections |
| `a1aef6d3` | 2026-11-16 | feat(routes): opt in to live GPU RoMa recovery from the vehicle panel |
| `0a6c7bb8` | 2026-11-16 | fix(routes): sustain gas on fresh confirmed vehicle decisions |
| `458a7c7e` | 2026-11-16 | fix(routes): keep cold vehicle localization inside the reply budget |
| `b18fd584` | 2026-11-16 | fix(routes): bound visual gas and reject facade-only starts |
| `9ac86d7c` | 2026-11-16 | feat(routes): show Scooter 5 map preview in the route library |
| `f50c28b4` | 2026-11-16 | fix(routes): show map-native routes in the shared catalog |
| `d7d6cd28` | 2026-11-22 | Drive to a selected world-map destination from the live RGB stream |
| `4f941e5d` | 2026-11-22 | Bind reviewed UI installation to the active Compose workspace |
| `e2646f4a` | 2026-11-22 | Open destination mode directly and bind motion estimates to video time |
| `f9fb5430` | 2026-11-22 | Build a map-first destination console with tiled pan, zoom and road previews |
| `d614765b` | 2026-11-22 | Resolve CSS modules in component test suites |
| `6091ff5a` | 2026-11-22 | Check location from two live frames and make nearby road choices explicit |
| `dc4d8e31` | 2026-11-22 | Plan ordered multimodal stops with animated routes and source-rendered street tiles |
| `79e36adf` | 2026-11-22 | Keep HUD-free position search active across missing frames until its deadline |
| `7a5dae0a` | 2026-11-22 | Restore and center a validated destination from a map link |
| `016501f6` | 2026-11-22 | Label surveyed driving regions on the live world map |
| `fc801e1d` | 2026-11-22 | Keep world acquisition alive across frame gaps and survey a parked scooter |
| `749b584d` | 2026-11-22 | Send native stream detail while collecting scenes for global acquisition |
| `efe56ffd` | 2026-11-22 | Enable active camera search in the live navigation web |
| `4f0580c6` | 2026-11-22 | Calibrate live camera search independently of the walking joystick |
| `991027bc` | 2026-11-22 | Use a wider bounded camera swipe for stationary world search |
| `2a0670ee` | 2026-11-22 | Plan a route from the confirmed sidewalk or road position |
| `db963787` | 2026-11-22 | Show a game menu instead of scanning for a route from it |
| `c54e5aa9` | 2026-11-23 | Walk to a world-map marker with visual acquisition |
| `1c370d8b` | 2026-11-23 | Expose pedestrian stick calibration on the world map |
| `293de899` | 2026-11-23 | Keep a walking session alive while reacquiring its pose |
| `072faaeb` | 2026-11-23 | Preview verified walking routes and report visible camera turns |
| `62abac4c` | 2026-11-23 | Start walking itineraries from live visual localization |
| `3c4e48d0` | 2026-11-23 | Use pedestrian localization for web walking sessions |
| `bea0f42d` | 2026-11-23 | Keep world navigation available through video presentation gaps |
| `87221d3e` | 2026-11-23 | Allow an isolated navigation service for web acceptance |
| `be91e7ed` | 2026-11-23 | Release the walking stick before a camera turn |
