"""
updater.py — обновление бота прямо из Telegram: пришли боту файл .py, и он положит его в репозиторий на GitHub.
Принимает файлы только от тебя. Имя файла: латиница, цифры и _, расширение .py. Файл проверяется на синтаксис.
Файлы gh_bot.py и config.py так не обновляются (ошибка в gh_bot остановила бы бота, а починить его из Telegram
было бы нельзя). Каждое обновление остаётся в истории репозитория, откатить можно на сайте GitHub.
Новая версия начинает работать со следующего запуска (до 5 минут).
"""
import base64
import os
import re

import requests

NAME_OK = re.compile(r"^[A-Za-z0-9_]{1,60}\.py$")
PROTECTED = {"gh_bot.py", "config.py", "updater.py"}
MAX_BYTES = 300_000


def handle_document(msg, token, gh_token, repo, send):
    """Возвращает True, если сообщение было файлом и мы его обработали (успешно или с отказом)."""
    doc = msg.get("document")
    if not doc:
        return False
    name = doc.get("file_name") or ""
    if not name.lower().endswith(".py"):
        return False
    if not NAME_OK.match(name):
        send("⚠️ Имя файла должно быть латиницей, например bots_feed.py.")
        return True
    if name in PROTECTED:
        send(f"⚠️ {name} так обновлять нельзя: его защитили, чтобы не сломать бота. Скажи мне, я подскажу, как.")
        return True
    if (doc.get("file_size") or 0) > MAX_BYTES:
        send("⚠️ Файл слишком большой.")
        return True
    if not gh_token or not repo:
        send("⚠️ У бота нет токена GitHub или адреса репозитория, обновить не могу.")
        return True
    try:
        r = requests.get(f"https://api.telegram.org/bot{token}/getFile", params={"file_id": doc["file_id"]}, timeout=30)
        path = r.json()["result"]["file_path"]
        raw = requests.get(f"https://api.telegram.org/file/bot{token}/{path}", timeout=60).content
        text = raw.decode("utf-8")
        compile(text, name, "exec")
    except SyntaxError as e:
        send(f"⚠️ В файле {name} ошибка (строка {e.lineno}), не загружаю. Скачай его заново из чата.")
        return True
    except Exception as e:
        send(f"⚠️ Не получилось прочитать файл ({type(e).__name__}).")
        return True
    api = f"https://api.github.com/repos/{repo}/contents/{name}"
    hdr = {"Authorization": f"Bearer {gh_token}", "Accept": "application/vnd.github+json"}
    try:
        g = requests.get(api, headers=hdr, timeout=30)
        body = {"message": f"Обновление {name} из Telegram", "content": base64.b64encode(raw).decode("ascii")}
        if g.status_code == 200:
            if base64.b64decode(g.json().get("content", "")) == raw:
                send(f"ℹ️ {name} уже такой же в репозитории, менять нечего.")
                return True
            body["sha"] = g.json()["sha"]
        p = requests.put(api, headers=hdr, json=body, timeout=40)
    except requests.RequestException as e:
        send(f"⚠️ GitHub не отвечает ({type(e).__name__}). Пришли файл ещё раз позже.")
        return True
    if p.status_code in (200, 201):
        send(f"✅ {name} обновлён в репозитории. Заработает со следующего запуска, до 5 минут.")
    else:
        send(f"⚠️ GitHub не принял файл (код {p.status_code}). Возможно, токену не хватает прав.")
    return True
