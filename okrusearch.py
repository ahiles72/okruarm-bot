"""
okrusearch.py — поиск объявлений на okru.ru по слову (на самом сайте поиска нет).
Бот подбирает рубрики под слово («велосипед» -> «Коляски, автокресла, велосипеды»), читает свежие страницы
рубрик и оставляет объявления, где есть твоё слово. Можно добавить цену: «ноутбук до 20000».
Только чтение открытых страниц, с паузами, как обычный посетитель.
"""
import html as _html
import random
import re
import time
import urllib.robotparser

import requests

BASE = "https://okru.ru"
PAGES_PER_CAT = 3          # страниц по 50 объявлений в каждой рубрике
MAX_CATS = 4
PAUSE = (1.2, 2.5)
MAX_SHOW = 10

# (корни слов, [рубрики])
CATS = [
    (("велосипед", "велик", "коляск", "автокресл", "самокат"), ["kolyaski-avtokresla-velosipedy"]),
    (("ноутбук", "макбук", "macbook"), ["noutbuki"]),
    (("планшет", "ipad", "айпад"), ["planeshty"]),
    (("компьютер", "системник", "системный блок", "монитор", "пк"), ["stacionarnyepk", "komplektuyuschie", "kompyutery"]),
    (("видеокарт", "процессор", "оперативн", "материнск", "жестк", "ssd", "комплектующ"), ["komplektuyuschie"]),
    (("приставк", "playstation", "xbox", "ps4", "ps5", "плейстейшн", "игров"), ["igrovie-pristavki"]),
    (("телефон", "айфон", "iphone", "смартфон", "самсунг", "samsung", "xiaomi", "редми"), ["mobile"]),
    (("холодильник", "стиральн", "микроволнов", "пылесос", "плита", "бытов", "кондиционер", "телевизор"), ["bytovaya-tehnika"]),
    (("машин", "авто", "лада", "ваз", "легков", "иномарк", "kia", "тойота", "газель"), ["legkovye", "otechestvennye", "inomarki"]),
    (("грузов", "камаз", "фура", "прицеп"), ["gruzovye"]),
    (("мотоцикл", "скутер", "мопед", "квадроцикл", "мото"), ["motocikly"]),
    (("запчаст", "двигател", "кузов", "бампер"), ["avtozapchasti", "dvigatel", "kuzov-hodovaya"]),
    (("колес", "шин", "резин", "диск"), ["kolesa-rezina"]),
    (("гараж",), ["garazhi"]),
    (("мебел", "диван", "кроват", "шкаф", "стол", "стул", "кресл", "кухн", "матрас"), ["mebel"]),
    (("инструмент", "болгарк", "шуруповерт", "перфоратор", "сварочн", "стройматериал", "доск", "кирпич", "цемент"),
     ["stroymaterialy-instrumenty"]),
    (("музыкальн", "гитар", "синтезатор", "колонк", "микрофон", "пианино"), ["muz-instrumenty"]),
    (("рыбалк", "охот", "палатк", "спиннинг", "спорт", "гантел", "тренажер", "тренажёр"), ["sport"]),
    (("собак", "щенок", "кошк", "котен", "котён", "животн", "корм"), ["zhivotnye"]),
    (("дом", "дача", "участок", "земл"), ["doma-zhakty-taunhausy", "dachi-haty-zemlya"]),
    (("одежд", "куртк", "обув", "кроссовк", "платье"), ["odezhda-obuv"]),
    (("игрушк",), ["igrushki"]),
]
# слова, которые не ищем в тексте
FILLER = {"куплю", "купить", "хочу", "мне", "найди", "найти", "поищи", "ищу", "нужен", "нужна", "нужно",
          "продам", "продаю", "цена", "руб", "рублей", "до", "не", "дороже", "дешевле", "за", "в", "на", "и"}
UA = ("Mozilla/5.0 (Linux; Android 13; SM-A505F) AppleWebKit/537.36 (KHTML, like Gecko) "
      "Chrome/124.0 Mobile Safari/537.36")
_http = requests.Session()
_robots = {}


def parse_query(q):
    """-> (слова, макс.цена или None)"""
    q = (q or "").lower().replace("ё", "е")
    price = None
    m = re.search(r"(?:до|не дороже|дешевле|макс\w*)\s*(\d[\d\s]*)\s*(тыс|к\b|k\b)?", q)
    if m:
        n = int(re.sub(r"\s", "", m.group(1)) or 0)
        if m.group(2):
            n *= 1000
        price = n or None
        q = q[:m.start()] + " " + q[m.end():]
    words = [w for w in re.findall(r"[a-zа-я0-9]+", q) if w not in FILLER and len(w) >= 2]
    return words, price


