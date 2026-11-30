"""
okru_actions.py — настоящий браузер (Chromium + Playwright): заходит в кабинет okru.ru и поднимает ВСЕ объявления.
Запускается на бесплатном сервере GitHub Actions (см. okru.yml), результат присылает в Telegram.

  python okru_actions.py bump    — поднять все объявления (по умолчанию)
  python okru_actions.py recon_post / post_dry / post — разведка формы, пробное и настоящее создание объявления
  python okru_actions.py recon   — разведка: прислать в Telegram устройство формы входа и меню «⋮» (ничего не меняет)

Настройки берутся из переменных окружения (в GitHub это «Secrets»):
  OKRU_LOGIN, OKRU_PASSWORD, TG_TOKEN, TG_CHAT_ID, а также необязательно OKRU_USER_PAGE и OKRU_BASE.
Пароль нигде не печатается и не отправляется, кроме формы входа на okru.ru.
"""
import os
import random
import re
import sys
import time

import requests
from playwright.sync_api import TimeoutError as PWTimeout
from playwright.sync_api import sync_playwright

BASE = os.environ.get("OKRU_BASE", "https://okru.ru").rstrip("/")
LOGIN = os.environ.get("OKRU_LOGIN", "")
PASSWORD = os.environ.get("OKRU_PASSWORD", "")
USER_PAGE = os.environ.get("OKRU_USER_PAGE") or f"{BASE}/userpubl/%D0%AE%D0%98%D0%9A"
TG_TOKEN = os.environ.get("TG_TOKEN", "")
TG_CHAT = os.environ.get("TG_CHAT_ID", "")
MODE = (sys.argv[1] if len(sys.argv) > 1 else "bump").strip().lower()
KEY_RE = re.compile(r"[A-Za-z0-9_\-]{24,}")
MAX_ADS = 30


# ======================= ВСПОМОГАТЕЛЬНОЕ =======================
def mask(s):
    s = str(s)
    if PASSWORD and len(PASSWORD) > 3:
        s = s.replace(PASSWORD, "***")
    return KEY_RE.sub("xxx", s)


def notify(text):
    text = mask(text)
    print(text)
    if not (TG_TOKEN and TG_CHAT):
        return
    for i in range(0, len(text), 3800):
        try:
            requests.post(f"https://api.telegram.org/bot{TG_TOKEN}/sendMessage",
                          json={"chat_id": TG_CHAT, "text": text[i:i + 3800]}, timeout=30)
        except requests.exceptions.RequestException as e:
            print("Telegram недоступен:", type(e).__name__)


def notify_photo(path, caption=""):
    """Отправляет скриншот. Если Telegram не принял его как фото (слишком длинный), отправляет файлом."""
    if not (TG_TOKEN and TG_CHAT) or not os.path.exists(path):
        return
    for method, field in (("sendPhoto", "photo"), ("sendDocument", "document")):
        try:
            with open(path, "rb") as f:
                r = requests.post(f"https://api.telegram.org/bot{TG_TOKEN}/{method}",
                                  data={"chat_id": TG_CHAT, "caption": mask(caption)[:900]}, files={field: f}, timeout=60)
            if r.status_code == 200:
                return
            print(f"{method}: код {r.status_code} {r.text[:120]}")
        except requests.exceptions.RequestException as e:
            print(f"Не смог отправить скриншот ({method}):", type(e).__name__)


def logged_in(page):
    html = page.content().lower()
    return bool(re.search(r">\s*(выход|выйти)\s*<", html) or re.search(r"href=[\"'][^\"']*(logout|/exit|exit=)", html)
                or "поднять вверх" in html)


DIAG = []


def diag_state(page, tag):
    try:
        cookies = ",".join(sorted({c["name"] for c in page.context.cookies()}))
        text = re.sub(r"\s+", " ", page.inner_text("body"))[:350]
        DIAG.append(f"[{tag}] адрес: {mask(page.url)} | cookie: {cookies} | текст: {mask(text)}")
    except Exception as e:
        DIAG.append(f"[{tag}] не удалось собрать: {e}")


def ad_ids(html):
    ids = re.findall(r"Постоянный номер объявления\"[^>]*>\s*№\s*(\d{5,})", html) or re.findall(r"№\s*(\d{5,})", html)
    return list(dict.fromkeys(ids))


