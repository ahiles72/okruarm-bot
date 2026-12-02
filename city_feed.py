"""
city_feed.py — ищет в городских Telegram-каналах и чатах (из файла channels_*.csv, который
сделал channels.py) свежие сообщения людей, которым нужна сварка или электрика.
Только чтение: никуда не вступает и ничего не пишет.
Запуск:  python city_feed.py          (за 72 часа)
         python city_feed.py 168      (за неделю)
"""
import asyncio
import csv
import datetime
import glob
import os
import re
import sys

import requests

try:
    import config
except ImportError:
    config = None

SESSION = os.path.expanduser("~/tg_session")
WELD = ["сварк", "сварщик", "варить", "заварить", "заборы", "забор ", "навес", "козырек", "козырёк", "ворота",
        "калитк", "металл", "решетк", "решётк", "мангал", "теплиц", "каркас"]
ELEC = ["электрик", "электрич", "проводк", "розетк", "щиток", "щитк", "автомат", "свет не", "замыкани", "счётчик", "счетчик"]
SMALL = ["муж на час", "мужа на час", "мелкий ремонт", "мелкие работы", "мелкая работа", "повесить", "прикрутить",
         "закрутить", "полк", "карниз", "штор", "кран", "смесител", "сифон", "замок", "замка", "петл", "дверь", "двери",
         "собрать мебель", "сборк", "просверл", "люстр", "выключател", "подключить", "сантехник", "подработк",
         "мастер на час", "починить", "отремонтировать", "унитаз", "бойлер", "светильник"]


def _what():
    try:
        import regionmenu
        return regionmenu.load()["what"]
    except Exception:
        return "all"


def topic_for(what):
    return {"weld": WELD, "elec": ELEC, "small": SMALL, "both": WELD + ELEC}.get(what, WELD + ELEC + SMALL)


TOPIC = topic_for(_what())
ASK = ["нужен", "нужна", "нужно", "ищу", "ищем", "требуется", "посоветуйте", "подскажите", "кто может",
       "кто делает", "кто занимается", "кто сможет", "помогите", "где найти", "порекомендуйте", "посоветуйте", "нужен мастер", "ищу мастера",
       "кто возьмётся", "кто возьмется", "срочно нужен", "требуется мастер"]
OFFER = ["выполним", "выполню", "предлагаю услуги", "наши услуги", "звоните", "качественно", "недорого",
         "гарантия", "изготовим", "изготовлю", "под ключ", "оказываем"]
MAX_CH, MAX_SHOW = 40, 12


def cfg(name, default=None):
    return getattr(config, name, default) if config else default


def load_channels():
    here = os.path.join(os.path.dirname(os.path.abspath(__file__)), "state", "channels_2*.csv")
    files = sorted(glob.glob(os.path.expanduser("~/channels_2*.csv")) + glob.glob(here), key=os.path.getmtime,
                   reverse=True)
    if not files:
        return None, []
    today = datetime.date.today()
    rows = []
    with open(files[0], encoding="utf-8-sig", newline="") as f:
        rd = csv.reader(f, delimiter=";")
        next(rd, None)
        for r in rd:
            try:
                user, members, last = r[1].lstrip("@"), int(r[3] or 0), r[5]
                if not user or not last:
                    continue
                if (today - datetime.date.fromisoformat(last)).days > 30:
                    continue
                rows.append((members, user))
            except Exception:
                continue
    rows.sort(reverse=True)
    return files[0], [u for _, u in rows[:MAX_CH]]


def clean(t, n=350):
    t = re.sub(r"\s+", " ", t or "").strip()
    return t if len(t) <= n else t[:n] + "…"


def send(text):
    token, chat = cfg("TG_TOKEN"), cfg("ALLOWED_USER_ID")
    if not token or not chat:
        print(text)
        return
    requests.post(f"https://api.telegram.org/bot{token}/sendMessage",
                  data={"chat_id": chat, "text": text, "disable_web_page_preview": "true"}, timeout=30)


