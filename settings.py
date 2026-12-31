"""Окно настроек для обоих ботов. Лежит рядом с gui.py / gui_tbc.py."""
import json
import os
import tkinter as tk
from tkinter import messagebox

BG, FG = "#1e1f22", "#e8e8e8"


def open_settings(root, bot):
    tbh = hasattr(bot, "GRADE_NAMES")  # TBH или TBC
    path = os.path.join(bot.HERE, "config.json" if tbh else "tbc_config.json")
    try:
        with open(path, encoding="utf-8-sig") as f:
            cfg = json.load(f)
    except FileNotFoundError:
        if tbh:
            messagebox.showinfo("Настройки", "config.json ещё нет: один раз запустите start_bot.bat.")
            return
        cfg = {}
    except ValueError as e:
        messagebox.showerror("Настройки", f"Файл настроек повреждён: {e}")
        return

    win = tk.Toplevel(root)
    win.title("Настройки")
    win.configure(bg=BG, padx=14, pady=10)
    savers = []
    row = [0]

    def label(text, col=0):
        tk.Label(win, text=text, bg=BG, fg=FG).grid(row=row[0], column=col, sticky="w", padx=4, pady=2)

    def check(var, col):
        tk.Checkbutton(win, variable=var, bg=BG, activebackground=BG, fg=FG,
                       selectcolor="#33353a").grid(row=row[0], column=col, sticky="w")

    def number(key, text, default, minimum=0.0):
        var = tk.StringVar(value=str(cfg.get(key, default)))
        label(text)
        tk.Entry(win, textvariable=var, width=8).grid(row=row[0], column=1, sticky="w")
        row[0] += 1

        def save():
            v = float(var.get().replace(",", "."))
            if v < minimum:
                raise ValueError(f"«{text}»: не меньше {minimum}")
            cfg[key] = int(v) if v == int(v) else v
        savers.append(save)

    def flag(key, text, default=True):
        var = tk.BooleanVar(value=cfg.get(key, default))
        label(text)
        check(var, 1)
        row[0] += 1
        savers.append(lambda: cfg.__setitem__(key, var.get()))

    number("cycle_minutes", "Прогон каждые, мин", 5, 0.5)

    flag("grab_mouse", "Забирать мышь на время прогона")
    flag("open_game", "Выводить игру поверх окон")

    if not tbh:
        flag("chests", "Открывать сундуки")
        flag("stash", "Переносить в тайник")
        flag("sort", "Сортировать тайник")
        flag("synth", "Делать синтез")
        number("threshold", "Точность поиска кнопок (0.5-0.99)", 0.82, 0.5)
    else:
        flag("field_icon_click", "Нажимать молнию на поле боя")
        if "corrosion" in bot.CFG:  # появилась в новой версии бота
            flag("corrosion", "Коррозия (перед синтезом)", bot.CFG["corrosion"])
        label("Пакетный синтез")
        batch = tk.StringVar(value=cfg.get("batch_mode", "auto"))
        tk.OptionMenu(win, batch, "auto", "on", "off").grid(row=row[0], column=1, sticky="w")
        row[0] += 1
        savers.append(lambda: cfg.__setitem__("batch_mode", batch.get()))
        for col, text in enumerate(("Режим синтеза", "Вкл", "До какого класса", "Крафтов (или «все»)")):
            label(text, col)
        row[0] += 1
        grades = {bot.GRADE_RU[g]: g for g in bot.GRADE_NAMES[1:]}
        for name in bot.MODE_NAMES:
            mode = cfg["modes"][name]
            on = tk.BooleanVar(value=mode["enabled"])
            grade = tk.StringVar(value=bot.GRADE_RU[mode["synth_up_to"]])
            crafts = tk.StringVar(value="все" if mode["crafts"] == "all" else str(mode["crafts"]))
            label(bot.MODE_RU[name])
            check(on, 1)
            tk.OptionMenu(win, grade, *grades).grid(row=row[0], column=2, sticky="we")
            tk.Entry(win, textvariable=crafts, width=8).grid(row=row[0], column=3)
            row[0] += 1

            def save(mode=mode, on=on, grade=grade, crafts=crafts):
                text = crafts.get().strip().lower()
                n = "all" if text in ("все", "all") else int(text)
                if n != "all" and n < 1:
                    raise ValueError("крафтов: число от 1 или «все»")
                mode.update(enabled=on.get(), synth_up_to=grades[grade.get()], crafts=n)
            savers.append(save)

    def save_all():
        try:
            for s in savers:
                s()
        except ValueError as e:
            messagebox.showerror("Настройки", f"Проверьте значения: {e}", parent=win)
            return
        with open(path, "w", encoding="utf-8") as f:
            json.dump(cfg, f, ensure_ascii=False, indent=2)
        messagebox.showinfo("Настройки", "Сохранено. Нажмите «Стоп» и «Старт», чтобы применить.", parent=win)
        win.destroy()

    tk.Button(win, text="Сохранить", command=save_all).grid(row=row[0], column=0, sticky="w", pady=(10, 0))
