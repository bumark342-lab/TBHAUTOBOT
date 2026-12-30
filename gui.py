"""Окно управления для TBH-бота. Положить рядом с tbh.py и запустить: python gui.py
Сам tbh.py не меняется: окно запускает его внутри себя и следит за логом."""
import ctypes
import io
import logging
import os
import queue
import sys
import threading
import time
import tkinter as tk

# под pythonw консоли нет - подставляем заглушки, иначе бот упадёт при выводе
if sys.stdout is None:
    sys.stdout = open(os.devnull, "w", encoding="utf-8")
if sys.stderr is None:
    sys.stderr = open(os.devnull, "w", encoding="utf-8")
if sys.stdin is None:
    sys.stdin = io.StringIO()

import tbh
from settings import open_settings
from turns import share_mouse
from grab import take_over

_load_config = tbh.load_config


def load_without_idle():
    _load_config()
    tbh.CFG["idle_before_run_min"] = 0  # бот никогда не ждёт, пока вы отойдёте


tbh.load_config = load_without_idle
take_over(tbh, "taskbarhero", "config.json")
share_mouse(tbh, "cycle", "_last_pos")
share_mouse(tbh, "field_watch", "_last_pos", wait=False)  # молния: если занято, в другой раз

try:
    import winsound
except ImportError:
    winsound = None

BG, FG, DIM = "#1e1f22", "#e8e8e8", "#9a9a9a"
GREEN, YELLOW, RED = "#4caf50", "#e0a526", "#e5534b"

events = queue.Queue()
status_line = ""
worker = None


class QueueHandler(logging.Handler):
    def emit(self, record):
        events.put((record.levelno, record.getMessage()))


def capture_line(text):  # вместо строки с таймером в консоли
    global status_line
    status_line = text


tbh._line = capture_line
tbh.log.addHandler(QueueHandler())


def run_bot():
    try:
        tbh.main()
    except BaseException as e:  # в т.ч. sys.exit из-за ошибки в config.json
        tbh.log.error("бот упал: %s", e, exc_info=not isinstance(e, SystemExit))
    events.put(("end", None))


def start():
    global worker, status_line
    if worker and worker.is_alive():
        return
    tbh.stop_flag = tbh.paused = tbh.skip_flag = False
    status_line = ""
    if tbh.keyboard:  # чтобы после перезапуска F8 не срабатывала дважды
        try:
            tbh.keyboard.unhook_all_hotkeys()
        except Exception:
            pass
    sys.argv = ["tbh.py"]
    worker = threading.Thread(target=run_bot, daemon=True)
    worker.start()


def toggle_pause():
    if worker and worker.is_alive():
        tbh.paused = not tbh.paused


def run_now():
    if worker and worker.is_alive():
        tbh.skip_flag, tbh.paused = True, False


def stop():
    tbh.stop_flag = True


def notify(title, text, color):
    """Звук и всплывающее окошко в ПРАВОМ ВЕРХНЕМ углу (внизу сама игра)."""
    if winsound:
        winsound.MessageBeep(winsound.MB_ICONEXCLAMATION)
    pop = tk.Toplevel(root)
    pop.overrideredirect(True)
    pop.attributes("-topmost", True)
    pop.configure(bg=color)
    box = tk.Frame(pop, bg=BG, padx=14, pady=10)
    box.pack(padx=3, pady=3)
    tk.Label(box, text=title, bg=BG, fg=color, font=("Segoe UI", 11, "bold")).pack(anchor="w")
    tk.Label(box, text=text, bg=BG, fg=FG, font=("Segoe UI", 9), wraplength=300, justify="left").pack(anchor="w")
    pop.update_idletasks()
    pop.geometry(f"+{pop.winfo_screenwidth() - pop.winfo_reqwidth() - 20}+20")
    pop.bind("<Button-1>", lambda e: pop.destroy())  # только само уведомление
    pop.after(10000, pop.destroy)


def check_alert(level, msg):
    if "Мышь сдвинули" in msg:
        notify("Пауза", "Вы тронули мышь во время прохода. Нажмите «Продолжить» или F8.", YELLOW)
    elif "Игра закрылась" in msg or "останавливаюсь" in msg or "бот упал" in msg:
        notify("Бот остановлен", msg, RED)
    elif "окно ошибки игры (" in msg:
        notify("Ошибка в игре", msg, YELLOW)
    elif "ошибка интерфейса (3/" in msg:  # один-два сбоя бывают и сами проходят
        notify("Что-то сбилось", msg, YELLOW)