SYN = {"компьют": ["системн", "системник", " пк", "пк ", "монобло", "игровой пк", "десктоп"],
       "ноутб": ["макбук", "macbook", "ультрабук", "нетбук"],
       "велосип": ["велик", "bmx", "mtb", "горный", "шоссейн"],
       "телеф": ["смартфон", "iphone", "айфон", "samsung", "самсунг", "xiaomi", "redmi", "honor", "realme"],
       "смартф": ["телефон", "iphone", "айфон", "samsung", "самсунг", "xiaomi", "redmi"],
       "холодил": ["холодильник", "морозильн"],
       "телевиз": ["тв ", "smart tv", "телек"]}


def matches(low, stems):
    for s in stems:
        if s in low:
            continue
        if any(x in low for x in SYN.get(s, [])):
            continue
        return False
    return True


def stem(w):
    return w[:max(4, len(w) - 2)] if len(w) > 4 else w


def pick_cats(words):
    found = []
    for w in words:
        for roots, slugs in CATS:
            if any(w.startswith(r) or r.startswith(w) and len(w) >= 4 for r in roots):
                for s in slugs:
                    if s not in found:
                        found.append(s)
    return found[:MAX_CATS]


def known_topics():
    return ", ".join(sorted({roots[0] for roots, _ in CATS}))


def _robots_ok(url):
    rp = _robots.get(BASE)
    if rp is None:
        rp = urllib.robotparser.RobotFileParser()
        try:
            r = _http.get(BASE + "/robots.txt", headers={"User-Agent": UA}, timeout=15)
            rp.parse(r.text.splitlines() if r.status_code == 200 else [])
        except requests.RequestException:
            rp.parse([])
        _robots[BASE] = rp
    try:
        return rp.can_fetch("*", url)
    except Exception:
        return True


def fetch(url):
    if not _robots_ok(url):
        return None, "robots"
    time.sleep(random.uniform(*PAUSE))
    try:
        r = _http.get(url, headers={"User-Agent": UA, "Accept-Language": "ru-RU,ru;q=0.9"}, timeout=25)
    except requests.RequestException as e:
        return None, "net:" + type(e).__name__
    if r.status_code in (403, 429):
        return None, f"blocked:{r.status_code}"
    if r.status_code != 200:
        return None, f"http:{r.status_code}"
    if r.encoding in (None, "ISO-8859-1"):
        r.encoding = r.apparent_encoding
    return r.text, "ok"


def to_text(raw):
    raw = re.sub(r"(?is)<(script|style|noscript).*?</\1>", " ", raw)
    raw = re.sub(r"(?i)<br\s*/?>|</p>|</div>|</li>|</tr>", "\n", raw)
    raw = re.sub(r"(?s)<[^>]+>", " ", raw)
    return _html.unescape(raw)


DATE_RE = re.compile(r"(Сегодня(?:,?\s*\d{1,2}:\d{2})?|Вчера(?:,?\s*\d{1,2}:\d{2})?|\d{1,2}\s+[а-яё]+\s+\d{4}(?:,?\s*\d{1,2}:\d{2})?)",
                     re.I)
PRICE_RE = re.compile(r"Цена:\s*([\d\s]+?)\s*руб", re.I)


def strip_common_title(ads):
    """Заголовок рубрики («Продаю компьютерные комплектующие и другое») повторяется в начале многих объявлений.
    Находим общее начало у 40%+ объявлений страницы и отрезаем его, пока почти все они его разделяют:
    иначе слово из заголовка подходит любому объявлению."""
    if len(ads) < 4:
        return ads
    toks = [a["text"].split() for a in ads]
    low = [[w.lower() for w in t] for t in toks]
    cnt = {}
    for t in low:
        if len(t) > 2:
            cnt[tuple(t[:2])] = cnt.get(tuple(t[:2]), 0) + 1
    if not cnt:
        return ads
    pref, n0 = max(cnt.items(), key=lambda x: x[1])
    if n0 < max(3, int(len(ads) * 0.4)):
        return ads
    group = [i for i, t in enumerate(low) if len(t) > 2 and tuple(t[:2]) == pref]
    k = 2
    while k < 10:
        nxt = {}
        for i in group:
            if len(low[i]) > k + 1:
                nxt[low[i][k]] = nxt.get(low[i][k], 0) + 1
        if not nxt:
            break
        w, n = max(nxt.items(), key=lambda x: x[1])
        if n < 0.8 * n0:
            break
        pref = pref + (w,)
        group = [i for i in group if len(low[i]) > k + 1 and low[i][k] == w]
        k += 1
    for i, t in enumerate(low):
        if len(t) > len(pref) and tuple(t[:len(pref)]) == pref:
            ads[i]["text"] = " ".join(toks[i][len(pref):])
    return ads


