"""
socialmenu.py — кнопка «📣 Соцсети» для бота: видео + описание + хештеги + ссылка → Reels на Страницу Facebook,
а для TikTok бот готовит готовый пакет (видео и подпись), и ты выкладываешь сам.
Настройка Facebook один раз: python setup_fb.py
Ничего не публикуется без твоего нажатия «Опубликовать».
"""
import os
import re
import tempfile
import threading
import time

import requests

try:
    import config
except ImportError:
    config = None

BTN_SOCIAL = "📣 Соцсети"
BTN_CANCEL = "✖️ Отмена"
BTN_NO_TAGS = "Без хештегов"
BTN_NO_LINK = "Без ссылки"
BTN_FB = "📘 Только Facebook"
BTN_TT = "🎵 Только TikTok"
BTN_BOTH = "✅ Опубликовать (оба)"
MAX_BYTES = 20 * 1024 * 1024  # лимит скачивания файла ботом Telegram (насколько известно)
MIN_GAP = 120
CAPTION_MAX = 2200

_st = None
_lock = threading.Lock()
_last = 0.0


def _kb(rows):
    return {"keyboard": [[{"text": t} for t in row] for row in rows], "resize_keyboard": True}


CANCEL_KB = _kb([[BTN_CANCEL]])
TAGS_KB = _kb([[BTN_NO_TAGS], [BTN_CANCEL]])
LINK_KB = _kb([[BTN_NO_LINK], [BTN_CANCEL]])
GO_KB = _kb([[BTN_BOTH], [BTN_FB, BTN_TT], [BTN_CANCEL]])


def cfg(name, default=""):
    return getattr(config, name, default) if config else default


def _mask(s):
    s = str(s)
    for secret in (cfg("FB_PAGE_TOKEN"), cfg("TG_TOKEN")):
        if secret:
            s = s.replace(secret, "***")
    return s


def build_caption(st):
    parts = [st.get("text", "").strip()]
    tags = (st.get("tags") or "").strip()
    if tags:
        words = [w if w.startswith("#") else "#" + w.lstrip("#") for w in re.split(r"[\s,;]+", tags) if w.strip("#")]
        parts.append(" ".join(words))
    link = (st.get("link") or "").strip()
    if link:
        parts.append("🔗 " + link)
    return "\n\n".join(p for p in parts if p)[:CAPTION_MAX]


def _preview(st):
    cap = build_caption(st)
    return (f"Проверь:\n\n🎬 Видео: {st.get('duration', '?')} сек, {st.get('size_mb', '?')} МБ\n\n{cap}\n\n"
            "Facebook: ролик выйдет сам. TikTok: пришлю готовый пакет, загрузишь сам.")


# ---------------- Facebook ----------------
def _graph_error(r):
    try:
        e = (r.json() or {}).get("error") or {}
    except Exception:
        e = {}
    code, msg = e.get("code"), e.get("message") or r.text[:200]
    if code == 190:
        return "ключ Facebook недействителен или просрочен: выполни python setup_fb.py заново"
    if code in (10, 200, 283):
        return "у ключа нет прав на публикацию на Страницу (нужны pages_manage_posts и роль на Странице): " + _mask(msg)
    if code in (4, 17, 32, 613):
        return "Facebook просит подождать (лимит запросов), попробуй позже"
    return _mask(f"Facebook ответил ошибкой {r.status_code}: {msg}")


