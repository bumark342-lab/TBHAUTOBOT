#!/usr/bin/env python3
"""
TBH: Task Bar Hero - автосундуки + склад (вкладки) + синтез по цвету.

Работает только по скриншотам и эмуляции мыши, в процесс игры не лезет.
Игру ищет сам: на любом мониторе, в любом из трёх масштабов интерфейса (x1, x1.25, x1.5),
в любом положении окон. Панели STASH и CUBE, если закрыты, открывает через панель HERO.

  pip install mss opencv-python numpy keyboard
  python tbh.py --monitors   список мониторов
  python tbh.py --version    номер версии (он же в первой строке tbh.log и в заголовке консоли)
  python tbh.py --check      что скрипт видит сейчас (пишет check.png с разметкой)
  python tbh.py --calib      F7: координаты и цвет под курсором
  python tbh.py --setup      задать интервал, класс и число крафтов (спрашивает при первом запуске)
  python tbh.py --dry --once холостой проход: клики только в лог
  python tbh.py              боевой режим (при старте 5 сек на то, чтобы убрать руки от мыши; --now: без этой паузы)

Настройки - в config.json рядом со скриптом (создаётся при первом запуске).
Хоткеи: F8 - пауза/продолжить, F9 - выход, F10 - запустить прогон прямо сейчас (не ждать таймер).
"""
import argparse
import ctypes
import json
import logging
import os
import re
import sys
import time

import cv2
import mss
import numpy as np

try:
    import keyboard
except Exception:  # не Windows / нет прав
    keyboard = None

IS_WIN = os.name == "nt"
if IS_WIN:
    import ctypes.wintypes
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)  # per-monitor DPI
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass

APP_NAME = "TBH-бот"
VERSION = "2.9.0"  # major.minor.patch: 2 - поиск игры где угодно и любой масштаб; 6 - интерфейс игры после обновления
HERE = os.path.dirname(os.path.abspath(__file__))
MSS = getattr(mss, "MSS", None) or mss.mss  # mss.mss в новых версиях устарел

# --------------------------------------------------------------------------- #
#  НАСТРОЙКИ ПОЛЬЗОВАТЕЛЯ (config.json)
# --------------------------------------------------------------------------- #
CFG: dict = dict(
    monitor="auto",          # "auto" - искать на всех мониторах, либо номер из --monitors
    game_scale="auto",       # "auto" или 1 / 1.25 / 1.5 (масштаб интерфейса в настройках игры)
    cycle_minutes=7,         # пауза между проходами
    idle_before_run_min=0,   # >0: не начинать проход, пока мышь/клавиатура не молчат столько минут; 0 = не ждать
    start_delay_seconds=5,   # пауза при запуске бота: убрать руки от мыши (не ждёт бездействия)
    idle_asked=False,        # False = при запуске один раз спросить про ожидание бездействия
    batch_asked=False,       # False = при запуске один раз спросить про режим синтеза (одиночный / пакетный)
    batch_mode="auto",       # пакетный синтез («Непрерывный» в игре): "auto" - как включено в игре, "on" - включать, "off" - выключать (тогда работают потолки классов)
    batch_repeat=True,       # в пакетном режиме нажимать «Ещё раз», пока кнопка горит синим
    batch_repeat_max=10,     # предохранитель: не больше стольких повторов подряд
    batch_timeout=90,        # сколько секунд ждать результата пакетного синтеза
    field_icon_click=True,   # нажимать молнию «N/4» на поле боя (переход на этап с хорошими наградами)
    field_check_seconds=20,  # как часто искать молнию на экране, в том числе во время ожидания между прогонами
    field_cooldown_min=5,    # не нажимать молнию чаще раза в столько минут (идёт особый этап)
    ensure_stash_items=True, # следить, чтобы стояла галочка «Включить предметы из тайника» в кубе
    max_game_errors=5,       # сколько окон ошибки игры подряд (без успешного прохода) терпеть, потом остановиться
    corrosion=True,          # модуль «коррозия» выполняется перед «синергией» (True/False)
    grade_rule=2,            # версия правила выбора класса (2 = "до класса", не включая его)
    modes=None,              # режимы автозаполнения и их настройки (см. MODE_DEFAULTS), заполняется ниже
    stash_tabs_limit="auto", # "auto" - все найденные страницы склада, либо максимум, который использовать
    wait_recheck_min=0,      # 0 = в режиме ожидания ничего не делать
    click_delay=0.35,        # пауза после обычного клика, с
    server_delay=3.0,        # пауза после синтеза (нужен сервер), с
    color_tol=15,            # допуск цвета класса предмета
    setup_done=False,        # False = при запуске спросить основные настройки
    search_seconds=10,       # сколько секунд искать пропавшие панели, прежде чем пытаться их открыть
    retry_seconds=10,        # пауза перед повторной попыткой после ошибки интерфейса
    max_ui_failures=10,      # сколько ошибок интерфейса подряд терпеть, потом остановиться
)

# Текущий активный модуль куба
ACTIVE_CUBE_MODULE: str | None = None

# Геометрия выпадающего списка модулей (эталон x1.5). Откалибровано на текущей вёрстке.
CUBE_MODULE_BTN        = (1115, 334)     # кнопка-плашка, открывающая список
CUBE_MODULE_ROW_X      = CUBE_MODULE_BTN[0]   # x клика по строке
CUBE_MODULE_ROW_PITCH  = 39              # высота одной строки
CUBE_MODULE_CHECK_STRIP = (1050, 1080)   # x-полоса, где стоит зелёная галочка выбранного пункта
CUBE_MODULE_MENU_BOX    = (1030, 340, 1200, 710)   # прямоугольник списка для детекта «открыт»

def _cube_module_row_y(index: int) -> int:
    """Y-центр строки модуля по её индексу в меню (строки идут под кнопкой-плашкой)."""
    return CUBE_MODULE_BTN[1] + (index + 1) * CUBE_MODULE_ROW_PITCH

# Все существующие модули куба в порядке меню. Индекс в списке = позиция пункта в меню.
# click — точка клика по строке в эталонных координатах (x1.5).
CUBE_MODULES: list[dict] = [
    dict(key="synthesis",   ru="синтез",      click=(CUBE_MODULE_ROW_X, _cube_module_row_y(0))),
    dict(key="alchemy",     ru="алхимия",     click=(CUBE_MODULE_ROW_X, _cube_module_row_y(1))),
    dict(key="corrosion",   ru="коррозия",    click=(CUBE_MODULE_ROW_X, _cube_module_row_y(2))),
    dict(key="crafting",    ru="крафт",       click=(CUBE_MODULE_ROW_X, _cube_module_row_y(3))),
    dict(key="decoration",  ru="украшение",   click=(CUBE_MODULE_ROW_X, _cube_module_row_y(4))),
    dict(key="engraving",   ru="гравировка",  click=(CUBE_MODULE_ROW_X, _cube_module_row_y(5))),
    dict(key="inscription", ru="надпись",     click=(CUBE_MODULE_ROW_X, _cube_module_row_y(6))),
    dict(key="removal",     ru="удаление",    click=(CUBE_MODULE_ROW_X, _cube_module_row_y(7))),
    dict(key="offering",    ru="подношение",  click=(CUBE_MODULE_ROW_X, _cube_module_row_y(8))),
    dict(key="attunement",  ru="настройка",   click=(CUBE_MODULE_ROW_X, _cube_module_row_y(9))),
]

# Используемые модули — только ключи, в порядке обхода (сначала коррозия, потом синергия).
CUBE_MODULES_WORKING: list[str] = ["corrosion", "synthesis"]


# Режимы автозаполнения куба (выпадающий список рядом с кнопкой автозаполнения).
# Для каждого режима отдельно: включён ли он, до какого класса грейдить (потолок РЕЗУЛЬТАТА: в синтез
# идут только классы ниже него) и сколько крафтов за прогон ("all" = пока есть материалы).
MODES = [
    ("gear", "снаряжение"),
    ("materials", "материалы"),
    ("accessory", "аксессуар"),
    ("relicarium", "реликварий"),
    ("relic", "реликвия"),
]
MODE_NAMES = [m for m, _ in MODES]
MODE_RU: dict[str, str] = dict(MODES)
MODE_DEFAULTS = {
    "gear": dict(enabled=True, synth_up_to="orange", crafts=3),
    "materials": dict(enabled=False, synth_up_to="green", crafts="all"),
    "accessory": dict(enabled=False, synth_up_to="orange", crafts="all"),
    "relicarium": dict(enabled=False, synth_up_to="green", crafts="all"),
    "relic": dict(enabled=False, synth_up_to="green", crafts="all"),
}
CFG["modes"] = {m: dict(v) for m, v in MODE_DEFAULTS.items()}

MAX_CRAFTS = 500             # предохранитель для режима "all"
STORE_EVERY = 20             # при длинных сериях крафтов раз в столько крафтов разгружаем инвентарь
OPEN_GAP = 120               # не нажимать одну и ту же кнопку открытия чаще, чем раз в столько секунд

# классы по возрастанию: цвет фона ячейки BGR (снято на реальных скриншотах)
GRADES: list[tuple[str, tuple[int, int, int]]] = [
    ("gray", (45, 45, 45)),            # обычный
    ("green", (26, 102, 51)),          # необычный
    ("blue", (115, 71, 33)),           # редкий
    ("orange", (5, 57, 131)),          # легендарный
    ("red", (15, 15, 117)),            # бессмертный
    ("purple", (105, 25, 84)),         # аркана
    ("transcendent", (49, 24, 102)),   # запредельный
]  # классы выше запредельного скрипт не знает и считает "слишком хорошими"
GRADE_NAMES = [g for g, _ in GRADES]
GRADE_RU = {"gray": "обычный", "green": "необычный", "blue": "редкий", "orange": "легендарный",
            "red": "бессмертный", "purple": "аркана", "transcendent": "запредельный"}

# --------------------------------------------------------------------------- #
#  ГЕОМЕТРИЯ ИНТЕРФЕЙСА (эталон: масштаб игры x1.5; все точки - в системе
#  координат эталонного скриншота, пересчитываются от заголовков панелей)
# --------------------------------------------------------------------------- #
REF_SCALE = 1.5
SCALES = (1.0, 1.25, 1.5)
THR = 0.8                                   # порог совпадения шаблонов

ANCHOR_TPL = {"stash": "anchor_stash.png", "hero": "anchor_hero.png", "cube": "anchor_cube.png"}
ANCHOR_REF = {"stash": (180, 258), "hero": (675, 258), "cube": (1160, 258)}  # левый верх шаблона

STASH_ORIGIN, PITCH, CELL, COLS, ROWS = (40, 387), 60, 48, 7, 7   # интерьер ячейки склада
TAB_SELECT_Y, TAB_CLICK_Y = 318, 338        # где смотреть "выбрана" и куда кликать (эталонные y)
TAB_BAND_Y = (322, 334)                     # полоса вкладок над цифрами - по ней находим сами вкладки
TAB_X_RANGE = (22, 470)                     # где в панели STASH искать вкладки (эталонные x)
TABS = []                                   # x центров найденных страниц склада (пиксели монитора)
SAVE_ALL, SORT_STASH = (309, 849), (436, 850)

CRAFT_SLOT9 = (1246, 561)                   # интерьер 9-й ячейки сетки куба
AUTOFILL, SYNTH, CLEAR = (1115, 672), (1318, 672), (1100, 596)
MODE_ARROW = (1217, 672)                    # квадратная кнопка со стрелкой рядом с автозаполнением
MODE_ROWS_Y = (720, 759, 798, 837, 876)     # центры пунктов списка (снаряжение ... реликвия)
MODE_ROW_X, MODE_PATCH_X = 1136, 1042       # куда кликать / где читать фон пункта (слева от иконки)
WARN_BAND = (1005, 616, 1415, 640)          # полоса под сеткой куба: тут игра пишет красное предупреждение
BATCH_TOGGLE_RECT, BATCH_TOGGLE_CLICK = (1246, 708, 1392, 748), (1318, 727)   # «Одиночный / Непрерывный»
BATCH_SYNTH_RECT = (1250, 650, 1390, 695)   # кнопка синтеза: в пакетном режиме светится синим
BATCH_EMPTY_RECT = (1000, 375, 1420, 460)   # оранжевое «Нет материалов для пакетной обработки» над сеткой
RESULT_HDR_REF = (1209, 330)                # центр заголовка RESULT; кнопки смещены от него (эталон x1.5)
RESULT_CONFIRM_OFF, RESULT_AGAIN_OFF = (84, 382), (-84, 382)   # от центра шаблона res_header.png
FIELD_CNT_OFF, FIELD_STAR_CENTER = (14, -22), (13, 23)   # «/4» над звездой и центр звезды (от левого верха шаблона)
TOGGLE_ON_REF = (1025, 704)                 # левый верх шаблона кнопки «предметы из тайника» (эталон)
TOGGLE_CLICK = (1074, 731)                  # центр этой кнопки (куда кликать)
CHECKBOX_REF = (1057, 727)                  # галочка «Включить предметы из тайника» (эталон)
ICON_REF, ICON_SIZE = (1045, 656), (28, 30)  # иконка режима перед надписью «Автозаполнение» (эталон)
ICON_THR, ICON_MARGIN = 0.78, 0.08          # порог совпадения иконки и запас над вторым кандидатом

HERO_BTN_X, HERO_BTN_Y = [539, 614, 688, 763, 838, 912], 835   # круглые кнопки панели HERO (после обновления игры: 6 штук)
BTN_IDX = {"stash": 0, "cube": 3}

def _pips(x0, y1=1004, y2=1012):
    """10 индикаторов-счётчиков: два ряда по 5 (ёмкость до 10 сундуков). Лишние позиции у карточек
    с меньшей ёмкостью - просто светлый фон, они считаются пустыми."""
    dx = (0, 10, 21, 31, 42)
    return [(x0 + d, y1) for d in dx] + [(x0 + d, y2) for d in dx]