def snippet(locator, limit=1500):
    try:
        return mask(re.sub(r"\s+", " ", locator.evaluate("e => e.outerHTML"))[:limit])
    except Exception:
        return "(не удалось получить код)"


def settle(page, ms=1500):
    try:
        page.wait_for_load_state("networkidle", timeout=15000)
    except PWTimeout:
        pass
    page.wait_for_timeout(ms)


# ======================= ВХОД =======================
def do_login(page):
    page.goto(f"{BASE}/loginpage?page=my", wait_until="domcontentloaded", timeout=45000)
    settle(page, 800)
    form = page.locator("form:has(input[type=password]), form:has(input[name=password])").first
    scope = form if form.count() else page
    user = scope.locator("input[name=login], input[name=log], input[type=text], input[type=email]").locator("visible=true").first
    pwd = scope.locator("input[type=password], input[name=password]").locator("visible=true").first
    user.fill(LOGIN)
    pwd.fill(PASSWORD)
    submit = scope.locator("input[type=submit], button[type=submit], input[name=submit_login], button").locator("visible=true").first
    try:
        if submit.count():
            submit.click(timeout=10000)
        else:
            pwd.press("Enter")
    except PWTimeout:
        pwd.press("Enter")
    settle(page)
    diag_state(page, "после нажатия Войти")
    if not logged_in(page):
        page.goto(USER_PAGE, wait_until="domcontentloaded", timeout=45000)
        settle(page, 800)
        diag_state(page, "страница объявлений")
    return logged_in(page)


# ======================= ПОДНЯТИЕ =======================
def open_menu(page, header):
    """Открывает меню «⋮» у объявления и ждёт пункт «Поднять вверх». Возвращает локатор пункта или None."""
    item = page.locator("text=Поднять вверх").locator("visible=true")
    cands = header.locator("[class*=menu i], [class*=more i], [class*=dots i], [class*=drop i], [class*=opt i], "
                           "[class*=act i], [onclick], button, i, img")
    n = min(cands.count(), 12)
    for k in range(n):
        el = cands.nth(k)
        try:
            if not el.is_visible():
                continue
            el.click(timeout=3000)
            page.wait_for_timeout(700)
            if item.count():
                return item.first
        except Exception:
            continue
    # три точки как текстовый символ
    dots = header.get_by_text(re.compile(r"^\s*[⋮︙…⋯·.]{1,5}\s*$"))
    for k in range(min(dots.count(), 3)):
        try:
            dots.nth(k).click(timeout=3000)
            page.wait_for_timeout(700)
            if item.count():
                return item.first
        except Exception:
            continue
    # запасной вариант: нажать у правого края заголовка, где нарисованы три точки
    box = header.bounding_box()
    if box:
        for fy in (0.5, 0.25, 0.75):
            for dx in (18, 30, 45):
                page.mouse.click(box["x"] + box["width"] - dx, box["y"] + box["height"] * fy)
                page.wait_for_timeout(500)
                if item.count():
                    return item.first
    return None


def bump_one(page, ad_id):
    page.goto(USER_PAGE, wait_until="domcontentloaded", timeout=45000)
    settle(page, 800)
    header = page.locator("header").filter(has_text=f"№{ad_id}").last
    if not header.count():
        return False, "не нашёл заголовок объявления на странице"
    header.scroll_into_view_if_needed()
    item = open_menu(page, header)
    if item is None:
        page.screenshot(path=f"fail_{ad_id}.png")
        return False, "не нашёл пункт «Поднять вверх» в меню «⋮». Код заголовка: " + snippet(header)
    item.click(timeout=8000)
    settle(page, 1200)
    body = page.content()
    if re.search(r"успешно\s+поднято", body, re.I):
        return True, "поднято"
    if re.search(r"поднят", body, re.I):
        return True, "поднято (сайт сообщил о подъёме)"
    page.screenshot(path=f"fail_{ad_id}.png")
    hint = re.search(r"(нельзя|не\s+более|слишком|раз\s+в|подождите|ошибк)[^<]{0,120}", body, re.I)
    return False, "после нажатия нет сообщения о подъёме" + (f" (сайт пишет: {hint.group(0)})" if hint else "")