async def collect(chans, hours):
    from telethon import TelegramClient, errors

    api_id, api_hash = cfg("TG_API_ID"), cfg("TG_API_HASH")
    if not api_id or not api_hash:
        raise SystemExit("Сначала выполни: python setup_tg.py")
    client = TelegramClient(SESSION, int(api_id), api_hash)
    await client.connect()
    if not await client.is_user_authorized():
        raise SystemExit("Нет входа в Telegram. Выполни: python setup_tg.py")
    since = datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(hours=hours)
    hits, notes = [], []
    try:
        for ch in chans:
            try:
                async for m in client.iter_messages(ch, limit=150):
                    if m.date < since:
                        break
                    txt = m.message or ""
                    low = txt.lower()
                    if len(txt) > 700 or not any(w in low for w in TOPIC):
                        continue
                    if not any(w in low for w in ASK) or any(w in low for w in OFFER):
                        continue
                    hits.append((m.date, ch, m.id, txt))
            except errors.FloodWaitError as e:
                notes.append(f"Telegram просит подождать {e.seconds} с — остановился на @{ch}.")
                break
            except Exception:
                pass
            await asyncio.sleep(0.8)
    finally:
        await client.disconnect()
    hits.sort(key=lambda x: x[0], reverse=True)
    return hits, notes


def ai_filter(items, note):
    """ИИ оставляет только сообщения, где человек ищет мастера по сварке или электрике. При сбое ИИ показывает всё."""
    if not items or cfg("AI_FILTER", True) is False:
        return items
    try:
        import bot_core
        ask = bot_core.ask_ai_once
    except BaseException as e:
        note.append(f"ИИ-проверка недоступна ({type(e).__name__}), показываю по ключевым словам.")
        return items
    keep, done = [], 0
    for i in range(0, len(items), 10):
        chunk = items[i:i + 10]
        body = "\n\n".join(f"[{n}] {clean(x[3], 400)}" for n, x in enumerate(chunk, 1))
        prompt = ("Ты помогаешь мастеру (сварка, электрика, мелкие бытовые работы «муж на час») из Армавира и района отбирать "
                  "заявки. Ниже сообщения из городских чатов. "
                  "Выбери только те, где человек ИЩЕТ мастера и хочет заказать работу: по сварке (заборы, навесы, ворота, "
                  "металлоконструкции, ремонт сваркой), по электрике (проводка, розетки, щиток, свет, подключение) или "
                  "мелкую бытовую работу (повесить полку или карниз, заменить кран или замок, собрать мебель, подключить "
                  "светильник, мелкий ремонт). "
                  "НЕ выбирай: рекламу услуг мастеров, продажу товаров, вакансии, обсуждения, вопросы без заказа, "
                  "работы по другим профессиям. Ответь ТОЛЬКО номерами через запятую, например: 1,4. "
                  "Если подходящих нет, ответь: 0.\n\n" + body)
        try:
            ans = ask(prompt)
        except BaseException:
            ans = None
        if not ans:
            keep.extend(chunk)
            continue
        done += 1
        nums = {int(x) for x in re.findall(r"\d+", ans) if 0 < int(x) <= len(chunk)}
        keep.extend(chunk[n - 1] for n in sorted(nums))
    note.append(f"ИИ-проверка: из {len(items)} оставил {len(keep)}." if done else "ИИ не ответил, показываю по ключевым словам.")
    return keep


def _what_label():
    return {"weld": "сварка", "elec": "электрика", "small": "мелкие работы", "both": "сварка и электрика"}.get(
        _what(), "сварка, электрика, мелкие работы")


def main(argv):
    hours = int(argv[0]) if argv and argv[0].isdigit() else 72
    path, chans = load_channels()
    if not chans:
        send("Нет списка городских каналов. Напиши боту: «собери каналы Армавира» (или python channels.py).")
        return
    hits, notes = asyncio.run(collect(chans, hours))
    hits = ai_filter(hits, notes)
    send(f"🛠 Армавир (Telegram): за {hours} ч в {len(chans)} каналах найдено {len(hits)} заявок на работы ({_what_label()})."
         + ("\n" + "\n".join(notes) if notes else ""))
    for d, ch, mid, txt in hits[:MAX_SHOW]:
        send(f"📌 @{ch}\n{clean(txt)}\n\nhttps://t.me/{ch}/{mid}")
    print(f"Готово: {len(hits)}")


if __name__ == "__main__":
    main(sys.argv[1:])