# Значки сундуков над окном игры. Ищем ТОЛЬКО известные значки по картинке: сундук босса акта
# (тратит камни души) не нажимаем. ref - левый верх шаблона в эталонных координатах.
CHESTS: dict[str, dict] = {
    "rare": dict(label="редкий", tpl="chest_rare.png", ref=(195, 968), click=(216, 985),  # синяя рамка
                 pips=_pips(195)),
    "normal": dict(label="обычный", tpl="chest_normal.png", ref=(291, 968), click=(312, 985),  # коричневый
                   pips=_pips(291)),
    # Чумные земли: на тех же значках лежат оливковые "чумные" пятна, картинка другая, рамка белая
    # золотой сундук: другая картинка без тёмной рамки, индикаторы смещены (шаблон снят с поля боя)
    "gold": dict(label="золотой", tpl="chest_gold.png", ref=(579, 968), click=(605, 985),
                 pips=_pips(582, 1005, 1014)),
    "rare_plague": dict(label="чумной редкий", tpl="chest_rare_plague.png", ref=(387, 968),
                        click=(408, 985), pips=_pips(387, 1002, 1011)),
    "normal_plague": dict(label="чумной обычный", tpl="chest_normal_plague.png", ref=(483, 968),
                          click=(504, 985), pips=_pips(483, 1002, 1011)),
}

# --------------------------------------------------------------------------- #
log = logging.getLogger("tbh")
DRY: bool = False
paused: bool = False
stop_flag: bool = False
skip_flag: bool = False   # F10: пропустить ожидание
_last_pos: tuple[int, int] | None = None
_mon: dict[str, int] | None = None
_tpl_cache = {}
_open_clicks: dict[str, float] = {}                        # когда в последний раз нажимали кнопки открытия
ACTIVE_MODE = "gear"                                     # режим автозаполнения, для которого идёт синтез
_cur_mode: str | None = None                             # режим, подтверждённый по списку (None = неизвестен)
_warn_shot_done: bool = False                            # скриншот предупреждения куба сохраняем один раз за запуск
_field = {"check": 0.0, "click": -1e9}                   # поле боя: когда последний раз искали / нажимали молнию
_dialog_guard: bool = False                              # True - не бросать ErrorDialog (мы сами обрабатываем окно)
_stash_room: bool = True                                 # результат последней проверки склада (есть ли место)
_after_error: bool = False                               # после окна ошибки: восстановить куб и повторить крафт
_learned_icons = {}                                      # (режим, масштаб) -> иконка, запомненная при переключении
ST: dict = {"mon": None, "scale": None}                  # где игра и в каком она масштабе
ANCH: dict[str, tuple[int, int] | None] = {              # левый верх заголовков, координаты монитора
    "stash": None,
    "hero": None,
    "cube": None,
}


class UIError(Exception):
    pass


class Stop(Exception):
    pass


class ErrorDialog(Exception):
    """На экране окно ошибки игры (WARNING)."""


class GameClosed(Exception):
    """Игра закрылась после окна ошибки."""


class UserInterrupt(Exception):
    """Пользователь двигал мышь, таймер бездействия выдержан - проход надо начать заново."""


# --------------------------------------------------------------------------- #
#  Конфиг
# --------------------------------------------------------------------------- #
def save_config():
    with open(os.path.join(HERE, "config.json"), "w", encoding="utf-8") as f:
        json.dump(CFG, f, ensure_ascii=False, indent=2)


_need_grade_migration = False
_need_idle_question = False
_need_batch_question = False
_need_modes_question = False


def load_config():
    global _need_grade_migration, _need_idle_question, _need_modes_question, _need_batch_question
    path = os.path.join(HERE, "config.json")
    if not os.path.exists(path):
        save_config()
        return
    with open(path, encoding="utf-8") as f:
        data = json.load(f)
    # в старых конфигах класс и число крафтов были общими (для снаряжения), а "включительно";
    # теперь настройки по режимам. Переносим в режим "снаряжение" и один раз переспросим.
    legacy_up_to, legacy_crafts = data.get("synth_up_to"), data.get("synth_per_cycle")
    _need_modes_question = "modes" not in data
    _need_grade_migration = legacy_up_to is not None and data.get("grade_rule") != 2
    _need_idle_question = "idle_asked" not in data  # новая настройка: спросим один раз
    _need_batch_question = "batch_asked" not in data
    for k, v in data.items():
        if k in ("stash_tab_count", "synth_up_to", "synth_per_cycle"):
            continue  # устаревшие настройки
        if k == "modes":
            for m in MODE_NAMES:
                if isinstance(v, dict) and isinstance(v.get(m), dict):
                    CFG["modes"][m].update(v[m])
            continue
        if k in CFG:
            CFG[k] = v
        else:
            print(f"config.json: неизвестная настройка {k!r} (пропущена)")
    if not isinstance(CFG.get("corrosion"), bool):
        sys.exit("config.json: corrosion должен быть true или false")
    if _need_modes_question:
        g = CFG["modes"]["gear"]
        if legacy_up_to in GRADE_NAMES[1:]:
            g["synth_up_to"] = legacy_up_to
        if legacy_crafts == "all" or (isinstance(legacy_crafts, int) and not isinstance(legacy_crafts, bool)
                                      and legacy_crafts >= 1):
            g["crafts"] = legacy_crafts
    for m in MODE_NAMES:
        c = CFG["modes"][m]
        if not isinstance(c.get("enabled"), bool):
            sys.exit(f"config.json: modes.{m}.enabled должен быть true или false")
        if c.get("synth_up_to") not in GRADE_NAMES[1:]:
            sys.exit(f"config.json: modes.{m}.synth_up_to должен быть одним из {GRADE_NAMES[1:]} "
                     f"(это потолок результата; в синтез идут классы ниже него)")
        v = c.get("crafts")
        if v != "all" and not (isinstance(v, int) and not isinstance(v, bool) and v >= 1):
            sys.exit(f'config.json: modes.{m}.crafts - целое число от 1 или "all"')
    if CFG["game_scale"] != "auto" and float(CFG["game_scale"]) not in SCALES:
        sys.exit("config.json: game_scale должен быть auto, 1, 1.25 или 1.5")
    t = CFG["stash_tabs_limit"]
    if t != "auto" and not (isinstance(t, int) and not isinstance(t, bool) and t >= 1):
        sys.exit('config.json: stash_tabs_limit - целое число от 1 или "auto"')
    if not isinstance(CFG["cycle_minutes"], (int, float)) or CFG["cycle_minutes"] <= 0:
        sys.exit("config.json: cycle_minutes должен быть числом больше 0")
    for key in ("field_check_seconds", "field_cooldown_min"):
        if not isinstance(CFG[key], (int, float)) or isinstance(CFG[key], bool) or CFG[key] < 0:
            sys.exit(f"config.json: {key} должен быть числом от 0")
    if CFG["batch_mode"] not in ("auto", "on", "off"):
        sys.exit('config.json: batch_mode должен быть "auto", "on" или "off"')
    for key in ("idle_before_run_min", "start_delay_seconds"):
        if not isinstance(CFG[key], (int, float)) or isinstance(CFG[key], bool) or CFG[key] < 0:
            sys.exit(f"config.json: {key} должен быть числом от 0")


def _ask(prompt, default_text, parse):
    while True:
        raw = input(f"{prompt} [{default_text}]: ").strip()
        if raw == "":
            return None  # оставить как есть
        try:
            return parse(raw)
        except ValueError as e:
            print("   ", e if str(e) else "не понял, попробуйте ещё раз")


def _parse_minutes(raw):
    try:
        v = float(raw.replace(",", "."))
    except ValueError:
        raise ValueError("введите число минут, например 7")
    if v <= 0:
        raise ValueError("нужно число больше нуля")
    return int(v) if v == int(v) else v


def _parse_idle(raw):
    try:
        v = float(raw.replace(",", "."))
    except ValueError:
        raise ValueError("введите число минут, например 5 (0 - не ждать)")
    if v < 0:
        raise ValueError("число не меньше нуля")
    return int(v) if v == int(v) else v


def _parse_batch(raw):
    r = raw.strip().lower()
    table = {"1": "off", "2": "on", "3": "auto", "off": "off", "on": "on", "auto": "auto",
             "мин": "off", "миним": "off", "слить": "on", "все": "on", "всё": "on", "игра": "auto", "как": "auto"}
    for key, val in table.items():
        if r == key or (len(key) >= 3 and r.startswith(key)):
            return val
    raise ValueError("введите 1, 2 или 3")


def _batch_question():
    """Режим синтеза в кубе: бот сам определяет текущий режим по переключателю «Одиночный / Непрерывный»
    и при необходимости переключает."""
    print("\n4) Режим синтеза в кубе (переключатель «Одиночный / Непрерывный»; бот определяет текущий режим")
    print("   и при необходимости сам его переключает; переключатель открывается в древе прокачки):")
    print("   1. минимальная очистка: одиночный синтез по вашим потолкам классов и числу крафтов;")
    print("      массово сливать вещи вы будете сами")
    print("   2. слить всё в афк: «Непрерывный» (пакетный) синтез; предметы подбирает игра, потолок класса")
    print("      и число крафтов бот не задаёт - расходуются все подходящие предметы")
    print("   3. как включено в игре: бот переключатель не трогает")
    names = {"off": 1, "on": 2, "auto": 3}
    cur = CFG["batch_mode"]
    v = _ask("   Номер", f"{names.get(cur, 3)}", _parse_batch)
    if v is not None:
        CFG["batch_mode"] = v
    CFG["batch_asked"] = True


def ask_batch_question():
    """Один раз после обновления: режим синтеза (одиночный / пакетный)."""
    print("\n=== Новая настройка: режим синтеза ===")
    _batch_question()
    save_config()
    print({"off": "Сохранено: минимальная очистка (одиночный синтез по потолкам).",
           "on": "Сохранено: сливаем всё («Непрерывный» синтез).",
           "auto": "Сохранено: режим синтеза не переключаем."}[CFG["batch_mode"]], "\n")


def _idle_question():
    print("\n5) Сколько минут ждать бездействия перед каждым прогоном.")
    print("   Если вы за компьютером (двигаете мышь, печатаете), бот не начнёт прогон, пока")
    print("   не будет столько минут тишины. Так он не мешает вам работать.")
    print("   0 - не ждать: бот работает строго по таймеру, не обращая на вас внимания.")
    cur = CFG["idle_before_run_min"]
    v = _ask("   Минут бездействия", cur, _parse_idle)
    if v is not None:
        CFG["idle_before_run_min"] = v
    CFG["idle_asked"] = True


def ask_idle_question():
    """Один раз после обновления: спрашиваем про ожидание бездействия."""
    print("\n=== Новая настройка ===")
    print("Сейчас в config.json ожидание бездействия:",
          f"{CFG['idle_before_run_min']} мин" if CFG["idle_before_run_min"] else "выключено (0)")
    _idle_question()
    save_config()
    v = CFG["idle_before_run_min"]
    print("Сохранено:", f"ждать {v} мин бездействия перед прогоном." if v else "не ждать бездействия.", "\n")


def _parse_grade(raw):
    r = raw.strip().lower()
    options = GRADE_NAMES[1:]  # "обычный" как потолок смысла не имеет: ниже него нет классов
    if r.isdigit():
        i = int(r) - 1
        if 0 <= i < len(options):
            return options[i]
        raise ValueError(f"номер от 1 до {len(options)}")
    for g in options:
        if r in (g, GRADE_RU[g]):
            return g
    raise ValueError("введите номер из списка или название класса")


def _parse_crafts(raw):
    r = raw.strip().lower()
    if r in ("all", "все", "всё", "0", "до конца"):
        return "all"
    try:
        v = int(r)
    except ValueError:
        raise ValueError("введите целое число или слово «все»")
    if v < 1:
        raise ValueError("число от 1 или слово «все»")
    return v


def _grade_question(mode):
    """Потолок класса для режима: в синтез идут только классы ниже выбранного."""
    options = GRADE_NAMES[1:]
    print(f"\n   Режим «{MODE_RU[mode]}»: до какого класса грейдить.")
    print("   Выбранный класс - потолок: предметы этого класса и выше в синтез НЕ идут,")
    print("   в синтез идут только классы ниже (из 9 предметов получается класс на ступень выше).")
    for i, g in enumerate(options, 1):
        below = ", ".join(GRADE_RU[x] for x in GRADE_NAMES[:GRADE_NAMES.index(g)])
        print(f"   {i}. {GRADE_RU[g]} ({g}) - в синтез пойдут: {below}")
    cur = CFG["modes"][mode]["synth_up_to"]
    v = _ask("   Номер или название", f"{options.index(cur) + 1} - {GRADE_RU[cur]}" if cur in options else "-",
             _parse_grade)
    if v is not None:
        CFG["modes"][mode]["synth_up_to"] = v
    CFG["grade_rule"] = 2


def _crafts_question(mode):
    print(f"\n   Режим «{MODE_RU[mode]}»: сколько крафтов за прогон (когда склад забит).")
    print("   Число (например 3) или «все» - пока есть материалы подходящих классов.")
    cur = CFG["modes"][mode]["crafts"]
    v = _ask("   Число или «все»", "все" if cur == "all" else cur, _parse_crafts)
    if v is not None:
        CFG["modes"][mode]["crafts"] = v


def _parse_modes(raw):
    """«1 2», «1,2», «снаряжение материалы», «все» -> список режимов."""
    chosen = []
    for t in re.split(r"[,;\s]+", raw.strip().lower()):
        if not t:
            continue
        if t in ("все", "всё", "all"):
            return list(MODE_NAMES)
        if t.isdigit() and 1 <= int(t) <= len(MODES):
            m = MODE_NAMES[int(t) - 1]
        else:
            hits = [k for k, ru in MODES if t == k or ru.startswith(t)]
            if len(hits) != 1:
                raise ValueError(f"не понял «{t}»: введите номера через пробел, например 1 2")
            m = hits[0]
        if m not in chosen:
            chosen.append(m)
    if not chosen:
        raise ValueError("выберите хотя бы один режим")
    return chosen


