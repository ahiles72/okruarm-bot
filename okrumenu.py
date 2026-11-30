"""
okrumenu.py — кнопка «🌐 Окру» в боте: список твоих объявлений и создание нового.

  📋 Мои объявления   — номера, рубрика, начало текста, дата и ссылка (читается с публичной страницы, бесплатно)
  ➕ Создать объявление — бот спрашивает рубрику, текст и телефон, показывает предпросмотр и ТОЛЬКО ПОСЛЕ
                          твоего «✅ Опубликовать» отправляет облачный браузер (Browser Use Cloud) размещать его.
  ⬆️ Поднять          — как команда «подними».

Публикация стоит несколько десятков центов из бесплатных кредитов облачного браузера.
"""
import html as _html
import re
import threading
import time

import requests

import cloudbump as cb

BTN_OKRU = "🌐 Окру"
BTN_LIST = "📋 Мои объявления"
BTN_NEW = "➕ Создать объявление"
BTN_UP = "⬆️ Поднять"
BTN_SCAN = "🔎 Поиск заказов"
BTN_PROFILE = "👤 Мой профиль"
BTN_MENU = "🏠 В меню"
BTN_CANCEL = "✖️ Отмена"
BTN_GO = "✅ Опубликовать"
BTN_SAME_PHONE = "📞 Как на сайте"
BTN_NO_PRICE = "💬 Без цены"
BTN_PHOTOS_DONE = "✅ Фото готово"
BTN_NO_PHOTO = "⏭ Без фото"
MAX_PHOTOS = 5
DEFAULT_CATEGORY = "Услуги > Отделка ремонт стройка"
SECOND_CATEGORY = "Услуги > Работы на участке"
MAX_TEXT = 1000     # лимит сайта okru.ru на текст объявления
MIN_TEXT = 30
MIN_GAP_POST = 120   # не чаще одной публикации в 2 минуты (защита от двойного нажатия)

UA = {"User-Agent": "Mozilla/5.0 (Linux; Android 13; SM-A525F) AppleWebKit/537.36 "
                    "(KHTML, like Gecko) Chrome/124.0.0.0 Mobile Safari/537.36"}


def _kb(rows):
    return {"keyboard": [[{"text": t} for t in row] for row in rows], "resize_keyboard": True}


OKRU_KB = _kb([[BTN_LIST, BTN_NEW], [BTN_UP], [BTN_MENU]])
CANCEL_KB = _kb([[BTN_CANCEL]])
CAT_KB = _kb([[DEFAULT_CATEGORY], [SECOND_CATEGORY], [BTN_CANCEL]])
PHONE_KB = _kb([[BTN_SAME_PHONE], [BTN_CANCEL]])
PRICE_KB = _kb([[BTN_NO_PRICE], [BTN_CANCEL]])
PHOTO_KB = _kb([[BTN_PHOTOS_DONE], [BTN_NO_PHOTO], [BTN_CANCEL]])
CONFIRM_KB = _kb([[BTN_GO], [BTN_CANCEL]])

_st = None
_last_post = 0.0
_post_lock = threading.Lock()


def _main_kb():
    try:
        import myprofile
        return myprofile.MAIN_KB
    except Exception:
        return _kb([[BTN_UP, BTN_SCAN], [BTN_PROFILE]])


# ======================= СПИСОК ОБЪЯВЛЕНИЙ =======================
def _strip(s):
    return re.sub(r"\s+", " ", _html.unescape(re.sub(r"<[^>]+>", " ", s))).strip()