def parse_ads(raw, slug):
    """Возвращает список объявлений {id, text, price, date, url}."""
    links = {}
    for href, ad_id in re.findall(r'href="([^"#?]*?/(\d{5,}))"', raw):
        if slug in href or ad_id not in links:
            links[ad_id] = href
    # заголовок рубрики повторяется в каждом объявлении: убираем, иначе любое слово из него подойдёт всем
    raw = re.sub(r'(?is)<a[^>]+href="(?:https?://okru\.ru)?/%s(?:\?[^"]*)?"[^>]*>.*?</a>' % re.escape(slug), " ", raw)
    text = re.sub(r"[ \t\r\f\v]+", " ", to_text(raw))
    parts = re.split(r"№\s*(\d{5,})", text)
    ads = []
    for i in range(1, len(parts) - 1, 2):
        ad_id, body = parts[i], re.sub(r"\s+", " ", parts[i + 1]).strip()
        if len(body) < 12:
            continue
        pm = PRICE_RE.search(body)
        price = int(re.sub(r"\s", "", pm.group(1))) if pm and re.sub(r"\s", "", pm.group(1)).isdigit() else None
        dm = DATE_RE.search(body)
        desc = body[:pm.start()].strip() if pm else body[:300]
        href = links.get(ad_id) or f"/{slug}/prodam/{ad_id}"
        url = href if href.startswith("http") else BASE + href
        ads.append({"id": ad_id, "text": desc, "price": price, "date": dm.group(1) if dm else "", "url": url})
    return strip_common_title(ads)


JUNK = ["скупка", "скупаем", "скупк", "выкуп", "сервисн", "ремонтируем", "ремонт ноутбук", "ремонт компьютер",
        "ремонт телефон", "ремонт техники", "услуги по ремонту", "услуг", "запчаст", "аренд", "рассрочк",
        "в кредит", "трейд-ин", "trade-in"]


def kind_of(url):
    """По адресу объявления: sell (продам), buy (куплю), swap (меняю), other."""
    m = re.search(r"/([a-z\-]+)/\d+/?$", url or "")
    seg = m.group(1) if m else ""
    if seg == "prodam":
        return "sell"
    if seg in ("kyply", "kuplyu", "kupit"):
        return "buy"
    if seg in ("menyau", "obmen"):
        return "swap"
    return "other"


ACCESS = ["сумк", "чехол", "рюкзак", "зарядк", "блок питания", "аккумулятор", "батаре", "клавиатур", "мышь", "мыши",
          "подставк", "кулер", "наклейк", "защитн", "кабель", "переходник", "адаптер"]


def is_junk(low, stems):
    head = low[:220]
    # аксессуар названа раньше самого товара: «сумка для ноутбука», «зарядка на ноутбук»
    pos = [head.find(s) for s in stems if len(s) >= 4 and head.find(s) >= 0]
    if pos:
        first = min(pos)
        for acc in ACCESS:
            i = head.find(acc)
            if 0 <= i < first and not any(acc in s or s in acc for s in stems):
                return True
    for j in JUNK:
        if any(s in j or j.startswith(s) for s in stems if len(s) >= 4):
            continue                      # человек сам ищет это слово (например, «запчасти»)
        if j in head:
            return True
    return False


def _find_ask():
    import sys
    for name in ("__main__", "bot_core"):
        m = sys.modules.get(name)
        if m is not None and hasattr(m, "ask_ai_once"):
            return m.ask_ai_once
    return None


