"""
leads.py — аккуратный поиск заказчиков для мастера (сварка, металл, электрика).
"""
import json
import os
import random
import re
import threading
import time
from datetime import datetime, timedelta, timezone
from html.parser import HTMLParser
from urllib import robotparser
from urllib.parse import urljoin, urlparse

import requests

# ===== РАЗДЕЛЫ ОКРУ.РУ, ГДЕ ЗАКАЗЧИКИ ИЩУТ ИСПОЛНИТЕЛЯ =====
# Разделы «Предлагаю ...» (otdelka-remont-stroyka, bytovye-uslugi, nauchastke) сюда не
# подходят: там мастера рекламируют себя, то есть это конкуренты, а не клиенты.
SOURCES = [
    {
        # Люди спрашивают «посоветуйте мастера»
        "name": "OKRU: вопросы по ремонту",
        "list_urls": ["https://okru.ru/otdelka-remont/all"],
        "link_regex": r"/otdelka-remont/all/\d+",
    },
    {
        # Работодатели ищут мастеров и разнорабочих (в т.ч. на подработку)
        "name": "OKRU: работа (вакансии)",
        "list_urls": ["https://okru.ru/rabota/predlagau"],
        "link_regex": r"/rabota/predlagau/\d+",
    },
]

HOME_AREA = "Армавир и ближайшие города и станицы (примерно до 50 км)"

INCLUDE_WORDS = [
    "свар", "плазм", "металл", "забор", "навес", "козыр", "ворот", "калитк",
    "решетк", "решёт", "теплиц", "каркас", "ангар", "ферм", "перил", "лестниц",
    "электр", "проводк", "розетк", "щиток", "щитк", "мастер",
]
SUPPLIER_WORDS = [
    "выполню", "оказываю", "предлагаю", "наши услуги", "мы предлагаем",
    "скидк", "продам", "в наличии", "опыт работы", "бригада", "под ключ от",
]
NEED_WORDS = [
    "нужен", "нужна", "нужно", "требуется", "ищу", "ищем", "необходим",
    "надо", "помогите", "посоветуйте", "кто сможет", "кто сделает", "вакансия",
]

# ===== КОММЕНТАРИИ ПОД ОБЪЯВЛЕНИЯМИ =====
# Под объявлениями мастеров («Предлагаю ...») люди иногда спрашивают «сколько стоит?»,
# «приедете?», «нужен забор» — это тёплые заказчики. Бот заходит только на те объявления,
# у которых на странице списка есть комментарии, и присылает именно такие комментарии.
# Раздел «Работа» сюда не добавлен: там комментируют соискатели, а не заказчики.
COMMENT_SOURCES = [
    {
        "name": "OKRU: комментарии, отделка/ремонт/стройка",
        "list_urls": ["https://okru.ru/otdelka-remont-stroyka"],
        "link_regex": r"/otdelka-remont-stroyka/predlagau/\d+",
    },
    {
        "name": "OKRU: комментарии, работы на участке",
        "list_urls": ["https://okru.ru/nauchastke"],
        "link_regex": r"/nauchastke/predlagau/\d+",
    },
    {
        "name": "OKRU: комментарии, бытовые услуги",
        "list_urls": ["https://okru.ru/bytovye-uslugi"],
        "link_regex": r"/bytovye-uslugi/predlagau/\d+",
    },
]
MAX_COMMENT_PAGES = 10        # сколько страниц с комментариями открывать за один проход
# Слова, по которым комментарий похож на вопрос заказчика (остальное в ИИ не отправляем)
COMMENT_WORDS = [
    "сколько", "стоимост", "цена", "цену", "почём", "почем", "заказать", "приедете",
    "приедет", "выезд", "можете", "можно ли", "интересует", "интересно", "свободны",
    "свободен", "актуально", "позвоните", "перезвоните", "напишите", "нужен", "нужна",
    "нужно", "требуется", "ищу", "помогите", "посоветуйте", "кто сделает", "кто сможет",
]