def parse_ads(page_html):
    """Объявления со страницы «Объявления пользователя»: [{'id','cat','text','date','url'}]."""
    ads = []
    ids = list(dict.fromkeys(re.findall(r"Постоянный номер объявления\"[^>]*>\s*№\s*(\d{5,})", page_html)))
    if not ids:
        ids = list(dict.fromkeys(re.findall(r"№\s*(\d{5,})", page_html)))
    for ad_id in ids:
        i = page_html.find(ad_id)
        chunk = page_html[max(0, i - 400): i + 400]
        url = ""
        m = re.search(r'href="([^"]*/predlagau/%s)"' % ad_id, page_html)
        if m:
            url = m.group(1)
        cat = ""
        m = re.search(r"№\s*%s\s*</span>\s*</a>\s*<a[^>]*>(.*?)</a>" % ad_id, chunk, re.S)
        if m:
            cat = _strip(m.group(1))
        text = ""
        m = re.search(r'<p[^>]*id="onlytext%s"[^>]*>(.*?)</p>' % ad_id, page_html, re.S)
        if m:
            text = _strip(m.group(1))
        date = ""
        if m:
            d = re.search(r'title="Дата"[^>]*>(.*?)</li>', page_html[m.end(): m.end() + 3000], re.S)
            if d:
                date = _strip(d.group(1))
        ads.append({"id": ad_id, "cat": cat, "text": text, "date": date, "url": url})
    return ads


def fetch_ads():
    base = cb._cfg("OKRU_USER_PAGE") or cb.DEFAULT_USER_PAGE
    out, seen = [], set()
    for page in range(1, 4):
        url = base if page == 1 else f"{base}{'&' if '?' in base else '?'}str={page}"
        r = requests.get(url, headers=UA, timeout=25)
        r.raise_for_status()
        new = [a for a in parse_ads(r.text) if a["id"] not in seen]
        if not new:
            break
        for a in new:
            seen.add(a["id"])
        out += new
        time.sleep(1.5)
    return out


def list_text():
    try:
        ads = fetch_ads()
    except requests.exceptions.RequestException as e:
        return f"⚠️ Не получилось открыть страницу объявлений ({type(e).__name__}). Проверь VPN и повтори."
    if not ads:
        return "На странице твоих объявлений ничего не нашёл. Возможно, сайт поменял вид страницы."
    lines = [f"📋 Мои объявления: {len(ads)}", ""]
    for a in ads:
        head = f"№{a['id']}"
        if a["cat"]:
            head += f" · {a['cat']}"
        if a["date"]:
            head += f" · {a['date']}"
        lines.append(head)
        if a["text"]:
            lines.append(a["text"][:110] + ("…" if len(a["text"]) > 110 else ""))
        if a["url"]:
            lines.append(a["url"])
        lines.append("")
    return "\n".join(lines).strip()


# ======================= СОЗДАНИЕ ОБЪЯВЛЕНИЯ =======================
def build_post_task(category, text, phone):
    phone_line = (f"Phone: put {phone} in the phone field if there is one."
                  if phone else "Phone: leave the phone field as the site pre-filled it (or empty).")
    return (
        "You operate the Russian classifieds site okru.ru. Follow these steps exactly.\n"
        "1. Open https://okru.ru/loginpage?page=my . Type the secret okru_login into the \"Логин\" field and the "
        "secret okru_password into the \"Пароль\" field, press the login button, and confirm you are logged in.\n"
        "2. Start a new ad: use the \"Добавить объявление\" button (the \"+\" button in the page header or an "
        "\"Добавить\" link).\n"
        f"3. Choose the section/category that matches: \"{category}\". If a type such as \"Предлагаю\" is asked, "
        "choose the one that matches the category wording.\n"
        "4. Enter the ad text EXACTLY as given between the markers, without changing, translating or shortening "
        "it. If there is a separate title field, use the first line (or first sentence) as the title and the rest "
        "as the body.\n"
        "<<<TEXT\n" + text + "\nTEXT>>>\n"
        f"5. {phone_line}\n"
        "6. Do not attach photos. Press the publish/submit button ONCE. Never press it a second time.\n"
        "7. If a captcha, a rules or offence warning, or a validation error appears, do NOT try to work around it: "
        "stop and report exactly what the page said.\n"
        "8. Do not touch, edit, delete or raise any other ads.\n"
        "9. Final answer in Russian, 2-4 short lines: was the ad published or sent to moderation, its number "
        "(№...) and link if visible, or the exact error text."
    )


