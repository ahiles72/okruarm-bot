"""
freelance_feed.py — достаёт из открытых Telegram-каналов свежие заказы (за последние 24 часа)
про Telegram-ботов, парсеры и тексты, отсекает подозрительные и присылает тебе в чат.
Никуда не вступает, ничего не пишет и не отвечает.
Запуск:  python freelance_feed.py            (за 24 часа)
         python freelance_feed.py 72         (за 72 часа)
"""
import asyncio
import datetime
import os
import re
import sys

import requests

try:
    import config
except ImportError:
    config = None

SESSION = os.path.expanduser("~/tg_session")
CHANNELS = ["freetasks", "jobs_start", "frilanser_vacansii", "freelancce", "jobi_jobs", "proffreelancee"]
WANT = ["телеграм-бот", "телеграм бот", "telegram-бот", "telegram бот", "tg-бот", "чат-бот", "чатбот",
        "бота ", "бот для", "парсер", "парсинг", "копирайт", "рерайт", "статью", "статьи", "текст", "аутсорс"]
BAD = ["предоплат", "оплата вперёд", "оплата вперед", "вложени", "курс", "обучение", "обучим", "пассивн",
       "без опыта", "от 5000 в день", "от 5 000 в день", "ставки", "ставку", "крипт", "арбитраж", "схема",
       "пирамид", "депозит", "взнос", "залог", "наберём команду"]
MAX_SHOW = 15


def cfg(name, default=None):
    return getattr(config, name, default) if config else default


def clean(t, n=350):
    t = re.sub(r"\s+", " ", t or "").strip()
    return t if len(t) <= n else t[:n] + "…"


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
    hits, skipped, notes = [], 0, []
    try:
        for ch in CHANNELS:
            try:
                async for m in client.iter_messages(ch, limit=200):
                    if m.date < since:
                        break
                    txt = m.message or ""
                    low = txt.lower()
                    if not any(w in low for w in WANT):
                        continue
                    if any(b in low for b in BAD):
                        skipped += 1
                        continue
                    hits.append((m.date, ch, m.id, txt))
            except errors.FloodWaitError as e:
                notes.append(f"Telegram просит подождать {e.seconds} с на канале @{ch}.")
                break
            except Exception as e:
                notes.append(f"@{ch}: не прочитался ({type(e).__name__}).")
            await asyncio.sleep(1)
    finally:
        await client.disconnect()
    hits.sort(key=lambda x: x[0], reverse=True)
    return hits, skipped, notes


def send(text):
    token, chat = cfg("TG_TOKEN"), cfg("ALLOWED_USER_ID")
    if not token or not chat:
        print(text)
        return
    requests.post(f"https://api.telegram.org/bot{token}/sendMessage",
                  data={"chat_id": chat, "text": text, "disable_web_page_preview": "true"}, timeout=30)


def main(argv):
    hours = int(argv[0]) if argv and argv[0].isdigit() else 24
    hits, skipped, notes = asyncio.run(collect(hours))
    head = f"💼 Заказы за {hours} ч: подошло {len(hits)}, отсеяно как подозрительные {skipped}."
    send(head + ("\n" + "\n".join(notes) if notes else ""))
    for d, ch, mid, txt in hits[:MAX_SHOW]:
        send(f"📌 @{ch}\n{clean(txt)}\n\nhttps://t.me/{ch}/{mid}")
    if len(hits) > MAX_SHOW:
        send(f"Показаны первые {MAX_SHOW} из {len(hits)}.")
    send("⚠️ Перед откликом: не плати вперёд, не вноси залог, не уходи по незнакомым ссылкам.")
    print(f"Готово: подошло {len(hits)}, отсеяно {skipped}")


if __name__ == "__main__":
    main(sys.argv[1:])
