# myprofile.py - кнопки меню и «Мой профиль».
# Данные и ключи хранятся в файле profile.json рядом с ботом (только на твоём телефоне).
# Из других файлов бота их можно брать так:
#     import myprofile
#     myprofile.get("phone")          # телефон, почта ("email"), ФИО ("fio")
#     myprofile.get_token("avito")    # ключ/токен по названию
import json
import os

FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "profile.json")

BTN_UP = "⬆️ Поднять"
BTN_SCAN = "🔎 Поиск заказов"
BTN_PROFILE = "👤 Мой профиль"
BTN_FILL = "✏️ Заполнить данные"
BTN_ADDKEY = "🔑 Добавить ключ"
BTN_DELKEY = "🗑 Удалить ключ"
BTN_BACK = "⬅️ Назад"
BTN_CANCEL = "✖️ Отмена"


def _kb(rows):
    return {"keyboard": [[{"text": t} for t in row] for row in rows], "resize_keyboard": True}


MAIN_KB = _kb([[BTN_UP, BTN_SCAN], ["🛠 Заказы в чатах Армавира", "🤖 Заказчики на ботов"], ["🌐 Окру", BTN_PROFILE], ["📈 Проверка сайта"], ["📣 Соцсети"], ["⏰ Время подъёма", "🔎 Поиск на Окру"]])
PROFILE_KB = _kb([[BTN_FILL], [BTN_ADDKEY, BTN_DELKEY], [BTN_BACK]])
CANCEL_KB = _kb([[BTN_CANCEL]])

FIELDS = [("fio", "Фамилия Имя Отчество"), ("email", "Почта"), ("phone", "Номер телефона")]

_st = None  # текущий диалог (что сейчас спрашиваем)


def load():
    try:
        with open(FILE, "r", encoding="utf-8") as f:
            d = json.load(f)
    except (OSError, ValueError):
        d = {}
    if not isinstance(d, dict):
        d = {}
    if not isinstance(d.get("tokens"), dict):
        d["tokens"] = {}
    return d


def save(d):
    tmp = FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(d, f, ensure_ascii=False, indent=2)
    try:
        os.chmod(tmp, 0o600)  # читать файл может только владелец
    except OSError:
        pass
    os.replace(tmp, FILE)


def get(field, default=""):
    return load().get(field, default)


def get_token(name, default=""):
    return load()["tokens"].get(str(name).lower().strip(), default)


def _mask(v):
    v = str(v)
    if len(v) <= 8:
        return "•" * len(v)
    return v[:3] + "…" + v[-3:]


def show_text():
    d = load()
    lines = ["👤 Мой профиль"]
    for key, label in FIELDS:
        lines.append(f"{label}: {d.get(key) or '— не заполнено'}")
    lines.append("")
    if d["tokens"]:
        lines.append("🔑 Ключи и токены:")
        for name, val in d["tokens"].items():
            lines.append(f"• {name}: {_mask(val)}")
    else:
        lines.append("🔑 Ключей пока нет.")
    return "\n".join(lines)


def _ask(i):
    return f"{FIELDS[i][1]}?\n(напиши «-», чтобы пропустить)"


def handle(text):
    """Возвращает (ответ, клавиатура, удалить_ли_сообщение_пользователя) или None, если это не про профиль."""
    global _st
    t = (text or "").strip()

    # кнопки основного меню и любые команды отменяют начатый диалог
    if t in (BTN_UP, BTN_SCAN) or t.startswith("/"):
        _st = None
        if t in ("/profile", "/профиль"):
            return show_text(), PROFILE_KB, False
        return None
    if t == BTN_BACK:
        _st = None
        return "Главное меню.", MAIN_KB, False
    if t in (BTN_PROFILE, BTN_CANCEL):
        _st = None
        return show_text(), PROFILE_KB, False
    if t == BTN_FILL:
        _st = {"mode": "fill", "i": 0}
        return _ask(0), CANCEL_KB, False
    if t == BTN_ADDKEY:
        _st = {"mode": "key_name"}
        return "Как назвать ключ? Например: gemini, openrouter, avito, okru", CANCEL_KB, False
    if t == BTN_DELKEY:
        tokens = load()["tokens"]
        if not tokens:
            _st = None
            return "Ключей нет, удалять нечего.", PROFILE_KB, False
        _st = {"mode": "del"}
        return "Какой ключ удалить? Напиши название:\n" + "\n".join(f"• {n}" for n in tokens), CANCEL_KB, False

    if not _st:
        return None
    mode = _st["mode"]

    if mode == "fill":
        i = _st["i"]
        if t != "-":
            d = load()
            d[FIELDS[i][0]] = t
            save(d)
        i += 1
        if i < len(FIELDS):
            _st["i"] = i
            return _ask(i), CANCEL_KB, False
        _st = None
        return "✅ Сохранено.\n\n" + show_text(), PROFILE_KB, False

    if mode == "key_name":
        name = t.lower()
        if not name or len(name) > 30:
            return "Название должно быть коротким (до 30 символов). Попробуй ещё раз.", CANCEL_KB, False
        _st = {"mode": "key_val", "name": name}
        return f"Теперь пришли сам ключ для «{name}». Я удалю это сообщение из чата.", CANCEL_KB, False

    if mode == "key_val":
        name = _st["name"]
        d = load()
        d["tokens"][name] = t
        save(d)
        _st = None
        return f"✅ Ключ «{name}» сохранён: {_mask(t)}", PROFILE_KB, True

    if mode == "del":
        name = t.lower()
        _st = None
        d = load()
        if name in d["tokens"]:
            del d["tokens"][name]
            save(d)
            return f"🗑 Ключ «{name}» удалён.", PROFILE_KB, False
        return f"Ключа «{name}» нет.", PROFILE_KB, False

    _st = None
    return None
