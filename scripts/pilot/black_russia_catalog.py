"""Read-only inventory of controls visible on the local build-1641 reference screens.

Coordinates describe evidence, never a click target. They include only the visible
part of scrolled lists. The on-device recognition bank is separate and smaller.
No reference pixels, user text, account details or system logs are exported here.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import struct
from dataclasses import asdict, dataclass
from pathlib import Path

from .black_russia_xpath import LABELS, inspect_tree, scoped_xpath

SIZE = (1920, 1080)
REFERENCE = "На кадре"
RESTRICTED = "Не нажимать"
OBSERVED = "Проверено"
LOCKED = "Закрыто"
INFO = "Индикатор"


@dataclass(frozen=True)
class Region:
    key: str
    section: str
    screen: str
    element: str
    frame: str
    bounds: tuple[int, int, int, int]
    status: str
    note: str
    xpath: str = ""

    def __post_init__(self):
        a, b, c, d = self.bounds
        if not (0 <= a < c <= SIZE[0] and 0 <= b < d <= SIZE[1]):
            raise ValueError(f"{self.key}: outside native capture")
        if self.status not in {REFERENCE, RESTRICTED, OBSERVED, LOCKED, INFO}:
            raise ValueError(self.key)

    @property
    def fraction(self):
        return [round(v / s, 6) for v, s in zip(self.bounds, SIZE * 2, strict=True)]


class Index:
    """Manually annotated regions in a width-600 review grid or native coordinates."""

    def __init__(self):
        self.items = {}

    def page(self, section, screen, frame, prefix, width=600):
        scale = SIZE[0] / width

        def add(key, element, rect, status=REFERENCE, note="", xpath=""):
            name = prefix + "." + key
            if name in self.items:
                raise ValueError("Duplicate region " + name)
            self.items[name] = Region(
                name,
                section,
                screen,
                element,
                frame,
                tuple(round(x * scale) for x in rect),
                status,
                note,
                xpath,
            )

        return add


def login(index, folder):
    for frame, names, title in (
        ("01-login", tuple(LABELS), "Авторизация"),
        ("02-guest", ("dismiss_expired",), "Истёкшая сессия"),
    ):
        tree = inspect_tree((folder / f"{frame}-a9.xml").read_bytes())
        if set(tree["controls"]) != set(names):
            raise ValueError("Expected a complete, sanitised guest page")
        add = index.page("Вход", title, frame, "auth", 1920)
        for key in names:
            text = (
                LABELS.get(key, "Закрыть").split(" ", 1)[-1]
                if LABELS.get(key, "").startswith("ic_")
                else LABELS.get(key, "Закрыть")
            )
            if key == "vk":
                text = "VK ID"
            status, note = {
                "guest": (OBSERVED, "BR 05 и 07. Только страница входа без полей ввода"),
                "dismiss_expired": (OBSERVED, "BR 06. Только «Ваша сессия устарела.»"),
            }.get(key, (RESTRICTED, "Вне сценария гостя"))
            add(key, text, tree["controls"][key]["bounds"], status, note, scoped_xpath(key))


def entry(i):
    def page(title, frame, key):
        return i.page("Вход", title, frame, key, 480)

    a = page("Создание персонажа", "06-current", "guest")
    a("name", "Имя гостя", (148, 122, 331, 154), INFO, "Имя задано игрой. Поле ввода отсутствует")
    a("back", "Назад", (31, 8, 60, 37))
    a(
        "create",
        "Начать играть",
        (166, 165, 314, 193),
        RESTRICTED,
        "Только первичная регистрация. Из повторного входа исключено",
    )
    a = page("Выбор скина", "08-skin", "skin")
    a("female", "Женский", (10, 22, 39, 50))
    a("male", "Мужской", (10, 54, 39, 83))
    a("back", "Предыдущий вариант", (274, 111, 290, 135))
    a("list", "Карусель скинов", (289, 55, 449, 199))
    a("accept", "Выбрать", (288, 237, 453, 266), RESTRICTED, "Только при создании персонажа")
    a = page("Сохранённый гость", "141-guest_lobby", "lobby")
    a(
        "play",
        "Играть",
        (357, 221, 447, 260),
        OBSERVED,
        "BR 11. Один раз после двух одинаковых кадров",
    )
    a("register", "Зарегистрироваться", (33, 140, 159, 165), RESTRICTED)
    for n, label, x in (
        ("support", "Поддержка", 371),
        ("gear", "Настройки", 402),
        ("exit", "Выход", 432),
    ):
        a(n, label, (x - 10, 8, x + 10, 29), RESTRICTED if n == "exit" else REFERENCE)
    a = page("Выбор места", "161-spawn", "spawn")
    for n, label, x in (
        ("station", "Вокзал", 33),
        ("last", "Последнее место", 140),
        ("faction", "Фракция", 247),
        ("garage", "Гараж", 354),
    ):
        a(
            n,
            label,
            (x, 62, x + 97, 187),
            LOCKED if x > 200 else OBSERVED,
            "Вход подтверждает уже выбранную карточку" if x < 200 else "",
        )
    a("station_tick", "Галочка вокзала", (114, 169, 132, 188), INFO)
    a(
        "enter",
        "Войти",
        (190, 234, 290, 256),
        OBSERVED,
        "BR 11 ждёт, пока уведомление откроет кнопку",
    )
    a = page("Последнее место", "162-last-selected", "spawn")
    a("last_tick", "Галочка последнего места", (221, 169, 239, 188), INFO)
    a = page("Прокрутка мест", "163-spawn-more", "spawn")
    for n, label, x in (
        ("house", "Дом", 148),
        ("yacht", "Яхта", 255),
        ("family", "Семейный гараж", 362),
    ):
        a(n, label, (x, 62, min(x + 97, 448), 187), LOCKED)
    a = i.page("Пролог", "Обучение", "11-tutorial_visible", "quest", 480)
    a("exit", "Управление заданием", (452, 6, 475, 29), OBSERVED, "Дверь в правом верхнем углу")
    a("hint", "Свернуть цель", (453, 60, 466, 74), REFERENCE, "Не прекращает пролог")
    a("help", "Помощь", (464, 56, 480, 74))
    a = i.page("Пролог", "Выбрана первая строка", "12-quest_restart_selected", "quest", 480)
    a("restart", "Перезапустить задание", (175, 114, 305, 129), RESTRICTED, "Выбрано по умолчанию")
    a = i.page("Пролог", "Выбрана вторая строка", "13-tutorial_visible", "quest", 480)
    a("stop", "Прекратить прохождение", (175, 130, 305, 144), OBSERVED)
    a(
        "confirm",
        "Выбрать",
        (175, 149, 237, 170),
        OBSERVED,
        "Только после проверки подсветки второй строки",
    )
    a("back", "Закрыть", (243, 149, 305, 170), REFERENCE, "Только возврат")
    for key, frame, label in (
        ("registration", "42-guest-warning", "Внимание"),
        ("winter", "44-pause", "Пришла зима!"),
    ):
        a = i.page("Окна", label, frame, key, 480)
        a("close", "Крестик", (467, 66, 479, 79), OBSERVED, "BR 11 сверяет заголовок и кнопку")
        a(
            "main",
            "Регистрация" if key == "registration" else "Понятно",
            (369, 103, 469, 124),
            RESTRICTED,
        )
    a = i.page("Окна", "Центр событий", "18-normal", "events", 480)
    a("close", "Крестик", (450, 5, 470, 25), OBSERVED, "BR 11 закрывает только распознанное окно")
    a("claim", "Забрать", (93, 233, 128, 247), RESTRICTED, "Награды не выбираются")


def hud(i):
    a = i.page("Игра", "Основной интерфейс", "43-no-register", "hud")
    for key, label, x in zip(
        ("events", "pass", "store", "bag", "phone"),
        ("События", "Пропуск", "Магазин", "Инвентарь", "Телефон"),
        (437, 473, 508, 543, 579),
        strict=True,
    ):
        a(key, label, (x - 14, 6, x + 14, 36), OBSERVED if key in {"bag", "phone"} else RESTRICTED)
    a("map", "Мини-карта", (14, 15, 85, 86), OBSERVED, "BR 09 и 12. Переход на полную карту")
    a(
        "chat",
        "Открыть чат",
        (108, 12, 365, 75),
        OBSERVED,
        "Динамический текст исключён из шаблонов",
    )
    a("voice", "Голос", (16, 168, 54, 208), RESTRICTED)
    a("run", "Бег", (533, 269, 588, 324))
    a("target", "Расстояние до метки", (8, 293, 39, 330), INFO)
    a = i.page("Игра", "Левый стик", "110-walk-stick", "hud")
    a(
        "stick",
        "Зона движения",
        (4, 209, 166, 337),
        OBSERVED,
        "Проверен короткий проход. Это не готовый маршрут",
    )
    a = i.page("Игра", "Клавиатура", "25-chat", "chat")
    for key, name, left, right in (
        ("rp", "RP чат", 4, 41),
        ("nrp", "NRP чат", 45, 86),
        ("shout", "Крик", 91, 124),
        ("act", "Действие", 129, 177),
    ):
        a(key, name, (left, 162, right, 183))
    a("text", "Поле ввода", (0, 185, 599, 214), INFO, "Проверенные команды /mm и /cameditgui")
    for key, label, x, y in (
        ("shift", "Shift", 45, 291),
        ("erase", "Удалить", 555, 291),
        ("slash", "Косая черта", 30, 322),
        ("locale", "Язык", 150, 322),
        ("enter", "Ввод", 569, 322),
    ):
        a(
            key,
            label,
            (x - 18, y - 13, x + 18, y + 13),
            OBSERVED if key == "enter" else REFERENCE,
            "Ввод только после проверки полного текста" if key == "enter" else "",
        )
    a = i.page("Игра", "Инвентарь", "86-inventory", "bag")
    for n, name, y in (
        ("items", "Предметы", 99),
        ("stats", "Статистика", 127),
        ("currency", "Валюта", 155),
        ("phone", "Телефон", 183),
        ("pass", "Пропуск", 210),
        ("award", "Награды", 239),
    ):
        a(n, name, (38, y - 12, 62, y + 12), OBSERVED if n in {"items", "stats"} else RESTRICTED)
    a("exit", "Крестик", (536, 6, 557, 26), OBSERVED)
    a("grid", "Сетка предметов", (366, 97, 545, 228), INFO)
    a("weight", "Занятый вес", (502, 69, 557, 89), INFO)
    a("gear", "Слоты экипировки", (78, 107, 182, 264), INFO)


def group(
    index,
    section,
    title,
    source,
    prefix,
    labels,
    first,
    y,
    step,
    left=220,
    right=380,
    opened=(),
    skip=(),
    note="",
):
    a = index.page(section, title, source, prefix)
    for k, label in enumerate(labels.split("|")):
        n = first + k
        top = y + step * k
        a(
            f"{n:02}",
            label,
            (left, top, right, top + step - 2),
            OBSERVED if n in opened else RESTRICTED if n in skip else REFERENCE,
            note,
        )
    return a


def lists(i):
    a = group(
        i,
        "Меню",
        "/mm",
        "32-menu",
        "menu",
        "Статистика|Список команд|Личные настройки|Настройки безопасности|Жалоба / вопрос|Улучшения|Правила сервера|Изменить имя|Промокод|Донат",
        1,
        31,
        26.5,
        opened=(2, 3),
        skip=(4, 5, 6, 8, 9, 10),
    )
    a("ok", "Выбрать", (220, 300, 295, 325), OBSERVED, "Проверить подсветку нужной строки")
    a("back", "Закрыть", (305, 300, 380, 325), OBSERVED)
    a = group(
        i,
        "Меню",
        "Личные настройки",
        "34-personal",
        "personal",
        "Основной чат|Чат организации|Отображение ВИП чата|Уведомления старшему составу|Сохранить настройки",
        1,
        114,
        19.5,
        166,
        424,
        skip=(5,),
    )
    a("toggle", "Вкл / Выкл", (220, 216, 295, 241))
    a("back", "Назад", (305, 216, 380, 241), OBSERVED)
    group(
        i,
        "Меню",
        "Список команд",
        "36-commands",
        "commands",
        "Общие команды|Общение|Дома|Гараж|Бизнес и АЗС|Работы|Криминальные организации|Правительство|Министерство внутренних дел|Министерство обороны|Мин. здравоохранения|ТВ и радио|ФСИН|Лидерам",
        1,
        29,
        19.3,
        opened=(1,),
    )
    group(i, "Меню", "Список команд", "40-list-mid", "commands", "Семьи", 15, 94, 19.3)
    group(
        i,
        "Меню",
        "Список команд",
        "39-list-end",
        "commands",
        "Транспорт|Прочее|Вип-статусы|Телефон|Аукционы|Лекарство|Транспортные компании|Система ремонта авто|Строительные компании|Таксопарки|Ночной клуб|Музыка|Инкассация|Законопослушность",
        16,
        26,
        19.3,
    )
    a = i.page("Меню", "Общие команды", "37-general", "commands")
    a(
        "help",
        "Справка по командам",
        (179, 61, 422, 263),
        INFO,
        "Справка. Никакие команды из списка автоматически не вводятся",
    )
    a("back", "Назад", (262, 268, 338, 293), OBSERVED)
    a = group(
        i,
        "GPS",
        "Навигатор",
        "69-nav",
        "gps",
        "Событие «Сердце Праздника»|Дроп подарков|Важные места|Работы для новичков|Основные работы|Государственные организации|Преступные группировки|Транспортные компании|Строительные компании|Таксопарки|Развлечения|Банки|Причалы|Автосалоны",
        1,
        29,
        19.3,
        opened=(3, 4),
        skip=(1, 2),
    )
    a("accept", "Выбрать", (220, 301, 295, 326), OBSERVED)
    a("back", "Закрыть", (305, 301, 380, 326), OBSERVED)
    group(
        i,
        "GPS",
        "Навигатор",
        "70-gps-bottom",
        "gps",
        "СТО и тюнинг-ателье|Города и населённые пункты|Поиск ближайших мест|Вокзалы",
        15,
        219,
        19.3,
        opened=(17, 18),
    )
    group(
        i,
        "GPS",
        "Важные места",
        "73-gps-sites",
        "places",
        "Правительство|Автошкола|Аукцион|Военкомат|Война семей|ЗАГС|Покупка кустов для выращивания лекарств|Информационный центр|Городская больница г. Арзамас|Городская больница г. Лыткарино|Городская больница г. Нижегородск|Центр предпринимательства",
        1,
        30,
        22.1,
        205,
        395,
    )
    group(
        i,
        "GPS",
        "Работы для новичков",
        "76-novice-jobs",
        "jobs",
        "Шахта|Завод|Фермер",
        1,
        134,
        19.4,
        205,
        395,
    )
    group(
        i,
        "GPS",
        "Вокзалы",
        "79-stations",
        "station",
        "Арзамас|Южный|Лыткарино|Батырево|Нижегородск|Южн. вокзал г. Нижегородск",
        1,
        98,
        22,
    )
    group(
        i,
        "GPS",
        "Поиск ближайших мест",
        "82-nearest",
        "nearest",
        "Парковка|АЗС|АЗС водного транспорта|Магазин 24/7|Закусочная|Магазин одежды|Магазин оружия|Магазин аксессуаров|Ларёк быстрого питания|Банкомат|Станция заправки водой|Рыболовный магазин / продажа рыбы|Больница|Банк",
        1,
        29,
        19.3,
        178,
        422,
    )
    group(
        i,
        "GPS",
        "Поиск ближайших мест",
        "83-nearest-end",
        "nearest",
        "Транспортная компания|Автосалон|Мастерская|Пункт выдачи|Здание ГИБДД",
        15,
        200,
        19.3,
        178,
        422,
    )
    for key, frame, y in (
        ("places", "73-gps-sites", 300),
        ("jobs", "76-novice-jobs", 197),
        ("station", "79-stations", 233),
        ("nearest", "82-nearest", 301),
    ):
        a = i.page("GPS", "Окно выбора", frame, key)
        a("accept", "Выбрать", (220, y, 295, y + 25), REFERENCE, "Может установить маршрут")
        a("return", "Назад", (305, y, 380, y + 25), OBSERVED)


def phone(i):
    for k, frame, label in (
        (1, "46-phone", "Профиль"),
        (2, "47-phone-help2", "Боковое меню"),
        (3, "48-phone-help3", "Навигация"),
    ):
        a = i.page("Телефон", "Подсказка · " + label, frame, f"help{k}")
        a("close", "Крестик", (507, 70, 522, 85), OBSERVED if k == 3 else REFERENCE)
        a("pages", "Индикатор страницы", (278, 255, 324, 269), INFO)
    a = i.page("Телефон", "Основные действия", "49-phone-main", "phone")
    a("close", "Закрыть телефон", (552, 2, 568, 18), OBSERVED)
    a("level", "Индикатор уровня", (70, 261, 186, 289), INFO)
    for n, name in enumerate(("Личная информация", "Оповещения", "Настройки", "Выход")):
        y = 128 + 33 * n
        a(
            f"side{n + 1}",
            name,
            (550, y - 10, 570, y + 10),
            OBSERVED if n == 2 else RESTRICTED if n == 3 else REFERENCE,
        )
    for n, label in enumerate(
        (
            "Информация",
            "Фракции",
            "Событие",
            "Кубок Шторма",
            "Донат",
            "Добыча",
            "Инвентарь",
            "Маркетплейс",
            "Вызов такси",
            "Промокод",
            "Транспорт",
            "Навигатор",
            "Новости",
            "Анимация",
            "Меню",
            "Жалоба",
            "База знаний",
        )
    ):
        if n == 15:
            a = i.page("Телефон", "Вторая страница", "67-phone-second", "phone")
        y = 98 + (n % 15 // 5) * 58
        x = 245 + n % 5 * 59.3
        a(
            f"item{n + 1:02}",
            label,
            (x - 29, y, x + 29, y + 45),
            OBSERVED if n == 11 else RESTRICTED if n in (2, 3, 4, 5, 7, 8, 9, 15) else REFERENCE,
        )
    a = group(
        i,
        "Телефон",
        "Настройки профиля",
        "50-phone-settings",
        "options",
        "Оформление|Рамка|Аватар|Фон|Настройки|Безопасность|Аккаунт",
        1,
        88,
        28,
        64,
        174,
        opened=(5,),
        skip=(6, 7),
    )
    a("back", "Назад", (548, 312, 571, 333), OBSERVED)
    a = group(
        i,
        "Настройки",
        "Вкладки",
        "51-config",
        "tabs",
        "Личные|Зимняя карта|Звук|Графика|Управление",
        1,
        144,
        28,
        84,
        175,
        opened=(1, 2, 3, 4, 5),
    )
    a = i.page("Настройки", "Личные", "51-config", "config")
    for n, (label, y) in enumerate(
        zip(
            (
                "Чат организации",
                "Отображение ВИП чата",
                "Уведомления старшему составу",
                "Скрыть общий чат",
                "Скрыть реплики игроков",
                "Безопасные имена игроков",
                "Безопасные названия семей",
            ),
            (78, 103, 128, 153, 171, 189, 207),
            strict=True,
        )
    ):
        a(f"chat{n + 1}", label, (212, y - 8, 489, y + 8), REFERENCE, "Вкл." if n < 3 else "Выкл.")
    a = i.page("Настройки", "Зимняя карта", "52-winter", "snow")
    a("before", "Интенсивность снега", (211, 63, 495, 105), OBSERVED, "До проверки · низкая")
    a("drift", "Зимнее скольжение", (211, 114, 495, 135), REFERENCE, "Выкл.")
    a = i.page("Настройки", "Зимняя карта", "128-snow-off", "snow")
    a(
        "off",
        "Интенсивность снега",
        (205, 63, 495, 105),
        OBSERVED,
        "Отключена. Зимнее покрытие осталось",
    )
    a("reset", "Сбросить настройки", (288, 264, 415, 291), RESTRICTED)
    for key, screen, frame, rows in (
        (
            "sound",
            "Звук",
            "53-sound",
            (
                ("Эффекты", 95, "100"),
                ("Радио", 142, "50"),
                ("Общая громкость говорящих", 188, "100"),
            ),
        ),
        ("sound", "Звук", "60-sound-b", (("Таймер микрофона", 218, "20 с"),)),
        (
            "graphics",
            "Графика",
            "54-graphics",
            (
                ("Разрешение", 95, "100"),
                ("Эффекты", 142, "Стандартное"),
                ("Вода", 188, "Низкое"),
                ("Тени", 235, "Выкл."),
                ("Отражения", 281, "Выкл."),
            ),
        ),
        (
            "graphics",
            "Графика",
            "58-graphics-b",
            (
                ("Дальность прорисовки", 105, "Стандартная"),
                ("Растительность", 152, "Низкое"),
                ("Максимальный FPS", 198, "60"),
            ),
        ),
        (
            "input",
            "Управление",
            "55-control",
            (
                ("Чувствительность джойстика", 166, "1,00"),
                ("Обзор по горизонтали", 213, "1,00"),
                ("Обзор по вертикали", 259, "1,00"),
            ),
        ),
        (
            "input",
            "Управление",
            "56-control-b",
            (("Прицел по горизонтали", 130, "1,00"), ("Прицел по вертикали", 177, "1,00")),
        ),
    ):
        a = i.page("Настройки", screen, frame, key)
        for n, (label, y, value) in enumerate(rows):
            a(
                f"{frame[:2]}s{n}",
                label,
                (207, y - 33, 498, y + 11),
                REFERENCE,
                "Ползунок · " + value,
            )
    for key, screen, frame, rows in (
        (
            "sound",
            "Звук",
            "53-sound",
            (
                ("Отображение говорящих", 217, "Вкл."),
                ("Войс-чат", 241, "Вкл."),
                ("Не отключать микрофон по времени", 265, "Вкл."),
            ),
        ),
        ("sound", "Звук", "60-sound-b", (("Радио без цензуры", 247, "Выкл."),)),
        ("graphics", "Графика", "58-graphics-b", (("SSAA", 227, "Выкл."),)),
        (
            "input",
            "Управление",
            "55-control",
            (("Расположение кнопок", 78, "Изменить"), ("Способ управления авто", 117, "Джойстик")),
        ),
        (
            "input",
            "Управление",
            "56-control-b",
            (("Вид назад", 205, "Вкл."), ("Виброотклик", 230, "Вкл.")),
        ),
        (
            "input",
            "Управление",
            "65-control-last",
            (
                ("Движок интерфейса", 159, "Новый"),
                ("Игровой чат", 199, "Новый"),
                ("Игровая клавиатура", 239, "Игровая"),
            ),
        ),
    ):
        a = i.page("Настройки", screen, frame, key)
        for n, (label, y, value) in enumerate(rows):
            a(f"{frame[:2]}t{n}", label, (210, y - 12, 497, y + 12), REFERENCE, value)


def map_page(i):
    a = i.page("Карта", "Подсказка", "20-map", "map", 480)
    a("tip", "Крестик подсказки", (430, 37, 450, 57), OBSERVED, "Подсказка перекрывает карту")
    a = i.page("Карта", "Без метки", "21-map-site", "map", 480)
    a("legend", "Легенда", (20, 9, 97, 26), OBSERVED, "При измерении должна быть закрыта")
    a("close", "Закрыть карту", (440, 8, 463, 30), OBSERVED, "BR 10 и 12")
    a(
        "player",
        "Стрелка игрока",
        (138, 125, 155, 146),
        INFO,
        "Пример в Лыткарино. Положение рассчитывается по форме",
    )
    a = i.page("Карта", "Своя метка", "22-point", "map", 480)
    a("pin", "Красная метка", (125, 135, 140, 151), INFO, "Пример. Позиция зависит от точки")
    a(
        "track",
        "Отслеживать",
        (319, 234, 459, 259),
        OBSERVED,
        "Отдельный шаг после появления карточки метки",
    )
    a = i.page("Карта", "Маршрут", "23-route", "map", 480)
    a(
        "untrack",
        "Перестать отслеживать",
        (319, 234, 459, 259),
        REFERENCE,
        "Не нажимать вместо «Отслеживать»",
    )
    a("distance", "Расстояние", (349, 211, 394, 226), INFO, "В этом кадре 116 м")
    for frame, first, y, labels in (
        (
            "104-legend",
            1,
            35,
            "Работы|Государственные фракции|ОПГ|Семья|Причалы|Банки и банкоматы|Казино|Автошкола|Пункт выдачи заказов|Крафт|Вокзалы|Аукцион|СТО и Тюнинг",
        ),
        (
            "105-legend-mid",
            14,
            47,
            "Автосалоны|Битва за контейнеры|Ночной клуб|Компьютерный клуб|Управление транспортом|Военкомат|ЗАГС|Центр предпринимательства|Магазины|Задания|АЗС|Общепит|Недвижимость в продаже",
        ),
        ("106-legend-end", 27, 257, "Событие|Эдово Драйв|Чужая недвижимость"),
    ):
        group(
            i,
            "Карта",
            "Легенда",
            frame,
            "legend",
            labels,
            first,
            y,
            21.4,
            41,
            217,
            note="Позиция зависит от прокрутки",
        )


def exceptions_and_treatment(i):
    """Incident-only labels. No messaging, checkboxes, payment or medical action by default."""
    a = i.page("Клиент", "Обновление ресурсов", "234-rejoin", "patch", 1920)
    a(
        "size",
        "Объём обновления",
        (642, 428, 1284, 529),
        INFO,
        "Наблюдалось 6,87 МБ при переходе к набору 38797",
    )
    a(
        "download",
        "Начать загрузку",
        (629, 590, 1291, 703),
        OBSERVED,
        "После завершения сверить файлы и версию",
    )
    a("close", "Закрыть", (630, 727, 1290, 835), REFERENCE)
    a = i.page("Больница", "Информация о ранении", "253-status", "injury", 1920)
    a("hint", "Вы были ранены", (505, 304, 1411, 385), INFO, "Сначала остановить управление")
    a("suppress", "Не показывать снова", (765, 632, 1153, 677), RESTRICTED, "Оставить как есть")
    a("ack", "ОК", (774, 699, 1146, 774), OBSERVED, "Открывает выбор помощи")
    a = i.page("Больница", "Выбор помощи", "254-injured", "help", 1920)
    a(
        "wait",
        "Ждать помощи",
        (419, 827, 820, 907),
        RESTRICTED,
        "Вызов других игроков не проверялся",
    )
    a(
        "ward",
        "В реанимацию",
        (1092, 827, 1493, 907),
        OBSERVED,
        "Переход в палату, без вызова игроков",
    )
    a = i.page("Больница", "Палата", "270-ward4", "ward", 1920)
    a("door", "Палата № 4", (777, 356, 1351, 919), INFO, "Открывается при приближении")
    a = i.page("Больница", "Свободная койка", "274-bed", "bed", 1920)
    a(
        "free",
        "Свободная больничная койка",
        (515, 427, 987, 559),
        INFO,
        "Рядом с койкой № 10, без пациента",
    )
    a(
        "hand",
        "Рука взаимодействия",
        (1353, 885, 1476, 1011),
        OBSERVED,
        "Пульсирует от оранжевого до белого. Нажата один раз",
    )
    a = i.page("Больница", "Курс лечения", "275-bed-choice", "treatment", 1920)
    a(
        "start",
        "Подтверждение занятия койки",
        (361, 191, 1390, 260),
        INFO,
        "Количество здоровья увеличивается",
    )
    a("busy", "Занятая койка", (521, 419, 975, 480), INFO, "Повторное нажатие исключено")
    a = i.page("Больница", "Выписка", "280-bed-state", "discharge", 1920)
    a(
        "message",
        "Курс завершён",
        (357, 227, 1012, 263),
        INFO,
        "Нужна новая строка о выписке. Её положение меняется",
    )
    a(
        "free",
        "Койка освобождена",
        (518, 423, 983, 557),
        INFO,
        "Перезаход после подтверждения выписки",
    )


def coordinates(i):
    """The game returns its own world reference only when asked."""
    a = i.page("Навигация", "Ввод /mycords", "291-mycords", "cords", 1920)
    a(
        "line",
        "Введённая команда",
        (12, 602, 1904, 670),
        INFO,
        "Проверка всей строки перед отправкой",
    )
    a(
        "send",
        "Отправить /mycords",
        (1750, 982, 1918, 1077),
        OBSERVED,
        "Разовая сверка на остановке. В пути не повторять",
    )
    a = i.page("Навигация", "Ответ /mycords", "292-first-coordinates", "cords", 1920)
    a(
        "reply",
        "X, Y, Z и угол персонажа",
        (362, 234, 1240, 261),
        INFO,
        "Найти свежую строку по заголовку. Она сдвигается",
    )
    a(
        "world",
        "Интерьер и виртуальный мир",
        (1242, 234, 1379, 261),
        INFO,
        "Размер и положение зависят от длины координат",
    )


def inventory(folder: Path):
    i = Index()
    login(i, folder)
    for create in (entry, hud, lists, phone, map_page, exceptions_and_treatment, coordinates):
        create(i)
    return list(i.items.values())


def package(folder: Path):
    rows = inventory(folder)
    files = {}
    for stem in sorted({r.frame for r in rows}):
        f = folder / (stem + ".png")
        with f.open("rb") as stream:
            header = stream.read(24)
            if (
                header[:8] != b"\x89PNG\r\n\x1a\n"
                or header[12:16] != b"IHDR"
                or len(header) != 24
                or struct.unpack(">II", header[16:]) != SIZE
            ):
                raise ValueError(f"{stem}: expected a native Full HD PNG")
            stream.seek(0)
            digest = hashlib.file_digest(stream, "sha256").hexdigest()
        xml = f.with_name(stem + "-a9.xml")
        files[stem] = {
            "file": f.name,
            "sha256": digest,
            "tree": xml.name if xml.is_file() else None,
        }
    return {
        "build": 1641,
        "size": SIZE,
        "sources": files,
        "regions": [{**asdict(row), "fraction": row.fraction} for row in rows],
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    output = package(args.folder)
    # Exclusive creation protects original evidence if given a wrong output path.
    with args.output.open("x", encoding="utf-8") as dest:
        json.dump(output, dest, ensure_ascii=False, indent=2)
    print(len(output["regions"]), "regions in", len(output["sources"]), "frames")


if __name__ == "__main__":
    main()