def add_log(level, msg):
    tag = "err" if level >= logging.ERROR else "warn" if level >= logging.WARNING else ""
    box.configure(state="normal")
    box.insert("end", f"{time.strftime('%H:%M:%S')}  {msg}\n", tag)
    if int(box.index("end-1c").split(".")[0]) > 300:
        box.delete("1.0", "2.0")
    box.configure(state="disabled")
    box.see("end")


def refresh():
    while not events.empty():
        level, msg = events.get()
        if level == "end":
            add_log(logging.WARNING, "бот не работает")
            continue
        add_log(level, msg)
        check_alert(level, msg)
        if "проход:" in msg:
            last.configure(text="Последний " + msg)
    alive = worker is not None and worker.is_alive()
    if not alive:
        state.configure(text="● Остановлен", fg=RED)
        detail.configure(text="")
    elif tbh.paused:
        state.configure(text="● Пауза", fg=YELLOW)
        detail.configure(text=status_line)
    else:
        state.configure(text="● Работает", fg=GREEN)
        detail.configure(text=status_line.split("  (")[0])
    b_start.configure(state="disabled" if alive else "normal")
    for b in (b_pause, b_now, b_stop):
        b.configure(state="normal" if alive else "disabled")
    b_pause.configure(text="Продолжить" if tbh.paused else "Пауза")
    root.after(200, refresh)


root = tk.Tk()
root.title("TBH-бот " + tbh.VERSION)
root.configure(bg=BG, padx=12, pady=10)
root.geometry(f"560x340+{root.winfo_screenwidth() - 580}+20")

state = tk.Label(root, bg=BG, font=("Segoe UI", 16, "bold"))
state.pack(anchor="w")
detail = tk.Label(root, bg=BG, fg=FG, font=("Segoe UI", 10), wraplength=450, justify="left")
detail.pack(anchor="w")
last = tk.Label(root, bg=BG, fg=DIM, font=("Segoe UI", 9), wraplength=450, justify="left")
last.pack(anchor="w", pady=(2, 8))

row = tk.Frame(root, bg=BG)
row.pack(fill="x")
buttons = []
for text, cmd in (("Старт", start), ("Пауза", toggle_pause), ("Прогон сейчас", run_now), ("Стоп", stop)):
    b = tk.Button(row, text=text, command=cmd, bg="#33353a", fg=FG, activebackground="#44474d",
                  activeforeground=FG, relief="flat", padx=10, pady=4)
    b.pack(side="left", padx=(0, 6))
    buttons.append(b)
b_start, b_pause, b_now, b_stop = buttons
tk.Button(row, text="Настройки", command=lambda: open_settings(root, tbh), bg="#33353a", fg=FG,
          relief="flat", padx=10, pady=4).pack(side="left")

box = tk.Text(root, bg="#141517", fg=FG, relief="flat", font=("Consolas", 9), wrap="word", state="disabled")
box.tag_configure("warn", foreground=YELLOW)
box.tag_configure("err", foreground=RED)
box.pack(fill="both", expand=True, pady=(10, 0))


# ---- F8 / F9 / F10: опрашиваем Windows напрямую, без библиотеки keyboard ----
tbh.keyboard = None  # чтобы клавиша не срабатывала дважды
key_was_down = set()


def force_start():
    if worker and worker.is_alive():
        run_now()
    else:
        start()


HOTKEYS = {0x77: ("F8", toggle_pause), 0x78: ("F9", stop), 0x79: ("F10", force_start)}


def poll_keys():
    for code, (name, action) in HOTKEYS.items():
        if ctypes.windll.user32.GetAsyncKeyState(code) & 0x8000:
            if code not in key_was_down:
                key_was_down.add(code)
                add_log(logging.INFO, "нажата " + name)
                action()
        else:
            key_was_down.discard(code)
    root.after(30, poll_keys)


def on_close():
    stop()
    root.destroy()


root.protocol("WM_DELETE_WINDOW", on_close)
refresh()
if hasattr(ctypes, "windll"):
    poll_keys()
root.mainloop()
