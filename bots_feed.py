"""
bots_feed.py — ищет заказчиков на Telegram-ботов и ИИ-агентов.
Два источника:
  1) поиск по всему открытому Telegram: свежие сообщения вида «нужен бот», «ищу разработчика бота»;
  2) сам находит публичные каналы и группы по темам (на разных языках) и читает их, НЕ вступая;
  3) Hacker News, Reddit, Хабр Фриланс.
Ничего не пишет, никуда не вступает, не отвечает. Присылает найденное тебе в чат бота.
Запуск:  python bots_feed.py        (за 48 часов)
         python bots_feed.py 120    (за 120 часов)
"""
import asyncio
import datetime
import html as html_mod
import os
import re
import sys
import time
from urllib.parse import quote

import requests

try:
    import config
except ImportError:
    config = None

SESSION = os.path.expanduser("~/tg_session")

# запросы для поиска по всему Telegram
QUERIES = [
    "нужен телеграм бот", "нужен telegram бот", "нужен бот для", "нужен чат-бот",
    "ищу разработчика бота", "требуется разработчик телеграм бота", "сделать телеграм бота",
    "разработать бота", "заказать бота", "нужен ИИ агент", "нужен ai агент",
    "нужен бот с ChatGPT", "нужна автоматизация telegram",
    # английский: заказы со всего мира
    "need a telegram bot", "looking for telegram bot developer", "hire telegram bot developer",
    "need a chatbot developer", "looking for ai agent developer", "hire ai agent developer",
    "need an ai agent", "build me a telegram bot", "telegram bot developer needed",
    "need automation developer", "looking for chatgpt bot developer", "need a discord bot",
    "freelance telegram bot", "need ai automation n8n",
]
# каналы с заказами для разработчиков (если какой-то не откроется, скрипт просто пропустит его)
CHANNELS = ["it_orders", "freelance_jobs_ru", "freetasks", "jobs_start",
            "frilanser_vacansii", "freelancce", "jobi_jobs", "proffreelancee"]

# поиск публичных каналов и групп по названию: бот сам находит новые источники (без вступления)
DISCOVER = ["заказы боты", "фриланс заказы", "фриланс", "работа для программистов", "заказы на разработку",
            "поиск исполнителей", "it заказы", "разработчики телеграм ботов", "чат-боты заказы", "ии агенты заказы",
            "freelance", "freelance jobs", "remote jobs", "telegram bot jobs", "telegram developers",
            "hire developer", "python jobs", "ai jobs", "automation jobs", "web3 jobs", "crypto jobs",
            "no code jobs", "n8n", "chatgpt jobs", "mini app developers", "bot developers"]
HARD_LIMIT = 300         # жёсткий предел на весь поиск в Telegram
BUDGET = 240             # секунд на поиск в Telegram, потом показываем то, что успели найти
MAX_DISCOVER = 45         # сколько найденных каналов просматривать за один запуск
MIN_MEMBERS = 300         # совсем маленькие каналы пропускаем
SKIP_TITLE = ["курс", "обучен", "школа", "академи", "course", "bootcamp", "giveaway", "casino", "bet", "signals", "сигнал"]

TOPIC_RE = re.compile(
    r"(?<![а-яёa-z])(бот(?:а|у|ом|е|ы|ов|ам|ами|ах)?|чат-?бот\w*|телеграм-?бот\w*|tg-?бот\w*|bot|bots|"
    r"агент(?:а|у|ом|е|ы|ов|ам)?|ии-?агент\w*|ai-?агент\w*|agent|ии|ai|gpt|чатгпт|chatgpt|нейросет\w*|нейронк\w*|"
    r"n8n|aiogram|telethon|mini ?app|мини-?апп\w*|automation|llm|openai|zapier|scraper)(?![а-яёa-z])", re.I)
DIGEST = ["дизайнер", "smm", "таргетолог", "копирайтер", "монтажер", "монтажёр", "photoshop", "#вакансия", "reels",
          "designer", "video editor", "copywriter"]
# покупатель: «нужен / ищу / looking for» рядом со словом про бота, агента, автоматизацию
BUY = re.compile(r"(нужен|нужна|нужны|нужно|ищу|ищем|требуется|требуются|необходим\w*|надо|хочу|заказать|заказ|"
                 r"need|needs|looking for|seeking|hire|hiring|wanted|want|require\w*|build me|"
                 r"сделать|разработать|создать|написать|настроить|доработать)"
                 r"[^\n]{0,80}?(бот|bot|агент|agent|автоматизац|automation|парсер|scraper|n8n|чат-?бот|chatbot|"
                 r"нейросет|chatgpt|gpt|mini ?app|мини-?апп)", re.I)
