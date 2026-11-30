"""
bump.py — поднимает ВСЕ твои объявления на okru.ru по команде «подними» в Telegram.

Как работает:
  1. Входит в твой кабинет (логин и пароль берёт из config.py: OKRU_LOGIN и OKRU_PASSWORD).
  2. Открывает страницу твоих объявлений и находит у КАЖДОГО объявления кнопку «Поднять вверх».
  3. По очереди «нажимает» их с паузами и присылает отчёт: какие объявления поднялись.

Объявлений может быть сколько угодно: бот поднимает все, что найдёт на странице.
Запускается только по команде, сам по расписанию ничего не поднимает.
Если не найдёт кнопку, пришлёт подробный отчёт, чтобы код можно было подстроить.
Пароль нигде не печатается и никуда, кроме okru.ru, не отправляется.
"""
import random
import re
import threading
import time
from html.parser import HTMLParser
from urllib.parse import urlencode, urljoin, urlparse

import requests

try:
    import config
except ImportError:  # без config.py модуль просто сообщит, что не настроен
    config = None

# ======================= НАСТРОЙКИ =======================
HOME = "https://okru.ru/"
LOGIN_URL = "https://okru.ru/user/nologin"
MY_PAGE = "https://okru.ru/loginpage?page=my"   # «мой кабинет»: сюда сайт ведёт после входа
DEFAULT_USER_PAGE = "https://okru.ru/userpubl/%D0%AE%D0%98%D0%9A"  # страница «Объявления пользователя»
PAUSE_MIN, PAUSE_MAX = 3, 7   # пауза между поднятием объявлений, сек
MIN_GAP = 600                 # не чаще одного успешного поднятия раз в 10 минут
MAX_ACTIONS = 30              # предохранитель: не больше стольких объявлений за раз
UA = {"User-Agent": "Mozilla/5.0 (Linux; Android 13; SM-A525F) AppleWebKit/537.36 "
                    "(KHTML, like Gecko) Chrome/124.0.0.0 Mobile Safari/537.36"}
# Слова, по которым в ответе сайта видно, что поднять не получилось
BAD_WORDS = ["нельзя", "лимит", "уже поднято", "не удалось", "ошибка", "недостаточно средств",
             "можно поднять через", "будет доступно", "только платно", "доступно через"]

_lock = threading.Lock()
_last_ok = 0.0
_KEY_RE = re.compile(r"[A-Za-z0-9_\-]{20,}")


def _cfg(*names):
    for n in names:
        v = getattr(config, n, None) if config else None
        if v:
            return str(v)
    return ""


def mask(s):
    """Прячем длинные ключи (возможные токены), номера объявлений оставляем."""
    return _KEY_RE.sub("xxx", s)


# ======================= РАЗБОР СТРАНИЦЫ =======================
_VOID = {"input", "br", "img", "meta", "link", "hr", "area", "base", "col", "embed", "source", "wbr"}