def run_post(category, text, phone, sleep=time.sleep):
    """Отправляет задачу облачному браузеру и возвращает текст отчёта."""
    global _last_post
    if not cb.enabled():
        return "⚠️ В config.py нет BROWSER_USE_KEY: без облачного браузера объявление не разместить."
    login, password = cb._cfg("OKRU_LOGIN", "OKRUU_LOGIN"), cb._cfg("OKRU_PASSWORD", "OKRUU_PASSWORD")
    if not login or not password:
        return "⚠️ В config.py нет логина и пароля okru.ru (python setup_okru.py)."
    if time.time() - _last_post < MIN_GAP_POST:
        return "Объявление только что отправлялось на публикацию. Подожди пару минут, чтобы не вышло дубля."
    if not _post_lock.acquire(blocking=False):
        return "Публикация уже идёт, подожди немного."
    try:
        _last_post = time.time()   # защита от повторного нажатия ставится до отправки
        body = {
            "task": build_post_task(category, text, phone),
            "secretBindings": [
                {"alias": "okru_login", "source": {"type": "inline", "value": login}, "allowedDomains": ["okru.ru"]},
                {"alias": "okru_password", "source": {"type": "inline", "value": password}, "allowedDomains": ["okru.ru"]},
            ],
        }
        try:
            r = requests.post(f"{cb.API}/runs", json=body, headers=cb._headers(), timeout=40)
        except requests.exceptions.RequestException as e:
            _last_post = 0.0
            return f"⚠️ Нет связи с облачным браузером ({type(e).__name__}). Объявление не отправлено."
        if r.status_code >= 400:
            _last_post = 0.0
            return "⚠️ Не удалось запустить облачный браузер: " + cb._explain_http(r) + "\nОбъявление не отправлено."
        run_id = (r.json() or {}).get("id")
        if not run_id:
            return "⚠️ Сервис не вернул номер задачи: " + r.text[:200]

        status, waited = "", 0
        while waited < 600:
            sleep(6)
            waited += 6
            try:
                sr = requests.get(f"{cb.API}/runs/{run_id}/status", headers=cb._headers(), timeout=30)
            except requests.exceptions.RequestException:
                continue
            if sr.status_code == 429:
                sleep(6)
                continue
            if sr.status_code >= 400:
                return "⚠️ Не удалось узнать статус публикации: " + cb._explain_http(sr) + \
                       "\nПроверь свои объявления кнопкой «Мои объявления», возможно, оно уже размещено."
            status = (sr.json() or {}).get("status", "")
            if status in ("completed", "failed", "cancelled"):
                break
        else:
            return ("⏳ Облачный браузер всё ещё работает. Не отправляй объявление повторно: через несколько минут "
                    "нажми «Мои объявления» и проверь, появилось ли оно.")
        try:
            full = requests.get(f"{cb.API}/runs/{run_id}", headers=cb._headers(), timeout=30).json() or {}
        except (requests.exceptions.RequestException, ValueError):
            full = {}
        result = str(full.get("result") or full.get("output") or "").strip()
        for secret in (password,):
            if secret and len(secret) > 3:
                result = result.replace(secret, "<secret>")
        cost = full.get("totalCostUsd")
        cost_txt = f"\n(стоило ≈ ${float(cost):.3f})" if isinstance(cost, (int, float)) else ""
        if status != "completed":
            return f"⚠️ Облачный браузер не справился ({status}): {str(full.get('error') or '')[:300]}\n" \
                   "Проверь кнопкой «Мои объявления», не появилось ли оно." + cost_txt
        return "➕ Результат публикации:\n" + (result[:1500] or "ответ пустой, проверь «Мои объявления»") + \
               "\nПроверь итог кнопкой «📋 Мои объявления»." + cost_txt
    finally:
        _post_lock.release()


def _post_async(send, category, text, phone, price="", photos=None):
    def job():
        try:
            send(run_post(category, text, phone, price, photos))
        except Exception as e:
            print(f"[okrumenu] ошибка публикации: {type(e).__name__}: {e}")
            send("⚠️ Публикация завершилась с ошибкой, подробности в окне Termux. Проверь «Мои объявления».")
    threading.Thread(target=job, daemon=True).start()


