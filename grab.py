"""На время прогона: вывести игру поверх окон и отключить физическую мышь.
Клавиатура работает: F-клавиши паузы и стопа сразу возвращают мышь."""
import ctypes
import json
import os
import threading
import time

WIN = hasattr(ctypes, "windll")
MAX_LOCK = 120  # страховка: дольше стольких секунд мышь не держим
SKIP = ("chrome", "msedge", "firefox", "opera", "browser", "steam.exe", "steamwebhelper",
        "explorer.exe", "python", "discord", "telegram", "code.exe", "notepad")

if WIN:
    from ctypes import wintypes as w
    u, k = ctypes.windll.user32, ctypes.windll.kernel32
    HOOK = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, ctypes.c_int, w.WPARAM, w.LPARAM)
    ENUM = ctypes.WINFUNCTYPE(w.BOOL, w.HWND, w.LPARAM)

    class MOUSE(ctypes.Structure):
        _fields_ = [("pt", w.POINT), ("data", w.DWORD), ("flags", w.DWORD),
                    ("time", w.DWORD), ("extra", ctypes.c_size_t)]

    u.SetWindowsHookExW.argtypes = [ctypes.c_int, HOOK, w.HINSTANCE, w.DWORD]
    u.SetWindowsHookExW.restype = w.HHOOK
    u.CallNextHookEx.argtypes = [w.HHOOK, ctypes.c_int, w.WPARAM, w.LPARAM]
    u.CallNextHookEx.restype = ctypes.c_ssize_t
    u.UnhookWindowsHookEx.argtypes = [w.HHOOK]
    u.GetForegroundWindow.restype = w.HWND
    for f in (u.IsWindowVisible, u.IsIconic, u.SetForegroundWindow, u.BringWindowToTop):
        f.argtypes = [w.HWND]
    u.ShowWindow.argtypes = [w.HWND, ctypes.c_int]
    u.GetWindowTextW.argtypes = [w.HWND, w.LPWSTR, ctypes.c_int]
    u.GetWindowThreadProcessId.argtypes = [w.HWND, ctypes.POINTER(w.DWORD)]
    k.OpenProcess.restype = w.HANDLE
    k.QueryFullProcessImageNameW.argtypes = [w.HANDLE, w.DWORD, w.LPWSTR, ctypes.POINTER(w.DWORD)]
    k.CloseHandle.argtypes = [w.HANDLE]
    k.GetModuleHandleW.restype = w.HMODULE


def _norm(text):
    return "".join(c for c in text.lower() if c.isalnum())


def _exe(hwnd):
    pid, size = w.DWORD(), w.DWORD(520)
    u.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    proc = k.OpenProcess(0x1000, False, pid.value)
    if not proc:
        return ""
    buf = ctypes.create_unicode_buffer(520)
    ok = k.QueryFullProcessImageNameW(proc, 0, buf, ctypes.byref(size))
    k.CloseHandle(proc)
    return os.path.basename(buf.value).lower() if ok else ""


def find_game(key):
    by_exe, by_title = [], []

    def each(hwnd, _):
        if u.IsWindowVisible(hwnd):
            title = ctypes.create_unicode_buffer(256)
            u.GetWindowTextW(hwnd, title, 256)
            exe = _exe(hwnd)
            if key in _norm(exe):
                by_exe.append(hwnd)
            elif key in _norm(title.value) and not any(s in exe for s in SKIP):
                by_title.append(hwnd)
        return True

    u.EnumWindows(ENUM(each), 0)
    found = by_exe or by_title
    return found[0] if found else None


def bring_to_front(hwnd):
    if u.IsIconic(hwnd):
        u.ShowWindow(hwnd, 9)  # развернуть
    u.keybd_event(0x12, 0, 0, 0)  # Alt: без этого Windows не даёт сменить активное окно
    u.SetForegroundWindow(hwnd)
    u.keybd_event(0x12, 0, 2, 0)
    u.BringWindowToTop(hwnd)


class MouseLock:
    def __init__(self, bot):
        self.bot, self.tid, self.ready = bot, 0, threading.Event()

    def _run(self):
        end = time.time() + MAX_LOCK

        def proc(code, wparam, lparam):
            if code >= 0 and time.time() < end and not (self.bot.paused or self.bot.stop_flag):
                if not ctypes.cast(lparam, ctypes.POINTER(MOUSE)).contents.flags & 1:
                    return 1  # настоящая мышь - глушим; клики бота (injected) проходят
            return u.CallNextHookEx(None, code, wparam, lparam)

        callback = HOOK(proc)
        hook = u.SetWindowsHookExW(14, callback, k.GetModuleHandleW(None), 0)
        if not hook:
            self.bot.log.warning("не удалось забрать мышь")
        msg = w.MSG()
        u.PeekMessageW(ctypes.byref(msg), None, 0, 0, 0)  # создаёт очередь сообщений
        self.tid = k.GetCurrentThreadId()
        self.ready.set()
        while u.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            pass
        if hook:
            u.UnhookWindowsHookEx(hook)

    def __enter__(self):
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()
        self.ready.wait(2)

    def __exit__(self, *exc):
        u.PostThreadMessageW(self.tid, 0x12, 0, 0)  # WM_QUIT
        self.thread.join(2)


def take_over(bot, key, config_name):
    """Оборачивает прогон бота. Галочки читаются из настроек перед каждым прогоном."""
    original = bot.cycle
    if not WIN:
        return

    def wrapped(*args, **kwargs):
        try:
            with open(os.path.join(bot.HERE, config_name), encoding="utf-8-sig") as f:
                cfg = json.load(f)
        except (OSError, ValueError):
            cfg = {}
        grab, show = cfg.get("grab_mouse", True), cfg.get("open_game", True)
        if grab:
            bot.log.warning("через 3 с забираю мышь")
            ctypes.windll.user32.MessageBeep(0x30)
            bot.nap(3)
        previous = u.GetForegroundWindow()
        cursor = w.POINT()
        u.GetCursorPos(ctypes.byref(cursor))
        if show:
            game = find_game(key)
            if game:
                bring_to_front(game)
                bot.nap(0.7)
            else:
                bot.log.warning("окно игры не найдено - игра запущена?")
        try:
            if grab:
                with MouseLock(bot):
                    return original(*args, **kwargs)
            return original(*args, **kwargs)
        finally:
            if grab:
                u.SetCursorPos(cursor.x, cursor.y)
            if show and previous:
                bring_to_front(previous)

    bot.cycle = wrapped
