# patch_region.py - добавляет в бота кнопку «📍 Мой район».
# Бот применяет этот файл сам при каждом запуске на GitHub (достаточно прислать его боту в Telegram).
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
MENU = os.path.join(HERE, "okrumenu.py")
PROF = os.path.join(HERE, "myprofile.py")
MARK = "# --- region override ---"
B = "📍 Мой район"

OVERRIDE = '''

# --- region override ---
import regionmenu as _rgm
_orig_handle_region = handle


def handle(text, send):
    global _st
    t = (text or "").strip()
    if t == _rgm.BTN_REGION:
        _st = None
        for name in ("_site_wait", "_site_keep"):
            if name in globals():
                globals()[name] = False
        import sys as _sys
        for mn in ("socialmenu", "extramenu", "proxymenu"):
            m = _sys.modules.get(mn)
            if m is not None and hasattr(m, "_st"):
                m._st = None
    known = [globals().get(n) for n in ("BTN_UP", "BTN_SCAN", "BTN_PROFILE", "BTN_OKRU", "BTN_MENU", "BTN_CITY",
                                         "BTN_FREE", "BTN_SITE")] + ["📣 Соцсети", "📈 Проверка сайта",
                                                                      "🛠 Заказы в чатах Армавира",
                                                                      "🤖 Заказчики на ботов",
                                                                      "⏰ Время подъёма", "🔎 Поиск на Окру",
                                                                      "🌐 Прокси"]
    res = _rgm.handle(text, send, _main_kb(), known)
    if res:
        return res
    return _orig_handle_region(text, send)
'''


def main():
    for name in ("okrumenu.py", "myprofile.py", "regionmenu.py"):
        if not os.path.exists(os.path.join(HERE, name)):
            print(f"нет файла {name}")
            sys.exit(1)
    menu = open(MENU, encoding="utf-8").read()
    prof = open(PROF, encoding="utf-8").read()
    new_menu = menu if MARK in menu else menu.rstrip("\n") + "\n" + OVERRIDE
    new_prof = prof
    if B not in prof:
        lines = prof.split("\n")
        idx = [i for i, ln in enumerate(lines) if ln.startswith("MAIN_KB") and ln.rstrip().endswith("])")]
        if len(idx) != 1:
            print("меню в myprofile.py не такое, как ожидалось")
            sys.exit(1)
        ln = lines[idx[0]].rstrip()
        lines[idx[0]] = ln[:-2] + ', ["%s"]])' % B
        new_prof = "\n".join(lines)
    for src, label in ((new_menu, "okrumenu.py"), (new_prof, "myprofile.py")):
        compile(src, label, "exec")
    if new_menu != menu:
        open(MENU, "w", encoding="utf-8").write(new_menu)
    if new_prof != prof:
        open(PROF, "w", encoding="utf-8").write(new_prof)


if __name__ == "__main__":
    main()
