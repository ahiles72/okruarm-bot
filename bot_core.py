import json
import os
import re
import threading
import time
import requests

import autobump
import bump
import cloudbump
import leads
import myprofile
import okrumenu

# ===== Секреты читаем из config.py (его создаёшь один раз, он не перезаписывается обновлениями) =====
try:
    import config
except ImportError:
    raise SystemExit("Нет файла config.py рядом с bot_core.py. Создай его (см. инструкцию).")

# Старые имена ключей тоже принимаем, чтобы config.py не пришлось править вручную
GEMINI_KEY = getattr(config, "GEMINI_KEY", "") or getattr(config, "GEMINI_API_KEY", "")
OPENROUTER_KEY = getattr(config, "OPENROUTER_KEY", "")
OPENROUTER_MODEL = getattr(config, "OPENROUTER_MODEL", "")  # "" = выбирать автоматически
TG_TOKEN = getattr(config, "TG_TOKEN", "")
ALLOWED_USER_ID = getattr(config, "ALLOWED_USER_ID", 0)

if not TG_TOKEN or TG_TOKEN.startswith("ВСТАВЬ"):
    raise SystemExit("В config.py не заполнен TG_TOKEN.")

# ===== Настройки =====
MODEL_NAME = "gemini-3.8-flash"
RETRY_DELAY = 5
GEMINI_RETRIES = 2            # мало попыток: при сбое быстро уходим на запасные модели
MAX_HISTORY = 20
HISTORY_FILE = "history.json"

# Подбор бесплатных моделей OpenRouter
MODELS_REFRESH = 6 * 3600     # как часто обновлять список с сайта, сек
TOP_N = 12                    # сколько лучших моделей хранить
MAX_MODELS_PER_REQUEST = 6    # сколько разных моделей пробовать на один запрос
BLOCKED_HOURS = 12            # на сколько убирать модель, если она ответила 403 (доступ закрыт)
SEED_MODELS = ["nvidia/nemotron-3.5-lightning:free"]  # модель, которая у тебя уже отвечала
DEAD_HOURS = 24               # на сколько убирать модель, если её больше нет (404)
COOLDOWN_SEC = 600            # на сколько откладывать модель при 429/сбое
MODELS_CACHE = "models_cache.json"
# Порядок предпочтения (по подстроке в названии): что раньше, то лучше
PREFERRED = ["deepseek", "qwen", "llama-3.3", "llama-4", "gemma-3", "mistral", "gpt-oss", "glm", "kimi"]
# Не берём: картиночные, кодовые, мелкие, служебные модели
SKIP_WORDS = ["vision", "-vl", "vl-", "coder", "code", "embed", "image", "guard", "safety",
              "audio", "tts", "whisper", "moderation", "uncensored", "venice", "roleplay"]
MIN_SIZE_B = 12               # модели меньше 12 миллиардов параметров слишком слабые

GEMINI_URL = f"https://generativelanguage.googleapis.com/v1beta/models/{MODEL_NAME}:generateContent"
GEMINI_HEADERS = {"Content-Type": "application/json", "x-goog-api-key": GEMINI_KEY}
OPENROUTER_URL = "https://openrouter.ai/api/v1/chat/completions"
MODELS_URL = "https://openrouter.ai/api/v1/models"
OPENROUTER_HEADERS = {"Authorization": f"Bearer {OPENROUTER_KEY}", "Content-Type": "application/json"}
TG_URL = f"https://api.telegram.org/bot{TG_TOKEN}"
RETRY_CODES = {429, 500, 502, 503, 504}

# Эти слова в чате запускают поиск заказов (как команда /scan)
# Слова, с которых начинается команда поднятия объявлений: «подними», «подними объявление»
BUMP_WORDS = {"подними", "поднять", "поднимай", "поднимите", "/up", "/подними"}

SCAN_TRIGGERS = {
    "заказы", "заказ", "клиенты", "клиент", "лиды", "новые заказы", "новые клиенты",
    "найди заказы", "найди клиентов", "поиск заказов", "/scan", "/заказы", "/клиенты",
}