STRONG = re.compile(r"(?<![а-яёa-z])(бот\w*|чат-?бот\w*|телеграм-?бот\w*|tg-?бот\w*|bots?|агент\w*|ии-?агент\w*|ai-?агент\w*|"
                    r"agents?|chatgpt|gpt|чатгпт|нейросет\w*|n8n|aiogram|telethon|mini ?app|мини-?апп\w*|automation|автоматизац\w*|"
                    r"парсер\w*|scraper)(?![а-яёa-z])", re.I)
ASK = ["нужен", "нужна", "нужно", "ищу", "ищем", "требуется", "требуются", "надо", "необходим",
       "сделать", "разработать", "создать", "написать", "заказ", "заказать", "доработ", "бюджет", "оплат",
       "need", "looking for", "hire", "hiring", "wanted", "seeking", "require", "budget", "paid", "build me",
       "can anyone", "who can", "developer needed"]
# так пишут сами исполнители и рекламщики: это не заказчики
OFFER = ["пишу код", "делаю:", "делаю ", "я разработчик", "я программист", "python-разработчик |", "разработчик |", "мои работы", "беру заказы", "возьму", "выполню", "готов взять", "резюме", "#резюме", "ищу работу", "ищу заказы",
         "ищу клиентов", "от 1000", "превращаем идеи", "под любые задачи", "-10%", "обсудим", "мы создаём", "мы создаем", "наши разработчики",
         "делаю ботов", "разрабатываю", "создаю ботов", "пишу ботов", "предлагаю", "мои услуги", "наши услуги",
         "портфолио", "под ключ от", "студия", "мы делаем", "мы разрабатываем", "закажите у нас", "закажи у нас",
         "обращайтесь", "пишите в лс", "услуги по", "конструктор", "курс", "обучен", "научу", "мастер-класс",
         "вебинар", "подпишись", "розыгрыш", "скидк", "акция",
         "i can build", "i build", "i develop", "i will build", "i'll build", "my services", "portfolio", "dm me",
         "hire me", "available for", "we build", "we develop", "our services", "agency", "bootcamp", "course",
         "giveaway", "i make bots", "i create bots", "inbox me"]
BAD = ["набор в", "в команду", "в приватную", "баксов", "per week", "в неделю", "связк", "креатив", "creators", "influencer",
       "блогер", "tiktok", "seo ", " seo", "арбитраж трафика", "заработок на", "предоплат", "оплата вперёд", "оплата вперед", "вложени", "пассивн", "без опыта", "ставки", "ставку",
       "арбитраж", "схема", "пирамид", "депозит", "взнос", "залог", "наберём команду", "набираем команду",
       "быстрый заработок", "заработок от"]
NOT_IT = ["недвижим", "риелт", "риэлт", "квартир", "страхов", "турагент", "туроператор", "сварщ", "сварк",
          "электрик", "авто", "машин", "грузчик", "водител", "курьер", "няня", "уборк"]
MAX_SHOW = 15
PRICE = re.compile(r"(\d[\d\s.,]*\s?(?:₽|руб|р\.|тыс|k\b|к\b|\$|usd|usdt))", re.I)


def cfg(name, default=None):
    return getattr(config, name, default) if config else default


def clean(t, n=380):
    t = re.sub(r"\s+", " ", t or "").strip()
    return t if len(t) <= n else t[:n] + "…"


def classify(txt):
    """Возвращает 'ok', 'offer', 'bad' или 'no' (не про заказ на бота)."""
    low = (txt or "").lower()
    if len(low) < 25 or len(low) > 2500:
        return "no"
    if not TOPIC_RE.search(low) or not STRONG.search(low):
        return "no"
    if sum(1 for d in DIGEST if d in low) >= 2:
        return "no"                 # сборник вакансий для дизайнеров, SMM и т. п.
    if any(n in low for n in NOT_IT) and not re.search(r"телеграм|telegram|чат-?бот|aiogram|нейросет|chatgpt|gpt", low):
        return "no"
    if any(b in low for b in BAD):
        return "bad"
    if any(o in low for o in OFFER):
        return "offer"
    if not any(a in low for a in ASK) or not BUY.search(low):
        return "no"
    return "ok"