def _preview(st):
    phone = st.get("phone") or "как указано в твоём кабинете на сайте"
    return ("🔎 Проверь объявление:\n\n"
            f"Рубрика: {st['cat']}\n"
            f"Стоимость: {(st.get('price') + ' р.') if st.get('price') else 'не указана'}\n"
            f"Телефон: {phone}\n"
            f"Фото: {len(st.get('photos') or [])} шт.\n\n"
            f"{st['text']}\n\n"
            "Публикация идёт через бесплатный браузер на GitHub, итог придёт сюда через 2–4 минуты. "
            "Нажми «✅ Опубликовать» или «✖️ Отмена».")


# ======================= ОБРАБОТКА СООБЩЕНИЙ =======================
def handle(text, send):
    """Возвращает (ответ, клавиатура) или None, если сообщение не про меню «Окру».
    send(text) нужен для долгой публикации: итог придёт отдельным сообщением."""
    global _st
    t = (text or "").strip()

    # кнопки основного меню и любые команды отменяют начатое создание объявления
    if t in (BTN_UP, BTN_SCAN, BTN_PROFILE) or t.startswith("/"):
        _st = None
        return None
    if t == BTN_MENU:
        _st = None
        return "Главное меню.", _main_kb()
    if t == BTN_OKRU:
        _st = None
        return "🌐 Окру: что делаем?", OKRU_KB
    if t == BTN_CANCEL:
        _st = None
        return "Отменено.", OKRU_KB
    if t == BTN_LIST:
        _st = None
        return list_text(), OKRU_KB
    if t == BTN_NEW:
        _st = {"mode": "cat"}
        return ("В какую рубрику размещаем? Выбери кнопкой или напиши в виде «Раздел > Подкатегория» так, как "
                "они называются на сайте (например: «Услуги > Отделка ремонт стройка»)."), CAT_KB

    if not _st:
        return None
    mode = _st["mode"]

    if mode == "cat":
        if not t or len(t) > 120:
            return "Название рубрики слишком длинное или пустое. Выбери кнопкой или напиши короче.", CAT_KB
        _st = {"mode": "text", "cat": t}
        return ("Пришли текст объявления одним сообщением (заголовок и описание, как хочешь, чтобы оно "
                "выглядело). Фото не нужны."), CANCEL_KB

    if mode == "text":
        if len(t) < MIN_TEXT:
            return f"Слишком коротко (меньше {MIN_TEXT} символов). Пришли полный текст объявления.", CANCEL_KB
        if len(t) > MAX_TEXT:
            return f"Слишком длинно (больше {MAX_TEXT} символов). Сократи и пришли ещё раз.", CANCEL_KB
        _st = {"mode": "price", "cat": _st["cat"], "text": t}
        return ("Стоимость в рублях? Напиши число (например 1500) или нажми «💬 Без цены»."), PRICE_KB

    if mode == "price":
        if t == BTN_NO_PRICE:
            price = ""
        else:
            price = re.sub(r"\D", "", t)
            if not price or len(price) > 9 or not re.fullmatch(r"[\d\s.,рР₽руб]+", t):
                return "Напиши цену цифрами (например 1500) или нажми «💬 Без цены».", PRICE_KB
        _st = {"mode": "phone", "cat": _st["cat"], "text": _st["text"], "price": price}
        return ("Телефон для этого объявления? Напиши номер или нажми «📞 Как на сайте», тогда останется тот, "
                "что указан в твоём кабинете."), PHONE_KB

    if mode == "phone":
        phone = "" if t == BTN_SAME_PHONE else t[:30]
        if phone and not re.fullmatch(r"[+\d][\d\s()\-]{5,}", phone):
            return "Не похоже на номер телефона. Напиши цифрами (например, 0000000000) или нажми «📞 Как на сайте».", PHONE_KB
        _st = {"mode": "photos", "cat": _st["cat"], "text": _st["text"], "price": _st.get("price", ""),
               "phone": phone, "photos": []}
        return (f"Пришли фото из галереи (до {MAX_PHOTOS} штук), по одному или сразу несколькими. Когда закончишь, "
                "нажми «✅ Фото готово». Если фото не нужны, нажми «⏭ Без фото»."), PHOTO_KB

    if mode == "photos":
        if t == BTN_NO_PHOTO:
            _st["photos"] = []
        elif t != BTN_PHOTOS_DONE:
            return "Пришли фото (картинкой) или нажми «✅ Фото готово» / «⏭ Без фото».", PHOTO_KB
        _st["mode"] = "confirm"
        return _preview(_st), CONFIRM_KB

    if mode == "confirm":
        if t == BTN_GO:
            data, _st = _st, None
            _post_async(send, data["cat"], data["text"], data["phone"], data.get("price", ""), data.get("photos", []))
            return "⏳ Отправляю объявление бесплатному браузеру на GitHub. Итог придёт сюда через 2–4 минуты. Повторно не нажимай.", OKRU_KB
        return "Нажми «✅ Опубликовать» или «✖️ Отмена».", CONFIRM_KB

    _st = None
    return None


