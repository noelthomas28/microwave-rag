"""
Checks data/codes.json, the list of the microwave's 301 menu codes. No internet, no AI, about a second.

    venv/bin/python tests/check_codes.py
"""

import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "app"))
from manual_text import BUTTON_FOR, CATEGORY_NAMES, CODE_COUNTS  # noqa: E402

RECORDS = json.loads((ROOT / "data" / "codes.json").read_text(encoding="utf-8"))
problems = []


def check(ok, message):
    if not ok:
        problems.append(message)


def get(code, model=None):
    return next(r for r in RECORDS if r["code"] == code and (model is None or model in r.get("models", [])))


def words(record):
    amounts = [v if isinstance(v, str) else " ".join(v) for g in record["ingredients"] for _, v in g["rows"]]
    names = [n for g in record["ingredients"] for n, _ in g["rows"]]
    return " ".join([record["name"], record["utensils"], *record["steps"], *record["notes"], *names, *amounts])


# 1. Every code is there, once, except the three that differ between models.
expected = [f"{letters}{i}" for letters, count in CODE_COUNTS.items() for i in range(1, count + 1)]
found = [r["code"] for r in RECORDS]
check(len(expected) == 301, f"the printed total should be 301, not {len(expected)}")
check(set(found) == set(expected), f"missing {set(expected) - set(found)}, unexpected {set(found) - set(expected)}")
check(sorted(c for c in set(found) if found.count(c) == 2) == ["CH2", "CH22", "CH23"], "only CH2, CH22 and CH23 have two versions")
check(max(found.count(c) for c in found) == 2, "a code appears three times")

# 2. Every record is complete and readable.
for r in RECORDS:
    letters = re.match(r"[A-Za-z]+", r["code"])[0]
    check(r["button"] == BUTTON_FOR[letters] and r["category"] == CATEGORY_NAMES[letters], f"{r['code']}: wrong button")
    for field in ("name", "plain", "utensils", "steps", "page"):
        check(r[field], f"{r['code']}: no {field}")
    check(r["weight"] or r["code"] == "UC5", f"{r['code']}: no weight")
    check(r["diet"] in ("veg", "egg", "non-veg"), f"{r['code']}: veg or non-veg?")
    check(any(re.search(r"(?i)press start", s) for s in r["steps"]), f"{r['code']}: no step says START")
    check(not re.search(r"moongram|(?<!\d )\bg dal\b|\bts p\b|\d \.\d|[\uf000-\uf8ff]|\bCH[a-z]\b", words(r)), f"{r['code']}: garbled text")
    check(len(r["columns"]) <= 1 or all(isinstance(v, str) or len(v) == len(r["columns"]) for g in r["ingredients"] for _, v in g["rows"]),
          f"{r['code']}: amounts don't line up with the weights")
    check(all(str(v).strip() for g in r["ingredients"] for _, v in g["rows"]), f"{r['code']}: an ingredient has no amount")
    # "heats first" must agree with the manual's own words, in both directions
    says_preheat = any(re.search(r"(?i)pre-? ?heat", s) for s in r["steps"])
    check(bool(r["heats_first"]) or not says_preheat, f"{r['code']}: the manual says it preheats")

# 3. The top dishes, checked by eye against the printed pages (and LG's sister book where noted).
ch1 = get("CH1")
check(ch1["heats_first"] == "tawa" and ch1["weight"] == "0.3 kg" and "Low rack" in ch1["utensils"], "CH1 paneer")
check([bool(re.search(p, s)) for p, s in zip(("(?i)press start", "(?i)beeps, keep paneer", "(?i)turn over"), ch1["steps"][-3:])] == [True] * 3, "CH1 step order")
check("rotisserie" in get("CH2", "MJ2887BFUM")["utensils"].lower() and "rotisserie" not in get("CH2", "MJ2887BHTM")["utensils"].lower(), "CH2 versions")
check(get("CH10")["weight"] == "0.2 to 0.4 kg" and get("CH10")["heats_first"] == "", "CH10 chicken")
check("High rack" in get("CH15")["utensils"], "CH15 utensils")
for code, page in {"bA1": 266, "bA4": 268, "bA5": 268, "bA14": 276}.items():
    cake = get(code)
    check(cake["heats_first"] == "empty" and cake["page"] == page and "tin" in cake["utensils"].lower() and "Low rack" in cake["utensils"], f"{code} cake")