AI_OK = {"ok": True}


def ai_filter(items, note):
    """Просит ИИ оставить только настоящие заказы на разработку ботов/ИИ-агентов. Если ИИ недоступен,
    возвращает список как есть (note получит пояснение)."""
    if not items or cfg("AI_FILTER", True) is False:
        note.append("ИИ-проверка выключена.")
        return items
    try:
        import bot_core
        ask = bot_core.ask_ai_once
    except BaseException as e:
        note.append(f"ИИ-проверка недоступна ({type(e).__name__}), показываю по ключевым словам.")
        return items
    keep = []
    done = 0
    for i in range(0, len(items), 15):
        chunk = items[i:i + 15]
        body = "\n\n".join(f"[{n}] {clean(x[3], 400)}" for n, x in enumerate(chunk, 1))
        prompt = ("Ты помогаешь разработчику Telegram-ботов и ИИ-агентов отбирать заказы. Ниже сообщения из Telegram. "
                  "Выбери те, где человек или компания ЗАКАЗЫВАЕТ или, возможно, ищет исполнителя на разработку, доработку или "
                  "настройку Telegram-бота, чат-бота, ИИ-агента, парсера или автоматизации (если сомневаешься, выбирай). "
                  "Сообщения могут быть на английском. "
                  "НЕ выбирай: рекламу услуг исполнителей, курсы, вакансии других профессий (сварка, авто, строительство), "
                  "продажу, обсуждения, вопросы без заказа. Ответь ТОЛЬКО номерами через запятую, например: 1,4. "
                  "Если подходящих нет, ответь: 0.\n\n" + body)
        ans = None
        for attempt in range(2):
            try:
                ans = ask(prompt)
            except BaseException:
                ans = None
            if ans:
                break
            time.sleep(6)
        if not ans:
            keep.extend(chunk)          # ИИ не ответил: не теряем заказы
            continue
        done += 1
        nums = {int(x) for x in re.findall(r"\d+", ans) if 0 < int(x) <= len(chunk)}
        keep.extend(chunk[n - 1] for n in sorted(nums))
    if done == 0:
        AI_OK["ok"] = False
        note.append("ИИ не ответил (лимиты или нет связи), показываю по ключевым словам.")
    else:
        note.append(f"ИИ-проверка: из {len(items)} оставил {len(keep)}.")
    return keep


CYR = re.compile(r"[а-яё]", re.I)


def translate(items, note):
    """Сообщения не на русском переводит на русский (через ИИ). При сбое оставляет оригинал."""
    todo = [i for i, x in enumerate(items) if len(CYR.findall(x[3])) < max(5, len(x[3]) * 0.1)]
    if not todo:
        return items
    try:
        import bot_core
        ask = bot_core.ask_ai_once
    except BaseException:
        note.append("Перевод недоступен, показываю оригинал.")
        return items
    out = list(items)
    ok = 0
    for k in range(0, len(todo), 8):
        idx = todo[k:k + 8]
        body = "\n\n".join(f"[{n}] {clean(items[i][3], 500)}" for n, i in enumerate(idx, 1))
        prompt = ("Переведи каждое сообщение на русский язык кратко и точно, сохрани цены, сроки, имена и контакты. "
                  "Ответ строго в формате: [1] перевод, [2] перевод и так далее, без пояснений.\n\n" + body)
        try:
            ans = ask(prompt) or ""
        except BaseException:
            ans = ""
        parts = {int(n): t.strip() for n, t in re.findall(r"\[(\d+)\]\s*(.*?)(?=\n\s*\[\d+\]|\Z)", ans, re.S)}
        for n, i in enumerate(idx, 1):
            if parts.get(n):
                d, where, link, orig = items[i]
                out[i] = (d, where, link, f"🌐 {parts[n]}\n\nОригинал: {clean(orig, 160)}")
                ok += 1
    note.append(f"Перевод на русский: {ok} из {len(todo)}.")
    return out


BATCH_N = 4