def run_bump(page):
    page.goto(USER_PAGE, wait_until="domcontentloaded", timeout=45000)
    settle(page, 800)
    ids = ad_ids(page.content())[:MAX_ADS]
    if not ids:
        page.screenshot(path="fail_list.png")
        notify_photo("fail_list.png", "Не нашёл объявления на странице")
        return "⚠️ Вход удался, но на странице объявлений я не нашёл ни одного объявления."
    results = []
    for n, ad_id in enumerate(ids):
        if n:
            time.sleep(random.uniform(3, 7))
        try:
            ok, msg = bump_one(page, ad_id)
        except Exception as e:
            ok, msg = False, f"ошибка {type(e).__name__}: {str(e)[:150]}"
        results.append((ad_id, ok, msg))
        if not ok and os.path.exists(f"fail_{ad_id}.png"):
            notify_photo(f"fail_{ad_id}.png", f"№{ad_id}: {msg[:200]}")
    good = [r for r in results if r[1]]
    lines = [f"⬆️ Поднято объявлений: {len(good)} из {len(results)}"]
    for ad_id, ok, msg in results:
        lines.append(f"{'✅' if ok else '⚠️'} №{ad_id}: {msg}")
    return "\n".join(lines)


# ======================= РАЗВЕДКА =======================
def run_recon(page):
    out = ["🔬 Разведка okru.ru (ничего не менялось)"]
    page.goto(f"{BASE}/loginpage?page=my", wait_until="domcontentloaded", timeout=45000)
    settle(page, 800)
    form = page.locator("form:has(input[type=password])").first
    out.append("Форма входа: " + (snippet(form, 1200) if form.count() else "форма не найдена"))
    ok = do_login(page)
    out.append(f"Вход: {'удался' if ok else 'НЕ удался'}; адрес: {mask(page.url)}")
    out += DIAG
    page.goto(USER_PAGE, wait_until="domcontentloaded", timeout=45000)
    settle(page, 800)
    ids = ad_ids(page.content())
    out.append(f"Объявления: {', '.join(ids) or 'не видно'}")
    if ids:
        header = page.locator("header").filter(has_text=f"№{ids[0]}").last
        out.append("Заголовок первого объявления: " + snippet(header, 1800))
    page.screenshot(path="recon.png")
    notify("\n\n".join(out))
    notify_photo("recon.png", "Страница объявлений глазами браузера")



# ======================= СОЗДАНИЕ ОБЪЯВЛЕНИЯ =======================
AD_CATEGORY = os.environ.get("AD_CATEGORY", "").strip()
AD_TEXT = os.environ.get("AD_TEXT", "").strip()
AD_PHONE = os.environ.get("AD_PHONE", "").strip()
AD_PRICE = re.sub(r"\D", "", os.environ.get("AD_PRICE", ""))
AD_PHOTOS = [x.strip() for x in os.environ.get("AD_PHOTOS", "").split(",") if x.strip()]
AD_PHOTO_PATHS = [x.strip() for x in os.environ.get("AD_PHOTO_PATHS", "").split(",") if x.strip()]   # для проверки без Telegram

FORM_JS = """() => {
  const vis = e => !!(e.offsetWidth || e.offsetHeight || e.getClientRects().length);
  const out = [];
  document.querySelectorAll('form').forEach((f, i) => {
    const L = [`ФОРМА ${i}: action=${f.getAttribute('action')} method=${f.method}`];
    f.querySelectorAll('select').forEach(x => L.push(`  select name=${x.name} id=${x.id} видим=${vis(x)} варианты=[` +
      Array.from(x.options).slice(0, 70).map(o => o.text.trim()).join(' | ') + ']'));
    f.querySelectorAll('input').forEach(x => { if (x.type !== 'hidden') L.push(`  input type=${x.type} name=${x.name} id=${x.id} placeholder=${x.placeholder} видим=${vis(x)}`); });
    f.querySelectorAll('textarea').forEach(x => L.push(`  textarea name=${x.name} id=${x.id} placeholder=${x.placeholder} видим=${vis(x)}`));
    f.querySelectorAll('button').forEach(x => L.push(`  button type=${x.type} текст=${x.innerText.trim().slice(0, 40)} видим=${vis(x)}`));
    out.push(L.join('\\n'));
  });
  return out.join('\\n\\n');
}"""

