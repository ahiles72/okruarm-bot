"""
freelance_find.py — поиск Telegram-каналов с заказами для фрилансеров
(тексты, Telegram-боты, парсеры). Только поиск: никуда не вступает и ничего не пишет.
Запуск:  python freelance_find.py
Нужен файл channels.py рядом (он у тебя уже есть) и вход в Telegram (setup_tg.py уже делал).
"""
import asyncio
import datetime
import os
import time

import channels

WORDS = ["заказы", "заказы боты", "заказы тексты", "копирайтинг заказы",
         "telegram боты заказы", "удалённая работа", "вакансии удаленка", "биржа заказы"]


def main():
    rows, notes = asyncio.run(channels.search("фриланс", WORDS))
    today = datetime.date.today()
    good = []
    for r in rows:
        if not r["last_post"] or r["members"] < 3000:
            continue
        age = (today - datetime.date.fromisoformat(r["last_post"])).days
        if age <= 7:
            good.append(r)
    path = os.path.expanduser(f"~/freelance_channels_{time.strftime('%Y%m%d_%H%M')}.csv")
    channels.save_csv(rows, path)
    lines = [f"💼 Каналы с заказами для фрилансеров. Живых (пост за 7 дней, от 3000 участников): {len(good)} из {len(rows)}."]
    for i, r in enumerate(good[:15], 1):
        lines.append(f"{i}. {r['title']} — {r['username']} ({r['type']}, {r['members']} уч., пост {r['last_post']})")
    lines.append("⚠️ Я только ищу. Надёжность не проверена: никому не плати вперёд, в личку по подозрительным ссылкам не иди.")
    lines += notes
    channels.send_tg("\n".join(lines)[:4000], path)
    print(f"Готово: найдено {len(rows)}, живых {len(good)}. Файл {path}")


if __name__ == "__main__":
    main()