def ai_batch(items, note):
    """ОДИН запрос к ИИ на несколько заказов сразу: вердикт (заказ или нет), перевод на русский и черновик отклика.
    Бесплатный ИИ даёт мало запросов в сутки, поэтому запрос один (максимум два, если первый не ответил).
    Возвращает {номер: (ok, перевод, черновик)} или None, если ИИ не ответил."""
    if not items:
        return {}
    try:
        import bot_core
    except BaseException as e:
        note.append(f"ИИ недоступен ({type(e).__name__}).")
        return None
    body = "\n\n".join(f"### {n}\n{clean(x[3], 550)}" for n, x in enumerate(items, 1))
    prompt = ("Ты помогаешь фрилансеру, который делает Telegram-ботов на Python (есть рабочий бот: сам ищет клиентов в "
              "каналах и на сайтах, поднимает объявления, отвечает с помощью ИИ). Ниже заказы из Telegram и с сайтов, "
              "могут быть на английском. Для КАЖДОГО заказа ответь строго в формате:\n"
              "### номер\nВЕРДИКТ: да или нет (да, если человек или компания ищет исполнителя на разработку бота, "
              "ИИ-агента, парсера или автоматизации; нет, если это реклама услуг, набор в команду, курсы, вакансия другой "
              "профессии или не заказ)\n"
              "ПЕРЕВОД: перевод заказа на русский в 1-3 предложениях (если заказ на русском, напиши «-»)\n"
              "ОТКЛИК: короткий отклик 4-6 предложений на языке заказа: поздоровайся, своими словами скажи, как понял "
              "задачу, предложи 2-3 шага, задай 2 уточняющих вопроса; цену и срок назови диапазоном только если в заказе "
              "есть бюджет, иначе напиши, что назовёшь после уточнения; опыт и портфолио не выдумывай; если заказ не на "
              "русском, добавь после отклика строку --- и русский перевод отклика. Для вердикта «нет» напиши ОТКЛИК: -\n\n"
              + body)
    ans, why = None, ""
    for attempt in range(2):
        ans, why = _ask_diag(bot_core, prompt)
        if ans and re.search(r"\d", ans):
            break
        time.sleep(8)
    if not ans:
        note.append(f"ИИ не ответил ({why or 'причина неизвестна'}). Показываю заказы без перевода и черновиков.")
        return None
    ans = ans.replace("*", "")
    out = {}
    heads = list(re.finditer(r"(?im)^[#\s\[]*(?:заказ|order)?\s*(\d+)\s*[\].:)#]*\s*$", ans))
    for i, h in enumerate(heads):
        t = ans[h.end(): heads[i + 1].start() if i + 1 < len(heads) else len(ans)]
        n = int(h.group(1))
        v = re.search(r"ВЕРДИКТ:\s*(\S+)", t, re.I)
        ru = re.search(r"ПЕРЕВОД:\s*(.*?)(?=\n\s*ОТКЛИК:|\Z)", t, re.S | re.I)
        dr = re.search(r"ОТКЛИК:\s*(.*)", t, re.S | re.I)
        ok = not (v and v.group(1).lower().startswith("нет"))
        ru = (ru.group(1).strip() if ru else "")
        dr = (dr.group(1).strip() if dr else "")
        out[n] = (ok, "" if ru in ("-", "—") else ru, "" if dr in ("-", "—") else dr[:1200])
    if not out:
        note.append("ИИ ответил не в нужном формате: " + clean(ans, 160))
        return None
    note.append(f"ИИ проверил {len(out)} из {len(items)} заказов одним запросом.")
    return out


def _ask_diag(bot_core, prompt):
    """Один запрос к ИИ с причиной сбоя: Gemini, потом OpenRouter. Возвращает (ответ, причина)."""
    ctx = [{"role": "user", "text": prompt}]
    reasons = []
    g = getattr(bot_core, "call_gemini_ex", None)
    o = getattr(bot_core, "call_openrouter_ex", None)
    try:
        if g and o:
            ans, gerr = g(ctx)
            if ans:
                return ans, ""
            reasons.append(f"Gemini: {clean(str(gerr), 90)}")
            res = o(ctx)
            if res and res[0]:
                return res[0], ""
            reasons.append(f"OpenRouter: {clean(str(res[2] if res and len(res) > 2 else ''), 110)}")
            return None, "; ".join(reasons)
        ans = bot_core.ask_ai_once(prompt)
        return ans, ("" if ans else "пустой ответ")
    except BaseException as e:
        return None, f"{type(e).__name__}"


def score(x):
    """Грубая оценка заказа без ИИ: бюджет, слова «нужен/ищу», сам бот в тексте."""
    t = x[3].lower()
    return (2 if PRICE.search(t) else 0) + min(3, sum(1 for a in ASK if a in t)) + (1 if re.search(r"бот|bot", t) else 0)


