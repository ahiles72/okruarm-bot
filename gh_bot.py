"""
gh_bot.py — запускает бота ОккруАрм на GitHub Actions вместо телефона.
Каждые 5 минут GitHub стартует этот скрипт; он ~5 минут слушает Telegram и отвечает,
потом его место занимает следующий запуск. Подъём объявлений по твоему времени тоже проверяется здесь.
Секреты приходят из GitHub Secrets (BOT_CONFIG, BOT_SESSION, BOT_STATE). В публичный лог ничего личного не пишется.
"""
import base64
import contextlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
os.chdir(HERE)
sys.path.insert(0, HERE)
STATE = os.path.join(HERE, "state")
STATE_FILES = ["bump_times.json", "profile.json", "history.json", "leads_state.json",
               "models_cache.json", "autobump_state.json", "proxy.json", "region.json", "modes.json"]
MODE_MODULES = ["okrumenu", "socialmenu", "extramenu", "sitecheck", "myprofile", "proxymenu", "regionmenu"]
MODE_NAME = re.compile(r"^_(st|site_\w+|wait\w*)$")
LOOP_SECONDS = int(os.environ.get("LOOP_SECONDS", "0") or 0)
HARD_EXTRA = 600          # сколько ещё можно дожидаться фоновых задач после основного времени
REAL_OUT = sys.__stdout__
_procs = []


def log(msg):
    print(msg, file=REAL_OUT, flush=True)


# ---------------- подготовка ----------------
def prepare():
    cfg = os.environ.get("BOT_CONFIG", "")
    if not cfg:
        raise SystemExit("Нет секрета BOT_CONFIG. Запусти push_bot.py на телефоне.")
    with open(os.path.join(HERE, "config.py"), "w", encoding="utf-8") as f:
        f.write(cfg)
    os.makedirs(STATE, exist_ok=True)
    apply_patches()
    seed = {}
    try:
        seed = json.loads(os.environ.get("BOT_STATE") or "{}")
    except ValueError:
        pass
    for name in STATE_FILES:
        cached = os.path.join(STATE, name)
        target = os.path.join(HERE, name)
        if os.path.exists(cached):
            shutil.copyfile(cached, target)
        elif name in seed:
            with open(target, "w", encoding="utf-8") as f:
                f.write(base64.b64decode(seed[name]).decode("utf-8"))
    s = os.environ.get("BOT_SESSION", "").strip()
    if s:
        try:
            from telethon.sessions import SQLiteSession, StringSession
            ss = StringSession(s)
            path = os.path.expanduser("~/tg_session")
            sq = SQLiteSession(path)
            sq.set_dc(ss.dc_id, ss.server_address, ss.port)
            sq.auth_key = ss.auth_key
            sq.save()
            sq.close()
        except Exception as e:
            log(f"сессия Telegram не восстановлена ({type(e).__name__})")


def apply_patches():
    """Применяет установщики кнопок: install_proxy.py и любые patch_*.py из репозитория. Так новые кнопки появляются,
    когда ты присылаешь файл боту в Telegram. Установщики безопасно запускать много раз."""
    import glob
    names = ["install_proxy.py"] + sorted(os.path.basename(p) for p in glob.glob(os.path.join(HERE, "patch_*.py")))
    for name in names:
        if not os.path.exists(os.path.join(HERE, name)):
            continue
        if name == "install_proxy.py" and not os.path.exists(os.path.join(HERE, "proxymenu.py")):
            continue
        try:
            r = subprocess.run([sys.executable, name], cwd=HERE, capture_output=True, text=True, timeout=60)
            if r.returncode != 0:
                log(f"установщик {name} не применился (код {r.returncode})")
        except Exception as e:
            log(f"установщик {name}: {type(e).__name__}")


def save_state():
    mods = {}
    for mn in MODE_MODULES:
        m = sys.modules.get(mn)
        if not m:
            continue
        for k, v in list(vars(m).items()):
            if MODE_NAME.match(k):
                try:
                    json.dumps(v)
                    mods[f"{mn}.{k}"] = v
                except (TypeError, ValueError):
                    pass
    try:
        with open(os.path.join(HERE, "modes.json"), "w", encoding="utf-8") as f:
            json.dump(mods, f, ensure_ascii=False)
    except OSError:
        pass
    os.makedirs(STATE, exist_ok=True)
    for name in STATE_FILES:
        src = os.path.join(HERE, name)
        if os.path.exists(src):
            try:
                shutil.copyfile(src, os.path.join(STATE, name))
            except OSError:
                pass


def restore_modes():
    try:
        with open(os.path.join(HERE, "modes.json"), "r", encoding="utf-8") as f:
            mods = json.load(f)
    except (OSError, ValueError):
        return
    for key, v in mods.items():
        mn, _, k = key.partition(".")
        m = sys.modules.get(mn)
        if m and hasattr(m, k):
            setattr(m, k, v)