class _Tags(HTMLParser):
    """Собирает теги с атрибутами и текстом (текст попадает во все вложенные родители)."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.items, self.forms = [], []
        self._stack, self._form = [], None

    def handle_starttag(self, tag, attrs):
        a = {k: (v or "") for k, v in attrs}
        item = {"tag": tag, "attrs": a, "text": ""}
        self.items.append(item)
        if tag == "form":
            self._form = {"action": a.get("action", ""), "method": (a.get("method") or "get").lower(),
                          "inputs": [], "text": ""}
            self.forms.append(self._form)
        elif tag in ("input", "select", "textarea", "button") and self._form is not None:
            self._form["inputs"].append((a.get("name", ""), a.get("type", tag), a.get("value", "")))
        if tag not in _VOID:
            self._stack.append(item)

    def handle_endtag(self, tag):
        if tag == "form":
            self._form = None
        for i in range(len(self._stack) - 1, -1, -1):
            if self._stack[i]["tag"] == tag:
                del self._stack[i:]
                break

    def handle_data(self, d):
        t = d.strip()
        if not t:
            return
        for it in self._stack:
            it["text"] += " " + t
        if self._form is not None:
            self._form["text"] += " " + t


_URL_IN_JS = re.compile(r"""['"]((?:https?://|/)[^'"\s]+)['"]""")


def ad_ids(html):
    """Номера объявлений на странице (№932539 и адреса вида /predlagau/932539)."""
    ids = re.findall(r"№\s*(\d{5,})", html) + re.findall(r"/predlagau/(\d{5,})", html)
    return list(dict.fromkeys(ids))


def find_actions(html, base):
    """Все «Поднять вверх» на странице: [{'method','url','data','id'}], плюс неразобранные элементы."""
    p = _Tags()
    try:
        p.feed(html)
    except Exception:
        pass
    actions, unresolved, seen = [], [], set()

    def add(method, url, data=None):
        key = (method, url, tuple(sorted((data or {}).items())))
        if key in seen:
            return
        seen.add(key)
        m = re.search(r"\d{5,}", url + " " + " ".join((data or {}).values()))
        actions.append({"method": method, "url": url, "data": data or {}, "id": m.group(0) if m else ""})

    for it in p.items:
        a, tag = it["attrs"], it["tag"]
        own = " ".join(a.get(k, "") for k in ("title", "alt", "aria-label", "value", "data-title")).lower()
        txt = it["text"].lower()
        hit_text = "подня" in txt and len(txt) < 80   # короткий текст кнопки, а не целый блок страницы
        if tag == "a" and (hit_text or "подня" in own):
            href = a.get("href", "")
            if href and not href.lower().startswith(("javascript", "#")):
                add("get", urljoin(base, href))
                continue
            m = _URL_IN_JS.search(a.get("onclick", ""))
            if m:
                add("get", urljoin(base, m.group(1)))
            else:
                unresolved.append(it)
        elif tag != "a" and tag != "form" and ("подня" in own or (hit_text and tag in ("button", "span", "div", "li"))):
            blob = " ".join(a.get(k, "") for k in ("onclick", "data-url", "data-href", "href", "formaction"))
            m = _URL_IN_JS.search(blob) or re.search(r"^(/\S+|https?://\S+)$", blob.strip())
            if m:
                add("get", urljoin(base, m.group(1) if m.groups() else m.group(0)))
            elif tag in ("button", "input", "div", "span", "li") and own:
                unresolved.append(it)

    for f in p.forms:
        blob = (f["text"] + " " + " ".join(v for _, _, v in f["inputs"])).lower()
        if "подня" in blob:
            data = {n: v for n, t, v in f["inputs"] if n and t not in ("submit", "button", "image", "checkbox")}
            for n, t, v in f["inputs"]:  # имя и значение самой кнопки, если у неё есть name
                if n and t in ("submit", "button") and "подня" in v.lower():
                    data[n] = v
            add(f["method"] if f["method"] in ("get", "post") else "post", urljoin(base, f["action"]), data)
    return actions, unresolved, p


def describe(it):
    attrs = " ".join(f'{k}="{mask(v)}"' for k, v in it["attrs"].items() if v)
    return f"<{it['tag']} {attrs}> {mask(it['text'].strip())[:50]}"


def id_links(parsed, ad_id):
    """Ссылки и действия, где встречается номер объявления (для диагностики, если кнопка не найдена)."""
    out = []
    for it in parsed.items:
        blob = " ".join(it["attrs"].get(k, "") for k in ("href", "onclick", "data-url", "data-href", "formaction"))
        if ad_id and ad_id in blob:
            out.append(mask(blob.strip())[:90])
    for f in parsed.forms:
        if ad_id and ad_id in (f["action"] + " ".join(v for _, _, v in f["inputs"])):
            out.append(f"форма {f['method']} {mask(f['action'])[:60]} поля {[n for n, _, _ in f['inputs']][:6]}")
    return list(dict.fromkeys(out))[:10]



_MENU_RE = re.compile(r"menu|more|dots|drop|option|action|ellip|kebab|меню", re.I)


def script_urls(parsed, base):
    """Адреса подключённых скриптов самого okru.ru (в них может быть меню с «Поднять»)."""
    out = []
    for it in parsed.items:
        src = it["attrs"].get("src", "")
        if it["tag"] == "script" and src:
            full = urljoin(base, src)
            if urlparse(full).netloc.endswith("okru.ru") and full not in out:
                out.append(full)
    return out


def menu_elems(parsed):
    """Элементы, похожие на кнопку «⋮» (меню объявления): их атрибуты покажут, как оно открывается."""
    out = []
    for it in parsed.items:
        a = it["attrs"]
        blob = " ".join(a.get(k, "") for k in ("class", "id", "onclick", "data-url", "data-id", "data-menu"))
        if it["tag"] in ("a", "span", "div", "button", "i", "li", "img") and _MENU_RE.search(blob) \
                and ("onclick" in a or "data-id" in a or "data-url" in a or "href" in a):
            out.append(describe(it)[:160])
    return list(dict.fromkeys(out))[:8]


def raw_around(html, ad_id, before=150, after=1100):
    """Кусок исходного кода рядом с заголовком объявления (там же и кнопка «⋮»)."""
    i = html.find("№" + ad_id)
    if i < 0:
        i = html.find(ad_id)
    if i < 0:
        return ""
    return mask(re.sub(r"\s+", " ", html[max(0, i - before): i + after]))


def login_form_present(html):
    return 'name="password"' in html.replace("'", '"') and "submit_login" in html


def logged_in(html):
    """Вошли ли мы: отдельная ссылка/кнопка «Выход» (а не слово «выходные» в тексте) или адрес выхода."""
    low = html.lower()
    return bool(re.search(r">\s*(выход|выйти)\s*<", low) or re.search(r"href=[\"'][^\"']*(logout|/exit|exit=)", low))


class _Vis(HTMLParser):
    """Видимый текст страницы по строкам (без скриптов и стилей)."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.lines, self._skip = [], 0

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style"):
            self._skip += 1

    def handle_endtag(self, tag):
        if tag in ("script", "style") and self._skip:
            self._skip -= 1

    def handle_data(self, d):
        t = " ".join(d.split())
        if t and not self._skip:
            self.lines.append(t)