def price_of(txt):
    m = PRICE.search(txt or "")
    return clean(m.group(1), 20) if m else ""


def link_of(chat, mid):
    user = getattr(chat, "username", None)
    if user:
        return f"https://t.me/{user}/{mid}", f"@{user}"
    cid = getattr(chat, "id", None)
    title = getattr(chat, "title", None) or "чат"
    return (f"https://t.me/c/{cid}/{mid}" if cid else ""), title


async def collect(hours):
    from telethon import TelegramClient, errors

    api_id, api_hash = cfg("TG_API_ID"), cfg("TG_API_HASH")
    if not api_id or not api_hash:
        raise SystemExit("Сначала выполни: python setup_tg.py")
    client = TelegramClient(SESSION, int(api_id), api_hash)
    await client.connect()
    if not await client.is_user_authorized():
        raise SystemExit("Нет входа в Telegram. Выполни: python setup_tg.py")
    since = datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(hours=hours)
    seen, hits, offers, bad, notes = set(), [], 0, 0, []
    _P["hits"], _P["notes"] = hits, notes
    t0 = time.time()

    def out_of_time():
        return time.time() - t0 > BUDGET

    def take(m, chat):
        nonlocal offers, bad
        txt = m.message or ""
        key = re.sub(r"\W+", "", txt.lower())[:120]
        if not key or key in seen or m.date < since:
            return
        uname = (getattr(chat, "username", "") or "").lower()
        low_t = txt.lower()
        if uname.endswith("bot") or any(x in low_t for x in SELF_MARKS):
            return          # это чат с ботом или то, что бот прислал сам: не заказы
        seen.add(key)
        c = classify(txt)
        if c == "offer":
            offers += 1
        elif c == "bad":
            bad += 1
        elif c == "ok":
            link, where = link_of(chat, m.id)
            hits.append((m.date, where, link, txt))
            snd = getattr(m, "sender", None)
            if snd is not None and hasattr(snd, "first_name") and not getattr(snd, "bot", False) \
                    and getattr(snd, "username", None):
                CONTACTS[link] = snd.username

    try:
        for q in QUERIES:
            if out_of_time():
                notes.append("Поиск по фразам остановлен по времени.")
                break
            try:
                n = 0
                async for m in client.iter_messages(None, search=q, limit=40):
                    if m.date < since:
                        break
                    n += 1
                    take(m, getattr(m, "chat", None))
            except errors.FloodWaitError as e:
                notes.append(f"Telegram просит подождать {e.seconds} с, поиск остановлен раньше. Повтори позже.")
                break
            except Exception as e:
                notes.append(f"Поиск «{q}»: сбой ({type(e).__name__}).")
            await asyncio.sleep(2)
        # 1) ищем публичные каналы и группы по названию (вступать не нужно)
        found = {}
        try:
            from telethon.tl import functions, types
            for q in DISCOVER:
                if out_of_time():
                    break
                try:
                    res = await client(functions.contacts.SearchRequest(q=q, limit=25))
                except errors.FloodWaitError as e:
                    notes.append(f"Поиск каналов остановлен: Telegram просит подождать {e.seconds} с.")
                    break
                except Exception:
                    continue
                for c in res.chats:
                    uname = getattr(c, "username", None)
                    title = (getattr(c, "title", "") or "").lower()
                    members = getattr(c, "participants_count", 0) or 0
                    if (isinstance(c, types.Channel) and uname and uname not in found and members >= MIN_MEMBERS
                            and not any(w in title for w in SKIP_TITLE)):
                        found[uname] = members
                await asyncio.sleep(1.5)
        except Exception as e:
            notes.append(f"Поиск каналов: сбой ({type(e).__name__}).")
        extra = [u for u, _ in sorted(found.items(), key=lambda kv: -kv[1]) if u not in CHANNELS][:MAX_DISCOVER]
        # 2) читаем историю этих каналов и заданного списка, не вступая
        per_source = {}
        scanned = 0
        for ch in CHANNELS + extra:
            if out_of_time():
                notes.append("Чтение каналов остановлено по времени, показываю найденное.")
                break
            before = len(hits)
            try:
                chat = await client.get_entity(ch)
                async for m in client.iter_messages(chat, limit=120):
                    if m.date < since:
                        break
                    take(m, chat)
                scanned += 1
            except errors.FloodWaitError as e:
                notes.append(f"Telegram просит подождать {e.seconds} с на каналах.")
                break
            except Exception:
                pass
            if len(hits) > before:
                per_source[ch] = len(hits) - before
            await asyncio.sleep(1)
        notes.append(f"Найдено публичных каналов: {len(found)}, просмотрено: {scanned}.")
        if per_source:
            top = sorted(per_source.items(), key=lambda kv: -kv[1])[:5]
            notes.append("Где больше всего заказов: " + ", ".join(f"@{u} ({n})" for u, n in top) + ".")
        # 3) ищем контакт заказчика: ник из текста годится, только если это человек (не канал, группа или бот)
        hits.sort(key=lambda x: x[0], reverse=True)
        try:
            from telethon.tl import types as _ty
            for d, where, link, txt in hits[:MAX_DRAFT * 2]:
                if link in CONTACTS:
                    continue
                for u in contact_candidates(txt, where):
                    try:
                        ent = await client.get_entity(u)
                    except Exception:
                        continue
                    if isinstance(ent, _ty.User) and not ent.bot:
                        CONTACTS[link] = u
                        break
                    await asyncio.sleep(0.4)
        except Exception as e:
            notes.append(f"Контакты заказчиков не проверены ({type(e).__name__}).")
    finally:
        await client.disconnect()
    hits.sort(key=lambda x: x[0], reverse=True)
    return hits, offers, bad, notes