# ---------------- основной цикл ----------------
def main():
    prepare()
    real_popen = subprocess.Popen

    class TrackedPopen(real_popen):
        def __init__(self, *a, **k):
            super().__init__(*a, **k)
            _procs.append(self)

    subprocess.Popen = TrackedPopen
    sink = io.StringIO()
    handled = 0
    with contextlib.redirect_stdout(sink), contextlib.redirect_stderr(sink):
        try:
            import extramenu
            extramenu._started = True          # свой фоновый поток не нужен: время проверяем здесь
            import bot_core
            for mn in MODE_MODULES:
                try:
                    __import__(mn)
                except Exception:
                    pass
            bot_core._load_models_cache()
            restore_modes()
            baseline = set(threading.enumerate())
            handled = poll(bot_core, extramenu, baseline)
        finally:
            save_state()
    if os.environ.get("GH_BOT_DEBUG"):
        log(sink.getvalue()[-3000:])
    log(f"Готово: обработано сообщений {handled}")


def workers_alive(baseline):
    alive = [t for t in threading.enumerate() if t not in baseline and t.is_alive()]
    return bool(alive) or any(p.poll() is None for p in _procs)


def poll(bot_core, extramenu, baseline):
    start = time.time()
    deadline = start + LOOP_SECONDS
    offset = None
    handled = 0
    fails = 0
    tick_thread = None
    last_save = time.time()
    while True:
        now = time.time()
        busy = workers_alive(baseline)
        if now >= deadline and not busy:
            break
        if now >= deadline + HARD_EXTRA:
            break
        if (tick_thread is None or not tick_thread.is_alive()) and (now < deadline or tick_thread is None):
            tick_thread = threading.Thread(target=_safe_tick, args=(extramenu,), daemon=True)
            tick_thread.start()
        if LOOP_SECONDS == 0:
            timeout = 0
        else:
            timeout = 10 if now >= deadline else int(max(1, min(25, deadline - now)))
        params = {"timeout": timeout}
        if offset is not None:
            params["offset"] = offset
        try:
            r = bot_core.session.get(f"{bot_core.TG_URL}/getUpdates", params=params, timeout=timeout + 15)
            if r.status_code != 200:
                fails += 1
                if r.status_code == 409:
                    log("Telegram: 409, где-то ещё запущен этот бот (останови его на телефоне).")
                time.sleep(min(5 * fails, 30))
                if fails > 6:
                    break
                continue
            fails = 0
            for upd in r.json().get("result", []):
                offset = upd["update_id"] + 1
                msg = upd.get("message")
                if not msg:
                    continue
                handled += 1
                try:
                    if pre_handle(bot_core, msg):
                        continue
                    bot_core.handle_message(msg)
                except Exception as e:
                    log(f"ошибка в обработке сообщения: {type(e).__name__}")
                    try:
                        bot_core.tg_send(msg["chat"]["id"], "⚠️ Что-то пошло не так, попробуй ещё раз.")
                    except Exception:
                        pass
        except Exception as e:
            fails += 1
            log(f"сбой связи: {type(e).__name__}")
            time.sleep(min(5 * fails, 30))
            if fails > 6:
                break
            continue
        if time.time() - last_save > 60:
            save_state()
            last_save = time.time()
        if LOOP_SECONDS == 0:
            if not workers_alive(baseline):
                break
            time.sleep(3)
    if offset is not None:      # подтверждаем обработанные сообщения, чтобы следующий запуск их не повторил
        try:
            bot_core.session.get(f"{bot_core.TG_URL}/getUpdates",
                                 params={"offset": offset, "limit": 1, "timeout": 0}, timeout=20)
        except Exception:
            pass
    return handled


def pre_handle(bot_core, msg):
    """Сначала пробуем «агентские» возможности: обновление файла из Telegram и диспетчер фраз.
    True, если сообщение обработано здесь. Любая ошибка здесь не мешает обычной обработке."""
    try:
        if msg.get("from", {}).get("id") != bot_core.ALLOWED_USER_ID:
            return False
        chat_id = msg["chat"]["id"]
        send = lambda t: bot_core.tg_send(chat_id, t)
        if msg.get("document"):
            import config
            import updater
            return updater.handle_document(msg, bot_core.TG_TOKEN, getattr(config, "GH_TOKEN", ""),
                                           os.environ.get("GITHUB_REPOSITORY", ""), send)
        text = (msg.get("text") or "").strip()
        if text:
            import dispatcher
            return dispatcher.handle_text(text, chat_id, send)
    except Exception as e:
        log(f"агентский слой: {type(e).__name__}")
    return False


def _safe_tick(extramenu):
    try:
        extramenu.tick()
    except Exception as e:
        log(f"ошибка подъёма по времени: {type(e).__name__}")


if __name__ == "__main__":
    main()