def ai_pick(query, hits, ask):
    """Второй проход: ИИ оставляет только частные продажи искомого товара. При сбое возвращает hits без изменений."""
    if ask is None or len(hits) < 3:
        return hits, ""
    chunk = hits[:25]
    body = "\n".join(f"[{n}] {a['text'][:260]} | цена: {a['price'] or 'не указана'}" for n, a in enumerate(chunk, 1))
    prompt = (f"Человек хочет КУПИТЬ: «{query}». Ниже объявления с доски. Выбери номера только тех, где частное лицо "
              "или магазин ПРОДАЁТ именно этот товар. НЕ выбирай: скупку и выкуп, ремонт и сервисные центры, "
              "объявления о покупке, аксессуары и запчасти, другие товары, объявления без продажи. "
              "Ответь ТОЛЬКО номерами через запятую, например: 2,5,7. Если подходящих нет: 0.\n\n" + body)
    try:
        ans = ask(prompt)
    except BaseException:
        ans = None
    if not ans:
        return hits, "ИИ не ответил, показываю по правилам."
    nums = sorted({int(x) for x in re.findall(r"\d+", ans) if 0 < int(x) <= len(chunk)})
    if not nums:
        return hits, "ИИ ничего не выбрал, показываю по правилам."
    picked = [chunk[n - 1] for n in nums]
    return picked + hits[25:], f"ИИ-проверка: оставил {len(picked)} из {len(chunk)}."


def search(query, ask=None):
    """-> (список сообщений для отправки)"""
    words, max_price = parse_query(query)
    if not words:
        return ["Напиши, что искать, например: велосипед или ноутбук до 20000."]
    cats = pick_cats(words)
    if not cats:
        return [f"Не знаю, в какой рубрике Окру искать «{' '.join(words)}». Умею: {known_topics()}. "
                "Попробуй другое слово."]
    want = "buy" if re.search(r"прода[мюё]", (query or "").lower()) else "sell"   # «продам ноутбук» = ищу покупателей
    stems = [stem(w) for w in words if pick_cats([w]) or len(w) >= 4]
    seen, hits, loose, notes, total_ads = set(), [], [], [], 0
    wrong_kind = junk = 0
    for slug in cats:
        for p in range(1, PAGES_PER_CAT + 1):
            url = f"{BASE}/{slug}" + (f"?str={p}" if p > 1 else "")
            raw, st = fetch(url)
            if st != "ok":
                notes.append(f"{slug} стр.{p}: {st}")
                if st.startswith("blocked") or st == "robots":
                    break
                continue
            ads = parse_ads(raw, slug)
            total_ads += len(ads)
            if not ads:
                break
            for a in ads:
                if a["id"] in seen:
                    continue
                seen.add(a["id"])
                k = kind_of(a["url"])
                if k in ("sell", "buy", "swap") and k != want:
                    wrong_kind += 1
                    continue
                low = a["text"].lower().replace("ё", "е")
                if is_junk(low, stems):
                    junk += 1
                    continue
                if max_price and a["price"] and a["price"] > max_price:
                    continue
                loose.append(a)
                if stems and not matches(low, stems):
                    continue
                hits.append(a)
    out = []
    strict = bool(hits)
    if not hits:
        hits = loose
    if total_ads == 0:
        return ["⚠️ Не смог прочитать страницы Окру (" + "; ".join(notes[:3]) + "). Проверь интернет/VPN и повтори. "
                "Если так каждый раз, напиши мне: сайт мог поменять вид."]
    ai_note = ""
    if strict and want == "sell":
        hits, ai_note = ai_pick(" ".join(words), hits, ask if ask is not None else _find_ask())
    what = "продают" if want == "sell" else "хотят купить (ищешь покупателей)"
    head = (f"🔎 «{' '.join(words)}»" + (f" до {max_price} руб." if max_price else "") +
            f": просмотрел {total_ads}, показываю тех, кто {what}: {len(hits)}. "
            f"Отсеял {wrong_kind} объявлений не того типа и {junk} рекламы сервисов/скупки." + (" " + ai_note if ai_note else ""))
    if not strict and hits:
        head += " Точного совпадения со словом нет, показываю свежие объявления рубрики."
    out.append(head)
    for a in hits[:MAX_SHOW]:
        line = f"№{a['id']}: {a['text'][:220]}"
        meta = " · ".join(x for x in (f"💰 {a['price']} руб." if a["price"] else "цена не указана", a["date"]) if x)
        out.append(f"{line}\n{meta}\n{a['url']}")
    if len(hits) > MAX_SHOW:
        out.append(f"Показаны первые {MAX_SHOW} из {len(hits)}. Уточни слово или цену, чтобы сузить.")
    if not hits:
        out.append("Ничего подходящего. Попробуй другое слово или убери ограничение по цене.")
    return out
