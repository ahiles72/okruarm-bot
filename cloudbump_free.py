"""
cloudbump.py (бесплатная версия) — кнопки бота запускают БЕСПЛАТНЫЙ браузер на GitHub Actions.

Бот сам ничего не открывает на okru.ru: он только отправляет GitHub команду «запусти процесс okru».
Браузер на сервере GitHub заходит в кабинет, поднимает объявления или создаёт новое, и присылает
отчёт в Telegram сам, поэтому после нажатия кнопки результат придёт отдельным сообщением через пару минут.

Нужно в config.py (их записывает github_setup.py):  GH_TOKEN, GH_REPO (например "ahiles72/okru").
Имена функций те же, что у старой платной версии, поэтому остальной код бота не меняется.
"""
import threading
import time

import requests

try:
    import config
except ImportError:
    config = None

API = "https://api.github.com"
DEFAULT_USER_PAGE = "https://okru.ru/userpubl/%D0%AE%D0%98%D0%9A"
WORKFLOW = "okru.yml"
MIN_GAP_BUMP = 120      # не чаще раза в 2 минуты
MIN_GAP_POST = 180      # защита от двойной публикации
_lock = threading.Lock()
_last = {"bump": 0.0, "post": 0.0}


def _cfg(*names):
    for n in names:
        v = getattr(config, n, "") if config else ""
        if v:
            return str(v).strip()
    return ""


def enabled():
    # всегда True: подсказка про настройку выдаётся из самих функций
    return True


def _need_setup():
    return ("⚠️ Бот не знает, как запустить браузер на GitHub. Выполни в Termux: python github_setup.py "
            "(на вопрос про сохранение токена ответь Д).")


def dispatch(inputs):
    """Запускает процесс okru на GitHub. Возвращает (успех, пояснение)."""
    token, repo = _cfg("GH_TOKEN"), _cfg("GH_REPO")
    if not token or not repo:
        return False, _need_setup()
    try:
        r = requests.post(
            f"{API}/repos/{repo}/actions/workflows/{WORKFLOW}/dispatches",
            headers={"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json",
                     "X-GitHub-Api-Version": "2022-11-28"},
            json={"ref": "main", "inputs": inputs}, timeout=30)
    except requests.exceptions.RequestException as e:
        return False, f"⚠️ Нет связи с GitHub ({type(e).__name__}). Проверь VPN и повтори."
    if r.status_code == 204:
        return True, ""
    if r.status_code == 401:
        return False, "⚠️ GitHub не принял токен (устарел или удалён). Создай новый и запусти python github_setup.py."
    if r.status_code in (403, 404):
        return False, ("⚠️ GitHub отказал (код %s): у токена нет прав repo и workflow или репозиторий назван иначе. "
                       "Создай токен с галочками repo и workflow и запусти python github_setup.py." % r.status_code)
    if r.status_code == 422:
        return False, "⚠️ GitHub не нашёл файл процесса okru.yml. Запусти python github_setup.py ещё раз."
    return False, f"⚠️ GitHub ответил кодом {r.status_code}: {r.text[:150]}"


def bump_all():
    """Запускает подъём. Итог придёт в Telegram от самого браузера на GitHub."""
    with _lock:
        if time.time() - _last["bump"] < MIN_GAP_BUMP:
            return "Подъём только что запускался, подожди пару минут: отчёт придёт отдельным сообщением."
        ok, msg = dispatch({"mode": "bump"})
        if not ok:
            return msg
        _last["bump"] = time.time()
    return "🚀 Запустил браузер на GitHub. Отчёт о подъёме придёт сюда через 2–4 минуты."


def run_async(send):
    def job():
        try:
            send(bump_all())
        except Exception as e:
            print(f"[cloudbump] ошибка: {type(e).__name__}: {e}")
            send("⚠️ Запуск завершился с ошибкой, подробности в окне Termux.")
    threading.Thread(target=job, daemon=True).start()


def post(category, text, phone, price="", photos=None, dry=False):
    """Запускает создание объявления. Итог придёт в Telegram от браузера."""
    with _lock:
        if time.time() - _last["post"] < MIN_GAP_POST:
            return "Объявление только что отправлялось. Подожди несколько минут, чтобы не вышло дубля."
        ok, msg = dispatch({"mode": "post_dry" if dry else "post", "category": category,
                            "text": text, "phone": phone or "", "price": str(price or ""),
                            "photos": ",".join(photos or [])})
        if not ok:
            return msg
        _last["post"] = time.time()
    return ("🚀 Отправил объявление на публикацию бесплатным браузером на GitHub. "
            "Итог придёт сюда через 2–4 минуты. Повторно не отправляй.")