ADD_HINT = re.compile(r"(добавить|подать|разместить|создать|новое)\s*(объявлен|публикац)?", re.I)


def add_links(page):
    """Ссылки, похожие на «Добавить объявление» (текст/адрес)."""
    found = []
    try:
        found = page.evaluate("""() => Array.from(document.querySelectorAll('a')).map(a => ({
            href: a.href, text: (a.innerText || a.title || '').trim().slice(0, 40)
        })).filter(x => /add|new|dobav|podat|create|publ|razm/i.test(x.href) || /добав|подать|разместить|созда/i.test(x.text))""")
    except Exception:
        pass
    uniq, seen = [], set()
    for x in found:
        if x["href"] not in seen and "userpubl" not in x["href"]:
            seen.add(x["href"])
            uniq.append(x)
    return uniq[:15]


def open_add_form(page):
    """Открывает форму нового объявления (okru.ru/addnew). Возвращает (удалось, список_найденных_ссылок)."""
    links = []
    for url in (f"{BASE}/addnew", f"{BASE}/"):
        try:
            page.goto(url, wait_until="domcontentloaded", timeout=45000)
            settle(page, 800)
            if not links:
                links = add_links(page)
            if page.locator("textarea").locator("visible=true").count():
                return True, links
        except Exception:
            continue
    for x in links[:4]:
        try:
            page.goto(x["href"], wait_until="domcontentloaded", timeout=45000)
            settle(page, 800)
            if page.locator("textarea").locator("visible=true").count():
                return True, links
        except Exception:
            continue
    return False, links


def stems(text):
    return {w[:5] for w in re.findall(r"[а-яёa-z]{4,}", text.lower())}


# подкатегории раздела «Услуги» (как они названы на сайте)
SERVICE_SUBS = ["Работы на участке", "Отделка ремонт стройка", "Красота уход", "Авторемонт", "Транспортные услуги",
                "Бухгалт юридич услуги", "Обучение курсы", "Секции и тренировки", "Компьютерные услуги",
                "Фото, видео, ведущие", "Мебельные услуги", "Медицинские услуги", "Услуги для детей",
                "Услуги для животных", "Бытовые услуги", "Другие услуги", "Попутчики"]
CAT_HEADER = re.compile(r"Нажмите, чтобы выбрать категорию|Категория выбрана|Выберите категорию|Выбор подкатегории")


def resolve_category(category):
    """«Услуги > Отделка ремонт стройка» -> (раздел, подкатегория). Если стрелки нет, подбираем среди «Услуг»."""
    if ">" in category:
        top, sub = [x.strip() for x in category.split(">", 1)]
        return top, sub
    want, best, score = stems(category), None, 0
    for sub in SERVICE_SUBS:
        sc = len(stems(sub) & want)
        if sc > score:
            best, score = sub, sc
    return ("Услуги", best) if best else (None, None)


def click_label(page, label):
    el = page.get_by_text(label, exact=True).locator("visible=true").first
    el.scroll_into_view_if_needed()
    el.click(timeout=8000)
    settle(page, 600)


def pick_category(page, category):
    """Выбирает рубрику в окне выбора категории на сайте. Возвращает (ok, текст)."""
    top, sub = resolve_category(category)
    if not top or not sub:
        return False, "не смог понять рубрику «%s» (напиши как «Услуги > Отделка ремонт стройка»)" % category
    page.get_by_text(CAT_HEADER).locator("visible=true").first.click(timeout=8000)
    settle(page, 600)
    click_label(page, top)
    click_label(page, sub)
    chosen = page.get_by_text(re.compile(r"Категория выбрана")).locator("visible=true")
    if not chosen.count() or sub.lower()[:8] not in re.sub(r"\s+", " ", chosen.first.inner_text()).lower():
        return False, f"после выбора «{top} > {sub}» сайт не подтвердил категорию"
    return True, f"{top} > {sub}"