def visible_lines(html):
    p = _Vis()
    try:
        p.feed(html)
    except Exception:
        pass
    return p.lines


def login_debug(s, post_resp, home_html, use_guest=True):
    """Что видит бот после входа и чем это отличается от гостя (без паролей и значений cookie)."""
    out = [f"Адрес после входа: {mask(post_resp.url)[:80]}",
           "Cookie после входа: " + (", ".join(sorted(c.name for c in s.cookies)) or "нет")]
    if use_guest:
        try:
            g = requests.Session()
            g.headers.update(UA)
            guest = visible_lines(g.get(HOME, timeout=25).text)
            gs = set(guest)
            diff = [x for x in visible_lines(home_html) if x not in gs]
            out.append("Чем главная для бота отличается от гостевой: " + (" | ".join(mask(x)[:40] for x in diff[:12]) or "ничем"))
        except requests.exceptions.RequestException:
            pass
    out.append("Текст страницы после отправки логина: " + " | ".join(mask(x)[:40] for x in visible_lines(post_resp.text)[:25]))
    return out


LAST_VARIANT = ""   # какой вариант отправки сработал (для login_check)


def _post_form(s, url, data, page, encoding):
    """Отправка формы; для windows-1251 кодируем тело вручную, как это делают старые сайты."""
    headers = {"Referer": page, "Origin": "https://okru.ru"}
    if encoding.lower() == "utf-8":
        return s.post(url, data=data, headers=headers, timeout=25, allow_redirects=True)
    headers["Content-Type"] = f"application/x-www-form-urlencoded; charset={encoding}"
    body = urlencode(data, encoding=encoding, errors="replace")
    return s.post(url, data=body, headers=headers, timeout=25, allow_redirects=True)


def _login_attempt(s, login, password, encoding):
    """Одна попытка входа: форма со страницы (скрытые поля), затем прямой запрос. Возвращает (удалось, ответ, главная)."""
    last = None
    for page in (MY_PAGE, HOME):
        try:
            html = s.get(page, timeout=25).text
        except requests.exceptions.RequestException:
            continue
        p = _Tags()
        try:
            p.feed(html)
        except Exception:
            pass
        for f in p.forms:
            if not any("pass" in (n or "").lower() for n, _, _ in f["inputs"]):
                continue
            data = {}
            for n, t, v in f["inputs"]:
                if not n:
                    continue
                tl, nl = (t or "").lower(), n.lower()
                if "pass" in nl:
                    data[n] = password
                elif tl == "hidden":
                    data[n] = v
                elif tl in ("submit", "button", "image"):
                    data[n] = v or "Вход"
                elif tl == "checkbox":
                    continue
                elif tl in ("text", "email", "tel") or any(w in nl for w in ("log", "user", "mail", "name")):
                    data[n] = login
            last = _post_form(s, urljoin(page, f["action"] or page), data, page, encoding)
            home = s.get(HOME, timeout=25).text
            if logged_in(home):
                return True, last, home
    last = _post_form(s, LOGIN_URL, {"login": login, "password": password, "submit_login": "Вход"}, MY_PAGE, encoding)
    home = s.get(HOME, timeout=25).text
    return logged_in(home), last, home


