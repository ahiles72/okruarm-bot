# install_proxy.py - добавляет в бота кнопку «🌐 Прокси».
# Запуск один раз:  cd ~ && python install_proxy.py   (потом: python push_bot.py, чтобы обновить бота на GitHub)
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
MENU = os.path.join(HERE, "okrumenu.py")
PROF = os.path.join(HERE, "myprofile.py")
MARK = "# --- proxy override ---"
B = "🌐 Прокси"

OVERRIDE = '''

# --- proxy override ---
import proxymenu as _pxm
_orig_handle_proxy = handle
_pxm.install()


def handle(text, send):
    global _st
    t = (text or "").strip()
    if t == _pxm.BTN_PROXY:
        _st = None
        for name in ("_site_wait", "_site_keep"):
            if name in globals():
                globals()[name] = False
        import sys as _sys
        for mn in ("socialmenu", "extramenu"):
            m = _sys.modules.get(mn)
            if m is not None and hasattr(m, "_st"):
                m._st = None
    known = [globals().get(n) for n in ("BTN_UP", "BTN_SCAN", "BTN_PROFILE", "BTN_OKRU", "BTN_MENU", "BTN_CITY",
                                         "BTN_FREE", "BTN_SITE")] + ["📣 Соцсети", "📈 Проверка сайта",
                                                                      "🛠 Заказы в чатах Армавира",
                                                                      "🤖 Заказчики на ботов",
                                                                      "⏰ Время подъёма", "🔎 Поиск на Окру"]
    res = _pxm.handle(text, send, _main_kb(), known)
    if res:
        return res
    return _orig_handle_proxy(text, send)
'''


def main():
    for name in ("okrumenu.py", "myprofile.py", "proxymenu.py"):
        if not os.path.exists(os.path.join(HERE, name)):
            print(f"❌ Не нашёл {name} в этой папке. Скопируй его сюда и запусти снова.")
            sys.exit(1)
    menu = open(MENU, encoding="utf-8").read()
    prof = open(PROF, encoding="utf-8").read()
    new_menu = menu if MARK in menu else menu.rstrip("\n") + "\n" + OVERRIDE
    new_prof = prof
    if B not in prof:
        lines = prof.split("\n")
        idx = [i for i, ln in enumerate(lines) if ln.startswith("MAIN_KB") and ln.rstrip().endswith("])")]
        if len(idx) != 1:
            print("❌ Меню в myprofile.py не такое, как ожидалось. Ничего не изменено. Пришли мне этот файл.")
            sys.exit(1)
        ln = lines[idx[0]].rstrip()
        lines[idx[0]] = ln[:-2] + ', ["%s"]])' % B
        new_prof = "\n".join(lines)
    for src, label in ((new_menu, "okrumenu.py"), (new_prof, "myprofile.py")):
        try:
            compile(src, label, "exec")
        except SyntaxError as e:
            print(f"❌ {label}: после правки ошибка ({e}). Ничего не изменено.")
            sys.exit(1)
    if new_menu != menu or new_prof != prof:
        open(MENU + ".bak_proxy", "w", encoding="utf-8").write(menu)
        open(PROF + ".bak_proxy", "w", encoding="utf-8").write(prof)
        open(MENU, "w", encoding="utf-8").write(new_menu)
        open(PROF, "w", encoding="utf-8").write(new_prof)
        print("✅ Кнопка «%s» добавлена." % B)
    else:
        print("ℹ️ Кнопка уже установлена.")
    print("Теперь выполни: python push_bot.py (бот на GitHub обновится сам).")


if __name__ == "__main__":
    main()
