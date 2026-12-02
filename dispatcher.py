"""
dispatcher.py — «диспетчер» агента: понимает обычную фразу и запускает нужное действие бота.
Примеры:  «поищи на Окру ноутбук до 20000», «найди заказы на ботов за 3 дня», «заказы на сварку в Армавире»,
          «поднимай в 9:30», «выключи прокси».
Если фраза не про действие, диспетчер ничего не делает, и бот отвечает как обычный ИИ-чат.
Диспетчер только ищет и меняет настройки; ничего не публикует и не отправляет от твоего имени.
"""
import json
import os
import re
import subprocess
import sys
import threading

HERE = os.path.dirname(os.path.abspath(__file__))
FIND_VERBS = ("найд", "най", "ищ", "поищ", "поиск", "покаж", "посмотр", "проверь", "собер", "подбер")
STOP = {"поищи", "найди", "найти", "ищи", "ищу", "покажи", "посмотри", "пожалуйста", "на", "окру", "okru", "мне",
        "в", "объявления", "объявление", "ру", "ru", "там", "а", "и", "все", "всё", "что", "есть", "какие"}
MODE_MODULES = ("okrumenu", "socialmenu", "extramenu", "proxymenu", "regionmenu", "sitecheck")


def _low(text):
    return re.sub(r"\s+", " ", (text or "").lower().replace("ё", "е")).strip()


def mode_active():
    """Если какая-то кнопка ждёт от тебя ответа (время, поиск, прокси...), диспетчер не вмешивается."""
    for mn in MODE_MODULES:
        m = sys.modules.get(mn)
        if not m:
            continue
        for name in ("_st", "_site_wait", "_site_keep"):
            if getattr(m, name, None):
                return True
    return False


def hours_of(low, default=48):
    if re.search(r"за\s+недел|на\s+недел|7\s*дн", low):
        return 168
    if re.search(r"за\s+(сутки|день|24)", low):
        return 24
    m = re.search(r"за\s+(\d{1,3})\s*(час|ч\b|дн|сут|нед)", low)
    if m:
        n, u = int(m.group(1)), m.group(2)
        return min(n * (1 if u.startswith("ч") else 24 if u.startswith(("д", "с")) else 168), 336)
    return default


def okru_query(text):
    toks = [t for t in re.findall(r"[\w\-]+", _low(text)) if t not in STOP]
    return " ".join(toks).strip()


def classify(text):
    """Возвращает (действие, параметры) или None. Только понятные, безопасные действия."""
    low = _low(text)
    if len(low) < 6 or low.startswith("/"):
        return None
    if "прокси" in low:
        if re.search(r"выключ|отключ|убери|не используй", low):
            return "proxy", {"do": "off"}
        if re.search(r"включ|подключ", low):
            return "proxy", {"do": "on"}
        if re.search(r"провер|работает|статус|как", low):
            return "proxy", {"do": "check"}
        return None
    if re.search(r"подним|подъем|подъ[её]м", low) and re.search(r"\b\d{1,2}[:.]\d{2}\b", low):
        return "times", {"text": " ".join(re.findall(r"\b\d{1,2}[:.]\d{2}\b", low))}
    if re.search(r"(выключ|отключ|останов).{0,15}(подъем|подъ[её]м|автоподним)|не поднимай", low):
        return "times", {"off": True}
    if (re.search(r"заказ|заказчик|клиент|работ", low) and not re.search(r"сварк|электрик", low)
            and re.search(r"(?<![а-я])бот|агент|(?<![а-я])ии(?![а-я])|нейро", low)):
        return "bots_feed", {"hours": hours_of(low, 168)}
    if re.search(r"(?<![а-я])(район|радиус|вокруг|в радиусе)", low) and re.search(r"\d{1,3}\s*(км|километр)", low) \
            and not re.search(r"заказ|найд|ищи|поищи", low):
        return "region", {"text": text}
    if re.search(r"собер|обнов|найд|состав", low) and re.search(r"канал|чат", low) and re.search(r"армавир|город|район", low):
        return "channels", {}
    if re.search(r"сварк|электрик|армавир|муж на час|мужа на час|мелк\w+ (работ|ремонт)|подработк|полк[уиа]|кран|сантех",
                 low) and re.search(r"заказ|работ|клиент|заявк|найд|ищи|поищи", low):
        return "city_feed", {"hours": hours_of(low, 72), "text": text}
    if re.search(r"окру|okru", low) and re.search("|".join(FIND_VERBS), low):
        q = okru_query(text)
        return ("okru", {"query": q}) if q else None
    if re.search(r"заказ|заказчик|клиент|на какие работ|какая работа|где работа", low):
        return "ask_orders", {}
    return None