check(get("bA1")["diet"] == "veg" and get("bA3")["diet"] == "veg" and get("bA14")["diet"] == "egg", "eggless cakes")

# 4. LG's printing mistakes stay corrected, and each correction says why.
for code, wrong, right in (("CH9", "2 cups", "2 tbsps"), ("CF7", "0.25 cup", "0.25 tsp"), ("So8", "2 cups", "As per taste"), ("SC8", "0.25 cup", "0.25 tsp"), ("CU2", "500 ml", "A few drops")):
    r = get(code)
    check(right in words(r) and r.get("corrected"), f"{code}: correction missing")
row = {n: v for g in get("CF7")["ingredients"] for n, v in g["rows"] if n in ("Nutmeg powder", "Salt")}
check(row["Nutmeg powder"] == "0.25 tsp", "CF7 nutmeg")

# 5. The cards on screen: one clear button step, no leftovers of LG's shorthand.
import codes  # noqa: E402

for r in RECORDS:
    text, keys = codes.card(r), codes.key_presses(r)
    check(sum(keys[1:] in s for s in codes.steps(r)) == (2 if r["code"] == "UC5" else 1), f"{r['code']}: the buttons should be explained once")
    body = " ".join(codes.steps(r)) + " " + codes.ingredients(r) + " " + codes.utensils(r)
    leftovers = re.findall(r"press start|beeps, [A-Z][a-z]|[Mm]icrowave safe|\bMWS\b|[Mm]ulticook|\.\.|,\.|\s[.,;]|\( |\bNone\b", body)
    check(not leftovers, f"{r['code']}: {leftovers[:3]}")
    check(all(s[-1] in ".!?" and s[0].isupper() | s[0].isdigit() for s in codes.steps(r)), f"{r['code']}: a step is not a full sentence")
    check(text.count("**") % 2 == 0, f"{r['code']}: broken bold text")
    check("⏲️" in text and not re.search(r"(?<![\d.])\d+ mm\b", text), f"{r['code']}: no word about the time, or millimetres")
    longer, inside = codes.longer_note(r), codes.utensils(r)       # START alone is only for food without metal; hot air only for tins
    check(("Conv." in longer) == (r["code"].startswith("bA") or bool(re.search(r"\btin\b", inside))), f"{r['code']}: wrong advice for food that needs longer")
    check(r["code"] in ("IC22", "dF8", "Co22") or "adds 30 seconds" not in longer or not re.search(r"rack|tawa|\btin\b|\brod\b", inside), f"{r['code']}: START advised with metal inside")
    if r["heats_first"] == "tawa":                                 # the tawa must be in before START
        first = next(i for i, s in enumerate(codes.steps(r)) if keys[1:] in s)
        check(re.search(r"(?i)(tawa|tava).*STOP/CLEAR", " ".join(codes.steps(r)[:first + 1])), f"{r['code']}: when does the tawa go in?")
for asked, expected_codes in {"what is ch 2 and BA-14?": ["CH2", "bA14"], "so 2 eggs": [], "ch26": [], "how long is hh30": ["HH30"], "CF07": ["CF7"]}.items():
    check(codes.find_codes(asked) == expected_codes, f"find_codes({asked!r}) = {codes.find_codes(asked)}")
for asked, group in {"What are CH1 to CH25?": "CH", "charcoal options": "CH", "what are the bA codes": "bA", "CH1 and CH2 difference": None, "so 2 eggs": None}.items():
    check(codes.find_group(asked) == group, f"find_group({asked!r}) = {codes.find_group(asked)}")

print(f"{len(set(found))} codes, {len(RECORDS)} records")
print("\n".join(problems) if problems else "All checks passed.")
sys.exit(bool(problems))
