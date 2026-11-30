"""
sitecheck.py — оценка посещаемости сайта и вероятности накрутки / ботов.
Источник: открытые оценочные данные SimilarWeb (бесплатно, без ключей).
Запуск вручную:  python sitecheck.py okru.ru
В боте: кнопка «📈 Проверка сайта».
Честно: SimilarWeb отдаёт только месячные визиты за последние ~3 месяца. «В сутки», «за неделю»
и «за год» здесь пересчитываются из них (это оценка). Вероятность накрутки — эвристика по
косвенным признакам, а не доказательство.
"""
import calendar
import html
import re
import sys
from urllib.parse import urlparse

import requests

try:
    import config
except ImportError:
    config = None

HEADERS = {
    "User-Agent": "Mozilla/5.0 (X11; Linux x86_64; rv:133.0) Gecko/20100101 Firefox/133.0",
    "Accept": "application/json",
}


def cfg(name, default=None):
    return getattr(config, name, default) if config else default


def clean_domain(text):
    t = (text or "").strip().lower()
    if "://" in t:
        t = urlparse(t).netloc
    t = t.split("/")[0].split("?")[0].split(":")[0]
    if t.startswith("www."):
        t = t[4:]
    return t


def valid_domain(d):
    return bool(re.fullmatch(r"[a-zа-яё0-9-]+(\.[a-zа-яё0-9-]+)+", d or ""))


HEADER_SETS = [
    HEADERS,
    {"User-Agent": "Mozilla/5.0 (Linux; Android 13; SM-A525F) AppleWebKit/537.36 (KHTML, like Gecko) "
                   "Chrome/124.0.0.0 Mobile Safari/537.36",
     "Accept": "application/json, text/plain, */*", "Referer": "https://www.similarweb.com/",
     "Accept-Language": "ru-RU,ru;q=0.9,en;q=0.8"},
    {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
                   "Chrome/124.0.0.0 Safari/537.36",
     "Accept": "application/json", "Referer": "https://www.similarweb.com/website/" ,
     "Origin": "https://www.similarweb.com"},
]


def fetch(domain):
    """Возвращает (данные, причина_отказа). Пробует несколько вариантов запроса."""
    import time
    codes = []
    for i, h in enumerate(HEADER_SETS[:1]):
        try:
            r = requests.get("https://data.similarweb.com/api/v1/data", params={"domain": domain},
                             headers=h, timeout=20)
        except Exception as e:
            return None, f"нет связи с SimilarWeb ({type(e).__name__}); проверь VPN"
        codes.append(r.status_code)
        if r.status_code == 200:
            try:
                d = r.json()
            except Exception:
                return None, "SimilarWeb вернул непонятный ответ."
            if not d.get("EstimatedMonthlyVisits"):
                return None, "по этому сайту у SimilarWeb нет статистики (сайт слишком маленький)."
            return d, ""
        if r.status_code in (404, 400):
            return None, "SimilarWeb не знает этот сайт (слишком маленький)."
        if i < len(HEADER_SETS) - 1:
            time.sleep(3)
    return None, "SimilarWeb не пустил с этого адреса (код %s) — чаще всего блокирует VPN-адрес" % ", ".join(map(str, codes))


def _num(x, default=None):
    try:
        return float(x)
    except (TypeError, ValueError):
        return default


def _share(v):
    v = _num(v)
    if v is None:
        return None
    return v * 100 if v <= 1.0 else v


def fmt(n):
    return f"{int(round(n)):,}".replace(",", " ")


def periods(data):
    """Оценки визитов по периодам из месячных данных."""
    months = sorted((k, _num(v, 0)) for k, v in data["EstimatedMonthlyVisits"].items())
    last_key, last = months[-1]
    try:
        y, m = int(last_key[:4]), int(last_key[5:7])
        days = calendar.monthrange(y, m)[1]
    except Exception:
        days = 30
    avg = sum(v for _, v in months) / len(months)
    return {
        "months": months, "last_key": last_key, "last": last, "days": days, "avg": avg,
        "day": last / days, "week": last / days * 7, "month": last, "year": avg * 12,
    }