def ai_classify(text):
    """Если правила не поняли, а фраза похожа на команду: просим ИИ выбрать действие из белого списка."""
    low = _low(text)
    if not re.search("|".join(FIND_VERBS), low.split(" ")[0] if low else ""):
        return None
    bc = sys.modules.get("bot_core")
    ask = getattr(bc, "ask_ai_once", None)
    if not ask:
        return None
    prompt = ("Выбери действие для команды пользователя. Действия: okru (поиск объявлений на okru.ru, параметр query), "
              "bots_feed (заказы на Telegram-ботов и ИИ-агентов, параметр hours), city_feed (заказы на сварку и электрику "
              "в Армавире, параметр hours), none (ничего из этого). Ответь ТОЛЬКО JSON, например "
              '{"action":"okru","query":"велосипед до 5000"} или {"action":"none"}.\n\nКоманда: ' + text[:300])
    try:
        ans = ask(prompt) or ""
        m = re.search(r"\{.*\}", ans, re.S)
        d = json.loads(m.group(0)) if m else {}
    except Exception:
        return None
    act = d.get("action")
    if act == "okru" and str(d.get("query") or "").strip():
        return "okru", {"query": str(d["query"]).strip()[:120]}
    if act in ("bots_feed", "city_feed"):
        try:
            h = int(d.get("hours") or (168 if act == "bots_feed" else 72))
        except (TypeError, ValueError):
            h = 48
        return act, {"hours": max(1, min(h, 336))}
    return None


def _have_channels():
    import glob
    return bool(glob.glob(os.path.join(HERE, "state", "channels_2*.csv")) or
                glob.glob(os.path.expanduser("~/channels_2*.csv")))