UA = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/120 Safari/537.36"}


def _get(url, **kw):
    return requests.get(url, headers=UA, timeout=25, **kw)


def collect_web(hours, notes):
    """Дополнительные источники без Telegram: Hacker News, Reddit (r/forhire), Habr Freelance.
    Каждый источник независим: если сайт не пускает, пишем пометку и идём дальше."""
    import html as _html
    import time as _time
    since_ts = _time.time() - hours * 3600
    hits, seen = [], set()

    def add(ts, where, link, txt):
        key = re.sub(r"\W+", "", txt.lower())[:120]
        if not key or key in seen:
            return
        seen.add(key)
        if classify(txt) == "ok":
            hits.append((datetime.datetime.fromtimestamp(ts, datetime.timezone.utc), where, link, txt))

    # Hacker News (мировые заказы и вакансии, открытый API)
    try:
        n = 0
        for q in ("telegram bot developer", "hire telegram bot", "ai agent developer freelance", "chatbot developer needed"):
            r = _get("https://hn.algolia.com/api/v1/search_by_date",
                     params={"query": q, "tags": "comment", "numericFilters": f"created_at_i>{int(since_ts)}",
                             "hitsPerPage": 30})
            for h in r.json().get("hits", []):
                txt = _html.unescape(re.sub(r"<[^>]+>", " ", h.get("comment_text") or ""))
                add(h.get("created_at_i") or since_ts, "Hacker News", f"https://news.ycombinator.com/item?id={h.get('objectID')}", txt)
                n += 1
        notes.append(f"Hacker News: просмотрено {n}.")
    except Exception as e:
        notes.append(f"Hacker News недоступен ({type(e).__name__}).")

    # Reddit: r/forhire и похожие (лента RSS)
    try:
        n = 0
        for sub in ("forhire", "slavelabour", "DoneDirtCheap"):
            for q in ("telegram bot", "chatbot", "ai agent"):
                r = _get(f"https://www.reddit.com/r/{sub}/search.rss",
                         params={"q": q, "restrict_sr": "on", "sort": "new", "t": "month"})
                if r.status_code != 200:
                    raise RuntimeError(f"код {r.status_code}")
                for e in re.findall(r"<entry>(.*?)</entry>", r.text, re.S):
                    t = _html.unescape(re.sub(r"<[^>]+>", " ", (re.search(r"<title>(.*?)</title>", e, re.S) or [0, ""])[1]))
                    body = _html.unescape(re.sub(r"<[^>]+>", " ", _html.unescape((re.search(r"<content[^>]*>(.*?)</content>", e, re.S) or [0, ""])[1])))
                    lm = re.search(r'<link[^>]*href="([^"]+)"', e)
                    um = re.search(r"<updated>(.*?)</updated>", e)
                    try:
                        ts = datetime.datetime.fromisoformat(um.group(1)).timestamp()
                    except Exception:
                        ts = since_ts
                    if ts < since_ts or "[for hire]" in t.lower():
                        continue
                    n += 1
                    add(ts, f"Reddit r/{sub}", lm.group(1) if lm else "", (t + ". " + body).strip())
        notes.append(f"Reddit: просмотрено {n}.")
    except Exception as e:
        notes.append(f"Reddit недоступен ({type(e).__name__}: {e}).")

    # Habr Freelance (русскоязычные заказы)
    try:
        n = 0
        for q in ("бот", "telegram бот", "ии агент"):
            r = _get("https://freelance.habr.com/tasks", params={"q": q})
            if r.status_code != 200:
                raise RuntimeError(f"код {r.status_code}")
            for href, title in re.findall(r'<a[^>]+href="(/tasks/\d+)"[^>]*>\s*([^<]{8,200}?)\s*</a>', r.text):
                title = _html.unescape(title)
                n += 1
                key = re.sub(r"\W+", "", title.lower())[:120]
                if key in seen or not TOPIC_RE.search(title.lower()) or any(o in title.lower() for o in OFFER):
                    continue
                seen.add(key)
                hits.append((datetime.datetime.now(datetime.timezone.utc), "Хабр Фриланс", "https://freelance.habr.com" + href, title))
        notes.append(f"Хабр Фриланс: просмотрено {n}.")
    except Exception as e:
        notes.append(f"Хабр Фриланс недоступен ({type(e).__name__}: {e}).")
    return hits


