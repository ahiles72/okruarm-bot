# patch_agent.py - добавляет в главное меню бота кнопку «🧠 Агент» (бот применяет файл сам при запуске на GitHub).
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
PROF = os.path.join(HERE, "myprofile.py")
B = "🧠 Агент"


def main():
    if not os.path.exists(PROF):
        print("нет myprofile.py")
        sys.exit(1)
    prof = open(PROF, encoding="utf-8").read()
    if B in prof:
        return
    lines = prof.split("\n")
    idx = [i for i, ln in enumerate(lines) if ln.startswith("MAIN_KB") and ln.rstrip().endswith("])")]
    if len(idx) != 1:
        print("меню в myprofile.py не такое, как ожидалось")
        sys.exit(1)
    ln = lines[idx[0]].rstrip()
    lines[idx[0]] = ln[:-2] + ', ["%s"]])' % B
    new = "\n".join(lines)
    compile(new, "myprofile.py", "exec")
    open(PROF, "w", encoding="utf-8").write(new)


if __name__ == "__main__":
    main()
