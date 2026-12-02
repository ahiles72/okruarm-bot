"""
regionmenu.py — кнопка «📍 Мой район»: город, радиус поиска (как на Авито) и что искать.
Бот сам составляет список городов в радиусе и ищет заказы по ним (каналы и чаты Telegram и т. д.).
Координаты городов приблизительные (точность около 5 км), для радиуса этого достаточно.
Настройки хранятся в region.json.
"""
import json
import math
import os
import re

HERE = os.path.dirname(os.path.abspath(__file__))
FILE = os.path.join(HERE, "region.json")
BTN_REGION = "📍 Мой район"
BTN_CITY = "🏙 Город"
BTN_RADIUS = "📏 Радиус"
BTN_WHAT = "🛠 Что ищем"
BTN_CANCEL = "✖️ Отмена"
WHAT = {"all": "сварка, электрика и мелкие работы (муж на час)", "both": "сварка и электрика", "weld": "только сварка",
        "elec": "только электрика", "small": "только мелкие работы (муж на час)"}
WHAT_BTN = {"Всё: сварка, электрика, мелкие работы": "all", "Сварка и электрика": "both", "Только сварка": "weld",
            "Только электрика": "elec", "Только мелкие работы (муж на час)": "small"}
RADII = [10, 20, 30, 40, 50, 70, 100]
DEFAULT = {"city": "Армавир", "radius": 40, "what": "all"}

# (название, широта, долгота, основа слова для поиска в тексте)
TOWNS = [
    ("Армавир", 44.989, 41.123, "армав"),
    ("Новокубанск", 45.102, 41.049, "новокубан"),
    ("Гулькевичи", 45.360, 40.690, "гулькевич"),
    ("Кропоткин", 45.435, 40.575, "кропоткин"),
    ("Курганинск", 44.886, 40.590, "курганин"),
    ("Лабинск", 44.635, 40.736, "лабинск"),
    ("Усть-Лабинск", 45.215, 39.695, "усть-лабин"),
    ("Отрадная", 44.387, 41.530, "отрадн"),
    ("Невинномысск", 44.633, 41.944, "невинномысс"),
    ("Белореченск", 44.765, 39.875, "белореченс"),
    ("Тбилисская", 45.360, 40.190, "тбилис"),
]


def _kb(rows):
    return {"keyboard": [[{"text": t} for t in row] for row in rows], "resize_keyboard": True}


def load():
    try:
        with open(FILE, "r", encoding="utf-8") as f:
            d = json.load(f)
        if isinstance(d, dict):
            out = dict(DEFAULT)
            out.update({k: d[k] for k in DEFAULT if k in d})
            return out
    except (OSError, ValueError):
        pass
    return dict(DEFAULT)


def save(d):
    tmp = FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(d, f, ensure_ascii=False)
    os.replace(tmp, FILE)


def find_town(text):
    low = (text or "").lower().replace("ё", "е")
    best = None
    for name, _, _, stem in sorted(TOWNS, key=lambda t: -len(t[3])):
        if stem in low:
            best = name
            break
    return best


def _coords(name):
    for n, la, lo, _ in TOWNS:
        if n == name:
            return la, lo
    return None


def dist_km(a, b):
    (la1, lo1), (la2, lo2) = a, b
    p1, p2 = math.radians(la1), math.radians(la2)
    dp, dl = p2 - p1, math.radians(lo2 - lo1)
    h = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 6371 * 2 * math.asin(math.sqrt(h))


def towns(d=None):
    """Города в радиусе: список (название, км от центра), ближние первыми. Центр всегда первый."""
    d = d or load()
    c = _coords(d["city"])
    if not c:
        return [(d["city"], 0)]
    out = []
    for n, la, lo, _ in TOWNS:
        km = dist_km(c, (la, lo))
        if n == d["city"] or km <= d["radius"]:
            out.append((n, round(km)))
    out.sort(key=lambda x: x[1])
    return out


def status_text(d=None):
    d = d or load()
    ts = towns(d)
    cover = ", ".join(f"{n}" + (f" ({km} км)" if km else "") for n, km in ts)
    note = "" if _coords(d["city"]) else "\n⚠️ Этого города нет в моём списке, радиус не посчитать: ищу только в нём."
    return (f"📍 Город: {d['city']}\nРадиус: {d['radius']} км\nИщу: {WHAT[d['what']]}\n"
            f"Охват ({len(ts)}): {cover}{note}")


def set_from_phrase(text):
    """Из фразы «вокруг Новокубанска 30 км» достаёт город и радиус. Возвращает обновлённые настройки или None."""
    low = (text or "").lower()
    town = find_town(low)
    m = re.search(r"(\d{1,3})\s*(км|километр)", low)
    if not town and not m:
        return None
    d = load()
    if town:
        d["city"] = town
    if m:
        d["radius"] = max(1, min(int(m.group(1)), 150))
    save(d)
    return d


_st = None


def handle(text, send, main_kb, known=()):
    global _st
    t = (text or "").strip()
    if t == BTN_REGION:
        _st = {"mode": "menu"}
        return status_text(), _menu_kb()
    if not _st:
        return None
    if t in known or (t.startswith("/") and t != BTN_CANCEL):
        _st = None
        return None
    if t == BTN_CANCEL:
        _st = None
        return "Готово.", main_kb
    if t == BTN_CITY:
        _st = {"mode": "city"}
        return "Напиши город, откуда считать радиус. Например: Армавир, Новокубанск, Курганинск.", _kb([[BTN_CANCEL]])
    if t == BTN_RADIUS:
        _st = {"mode": "radius"}
        return "Выбери радиус кнопкой или напиши число километров (до 150).", \
            _kb([[f"{r} км" for r in RADII[:4]], [f"{r} км" for r in RADII[4:]], [BTN_CANCEL]])
    if t == BTN_WHAT:
        _st = {"mode": "what"}
        return "Что искать?", _kb([[k] for k in WHAT_BTN] + [[BTN_CANCEL]])
    mode = _st["mode"]
    d = load()
    if mode == "city":
        town = find_town(t)
        d["city"] = town or t[:40].strip().title()
        if not d["city"]:
            return "Напиши название города.", _kb([[BTN_CANCEL]])
        save(d)
        _st = {"mode": "menu"}
        return "✅ " + status_text(d), _menu_kb()
    if mode == "radius":
        m = re.match(r"^\s*(\d{1,3})\s*(км)?\s*$", t.lower())
        if not m:
            return "Нужно число, например 40.", _kb([[BTN_CANCEL]])
        d["radius"] = max(1, min(int(m.group(1)), 150))
        save(d)
        _st = {"mode": "menu"}
        return "✅ " + status_text(d), _menu_kb()
    if mode == "what":
        if t not in WHAT_BTN:
            return "Выбери кнопкой.", _kb([[k] for k in WHAT_BTN] + [[BTN_CANCEL]])
        d["what"] = WHAT_BTN[t]
        save(d)
        _st = {"mode": "menu"}
        return "✅ " + status_text(d), _menu_kb()
    if mode == "menu":
        return status_text(d), _menu_kb()
    _st = None
    return None


def _menu_kb():
    return _kb([[BTN_CITY, BTN_RADIUS], [BTN_WHAT], [BTN_CANCEL]])
