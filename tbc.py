"""TBC: Task Bar Chronicle - бот (сундуки, тайник, сортировка, синтез).
  pip install mss opencv-python numpy keyboard
  python tbc.py --check   что бот видит (ничего не нажимает)
  python tbc.py           работа. F8 - пауза, F9 - выход, F10 - прогон сейчас
Перед запуском откройте в игре слева «Тайник», справа «Синтез»."""
import ctypes
import json
import logging
import os
import sys
import time

import cv2
import mss
import numpy as np
try:
    import keyboard
except Exception:
    keyboard = None

# ---- настройки ----
CYCLE_MINUTES = 5
IDLE_MINUTES = 0      # после вмешательства мышью / перед прогоном ждать без ввода (0 - не ждать)
THR = 0.82            # порог совпадения картинок
ON = {"chests": True, "stash": True, "sort": True, "synth": True}
# значения из tbc_config.json (окно «Настройки») важнее этих
# -------------------

VERSION = "TBC 0.1"
HERE = os.path.dirname(os.path.abspath(__file__))
IS_WIN = os.name == "nt"
if IS_WIN:
    import ctypes.wintypes
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except Exception:
        pass
log = logging.getLogger("tbc")
paused = stop_flag = skip_flag = False
_last = None
MSS = getattr(mss, "MSS", None) or mss.mss

# смещения от центра найденной картинки (пиксели)
SORT_FROM_TRANSFER = (192, -369)
SYNTH_FROM_AUTOFILL = (122, 0)
CLEAR_FROM_AUTOFILL = (159, -47)
SLOTS = [(232, 126), (188, 142), (276, 142), (164, 183), (300, 183),
         (170, 226), (293, 226), (210, 260), (253, 260)]
AUTOFILL_AT = (170, 332)  # центр шаблона autofill на том же снимке, что и SLOTS


class Stop(Exception):
    pass


class Interrupted(Exception):
    pass


def load_config():
    global CYCLE_MINUTES, THR
    try:
        with open(os.path.join(HERE, "tbc_config.json"), encoding="utf-8-sig") as f:
            c = json.load(f)
    except FileNotFoundError:
        return
    CYCLE_MINUTES = c.get("cycle_minutes", CYCLE_MINUTES)
    THR = c.get("threshold", THR)
    ON.update({k: c[k] for k in ON if k in c})


def tpl(name):
    img = cv2.imread(os.path.join(HERE, "tpl", name + ".png"))
    if img is None:  # не работает, если в пути есть русские буквы
        raise SystemExit(f"не читается tpl/{name}.png")
    return img


def screens():
    with MSS() as sct:
        return [(m, np.ascontiguousarray(np.array(sct.grab(m))[:, :, :3])) for m in sct.monitors[1:]]


