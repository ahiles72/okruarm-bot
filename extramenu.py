"""
extramenu.py — две кнопки бота:
  «⏰ Время подъёма»  — ты сам задаёшь, во сколько каждый день поднимать объявления на okru.ru;
  «🔎 Поиск на Окру» — поиск объявлений по слову («велосипед до 5000», «ноутбук»).
Подъём запускает сам бот в нужное время (по Москве, со случайным сдвигом 0–7 минут), поэтому бот должен
работать в это время. Расписание хранится в файле bump_times.json.
"""
import base64
import datetime as dt
import json
import os
import random
import re
import threading
import time

import requests

try:
    import config
except ImportError:
    config = None

import okrusearch

HERE = os.path.dirname(os.path.abspath(__file__))
TIMES_FILE = os.path.join(HERE, "bump_times.json")
MSK = dt.timezone(dt.timedelta(hours=3))
BTN_TIME = "⏰ Время подъёма"
BTN_SEARCH = "🔎 Поиск на Окру"
BTN_CANCEL = "✖️ Отмена"
BTN_OFF = "⏸ Выключить подъём"
DEFAULT_TIMES = ["09:00"]
MAX_TIMES = 3
JITTER_MIN = 7
CATCH_UP_H = 3
RETRY_MIN = 20

_lock = threading.Lock()
_started = False
_st = None
_search_busy = False


def _kb(rows):
    return {"keyboard": [[{"text": t} for t in row] for row in rows], "resize_keyboard": True}


CANCEL_KB = _kb([[BTN_CANCEL]])
TIME_KB = _kb([["08:00", "09:00", "10:00"], ["12:00", "15:00", "18:00"], [BTN_OFF], [BTN_CANCEL]])


def cfg(name, default=""):
    return getattr(config, name, default) if config else default


# ----------------------------- расписание -----------------------------
def load():
    try:
        with open(TIMES_FILE, "r", encoding="utf-8") as f:
            d = json.load(f)
            if isinstance(d, dict):
                d.setdefault("enabled", True)
                d.setdefault("times", list(DEFAULT_TIMES))
                d.setdefault("done", {})
                return d
    except (OSError, ValueError):
        pass
    return {"enabled": True, "times": list(DEFAULT_TIMES), "done": {}}


def save(d):
    try:
        tmp = TIMES_FILE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(d, f, ensure_ascii=False)
        os.replace(tmp, TIMES_FILE)
    except OSError as e:
        print(f"[время подъёма] не смог сохранить: {e}")


def target_for(day, hhmm):
    h, m = map(int, hhmm.split(":"))
    rng = random.Random(f"{day.isoformat()}|{hhmm}")
    base = dt.datetime(day.year, day.month, day.day, h, m, tzinfo=MSK)
    return base + dt.timedelta(minutes=rng.randint(0, JITTER_MIN))


def mark_passed(d, now=None):
    """Времена, которые сегодня уже прошли, считаем выполненными: чтобы после смены времени бот
    не поднял объявления неожиданно «задним числом»."""
    now = now or dt.datetime.now(MSK)
    for hhmm in d["times"]:
        if now >= target_for(now.date(), hhmm):
            d["done"].setdefault(f"{now.date()} {hhmm}", {"ok": True, "n": 0, "t": 0, "skipped": True})
    cut = (now.date() - dt.timedelta(days=3)).isoformat()
    d["done"] = {k: v for k, v in d["done"].items() if k[:10] >= cut}


def set_times(times, enabled=True):
    with _lock:
        d = load()
        d["times"], d["enabled"] = times, enabled
        mark_passed(d)
        save(d)
    return d


def ensure_default():
    if not os.path.exists(TIMES_FILE):
        set_times(list(DEFAULT_TIMES))


def parse_times(text):
    out = []
    for tok in re.split(r"[,;\s]+", (text or "").strip()):
        if not tok:
            continue
        m = re.match(r"^(\d{1,2})(?:[:.\-](\d{2}))?$", tok)
        if not m:
            return None
        h, mi = int(m.group(1)), int(m.group(2) or 0)
        if h > 23 or mi > 59:
            return None
        s = f"{h:02d}:{mi:02d}"
        if s not in out:
            out.append(s)
    out.sort()
    return out[:MAX_TIMES] or None


def status_text():
    d = load()
    if not d["enabled"]:
        return "Подъём по времени выключен. Объявления поднимаются только кнопкой «⬆️ Поднять»."
    return ("Сейчас поднимаю каждый день в " + ", ".join(d["times"]) +
            " (по Москве, со сдвигом до 7 минут). Бот должен быть включён в это время.")


def _send_tg(text):
    token, chat = cfg("TG_TOKEN"), cfg("ALLOWED_USER_ID")
    if not token or not chat:
        print(text)
        return
    try:
        requests.post(f"https://api.telegram.org/bot{token}/sendMessage",
                      data={"chat_id": chat, "text": text[:4000], "disable_web_page_preview": "true"}, timeout=30)
    except requests.RequestException as e:
        print(f"[время подъёма] Telegram недоступен: {type(e).__name__}")


def _do_bump():
    try:
        import cloudbump
        return cloudbump.bump_all()
    except Exception as e:
        return f"⚠️ Не удалось запустить подъём ({type(e).__name__}: {e})"


