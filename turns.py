"""Два бота, одна мышь: пока один делает прогон, второй ждёт своей очереди."""
import ctypes

if hasattr(ctypes, "windll"):
    k32 = ctypes.windll.kernel32
    k32.CreateMutexW.restype = ctypes.c_void_p
    k32.WaitForSingleObject.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
    k32.ReleaseMutex.argtypes = [ctypes.c_void_p]
    mutex = k32.CreateMutexW(None, False, "TaskBarBotsMouse")
else:
    k32 = None
depth = 0


def share_mouse(bot, name, last_attr, wait=True):
    """Оборачивает функцию бота, которая трогает мышь."""
    original = getattr(bot, name, None)
    if k32 is None or original is None:
        return

    def locked(*args, **kwargs):
        global depth
        while k32.WaitForSingleObject(mutex, 0) not in (0, 0x80):  # занято вторым ботом
            if not wait:
                return None
            bot._line("Жду, пока второй бот закончит прогон")
            bot.nap(0.2)
        if depth == 0:
            setattr(bot, last_attr, None)  # курсор двигал другой бот, это не вы
        depth += 1
        try:
            return original(*args, **kwargs)
        finally:
            depth -= 1
            k32.ReleaseMutex(mutex)

    setattr(bot, name, locked)