MAX_LEADS_PER_DAY = 10
MIN_SCORE = 6
MAX_AGE_DAYS = 7
MAX_REQUESTS_PER_DAY = 120
MAX_AI_CALLS_PER_DAY = 40
MAX_NEW_PER_SOURCE = 8
MAX_NEW_PER_SOURCE_MANUAL = 15
PAUSE_MIN, PAUSE_MAX = 4, 8
SCAN_INTERVAL = 3 * 3600
ACTIVE_FROM, ACTIVE_TO = 8, 22
BLOCK_HOURS = 24
RESPECT_ROBOTS = True
AD_TEXT_LIMIT = 700

STATE_FILE = "leads_state.json"
TZ = timezone(timedelta(hours=3))

USER_AGENTS = [
    "Mozilla/5.0 (Linux; Android 13; SM-A525F) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Mobile Safari/537.36",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
]

AI_PROMPT = """Ты помогаешь мастеру (сварка, металлоконструкции, плазменная резка, электромонтаж) отбирать заказы.
Район работы мастера: {area}.
Ниже текст объявления с сайта.
Подходят: заказчики, которые ищут исполнителя для работы по сварке, металлу, заборам, навесам, электрике, а также работодатели (сварщик, электрик, подработка).
НЕ подходят: реклама услуг мастеров, продажа товаров, соискатели, спам. Если место работы явно вне района мастера, ставь score 0. Вакансии на постоянную работу в штат оценивай низко (3-5), если это не сварка или электрика.
Ответь ТОЛЬКО JSON без пояснений и без markdown:
{"client": true или false, "kind": "заказ" или "вакансия", "score": число от 0 до 10, "summary": "суть в 1 предложении", "text": "текст самого объявления дословно, не длиннее 600 символов"}

Объявление:
---
{ad}
---"""

_ask = None
_send = None
_lock = threading.Lock()
_http = requests.Session()
_robots = {}


def _now():
    return datetime.now(TZ)


def _log(msg):
    print(f"[leads {_now().strftime('%H:%M:%S')}] {msg}")


def _load_state():
    try:
        with open(STATE_FILE, "r", encoding="utf-8") as f:
            s = json.load(f)
    except (FileNotFoundError, ValueError):
        s = {}
    s.setdefault("seen", {})
    s.setdefault("blocked", {})
    s.setdefault("day", "")
    s.setdefault("last_scan", "")
    for k in ("requests", "ai", "sent"):
        s.setdefault(k, 0)
    return s


state = _load_state()


def _save_state():
    try:
        tmp = STATE_FILE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(state, f, ensure_ascii=False)
        os.replace(tmp, STATE_FILE)
    except OSError as e:
        _log(f"не удалось сохранить состояние: {e}")


def _roll_day():
    today = _now().strftime("%Y-%m-%d")
    if state["day"] != today:
        state.update(day=today, requests=0, ai=0, sent=0)
        limit = time.time() - 30 * 86400
        state["seen"] = {u: t for u, t in state["seen"].items() if t > limit}
        _save_state()