def fb_publish(video_path, caption, log=print):
    """Публикует Reel на Страницу. Возвращает (ok, сообщение)."""
    page, token = cfg("FB_PAGE_ID"), cfg("FB_PAGE_TOKEN")
    ver = cfg("FB_API_VERSION") or "v25.0"
    if not page or not token:
        return False, "Facebook не подключён. В Termux выполни: python setup_fb.py"
    base = f"https://graph.facebook.com/{ver}/{page}/video_reels"
    try:
        r = requests.post(base, json={"upload_phase": "start", "access_token": token}, timeout=60)
        if r.status_code != 200:
            return False, _graph_error(r)
        vid = r.json().get("video_id")
        if not vid:
            return False, "Facebook не вернул номер видео"
        size = os.path.getsize(video_path)
        with open(video_path, "rb") as f:
            up = requests.post(f"https://rupload.facebook.com/video-upload/{ver}/{vid}",
                               headers={"Authorization": f"OAuth {token}", "offset": "0", "file_size": str(size),
                                        "Content-Type": "application/octet-stream"},
                               data=f, timeout=600)
        if up.status_code != 200 or not (up.json() or {}).get("success"):
            return False, "загрузка видео не удалась: " + _graph_error(up)
        fin = requests.post(base, data={"upload_phase": "finish", "video_id": vid, "video_state": "PUBLISHED",
                                        "description": caption, "access_token": token}, timeout=60)
        if fin.status_code != 200:
            return False, _graph_error(fin)
        # ждём обработку, но не бесконечно
        last = ""
        for _ in range(12):
            time.sleep(10)
            try:
                s = requests.get(f"https://graph.facebook.com/{ver}/{vid}",
                                 params={"fields": "status", "access_token": token}, timeout=30)
                js = s.json() if s.status_code == 200 else {}
            except Exception:
                js = {}
            st = js.get("status") or {}
            last = str(st.get("video_status") or "")
            if "error" in str(st.get("processing_phase", "")).lower():
                return False, "Facebook не смог обработать видео (проверь формат: вертикальное, 3–90 сек, mp4)"
            if last.lower() in ("ready", "published") or "complete" in str(st.get("publishing_phase", "")).lower():
                return True, "ролик опубликован на Странице Facebook"
        return True, ("ролик отправлен, Facebook ещё обрабатывает (статус: %s). Проверь Страницу через пару минут" % (last or "неизвестно"))
    except requests.RequestException as e:
        return False, _mask(f"нет связи с Facebook ({type(e).__name__}). Проверь VPN")


# ---------------- Telegram ----------------
def tg_download(file_id, dest):
    token = cfg("TG_TOKEN")
    r = requests.get(f"https://api.telegram.org/bot{token}/getFile", params={"file_id": file_id}, timeout=30)
    js = r.json() if r.status_code == 200 else {}
    path = (js.get("result") or {}).get("file_path")
    if not path:
        return False, "Telegram не отдал файл (возможно, он больше 20 МБ)"
    with requests.get(f"https://api.telegram.org/file/bot{token}/{path}", stream=True, timeout=120) as resp:
        if resp.status_code != 200:
            return False, "не удалось скачать видео из Telegram"
        with open(dest, "wb") as f:
            for chunk in resp.iter_content(1 << 20):
                f.write(chunk)
    return True, ""


def tg_send_video(file_id, caption):
    token, chat = cfg("TG_TOKEN"), cfg("ALLOWED_USER_ID")
    r = requests.post(f"https://api.telegram.org/bot{token}/sendVideo",
                      data={"chat_id": chat, "video": file_id, "caption": caption[:1024]}, timeout=60)
    return r.status_code == 200


def _job(st, target, send):
    global _last
    cap = build_caption(st)
    out = []
    if target in ("fb", "both"):
        tmp = tempfile.mkdtemp(prefix="reel_")
        path = os.path.join(tmp, "reel.mp4")
        try:
            ok, why = tg_download(st["file_id"], path)
            if ok:
                ok, why = fb_publish(path, cap)
            out.append(("✅ Facebook: " if ok else "❌ Facebook: ") + (why if why else "готово"))
        except Exception as e:
            out.append("❌ Facebook: " + _mask(type(e).__name__))
        finally:
            try:
                os.remove(path)
                os.rmdir(tmp)
            except OSError:
                pass
    if target in ("tt", "both"):
        ok = tg_send_video(st["file_id"], cap)
        out.append("✅ TikTok: пакет выше (видео и подпись). Скопируй подпись, открой TikTok → «+» → «Загрузить»."
                   if ok else "❌ TikTok: не получилось прислать видео обратно")
        if ok and len(cap) > 1024:
            send("Подпись в видео обрезана до 1024 знаков. Полный текст:\n\n" + cap)
    send("\n".join(out))