def do_login(s, login, password):
    """Входит как браузер. Если сайт не пускает, перебирает кодировку (utf-8 / windows-1251)
    и регистр логина. Возвращает (удалось, последний ответ, текст главной)."""
    global LAST_VARIANT
    variants = []
    for lg in dict.fromkeys([login, login.lower(), login.upper()]):
        for enc in ("utf-8", "cp1251"):
            variants.append((enc, lg))
    res = (False, None, "")
    for k, (enc, lg) in enumerate(variants):
        if k:
            time.sleep(random.uniform(1, 2))
        res = _login_attempt(s, lg, password, enc)
        if res[0]:
            LAST_VARIANT = f"{enc}, логин {'как есть' if lg == login else ('строчными' if lg == login.lower() else 'заглавными')}"
            return res
    return res


def _hint(text):
    """Если сайт ответил отказом, возвращает короткую выдержку с причиной."""
    low = text.lower()
    for w in BAD_WORDS:
        i = low.find(w)
        if i >= 0:
            return re.sub(r"\s+", " ", text[max(0, i - 40): i + 100]).strip()
    return ""


# ======================= ОСНОВНАЯ ЛОГИКА =======================
def _user_pages(session, home_html):
    """Куда смотреть: ссылка «Мои объявления» из шапки, адрес из config.py, адрес по умолчанию."""
    pages = []
    p = _Tags()
    try:
        p.feed(home_html)
    except Exception:
        pass
    for it in p.items:
        if it["tag"] == "a":
            t, h = it["text"].lower(), it["attrs"].get("href", "")
            if h and "nologin" not in h and ("мои объявления" in t or "моя страница" in t):
                pages.append(urljoin(HOME, h))
    custom = _cfg("OKRU_USER_PAGE")
    if custom:
        pages.insert(0, custom)
    pages.append(DEFAULT_USER_PAGE)
    return list(dict.fromkeys(pages))