MAX_DRAFT = 3
# так выглядят сообщения самого бота: их в поиске по всему Telegram пропускаем
SELF_MARKS = ["📌 @", "черновик отклика", "проверь, что заказ не в архиве", "перед откликом: не плати",
              "заказчики на ботов и ии-агентов за", "понял: ищу заказы", "поиск в telegram закончен"]
_P = {"hits": [], "notes": []}   # то, что успели собрать, на случай аварийной остановки по времени
CONTACTS = {}      # ссылка на сообщение -> @ник заказчика (человек, не канал и не бот)
ME = ("делает Telegram-ботов на Python; у него есть работающий бот, который сам ищет клиентов в каналах и на сайтах, "
      "поднимает объявления и отвечает с помощью ИИ; работает сам, без команды")


def make_drafts(items, note):
    """Для первых заказов пишет черновик отклика (ИИ). Ничего никуда не отправляется."""
    out = {}
    try:
        import bot_core
        ask = bot_core.ask_ai_once
    except BaseException:
        return out
    for d, where, link, txt in items[:MAX_DRAFT]:
        prompt = ("Ты помогаешь фрилансеру написать короткий отклик на заказ. Факты о нём (используй только их, ничего не "
                  "выдумывай, портфолио и опыт не придумывай, не пиши, что делал «подобные проекты», и не пиши, что работаешь один; "
                  "факты нужны только как справка: " + ME + ".\n"
                  "Напиши отклик на 4-6 предложений на том же языке, что и заказ: поздоровайся, своими словами коротко "
                  "скажи, как понял задачу, предложи 2-3 шага, задай 2 уточняющих вопроса. Цену и срок назови диапазоном "
                  "только если в заказе указан бюджет; иначе напиши, что назовёшь после уточнения деталей. "
                  "Без воды и громких обещаний. Если заказ не на русском, после отклика добавь строку --- и ниже перевод "
                  "отклика на русский. Выведи только текст.\n\nЗаказ:\n" + clean(txt, 900))
        ans = ""
        for attempt in range(2):
            try:
                ans = (ask(prompt) or "").strip()
            except BaseException:
                ans = ""
            if ans:
                break
            time.sleep(3 * (attempt + 1))
        if ans:
            out[link or txt[:40]] = ans[:1200]
    if out:
        note.append(f"Черновики откликов: {len(out)}.")
    return out


def contact_candidates(txt, where):
    """Все @ники из текста заказа, кроме самого канала (дальше проверяем, что это человек)."""
    own = (where or "").lstrip("@").lower()
    out = []
    for u in re.findall(r"(?<![\w/.])@([A-Za-z][A-Za-z0-9_]{4,31})", txt or ""):
        if u.lower() != own and not u.lower().endswith("bot") and u not in out:
            out.append(u)
    return out[:3]