def fetch_photos():
    """Скачивает фото, присланные боту в Telegram (по file_id), во временную папку. Возвращает список путей."""
    if AD_PHOTO_PATHS:
        return AD_PHOTO_PATHS
    paths = []
    os.makedirs("photos", exist_ok=True)
    for n, fid in enumerate(AD_PHOTOS[:5], 1):
        r = requests.get(f"https://api.telegram.org/bot{TG_TOKEN}/getFile", params={"file_id": fid}, timeout=30).json()
        if not r.get("ok"):
            raise RuntimeError("Telegram не отдал фото №%d" % n)
        fp = r["result"]["file_path"]
        ext = os.path.splitext(fp)[1] or ".jpg"
        data = requests.get(f"https://api.telegram.org/file/bot{TG_TOKEN}/{fp}", timeout=60)
        data.raise_for_status()
        out = f"photos/photo{n}{ext}"
        with open(out, "wb") as f:
            f.write(data.content)
        paths.append(out)
    return paths


def upload_photos(page, paths):
    """Загружает фото в форму объявления. Возвращает (ok, пояснение)."""
    inp = page.locator("input[type=file]")
    if inp.count():
        try:
            inp.first.set_input_files(paths)
            settle(page, 3000 + 1500 * len(paths))
            return True, "через поле выбора файла"
        except Exception:
            ok_n = 0
            for pth in paths:           # поле принимает только по одному файлу
                try:
                    inp.first.set_input_files(pth)
                    settle(page, 3500)
                    ok_n += 1
                except Exception:
                    break
            if ok_n:
                return True, f"по одному ({ok_n} из {len(paths)})"
    btn = page.get_by_text("Загрузить фото из папки").locator("visible=true").first
    try:
        with page.expect_file_chooser(timeout=8000) as fc:
            btn.click()
        fc.value.set_files(paths)
        settle(page, 3000 + 1500 * len(paths))
        return True, "через кнопку «Загрузить фото из папки»"
    except Exception as e:
        return False, f"не получилось загрузить ({type(e).__name__})"


def fill_ad(page):
    """Заполняет форму. Возвращает (ok, описание)."""
    if len(AD_TEXT) > 1000:
        return False, "текст длиннее 1000 символов (лимит сайта)"
    ok, info = pick_category(page, AD_CATEGORY)
    if not ok:
        return False, info
    notes = ["рубрика: " + info]
    area = page.locator("textarea").locator("visible=true").first
    if not area.count():
        return False, "не нашёл поле для текста объявления"
    area.fill(AD_TEXT)
    notes.append("текст внесён (%d симв.)" % len(AD_TEXT))
    if AD_PHONE:
        ph = page.locator("input[type=tel], input[name*=tel i], input[name*=phone i], input[name*=phon i]").locator("visible=true").first
        if not ph.count():
            for el in page.locator("input[type=text], input:not([type])").locator("visible=true").all():
                if re.match(r"^\+?[\d\s\-()]{9,}$", (el.input_value() or "").strip()):
                    ph = el
                    break
        if ph.count():
            ph.fill(AD_PHONE)
            notes.append("телефон внесён")
        else:
            notes.append("поле телефона не нашёл (осталось как на сайте)")
    else:
        notes.append("телефон оставлен как на сайте")
    if AD_PRICE:
        pr = page.locator("input[placeholder*=тоимость i], input[name*=price i], input[name*=cost i], input[name*=cena i]").locator("visible=true").first
        if pr.count():
            pr.fill(AD_PRICE)
            notes.append(f"стоимость {AD_PRICE} р.")
        else:
            return False, "не нашёл поле «Стоимость»"
    else:
        notes.append("без стоимости")
    if AD_PHOTOS or AD_PHOTO_PATHS:
        try:
            paths = fetch_photos()
        except Exception as e:
            return False, f"не смог получить фото из Telegram ({type(e).__name__}: {str(e)[:80]})"
        ok2, how = upload_photos(page, paths)
        if not ok2:
            return False, "фото не загрузились: " + how
        notes.append(f"фото: {len(paths)} шт., {how}")
    else:
        notes.append("без фото")
    return True, "; ".join(notes)


def has_captcha(page):
    html = page.content().lower()
    return bool(re.search(r"captcha|капча|recaptcha|hcaptcha", html))