def _spawn(script, arg=None):
    path = os.path.join(HERE, script)
    if not os.path.exists(path):
        return False
    subprocess.Popen([sys.executable, path] + ([str(arg)] if arg else []), cwd=HERE,
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return True


def run(action, p, send):
    """Выполняет действие. Возвращает короткий ответ для пользователя."""
    if action == "okru":
        import okrusearch

        def job():
            try:
                for m in okrusearch.search(p["query"]):
                    send(m)
            except Exception as e:
                send(f"⚠️ Поиск на Окру не удался ({type(e).__name__}).")
        threading.Thread(target=job, daemon=True).start()
        return f"🔎 Понял: ищу на Окру «{p['query']}». Результаты придут сообщениями через 1–2 минуты."
    if action == "bots_feed":
        if not _spawn("bots_feed.py", p["hours"]):
            return "Не нашёл bots_feed.py в боте."
        return f"🤖 Понял: ищу заказы на ботов и ИИ-агентов за {p['hours']} ч. Результаты придут сообщениями."
    if action == "ask_orders":
        return ("Уточни, какие заказы искать. Напиши, например:\n"
                "• «заказы на ботов за 3 дня»\n"
                "• «заказы на сварку и электрику» (по твоему району, смотри «📍 Мой район»)\n"
                "• «найди на Окру велосипед до 5000»")
    if action == "region":
        import regionmenu
        d = regionmenu.set_from_phrase(p["text"])
        if not d:
            return None
        return "✅ Понял. " + regionmenu.status_text(d)
    if action == "channels":
        if not _spawn("channels.py"):
            return "Не нашёл channels.py в боте."
        return "📚 Понял: собираю список городских каналов Армавира, это 3–6 минут. Пришлю таблицу и топ-10."
    if action == "city_feed":
        if re.search(r"\d{1,3}\s*(км|километр)", p.get("text", "").lower()) or "вокруг" in p.get("text", "").lower():
            try:
                import regionmenu
                regionmenu.set_from_phrase(p["text"])
            except Exception:
                pass
        if not os.path.exists(os.path.join(HERE, "city_feed.py")):
            return "Не нашёл city_feed.py в боте."
        if _have_channels():
            _spawn("city_feed.py", p.get("hours", 72))
            return "🛠 Понял: ищу заказы рядом с тобой (сварка, электрика, мелкие работы). Результаты придут сообщениями."

        def chain():      # списка каналов ещё нет: сначала собираем, потом ищем заказы
            try:
                subprocess.run([sys.executable, os.path.join(HERE, "channels.py")], cwd=HERE, timeout=900,
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            except Exception:
                pass
            _spawn("city_feed.py", p.get("hours", 72))
        threading.Thread(target=chain, daemon=True).start()
        return ("🛠 Понял. Списка городских каналов ещё нет, сначала соберу его (3–6 минут), потом найду заказы "
                "на сварку и электрику. Всё придёт сообщениями.")
    if action == "times":
        import extramenu
        if p.get("off"):
            extramenu.set_times(extramenu.load()["times"], enabled=False)
            return "⏸ Подъём по времени выключен. Включить: напиши, например, «поднимай в 9:30»."
        times = extramenu.parse_times(p["text"])
        if not times:
            return "Не понял время. Пример: «поднимай в 9:30»."
        extramenu.set_times(times, enabled=True)
        return "⏰ Понял: буду поднимать каждый день в " + ", ".join(times) + " по Москве (сдвиг до 7 минут)."
    if action == "proxy":
        import proxymenu
        d = proxymenu.load()
        if not d["url"]:
            return "Прокси не задан. Задай его кнопкой «🌐 Прокси»."
        if p["do"] in ("on", "off"):
            d["enabled"] = p["do"] == "on"
            proxymenu.save(d)
            return proxymenu.status_text()
        threading.Thread(target=lambda: send(proxymenu.check(d["url"])), daemon=True).start()
        return proxymenu.status_text() + "\n🧪 Проверяю, подожди до минуты."
    return None


BTN_AGENT = "🧠 Агент"
BTN_BACK = "⬅️ В меню"
BTN_A_BOTS = "🤖 Заказы на ботов (мир)"
BTN_A_NEAR = "🛠 Работа рядом"
STATE_FILE = os.path.join(HERE, "state", "agent_mode.json")
AGENT_HELP = ("🧠 Режим агента. Пиши мне задачу обычными словами, я сам найду и отберу:\n"
              "• «найди заказы на ботов и ИИ-агентов» (весь мир, на русском и английском, с переводом)\n"
              "• «найди работу рядом» (сварка, электрика, мелкие работы, твой район)\n"
              "• «найди на Окру велосипед до 5000»\n"
              "• «вокруг Новокубанска 30 км» (поменять район)\n"
              "Вернуться к обычному боту: «⬅️ В меню».")


def _kb(rows):
    return {"keyboard": [[{"text": t} for t in row] for row in rows], "resize_keyboard": True}


AGENT_KB = _kb([[BTN_A_BOTS, BTN_A_NEAR], [BTN_BACK]])


def agent_on():
    try:
        with open(STATE_FILE, "r", encoding="utf-8") as f:
            return bool(json.load(f).get("on"))
    except (OSError, ValueError):
        return False


def set_agent(v):
    try:
        os.makedirs(os.path.dirname(STATE_FILE), exist_ok=True)
        with open(STATE_FILE, "w", encoding="utf-8") as f:
            json.dump({"on": bool(v)}, f)
    except OSError:
        pass


def _main_buttons():
    """Подписи кнопок главного меню бота (чтобы нажатие любой из них выводило из режима агента)."""
    out = set()
    try:
        kb = sys.modules["myprofile"].MAIN_KB
        rows = kb.get("keyboard", []) if isinstance(kb, dict) else kb
        for row in rows:
            for b in row:
                out.add(b.get("text") if isinstance(b, dict) else str(b))
    except Exception:
        pass
    return out


def _send_kb(text, kb, chat_id):
    import requests
    token = getattr(sys.modules.get("bot_core"), "TG_TOKEN", "")
    requests.post(f"https://api.telegram.org/bot{token}/sendMessage",
                  data={"chat_id": chat_id, "text": text[:4000], "reply_markup": json.dumps(kb)}, timeout=30)


def _main_kb():
    try:
        return sys.modules["okrumenu"]._main_kb()
    except Exception:
        kb = getattr(sys.modules.get("myprofile"), "MAIN_KB", None)
        return kb if isinstance(kb, dict) else None


def handle_text(text, chat_id, send):
    """Возвращает True, если сообщение обработано агентом. Агент работает только в режиме «🧠 Агент»:
    так обычный бот (кнопки, объявления) и агент не путаются."""
    t = (text or "").strip()
    if t == BTN_AGENT:
        set_agent(True)
        _send_kb(AGENT_HELP, AGENT_KB, chat_id)
        return True
    if not agent_on():
        return False
    if t == BTN_BACK:
        set_agent(False)
        _send_kb("Вернулся в меню бота.", _main_kb() or {"remove_keyboard": True}, chat_id)
        return True
    if t.startswith("/") or t in _main_buttons():
        set_agent(False)               # нажата кнопка обычного бота: агент уступает ему
        return False
    if mode_active():
        return False
    if t == BTN_A_BOTS:
        found = ("bots_feed", {"hours": 168})
    elif t == BTN_A_NEAR:
        found = ("city_feed", {"hours": 72, "text": ""})
    else:
        found = classify(t) or ai_classify(t)
    if not found or found[0] == "ask_orders":
        send(AGENT_HELP if not found else (run(found[0], found[1], send) or AGENT_HELP))
        return True
    reply = run(found[0], found[1], send)
    send(reply or AGENT_HELP)
    return True
