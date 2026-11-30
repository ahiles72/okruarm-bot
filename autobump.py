"""
autobump.py — каждый день сам поднимает твои объявления на okru.ru в СЛУЧАЙНОЕ время с 8:00 до 9:00 (по Москве).

В понедельник одно время, во вторник другое и т.д. Время на сегодня выбирается утром и запоминается в файле
autobump_state.json, поэтому перезапуск бота не приводит к двойному поднятию и не сбивает расписание.
Если телефон/бот были выключены в назначенное время, а сейчас ещё не позже 12:00, поднятие выполнится при запуске.
Если первая попытка не удалась (вход, сеть), через 20 минут будет ещё одна, и на этом всё: бережём бесплатные кредиты.

Настройки (необязательно, в config.py):
    AUTO_BUMP = True            # False выключает автоподнятие
    AUTO_BUMP_FROM = 8          # час начала окна (по Москве)
    AUTO_BUMP_TO = 9            # час конца окна
Команды в боте: «расписание» (когда сегодня подниму), «авто выкл» / «авто вкл».
"""
import datetime as dt
import json
import os
import random
import threading
import time

try:
    import config
except ImportError:
    config = None

MSK = dt.timezone(dt.timedelta(hours=3))
STATE_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "autobump_state.json")
CHECK_EVERY = 30          # как часто проверять время, сек
RETRY_AFTER_MIN = 20      # через сколько минут повторить, если не вышло
MAX_ATTEMPTS = 2          # не больше двух попыток в день
CATCH_UP_UNTIL_HOUR = 12  # позже этого часа пропущенное поднятие уже не делаем

_lock = threading.Lock()
_send = None
_bump = None


def _cfg(name, default):
    return getattr(config, name, default) if config else default


def window():
    h1, h2 = int(_cfg("AUTO_BUMP_FROM", 8)), int(_cfg("AUTO_BUMP_TO", 9))
    if not (0 <= h1 < h2 <= 24):
        h1, h2 = 8, 9
    return h1, h2


def load_state():
    try:
        with open(STATE_FILE, "r", encoding="utf-8") as f:
            st = json.load(f)
            return st if isinstance(st, dict) else {}
    except (OSError, ValueError):
        return {}


def save_state(st):
    try:
        tmp = STATE_FILE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(st, f, ensure_ascii=False)
        os.replace(tmp, STATE_FILE)
    except OSError as e:
        print(f"[autobump] не смог сохранить состояние: {e}")


def pick_time(now, h1, h2, rng=random):
    """Случайный момент сегодня в окне [h1:00, h2:00). Если окно уже началось, берём случайный момент
    в оставшейся его части, но не раньше, чем через минуту. Если окно прошло, возвращает None."""
    start = now.replace(hour=h1, minute=0, second=0, microsecond=0)
    end = now.replace(hour=0, minute=0, second=0, microsecond=0) + dt.timedelta(hours=h2)
    lo = max(start, now + dt.timedelta(minutes=1))
    if lo >= end:
        return None
    span = int((end - lo).total_seconds())
    return lo + dt.timedelta(seconds=rng.randint(0, max(span - 1, 0)))


def ensure_plan(now, st, rng=random):
    """Гарантирует, что на сегодня есть план. Возвращает (state, изменилось_ли)."""
    today = now.strftime("%Y-%m-%d")
    if st.get("date") == today:
        return st, False
    h1, h2 = window()
    when = pick_time(now, h1, h2, rng)
    new = {"date": today, "time": when.strftime("%H:%M:%S") if when else "", "attempts": 0, "done": False,
           "next_try": "", "auto": st.get("auto", True)}
    if when is None:
        # окно уже прошло (бот запущен поздно): если ещё не слишком поздно, поднимем сразу, иначе пропуск дня
        if now.hour < CATCH_UP_UNTIL_HOUR:
            new["time"] = (now + dt.timedelta(minutes=1)).strftime("%H:%M:%S")
        else:
            new["done"] = True
            new["note"] = "окно уже прошло"
    return new, True