def bot_score(data, p):
    """Эвристика 0..100 и список причин. Не доказательство накрутки."""
    score, why = 0, []
    eng = data.get("Engagments") or data.get("Engagements") or {}
    bounce = _share(eng.get("BounceRate"))
    tos = _num(eng.get("TimeOnSite"))
    ppv = _num(eng.get("PagePerVisit"))
    src = data.get("TrafficSources") or {}
    direct = _share(src.get("Direct"))
    search = _share(src.get("Search")) or 0
    social = _share(src.get("Social")) or 0
    refs = _share(src.get("Referrals")) or 0

    if direct is not None:
        if direct > 75:
            score += 20
            why.append(f"почти весь трафик «прямой» ({direct:.0f}%): ботам так проще, чем людям из поиска")
        elif direct > 55:
            score += 10
            why.append(f"много «прямого» трафика ({direct:.0f}%)")
    if bounce is not None:
        if bounce > 90 or bounce < 15:
            score += 15
            why.append(f"отказы {bounce:.0f}% — слишком крайнее значение для живых людей")
    if tos is not None:
        if tos < 20:
            score += 15
            why.append(f"на сайте в среднем {tos:.0f} сек — очень мало")
        elif tos > 1800:
            score += 5
            why.append("время на сайте нереально большое")
    if ppv is not None:
        if ppv < 1.15:
            score += 10
            why.append(f"{ppv:.1f} стр. за визит — люди почти ничего не открывают")
        elif ppv > 20:
            score += 10
            why.append(f"{ppv:.0f} стр. за визит — подозрительно много")
    ms = p["months"]
    if len(ms) >= 2 and ms[-2][1] > 0:
        growth = (ms[-1][1] - ms[-2][1]) / ms[-2][1] * 100
        if growth > 100:
            score += 20
            why.append(f"рост за месяц {growth:+.0f}% — резкий скачок")
        elif growth > 50:
            score += 10
            why.append(f"рост за месяц {growth:+.0f}%")
    if p["last"] > 100000 and (search + social + refs) < 10 and direct is not None:
        score += 10
        why.append("мало поиска, соцсетей и ссылок при большом трафике")
    score = min(score, 100)
    level = "низкая" if score < 25 else "средняя" if score < 50 else "высокая"
    if not why:
        why.append("явных признаков накрутки в доступных данных нет")
    return score, level, why


def build_report(domain, data):
    p = periods(data)
    score, level, why = bot_score(data, p)
    eng = data.get("Engagments") or data.get("Engagements") or {}
    rows = [
        ("В сутки (≈)", fmt(p["day"])),
        ("За неделю (≈)", fmt(p["week"])),
        (f"За месяц ({p['last_key'][:7]})", fmt(p["month"])),
        (f"За год (≈ по {len(p['months'])} мес.)", fmt(p["year"])),
    ]
    w = max(len(a) for a, _ in rows)
    table = "\n".join(f"{a.ljust(w)}  {b:>12}" for a, b in rows)
    lines = [f"📊 <b>{html.escape(domain)}</b> — оценка посещаемости", "", f"<pre>{html.escape(table)}</pre>"]
    mm = "  ".join(f"{k[:7]}: {fmt(v)}" for k, v in p["months"])
    lines.append(f"Помесячно: {html.escape(mm)}")
    extra = []
    b = _share(eng.get("BounceRate"))
    if b is not None:
        extra.append(f"отказы {b:.0f}%")
    t = _num(eng.get("TimeOnSite"))
    if t is not None:
        extra.append(f"на сайте {t:.0f} сек")
    pp = _num(eng.get("PagePerVisit"))
    if pp is not None:
        extra.append(f"{pp:.1f} стр./визит")
    rank = (data.get("GlobalRank") or {}).get("Rank")
    if rank:
        extra.append(f"мировой рейтинг #{fmt(rank)}")
    if extra:
        lines.append("Поведение: " + ", ".join(extra))
    tops = data.get("TopCountryShares") or []
    if tops:
        lines.append("Страны: " + ", ".join(f"{c.get('CountryCode', '?')} {(_share(c.get('Value')) or 0):.0f}%" for c in tops[:4]))
    icon = {"низкая": "🟢", "средняя": "🟡", "высокая": "🔴"}[level]
    lines += ["", f"{icon} <b>Вероятность накрутки / ботов: {level} ({score} из 100)</b>"]
    lines += [f"• {html.escape(x)}" for x in why]
    lines += ["", "<i>Данные SimilarWeb — оценочные. Сутки, неделя и год пересчитаны из месячных визитов. "
                  "Вероятность — эвристика по косвенным признакам, не доказательство.</i>"]
    return "\n".join(lines)


def fetch_tranco(domain):
    """История рейтинга сайта в открытом списке Tranco (ниже = популярнее). None, если сайта нет в топ-1 млн."""
    try:
        r = requests.get(f"https://tranco-list.eu/api/ranks/domain/{domain}", timeout=20)
        if r.status_code != 200:
            return None
        ranks = [(x.get("date"), int(x.get("rank"))) for x in (r.json().get("ranks") or []) if x.get("rank")]
        return sorted(ranks) or None
    except Exception:
        return None