def send(text, html=False):
    token, chat = cfg("TG_TOKEN"), cfg("ALLOWED_USER_ID")
    if not token or not chat:
        print(text)
        return
    data = {"chat_id": chat, "text": text[:4090], "disable_web_page_preview": "true"}
    if html:
        data["parse_mode"] = "HTML"
    requests.post(f"https://api.telegram.org/bot{token}/sendMessage", data=data, timeout=30)


def main(argv):
    hours = int(argv[0]) if argv and argv[0].isdigit() else 72
    try:
        hits, offers, bad, notes = asyncio.run(asyncio.wait_for(collect(hours), HARD_LIMIT))
    except BaseException as e:      # время вышло или сбой связи: работаем с тем, что успели собрать
        if isinstance(e, (KeyboardInterrupt, SystemExit)):
            raise
        hits, offers, bad, notes = list(_P["hits"]), 0, 0, list(_P["notes"])
        notes.append(f"Поиск в Telegram оборвался ({type(e).__name__}), показываю найденное.")
    send(f"🔎 Поиск в Telegram закончен, кандидатов: {len(hits)}. Проверяю и пишу черновики, это ещё 1-2 минуты.")
    hits = hits + collect_web(hours, notes)
    hits.sort(key=lambda x: (score(x), x[0]), reverse=True)
    top, rest = hits[:BATCH_N], hits[BATCH_N:]
    res = ai_batch(top, notes)
    drafts, rejected, checked = {}, [], []
    if res is None:
        checked = top
    else:
        for n, x in enumerate(top, 1):
            ok, ru, dr = res.get(n, (True, "", ""))
            if not ok:
                rejected.append(x)
                continue
            d, where, link, txt = x
            if ru:
                txt = f"🌐 {ru}\n\nОригинал: {clean(txt, 160)}"
            if dr:
                drafts[link or txt[:40]] = dr
            checked.append((d, where, link, txt))
    if rest and res is not None:
        notes.append("Остальные заказы ниже показаны без проверки ИИ (бережём дневной лимит).")
    hits = checked + rest
    contacts = {(x[2] or x[3][:40]): CONTACTS.get(x[2], "") for x in hits[:MAX_SHOW]}
    head = (f"🤖 Заказчики на ботов и ИИ-агентов за {hours} ч (весь мир, русский и английский): нашёл {len(hits)}. "
            f"Отсеял рекламу исполнителей: {offers}, подозрительных: {bad}.")
    send(head + ("\n" + "\n".join(notes[:8]) if notes else ""))
    for d, where, link, txt in hits[:MAX_SHOW]:
        p = price_of(txt)
        when = (d + datetime.timedelta(hours=3)).strftime("%d.%m %H:%M")
        send(f"📌 {where}  📅 {when}" + (f"  💰 {p}" if p else "") + f"\n{clean(txt)}"
             + (f"\n\n{link}" if link else "") + "\n(перед откликом проверь, что заказ не в архиве)")
        dr = drafts.get(link or txt[:40])
        if dr:
            who = contacts.get(link or txt[:40])
            body = dr.split("---")[0].strip()
            msg = "✍️ Черновик отклика (проверь и поправь под себя):\n\n" + html_mod.escape(dr)
            if who:
                url = f"https://t.me/{who}?text={quote(body[:300])}"
                msg += (f'\n\n<a href="{html_mod.escape(url, quote=True)}">➡️ Открыть чат с @{who}</a>'
                        "\n(текст отклика вставится сам, останется нажать «Отправить»)")
            else:
                msg += ("\n\nЛичного контакта заказчика нет (ник скрыт или это не человек). Открой заказ по ссылке выше "
                        "и напиши там. Текст скопируй отсюда.")
            send(msg, html=True)
    if len(hits) > MAX_SHOW:
        send(f"Показаны первые {MAX_SHOW} из {len(hits)}.")
    if not hits:
        send("Сейчас подходящих заказов нет. Попробуй позже или напиши: «заказы на ботов за 14 дней».")
        if rejected:
            send("Что я отсеял (на случай, если ИИ ошибся):\n\n" +
                 "\n\n".join(f"• {w}: {clean(t, 160)}" for _, w, _, t in rejected[:6]))
    send("⚠️ Перед откликом: не плати вперёд, не вноси залог, не уходи по незнакомым ссылкам. "
         "Отвечай коротко: что сделаешь, за какой срок, цена, пример похожего бота.")
    print(f"Готово: найдено {len(hits)}, реклама {offers}, подозрительных {bad}")


if __name__ == "__main__":
    main(sys.argv[1:])
