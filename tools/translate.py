"""
Puts everything that is written in advance into Malayalam:

    data/answers.md                    ->  data/answers_ml.md   the ready answers
    the lists of codes (app/codes.py)  ->  data/codes_ml.json

Only what is new, or has changed in English, is translated. In an answer that has changed, the
earlier Malayalam wording is kept for everything else. So corrections made by hand stay; read the
changed answers again all the same. Every translation keeps the codes, button names and numbers (rag_engine._lost).

    venv/bin/python tools/translate.py      (needs OPENAI_API_KEY; about 40 US cents for everything)

The words on the screen are in app/screen_text.py, and are kept up to date by hand.
"""

import json
import re
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "app"))
import codes  # noqa: E402
import facts  # noqa: E402
import rag_engine as engine  # noqa: E402

ANSWERS_ML = ROOT / "data" / "answers_ml.md"
INTRO = """# Ready answers in Malayalam

The Malayalam version of data/answers.md. Correct the text freely, but keep the headings' form, the lines starting with "- "
under them, the codes and the button names. "of" marks the English text it was made from: when that changes,
tools/translate.py translates the answer again.
"""
LINES = engine.TRANSLATOR.replace("Return only the translation.", "You get a list of separate lines, names of dishes and short sentences from a menu. "
                                  "Return the translation of each line, in the same order. Keep anything in curly brackets, such as {code}.")

UPDATE = engine.TRANSLATOR.replace("Return only the translation.", "You also get the earlier Malayalam version, which was corrected by hand. Where the English says the same, "
                                   "repeat the earlier Malayalam exactly, word for word. Translate only what is new or different.\nReturn only the translation.")


def translate_again(answer, earlier):
    """A ready answer that has changed: (title, text), or None if something got lost."""
    now, before = (f"{a['title']}\n\n{a['text']}" for a in (answer, earlier))
    malayalam = engine.ask(engine.TRANSLATION_MODEL, UPDATE, f"ENGLISH NOW:\n{now}\n\nEARLIER MALAYALAM:\n{before}", {"malayalam": str}, 120)["malayalam"].strip()
    lost = engine._lost(now, malayalam)
    if lost or "\n\n" not in malayalam:
        print(f"{answer['id']}: translated from the beginning, because the update lost {lost}")
        return None
    return malayalam.removeprefix("## ").split("\n\n", 1)


def translate_lines(lines):
    """Short lines, many at a time. A line that loses a code or a number is translated again on its own."""
    done = {}

    def batch(part):
        answer = engine.ask(engine.TRANSLATION_MODEL, LINES, json.dumps(part, ensure_ascii=False), {"lines": [str]}, 120)["lines"]
        return zip(part, answer) if len(answer) == len(part) else [(line, "") for line in part]

    with ThreadPoolExecutor(8) as pool:
        for pairs in pool.map(batch, [lines[i:i + 25] for i in range(0, len(lines), 25)]):
            done.update(pairs)
        wrong = [line for line in lines if not done[line].strip() or engine._lost(line, done[line]) or re.findall(r"\{\w+\}", line) != re.findall(r"\{\w+\}", done[line])]
        done.update(zip(wrong, pool.map(engine.translate, wrong)))
    return done


def main():
    # 1. The lists of codes
    wanted = list(dict.fromkeys([*codes.GROUPS.values(), *(r["plain"] for r in codes.RECORDS), *codes.FIXED_WORDS, facts.USE_CODE, facts.IT_BEEPED]))
    known = {line: codes.MALAYALAM[line] for line in wanted if line in codes.MALAYALAM}
    new = translate_lines([line for line in wanted if line not in known])
    (ROOT / "data" / "codes_ml.json").write_text(json.dumps({line: known.get(line) or new[line] for line in wanted}, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(f"codes: {len(new)} lines translated, {len(known)} kept")

    # 2. The ready answers
    old = {m[1]: (m[2], m[0]) for m in re.finditer(r"(?ms)^## .*?\n- id: (\S+)\n- of: (\S+)\n.*?(?=^## |\Z)", ANSWERS_ML.read_text(encoding="utf-8"))} if ANSWERS_ML.exists() else {}
    mark = {i: facts.fingerprint(a) for i, a in facts.ANSWERS["en"].items()}
    todo = [i for i in mark if old.get(i, ("",))[0] != mark[i]]
    with ThreadPoolExecutor(10) as pool:
        again = {i: pool.submit(translate_again, facts.ANSWERS["en"][i], facts.ANSWERS["ml"][i]) for i in todo if i in facts.ANSWERS["ml"]}
        again = {i: job.result() for i, job in again.items() if job.result()}
    first = [i for i in todo if i not in again]
    titles = translate_lines([facts.ANSWERS["en"][i]["title"] for i in first]) if first else {}
    pieces = {i: engine._pieces(facts.ANSWERS["en"][i]["text"]) for i in first}
    with ThreadPoolExecutor(10) as pool:
        list(pool.map(engine.translate, [piece for i in first for piece in pieces[i]]))      # kept in memory for the next lines
    blocks = []
    for i, answer in facts.ANSWERS["en"].items():
        if i in todo:
            title, text = again.get(i) or (titles[answer["title"]], "\n\n".join(engine.translate(piece) for piece in pieces[i]))
            blocks.append(f"## {title}\n- id: {i}\n- of: {mark[i]}\n\n{text}\n\n")
        else:
            blocks.append(old[i][1])
    ANSWERS_ML.write_text(INTRO + "\n" + "".join(blocks).rstrip() + "\n", encoding="utf-8")
    print(f"answers: {len(first)} translated, {len(again)} brought up to date, {len(blocks) - len(todo)} kept")


if __name__ == "__main__":
    main()