def best(img, name):
    """(совпадение, (x, y) центра) внутри одного снимка."""
    t = tpl(name)
    _, score, _, (x, y) = cv2.minMaxLoc(cv2.matchTemplate(img, t, cv2.TM_CCOEFF_NORMED))
    return score, (x + t.shape[1] // 2, y + t.shape[0] // 2)


def find(name):
    """Координаты на рабочем столе или None."""
    for m, img in screens():
        score, (x, y) = best(img, name)
        if score >= THR:
            return m["left"] + x, m["top"] + y
    return None


def nap(sec):
    end = time.time() + sec
    while True:
        if stop_flag:
            raise Stop()
        if paused:
            time.sleep(0.2)
            end += 0.2
            continue
        if time.time() >= end:
            return
        time.sleep(0.05)


def idle_seconds():
    class LII(ctypes.Structure):
        _fields_ = [("cbSize", ctypes.c_uint), ("dwTime", ctypes.c_uint)]
    info = LII(8, 0)
    ctypes.windll.user32.GetLastInputInfo(ctypes.byref(info))
    return ((ctypes.windll.kernel32.GetTickCount() - info.dwTime) & 0xFFFFFFFF) / 1000


def cursor():
    p = ctypes.wintypes.POINT()
    ctypes.windll.user32.GetCursorPos(ctypes.byref(p))
    return p.x, p.y


def check_mouse():
    global _last
    if _last and max(abs(a - b) for a, b in zip(cursor(), _last)) > 8:
        _last = None
        log.warning("Мышь сдвинули вручную - прогон прерван")
        raise Interrupted()


def move(x, y):
    global _last
    check_mouse()
    ctypes.windll.user32.SetCursorPos(x, y)
    _last = (x, y)


def click(pos, what):
    log.info("нажимаю: %s", what)
    move(*pos)
    nap(0.15)
    ctypes.windll.user32.mouse_event(2, 0, 0, 0, 0)
    time.sleep(0.05)
    ctypes.windll.user32.mouse_event(4, 0, 0, 0, 0)
    nap(0.5)


def park(near):
    """Увести курсор, чтобы всплывающая подсказка не закрывала кнопки."""
    move(near[0], near[1] + 130)
    nap(0.5)


def _line(text):
    sys.stdout.write("\r" + text.ljust(79))
    sys.stdout.flush()


def filled_slots(autofill):
    """Сколько из 9 ячеек синтеза занято (сравнение с пустыми)."""
    n = 0
    for k, (sx, sy) in enumerate(SLOTS):
        x = autofill[0] + sx - AUTOFILL_AT[0]
        y = autofill[1] + sy - AUTOFILL_AT[1]
        for m, img in screens():
            px, py = x - m["left"], y - m["top"]
            if 14 <= px < m["width"] - 14 and 14 <= py < m["height"] - 14:
                area = img[py - 14:py + 14, px - 14:px + 14]  # запас 3 px на сдвиг
                diff = cv2.matchTemplate(area, tpl(f"slot{k}"), cv2.TM_SQDIFF).min()
                n += (diff / (22 * 22 * 3)) ** 0.5 > 18
    return n


def open_chests():
    opened = 0
    for name, label in (("chest_gold", "золотой сундук"), ("chest_blue", "синий сундук")):
        for _ in range(10):
            pos = find(name)
            if not pos:
                break
            click(pos, label)
            opened += 1
            move(pos[0] - 150, pos[1])
            nap(1.5)
    return opened


def stash():
    button = find("to_stash")
    if not button:
        tab = find("stash_tab")
        if tab:
            click(tab, "вкладка «Тайник»")
            park(tab)
            button = find("to_stash")
    if not button:
        log.warning("не вижу «Тайник» - откройте его в игре")
        return
    if ON["stash"]:
        click(button, "перенести в тайник")
        nap(1)
    if ON["sort"]:
        click((button[0] + SORT_FROM_TRANSFER[0], button[1] + SORT_FROM_TRANSFER[1]), "сортировать")
    park(button)


def synth():
    made = 0
    for _ in range(30):
        if not find("synth_title"):
            log.warning("не вижу окно «Синтез» - синтез пропущен")
            break
        auto = find("autofill")
        if not auto:
            log.warning("не вижу кнопку автозаполнения")
            break
        click(auto, "автозаполнение")
        park(auto)
        n = filled_slots(auto)
        if n < 9:
            log.info("для синтеза %d из 9", n)
            if n:
                click((auto[0] + CLEAR_FROM_AUTOFILL[0], auto[1] + CLEAR_FROM_AUTOFILL[1]), "очистить")
            break
        click((auto[0] + SYNTH_FROM_AUTOFILL[0], auto[1] + SYNTH_FROM_AUTOFILL[1]), "синтез")
        park(auto)
        nap(3)
        made += 1
    return made


def cycle():
    global _last
    _last = None
    opened = open_chests() if ON["chests"] else 0
    if ON["stash"] or ON["sort"]:
        stash()
    made = synth() if ON["synth"] else 0
    # после синтеза: новые сундуки и ещё раз порядок в тайнике
    more = open_chests() if ON["chests"] else 0
    opened += more
    if (more or made) and (ON["stash"] or ON["sort"]):
        stash()  # переносит новые предметы и сортирует
    log.info("проход: открыто %d, крафтов %d", opened, made)


def check():
    for m, img in screens():
        print("монитор", m)
        for name in ("chest_gold", "chest_blue", "stash_tab", "to_stash", "synth_title", "autofill"):
            score, pos = best(img, name)
            print(f"  {name:12} {score:.2f} {'ВИЖУ' if score >= THR else '-'} {pos}")


def main():
    global paused, stop_flag, skip_flag
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s",
                        handlers=[logging.StreamHandler(),
                                  logging.FileHandler(os.path.join(HERE, "tbc.log"), encoding="utf-8")])
    load_config()
    if "--check" in sys.argv:
        return check()
    if not IS_WIN:
        raise SystemExit("клики работают только в Windows")
    if keyboard:
        keyboard.add_hotkey("F8", lambda: globals().__setitem__("paused", not paused))
        keyboard.add_hotkey("F9", lambda: globals().__setitem__("stop_flag", True))
        keyboard.add_hotkey("F10", lambda: globals().__setitem__("skip_flag", True))
    log.info("старт через 5 с - уберите руки от мыши. F5 пауза, F6 стоп (в окне бота)")
    try:
        nap(5)
        while True:
            try:
                cycle()
                end = time.time() + CYCLE_MINUTES * 60
                skip_flag = False
                while not skip_flag and (time.time() < end or idle_seconds() < IDLE_MINUTES * 60):
                    left = max(0, int(end - time.time()))
                    _line(f"Следующий прогон через {left // 60:02d}:{left % 60:02d}"
                          if left else "Жду, пока вы отойдёте от компьютера")
                    nap(0.25)
                skip_flag = False
            except Interrupted:
                since = time.time()
                while min(idle_seconds(), time.time() - since) < max(IDLE_MINUTES * 60, 10) and not skip_flag:
                    _line("Жду без ввода, потом начну заново (F10 - сразу)")
                    nap(0.25)
                skip_flag = False
    except Stop:
        log.info("остановлено")


if __name__ == "__main__":
    main()
