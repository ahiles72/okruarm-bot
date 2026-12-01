"""
proxymenu.py — кнопка «🌐 Прокси»: задать, проверить, выключить прокси прямо из Telegram.
Прокси используется ТОЛЬКО для российских сайтов (.ru, .рф, .su), остальные запросы (Telegram, ИИ, GitHub) идут как обычно.
Адрес хранится в файле proxy.json (в GitHub-режиме он сохраняется между запусками).
Формат адреса: host:port | host:port:логин:пароль | логин:пароль@host:port | http://логин:пароль@host:port
"""
import json
import os
import re
from urllib.parse import urlparse

import requests

HERE = os.path.dirname(os.path.abspath(__file__))
FILE = os.path.join(HERE, "proxy.json")
BTN_PROXY = "🌐 Прокси"
BTN_SET = "🔌 Задать прокси"
BTN_TEST = "🧪 Проверить прокси"
BTN_ON = "▶️ Включить прокси"
BTN_OFF = "⏹ Выключить прокси"
BTN_CANCEL = "✖️ Отмена"
RU_SUFFIX = (".ru", ".su", ".xn--p1ai")
_st = None
_installed = False


def _kb(rows):
    return {"keyboard": [[{"text": t} for t in row] for row in rows], "resize_keyboard": True}


def load():
    try:
        with open(FILE, "r", encoding="utf-8") as f:
            d = json.load(f)
            if isinstance(d, dict):
                return {"enabled": bool(d.get("enabled")), "url": str(d.get("url") or "")}
    except (OSError, ValueError):
        pass
    return {"enabled": False, "url": ""}


def save(d):
    tmp = FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(d, f, ensure_ascii=False)
    os.replace(tmp, FILE)


def parse_proxy(text):
    """Приводит запись к виду http://логин:пароль@host:port. Возвращает None, если не понял."""
    t = (text or "").strip().replace(" ", "")
    if not t or len(t) > 300:
        return None
    if t.lower().startswith(("socks", "https://")):
        return None
    if t.lower().startswith("http://"):
        t = t[7:]
    m = re.match(r"^(?:([^:@/]+):([^@/]*)@)?([A-Za-z0-9.\-]+):(\d{2,5})$", t)
    if m:
        user, pwd, host, port = m.groups()
    else:
        m = re.match(r"^([A-Za-z0-9.\-]+):(\d{2,5}):([^:@/]+):([^@/]*)$", t)
        if not m:
            return None
        host, port, user, pwd = m.groups()
    if int(port) > 65535:
        return None
    auth = f"{user}:{pwd}@" if user else ""
    return f"http://{auth}{host}:{port}"


def shown(url):
    p = urlparse(url)
    return f"{p.hostname}:{p.port}" if p.hostname else "?"


def _is_ru(url):
    host = (urlparse(str(url)).hostname or "").lower()
    return host.endswith(RU_SUFFIX)


def install():
    """Подмешивает прокси к запросам на российские сайты. Вызывается один раз при старте."""
    global _installed
    if _installed:
        return
    _installed = True
    orig = requests.sessions.Session.request

    def patched(self, method, url, **kw):
        try:
            d = load()
            if d["enabled"] and d["url"] and _is_ru(url) and not kw.get("proxies"):
                kw["proxies"] = {"http": d["url"], "https": d["url"]}
        except Exception:
            pass
        return orig(self, method, url, **kw)

    requests.sessions.Session.request = patched


def status_text():
    d = load()
    if not d["url"]:
        return "Прокси не задан. Все сайты открываются напрямую."
    return (f"Прокси: {shown(d['url'])}, " + ("включён" if d["enabled"] else "выключен") +
            ". Он применяется только к российским сайтам (.ru, .рф).")


def check(url):
    """Проверяет прокси: какой IP видит мир и открывается ли российский сайт."""
    px = {"http": url, "https": url}
    out = []
    try:
        ip = requests.get("https://api.ipify.org", proxies=px, timeout=20).text.strip()[:40]
        out.append(f"IP через прокси: {ip}")
    except requests.RequestException as e:
        return f"❌ Прокси не отвечает ({type(e).__name__}). Проверь адрес, логин и пароль или возьми другой."
    try:
        r = requests.get("https://yandex.ru", proxies=px, timeout=25, headers={"User-Agent": "Mozilla/5.0"})
        out.append(f"yandex.ru: код {r.status_code}")
    except requests.RequestException as e:
        out.append(f"yandex.ru не открылся ({type(e).__name__})")
    return "✅ Прокси работает.\n" + "\n".join(out) if "код" in out[-1] else "⚠️ Прокси отвечает, но российский сайт не открылся.\n" + "\n".join(out)


def _menu_kb(main_kb):
    d = load()
    rows = [[BTN_SET, BTN_TEST]]
    if d["url"]:
        rows.append([BTN_OFF if d["enabled"] else BTN_ON])
    rows.append([BTN_CANCEL])
    return _kb(rows)


def handle(text, send, main_kb, known=()):
    global _st
    t = (text or "").strip()
    if t == BTN_PROXY:
        _st = {"mode": "menu"}
        return status_text() + "\nВыбери действие.", _menu_kb(main_kb)
    if not _st:
        return None
    if t in known or (t.startswith("/") and t != BTN_CANCEL):
        _st = None
        return None
    if t == BTN_CANCEL:
        _st = None
        return "Готово.", main_kb
    if t == BTN_SET:
        _st = {"mode": "set"}
        return ("Пришли адрес прокси одним сообщением, например:\nhost:port:логин:пароль\nили\nлогин:пароль@host:port\n\n"
                "⚠️ Пароль виден в переписке: после отправки удали своё сообщение (нажми на него → Удалить)."), \
            _kb([[BTN_CANCEL]])
    if t == BTN_TEST:
        d = load()
        if not d["url"]:
            return "Сначала задай прокси.", _menu_kb(main_kb)
        send("🧪 Проверяю, подожди до минуты...")
        return check(d["url"]), _menu_kb(main_kb)
    if t in (BTN_ON, BTN_OFF):
        d = load()
        if not d["url"]:
            return "Сначала задай прокси.", _menu_kb(main_kb)
        d["enabled"] = t == BTN_ON
        save(d)
        _st = {"mode": "menu"}
        return status_text(), _menu_kb(main_kb)
    if _st["mode"] == "set":
        url = parse_proxy(t)
        if not url:
            return "Не понял адрес. Нужен вид host:port:логин:пароль (только http-прокси).", _kb([[BTN_CANCEL]])
        save({"enabled": True, "url": url})
        _st = {"mode": "menu"}
        return "✅ Прокси сохранён и включён: " + shown(url) + ". Удали своё сообщение с паролем. Нажми «🧪 Проверить прокси».", \
            _menu_kb(main_kb)
    _st = None
    return None