def due(now, st):
    """Пора ли запускать сейчас."""
    if not st.get("auto", True) or st.get("done") or not st.get("time"):
        return False
    if st.get("attempts", 0) >= MAX_ATTEMPTS:
        return False
    if now.hour >= CATCH_UP_UNTIL_HOUR and st.get("attempts", 0) == 0:
        return False   # слишком поздно, день пропускаем
    t = dt.datetime.strptime(st["date"] + " " + (st.get("next_try") or st["time"]), "%Y-%m-%d %H:%M:%S").replace(tzinfo=MSK)
    return now >= t


def _run_once(now, st):
    st["attempts"] = st.get("attempts", 0) + 1
    save_state(st)
    try:
        text = _bump()
    except Exception as e:   # любая ошибка не должна ронять бота
        text = f"⚠️ Автоподнятие завершилось с ошибкой: {type(e).__name__}"
    failed = text.lstrip().startswith(("⚠️", "⏳"))
    if not failed:
        st["done"] = True
    elif st["attempts"] < MAX_ATTEMPTS:
        st["next_try"] = (now + dt.timedelta(minutes=RETRY_AFTER_MIN)).strftime("%H:%M:%S")
        text += f"\nПопробую ещё раз через {RETRY_AFTER_MIN} минут."
    else:
        st["done"] = True
        text += "\nНа сегодня больше не пробую. Можно поднять вручную командой «подними»."
    save_state(st)
    prefix = "⏰ Автоподнятие:\n"
    try:
        _send(prefix + text)
    except Exception as e:
        print(f"[autobump] не смог отправить сообщение: {e}")


def tick(now=None, rng=random):
    """Один шаг планировщика (вызывается раз в 30 секунд)."""
    now = now or dt.datetime.now(MSK)
    with _lock:
        st, changed = ensure_plan(now, load_state(), rng)
        if changed:
            save_state(st)
            print(f"[autobump] на {st['date']} запланировано {st['time']}")
        if due(now, st):
            _run_once(now, st)


def status_text(now=None):
    now = now or dt.datetime.now(MSK)
    st = load_state()
    h1, h2 = window()
    if not st.get("auto", True):
        return "Автоподнятие выключено. Включить: «авто вкл»."
    if st.get("date") != now.strftime("%Y-%m-%d"):
        return f"Автоподнятие включено: каждый день в случайное время с {h1}:00 до {h2}:00 (МСК). На сегодня план появится при ближайшей проверке."
    if st.get("done"):
        return (f"Сегодня автоподнятие уже сделано ({st.get('time', '')[:5]}). Завтра в новое случайное время с {h1}:00 до {h2}:00."
                if st.get("attempts") else f"Сегодня автоподнятие пропущено ({st.get('note', 'окно прошло')}). Завтра в новое время с {h1}:00 до {h2}:00.")
    return f"Сегодня подниму объявления в {(st.get('next_try') or st.get('time', ''))[:5]} (МСК). Окно: {h1}:00-{h2}:00."


def set_auto(flag):
    with _lock:
        st = load_state()
        st["auto"] = bool(flag)
        save_state(st)
    return "Автоподнятие включено." if flag else "Автоподнятие выключено. Ручная команда «подними» работает как раньше."


def _loop():
    while True:
        try:
            tick()
        except Exception as e:
            print(f"[autobump] ошибка планировщика: {type(e).__name__}: {e}")
        time.sleep(CHECK_EVERY)


def start(send_func, bump_func):
    """send_func(text) шлёт сообщение в Telegram; bump_func() поднимает объявления и возвращает текст отчёта."""
    global _send, _bump
    if not _cfg("AUTO_BUMP", True):
        print("[autobump] выключен в config.py (AUTO_BUMP = False)")
        return
    _send, _bump = send_func, bump_func
    threading.Thread(target=_loop, daemon=True).start()
    print("[autobump] запущен: поднятие каждый день в случайное время утром")