# --- free-github override ---
def run_post(category, text, phone, price="", photos=None, sleep=time.sleep):
    """Создание объявления через бесплатный браузер на GitHub (см. cloudbump.py)."""
    return cb.post(category, text, phone, price, photos)


def handle_photo(msg, send):
    """Фото, присланное боту во время создания объявления. Возвращает (ответ, клавиатура) или None."""
    global _st
    if not _st or _st.get("mode") != "photos":
        return None
    fid = None
    if msg.get("photo"):
        fid = msg["photo"][-1].get("file_id")          # последний размер = самый большой
    elif (msg.get("document") or {}).get("mime_type", "").startswith("image/"):
        fid = msg["document"].get("file_id")
    if not fid:
        return "Пришли именно картинку (фото из галереи).", PHOTO_KB
    ph = _st.setdefault("photos", [])
    if len(ph) >= MAX_PHOTOS:
        return f"Уже {MAX_PHOTOS} фото, больше не беру. Нажми «✅ Фото готово».", PHOTO_KB
    if fid not in ph:
        ph.append(fid)
    return f"📷 Принял фото {len(ph)} из {MAX_PHOTOS}. Пришли ещё или нажми «✅ Фото готово».", PHOTO_KB


# --- tgfeed override ---
BTN_CITY = "🛠 Заказы в чатах Армавира"
BTN_FREE = "🤖 Заказчики на ботов"
_orig_handle_tgfeed = handle