SCAN_WORDS = {"заказ", "заказы", "заказов", "клиент", "клиенты", "клиентов", "лиды"}


class _ThreadSession:
    """У каждого потока (бот и поиск лидов) своя сессия requests."""
    _local = threading.local()

    def _s(self):
        if not hasattr(self._local, "s"):
            self._local.s = requests.Session()
        return self._local.s

    def post(self, *a, **k):
        return self._s().post(*a, **k)

    def get(self, *a, **k):
        return self._s().get(*a, **k)


session = _ThreadSession()


# ===== История (общая для всех моделей, хранится в файле) =====
# Формат: {"chat_id": [{"role": "user"/"assistant", "text": "..."}]}
def load_history():
    try:
        with open(HISTORY_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    except (FileNotFoundError, ValueError):
        return {}


def save_history():
    try:
        tmp = HISTORY_FILE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(histories, f, ensure_ascii=False)
        os.replace(tmp, HISTORY_FILE)
    except OSError as e:
        print(f"⚠️ Не удалось сохранить историю: {e}")


histories = load_history()


def get_context(history):
    ctx = history[-MAX_HISTORY:]
    while ctx and ctx[0]["role"] != "user":  # контекст должен начинаться с реплики пользователя
        ctx = ctx[1:]
    return ctx


# ===== Gemini (основная) =====
def call_gemini_ex(ctx):
    """Возвращает (текст, причина_ошибки)."""
    if not GEMINI_KEY or GEMINI_KEY.startswith("ВСТАВЬ"):
        return None, "ключ Gemini не задан"
    contents = [
        {"role": "model" if m["role"] == "assistant" else "user", "parts": [{"text": m["text"]}]}
        for m in ctx
    ]
    err = "неизвестная ошибка"
    for attempt in range(1, GEMINI_RETRIES + 1):
        try:
            r = session.post(GEMINI_URL, json={"contents": contents},
                             headers=GEMINI_HEADERS, timeout=45)
        except requests.exceptions.RequestException as e:
            err = "нет связи / таймаут"
            print(f"❌ Gemini: сбой соединения ({type(e).__name__}) {attempt}/{GEMINI_RETRIES}")
            time.sleep(RETRY_DELAY)
            continue

        if r.status_code == 200:
            try:
                return r.json()["candidates"][0]["content"]["parts"][0]["text"], ""
            except (KeyError, IndexError, ValueError):
                print("⚠️ Gemini: пустой или заблокированный ответ")
                return None, "пустой или заблокированный ответ"

        err = f"код {r.status_code}"
        print(f"⏳ Gemini: код {r.status_code} {attempt}/{GEMINI_RETRIES}")
        if r.status_code in RETRY_CODES:
            time.sleep(RETRY_DELAY)
            continue
        return None, err  # 400/403/404: повторять бессмысленно
    return None, err


def call_gemini(ctx):
    return call_gemini_ex(ctx)[0]


# ===== Подбор бесплатных моделей OpenRouter =====
_mlock = threading.RLock()
_models = []      # ранжированный список id моделей
_models_ts = 0    # когда список обновляли в последний раз
_dead = {}        # id -> до какого времени модель считаем несуществующей
_cool = {}        # id -> до какого времени модель «отдыхает» (лимит/сбой)
_good = {}        # id -> когда модель в последний раз ответила успешно (пробуем первой)


def _load_models_cache():
    global _models, _models_ts
    try:
        with open(MODELS_CACHE, "r", encoding="utf-8") as f:
            d = json.load(f)
        now = time.time()
        _models = list(d.get("models", []))
        _models_ts = float(d.get("ts", 0))
        _dead.update({k: v for k, v in d.get("dead", {}).items() if v > now})
        _good.update({k: v for k, v in d.get("good", {}).items()})
    except (FileNotFoundError, ValueError, OSError, AttributeError):
        pass


def _save_models_cache():
    with _mlock:
        try:
            tmp = MODELS_CACHE + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump({"ts": _models_ts, "models": _models, "dead": _dead, "good": _good},
                          f, ensure_ascii=False)
            os.replace(tmp, MODELS_CACHE)
        except OSError:
            pass


def fetch_free_models():
    """Свежий список бесплатных текстовых моделей с OpenRouter (ключ не нужен)."""
    headers = {"Authorization": f"Bearer {OPENROUTER_KEY}"} if OPENROUTER_KEY and not OPENROUTER_KEY.startswith("ВСТАВЬ") else {}
    r = session.get(MODELS_URL, headers=headers, timeout=30)
    if r.status_code != 200:
        raise RuntimeError(f"код {r.status_code}: {r.text[:100]}")
    out = []
    for m in r.json().get("data", []):
        mid = str(m.get("id", ""))
        low = mid.lower()
        if not mid.endswith(":free"):
            continue
        pr = m.get("pricing") or {}
        if str(pr.get("prompt", "1")) not in ("0", "0.0") or str(pr.get("completion", "1")) not in ("0", "0.0"):
            continue
        out_mod = (m.get("architecture") or {}).get("output_modalities")
        if out_mod and out_mod != ["text"]:
            continue
        ctx = m.get("context_length") or 0
        if ctx < 8000:
            continue
        if any(w in low for w in SKIP_WORDS):
            continue
        sizes = [float(x) for x in re.findall(r"(\d+(?:\.\d+)?)b", low)]
        if sizes and max(sizes) < MIN_SIZE_B:
            continue
        out.append({"id": mid, "ctx": ctx})
    return out


def rank_models(models):
    def key(m):
        low = m["id"].lower()
        idx = next((i for i, p in enumerate(PREFERRED) if p in low), len(PREFERRED))
        return (idx, -m["ctx"])
    return [m["id"] for m in sorted(models, key=key)]


def refresh_models(force=False):
    global _models, _models_ts
    with _mlock:
        if not force and time.time() - _models_ts < MODELS_REFRESH:
            return
    try:
        found = rank_models(fetch_free_models())
    except Exception as e:
        print(f"⚠️ Не удалось обновить список моделей ({type(e).__name__}: {e}), пробую позже")
        found = []
    with _mlock:
        if found:
            _models = found[:TOP_N]
            _models_ts = time.time()
            print(f"📋 Бесплатных моделей найдено: {len(found)}. Первые: {', '.join(_models[:3])}")
        else:
            _models_ts = time.time() - MODELS_REFRESH + 600  # повтор через 10 минут
        _save_models_cache()


def _mark_dead(model, hours=DEAD_HOURS):
    with _mlock:
        _dead[model] = time.time() + hours * 3600
        _good.pop(model, None)
        _save_models_cache()
    print(f"🗑 Модель {model} недоступна, убрана на {hours} ч")


def _mark_good(model):
    with _mlock:
        _good[model] = time.time()
        _save_models_cache()


def _mark_cooldown(model):
    with _mlock:
        _cool[model] = time.time() + COOLDOWN_SEC


def candidate_models():
    refresh_models()
    now = time.time()
    with _mlock:
        cands = []
        if OPENROUTER_MODEL and not OPENROUTER_MODEL.startswith("ВСТАВЬ"):
            cands.append(OPENROUTER_MODEL)  # твоя модель из config.py идёт первой
        cands += sorted(_good, key=_good.get, reverse=True)  # те, что уже отвечали, идут вперёд
        cands += _models
        cands += SEED_MODELS
        cands.append("openrouter/free")     # страховка: роутер сам выберет живую
        seen, live = set(), []
        for m in cands:
            if m in seen:
                continue
            seen.add(m)
            if _dead.get(m, 0) > now or _cool.get(m, 0) > now:
                continue
            live.append(m)
    return live or ["openrouter/free"]


def models_text():
    refresh_models()
    now = time.time()
    with _mlock:
        lines = ["Бесплатные модели OpenRouter (по приоритету):"]
        shown = list(dict.fromkeys(list(_good) + _models + SEED_MODELS))[:10]
        for m in shown:
            if _dead.get(m, 0) > now:
                mark = "❌ закрыта/нет"
            elif _cool.get(m, 0) > now:
                mark = "⏳ отдыхает"
            elif m in _good:
                mark = "⭐ отвечала"
            else:
                mark = "✅"
            lines.append(f"{mark} {m}")
        if not _models:
            lines.append("(список пока пуст, используется openrouter/free)")
        lines.append("Страховка: openrouter/free")
    return "\n".join(lines)


# ===== OpenRouter (запасная) =====
def call_openrouter_ex(ctx):
    """Возвращает (текст, модель, причина_ошибки). Пробует несколько моделей по очереди."""
    if not OPENROUTER_KEY or OPENROUTER_KEY.startswith("ВСТАВЬ"):
        return None, None, "ключ OpenRouter не задан"
    messages = [{"role": m["role"], "content": m["text"]} for m in ctx]
    errors = []
    blocked_now = []
    for model in candidate_models()[:MAX_MODELS_PER_REQUEST]:
        try:
            r = session.post(OPENROUTER_URL, json={"model": model, "messages": messages},
                             headers=OPENROUTER_HEADERS, timeout=60)
        except requests.exceptions.ConnectionError as e:
            print(f"❌ OpenRouter: нет связи ({type(e).__name__})")
            return None, None, "нет связи с OpenRouter"
        except requests.exceptions.RequestException as e:
            print(f"⏳ OpenRouter [{model}]: {type(e).__name__}")
            errors.append("таймаут")
            _mark_cooldown(model)
            continue

        if r.status_code == 200:
            try:
                text = r.json()["choices"][0]["message"]["content"]
            except (KeyError, IndexError, ValueError, TypeError):
                text = None
            if text and text.strip():
                _mark_good(model)
                return text, model, ""
            print(f"⚠️ OpenRouter [{model}]: пустой ответ")
            errors.append("пусто")
            _mark_cooldown(model)
            continue

        code = r.status_code
        print(f"⚠️ OpenRouter [{model}]: код {code} {r.text[:150]}")
        errors.append(str(code))
        if code == 401:
            return None, None, "ключ OpenRouter не принят (код 401), проверь OPENROUTER_KEY в config.py"
        if code == 403:
            blocked_now.append(model)
            _mark_dead(model, BLOCKED_HOURS)  # этой модели доступ закрыт, пробуем следующую
        elif code in (402, 404, 410):
            _mark_dead(model)   # модели больше нет или она стала платной
        else:
            _mark_cooldown(model)
    if errors and all(e == "403" for e in errors):
        # закрыто всё сразу: значит, проблема в сети/VPN, а не в моделях. Отметки снимаем,
        # чтобы после исправления сети бот не обходил их ещё 12 часов
        with _mlock:
            for m in blocked_now:
                _dead.pop(m, None)
            _save_models_cache()
        return None, None, "OpenRouter закрыл доступ (403) ко всем пробованным моделям: проверь VPN/регион"
    return None, None, ("все модели ответили ошибкой: " + ", ".join(errors)) if errors else "нет доступных моделей"


def call_openrouter(ctx):
    return call_openrouter_ex(ctx)[0]


# ===== Общий запрос =====
def ask_ai(chat_id, prompt_text):
    key = str(chat_id)
    history = histories.setdefault(key, [])
    history.append({"role": "user", "text": prompt_text})
    ctx = get_context(history)

    answer, gerr = call_gemini_ex(ctx)
    footer = ""
    oerr = ""
    if answer is None:
        print("🔁 Переключаюсь на запасную модель (OpenRouter)")
        answer, model, oerr = call_openrouter_ex(ctx)
        if answer is not None:
            footer = f"\n\n(ответила запасная модель: {model})"

    if answer is None:
        history.pop()
        return (f"⚠️ Обе модели сейчас недоступны.\nGemini: {gerr}\nOpenRouter: {oerr}\n"
                "Попробуй через пару минут.")

    history.append({"role": "assistant", "text": answer})
    del history[:-MAX_HISTORY]
    save_history()
    return answer + footer


def ask_ai_once(prompt_text):
    """Одиночный запрос без истории (для поиска лидов): Gemini, затем OpenRouter."""
    ctx = [{"role": "user", "text": prompt_text}]
    answer = call_gemini(ctx)
    if answer is None:
        answer = call_openrouter(ctx)
    return answer


# ===== Telegram =====
def tg_send(chat_id, text, markup=None):
    for i in range(0, len(text), 4000):  # лимит Telegram: 4096 символов
        part = text[i:i + 4000]
        for attempt in range(3):
            try:
                r = session.post(f"{TG_URL}/sendMessage",
                                 json={"chat_id": chat_id, "text": part,
                                       "reply_markup": markup or myprofile.MAIN_KB}, timeout=30)
                if r.status_code < 500 and r.status_code != 429:
                    break
            except requests.exceptions.RequestException as e:
                print(f"❌ Telegram: не удалось отправить ({type(e).__name__}), попытка {attempt + 1}/3")
            time.sleep(3 * (attempt + 1))


def tg_typing(chat_id):
    try:
        session.post(f"{TG_URL}/sendChatAction",
                     json={"chat_id": chat_id, "action": "typing"}, timeout=10)
    except requests.exceptions.RequestException:
        pass


def tg_delete(chat_id, message_id):
    try:
        session.post(f"{TG_URL}/deleteMessage",
                     json={"chat_id": chat_id, "message_id": message_id}, timeout=10)
    except requests.exceptions.RequestException:
        pass


def handle_message(msg):
    chat_id = msg["chat"]["id"]
    user_id = msg.get("from", {}).get("id")
    text = (msg.get("text") or "").strip()

    if ALLOWED_USER_ID == 0:
        tg_send(chat_id, f"Твой ID: {user_id}\nВпиши его в ALLOWED_USER_ID в config.py и перезапусти бота.")
        return

    if user_id != ALLOWED_USER_ID:
        return

    if (msg.get("photo") or msg.get("document") or msg.get("video")) and not text:
        res_ph = okrumenu.handle_photo(msg, lambda t: tg_send(chat_id, t))
        if res_ph:
            tg_send(chat_id, res_ph[0], res_ph[1])
            return

    if not text:
        tg_send(chat_id, "Пока понимаю только текст.")
        return

    # Меню «Окру»: мои объявления и создание нового
    res_ok = okrumenu.handle(text, lambda t: tg_send(chat_id, t))
    if res_ok:
        reply, markup = res_ok
        tg_send(chat_id, reply, markup)
        return

    # Кнопки меню и «Мой профиль»
    res = myprofile.handle(text)
    if res:
        reply, markup, delete_it = res
        if delete_it and msg.get("message_id"):
            tg_delete(chat_id, msg["message_id"])  # убираем из чата сообщение с ключом
        tg_send(chat_id, reply, markup)
        return

    if text in ("/start", "/help"):
        tg_send(chat_id, "Привет! Просто пиши вопрос.\n"
                         "/reset — очистить память диалога\n"
                         "«заказы» или «клиенты» — найти свежие заказы сейчас\n"
                         "«подними» — поднять все мои объявления на okru.ru прямо сейчас\n"
                         "«расписание» — когда сегодня подниму сам (каждый день с 8 до 9 утра)\n"
                         "«авто выкл» / «авто вкл» — выключить или включить автоподнятие\n"
                         "/stats — лимиты поиска за сегодня\n"
                         "/models — какие запасные модели сейчас доступны")
        return

    norm = re.sub(r"[^\w/ ]", "", text.lower()).strip()
    words = norm.split()

    # Автоподнятие: расписание и включение/выключение
    if norm in ("расписание", "/schedule", "когда поднимешь", "когда подниму"):
        tg_send(chat_id, autobump.status_text())
        return
    if norm in ("авто выкл", "авто выключить", "авто стоп", "/autooff"):
        tg_send(chat_id, autobump.set_auto(False))
        return
    if norm in ("авто вкл", "авто включить", "авто старт", "/autoon"):
        tg_send(chat_id, autobump.set_auto(True))
        return

    # «подними» / «подними объявление» поднимает ВСЕ твои объявления на okru.ru
    if words and len(words) <= 3 and words[0] in BUMP_WORDS:
        tg_send(chat_id, "⬆️ Захожу в твой кабинет на okru.ru и поднимаю объявления, подожди минуту...")
        # Если в config.py есть BROWSER_USE_KEY, поднимаем через облачный браузер (он входит на сайт как человек),
        # иначе пробуем обычным способом.
        (cloudbump if cloudbump.enabled() else bump).run_async(lambda t: tg_send(chat_id, t))
        return

    # Слово «заказы» или «клиенты» запускает поиск свежих объявлений
    # точная фраза из списка ИЛИ короткое сообщение (до 3 слов), начинающееся с «заказ(ы)/клиент(ы)»
    if norm in SCAN_TRIGGERS or (words and len(words) <= 3 and words[0] in SCAN_WORDS):
        tg_send(chat_id, "🔎 Ищу новые заказы, это займёт несколько минут. "
                         "Присылаю по одному, как найду...")
        leads.scan_async()
        return

    if text == "/stats":
        tg_send(chat_id, leads.stats_text())
        return

    if text == "/models":
        tg_send(chat_id, models_text())
        return

    if text in ("/reset", "/сброс"):
        histories.pop(str(chat_id), None)
        save_history()
        tg_send(chat_id, "🧹 Память диалога очищена.")
        return

    tg_typing(chat_id)
    tg_send(chat_id, ask_ai(chat_id, text))


def main():
    print("🤖 Telegram-бот запущен. Остановка: Ctrl+C")
    _load_models_cache()
    threading.Thread(target=refresh_models, daemon=True).start()
    if ALLOWED_USER_ID != 0:
        leads.start(ask_ai_once, lambda text: tg_send(ALLOWED_USER_ID, text))
        # каждый день в случайное время с 8 до 9 утра (МСК) сам поднимает объявления
        autobump.start(lambda text: tg_send(ALLOWED_USER_ID, text),
                       lambda: (cloudbump if cloudbump.enabled() else bump).bump_all())

    offset = None
    fails = 0
    while True:
        try:
            params = {"timeout": 30}
            if offset is not None:
                params["offset"] = offset
            r = session.get(f"{TG_URL}/getUpdates", params=params, timeout=40)
            if r.status_code != 200:
                print(f"⚠️ Telegram код {r.status_code}: {r.text[:200]}")
                if r.status_code == 409:
                    print("   Похоже, запущен второй экземпляр бота. Останови лишний: pkill -f bot_core.py")
                fails += 1
                time.sleep(min(RETRY_DELAY * fails, 60))
                continue
            fails = 0
            for upd in r.json().get("result", []):
                offset = upd["update_id"] + 1
                msg = upd.get("message")
                if msg:
                    try:
                        handle_message(msg)
                    except Exception as e:  # одно «плохое» сообщение не должно останавливать бота
                        print(f"⚠️ Ошибка при обработке сообщения: {type(e).__name__}: {e}")
                        try:
                            tg_send(msg["chat"]["id"], "⚠️ Что-то пошло не так при обработке, попробуй ещё раз.")
                        except Exception:
                            pass
        except requests.exceptions.RequestException as e:
            fails += 1
            wait = min(RETRY_DELAY * fails, 60)  # пауза растёт до минуты, чтобы не засорять лог
            print(f"❌ Telegram: сбой соединения ({type(e).__name__}). Повтор через {wait} сек...")
            time.sleep(wait)
        except KeyboardInterrupt:
            print("\n🛑 Остановлено.")
            break


if __name__ == "__main__":
    main()