def run_recon_post(page):
    out = ["🔬 Разведка формы «Добавить объявление» (ничего не публиковалось)"]
    ok = open_add_form(page)
    out.append(f"Форма найдена: {ok[0]}; адрес: {mask(page.url)}")
    out.append("Ссылки «добавить»: " + "; ".join(f"{x['text'] or '?'} → {x['href']}" for x in ok[1]))
    out.append(mask(page.evaluate(FORM_JS))[:3000] or "форм на странице нет")
    out.append("Текст страницы: " + re.sub(r"\s+", " ", page.inner_text("body"))[:500])
    page.screenshot(path="recon_post.png", full_page=True)
    notify("\n\n".join(out))
    notify_photo("recon_post.png", "Форма нового объявления глазами браузера")


def run_post(page, dry):
    if len(AD_TEXT) < 30 or not AD_CATEGORY:
        return "⚠️ Не передан текст (от 30 символов) или рубрика. Объявление не отправлено."
    page.goto(USER_PAGE, wait_until="domcontentloaded", timeout=45000)
    settle(page, 800)
    before = set(ad_ids(page.content()))
    ok, _ = open_add_form(page)
    if not ok:
        page.screenshot(path="post_fail.png")
        notify_photo("post_fail.png", "Не нашёл форму нового объявления")
        return "⚠️ Не нашёл форму «Добавить объявление». Объявление не отправлено (запусти разведку формы)."
    if has_captcha(page):
        page.screenshot(path="post_fail.png")
        notify_photo("post_fail.png", "На странице капча")
        return "⚠️ На форме капча: обходить её нельзя. Опубликуй объявление на сайте вручную. Ничего не отправлено."
    ok, msg = fill_ad(page)
    page.screenshot(path="post_filled.png")
    if not ok:
        notify_photo("post_filled.png", "Форма на момент остановки")
        return f"⚠️ Объявление не отправлено: {msg}."
    if dry:
        notify_photo("post_filled.png", "Так выглядит заполненная форма (не отправлено)")
        return f"🧪 Пробный прогон: форма заполнена, но НЕ отправлена. {msg}"
    btn = page.get_by_text("Опубликовать объявление").locator("visible=true")
    if not btn.count():
        btn = page.locator("input[type=submit], button[type=submit], input[type=button], button").locator("visible=true").filter(
            has_text=re.compile(r"опубликовать|разместить", re.I))
    if not btn.count():
        notify_photo("post_filled.png", "Не нашёл кнопку отправки")
        return "⚠️ Не нашёл кнопку «Опубликовать объявление». Ничего не отправлено."
    btn.first.click(timeout=10000)     # нажимаем ОДИН раз
    settle(page, 2500)
    page.screenshot(path="post_done.png")
    page.goto(USER_PAGE, wait_until="domcontentloaded", timeout=45000)
    settle(page, 800)
    new = [i for i in ad_ids(page.content()) if i not in before]
    notify_photo("post_done.png", "Что показал сайт после отправки")
    if new:
        return f"➕ Объявление опубликовано: №{new[0]} ({msg})"
    return ("⚠️ Форма отправлена, но нового объявления в списке пока нет (возможно, оно на модерации). "
            "Проверь на сайте и НЕ отправляй повторно. " + msg)


# ======================= ЗАПУСК =======================
def main():
    if not LOGIN or not PASSWORD:
        notify("⚠️ Не заданы OKRU_LOGIN и OKRU_PASSWORD (раздел Secrets в GitHub).")
        sys.exit(1)
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        ctx = browser.new_context(**p.devices["Pixel 7"], locale="ru-RU", timezone_id="Europe/Moscow")
        ctx.set_default_timeout(20000)
        page = ctx.new_page()
        try:
            if MODE == "recon":
                run_recon(page)
                return
            if not do_login(page):
                page.screenshot(path="login_fail.png")
                notify("⚠️ Сайт не пустил в кабинет: после входа нет ссылки «Выход». Проверь логин и пароль в Secrets.")
                notify_photo("login_fail.png", "Что показал сайт после попытки входа")
                sys.exit(2)
            if MODE == "recon_post":
                run_recon_post(page)
            elif MODE in ("post", "post_dry"):
                notify(run_post(page, dry=(MODE == "post_dry")))
            else:
                notify(run_bump(page))
        except Exception as e:
            notify(f"⚠️ Ошибка при работе с сайтом: {type(e).__name__}: {str(e)[:300]}")
            sys.exit(3)
        finally:
            browser.close()


if __name__ == "__main__":
    main()