def _spawn_feed(script, arg=None):
    import os
    import subprocess
    import sys as _sys
    here = os.path.dirname(os.path.abspath(__file__))
    path = os.path.join(here, script)
    if not os.path.exists(path):
        return False
    cmd = [_sys.executable, path] + ([arg] if arg else [])
    subprocess.Popen(cmd, cwd=here, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return True


def handle(text, send):
    global _st
    t = (text or "").strip()
    if t == BTN_CITY or t == BTN_FREE:
        _st = None
        script = "city_feed.py" if t == BTN_CITY else "bots_feed.py"
        if not _spawn_feed(script):
            return "Не нашёл файл " + script + " рядом с ботом. Скопируй его в домашнюю папку.", _main_kb()
        return "⏳ Ищу. Результаты придут сюда сообщениями через 1–2 минуты.", _main_kb()
    return _orig_handle_tgfeed(text, send)


# --- sitecheck override ---
BTN_SITE = "📈 Проверка сайта"
_orig_handle_site = handle
_site_wait = False


def _site_job(url, send):
    try:
        import sitecheck
        _, out = sitecheck.check(url)
        sitecheck.send(out)
    except Exception as e:
        send("❌ Проверка сайта не удалась: " + type(e).__name__)


def handle(text, send):
    global _site_wait, _st
    t = (text or "").strip()
    if t == BTN_SITE:
        _st = None
        _site_wait = True
        return "Вставь ссылку или адрес сайта (например: okru.ru).", _kb([[BTN_CANCEL]])
    if _site_wait:
        if t == BTN_CANCEL:
            _site_wait = False
            return "Отменено.", _main_kb()
        known = {globals().get(n) for n in ("BTN_UP", "BTN_SCAN", "BTN_PROFILE", "BTN_OKRU", "BTN_MENU",
                                             "BTN_CITY", "BTN_FREE")}
        if t in known or t.startswith("/"):
            _site_wait = False
        else:
            try:
                import sitecheck
            except Exception:
                _site_wait = False
                return "Не нашёл файл sitecheck.py рядом с ботом. Скопируй его в домашнюю папку.", _main_kb()
            d = sitecheck.clean_domain(t)
            if not sitecheck.valid_domain(d):
                return "Это не похоже на адрес сайта. Пример: okru.ru. Или нажми «✖️ Отмена».", _kb([[BTN_CANCEL]])
            _site_wait = False
            import threading
            threading.Thread(target=_site_job, args=(t, send), daemon=True).start()
            return "⏳ Проверяю " + d + ". Таблица придёт сообщением через несколько секунд.", _main_kb()
    return _orig_handle_site(text, send)


# --- sitecheck2 override ---
_orig_handle_site2 = handle
_site_keep = False


def handle(text, send):
    global _site_keep, _site_wait, _st
    t = (text or "").strip()
    if t == BTN_SITE:
        _site_keep = True
        return _orig_handle_site2(text, send)
    low = t.lower()
    is_url = (" " not in t) and (low.startswith("http://") or low.startswith("https://") or low.startswith("www."))
    if _site_keep and t == BTN_CANCEL:
        _site_keep = False
        _site_wait = False
        return "Отменено.", _main_kb()
    if _site_keep:
        known = {globals().get(n) for n in ("BTN_UP", "BTN_SCAN", "BTN_PROFILE", "BTN_OKRU", "BTN_MENU",
                                             "BTN_CITY", "BTN_FREE")}
        if t in known or t.startswith("/"):
            _site_keep = False
    if is_url or (_site_keep and t):
        try:
            import sitecheck
        except Exception:
            return "Не нашёл файл sitecheck.py рядом с ботом. Скопируй его в домашнюю папку.", _main_kb()
        d = sitecheck.clean_domain(t)
        if sitecheck.valid_domain(d) and " " not in t:
            _st = None
            _site_wait = False
            _site_keep = True
            import threading
            threading.Thread(target=_site_job, args=(t, send), daemon=True).start()
            return ("⏳ Проверяю " + d + ". Таблица придёт сообщением. Можешь сразу прислать следующий адрес "
                    "или нажать другую кнопку."), _main_kb()
        if _site_keep:
            return "Это не похоже на адрес сайта. Пример: okru.ru. Или нажми любую другую кнопку.", _main_kb()
    return _orig_handle_site2(text, send)


# --- social override ---
import socialmenu as _sm
_orig_handle_social = handle
_orig_handle_photo_social = handle_photo


def handle(text, send):
    global _st
    t = (text or "").strip()
    if t == _sm.BTN_SOCIAL:
        _st = None
        for name in ("_site_wait", "_site_keep"):
            if name in globals():
                globals()[name] = False
    known = [globals().get(n) for n in ("BTN_UP", "BTN_SCAN", "BTN_PROFILE", "BTN_OKRU", "BTN_MENU", "BTN_CITY",
                                         "BTN_FREE", "BTN_SITE")]
    res = _sm.handle(text, send, _main_kb(), known)
    if res:
        return res
    return _orig_handle_social(text, send)


def handle_photo(msg, send):
    res = _sm.handle_video(msg, send)
    if res:
        return res
    return _orig_handle_photo_social(msg, send)


# --- extras override ---
import extramenu as _xm
_orig_handle_extras = handle
_xm.start()


def handle(text, send):
    global _st
    t = (text or "").strip()
    if t == _xm.BTN_TIME or t == _xm.BTN_SEARCH:
        _st = None
        for name in ("_site_wait", "_site_keep"):
            if name in globals():
                globals()[name] = False
        try:
            import socialmenu as _sm0
            _sm0._st = None
        except Exception:
            pass
    known = [globals().get(n) for n in ("BTN_UP", "BTN_SCAN", "BTN_PROFILE", "BTN_OKRU", "BTN_MENU", "BTN_CITY",
                                         "BTN_FREE", "BTN_SITE")] + ["📣 Соцсети", "📈 Проверка сайта",
                                                                      "🛠 Заказы в чатах Армавира",
                                                                      "🤖 Заказчики на ботов"]
    res = _xm.handle(text, send, _main_kb(), known)
    if res:
        return res
    return _orig_handle_extras(text, send)
