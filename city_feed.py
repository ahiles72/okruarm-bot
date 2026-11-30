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
TOPIC = ["сварк", "сварщик", "варить", "заварить", "заборы", "забор ", "навес", "козырек", "козырёк", "ворота",
         "калитк", "металл", "решетк", "решётк", "мангал", "теплиц", "каркас",
         "электрик", "электрич", "проводк", "розетк", "щиток", "щитк", "автомат", "свет не", "замыкани", "счётчик", "счетчик"]
ASK = ["нужен", "нужна", "нужно", "ищу", "ищем", "требуется", "посоветуйте", "подскажите", "кто может",
       "кто делает", "кто занимается", "кто сможет", "помогите", "где найти", "порекомендуйте", "посоветуйте"]
OFFER = ["выполним", "выполню", "предлагаю услуги", "наши услуги", "звоните", "качественно", "недорого",
         "гарантия", "изготовим", "изготовлю", "под ключ", "оказываем"]
MAX_CH, MAX_SHOW = 30, 12


def cfg(name, default=None):
    return getattr(config, name, default) if config else default


def load_channels():
    files = sorted(glob.glob(os.path.expanduser("~/channels_2*.csv")), key=os.path.getmtime, reverse=True)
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


def main(argv):
    hours = int(argv[0]) if argv and argv[0].isdigit() else 72
    path, chans = load_channels()
    if not chans:
        send("Нет списка городских каналов. Выполни в Termux: python channels.py")
        return
    hits, notes = asyncio.run(collect(chans, hours))
    send(f"🛠 Армавир (Telegram): за {hours} ч в {len(chans)} каналах найдено {len(hits)} заявок на сварку/электрику."
         + ("\n" + "\n".join(notes) if notes else ""))
    for d, ch, mid, txt in hits[:MAX_SHOW]:
        send(f"📌 @{ch}\n{clean(txt)}\n\nhttps://t.me/{ch}/{mid}")
    print(f"Готово: {len(hits)}")


if __name__ == "__main__":
    main(sys.argv[1:])