def bump_all(session=None, sleep=time.sleep):
    """Поднимает все объявления. Возвращает текст отчёта для Telegram."""
    global _last_ok
    login, password = _cfg("OKRU_LOGIN", "OKRUU_LOGIN"), _cfg("OKRU_PASSWORD", "OKRUU_PASSWORD")
    if not login or not password:
        return "⚠️ В config.py нет OKRU_LOGIN и OKRU_PASSWORD. Запусти python setup_okru.py и повтори."
    ago = time.time() - _last_ok
    if ago < MIN_GAP:
        return f"Объявления поднимались {int(ago // 60)} мин назад. Подожди немного, чтобы сайт не заблокировал."
    if not _lock.acquire(blocking=False):
        return "Поднятие уже идёт, подожди немного."
    try:
        s = session or requests.Session()
        if session is None:
            s.headers.update(UA)
        try:
            s.get(HOME, timeout=25)
            ok_login, r, home_html = do_login(s, login, password)
            home = type("H", (), {"text": home_html})()
            # Форма входа может остаться в шапке и после успешного входа, поэтому главный признак — «Выход».
            if not ok_login:
                return "\n".join(["⚠️ Сайт не подтвердил вход: ссылки «Выход» после входа нет. Возможно, логин или пароль "
                                  "не подошли (логин нужен именно тот, которым ты входишь на сайте, а не имя в адресе страницы).",
                                  *login_debug(s, r, home.text, use_guest=session is None),
                                  "Перешли это сообщение разработчику бота."])

            actions, unresolved, parsed, page_url, ids = [], [], None, "", []
            extras = []
            visited = []   # (адрес, есть ли слово «подня», выдержка) — для диагностики
            ad_pages = []

            def look(url):
                """Открывает страницу, ищет кнопку; запоминает, что на ней было."""
                nonlocal ad_pages
                page = s.get(url, timeout=25)
                a, u, p = find_actions(page.text, url)
                low = page.text.lower()
                i = low.find("подня")
                visited.append((url, i >= 0, re.sub(r"\s+", " ", page.text[max(0, i - 120): i + 120]) if i >= 0 else ""))
                if "userpubl" in url and not extras:
                    extras.append("Исходный код рядом с первым объявлением:")
                    first = (ad_ids(page.text) or [""])[0]
                    extras.append("  " + (raw_around(page.text, first) or "не нашёл"))
                    me = menu_elems(p)
                    if me:
                        extras.append("Элементы, похожие на кнопку «⋮»:")
                        extras.extend("  " + x for x in me)
                    for su in script_urls(p, url)[:10]:
                        try:
                            js = s.get(su, timeout=25).text
                        except requests.exceptions.RequestException:
                            continue
                        j = js.lower().find("подня")
                        k = js.find("\\u043f\\u043e\\u0434\\u043d")
                        pos = j if j >= 0 else k
                        extras.append(f"Скрипт {mask(su)[-50:]} ({len(js)} симв.): «подня» "
                                      + ("есть: …" + mask(re.sub(r"\s+", " ", js[max(0, pos - 150): pos + 250])) + "…"
                                         if pos >= 0 else "нет"))
                        sleep(random.uniform(0.5, 1.5))
                for it in p.items:   # адреса страниц самих объявлений
                    h = it["attrs"].get("href", "")
                    if it["tag"] == "a" and re.search(r"/predlagau/\d{5,}$", h):
                        full = urljoin(url, h)
                        if full not in ad_pages:
                            ad_pages.append(full)
                return a, u, p, page.text

            pages = _user_pages(s, home.text) + [MY_PAGE]
            for page_url in list(dict.fromkeys(pages)):
                a, u, p, text = look(page_url)
                if not ids:
                    ids, parsed = ad_ids(text), p
                if a:
                    actions = a
                    break
                unresolved = unresolved or u
            if not actions:   # смотрим страницы самих объявлений (кнопка может быть только там)
                for page_url in ad_pages[:6]:
                    a, u, p, text = look(page_url)
                    if a:
                        actions = a
                        break
                    unresolved = unresolved or u
                    sleep(random.uniform(1, 3))

            if not actions:
                lines = ["⚠️ Вход удался, но кнопку «Поднять вверх» я не нашёл.",
                         f"Номера объявлений: {', '.join(ids) if ids else 'не видно'}",
                         "Что на страницах:"]
                for url, has, snip in visited:
                    lines.append(f"• {mask(url)[:70]} — слово «подня»: {'есть' if has else 'нет'}")
                    if snip:
                        lines.append(f"   …{mask(snip)}…")
                lines += extras
                if unresolved:
                    lines.append("Элементы со словом «поднять»:")
                    lines += ["  " + describe(it) for it in unresolved[:6]]
                if ids and parsed is not None:
                    found = id_links(parsed, ids[0])
                    if found:
                        lines.append(f"Ссылки и действия у объявления №{ids[0]}:")
                        lines += ["  " + x for x in found]
                lines.append("Перешли это сообщение разработчику бота: по нему код подстроят.")
                return "\n".join(lines)

            results = []
            for n, act in enumerate(actions[:MAX_ACTIONS], 1):
                if n > 1:
                    sleep(random.uniform(PAUSE_MIN, PAUSE_MAX))
                name = f"№{act['id']}" if act["id"] else f"объявление {n}"
                try:
                    if act["method"] == "post":
                        resp = s.post(act["url"], data=act["data"], timeout=25, allow_redirects=True)
                    else:
                        resp = s.get(act["url"], params=act["data"] or None, timeout=25, allow_redirects=True)
                except requests.exceptions.RequestException as e:
                    results.append((False, f"{name}: нет связи ({type(e).__name__})"))
                    continue
                if resp.status_code >= 400:
                    results.append((False, f"{name}: сайт ответил кодом {resp.status_code}"))
                    continue
                hint = _hint(resp.text)
                if hint:
                    results.append((False, f"{name}: возможно, не поднялось («{mask(hint)}»)"))
                else:
                    results.append((True, name))

            ok = [t for good, t in results if good]
            bad = [t for good, t in results if not good]
            if ok:
                _last_ok = time.time()
            lines = [f"⬆️ Поднято объявлений: {len(ok)} из {len(results)}"]
            if ok:
                lines.append("✅ " + ", ".join(ok))
            lines += ["⚠️ " + b for b in bad]
            if len(actions) > MAX_ACTIONS:
                lines.append(f"Найдено {len(actions)}, поднято первые {MAX_ACTIONS}.")
            if ok:
                lines.append("Открой свою страницу на сайте и проверь время у объявлений: должно быть «Сегодня» и текущее время.")
            return "\n".join(lines)
        except requests.exceptions.RequestException as e:
            return (f"⚠️ Нет связи с okru.ru ({type(e).__name__}). Проверь интернет и VPN: "
                    "через VPN этот сайт иногда не открывается.")
    finally:
        _lock.release()


def run_async(send):
    """Запуск по команде: не блокирует бота. send(text) отправляет сообщение в Telegram."""
    def job():
        try:
            send(bump_all())
        except Exception as e:
            print(f"[bump] ошибка: {type(e).__name__}: {e}")
            send("⚠️ Поднятие завершилось с ошибкой, подробности в окне Termux.")
    threading.Thread(target=job, daemon=True).start()