# ---------------- обработка сообщений ----------------
def handle(text, send, main_kb, known=()):
    """Возвращает (ответ, клавиатура) или None, если сообщение не про «Соцсети»."""
    global _st, _last
    t = (text or "").strip()
    if t == BTN_SOCIAL:
        _st = {"mode": "video"}
        return ("Пришли видео для Reels: вертикальное, 3–90 секунд, не больше 20 МБ. "
                "Можно прислать файл из галереи."), CANCEL_KB
    if not _st:
        return None
    if t in known or (t.startswith("/") and t != BTN_CANCEL):
        _st = None
        return None
    if t == BTN_CANCEL:
        _st = None
        return "Отменено.", main_kb
    mode = _st["mode"]
    if mode == "video":
        return "Жду видео. Пришли ролик из галереи или нажми «✖️ Отмена».", CANCEL_KB
    if mode == "text":
        if not t:
            return "Пришли описание текстом.", CANCEL_KB
        _st["text"] = t[:1500]
        _st["mode"] = "tags"
        return "Теперь хештеги одним сообщением (например: #сумка #стиль) или нажми «Без хештегов».", TAGS_KB
    if mode == "tags":
        _st["tags"] = "" if t == BTN_NO_TAGS else t[:300]
        _st["mode"] = "link"
        return "Ссылка на сайт или магазин (она попадёт в описание) или «Без ссылки».", LINK_KB
    if mode == "link":
        if t == BTN_NO_LINK:
            _st["link"] = ""
        elif re.match(r"^(https?://|www\.)\S+$", t, re.I) or re.match(r"^[\w-]+(\.[\w-]+)+\S*$", t):
            _st["link"] = t
        else:
            return "Это не похоже на ссылку. Пришли адрес сайта (например shop.ru) или нажми «Без ссылки».", LINK_KB
        _st["mode"] = "confirm"
        return _preview(_st), GO_KB
    if mode == "confirm":
        targets = {BTN_FB: "fb", BTN_TT: "tt", BTN_BOTH: "both"}
        if t not in targets:
            return "Нажми одну из кнопок: Опубликовать, Только Facebook, Только TikTok или Отмена.", GO_KB
        target = targets[t]
        if target in ("fb", "both") and (not cfg("FB_PAGE_ID") or not cfg("FB_PAGE_TOKEN")):
            return ("Facebook ещё не подключён. Выполни в Termux: python setup_fb.py. "
                    "Или выбери «🎵 Только TikTok»."), GO_KB
        with _lock:
            if time.time() - _last < MIN_GAP and target in ("fb", "both"):
                return "Подожди пару минут между публикациями.", GO_KB
            if target in ("fb", "both"):
                _last = time.time()
        st, _st = _st, None
        threading.Thread(target=_job, args=(st, target, send), daemon=True).start()
        return "⏳ Выполняю. Итог придёт сообщением (Facebook обычно 1–3 минуты). Повторно не нажимай.", main_kb
    _st = None
    return None


def handle_video(msg, send):
    """Видео, присланное боту во время «Соцсетей». Возвращает (ответ, клавиатура) или None."""
    global _st
    if not _st or _st.get("mode") != "video":
        return None
    v = msg.get("video")
    if not v and (msg.get("document") or {}).get("mime_type", "").startswith("video/"):
        v = msg["document"]
    if not v:
        return "Пришли именно видео (ролик из галереи).", CANCEL_KB
    size = int(v.get("file_size") or 0)
    if size > MAX_BYTES:
        return (f"Видео {size // (1024 * 1024)} МБ: бот Telegram скачивает файлы только до 20 МБ. "
                "Сожми ролик (в галерее или в TikTok сохрани в меньшем качестве) и пришли снова."), CANCEL_KB
    dur = int(v.get("duration") or 0)
    if dur and (dur < 3 or dur > 90):
        return f"Длительность {dur} сек. Для Reels нужно от 3 до 90 секунд. Пришли другой ролик.", CANCEL_KB
    _st.update({"mode": "text", "file_id": v.get("file_id"), "duration": dur or "?",
                "size_mb": round(size / (1024 * 1024), 1) if size else "?"})
    return "Видео принял. Теперь пришли описание ролика одним сообщением.", CANCEL_KB
