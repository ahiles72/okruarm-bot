"""
channels.py — поиск публичных городских каналов и чатов Telegram.
Запуск:   python channels.py                      (Армавир + стандартные слова)
          python channels.py Армавир электрик сварка ремонт
Результат: таблица CSV (открывается в Excel) и топ-10 приходят тебе в Telegram от бота.
Только поиск: никуда не вступает и ничего не пишет.
"""
import asyncio
import csv
import os
import shutil
import sys
import time

import requests

try:
    import config
except ImportError:
    config = None

SESSION = os.path.expanduser("~/tg_session")
DEFAULT_CITY = "Армавир"
DEFAULT_WORDS = ["электрик", "сварка", "ремонт", "объявления", "услуги", "подработка", "стройка", "работа"]
MAX_CHECK = 40  # у скольких каналов проверять дату последнего поста


def cfg(name, default=None):
    return getattr(config, name, default) if config else default


async def search(city, words, log=print):
    from telethon import TelegramClient, errors, functions
    from telethon.tl.types import Channel

    api_id, api_hash = cfg("TG_API_ID"), cfg("TG_API_HASH")
    if not api_id or not api_hash:
        raise SystemExit("Сначала выполни: python setup_tg.py")
    client = TelegramClient(SESSION, int(api_id), api_hash)
    await client.connect()
    if not await client.is_user_authorized():
        raise SystemExit("Нет входа в Telegram. Выполни: python setup_tg.py")
    found, notes = {}, []
    queries = [city] + [f"{city} {w}" for w in words]
    try:
        for q in queries:
            try:
                res = await client(functions.contacts.SearchRequest(q=q, limit=50))
            except errors.FloodWaitError as e:
                notes.append(f"Telegram просит подождать {e.seconds} с — поиск остановлен на «{q}».")
                break
            for ch in res.chats:
                if not isinstance(ch, Channel) or not ch.username or ch.id in found:
                    continue
                found[ch.id] = {
                    "title": ch.title, "username": "@" + ch.username,
                    "link": "https://t.me/" + ch.username,
                    "members": getattr(ch, "participants_count", None) or 0,
                    "type": "чат" if ch.megagroup else "канал",
                    "last_post": "", "query": q,
                }
            log(f"«{q}»: всего найдено {len(found)}")
            await asyncio.sleep(1.5)
        top = sorted(found.items(), key=lambda kv: -kv[1]["members"])[:MAX_CHECK]
        for cid, row in top:
            try:
                msgs = await client.get_messages(row["username"], limit=1)
                if msgs:
                    row["last_post"] = msgs[0].date.strftime("%Y-%m-%d")
            except errors.FloodWaitError as e:
                notes.append(f"Даты постов проверены не у всех (пауза {e.seconds} с).")
                break
            except Exception:
                pass
            await asyncio.sleep(0.8)
    finally:
        await client.disconnect()
    rows = sorted(found.values(), key=lambda r: -r["members"])
    return rows, notes


def search_region():
    """Если в боте настроен «Мой район», ищет каналы по ближайшим городам в радиусе (до 8 городов)."""
    try:
        import regionmenu
        d = regionmenu.load()
        names = [n for n, _ in regionmenu.towns(d)][:8]
        label = f"{d['city']} и окрестности ({d['radius']} км)" if len(names) > 1 else d["city"]
    except Exception:
        names, label = [DEFAULT_CITY], DEFAULT_CITY
    words = DEFAULT_WORDS if len(names) == 1 else ["электрик", "сварка", "услуги", "объявления"]
    merged, notes = {}, []
    for n in names:
        rows, nt = asyncio.run(search(n, words))
        notes += [f"{n}: {x}" for x in nt]
        for r in rows:
            merged.setdefault(r["username"], r)
    rows = sorted(merged.values(), key=lambda r: -r["members"])
    return rows, notes, label


def save_csv(rows, path):
    cols = [("title", "Название"), ("username", "Username"), ("link", "Ссылка"), ("members", "Участники"),
            ("type", "Тип"), ("last_post", "Последний пост"), ("query", "Найдено по запросу")]
    with open(path, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f, delimiter=";")
        w.writerow([c[1] for c in cols])
        for r in rows:
            w.writerow([r[c[0]] for c in cols])


def summary(rows, city, notes):
    lines = [f"📣 Каналы и чаты: {city}. Найдено {len(rows)}."]
    for i, r in enumerate(rows[:10], 1):
        last = f", пост {r['last_post']}" if r["last_post"] else ""
        lines.append(f"{i}. {r['title']} — {r['username']} ({r['type']}, {r['members']} уч.{last})")
    lines += notes
    lines.append("Полный список — в файле ниже.")
    return "\n".join(lines)[:4000]


def send_tg(text, path):
    token, chat = cfg("TG_TOKEN"), cfg("ALLOWED_USER_ID")
    if not token or not chat:
        print(text)
        print("Файл:", path)
        return
    base = f"https://api.telegram.org/bot{token}"
    requests.post(base + "/sendMessage", data={"chat_id": chat, "text": text}, timeout=30)
    with open(path, "rb") as f:
        requests.post(base + "/sendDocument", data={"chat_id": chat}, files={"document": f}, timeout=60)


def main(argv):
    if argv:
        city, words = argv[0], argv[1:] or DEFAULT_WORDS
        rows, notes = asyncio.run(search(city, words))
    else:
        rows, notes, city = search_region()
    path = os.path.expanduser(f"~/channels_{time.strftime('%Y%m%d_%H%M')}.csv")
    save_csv(rows, path)
    st = os.path.join(os.path.dirname(os.path.abspath(__file__)), "state")   # на GitHub эта папка сохраняется между запусками
    if os.path.isdir(st):
        shutil.copy(path, st)
    send_tg(summary(rows, city, notes), path)
    print(f"Готово: {len(rows)} каналов, файл {path}")


if __name__ == "__main__":
    main(sys.argv[1:])