def _modes_questions():
    """Какие режимы автозаполнения обрабатывать + настройки каждого включённого."""
    print("\n2) Какие режимы автозаполнения обрабатывать (куб, список рядом с кнопкой «Автозаполнение»):")
    for i, (m, ru) in enumerate(MODES, 1):
        print(f"   {i}. {ru}")
    print("   Введите номера через пробел (например «1 2»), «все» или Enter, чтобы оставить как есть.")
    cur = [m for m in MODE_NAMES if CFG["modes"][m]["enabled"]]
    cur_txt = " ".join(str(MODE_NAMES.index(m) + 1) for m in cur) or "-"
    v = _ask("   Режимы", cur_txt, _parse_modes)
    if isinstance(v, list):
        for m in MODE_NAMES:
            CFG["modes"][m]["enabled"] = m in v
    print("\n3) Настройки режимов. У каждого режима свой потолок класса и своё число крафтов:")
    for m in MODE_NAMES:
        if CFG["modes"][m]["enabled"]:
            _grade_question(m)
            _crafts_question(m)


def ask_modes_question(grade_note=False):
    """Один раз после обновления: режимы автозаполнения и настройки по режимам."""
    print("\n=== Новое: режимы автозаполнения ===")
    print("Теперь бот умеет переключать автозаполнение куба: снаряжение, материалы, аксессуар,")
    print("реликварий, реликвия. У каждого режима свои настройки.")
    if grade_note:
        print("ВАЖНО: выбранный класс теперь - потолок и в синтез НЕ идёт (раньше шёл включительно).")
    _modes_questions()
    CFG["setup_done"] = True
    save_config()
    print_modes_summary()


def print_modes_summary():
    print("\nСохранено в config.json. Режимы автозаполнения:")
    for m in MODE_NAMES:
        c = CFG["modes"][m]
        if c["enabled"]:
            below = ", ".join(GRADE_RU[g] for g in grades_for_synth(m)) or "ничего"
            n = "пока есть материалы" if c["crafts"] == "all" else c["crafts"]
            print(f"   {MODE_RU[m]}: грейдим до «{GRADE_RU[c['synth_up_to']]}» (в синтез идут: {below}); "
                  f"крафтов за прогон: {n}")
    off = [MODE_RU[m] for m in MODE_NAMES if not CFG["modes"][m]["enabled"]]
    if off:
        print("   выключены:", ", ".join(off))
    print()


def run_setup():
    """Мастер настройки: интервал, режимы автозаполнения (класс и число крафтов у каждого), бездействие."""
    print("\n=== Настройка бота (Enter - оставить значение в скобках) ===")
    print("Изменить позже: python tbh.py --setup или правка config.json\n")
    v = _ask("1) Интервал между прогонами, минут", CFG["cycle_minutes"], _parse_minutes)
    if v is not None:
        CFG["cycle_minutes"] = v
    _modes_questions()
    _batch_question()
    _idle_question()
    CFG["setup_done"] = True
    save_config()
    print_modes_summary()
    iv = CFG["idle_before_run_min"]
    bm = {"off": "одиночный синтез (минимальная очистка)", "on": "«Непрерывный» синтез (слить всё)",
          "auto": "как включено в игре"}[CFG["batch_mode"]]
    print(f"Прогон каждые {CFG['cycle_minutes']} мин; режим синтеза: {bm}; ожидание бездействия: "
          f"{str(iv) + ' мин' if iv else 'выключено'}.\n")


# --------------------------------------------------------------------------- #
#  Экран, мониторы, масштаб
# --------------------------------------------------------------------------- #
def _grab_all():
    """[(монитор, скриншот BGR), ...] по всем мониторам."""
    with MSS() as sct:
        return [(dict(m), np.ascontiguousarray(np.array(sct.grab(m))[:, :, :3])) for m in sct.monitors[1:]]


def _grab_one(i):
    with MSS() as sct:
        mons = sct.monitors[1:]
        if i >= len(mons):
            raise IndexError(i)
        return dict(mons[i]), np.ascontiguousarray(np.array(sct.grab(mons[i]))[:, :, :3])


def K():
    return (ST["scale"] or REF_SCALE) / REF_SCALE


def Zp(v):
    return max(1, int(round(v * K())))


def tpl(name: str, s=None):
    s = s or ST["scale"] or REF_SCALE
    key = (name, s)
    if key not in _tpl_cache:
        t = cv2.imread(os.path.join(HERE, "tpl", name))
        if t is None:
            raise UIError(f"нет шаблона tpl/{name}")

        k = s / REF_SCALE
        if k != 1:
            t = cv2.resize(t, None, fx=k, fy=k, interpolation=cv2.INTER_AREA)
        _tpl_cache[key] = t

    return _tpl_cache[key]


def match(img, name: str, s=None) -> tuple[float, tuple[int, int]]:
    t = tpl(name, s)
    if img.shape[0] < t.shape[0] or img.shape[1] < t.shape[1]:
        return 0.0, (0, 0)

    m = np.nan_to_num(cv2.matchTemplate(img, t, cv2.TM_CCOEFF_NORMED), nan=0.0, posinf=0.0, neginf=0.0)
    _, mx, _, loc = cv2.minMaxLoc(m)

    return float(mx), (int(loc[0]), int(loc[1]))


def have(img, name: str, thr: float | int=THR) -> bool:
    return match(img, name)[0] >= thr


def match_opener(img, s=None):
    """Иконка открытия Hero справа в полосе арены. Две формы: стрелка вниз (какие-то панели открыты) и стрелка
    вверх (панелей нет). На ней бывает красная точка-уведомление в правом верхнем углу, поэтому угол при
    сравнении игнорируется; найденное место проверяется по левой нижней части значка.
    -> (совпадение, левый верх, (ширина, высота), "down"/"up")."""
    k = (s or ST["scale"] or REF_SCALE) / REF_SCALE

    best: tuple[float, tuple[int, int], tuple[int, int], str] = (0.0, (0, 0), (0, 0), "down")
    for state in ("down", "up"):
        t = tpl(f"opener_{state}.png", s)
        h, w = t.shape[:2]
        if img.shape[0] < h or img.shape[1] < w:
            continue

        mask = np.full(t.shape, 255, np.uint8)
        mask[0:int(round(11 * k)), int(round(18 * k)):] = 0
        m = cv2.matchTemplate(img, t, cv2.TM_CCORR_NORMED, mask=mask)
        m = np.where((m >= 0) & (m <= 1.0001), m, 0.0)  # на однотонных участках бывают вырожденные значения

        _, mx, _, loc = cv2.minMaxLoc(m)
        loc_t: tuple[int, int] = (int(loc[0]), int(loc[1]))

        r0, c1 = int(round(12 * k)), max(4, int(round(20 * k)))
        reg = img[loc_t[1] + r0:loc_t[1] + h, loc_t[0]:loc_t[0] + c1]

        v = 0.0
        sub = t[r0:, :c1]
        if reg.shape[:2] == sub.shape[:2] and sub.size:
            v = float(np.nan_to_num(cv2.matchTemplate(reg, sub, cv2.TM_CCOEFF_NORMED)).max())
        score = min(float(mx), v)
        if score > best[0]:
            best = (score, loc_t, (w, h), state)

    return best