def fetch_age_days(domain):
    """Возраст домена в днях по RDAP (бесплатно). None, если узнать не удалось."""
    import datetime
    urls = [f"https://rdap.org/domain/{domain}"]
    if domain.endswith(".ru") or domain.endswith(".рф"):
        urls.insert(0, f"https://rdap.tcinet.ru/domain/{domain}")
    for u in urls:
        try:
            r = requests.get(u, timeout=20, headers={"Accept": "application/rdap+json"}, allow_redirects=True)
            if r.status_code != 200:
                continue
            for ev in r.json().get("events", []):
                if ev.get("eventAction") == "registration" and ev.get("eventDate"):
                    d = datetime.datetime.fromisoformat(ev["eventDate"].replace("Z", "+00:00"))
                    return max((datetime.datetime.now(datetime.timezone.utc) - d).days, 0)
        except Exception:
            continue
    return None


def fallback_report(domain, sw_reason):
    ranks = fetch_tranco(domain)
    age = fetch_age_days(domain)
    score, why = 0, []
    lines = [f"📊 <b>{html.escape(domain)}</b> — запасная оценка", "",
             "🔄 <b>Переключи VPN на другой сервер и отправь адрес ещё раз через минуту</b> — "
             "тогда будет полная таблица с визитами.", "",
             f"{html.escape(sw_reason)}. Пока ниже косвенные признаки по открытым данным (без точных визитов)."]
    if ranks:
        first, last = ranks[0][1], ranks[-1][1]
        best, worst = min(r for _, r in ranks), max(r for _, r in ranks)
        lines.append(f"🏆 Рейтинг в списке Tranco: #{fmt(last)} (в начале периода #{fmt(first)}; лучший #{fmt(best)}, худший #{fmt(worst)})")
        if last < 10000:
            lines.append("Сайт очень популярный (топ-10 тысяч мира).")
        elif last < 100000:
            lines.append("Сайт заметный (топ-100 тысяч мира).")
        else:
            lines.append("Сайт в топ-1 млн мира, посещаемость небольшая или средняя.")
        if len(ranks) >= 2 and worst > 0 and worst / max(best, 1) > 2:
            score += 15
            why.append("рейтинг за период менялся больше чем в 2 раза — нестабильная посещаемость")
        if first > 0 and abs(first - last) / first > 0.5:
            score += 10
            why.append("рейтинг сильно сместился за период")
    else:
        lines.append("🏆 В открытом списке Tranco сайта нет (ниже топ-1 млн мира): посещаемость маленькая.")
    if age is not None:
        years = age / 365
        lines.append(f"📅 Возраст домена: {years:.1f} лет" if years >= 1 else f"📅 Возраст домена: {age} дн.")
        if age < 180 and ranks and ranks[-1][1] < 100000:
            score += 25
            why.append("домен молодой, а рейтинг уже высокий — так бывает при накрутке")
        elif age < 90:
            score += 5
            why.append("домен совсем новый")
    else:
        lines.append("📅 Возраст домена узнать не удалось.")
    level = "низкая" if score < 25 else "средняя" if score < 50 else "высокая"
    icon = {"низкая": "🟢", "средняя": "🟡", "высокая": "🔴"}[level]
    lines += ["", f"{icon} <b>Вероятность накрутки / ботов (по косвенным признакам): {level} ({score} из 100)</b>"]
    lines += [f"• {html.escape(x)}" for x in (why or ["явных признаков в доступных данных нет"])]
    lines += ["", "<i>Доверие к оценке низкое: данных мало.</i>"]
    return "\n".join(lines)


def check(text):
    domain = clean_domain(text)
    if not valid_domain(domain):
        return None, "Это не похоже на адрес сайта. Пример: okru.ru"
    data, why = fetch(domain)
    if not data:
        if "нет статистики" in why or "слишком маленький" in why:
            return domain, f"❌ {domain}: {why}"
        return domain, fallback_report(domain, why)
    return domain, build_report(domain, data)


def send(text):
    token, chat = cfg("TG_TOKEN"), cfg("ALLOWED_USER_ID")
    if not token or not chat:
        print(re.sub(r"<[^>]+>", "", text))
        return
    r = requests.post(f"https://api.telegram.org/bot{token}/sendMessage",
                      data={"chat_id": chat, "text": text, "parse_mode": "HTML",
                            "disable_web_page_preview": "true"}, timeout=30)
    if r.status_code != 200:  # на случай ошибки разметки — отправим без неё
        requests.post(f"https://api.telegram.org/bot{token}/sendMessage",
                      data={"chat_id": chat, "text": re.sub(r"<[^>]+>", "", text)}, timeout=30)


if __name__ == "__main__":
    arg = " ".join(sys.argv[1:]).strip()
    if not arg:
        raise SystemExit("Пример: python sitecheck.py okru.ru")
    _, out = check(arg)
    send(out)