def tick(now=None, bump=None, notify=None):
    now = now or dt.datetime.now(MSK)
    bump = bump or _do_bump
    notify = notify or _send_tg
    with _lock:
        d = load()
        if not d["enabled"]:
            return
        for hhmm in d["times"]:
            tgt = target_for(now.date(), hhmm)
            if now < tgt or now > tgt + dt.timedelta(hours=CATCH_UP_H):
                continue
            key = f"{now.date()} {hhmm}"
            rec = d["done"].get(key, {})
            if rec.get("ok") or rec.get("n", 0) >= 2:
                continue
            if rec.get("t") and time.time() - rec["t"] < RETRY_MIN * 60:
                continue
            rec = {"ok": False, "n": rec.get("n", 0) + 1, "t": time.time()}
            d["done"][key] = rec
            save(d)                       # отмечаем ДО запуска: перезапуск бота не даст двойной подъём
            msg = bump()
            rec["ok"] = msg.startswith("🚀") or msg.startswith("Подъём только что")
            d["done"][key] = rec
            save(d)
            notify(f"⏰ По расписанию ({hhmm}): {msg}")
            return


def _loop():
    while True:
        try:
            tick()
        except Exception as e:
            print(f"[время подъёма] ошибка: {type(e).__name__}: {e}")
        time.sleep(30)


def start():
    global _started
    if _started:
        return
    _started = True
    ensure_default()
    threading.Thread(target=_loop, daemon=True).start()


# ---------- отключение расписания GitHub (чтобы не было двойного подъёма) ----------
def disable_github_cron():
    token, repo = cfg("GH_TOKEN"), cfg("GH_REPO")
    if not token or not repo:
        return False, "в config.py нет GH_TOKEN/GH_REPO (запусти python github_setup.py)"
    hdr = {"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json"}
    url = f"https://api.github.com/repos/{repo}/contents/.github/workflows/okru.yml"
    try:
        r = requests.get(url, headers=hdr, timeout=30)
        if r.status_code != 200:
            return False, f"GitHub ответил кодом {r.status_code} при чтении okru.yml"
        j = r.json()
        src = base64.b64decode(j["content"]).decode("utf-8")
        new = re.sub(r"\n  schedule:\n(?:    - cron:[^\n]*\n)+", "\n", src)
        if new == src:
            return True, "расписание GitHub уже отключено"
        body = {"message": "Подъём теперь запускает бот по твоему времени", "sha": j["sha"],
                "content": base64.b64encode(new.encode("utf-8")).decode("ascii")}
        r2 = requests.put(url, headers=hdr, json=body, timeout=30)
        if r2.status_code in (200, 201):
            return True, "расписание GitHub отключено"
        hint = " (у токена нет права «workflow»)" if r2.status_code in (403, 404) else ""
        return False, f"GitHub не принял правку, код {r2.status_code}{hint}"
    except requests.RequestException as e:
        return False, f"нет связи с GitHub ({type(e).__name__}), включи VPN"


# ----------------------------- кнопки -----------------------------
def _search_job(query, send):
    global _search_busy
    try:
        for m in okrusearch.search(query):
            send(m)
        send("Что ещё поискать? Напиши слово или нажми «✖️ Отмена».")
    except Exception as e:
        send(f"⚠️ Поиск не удался ({type(e).__name__}). Повтори позже.")
    finally:
        _search_busy = False


def handle(text, send, main_kb, known=()):
    """Возвращает (ответ, клавиатура) или None, если сообщение не про эти кнопки."""
    global _st, _search_busy
    t = (text or "").strip()
    if t == BTN_TIME:
        _st = {"mode": "time"}
        return (status_text() + "\n\nПришли новое время: например 9:30. Можно до трёх, через запятую: 9:30, 18:00. "
                "Или выбери кнопкой."), TIME_KB
    if t == BTN_SEARCH:
        _st = {"mode": "q"}
        return ("Что ищем на Окру? Напиши слово, можно с ценой: «велосипед», «ноутбук до 20000», «холодильник до 15 тыс».\n"
                "Умею: " + okrusearch.known_topics() + "."), CANCEL_KB
    if not _st:
        return None
    if t in known or (t.startswith("/") and t != BTN_CANCEL):
        _st = None
        return None
    if t == BTN_CANCEL:
        _st = None
        return "Готово.", main_kb
    if _st["mode"] == "time":
        if t == BTN_OFF:
            set_times(load()["times"], enabled=False)
            _st = None
            return "⏸ Подъём по времени выключен. Поднимать можно кнопкой «⬆️ Поднять».", main_kb
        times = parse_times(t)
        if not times:
            return "Не понял время. Пример: 9:30 или 9:30, 18:00.", TIME_KB
        set_times(times, enabled=True)
        _st = None
        return ("✅ Буду поднимать каждый день в " + ", ".join(times) + " (по Москве, сдвиг до 7 минут). "
                "Если время на сегодня уже прошло, подъём будет завтра. Бот должен быть включён."), main_kb
    if _st["mode"] == "q":
        if not t:
            return "Напиши, что искать.", CANCEL_KB
        if _search_busy:
            return "Предыдущий поиск ещё идёт, подожди минуту.", CANCEL_KB
        _search_busy = True
        threading.Thread(target=_search_job, args=(t, send), daemon=True).start()
        return "🔎 Ищу на Окру, это 1–2 минуты. Результаты придут сообщениями.", CANCEL_KB
    _st = None
    return None