class _Page(HTMLParser):
    SKIP = {"script", "style", "noscript", "svg"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.title = ""
        self.chunks = []
        self.body_chunks = []
        self.links = []
        self._skip = 0
        self._in_title = False
        self._href = None
        self._atext = []

    def handle_starttag(self, tag, attrs):
        if tag == "title":
            self._in_title = True
        elif tag in self.SKIP:
            self._skip += 1
        elif tag == "a":
            self._href = dict(attrs).get("href") or ""
            self._atext = []

    def handle_endtag(self, tag):
        if tag == "title":
            self._in_title = False
        elif tag in self.SKIP:
            self._skip = max(0, self._skip - 1)
        elif tag == "a":
            if self._href:
                self.links.append((self._href, " ".join(self._atext)))
            self._href = None

    def handle_data(self, data):
        if self._in_title:
            self.title += data
            return
        if self._skip:
            return
        t = data.strip()
        if t:
            self.chunks.append(t)
            if self._href is not None:
                self._atext.append(t)
            else:
                self.body_chunks.append(t)


def _squash(parts):
    return re.sub(r"\s+", " ", " ".join(parts)).strip()


def parse_html(html):
    p = _Page()
    try:
        p.feed(html)
    except Exception:
        pass
    return p.title.strip(), _squash(p.chunks), p.links, _squash(p.body_chunks)


def ad_content(text, body):
    return body if len(body) >= 80 else text


# Куски меню и служебного текста сайта, после которых текст объявления заканчивается
_JUNK_MARKERS = ["Категория:", "Поделиться", "Ссылка на объявление", "Автор объявления",
                 "Чтобы ответить на это объявление", "Другие объявления из категории",
                 "Панель управления", "Комментарии ("]


def clean_ad_text(s):
    """Обрезает текст объявления там, где начинается служебный текст сайта."""
    s = (s or "").strip()
    cut = len(s)
    for m in _JUNK_MARKERS:
        i = s.find(m)
        if 40 < i < cut:  # маркер в самом начале не считаем
            cut = i
    return s[:cut].strip()


PHONE_RE = re.compile(r"(?:\+7|8)[\s\-\(]*\d{3}[\s\-\)]*\d{3}[\s\-]*\d{2}[\s\-]*\d{2}")


def find_phones(text):
    out = []
    for m in PHONE_RE.findall(text):
        digits = re.sub(r"\D", "", m)
        if len(digits) == 11 and digits not in out:
            out.append(digits)
    return ["+7" + d[1:] for d in out[:3]]


MONTHS = {"января": 1, "февраля": 2, "марта": 3, "апреля": 4, "мая": 5, "июня": 6,
          "июля": 7, "августа": 8, "сентября": 9, "октября": 10, "ноября": 11, "декабря": 12}
_DATE_RE = re.compile(r"(\d{1,2})\s+(" + "|".join(MONTHS) + r")\s+(\d{4})", re.I)
_REL_RE = re.compile(r"\b(сегодня|вчера)\b\s*,?\s*\d{1,2}:\d{2}", re.I)


def ad_age_days(text, today=None):
    today = today or _now().date()
    found = []
    m = _REL_RE.search(text)
    if m:
        found.append((m.start(), 0 if m.group(1).lower() == "сегодня" else 1))
    for m in _DATE_RE.finditer(text):
        try:
            d = datetime(int(m.group(3)), MONTHS[m.group(2).lower()], int(m.group(1))).date()
        except ValueError:
            continue
        found.append((m.start(), (today - d).days))
        break
    if not found:
        return None
    return min(found)[1]


def parse_ai_json(answer):
    if not answer:
        return None
    m = re.search(r"\{.*\}", answer, re.S)
    if not m:
        return None
    try:
        d = json.loads(m.group(0))
        return {
            "client": bool(d.get("client")),
            "kind": str(d.get("kind", "заказ")).strip().lower(),
            "score": float(d.get("score", 0)),
            "summary": str(d.get("summary", "")).strip(),
            "text": str(d.get("text", "")).strip(),
        }
    except (ValueError, TypeError):
        return None


_COMMENTS_HEAD_RE = re.compile(r"Комментарии\s*\((\d+)\)")


def comments_section(text):
    """Текст блока комментариев со страницы объявления (или '', если комментариев нет)."""
    m = _COMMENTS_HEAD_RE.search(text)
    if not m or int(m.group(1)) == 0:
        return ""
    seg = text[m.end():]
    for stop in ("Другие объявления", "Комментариев нет"):
        i = seg.find(stop)
        if i == 0:
            return ""
        if i > 0:
            seg = seg[:i]
    return seg[:3000].strip()


def newest_age_days(text, today=None):
    """Возраст самой СВЕЖЕЙ даты в тексте (в днях) или None, если дат нет."""
    today = today or _now().date()
    ages = [0 if m.group(1).lower() == "сегодня" else 1 for m in _REL_RE.finditer(text)]
    for m in _DATE_RE.finditer(text):
        try:
            d = datetime(int(m.group(3)), MONTHS[m.group(2).lower()], int(m.group(1))).date()
        except ValueError:
            continue
        ages.append((today - d).days)
    return min(ages) if ages else None


def prefilter(title, text):
    head = (title + " " + text[:3000]).lower()
    if not any(w in head for w in INCLUDE_WORDS):
        return False
    first = head[:500]
    if any(w in first for w in SUPPLIER_WORDS) and not any(w in head for w in NEED_WORDS):
        return False
    return True


def _robots_allowed(url):
    if not RESPECT_ROBOTS:
        return True
    host = urlparse(url).scheme + "://" + urlparse(url).netloc
    if host not in _robots:
        rp = robotparser.RobotFileParser()
        try:
            r = _http.get(host + "/robots.txt", timeout=10,
                          headers={"User-Agent": random.choice(USER_AGENTS)})
            if r.status_code == 200:
                rp.parse(r.text.splitlines())
                _robots[host] = rp
            else:
                _robots[host] = None
        except requests.exceptions.RequestException:
            _robots[host] = None
    rp = _robots[host]
    return True if rp is None else rp.can_fetch("*", url)


def _block(source_name, why):
    state["blocked"][source_name] = time.time() + BLOCK_HOURS * 3600
    _save_state()
    _log(f"источник «{source_name}» отключён на {BLOCK_HOURS} ч: {why}")


def fetch(url, source_name):
    if state["requests"] >= MAX_REQUESTS_PER_DAY:
        return None, "limit"
    if not _robots_allowed(url):
        return None, "robots"
    time.sleep(random.uniform(PAUSE_MIN, PAUSE_MAX))
    state["requests"] += 1
    headers = {
        "User-Agent": random.choice(USER_AGENTS),
        "Accept": "text/html,application/xhtml+xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "ru-RU,ru;q=0.9,en;q=0.5",
    }
    try:
        r = _http.get(url, headers=headers, timeout=20)
    except requests.exceptions.RequestException as e:
        _log(f"сеть: {type(e).__name__}")
        return None, "net"
    if r.status_code in (403, 429):
        _block(source_name, f"код {r.status_code}")
        return None, "blocked"
    if r.status_code != 200:
        return None, "http"
    if r.encoding in (None, "ISO-8859-1"):
        r.encoding = r.apparent_encoding
    html = r.text
    low = html[:5000].lower()
    if len(html) < 6000 and ("captcha" in low or "капч" in low):
        _block(source_name, "капча")
        return None, "blocked"
    return html, "ok"


def _is_blocked(name):
    until = state["blocked"].get(name, 0)
    if until > time.time():
        return True
    state["blocked"].pop(name, None)
    return False


def _collect_links(src, limit):
    found = []
    for list_url in src["list_urls"]:
        html, st = fetch(list_url, src["name"])
        if st != "ok":
            if st in ("limit", "blocked"):
                break
            continue
        _, _, links, _ = parse_html(html)
        for href, _text in links:
            full = urljoin(list_url, href).split("#")[0]
            if re.search(src["link_regex"], full) and full not in found:
                found.append(full)
    return [u for u in found if u not in state["seen"]][:limit]


def _format_lead(src, url, verdict, phones, content):
    kind = "Вакансия/подработка" if "вакан" in verdict["kind"] else "Заказ"
    text = clean_ad_text(verdict["text"] or content)[:AD_TEXT_LIMIT].strip()
    lines = [f"🔥 {kind} · оценка {verdict['score']:.0f}/10"]
    if verdict["summary"]:
        lines.append("Суть: " + verdict["summary"])
    lines.append("")
    lines.append("📝 " + (text or "(текст не удалось получить)"))
    lines.append("")
    if phones:
        lines.append("📞 " + ", ".join(phones))
    lines.append("🔗 " + url)
    lines.append("Источник: " + src["name"])
    return "\n".join(lines)


COMMENT_PROMPT = """Ты помогаешь мастеру (сварка, металлоконструкции, плазменная резка, электромонтаж) находить заказчиков.
Район работы мастера: {area}.
Ниже объявление другого мастера и комментарии под ним. Найди комментарий ЧЕЛОВЕКА, который сам хочет заказать работу (спрашивает цену, просит приехать, говорит, что ему нужно). Комментарии автора объявления, рекламу и благодарности не считай.
Ответь ТОЛЬКО JSON без пояснений и без markdown:
{"client": true или false, "kind": "заказ", "score": число от 0 до 10 (насколько заказ подходит мастеру: сварка, металл, электрика, ремонт), "summary": "что хочет заказать, 1 предложение", "text": "текст этого комментария ДОСЛОВНО, без имени автора, не длиннее 500 символов"}

Объявление:
---
{ad}
---
Комментарии:
---
{comments}
---"""


def _collect_commented(src):
    """Объявления, у которых на странице списка указаны комментарии: [(url, число, ключ)]."""
    out, seen_urls, found_any = [], set(), False
    for list_url in src["list_urls"]:
        html, st = fetch(list_url, src["name"])
        if st != "ok":
            if st in ("limit", "blocked"):
                break
            continue
        _, _, links, _ = parse_html(html)
        for href, ltext in links:
            if "#comments" not in href:
                continue
            full = urljoin(list_url, href).split("#")[0]
            if not re.search(src["link_regex"], full):
                continue
            found_any = True
            m = re.search(r"\d+", ltext)
            n = int(m.group(0)) if m else 0
            key = f"{full}#c{n}"  # новый комментарий меняет число, и объявление проверяется снова
            if n > 0 and key not in state["seen"] and full not in seen_urls:
                seen_urls.add(full)
                out.append((full, n, key))
    if not found_any:
        _log(f"«{src['name']}»: на странице списка не найдено ссылок на комментарии (#comments)")
    return out


def _scan_comments(manual, stats):
    """Ищет заказчиков в комментариях. Возвращает причину остановки или ''."""
    ai_fails = 0
    for src in COMMENT_SOURCES:
        if _is_blocked(src["name"]):
            continue
        for url, n, key in _collect_commented(src):
            if stats["c_pages"] >= MAX_COMMENT_PAGES:
                return ""
            if not manual and state["sent"] >= MAX_LEADS_PER_DAY:
                return "достигнут суточный лимит лидов"
            if state["requests"] >= MAX_REQUESTS_PER_DAY or state["ai"] >= MAX_AI_CALLS_PER_DAY:
                return "достигнут суточный лимит запросов"
            html, st = fetch(url, src["name"])
            if st == "blocked":
                return f"источник «{src['name']}» ограничил доступ"
            if st != "ok":
                if st == "limit":
                    return "достигнут суточный лимит запросов"
                continue
            state["seen"][key] = int(time.time())
            stats["c_pages"] += 1
            title, text, _, body = parse_html(html)
            section = comments_section(text)
            if not section:
                continue
            age = newest_age_days(section)
            if age is not None and age > MAX_AGE_DAYS:
                continue
            if not any(w in section.lower() for w in COMMENT_WORDS):
                continue

            ad = (title + "\n" + clean_ad_text(ad_content(text, body)))[:600]
            prompt = (COMMENT_PROMPT.replace("{area}", HOME_AREA)
                      .replace("{ad}", ad).replace("{comments}", section[:2500]))
            state["ai"] += 1
            stats["ai"] += 1
            verdict = parse_ai_json(_ask(prompt))
            if verdict is None:
                state["seen"].pop(key, None)
                ai_fails += 1
                if ai_fails >= 3:
                    return "ИИ сейчас недоступен"
                continue
            ai_fails = 0
            if verdict["client"] and verdict["score"] >= MIN_SCORE:
                comment = (verdict["text"] or section)[:500].strip()
                lines = [f"💬 Комментарий-заказчик · оценка {verdict['score']:.0f}/10"]
                if verdict["summary"]:
                    lines.append("Суть: " + verdict["summary"])
                lines += ["", "📝 " + comment, ""]
                phones = find_phones(section)
                if phones:
                    lines.append("📞 " + ", ".join(phones))
                lines.append("🔗 " + url + "#comments")
                lines.append("Под объявлением: " + clean_ad_text(ad_content(text, body))[:100].strip() + "...")
                _send("\n".join(lines))
                state["sent"] += 1
                stats["c_sent"] += 1
            _save_state()
        _save_state()
    return ""


def scan_once(manual=False):
    if not _lock.acquire(blocking=False):
        return "Поиск уже идёт, подожди немного."
    try:
        _roll_day()
        prev_scan = state.get("last_scan", "")
        stats = {"new": 0, "old": 0, "ai": 0, "sent": 0, "c_pages": 0, "c_sent": 0}
        limit_new = MAX_NEW_PER_SOURCE_MANUAL if manual else MAX_NEW_PER_SOURCE
        stop_reason = ""
        ai_fails = 0
        for src in SOURCES:
            if _is_blocked(src["name"]):
                continue
            for url in _collect_links(src, limit_new):
                if not manual and state["sent"] >= MAX_LEADS_PER_DAY:
                    stop_reason = "достигнут суточный лимит лидов"
                    break
                if state["requests"] >= MAX_REQUESTS_PER_DAY or state["ai"] >= MAX_AI_CALLS_PER_DAY:
                    stop_reason = "достигнут суточный лимит запросов"
                    break
                html, st = fetch(url, src["name"])
                if st == "blocked":
                    stop_reason = f"источник «{src['name']}» ограничил доступ"
                    break
                if st != "ok":
                    continue
                state["seen"][url] = int(time.time())
                title, text, _, body = parse_html(html)
                content = ad_content(text, body)

                age = ad_age_days(content)
                if age is not None and age > MAX_AGE_DAYS:
                    stats["old"] += 1
                    continue
                stats["new"] += 1
                if not prefilter(title, content):
                    continue

                ad = (title + "\n" + clean_ad_text(content))[:2000]
                prompt = AI_PROMPT.replace("{area}", HOME_AREA).replace("{ad}", ad)
                state["ai"] += 1
                stats["ai"] += 1
                verdict = parse_ai_json(_ask(prompt))
                if verdict is None:
                    # ИИ не ответил: ссылку оставляем на следующий раз, но после 3 сбоев подряд
                    # прекращаем, чтобы не жечь лимиты, пока ИИ лежит
                    state["seen"].pop(url, None)
                    ai_fails += 1
                    if ai_fails >= 3:
                        stop_reason = "ИИ сейчас недоступен"
                        break
                    continue
                ai_fails = 0
                if verdict["client"] and verdict["score"] >= MIN_SCORE:
                    _send(_format_lead(src, url, verdict, find_phones(content), content))
                    state["sent"] += 1
                    stats["sent"] += 1
                _save_state()
            _save_state()

        if not stop_reason:
            stop_reason = _scan_comments(manual, stats)

        state["last_scan"] = _now().strftime("%d.%m %H:%M")
        _save_state()

        since = f" (с прошлого захода {prev_scan})" if prev_scan else ""
        if stats["sent"]:
            msg = f"✅ Готово: найдено {stats['sent']} из {stats['new']} новых объявлений{since}."
        elif stats["new"]:
            msg = f"Просмотрел {stats['new']} новых объявлений{since}, подходящих заказчиков нет."
        else:
            msg = f"Новых объявлений с прошлого захода нет{since}."
        if stats["c_pages"]:
            msg += (f"\n💬 Комментарии: открыто страниц {stats['c_pages']}, "
                    f"подходящих заказчиков {stats['c_sent']}.")
        if stop_reason:
            msg += f"\nОстановился: {stop_reason}."
        return msg
    finally:
        _lock.release()


def stats_text():
    _roll_day()
    blocked = [n for n in state["blocked"] if _is_blocked(n)]
    configured = [s["name"] for s in SOURCES]
    return (
        f"📊 Сегодня: лидов {state['sent']}/{MAX_LEADS_PER_DAY}, "
        f"запросов к сайтам {state['requests']}/{MAX_REQUESTS_PER_DAY}, "
        f"вызовов ИИ {state['ai']}/{MAX_AI_CALLS_PER_DAY}.\n"
        f"Последний заход: {state.get('last_scan') or 'ещё не было'}.\n"
        f"Источников настроено: {len(configured)}"
        + (f"\nОтключены на сутки: {', '.join(blocked)}" if blocked else "")
    )


def scan_async():
    def job():
        try:
            _send(scan_once(manual=True))
        except Exception as e:
            _log(f"ошибка ручного прохода: {type(e).__name__}: {e}")
            _send("⚠️ Поиск завершился с ошибкой.")
    threading.Thread(target=job, daemon=True).start()


def _loop():
    time.sleep(30)
    while True:
        try:
            _roll_day()
            if ACTIVE_FROM <= _now().hour < ACTIVE_TO and state["sent"] < MAX_LEADS_PER_DAY:
                scan_once()
        except Exception as e:
            _log(f"ошибка прохода: {type(e).__name__}: {e}")
        time.sleep(SCAN_INTERVAL + random.uniform(-600, 600))


def start(ask_func, send_func):
    global _ask, _send
    _ask, _send = ask_func, send_func
    threading.Thread(target=_loop, daemon=True).start()
    _log("фоновый поиск лидов запущен")