def locate_game(allow_open: bool=True):
    """Ищем игру на всех мониторах и во всех масштабах по заголовкам панелей."""
    global _mon
    scales = SCALES if CFG["game_scale"] == "auto" else (float(CFG["game_scale"]),)
    shots = _grab_all()
    idxs = range(len(shots)) if CFG["monitor"] == "auto" else [int(CFG["monitor"]) - 1]

    best = icon = None
    for i in idxs:
        mon, img = shots[i]
        for s in scales:
            for name in ANCHOR_TPL.values():
                sc, _ = match(img, name, s)
                if best is None or sc > best[0]:
                    best = (sc, i, s)
            sc, loc, size, _ = match_opener(img, s)
            if icon is None or sc > icon[0]:
                icon = (sc, i, s, loc, size)

    if best and best[0] >= THR:
        ST.update(mon=best[1], scale=best[2])
        _mon = shots[best[1]][0]
        log.info("игра найдена: монитор %d, масштаб x%s (совпадение %.2f)", best[1] + 1, best[2], best[0])
        return

    if allow_open and icon and icon[0] >= THR and may_click("opener"):
        ST.update(mon=icon[1], scale=icon[2])
        _mon = shots[icon[1]][0]
        log.info("панели закрыты, нашёл иконку открытия Hero (монитор %d, масштаб x%s) - нажимаю",
                 icon[1] + 1, icon[2])
        click(icon[3][0] + icon[4][0] // 2, icon[3][1] + icon[4][1] // 2)
        nap(1.5)
        return locate_game(allow_open=False)

    raise UIError("игра не найдена ни на одном мониторе (нет панелей и иконки открытия Hero)")


def _now():
    return time.time()


def may_click(key):
    """Кнопки открытия - переключатели: повторное нажатие скрывает то, что открыли.
    Поэтому одну и ту же кнопку не жмём чаще раза в OPEN_GAP секунд."""
    t = _now()
    last = _open_clicks.get(key)
    if last is not None and t - last < OPEN_GAP:
        log.warning("кнопку %r уже нажимал %d с назад - повторно не нажимаю, чтобы не скрыть панели",
                    key, int(t - last))
        return False
    _open_clicks[key] = t
    return True


def anchor_scores(img):
    return {g: round(match(img, name)[0], 2) for g, name in ANCHOR_TPL.items()}


def refresh_anchors(img):
    for g in ("stash", "cube"):
        sc, loc = match(img, ANCHOR_TPL[g])
        ANCH[g] = loc if sc >= THR else None


def find_hero(img=None):
    img = grab() if img is None else img
    sc, loc = match(img, ANCHOR_TPL["hero"])
    ANCH["hero"] = loc if sc >= THR else None
    return ANCH["hero"] is not None


def grab():
    """Скриншот монитора с игрой (BGR); заодно обновляем положение панелей."""
    global _mon
    if ST["mon"] is None:
        locate_game(allow_open=False)
    try:
        _mon, img = _grab_one(ST["mon"])
    except IndexError:
        ST["mon"] = None
        locate_game(allow_open=False)
        _mon, img = _grab_one(ST["mon"])
    refresh_anchors(img)
    if not _dialog_guard and find_dialog(img) is not None:
        raise ErrorDialog()
    return img


def P(group: str, p: tuple[int, int]) -> tuple[int, int]:
    """Эталонная точка p панели group -> координаты монитора с учётом положения и масштаба."""
    a = ANCH[group] # левый верх якоря на мониторе
    if a is None:
        raise UIError(f"панель {group.upper()} не найдена на экране")

    rx, ry = ANCHOR_REF[group] # левый верх якоря в эталоне
    k = K()

    return int(round(a[0] + (p[0] - rx) * k)), int(round(a[1] + (p[1] - ry) * k))


# --------------------------------------------------------------------------- #
#  Ввод
# --------------------------------------------------------------------------- #
def cursor_pos():
    pt = ctypes.wintypes.POINT()
    ctypes.windll.user32.GetCursorPos(ctypes.byref(pt))
    return pt.x, pt.y


def idle_seconds():
    """Сколько секунд не было ввода от пользователя (мышь/клавиатура)."""
    class LASTINPUTINFO(ctypes.Structure):
        _fields_ = [("cbSize", ctypes.c_uint), ("dwTime", ctypes.c_uint)]
    lii = LASTINPUTINFO()
    lii.cbSize = ctypes.sizeof(lii)
    ctypes.windll.user32.GetLastInputInfo(ctypes.byref(lii))
    return ((ctypes.windll.kernel32.GetTickCount() - lii.dwTime) & 0xFFFFFFFF) / 1000.0


def nap(sec):
    """Сон с обработкой F9 (выход) и F8 (пауза)."""
    end = time.time() + sec
    while True:
        if stop_flag:
            raise Stop()
        while paused:
            if stop_flag:
                raise Stop()
            time.sleep(0.2)
            end += 0.2
        left = end - time.time()
        if left <= 0:
            return
        time.sleep(min(0.05, left))


def _line(text):
    """Одна обновляемая строка в консоли (в лог-файл не пишется)."""
    sys.stdout.write("\r" + text.ljust(79))
    sys.stdout.flush()


def countdown(sec, label="Следующий прогон через"):
    """Обратный отсчёт с живой строкой; пауза (F8) время не съедает, F10 - запустить сейчас.
    -> True, если ожидание пропущено вручную."""
    global skip_flag
    skip_flag = False
    end = time.time() + sec
    log.info("%s %s (в %s)", label, f"{int(sec) // 60:02d}:{int(sec) % 60:02d}",
             time.strftime("%H:%M:%S", time.localtime(end)))
    while True:
        if skip_flag:
            skip_flag = False
            _line("")
            sys.stdout.write("\r")
            log.info("прогон запущен вручную (F10)")
            return True
        left = end - time.time()
        if left <= 0:
            break
        if not paused:
            try:
                field_watch()
            except (UIError, cv2.error, IndexError) as e:
                log.warning("проверка молнии на поле боя: %s", e)
        if paused:
            _line("ПАУЗА (F8 - продолжить, F9 - выход)")
        else:
            _line(f"{label} {int(left) // 60:02d}:{int(left) % 60:02d}"
                  f"  (старт в {time.strftime('%H:%M:%S', time.localtime(end))}; "
                  f"F10 - сейчас, F8 - пауза, F9 - выход)")
        tick = min(0.25, left)
        t0 = time.time()
        nap(tick)
        dt = time.time() - t0
        if dt > tick + 0.5:  # стояли на паузе - сдвигаем конец
            end += dt - tick
    _line("")
    sys.stdout.write("\r")
    return False


def idle_wait(label):
    """Режим ожидания: показываем, сколько времени уже ждём. F10 - сделать проход сейчас.
    -> True, если вышли по F10."""
    global skip_flag
    skip_flag = False
    t0 = time.time()
    while True:
        if skip_flag:
            skip_flag = False
            _line("")
            sys.stdout.write("\r")
            log.info("проход запущен вручную (F10)")
            return True
        try:
            field_watch()
        except (UIError, cv2.error, IndexError) as e:
            log.warning("проверка молнии на поле боя: %s", e)
        e = int(time.time() - t0)
        _line(f"{label} {e // 3600:02d}:{e % 3600 // 60:02d}:{e % 60:02d} (F10 - проход сейчас, F9 - выход)")
        nap(0.25)


def wait_for_user_idle(force=False):
    """Не начинаем проход, пока вы работаете за компьютером (F10 - не ждать)."""
    global skip_flag
    need = CFG["idle_before_run_min"] * 60
    if force or need <= 0 or not IS_WIN or DRY:
        return
    skip_flag = False
    while True:
        if skip_flag:
            skip_flag = False
            _line("")
            log.info("неактивность не дожидаюсь - запуск вручную (F10)")
            return
        idle = idle_seconds()
        if idle >= need:
            _line("")
            return
        left = int(need - idle)
        _line(f"Вы за компьютером: жду {left // 60:02d}:{left % 60:02d} без ввода "
              f"(нужно {CFG['idle_before_run_min']} мин; F10 - не ждать, F9 - выход)")
        nap(0.25)


def on_user_moved_mouse():
    """Мышь сдвинули прямо во время прохода. Ставим на паузу. Если включён таймер бездействия
    (idle_before_run_min > 0), он стартует СРАЗУ: когда столько минут не будет ввода (считая от
    этого момента), проход перезапускается с начала. Без таймера - пауза до F8."""
    global paused
    need = CFG["idle_before_run_min"] * 60
    paused = True
    if need <= 0 or not IS_WIN:
        log.warning("Мышь сдвинули вручную прямо во время прохода - пауза (F8 чтобы продолжить)")
        nap(0)  # ждём F8
        return
    log.warning("Мышь сдвинули вручную прямо во время прохода - пауза. Таймер бездействия запущен: "
                "перезапущу проход, когда %s мин не будет ввода (F8 - продолжить сразу)",
                CFG["idle_before_run_min"])
    t0 = time.time()
    while paused:
        if stop_flag:
            raise Stop()
        idle = min(idle_seconds(), time.time() - t0)  # отсчёт - с момента обнаружения
        if idle >= need:
            paused = False
            _line("")
            sys.stdout.write("\r")
            log.info("Ввода не было %s мин - перезапускаю проход с начала", CFG["idle_before_run_min"])
            raise UserInterrupt()
        left = int(need - idle)
        _line(f"Пауза: мышь сдвинули. Продолжу через {left // 60:02d}:{left % 60:02d} без ввода "
              f"(F8 - сразу, F9 - выход)")
        time.sleep(0.25)
    _line("")
    sys.stdout.write("\r")
    log.info("продолжаю по F8")


def park_cursor() -> bool:
    """Увести курсор с панелей на нейтральное место (над панелями, под ними или сбоку). Подсказка
    предмета, на который наведён курсор, закрывает заголовки панелей и бот решает, что панели нет.
    Только перемещение курсора, без клика. -> True, если курсор перемещён."""
    global _last_pos
    if _mon is None:
        return False

    w, h = _mon["width"], _mon["height"]
    pts = []
    known = [v for v in ANCH.values() if v is not None]
    if known:
        k = K()
        xs, top = [p[0] for p in known], min(p[1] for p in known)
        cx = (min(xs) + max(xs) + int(480 * k)) // 2
        pts += [(cx, top - int(130 * k)),             # над панелями
                (cx, top + int(720 * k)),             # под панелями
                (max(xs) + int(560 * k), top + int(100 * k)),   # справа
                (min(xs) - int(60 * k), top + int(100 * k))]    # слева
    pts += [(w // 2, 6), (w - 6, h // 2)]
    for x, y in pts:
        if 6 <= x <= w - 6 and 6 <= y <= h - 6:
            if DRY or not IS_WIN:
                log.info("[dry] увожу курсор в %s,%s", x, y)
            else:
                ctypes.windll.user32.SetCursorPos(_mon["left"] + x, _mon["top"] + y)
                _last_pos = (_mon["left"] + x, _mon["top"] + y)
            nap(0.5)  # подсказка предмета исчезает не мгновенно
            return True
    return False


def click(x, y):
    """ЛКМ по точке (x, y) монитора с игрой."""
    global _last_pos, paused
    if DRY:
        log.info("[dry] click %s,%s", x, y)
        nap(0.05)
        return

    if _mon is None:
        return

    click_x, click_y = _mon["left"] + x, _mon["top"] + y
    if _last_pos is not None:
        cx, cy = cursor_pos()
        if abs(cx - _last_pos[0]) > 8 or abs(cy - _last_pos[1]) > 8:
            _last_pos = None
            on_user_moved_mouse()  # может бросить UserInterrupt

    u = ctypes.windll.user32
    u.SetCursorPos(click_x - 4, click_y)
    time.sleep(0.04)
    u.SetCursorPos(click_x, click_y)
    time.sleep(0.08)
    u.mouse_event(0x0002, 0, 0, 0, 0)  # LEFTDOWN
    time.sleep(0.05)
    u.mouse_event(0x0004, 0, 0, 0, 0)  # LEFTUP
    _last_pos = (click_x, click_y)
    nap(CFG["click_delay"])

def mouse_move(x: int, y: int):
    if _mon is None:
        return

    move_x, move_y = _mon["left"] + x, _mon["top"] + y
    u = ctypes.windll.user32
    u.SetCursorPos(move_x, move_y)
    nap(CFG["click_delay"])


def keep_awake():
    if IS_WIN:  # не засыпать и не гасить экран, пока скрипт работает
        ctypes.windll.kernel32.SetThreadExecutionState(0x80000000 | 0x1 | 0x2)


def shot(name: str):
    os.makedirs(os.path.join(HERE, "shots"), exist_ok=True)
    path = os.path.join(HERE, "shots", f"{time.strftime('%m%d_%H%M%S')}_{name}.png")
    try:
        cv2.imwrite(path, _grab_one(ST["mon"])[1] if ST["mon"] is not None else _grab_all()[0][1])
        log.info("скриншот: %s", path)
    except Exception as e:  # noqa
        log.error("скриншот не удался: %s", e)


# --------------------------------------------------------------------------- #
#  Распознавание
# --------------------------------------------------------------------------- #
def read_cell(img, x: int, y: int) -> tuple[bool, tuple[int, int, int]]:
    """-> (занята ли ячейка, медианный цвет фона BGR). x, y - левый верх интерьера ячейки."""
    s, w, m = Zp(CELL), max(2, Zp(4)), max(3, Zp(8))
    p = img[y:y + s, x:x + s].astype(np.float32)
    if p.shape[0] < s or p.shape[1] < s:
        return False, (0, 0, 0)

    occupied = float(p[m:s - m, m:s - m].std(axis=(0, 1)).mean()) > 12
    ring = np.concatenate([p[:w].reshape(-1, 3), p[:, :w].reshape(-1, 3), p[:, s - w:].reshape(-1, 3)])
    ring = ring[ring.max(axis=1) >= 25]  # выкидываем чёрную обводку иконок

    if len(ring) < 10:
        return occupied, (0, 0, 0)       # фон не прочитался -> потом "слишком хорошее"

    med = np.median(ring, axis=0)
    return occupied, (int(med[0]), int(med[1]), int(med[2]))


def grade_of(color: tuple[int, int, int]) -> str | None:
    """ Определение редкости по цвету. """
    name, ref = min(GRADES, key=lambda g: max(abs(c - k) for c, k in zip(color, g[1])))
    d = max(abs(c - k) for c, k in zip(color, ref))
    if d <= CFG["color_tol"]:
        return name

    # запасной вариант: тот же оттенок, но ярче или темнее (так выглядят реликвии): сравниваем
    # цвет, нормированный на самый яркий канал, и яркость относительно эталона
    m = max(color)
    if m < 40:
        return None

    best: tuple[float, str] | None = None
    for g, r in GRADES:
        mr = max(r)
        dd = max(abs(c / m - k / mr) for c, k in zip(color, r))
        if dd <= 0.10 and 0.7 <= m / mr <= 1.8 and (best is None or dd < best[0]):
            best = (dd, g)

    return best[1] if best else None


def grade_allowed(grade: str | None, mode: str | None=None):
    """В синтез идут классы строго НИЖЕ выбранного (из 9 предметов получается класс на ступень выше)."""
    ceiling = CFG["modes"][mode or ACTIVE_MODE]["synth_up_to"]
    return grade is not None and GRADE_NAMES.index(grade) < GRADE_NAMES.index(ceiling)


def grades_for_synth(mode: str | None=None):
    return [g for g in GRADE_NAMES if grade_allowed(g, mode)]


def stash_cell_xy(c, r):
    return P("stash", (STASH_ORIGIN[0] + c * PITCH, STASH_ORIGIN[1] + r * PITCH))


def craft_slot9(img=None):
    """-> 'empty' | 'ok' (класс разрешён) | 'too_good', цвет."""
    img = grab() if img is None else img
    occ, color = read_cell(img, *P("cube", CRAFT_SLOT9))
    if not occ:
        return "empty", color
    return ("ok" if grade_allowed(grade_of(color)) else "too_good"), color


def craft_warning(img=None):
    """Красный текст-предупреждение под сеткой куба (например «Включён предмет выше уровня выбранного
    рецепта»). Ищем красные пиксели в полосе между сеткой и кнопкой автозаполнения."""
    img = grab() if img is None else img
    x0, y0 = P("cube", (WARN_BAND[0], WARN_BAND[1]))
    x1, y1 = P("cube", (WARN_BAND[2], WARN_BAND[3]))
    reg = img[max(0, y0):y1, max(0, x0):x1].astype(int)
    if reg.size == 0:
        return False
    b, g, r = reg[..., 0], reg[..., 1], reg[..., 2]
    n = int(((r >= 140) & (g <= 100) & (b <= 70) & (r - g >= 70)).sum())
    return n >= max(40, int(150 * K() ** 2))


def stash_full(img=None):
    """После сортировки смотрим только последнюю (49-ю) ячейку склада."""
    img = grab() if img is None else img
    return read_cell(img, *stash_cell_xy(COLS - 1, ROWS - 1))[0]


def find_chests(img):
    """-> {класс: (сколько сундуков, точка клика, совпадение)} для найденных значков."""
    cand = {}
    for name, c in CHESTS.items():
        sc, loc = match(img, c["tpl"])
        if sc >= c.get("thr", THR):
            cand[name] = (sc, loc)
    tol = max(6, Zp(12))
    for a in list(cand):  # один значок не засчитываем двум классам: остаётся лучшее совпадение
        for b in list(cand):
            if a != b and a in cand and b in cand:
                (sa, la), (sb, lb) = cand[a], cand[b]
                if abs(la[0] - lb[0]) <= tol and abs(la[1] - lb[1]) <= tol and sa < sb:
                    del cand[a]
    k = K()
    out = {}
    for name, (sc, loc) in cand.items():
        c = CHESTS[name]
        n = 0
        for px, py in c["pips"]:
            x = loc[0] + int(round((px - c["ref"][0]) * k))
            y = loc[1] + int(round((py - c["ref"][1]) * k))
            px = img[y - 1:y + 2, x - 1:x + 2].reshape(-1, 3).mean(axis=0)
            # квадратик занят, если он тёмный (коричневый, синий) или цветной (фиолетовый); пустой - светло-серый
            if px.mean() < 150 or (px.max() - px.min()) >= 80:
                n += 1
        pos = (loc[0] + int(round((c["click"][0] - c["ref"][0]) * k)),
               loc[1] + int(round((c["click"][1] - c["ref"][1]) * k)))
        out[name] = (n, pos, sc)
    return out


def chest_count(img, name):
    return find_chests(img).get(name, (0, None, 0))[0]


def tab_runs(mask, min_w, max_gap):
    """Сплошные участки True в одномерной маске -> [(начало, конец)], со склейкой мелких разрывов."""
    runs: list[tuple[int, int]] = []
    start: int | None = None
    end: int = 0
    gap: int = 0

    for x, v in enumerate(mask):
        if v:
            if start is None:
                start = x
            gap = 0
            end = x
        elif start is not None:
            gap += 1
            if gap > max_gap:
                runs.append((start, end))
                start, gap = None, 0

    if start is not None:
        runs.append((start, end))

    return [(a, b) for a, b in runs if b - a + 1 >= min_w]


def detect_tabs(img):
    """X-центры страниц склада слева направо (пиксели монитора). Страницы - коричнево-оранжевые вкладки
    с цифрами; серый "+" (купить страницу) и зелёная вкладка (материалы) не считаются."""
    x0 = P("stash", (TAB_X_RANGE[0], 0))[0]
    x1 = P("stash", (TAB_X_RANGE[1], 0))[0]
    y0 = P("stash", (0, TAB_BAND_Y[0]))[1]
    y1 = P("stash", (0, TAB_BAND_Y[1]))[1]
    band = img[y0:y1, x0:x1].astype(int)
    if band.size == 0:
        return []
    b, g, r = band[..., 0], band[..., 1], band[..., 2]
    tab = (r >= 55) & (r - b >= 30) & (r > g + 8)       # коричнево-оранжевый
    col = tab.mean(axis=0) >= 0.5
    runs = tab_runs(col, max(8, Zp(30)), max(2, Zp(3)))
    return [x0 + (a + b_) // 2 for a, b_ in runs]


_last_tab_count = None


def refresh_tabs(img=None):
    """Найти страницы склада сейчас (их число может расти: перки, DLC)."""
    global _last_tab_count
    img = grab() if img is None else img
    xs = detect_tabs(img)
    if CFG["stash_tabs_limit"] != "auto":
        xs = xs[:int(CFG["stash_tabs_limit"])]
    TABS[:] = xs
    if len(xs) != _last_tab_count:
        log.info("страниц склада найдено: %d", len(xs))
        _last_tab_count = len(xs)
    return TABS


def tab_xy(k, y=None):
    return TABS[k], P("stash", (0, TAB_CLICK_Y if y is None else y))[1]


def tab_signal(img, k: int) -> float:
    """Насколько 'цветная' верхушка вкладки (у выбранной она выше и ярче)."""
    x, y = tab_xy(k, TAB_SELECT_Y)
    r = max(1, Zp(2))
    band = img[y - r:y + r, x - 3:x + 4].reshape(-1, 3).astype(float)

    return float((band.max(axis=1) - band.min(axis=1)).mean())


def tab_selected(img, k: int) -> bool:
    sig = [tab_signal(img, i) for i in range(len(TABS))]

    return sig[k] >= 45 and sig[k] >= max(sig) - 1e-6


def hero_button_xy(i):
    return P("hero", (HERO_BTN_X[i], HERO_BTN_Y))


def hero_buttons_active(img):
    """Кнопка Hero открытой панели светлее: средний красный канал в круге около 120, у закрытой 77-89.
    (Сравнение с соседними кнопками не годится: значки склада и куба золотые и сами ярче остальных.)"""
    half = max(6, Zp(34))  # окно вокруг кнопки; пороги подобраны именно под него
    out = []
    for i in range(len(HERO_BTN_X)):
        x, y = hero_button_xy(i)
        reg = img[max(0, y - half):y + half, max(0, x - half):x + half]
        out.append(bool(reg.size) and float(reg[..., 2].mean()) >= 104)
    return out


# --------------------------------------------------------------------------- #
#  Подготовка интерфейса: найти игру, открыть закрытые панели
# --------------------------------------------------------------------------- #
def open_hero():
    """Открыть HERO иконкой справа в полосе арены. Стрелка вверх - панелей нет, клик их показывает.
    Стрелка вниз - часть панелей открыта: клик может скрыть все панели, тогда стрелка станет «вверх» и
    нужен второй клик."""
    img = grab()
    sc, loc, size, state = match_opener(img)
    if sc < THR:
        raise UIError("панель HERO закрыта, а иконка её открытия не найдена")
    if not may_click("opener"):
        raise UIError("панель HERO не видна; иконку открытия недавно уже нажимал - не повторяю")
    log.info("открываю панель HERO (стрелка на иконке: %s)", "вниз" if state == "down" else "вверх")
    click(loc[0] + size[0] // 2, loc[1] + size[1] // 2)
    for _ in range(4):
        nap(0.8)
        if find_hero():
            return
    img = grab()
    sc2, loc2, size2, state2 = match_opener(img)
    if state == "down" and sc2 >= THR and state2 == "up":
        log.info("после клика панели скрылись (стрелка вверх) - нажимаю иконку ещё раз")
        click(loc2[0] + size2[0] // 2, loc2[1] + size2[1] // 2)
        for _ in range(4):
            nap(0.8)
            if find_hero():
                return
    shot("hero_not_opened")
    raise UIError("панель HERO не открылась")


def open_panel(group):
    """Открыть STASH или CUBE круглой кнопкой в HERO (кнопка - переключатель, поэтому осторожно)."""
    img = grab()
    if not find_hero(img):
        open_hero()
        img = grab()
    i = BTN_IDX[group]
    if hero_buttons_active(img)[i]:
        if park_cursor():  # кнопка могла загореться от наведения мыши, а панель - быть закрыта подсказкой предмета
            nap(0.8)
            img = grab()
            if ANCH[group] is not None:
                log.info("панель %s оказалась закрыта подсказкой - после ухода курсора видна", group.upper())
                return
            find_hero(img)
        if hero_buttons_active(img)[i]:
            shot(f"{group}_button_active")
            raise UIError(f"панель {group.upper()} не видна, но её кнопка подсвечена: "
                      f"панель открыта, но перекрыта? Не нажимаю, чтобы не закрыть")
    for attempt in range(2):
        if attempt == 0 and not may_click("btn_" + group):
            raise UIError(f"панель {group.upper()} не видна; кнопку недавно уже нажимал - не повторяю")
        log.info("открываю панель %s (попытка %d)", group.upper(), attempt + 1)
        click(*hero_button_xy(i))
        for _ in range(4):
            nap(0.8)
            grab()
            if ANCH[group] is not None:
                return
        img = grab()
        find_hero(img)
        if hero_buttons_active(img)[i]:  # кнопка загорелась - панель открывается, ждём
            nap(1.5)
            grab()
            if ANCH[group] is not None:
                return
            break
    shot(f"{group}_not_opened")
    raise UIError(f"панель {group.upper()} не открылась")


def panels_ok():
    return all(ANCH[g] is not None for g in ("stash", "cube"))


def search_panels(seconds):
    """Ищем STASH и CUBE, ничего не нажимая: раз в секунду, до `seconds` секунд подряд.
    Пропажа панелей на мгновение (подсказка, анимация, всплывающее окно) не должна приводить к кликам."""
    for i in range(max(1, int(seconds)) + 1):
        try:
            img = grab()
            if panels_ok():
                if i:
                    log.info("панели нашлись через %d с поиска", i)
                return True
            if i == 0:
                log.info("панели не видны, ищу до %d с, ничего не нажимая (совпадение шаблонов: %s, порог %.2f)",
                         seconds, anchor_scores(img), THR)
                if park_cursor():
                    log.info("увёл курсор в сторону: подсказка предмета могла закрыть заголовок панели")
        except UIError as e:
            if i == 0:
                log.info("игру не вижу, ищу до %d с: %s", seconds, e)
        if i < int(seconds):
            nap(1.0)
    return False


def open_missing():
    """Крайняя мера, когда поиск ничего не дал: открыть недостающие панели."""
    if ST["mon"] is None:
        locate_game(allow_open=True)  # игры нет на экране совсем - только иконка открытия Hero
        grab()
    for g in ("stash", "cube"):
        if ANCH[g] is None:
            open_panel(g)
    grab()


def ensure_ui():
    """Найти игру и убедиться, что STASH и CUBE открыты. Сначала только ищем, потом открываем."""
    if not search_panels(CFG["search_seconds"]):
        # игру могли передвинуть, сменить масштаб или монитор - ищем заново везде, тоже без кликов
        ST["mon"] = None
        try:
            locate_game(allow_open=False)
            grab()
        except UIError:
            pass
        if not panels_ok():
            shot("panels_not_found")
            log.info("панели не нашлись за %s с - пробую открыть", CFG["search_seconds"])
            open_missing()
    for g in ("stash", "cube"):
        if ANCH[g] is None:
            shot("ui_missing")
            raise UIError(f"не вижу панель {g.upper()}")
    if abs(ANCH["stash"][1] - ANCH["cube"][1]) > Zp(8):
        shot("panels_misaligned")
        raise UIError("панели STASH и CUBE на разной высоте - что-то не так с интерфейсом")
    dismiss_result()


# --------------------------------------------------------------------------- #
#  Действия
# --------------------------------------------------------------------------- #
def select_tab(k):
    for attempt in range(3):
        click(*tab_xy(k))
        nap(0.8)
        if DRY:
            return
        img = grab()
        if tab_selected(img, k):
            return
        log.warning("вкладка %d: не вижу выбор (попытка %d), сигналы вкладок: %s",
                    k + 1, attempt + 1, [round(tab_signal(img, i), 1) for i in range(len(TABS))])
    shot("tab_not_selected")
    raise UIError(f"вкладка {k + 1} не выбралась")


def stash_full_confirmed():
    """Вкладка заполнена, только если 49-я ячейка занята дважды подряд:
    пока склад сортируется, она может быть занята на миг."""
    if not stash_full():
        return False
    nap(0.8)
    return stash_full()


def store_all(quick=False):
    """Инвентарь -> склад. Всегда начинаем с вкладки 1: есть место - остаёмся на ней, закончилось -
    вкладка 2, потом 3 и т.д. True, если место на складе осталось (результат ещё и в _stash_room).
    quick=True (только проверка в начале прохода): вкладку, у которой занята последняя ячейка,
    считаем полной, не нажимая «Сохранить всё» и сортировку - склад отсортирован прошлым проходом."""
    global _stash_room
    tabs = list(range(len(refresh_tabs())))
    if not tabs:
        shot("no_tabs")
        raise UIError("не вижу ни одной страницы склада (полоса вкладок над сеткой)")
    for k in tabs:
        select_tab(k)
        if quick and stash_full_confirmed():
            log.info("склад: вкладка %d заполнена", k + 1)
            continue
        click(*P("stash", SAVE_ALL))
        nap(1.0)
        click(*P("stash", SORT_STASH))
        nap(1.0)
        if not stash_full_confirmed():
            log.info("склад: вкладка %d - есть место", k + 1)
            _stash_room = True
            return True
        log.info("склад: вкладка %d заполнена", k + 1)
    log.info("склад: все вкладки заполнены")
    _stash_room = False
    return False


def open_chests():
    """-> (открыто, осталось). Считаем сундуки по индикаторам, клик ЛКМ по одному.
    Ищем сразу все значки (обычный, редкий и их чумные варианты), но на экране бывают только те,
    что относятся к текущему этапу."""
    opened = remaining = 0
    for name in CHESTS:
        label = CHESTS[name]["label"]
        info = find_chests(grab()).get(name)
        if info is None:
            log.info("сундуки %s: значка нет на экране", label)
            continue
        n, pos = info[0], info[1]
        stuck, guard = 0, 0
        while n > 0 and stuck < 2 and guard < 30:
            guard += 1
            click(*pos)
            nap(0.5)
            info = find_chests(grab()).get(name)
            m = info[0] if info else 0
            pos = info[1] if info else pos
            if m < n:
                opened += n - m
                stuck = 0
            else:
                stuck += 1  # не открывается (инвентарь полон)
            n = m
            if DRY:
                break
        remaining += n
        log.info("сундуки %s: осталось %d", label, n)
    return opened, remaining


def clear_craft():
    """Очистка сетки. Кнопка видна только при непустой сетке - без неё не кликаем."""
    for _ in range(3):
        if not have(grab(), "clear_btn.png", 0.8):
            return
        click(*P("cube", CLEAR))
        nap(0.8)
        if DRY:
            return
    shot("clear_failed")
    raise UIError("сетка крафта не очищается")


def _mode_row_color(img, i):
    """Фон i-го пункта списка режимов (слева от иконки), BGR."""
    x, y = P("cube", (MODE_PATCH_X, MODE_ROWS_Y[i]))
    hy, hx = max(3, Zp(10)), max(2, Zp(3))
    p = img[y - hy:y + hy, x - hx:x + hx + 1].reshape(-1, 3)
    return tuple(int(v) for v in np.median(p, axis=0)) if p.size else (255, 255, 255)


def mode_list_open(img):
    """Список открыт, если фон пунктов тёмно-красный/оранжевый (закрытым там обычная панель)."""
    n = 0
    for i in range(len(MODE_ROWS_Y)):
        b, g, r = _mode_row_color(img, i)
        if b <= 14 and r >= 50 and r > g + 25:
            n += 1
    return n >= 4


def read_list_mode(img):
    """Текущий режим = пункт с яркой оранжевой подсветкой (там же зелёная галочка), иначе None."""
    sel = [i for i in range(len(MODE_ROWS_Y))
           if _mode_row_color(img, i)[2] >= 100 and _mode_row_color(img, i)[0] <= 14]
    return MODE_NAMES[sel[0]] if len(sel) == 1 else None


def _icon_size():
    return max(8, Zp(ICON_SIZE[0])), max(8, Zp(ICON_SIZE[1]))


def _icon_templates():
    """{режим: иконка} для текущего масштаба: поставляемые в tpl и запомненные во время работы."""
    out = {}
    for m in MODE_NAMES:
        p = os.path.join(HERE, "tpl", f"mode_{m}.png")
        if os.path.exists(p):
            out[m] = tpl(f"mode_{m}.png")
        elif (m, ST["scale"]) in _learned_icons:
            out[m] = _learned_icons[(m, ST["scale"])]
    return out


def button_mode(img):
    """Режим автозаполнения по иконке на кнопке; None, если иконка неизвестна или неоднозначна."""
    x, y = P("cube", ICON_REF)
    w, h = _icon_size()
    pad = max(3, Zp(6))
    reg = img[max(0, y - pad):y + h + pad, max(0, x - pad):x + w + pad]
    scores = {}
    for m, t in _icon_templates().items():
        if reg.shape[0] >= t.shape[0] and reg.shape[1] >= t.shape[1]:
            r = np.nan_to_num(cv2.matchTemplate(reg, t, cv2.TM_CCOEFF_NORMED))
            scores[m] = float(r.max())
    if not scores:
        return None
    ranked = sorted(scores.items(), key=lambda kv: -kv[1])
    if ranked[0][1] < ICON_THR:
        return None
    if len(ranked) > 1 and ranked[0][1] - ranked[1][1] < ICON_MARGIN:
        return None
    return ranked[0][0]


def learn_button_icon(mode, img):
    """Запоминаем иконку режима на кнопке (для режимов, чьи иконки не шли с программой)."""
    if mode in _icon_templates():
        return
    x, y = P("cube", ICON_REF)
    w, h = _icon_size()
    crop = img[y:y + h, x:x + w].copy()
    if crop.shape[0] == h and crop.shape[1] == w:
        _learned_icons[(mode, ST["scale"])] = crop
        log.info("запомнил иконку режима «%s» на кнопке автозаполнения", MODE_RU[mode])

def _btn_is_gray(img, pt, hx=None, hy=None) -> bool:
    """Кнопка серая/неактивная: низкая насыщенность (r≈g≈b)."""
    x, y = P("cube", pt)
    hx = hx or Zp(34)
    hy = hy or Zp(14)
    reg = img[max(0, y - hy):y + hy, max(0, x - hx):x + hx].astype(int)
    if reg.size == 0:
        return False
    b, g, r = reg[..., 0], reg[..., 1], reg[..., 2]
    mx = np.maximum(np.maximum(r, g), b)
    mn = np.minimum(np.minimum(r, g), b)
    return float((mx - mn).mean()) < 18


def module_list_open(img) -> bool:
    """Доля красного в прямоугольнике меню (открытый список тёмно-красный, закрытая панель — серая)."""
    x0, y0 = P("cube", CUBE_MODULE_MENU_BOX[:2])
    x1, y1 = P("cube", CUBE_MODULE_MENU_BOX[2:])
    reg = img[max(0, y0):max(0, y1), max(0, x0):max(0, x1)].astype(int)
    if reg.size == 0:
        return False

    b, g, r = reg[..., 0], reg[..., 1], reg[..., 2]
    red = (r > g + 10) & (r > b + 10) & (r > 30) & (r < 170)

    return float(red.mean()) >= 0.45


def read_list_module(img):
    if not module_list_open(img):
        return None

    for key in CUBE_MODULES_WORKING:
        row_y_ref = _module_info(key)["click"][1]
        if _module_row_selected(img, row_y_ref):
            return key

    return None


def _module_row_selected(img, row_y_ref: int) -> bool:
    """Есть ли зелёная галочка в строке на высоте row_y_ref (эталонная координата)."""
    x0 = P("cube", (CUBE_MODULE_CHECK_STRIP[0], 0))[0]
    x1 = P("cube", (CUBE_MODULE_CHECK_STRIP[1], 0))[0]
    y = P("cube", (0, row_y_ref))[1]
    hy = Zp(CUBE_MODULE_ROW_PITCH) // 2

    x0c, x1c = max(0, x0), x1
    y0c, y1c = max(0, y - hy), y + hy
    raw = img[y0c:y1c, x0c:x1c]
    if raw.size == 0:
        return False

    reg = raw.astype(int)
    b, g, r = reg[..., 0], reg[..., 1], reg[..., 2]
    green = (g >= 150) & (g - r >= 60) & (g - b >= 40)
    cnt = int(green.sum())

    return cnt >= THR


def open_module_list():
    for _ in range(3):
        img = grab()
        if module_list_open(img):
            return img
        click(*P("cube", CUBE_MODULE_BTN))
        nap(0.7)
    img = grab()
    if module_list_open(img):
        return img
    shot("module_list_not_open")
    raise UIError("не удалось открыть список модулей")


def close_module_list():
    for _ in range(2):
        if not module_list_open(grab()):
            return
        click(*P("cube", CUBE_MODULE_BTN))
        nap(0.7)
    if module_list_open(grab()):
        shot("module_list_not_closed")
        raise UIError("список модулей не закрывается")


def select_cube_module(mode):
    """Переключить модуль куба (synthesis / corrosion) через открытый список."""
    global ACTIVE_CUBE_MODULE
    if mode not in CUBE_MODULES_WORKING:
        raise UIError(f"неизвестный модуль {mode!r}")

    if not module_list_open(grab()):
        open_module_list()

    cur = read_list_module(grab())
    if cur == mode:
        close_module_list()
        ACTIVE_CUBE_MODULE = mode
        log.info("модуль: %s (уже выбран)", _module_ru(mode))
        return

    log.info("модуль сейчас: %s, нужен: %s", _module_ru(cur), _module_ru(mode))
    click_pt = _module_info(mode)["click"]
    for attempt in range(2):
        if not module_list_open(grab()):
            open_module_list()
        cx, cy = P("cube", click_pt)
        click(cx, cy)
        nap(0.8)
        if not module_list_open(grab()):   # выбор закрывает список
            open_module_list()
        got = read_list_module(grab())
        if got == mode:
            close_module_list()
            ACTIVE_CUBE_MODULE = mode
            log.info("модуль переключён: %s", _module_ru(mode))
            return
        log.warning("модуль не переключился, попытка %d", attempt + 1)

    close_module_list()
    shot("module_switch_failed")

    raise UIError(f"не удалось переключить модуль на «{_module_ru(mode)}»")


def _module_info(key: str) -> dict:
    """Запись модуля по ключу (или UIError, если ключа нет)."""
    for m in CUBE_MODULES:
        if m["key"] == key:
            return m
    raise UIError(f"неизвестный модуль {key!r}")


def _module_ru(key: str | None) -> str:
    """Русское имя модуля для логов."""
    if key is None:
        return "не из наших"
    for m in CUBE_MODULES:
        if m["key"] == key:
            return m["ru"]
    return key


def find_dialog(img):
    """Окно ошибки игры (заголовок WARNING) -> координаты кнопки «Подтвердить» или None."""
    sc, loc = match(img, "dlg_warning.png")
    if sc < THR:
        return None
    k = K()
    scb, lb = match(img, "dlg_confirm.png")
    if scb >= THR:
        t = tpl("dlg_confirm.png")
        return lb[0] + t.shape[1] // 2, lb[1] + t.shape[0] // 2
    t = tpl("dlg_warning.png")  # кнопки по шаблону нет - берём по смещению от заголовка
    return loc[0] + t.shape[1] // 2 + int(round(1 * k)), loc[1] + t.shape[0] // 2 + int(round(260 * k))


def game_alive():
    """Игра ещё на экране (панели или иконка открытия Hero)?"""
    try:
        locate_game(allow_open=False)
        return True
    except UIError:
        return False


def handle_error_dialog():
    """Окно ошибки игры: сохраняем скриншот (на нём виден текст ошибки), жмём «Подтвердить».
    Если игра после этого закрылась - GameClosed (бот остановится), иначе возвращаемся и
    следующий проход начнётся с восстановления куба."""
    global _dialog_guard, _mon, _after_error
    _dialog_guard = True
    try:
        shot("game_error")
        for _ in range(3):  # окон может быть несколько подряд
            _mon, img = _grab_one(ST["mon"]) if ST["mon"] is not None else (None, None)
            if img is None:
                _mon, img = _grab_all()[0]
            pos = find_dialog(img)
            if pos is None:
                break
            log.warning("Окно ошибки игры - нажимаю «Подтвердить»")
            click(*pos)
            nap(2.0)
        nap(3.0)
        if not game_alive():
            raise GameClosed()
        _after_error = True
    finally:
        _dialog_guard = False


def stash_items_checked(img):
    """Стоит ли галочка «Включить предметы из тайника» (по зелёной галочке в квадрате)."""
    x, y = P("cube", CHECKBOX_REF)
    r = Zp(24)
    reg = img[max(0, y - r):y + r, max(0, x - r):x + r].astype(int)
    if reg.size == 0:
        return False
    b, g, rr = reg[..., 0], reg[..., 1], reg[..., 2]
    return int(((g > 140) & (rr < 110) & (b < 110)).sum()) >= max(5, int(15 * K() ** 2))


def stash_items_state(img):
    """Кнопка «включить предметы из тайника» (после обновления игры): 'on' - значок «сундук + сумка»,
    'off' - только сумка, None - не распознана. Ищем в небольшом окне рядом с ожидаемым местом."""
    x, y = P("cube", TOGGLE_ON_REF)
    pad = Zp(26)
    score = {}
    for name in ("on", "off"):
        t = tpl(f"stash_items_{name}.png")
        x0, y0 = max(0, x - pad), max(0, y - pad)
        reg = img[y0:y + t.shape[0] + pad, x0:x + t.shape[1] + pad]
        if reg.shape[0] < t.shape[0] or reg.shape[1] < t.shape[1]:
            score[name] = 0.0
            continue
        score[name] = float(np.nan_to_num(cv2.matchTemplate(reg, t, cv2.TM_CCOEFF_NORMED)).max())
    on, off = score["on"], score["off"]
    if on >= THR and on - off >= 0.1:
        return "on"
    if off >= THR and off - on >= 0.1:
        return "off"
    return None


def ensure_stash_items():
    """Предметы со склада попадают в автозаполнение, только если включена кнопка «предметы из тайника»
    (значок «сундук + сумка»). Если выключена - нажимаем один раз (повторное нажатие выключило бы снова).
    Если состояние не распознано - предупреждаем и продолжаем: крафт идёт и без этого."""
    if not CFG["ensure_stash_items"]:
        return
    img = grab()
    st = stash_items_state(img)
    if st == "on":
        return
    if st is None:
        if not stash_items_checked(img):  # старый интерфейс с галочкой тоже не опознан
            log.warning("не удалось определить состояние кнопки «предметы из тайника» - проверку пропускаю")
        return
    log.warning("кнопка «предметы из тайника» выключена - включаю")
    click(*P("cube", TOGGLE_CLICK))
    nap(0.8)
    if stash_items_state(grab()) == "on":
        log.info("кнопка «предметы из тайника» включена")
        return
    shot("stash_items_button")
    raise UIError("не удалось включить кнопку «предметы из тайника»")


def _mask_tpl(name, mask_name, s=None):
    """Маска формы значка (белое = учитывать) под текущий масштаб, 3 канала."""
    s = s or ST["scale"] or REF_SCALE
    key = (name + "#mask", s)
    if key not in _tpl_cache:
        t = tpl(name, s)
        m = cv2.imread(os.path.join(HERE, "tpl", mask_name), 0)
        if m is None:
            raise UIError(f"нет шаблона tpl/{mask_name}")
        if m.shape[:2] != t.shape[:2]:
            m = cv2.resize(m, (t.shape[1], t.shape[0]), interpolation=cv2.INTER_NEAREST)
        _tpl_cache[key] = cv2.merge([m, m, m])
    return _tpl_cache[key]


def find_field_star(img):
    """Золотая молния («звезда») на поле боя со счётчиком «N/4» над ней. Фон за значком меняется, поэтому
    сравниваем только по форме значка (маска), а найденное место проверяем по постоянной части счётчика «/4».
    -> ((x, y) центра, совпадение звезды, совпадение счётчика) или None."""
    t = tpl("field_star.png")
    if img.shape[0] < t.shape[0] or img.shape[1] < t.shape[1]:
        return None
    m = cv2.matchTemplate(img, t, cv2.TM_SQDIFF_NORMED, mask=_mask_tpl("field_star.png", "field_star_mask.png"))
    m = np.nan_to_num(m, nan=1.0, posinf=1.0, neginf=1.0)
    mn, _, loc, _ = cv2.minMaxLoc(m)
    score = 1.0 - float(mn)
    if score < 0.88:
        return None
    k = K()
    c = tpl("field_cnt.png")
    ex, ey = loc[0] + int(round(FIELD_CNT_OFF[0] * k)), loc[1] + int(round(FIELD_CNT_OFF[1] * k))
    pad = max(4, Zp(8))
    reg = img[max(0, ey - pad):ey + c.shape[0] + pad, max(0, ex - pad):ex + c.shape[1] + pad]
    pill = 0.0
    if reg.shape[0] >= c.shape[0] and reg.shape[1] >= c.shape[1]:
        pill = float(np.nan_to_num(cv2.matchTemplate(reg, c, cv2.TM_CCOEFF_NORMED)).max())
    if pill < 0.8:
        return None
    return ((loc[0] + int(round(FIELD_STAR_CENTER[0] * k)), loc[1] + int(round(FIELD_STAR_CENTER[1] * k))),
            score, pill)


def field_watch(force=False):
    """Периодически ищем молнию на поле боя и нажимаем (переход на этап с очень хорошими наградами).
    Висит, пока её не нажмёшь, но копится не больше 4. Вызывается и во время ожидания между прогонами.
    Не работает, пока вы за компьютером (если включено ожидание бездействия). -> True, если нажали."""
    global _mon, _last_pos
    if not CFG["field_icon_click"] or ST["mon"] is None or DRY:
        return False
    now = _now()
    if not force and now - _field["check"] < CFG["field_check_seconds"]:
        return False
    _field["check"] = now
    if now - _field["click"] < CFG["field_cooldown_min"] * 60:
        return False
    try:
        mon, img = _grab_one(ST["mon"])
    except IndexError:
        return False
    if find_dialog(img) is not None:  # окно ошибки обработает основной цикл
        return False
    found = find_field_star(img)
    if found is None:
        return False
    need = CFG["idle_before_run_min"] * 60
    if need > 0 and IS_WIN and idle_seconds() < need:
        return False  # пользователь работает: курсор не трогаем, молния никуда не денется
    _mon, _last_pos = mon, None
    log.info("на поле боя молния (совпадение %.2f / счётчик %.2f) - нажимаю", found[1], found[2])
    click(*found[0])
    _field["click"] = _now()
    return True


def _cube_region(img, rect):
    x0, y0 = P("cube", (rect[0], rect[1]))
    x1, y1 = P("cube", (rect[2], rect[3]))
    return img[max(0, y0):y1, max(0, x0):x1].astype(int)


def batch_toggle_on(img):
    """Переключатель «Одиночный / Непрерывный»: зелёный = пакетный режим включён."""
    reg = _cube_region(img, BATCH_TOGGLE_RECT)
    if reg.size == 0:
        return False
    b, g, r = reg[..., 0], reg[..., 1], reg[..., 2]
    return int(((g >= 80) & (g - r >= 50) & (b < 90)).sum()) >= max(150, int(600 * K() ** 2))


def batch_toggle_present(img):
    """Переключатель «Одиночный / Непрерывный» есть на экране (он открывается в древе прокачки):
    зелёный «Непрерывный» или тёмный «Одиночный» по шаблону."""
    if batch_toggle_on(img):
        return True
    x, y = P("cube", (BATCH_TOGGLE_RECT[0], BATCH_TOGGLE_RECT[1]))
    t = tpl("batch_off.png")
    pad = Zp(10)
    reg = img[max(0, y - pad):y + t.shape[0] + pad, max(0, x - pad):x + t.shape[1] + pad]
    if reg.shape[0] < t.shape[0] or reg.shape[1] < t.shape[1]:
        return False
    return float(np.nan_to_num(cv2.matchTemplate(reg, t, cv2.TM_CCOEFF_NORMED)).max()) >= THR


_batch_warned = False


def batch_synth_blue(img):
    """Кнопка синтеза горит синим (в пакетном режиме она активна без заполненной сетки)."""
    reg = _cube_region(img, BATCH_SYNTH_RECT)
    if reg.size == 0:
        return False
    b, g, r = reg[..., 0], reg[..., 1], reg[..., 2]
    return int(((b > r + 50) & (b > 100)).sum()) >= max(150, int(500 * K() ** 2))


def batch_no_materials(img):
    """Оранжевое сообщение «Нет материалов для пакетной обработки» над сеткой (видно пару секунд)."""
    reg = _cube_region(img, BATCH_EMPTY_RECT)
    if reg.size == 0:
        return False
    b, g, r = reg[..., 0], reg[..., 1], reg[..., 2]
    return int(((r > 200) & (g > 100) & (g < 200) & (b < 80)).sum()) >= max(150, int(500 * K() ** 2))


def find_result(img):
    """Окно RESULT пакетного синтеза -> (точка «Подтвердить», точка «Ещё раз») или None."""
    sc, loc = match(img, "res_header.png")
    if sc < THR:
        return None
    t = tpl("res_header.png")
    k = K()
    cx, cy = loc[0] + t.shape[1] // 2, loc[1] + t.shape[0] // 2
    confirm = (cx + int(round(RESULT_CONFIRM_OFF[0] * k)), cy + int(round(RESULT_CONFIRM_OFF[1] * k)))
    again = (cx + int(round(RESULT_AGAIN_OFF[0] * k)), cy + int(round(RESULT_AGAIN_OFF[1] * k)))
    return confirm, again


def again_lit(img, pos):
    """Кнопка «Ещё раз» горит синим (серая = нечего повторять)."""
    x, y = pos
    hx, hy = Zp(50), Zp(14)
    reg = img[max(0, y - hy):y + hy, max(0, x - hx):x + hx].astype(int)
    if reg.size == 0:
        return False
    b, g, r = reg[..., 0], reg[..., 1], reg[..., 2]
    return int(((b > r + 50) & (b > 100)).sum()) >= max(80, int(300 * K() ** 2))


def dismiss_result():
    """Окно результата пакетного синтеза осталось на экране (прошлый проход прервался) - закрываем."""
    r = find_result(grab())
    if r is None:
        return False
    log.info("на экране окно результата пакетного синтеза - закрываю («Подтвердить»)")
    click(*r[0])
    nap(1.0)
    return True


def finish_result():
    """Окно RESULT: пока «Ещё раз» горит синим - повторяем серию (если включено), затем «Подтвердить»."""
    repeats = 0
    while True:
        img = grab()
        r = find_result(img)
        if r is None:
            return repeats
        confirm, again = r
        if CFG["batch_repeat"] and repeats < CFG["batch_repeat_max"] and again_lit(img, again):
            repeats += 1
            log.info("пакетный синтез: «Ещё раз» горит синим - повторяю серию (%d)", repeats)
            click(*again)
            nap(2.0)
            end = _now() + CFG["batch_timeout"]
            while find_result(grab()) is None:  # серия идёт, окно вернётся с новым результатом
                if _now() > end:
                    shot("batch_repeat_timeout")
                    raise UIError("после «Ещё раз» окно результата не вернулось")
                nap(0.5)
            continue
        log.info("пакетный синтез завершён (повторов: %d) - нажимаю «Подтвердить»", repeats)
        click(*confirm)
        nap(1.0)
        if find_result(grab()) is not None:  # не закрылось - ещё одна попытка
            click(*confirm)
            nap(1.5)
            if find_result(grab()) is not None:
                shot("result_not_closed")
                raise UIError("окно результата пакетного синтеза не закрывается")
        return repeats


def try_batch():
    """Пакетный синтез: автозаполнение не нужно, жмём синюю кнопку и ждём либо окно RESULT,
    либо сообщение «Нет материалов для пакетной обработки». -> 'ok' | 'no_items' | 'dry'."""
    clear_craft()
    click(*P("cube", SYNTH))
    if DRY:
        return "dry"
    end = _now() + CFG["batch_timeout"]
    nap(0.6)
    while True:
        img = grab()
        if find_result(img) is not None:
            finish_result()
            return "ok"
        if batch_no_materials(img):
            log.info("пакетный синтез: игра пишет «Нет материалов для пакетной обработки»")
            return "no_items"
        if _now() > end:
            shot("batch_timeout")
            raise UIError(f"пакетный синтез не завершился за {CFG['batch_timeout']} с")
        nap(0.4)


def decide_batch():
    """Нужен ли пакетный синтез. "auto" - как включено в игре; "on"/"off" - определяем текущий режим
    по переключателю и при необходимости переключаем. Если переключателя в игре нет (не открыт в древе
    прокачки), работаем обычным синтезом."""
    global _batch_warned
    img = grab()
    on = batch_toggle_on(img)
    mode = CFG["batch_mode"]
    if mode == "auto":
        return on
    if not on and not batch_toggle_present(img):
        if not _batch_warned:
            log.warning("переключатель «Одиночный / Непрерывный» на кубе не найден (возможно, не открыт в древе "
                        "прокачки) - работаю обычным синтезом")
            _batch_warned = True
        return False
    want = mode == "on"
    if on != want:
        log.info("переключаю режим синтеза: «%s» -> «%s»", "Непрерывный" if on else "Одиночный",
                 "Непрерывный" if want else "Одиночный")
        click(*P("cube", BATCH_TOGGLE_CLICK))
        nap(1.0)
        if batch_toggle_on(grab()) != want:
            shot("batch_toggle")
            raise UIError("не удалось переключить режим «Одиночный / Непрерывный»")
    return want


def batch_session(mode):
    log.info("[%s] пакетный синтез (в игре включён режим «Непрерывный»): потолок класса и число крафтов "
             "бот не задаёт - предметы подбирает игра", MODE_RU[mode])
    why = try_batch()
    made = 1 if why == "ok" else 0
    if made:
        store_all()
    return made, why


def recover_after_error():
    """После окна ошибки (игра осталась открытой): очистить сетку, обновить режим автозаполнения
    (переключиться на другой режим и вернуться), проверить галочку."""
    log.info("восстановление после ошибки игры: очищаю сетку и обновляю режим автозаполнения")
    clear_craft()
    first = next((m for m in MODE_NAMES if CFG["modes"][m]["enabled"]), "gear")
    alt = "materials" if first != "materials" else "gear"
    select_mode(alt)
    select_mode(first)
    ensure_stash_items()


def open_mode_list():
    """Открыть список режимов (кнопка со стрелкой - переключатель, поэтому сначала смотрим, открыт ли он)."""
    for _ in range(3):
        img = grab()
        if mode_list_open(img):
            return img
        click(*P("cube", MODE_ARROW))
        nap(0.7)
    img = grab()
    if mode_list_open(img):
        return img
    shot("mode_list_not_open")
    raise UIError("не удалось открыть список режимов автозаполнения")


def close_mode_list():
    for _ in range(2):
        if not mode_list_open(grab()):
            return
        click(*P("cube", MODE_ARROW))
        nap(0.7)
    if mode_list_open(grab()):
        shot("mode_list_not_closed")
        raise UIError("список режимов автозаполнения не закрывается")


def verify_mode(mode):
    """Убедиться, что включён режим mode. Если иконка режима известна - по ней (список не открываем),
    иначе по подсветке в списке (и запоминаем иконку на будущее). -> True/False."""
    if mode in _icon_templates():
        for _ in range(4):
            if button_mode(grab()) == mode:
                return True
            nap(0.5)
        return False
    got = read_list_mode(open_mode_list())
    if got != mode:
        return False
    close_mode_list()
    learn_button_icon(mode, grab())
    return True


def select_mode(mode) -> None:
    """Переключить автозаполнение на режим mode и ПОДТВЕРДИТЬ выбор: крафт не в том режиме потратил бы
    лишние предметы. Если по иконке на кнопке режим уже нужный - ничего не нажимаем. Выбор другого пункта
    закрывает список сам; повторный клик по текущему пункту список НЕ закрывает (закрываем стрелкой)."""
    global ACTIVE_MODE, _cur_mode
    i = MODE_NAMES.index(mode)
    row = (MODE_ROW_X, MODE_ROWS_Y[i])
    img = grab()
    if not mode_list_open(img) and button_mode(img) == mode:
        log.info("режим автозаполнения: %s (по иконке)", MODE_RU[mode])
        ACTIVE_MODE = _cur_mode = mode
        return

    cur = read_list_mode(open_mode_list())
    log.info("режим автозаполнения сейчас: %s, нужен: %s", MODE_RU.get(cur, "не определён"), MODE_RU[mode])
    if cur == mode:
        close_mode_list()
        learn_button_icon(mode, grab())
    else:
        for attempt in range(2):
            if attempt:
                open_mode_list()
            click(*P("cube", row))
            park_cursor() # Уводим курсор, чтобы подсказка не перекрывала панель.
            nap(0.8)
            close_mode_list()
            if verify_mode(mode):
                break
            log.warning("режим не переключился, попытка %d", attempt + 1)
        else:
            close_mode_list()
            shot("mode_switch_failed")
            _cur_mode = None
            raise UIError(f"не удалось переключить автозаполнение на «{MODE_RU[mode]}»")

    ACTIVE_MODE = _cur_mode = mode


def try_synth():
    """-> 'ok' | 'no_items' | 'too_good' | 'warning' (красное предупреждение куба) | 'dry'."""
    clear_craft()  # хвосты от прошлого раза или прерванного прохода (нажмёт, только если кнопка видна)
    click(*P("cube", AUTOFILL))
    nap(1.0)
    state, color = craft_slot9()
    if state == "empty":
        clear_craft()
        return "no_items"
    if state == "too_good":
        log.info("9-я ячейка: цвет %s (%s) - не ниже потолка «%s» или неизвестный класс, не синтезирую",
                 color, grade_of(color) or "неизвестный класс", GRADE_RU[CFG["modes"][ACTIVE_MODE]["synth_up_to"]])
        clear_craft()
        return "too_good"
    if craft_warning():
        global _warn_shot_done
        log.info("в кубе предупреждение (красный текст под сеткой, например «предмет выше уровня выбранного "
                 "рецепта») - синтез отменён")
        if not _warn_shot_done:
            shot("craft_warning")  # на скриншоте виден текст предупреждения
            _warn_shot_done = True
        clear_craft()
        return "warning"
    log.info("синтез: 9-я ячейка %s (%s)", grade_of(color), color)
    click(*P("cube", SYNTH))
    if DRY:
        return "dry"
    nap(CFG["server_delay"])
    for _ in range(6):
        if craft_slot9()[0] == "empty":
            if have(grab(), "clear_btn.png", 0.8):
                log.info("после синтеза в сетке что-то осталось - очищаю")
            clear_craft()  # нажмёт, только если кнопка очистки есть на экране
            return "ok"
        nap(1.5)
    shot("synth_stuck")
    clear_craft()
    raise UIError("синтез не завершился")


def synth_session(mode="gear"):
    """Серия крафтов ПОДРЯД в режиме mode (число - из настроек режима, "all" = пока есть материалы),
    без проверки и сортировки склада между крафтами. Останавливаемся, только когда: набрано число
    крафтов, автозаполнение положило слишком хорошие предметы (выше потолка режима), нет материалов
    (9-я ячейка пуста) или ошибка. В конце серии результаты из инвентаря уходят на склад одним проходом.
    В очень длинных сериях раз в STORE_EVERY крафтов инвентарь разгружается, чтобы не переполнился."""
    global ACTIVE_MODE
    ACTIVE_MODE = mode
    ensure_stash_items()
    if decide_batch():
        return batch_session(mode)
    n = CFG["modes"][mode]["crafts"]
    limit = MAX_CRAFTS if n == "all" else int(n)
    made, why = 0, "no_items"
    while made < limit:
        log.info("[%s] крафт %d из %s", MODE_RU[mode], made + 1, "всех возможных" if n == "all" else limit)
        why = try_synth()
        if why != "ok":
            break
        made += 1
        if made % STORE_EVERY == 0 and made < limit:
            store_all()
    if made:
        store_all()  # результаты из инвентаря - на склад и пересортировка
    return made, why


def run_synth_modes():
    global _cur_mode
    enabled = [m for m in MODE_NAMES if CFG["modes"][m]["enabled"]]
    if not enabled:
        log.info("режимы автозаполнения не включены — модуль «синергия» не трогаю")
        return 0, {}

    select_cube_module("synthesis")

    _cur_mode = None
    total, whys = 0, {}
    for m in enabled:
        select_mode(m)
        made, why = synth_session(m)
        log.info("режим «%s»: крафтов %d (%s)", MODE_RU[m], made, why)
        total += made
        whys[m] = why
    if _cur_mode is not None and _cur_mode != "gear":
        try:
            select_mode("gear")
        except UIError as e:
            log.warning("не удалось вернуть режим «снаряжение»: %s", e)
    return total, whys


def run_cube_modules():
    """Сначала коррозия (если включена), потом синергия (режимы автозаполнения)."""
    total, whys = 0, {}
    c_made, c_why = run_corrosion()
    total += c_made
    if c_why != "off":
        whys["corrosion"] = c_why
    s_made, s_whys = run_synth_modes()
    total += s_made
    whys.update(s_whys)
    return total, whys


def _corrosion_single():
    """Single: Auto Fill (если не серая) + зелёная кнопка, в цикле; выход — кнопка серая/баннер."""
    made = 0
    for _ in range(MAX_CRAFTS):
        img = grab()
        r = find_result(img)
        if r is not None:            # окно RESULT от предыдущего крафта
            click(*r[0])             # Confirm
            nap(1.0)
            store_all()
            continue
        if not _btn_is_gray(img, AUTOFILL):
            log.info("[коррозия] жму Auto Fill")
            click(*P("cube", AUTOFILL))
            nap(0.5)
            img = grab()
            if batch_no_materials(img):
                log.info("[коррозия] нет материалов (баннер)")
                break
        if _btn_is_gray(img, SYNTH):
            log.info("[коррозия] кнопка серая - материалов нет")
            break
        log.info("[коррозия] крафт %d", made + 1)
        click(*P("cube", SYNTH))
        nap(CFG["server_delay"])
        made += 1
    if made:
        store_all()
    return made, ("ok" if made else "no_items")


def _corrosion_continuous():
    """Continuous: один запуск, ждём RESULT или баннер «нет материалов»."""
    img = grab()
    if _btn_is_gray(img, SYNTH):
        log.info("[коррозия] кнопка серая - материалов нет")
        return 0, "no_items"
    if not _btn_is_gray(img, AUTOFILL):
        log.info("[коррозия] жму Auto Fill")
        click(*P("cube", AUTOFILL))
        nap(0.5)
        img = grab()
        if batch_no_materials(img):
            log.info("[коррозия] нет материалов (баннер)")
            return 0, "no_items"
    log.info("[коррозия] жму зелёную кнопку (пакетный режим)")
    click(*P("cube", SYNTH))

    deadline = time.time() + CFG["batch_timeout"]
    while time.time() < deadline:
        if stop_flag:
            raise Stop()
        nap(0.5)
        img = grab()
        if batch_no_materials(img):
            log.info("[коррозия] нет материалов (баннер)")
            return 0, "no_items"
        r = find_result(img)
        if r is not None:
            click(*r[0])             # Confirm
            nap(1.0)
            store_all()
            return 1, "ok"
    shot("corrosion_timeout")
    raise UIError(f"коррозия не завершилась за {CFG['batch_timeout']} с")


def run_corrosion():
    if not CFG["corrosion"]:
        return 0, "off"
    select_cube_module("corrosion")
    ensure_stash_items()
    dismiss_result()

    img = grab()
    cont = batch_toggle_on(img)
    log.info("[коррозия] режим: %s", "Continuous" if cont else "Single")
    return _corrosion_continuous() if cont else _corrosion_single()


def cycle():
    """Один проход. -> 'ok' | 'wait'.
    Порядок: проверка склада -> если склад забит, СРАЗУ крафт (сундуки пока некуда класть) -> сундуки ->
    если сундуки что-то принесли и склад снова забит, ещё раз крафт."""
    global _last_pos, _after_error
    _last_pos = None  # движения мышью в паузе между проходами не считаем вмешательством
    try:
        field_watch(force=True)  # молния на поле боя могла накопиться, пока шёл другой прогон
    except (UIError, cv2.error, IndexError) as e:
        log.warning("проверка молнии на поле боя: %s", e)
    park_cursor()  # курсор мог остаться на предмете: подсказка закрыла бы заголовки панелей
    ensure_ui()
    retry = _after_error  # после окна ошибки пробуем крафт ещё раз, даже если на складе есть место
    if retry:
        recover_after_error()
        _after_error = False
    made, whys = 0, {}
    if not store_all(quick=True) or retry:
        made, whys = run_cube_modules()  # склад забит: сначала освобождаем место
    opened, remaining = open_chests()
    if opened:
        store_all()
        if not _stash_room:  # сундуки принесли новые предметы, а склад снова забит
            made2, whys2 = run_cube_modules()
            made, whys = made + made2, {**whys, **whys2}
    reasons = ", ".join(f"{_module_ru(m)}: {w}" for m, w in whys.items())
    log.info("проход: открыто %d, крафтов %d%s, место на складе: %s", opened, made,
             f" ({reasons})" if reasons else "", "есть" if _stash_room else "нет")
    if made:
        return "ok"
    # склад забит везде, крафт невозможен, сундуки есть, но не открываются
    if not _stash_room and remaining > 0 and opened == 0:
        return "wait"
    return "ok"


# --------------------------------------------------------------------------- #
#  Режимы запуска
# --------------------------------------------------------------------------- #
def list_monitors():
    with MSS() as sct:
        for i, m in enumerate(sct.monitors):
            print(i if i else "все", m, "(все мониторы вместе)" if i == 0 else "")
    print("В config.json: monitor = номер монитора из списка (1, 2, ...) или \"auto\".")


def check():
    global _dialog_guard
    print(f"{APP_NAME} версия {VERSION}")
    _dialog_guard = True  # --check ничего не прерывает: окно ошибки просто показываем

    locate_game(allow_open=True)
    if _mon is None:
        raise UIError("монитор с игрой не определён")
    open_missing()

    img = grab()
    out = img.copy()  # рисуем на копии
    print(f"монитор: {ST['mon'] + 1} {_mon['left']},{_mon['top']} {_mon['width']}x{_mon['height']}; масштаб игры: x{ST['scale']}")

    find_hero(img)
    print("панели (левый верх заголовка):", ANCH)

    if ANCH["hero"] is not None:
        print("кнопки HERO подсвечены:", hero_buttons_active(img), "(1-я = склад, 4-я = куб)")
    print("окно ошибки игры на экране:", "ДА" if find_dialog(img) is not None else "нет")
    if ANCH["cube"] is not None:
        print("красное предупреждение под сеткой куба:", "ЕСТЬ" if craft_warning(img) else "нет")
        st = stash_items_state(img)
        print("кнопка «предметы из тайника»:", {"on": "включена", "off": "ВЫКЛЮЧЕНА"}.get(st, "не распознана"))

        print("модуль коррозии: Continuous =", batch_toggle_on(img),
              "| список модулей открыт:", module_list_open(img))
        print("пакетный режим «Непрерывный» в игре:", "ВКЛЮЧЁН" if batch_toggle_on(img) else "выключен (Одиночный)",
              "| синяя кнопка синтеза:", batch_synth_blue(img), "| настройка batch_mode:", CFG["batch_mode"])

        print("окно RESULT на экране:", "ДА" if find_result(img) is not None else "нет",
              "| сообщение «Нет материалов для пакетной обработки»:", "ДА" if batch_no_materials(img) else "нет")

    fs = find_field_star(img)
    print("молния «N/4» на поле боя:", "ЕСТЬ (совпадение %.2f)" % fs[1] if fs else "нет",
          "| нажатие включено:", CFG["field_icon_click"])
    print("режимы автозаполнения:")
    for m in MODE_NAMES:
        c = CFG["modes"][m]
        print(f"   {MODE_RU[m]:12} {'ВКЛ' if c['enabled'] else 'выкл'} | потолок: {GRADE_RU[c['synth_up_to']]:12} | "
              f"в синтез идут: {[GRADE_RU[g] for g in grades_for_synth(m)]} | крафтов за прогон: {c['crafts']}")
    print("интервал, мин:", CFG["cycle_minutes"], "| ожидание бездействия, мин:", CFG["idle_before_run_min"])
    if ANCH["cube"] is not None:
        print("список режимов автозаполнения сейчас открыт:", mode_list_open(img))
        bm = button_mode(img)
        print("режим автозаполнения по иконке на кнопке:", MODE_RU.get(bm, "не определён (иконка этого режима ещё не известна)"))
    pts = []
    if ANCH["stash"] is not None:
        refresh_tabs(img)
        print("страниц склада найдено:", len(TABS), "| x центров:", list(TABS))
        if TABS:
            print("выбрана страница:", [k + 1 for k in range(len(TABS)) if tab_selected(img, k)],
                  "| сигналы:", [round(tab_signal(img, k), 1) for k in range(len(TABS))])
        print("склад забит (49-я ячейка):", stash_full(img))
        for r in range(ROWS):
            row = []
            for c in range(COLS):
                occ, col = read_cell(img, *stash_cell_xy(c, r))
                row.append(f"{(grade_of(col) or 'иное') if occ else '-':>12}")
            print(" ".join(row))
        pts += [P("stash", p) for p in [SAVE_ALL, SORT_STASH]] + [tab_xy(k) for k in range(len(TABS))]
        x, y = stash_cell_xy(COLS - 1, ROWS - 1)
        cv2.rectangle(out, (x, y), (x + Zp(CELL), y + Zp(CELL)), (0, 255, 255), 2)
    if ANCH["cube"] is not None:
        print("9-я ячейка куба:", craft_slot9(img))
        print("кнопка очистки сетки видна:", have(img, "clear_btn.png", 0.8))
        pts += [P("cube", p) for p in [AUTOFILL, SYNTH, CLEAR]]
        x, y = P("cube", CRAFT_SLOT9)
        cv2.rectangle(out, (x, y), (x + Zp(CELL), y + Zp(CELL)), (0, 255, 255), 2)
    if ANCH["hero"] is not None:
        pts += [hero_button_xy(i) for i in range(len(HERO_BTN_X))]
    found = find_chests(img)
    for name in CHESTS:
        if name in found:
            n, pos, sc = found[name]
            print(f"сундуки {CHESTS[name]['label']}: {n} шт. (совпадение значка {sc:.2f}, порог {CHESTS[name].get('thr', THR):.2f})")
            pts.append(pos)
        else:
            best = match(img, CHESTS[name]["tpl"])[0]
            print(f"сундуки {CHESTS[name]['label']}: значок не найден (лучшее совпадение {best:.2f}, порог {CHESTS[name].get('thr', THR):.2f})")
    for x, y in pts:
        cv2.circle(out, (x, y), 4, (0, 0, 255), -1)
    cv2.imwrite(os.path.join(HERE, "check.png"), out)
    print("разметка сохранена в check.png")


def calib():
    print("Наведите мышь и жмите F7 (координаты относительно монитора с игрой). F9 - выход.")
    locate_game(allow_open=False)
    if _mon is None:
        return

    while not keyboard.is_pressed("F9"):
        if keyboard.is_pressed("F7"):
            img = grab()
            x, y = cursor_pos()
            x, y = x - _mon["left"], y - _mon["top"]
            print((x, y), "BGR", tuple(int(v) for v in img[y, x]))
            time.sleep(0.4)
        time.sleep(0.02)


def main():
    global DRY, paused, stop_flag
    ap = argparse.ArgumentParser()
    ap.add_argument("--version", action="version", version=f"{APP_NAME} {VERSION}")
    for f in ("--monitors", "--check", "--calib", "--dry", "--once", "--now", "--setup"):
        ap.add_argument(f, action="store_true")
    args = ap.parse_args()
    DRY = args.dry
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s",
                        handlers=[logging.StreamHandler(),
                                  logging.FileHandler(os.path.join(HERE, "tbh.log"), encoding="utf-8")])
    log.info("%s, версия %s", APP_NAME, VERSION)
    if IS_WIN:
        try:
            ctypes.windll.kernel32.SetConsoleTitleW(f"{APP_NAME} {VERSION}")
        except Exception:
            pass
    load_config()
    if args.monitors:
        return list_monitors()
    if args.check:
        return check()
    if args.calib:
        return calib()
    if args.setup or (not CFG["setup_done"] and sys.stdin.isatty()):
        run_setup()
        if args.setup:
            return
    elif sys.stdin.isatty():
        if _need_modes_question:
            ask_modes_question(grade_note=_need_grade_migration)
        if _need_batch_question:
            ask_batch_question()
        if _need_idle_question:
            ask_idle_question()

    keep_awake()
    if keyboard:
        keyboard.add_hotkey("F9", lambda: globals().__setitem__("stop_flag", True))
        keyboard.add_hotkey("F8", lambda: globals().__setitem__("paused", not paused))
        keyboard.add_hotkey("F10", lambda: globals().__setitem__("skip_flag", True))
    log.info("старт. F8 - пауза, F9 - выход, F10 - прогон сейчас%s", " (DRY)" if DRY else "")
    for m in MODE_NAMES:
        c = CFG["modes"][m]
        if c["enabled"]:
            log.info("режим «%s»: грейдим до «%s» (в синтез идут: %s), крафтов за прогон: %s", MODE_RU[m],
                     GRADE_RU[c["synth_up_to"]], ", ".join(GRADE_RU[g] for g in grades_for_synth(m)),
                     "пока есть материалы" if c["crafts"] == "all" else c["crafts"])
    fails = 0
    game_errors = 0
    first = True
    forced = False
    delay = 0 if args.now or DRY else CFG["start_delay_seconds"]
    try:
        if delay > 0:
            log.warning("ВНИМАНИЕ: бот запустится через %s с - уберите руки от мыши и не трогайте её!", delay)
            countdown(delay, "Старт через")
    except Stop:
        sys.stdout.write("\n")
        log.info("остановлено по F9")
        return
    try:
        while True:
            try:
                if not first:  # ожидание бездействия - только между прогонами, не при запуске бота
                    wait_for_user_idle(forced)
                first = False
                forced = False
                res = cycle()
                fails = 0
                game_errors = 0
            except ErrorDialog:
                game_errors += 1
                log.warning("окно ошибки игры (%d/%d подряд)", game_errors, CFG["max_game_errors"])
                try:
                    handle_error_dialog()
                except GameClosed:
                    msg = "Игра закрылась после окна ошибки. Бот остановлен (скриншот ошибки - в папке shots)."
                    log.error(msg)
                    print("\n" + msg)
                    break
                if game_errors >= CFG["max_game_errors"]:
                    msg = f"Окно ошибки игры {game_errors} раз подряд - останавливаюсь (скриншоты - в папке shots)."
                    log.error(msg)
                    print("\n" + msg)
                    break
                forced = True  # ждать бездействия не нужно, восстанавливаемся сразу
                continue
            except UserInterrupt:
                log.info("проход прерван вмешательством пользователя; начинаю заново")
                forced = True  # неактивность уже выдержана
                continue
            except UIError as e:
                fails += 1
                log.error("ошибка интерфейса (%d/%d): %s", fails, CFG["max_ui_failures"], e)
                if fails >= CFG["max_ui_failures"]:
                    log.error("останавливаюсь, чтобы не кликать вслепую")
                    break
                forced = countdown(CFG["retry_seconds"], "Повтор поиска через")
                continue
            if res == "wait":
                log.info("ЖДУ: склад забит, синтез невозможен, сундуки не открываются. "
                         "Сундуки копятся; выход - F9.")
                if CFG["wait_recheck_min"] <= 0:
                    forced = idle_wait("ЖДУ, сундуки копятся. Ожидание уже:")
                else:
                    forced = countdown(CFG["wait_recheck_min"] * 60, "Перепроверка через")
                continue
            if args.once:
                break
            forced = countdown(CFG["cycle_minutes"] * 60)
    except Stop:
        sys.stdout.write("\n")
        log.info("остановлено по F9")


if __name__ == "__main__":
    main()
