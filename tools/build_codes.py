"""
Builds data/codes.json: one complete record for each of the 301 menu codes.

    venv/bin/python tools/build_codes.py

Steps and ingredients are taken word for word from LG's manual (data/*.pdf, on this
computer only). What the manual can't give comes from tools/code_notes.json, which is
written and checked by hand: plain English meanings, which programs heat up before the food
goes in, and corrections of LG's printing mistakes, each with the page that proves it.
"""

import collections
import json
import multiprocessing as mp
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "app"))
from manual_text import BUTTON_FOR, CATEGORY_NAMES, CODE_COUNTS, page_runs  # noqa: E402

MANUAL = ROOT / "data" / "LG Microwave Owner's Manual.pdf"
NOTES = ROOT / "tools" / "code_notes.json"
OUTPUT = ROOT / "data" / "codes.json"
FIRST_PAGE, LAST_PAGE = 26, 282
SECTION_TITLES = {*CATEGORY_NAMES.values(), "Pasteurized Milk", "Dairy Delight", "Spices", "Two Recipes for Beginners"}

UNITS = (r"kgs?|gms?|g|ml|litres?|liters?|l|tbsps*|tsps*|cups?|nos?|pcs?|pinch(?:es)?|cloves?|flakes?|"
         r"sprigs?|springs?|drops?|inch(?:es)?|cm|mm|pieces?|slices?|bunch|packets?|pods?|leaves|sticks?|"
         r"medium|large|small|big|glass(?:es)?|scoops?|sachets?|strands?|stalks?|cubes?|stick|big pizza base")
NUMBER = r"\d+(?:\.\d+)?(?:\s*(?:-|–|~|to|/)\s*\d+(?:\.\d+)?)?"
AMOUNT = rf"{NUMBER}\s*(?:(?:small|medium|large|big|heaped|inch|cm|mm|\")\s+(?=[a-z]))?(?:\"|(?:{UNITS})(?![a-z])\.?)?(?:\s*(?:sized?|each))?(?:\s*\([^()]*\))?"
NUMBERS_AT_END = re.compile(rf"\s*({AMOUNT}(?:\s*(?:\+|and|&|/|mixed with)\s*(?:{AMOUNT}(?:\s*water)?|to taste))*)$", re.I)
WORDS_AT_END = re.compile(
    r"\s(?=(?:as (?:per|desired|required|needed)|a (?:pinch|few|little|handful|bunch)|few|pinch|handful|half|optional|"
    r"according to|if required|to (?:taste|cover|coat|garnish|knead|sprinkle|grease|serve|mix|make)|"
    r"for (?:applying|garnish|garnishing|coating|greasing|basting|dusting|sprinkling|brushing|marination|tempering|kneading))\b)", re.I)
PART_NAMES = re.compile(
    r"^For (?:the )?(?:Short Crust Pastry|(?:\w+ )?(?:Marinade|Marination|Dough|Stuffing|Batter|Filling|Gravy|Sauce|Garnish(?:ing)?|Temper(?:ing)?|"
    r"Topping|Masala|Paste|Crust|Seasoning|Syrup|Base|Coating|Dressing|Tadka|Icing|Chutney|Spread|Layer|"
    r"Lamington Solution|Koftas?|Basting|Grinding|Potli.*|Baghar|Frosting|Glaze|Cream|Pizza Base|Manchurian Sauce))\b", re.I)


def read_pages(numbers):
    from pypdf import PdfReader
    pages = PdfReader(MANUAL).pages
    return [(n, page_runs(pages[n - 1])) for n in numbers]


def split_page(number, runs):
    """Separates the headings and steps from the ingredient tables, which the PDF stores last."""
    body = [r for r in runs if r[3].strip() not in (str(number), "OPERATION", "ENGLISH")]
    for i, (x, code, bold, text) in enumerate(body):
        if x == 28 or (bold and text.strip() == "List"):
            return body[:i], body[i:]
    return body, []


def parse_recipes(pages):
    """Headings, weights, utensils, steps and notes, in printed order."""
    recipes, current, field, heading, left_out = [], None, None, "", []
    for number, main, _ in pages:
        for x, is_code, bold, text in main:
            text = text.strip()
            if is_code and re.fullmatch(r"[A-Za-z]{2}\d+", text):
                current = {"code": text, "name": "", "page": number, "weight": "", "utensils": "",
                           "steps": [], "notes": [], "has_table": False}
                recipes.append(current)
                field, heading = "name", ""
                continue
            if current is None:
                left_out.append((number, text))
                continue
            if text in ("", "•") or re.fullmatch(r"Weight-\d", text):
                continue
            if bold:
                if text in ("Weight Limit", "Weight", "Limit"):
                    field = "weight"
                elif text == "Utensil":
                    field = "utensils"
                elif text == "Ingredients":
                    field, current["has_table"] = "ingredients", True
                elif text == "Instructions":
                    field = "steps"
                elif text in SECTION_TITLES and field != "name":
                    current, field = None, None
                    left_out.append((number, text))
                elif re.fullmatch(r"NOTE|Note|Tips", text):
                    field = "notes"
                elif field == "name":
                    current["name"] = f"{current['name']} {text.lstrip(': ')}".strip()
                elif field == "notes":
                    current["notes"].append(text)
                else:
                    heading = f"{heading} {text}".strip()
                continue
            numbered = re.match(r"\d+\)\s*", text)
            if numbered and field in ("utensils", "ingredients"):
                field = "steps"               # LG printed the wrong heading above the steps (dF2, dF9)
            if field in ("weight", "utensils", "name"):
                current[field] = f"{current[field]} {text.lstrip(': ')}".strip()
            elif field in ("steps", "notes"):
                target = current[field]
                if numbered or not target or (field == "notes" and (x == 23 or text[0] in "•*")):
                    target.append(f"{heading} {text[numbered.end():] if numbered else text}".strip(" •"))
                    heading = ""
                else:
                    target[-1] = f"{target[-1]} {text}"
            else:
                left_out.append((number, text))
    return recipes, left_out


def mend_units(text):
    """'0 .5 cup' -> '0.5 cup', '1 ts p' -> '1 tsp', '2 tbspss' -> '2 tbsps'"""
    text = re.sub(r"(\d)\s+\.(\d)", r"\1.\2", text)
    return re.sub(r"\b(tb|t)\s?s\s?p(?:\s?(s)s*)?\b", lambda m: f"{m[1]}sp{m[2] or ''}", text)


def cut_row(text, columns):
    """'Peas 0.25 cup 0.5 cup' -> ('Peas', ['0.25 cup', '0.5 cup']). None if there is no amount yet."""
    def outside_brackets(i):
        return text[:i].count("(") <= text[:i].count(")")

    amounts, rest = [], text
    for _ in range(columns):
        m = re.search(rf"\s*({AMOUNT})$", rest, re.I)
        if not m or not outside_brackets(m.start()):
            break
        amounts.insert(0, m[1].strip())
        rest = rest[:m.start()]
    if columns > 1 and len(amounts) == columns:
        return rest.strip(), amounts
    m = NUMBERS_AT_END.search(text)
    if m and outside_brackets(m.start()):
        return text[:m.start()].strip(), m[1].strip()
    for m in WORDS_AT_END.finditer(" " + text):
        if outside_brackets(max(0, m.start() - 1)):
            return text[:max(0, m.start() - 1)].strip(), text[m.start():].strip()
    return None


def parse_tables(pages, dish_names):
    """Ingredient groups in printed order: [{label, page, limit, rows}]"""
    groups, group, item_x, columns, name, label_open = [], None, None, 1, "", False

    def add(row_name, amount):
        nonlocal name, columns
        name = ""
        if re.search(r"weight limit", f"{row_name} {amount}", re.I):
            limit = re.sub(r"(?i)weight limit\s*", "", f"{row_name} {amount if isinstance(amount, str) else ' '.join(amount)}").strip()
            group["limit"], columns = limit, max(1, len(re.findall(rf"{NUMBER}\s*(?:{UNITS})(?![a-z])", re.sub(r"\(.*?\)", "", limit), re.I)))
        else:
            group["rows"].append([row_name, amount])

    for number, _, table in pages:
        for x, _, bold, text in table:
            text = mend_units(re.sub(r"\s+", " ", text).strip())
            if not text or (bold and re.fullmatch(r"List|Weight|Weight-\d|Limit", text)):
                label_open = label_open and not text
                continue
            if text == "etc.":                                 # 'For Tempering : Rai, Jeera, Hing' / 'etc.'
                name = f"{name} {text}"
                continue
            if x == 28:
                if label_open and not group["rows"] and not group["limit"] and not name:
                    group["label"] += f" {text}"             # a label printed over two or three lines
                    text = ""
                else:
                    if name:
                        add(name, "")
                    group = {"label": text, "page": number, "limit": "", "rows": []}
                    groups.append(group)
                    text = ""
                label_open, item_x = True, None
                # The first ingredient is sometimes stored on the same line as the label.
                label = group["label"]
                label = group["label"] = re.sub(r" For (?=\d)", " Weight Limit ", label)   # HP25
                cut = re.search(r"\s(?=Weight [Ll]imit)", label)
                known = next((d for d in dish_names if re.match(rf"For {re.escape(d)}\s+\S", label, re.I)), None)
                part = None if label[4:].lower() in {d.lower() for d in dish_names} else PART_NAMES.match(label)
                if cut:
                    group["label"], text = label[:cut.start()], label[cut.start():].strip()
                elif part and part.end() < len(label):
                    group["label"], text = part.group(0), label[part.end():].strip(" :")
                elif known and cut_row(label, 1):
                    group["label"], text = label[:4 + len(known)], label[4 + len(known):].strip()
                if not text:
                    continue
                label_open = False
            elif group is None:
                continue
            else:
                label_open = False
                if item_x is None or x < item_x - 8:
                    item_x = x
                if x > item_x + 30:                            # the separate amounts column
                    if name:
                        row = cut_row(f"{name} {text}", columns)
                        add(*(row if row and row[0] == name else (name, text)))
                    elif group["rows"]:
                        last = group["rows"][-1]
                        last[1] = f"{last[1]} {text}" if isinstance(last[1], str) else last[1] + [text]
                    continue
            if re.match(r"(?i)weight limit .", text):          # including 'Weight Limit Dough'
                add(text, "")
                continue
            name = f"{name} {text}".strip()
            row = cut_row(name, columns)
            if row and (row[0] or not group["rows"]):
                add(*row)
        if name and group is not None:
            add(name, "")
    return groups


def word_list(texts):
    return collections.Counter(w for t in texts for w in re.findall(r"[A-Za-z]+", t.lower()))


DICTIONARY = Path("/usr/share/dict/words")     # part of macOS
COMPOUNDS = set("""breadcrumbs chickpea chickpeas cornflour lukewarm soyabean soyabeans cashewnut cashewnuts bayleaf
    bayleaves worktop burger burgers fridge papad idlis samosas kababs pasta daliya""".split())
TYPOS = {
    "andand": "and", "andamp;": "and", "comllour": "cornflour", "cournflour": "cornflour", "caulifower": "cauliflower",
    "floar": "flour", "mixure": "mixture", "muhrooms": "mushrooms", "peices": "pieces", "penuts": "peanuts",
    "suger": "sugar", "andamp": "and", "youghurt": "yoghurt", "curmin": "cumin", "cardamon": "cardamom", "deviened": "deveined",
    "dessicated": "desiccated", "casserol": "casserole", "roties": "rotis", "atleast": "at least", "tbps": "tbsp", "garted": "grated", "tum": "turn",
    "parseley": "parsley", "pealed": "peeled", "blanced": "blanched", "blanded": "blanched", "mozarella": "mozzarella",
    "bow": "bowl", "mwo": "microwave oven", "coms": "corns",
}


PHRASES = {   # what the repairs below can't work out by themselves
    "aj inomoto": "ajinomoto", "AIlow": "Allow", "ando serve": "and serve", "crumbtexture": "crumb texture", "foll owed": "followed",
    "ingredie ntgs": "ingredients", "rlaich i": "elaichi", "Koramatta ish": "Koramatta fish", "kh oa": "khoa", "usinga": "using a",
    "plac es": "places", "pomphr et": "pomphret", "powde r": "powder", "powd ered": "powdered", "safevflat": "safe flat",
    "sliv ered": "slivered", "tikk ies": "tikkies", "mix wel.": "mix well.", "youwant": "you want", "chan a dal": "chana dal",
    "Cond ensed": "Condensed", "icr owave": "icrowave", "an other": "another", "be aten": "beaten", "beet root": "beetroot",
    "care fully": "carefully", "chic ken": "chicken", "chop ped": "chopped", "copped": "chopped", "do ugh": "dough", "on ions": "onions",
    "so aked": "soaked", "stra in": "strain", "toma to": "tomato", "turm eric": "turmeric", "air tight": "airtight",
    "Egg plant": "Eggplant", "ulti cook": "ulticook", "powde": "powder", "powderr": "powder", "ingredientgs": "ingredients",
    "Mix al the": "Mix all the", "ellow g (": "ellow gram (", "green g (": "green gram (", "engal g flour": "engal gram flour", "lack g dal": "lack gram dal", "engal g dal": "engal gram dal",
    "split g dal": "split gram dal",
    "Marinade the ": "Marinate the ", "arinade for ": "arinate for ", "1 skew in": "one skewer in", "remove the excess part": "Remove the excess part",
    "(Milkmaid))": "(Milkmaid)", "safe safe": "safe", "tej patta onion": "tej patta, onion", "2 hours, In ": "2 hours. In ", "veg. pieces": "vegetable pieces",
    "mix wen.": "mix well.", "arrot, radish, Shalgam": "arrot, radish, turnip",
    "boar dand": "board and", "mari nated": "marinated", "ingredientgs and mix wen": "ingredients and mix well", "Mitha soda": "Meetha soda",
}


def make_checker(words):
    """Is this a real word? Asks the computer's dictionary, then the manual itself (for Indian food words)."""
    known = {w.strip().lower() for w in DICTIONARY.open()} if DICTIONARY.exists() else set()

    def real(word):
        w = word.lower()
        stems = [w, w.removesuffix("s"), w.removesuffix("es"), w.removesuffix("ed"), w.removesuffix("d"), w.removesuffix("ing"),
                 w.removesuffix("ing") + "e", w.removesuffix("ies") + "y", w.removesuffix("ly"), w[:-3] if w.endswith("ed") else w]
        return (w in COMPOUNDS or w in TYPOS or (len(w) > 2 and any(len(x) > 2 and x in known for x in stems))
                or w in SHORT_WORDS or (len(w) > 3 and words[w] >= 4 and w not in FRAGMENTS))
    real.dictionary = known
    return real


SHORT_WORDS = set("a an in on of or to is it if as at be by do go no so up we he kg ml cm mm tsp tbsp pc pcs nos".split())
FRAGMENTS = {"glas", "grea", "garl", "powde", "choppe"}


def tidy(text, words, real, log):
    """Repairs the PDF's stray and missing spaces ('butte r', 'thedough') and LG's spelling slips."""
    text = re.sub(r"\s+", " ", text).strip()

    pieces = re.split(r"(?<=[A-Za-z]) (?=[a-z])", text)            # places where a stray space could be
    i = 0
    while i < len(pieces):
        end, start = re.search(r"[A-Za-z]*$", pieces[i])[0], re.match(r"[A-Za-z]*", pieces[i])[0]
        options = []
        if i + 1 < len(pieces) and not real(end):                   # 'ta' + 'wa'
            options.append((i, end + re.match(r"[a-z]*", pieces[i + 1])[0]))
        if i > 0 and not real(start):                               # 'an' + 'd'
            options.append((i - 1, re.search(r"[A-Za-z]*$", pieces[i - 1])[0] + start))
        options = [(words[whole.lower()], at, whole) for at, whole in options
                   if len(whole) > 2 and (words[whole.lower()] >= 3 or whole.lower() in real.dictionary)]
        if options:
            _, at, whole = max(options)
            log[f"{pieces[at]} | {pieces[at + 1]} -> {whole}"[-60:]] += 1
            pieces[at:at + 2] = [pieces[at] + pieces[at + 1]]
            i = max(at - 1, 0)
        else:
            i += 1
    text = " ".join(pieces)

    def split(m):
        w = m.group(0)
        if real(w):
            return w
        best, i = max((min(words[w[:i].lower()], words[w[i:].lower()]), i) for i in range(2, len(w) - 1)
                      if real(w[:i]) and real(w[i:])) if any(real(w[:i]) and real(w[i:]) for i in range(2, len(w) - 1)) else (0, 0)
        if best >= 2:
            log[f"{w} -> {w[:i]} {w[i:]}"] += 1
            return f"{w[:i]} {w[i:]}"
        return w

    text = re.sub(r"[A-Za-z]{5,}", split, text)
    text = re.sub(r"[A-Za-z]+;?", lambda m: TYPOS.get(m.group(0).lower(), m.group(0)) if m.group(0).lower() in TYPOS else m.group(0), text)
    for wrong, right in PHRASES.items():
        text = text.replace(wrong, right)
    text = re.sub(r"\s+([,.;:)])", r"\1", text)
    text = re.sub(r"\.{2,}", ".", text)
    text = re.sub(r"([a-z)])([.,])(?=[A-Za-z(])", r"\1\2 ", text)      # 'milk.Take' -> 'milk. Take'
    text = re.sub(r"(?<=[a-z])\((?=[a-zA-Z0-9])", " (", text)          # 'Brinjal(Peeled' -> 'Brinjal (Peeled'
    text = re.sub(r"(\S+)\. ([a-z]+)", full_stop, text)
    return re.sub(r"\(\s+", "(", text)


SENTENCE_STARTS = set("select again use gradually keep seal remove mix in put press".split())
SHORTENED = re.compile(r"(?i)^\(?(approx|approximately|nos?|etc|eg|mins?|hrs?|qty|tbsps?|tsps?)$")


def full_stop(m):
    """LG often prints '.' for ',': 'add oil. rai' -> 'add oil, rai', 'on low rack. keep' -> 'on low rack. Keep'"""
    before, word = m.groups()
    if SHORTENED.match(before):
        return m[0]
    if word in SENTENCE_STARTS and before != "beeps":
        return f"{before}. {word.capitalize()}"
    return f"{before}, {word}"


def similar(label, name):
    a = set(re.findall(r"[a-z]{3,}", label.lower())) - {"for", "the", "model"}
    b = set(re.findall(r"[a-z]{3,}", re.sub(r"\(For .*?model\)", "", name).lower()))
    return len(a & b) / max(1, min(len(a), len(b)))


def attach_tables(recipes, groups):
    """Tables are printed in the same order as the recipes; the dish names confirm each match."""
    wanting = [r for r in recipes if r["has_table"]]
    position, current, doubts = -1, None, []
    for group in groups:
        following = wanting[position + 1:position + 2]
        starts_dish = group["limit"] or (not PART_NAMES.match(group["label"])
                                         and any(similar(group["label"], r["name"]) >= 0.6 for r in following))
        if starts_dish and following:
            position, current = position + 1, following[0]
            if abs(current["page"] - group["page"]) > 1 or similar(group["label"], current["name"]) < 0.3:
                doubts.append(f"{current['code']} {current['name']!r} (p{current['page']}) <- table {group['label']!r} (p{group['page']})")
            current["ingredients"], current["limit"] = [], group["limit"]
            if not PART_NAMES.match(group["label"]) or group["label"][4:].lower() == current["name"].lower():
                group["label"] = ""                  # the dish itself; LG sometimes prints another dish's name here
        if current is not None:
            current["ingredients"].append({"for": group["label"], "rows": group["rows"]})
    return doubts, [r["code"] for r in wanting[position + 1:]]


def build():
    numbers = list(range(FIRST_PAGE, LAST_PAGE + 1))
    with mp.get_context("fork").Pool(6) as pool:
        raw = sorted(sum(pool.map(read_pages, [numbers[i::6] for i in range(6)]), []))
    pages = [(n, *split_page(n, runs)) for n, runs in raw]
    recipes, left_out = parse_recipes(pages)
    names = sorted({re.sub(r"\s*\(For .*", "", r["name"]) for r in recipes}, key=len, reverse=True)
    groups = parse_tables(pages, names)
    doubts, left_over = attach_tables(recipes, groups)

    words = word_list(t for _, runs in raw for *_, t in runs)
    real, log = make_checker(words), collections.Counter()

    def clean(value):
        return [clean(v) for v in value] if isinstance(value, list) else tidy(value, words, real, log)

    records = []
    for r in recipes:
        letters = re.match(r"[A-Za-z]+", r["code"])[0]
        record = {
            "code": r["code"], "category": CATEGORY_NAMES[letters], "button": BUTTON_FOR[letters],
            "name": clean(r["name"]), "page": r["page"],
            "weight": plain_weight(clean(r["weight"])),
            "columns": clean(re.findall(rf"{NUMBER}\s*(?:{UNITS})(?![a-z])", re.sub(r"\(.*?\)", "", r.get("limit", "")), re.I)),
            "utensils": clean(r["utensils"]),
            "ingredients": [{"for": clean(re.sub(r"(?i)^for (?:the )?", "", g["for"]).strip(" :")), "rows": clean(g["rows"])}
                            for g in r.get("ingredients", []) if g["rows"]],
            "steps": clean(r["steps"]), "notes": clean(r["notes"]),
        }
        model = re.search(r"\s*\(For (.*?)\s*model\)", record["name"])
        if model:
            record["name"] = record["name"][:model.start()]
            record["models"] = re.findall(r"MJ2887\w+", model.group(1))
        record["diet"] = diet_of(record)
        if records and records[-1]["code"] == record["code"] and "models" not in record:
            record["page"] = records[-1]["page"]     # SC12's heading is printed on two pages
            records.pop()
        records.append(record)
    return records, doubts, left_over, log, left_out


def plain_weight(text):
    """'0.1 to 0.3Kg' -> '0.1 to 0.3 kg', '4pcs, 8pcs (40-50 g each)' -> '4 or 8 pieces (40 to 50 g each)'"""
    text = re.sub(r"(?i)(\d)\s*kg\b\.?", r"\1 kg", text).replace(" ~ ", " to ").replace("kg to", "to")
    text = re.sub(r"(\d)\s*-\s*(\d)", r"\1 to \2", text)
    text = re.sub(r"(?i)\b(\d+)\s*pcs?, (\d+)\s*pcs?", r"\1 or \2 pieces", text)
    text = re.sub(r"(?i)\b1\s*pcs?\b", "1 piece", text)
    text = re.sub(r"(?i)(\d)\s*pcs?\b", r"\1 pieces", text)
    text = re.sub(r"(\d)\s*L\b", r"\1 litres", text)
    return re.sub(r"\((\d+ to \d+)\s*g\) each", r"(\1 g each)", text)


def diet_of(record):
    words = " ".join([record["name"]] + [row[0] for g in record["ingredients"] for row in g["rows"]]).lower()
    if re.search(r"non veg|chicken|mutton|fish|prawn|shrimp|crab|keema|pomfret|pomphret|gosht|jhinga|murg", words):
        return "non-veg"
    return "egg" if re.search(r"\beggs?\b(?! plant)", words) else "veg"


def apply_notes(records):
    """Adds the hand-checked names and corrections. A correction must match the printed text exactly."""
    notes = json.loads(NOTES.read_text(encoding="utf-8")) if NOTES.exists() else {}
    for record in records:
        key = record["code"] + ("-BHTM" if record.get("models") == ["MJ2887BHTM"] else "")
        note = notes.get(key, {})
        record["plain"] = note.get("plain", "")
        record["heats_first"] = note.get("heats_first", "")        # "tawa": tawa goes in first; "empty": nothing does
        record["tips"] = note.get("tips", [])
        record["one_weight"] = not re.search(r"\d\s*(?:to|or)\s*\d", re.sub(r"\(.*?\)", "", record["weight"]))
        for old, new in note.get("mend", []):                      # rows that LG's layout splits in odd places
            blob = json.dumps(record, ensure_ascii=False)
            if blob.count(old) != 1:
                raise SystemExit(f"{key}: expected to mend {old!r} once, found {blob.count(old)}")
            mended = json.loads(blob.replace(old, new))
            record.clear()
            record.update(mended)
        if "steps" in note:                                        # LG printed another dish's steps here
            record["steps"] = note["steps"]["now"]
            record.setdefault("corrected", []).append(note["steps"]["why"])
        for fix in note.get("fixes", []):
            blob = json.dumps(record, ensure_ascii=False)
            old, new = fix["was"], fix["now"]          # pieces of the record's JSON, quotes included
            if blob.count(old) != fix.get("count", 1):
                raise SystemExit(f"{key}: expected {fix['was']!r} once in the manual text, found {blob.count(old)}")
            record.clear()
            record.update(json.loads(blob.replace(old, new)))
            record.setdefault("corrected", []).append(fix["why"])
    return notes


def main():
    records, doubts, left_over, log, left_out = build()
    seen = collections.Counter(r["code"] for r in records)
    print(f"{len(seen)} codes, {len(records)} records")
    for letters, count in CODE_COUNTS.items():
        missing = [f"{letters}{i}" for i in range(1, count + 1) if f"{letters}{i}" not in seen]
        if missing:
            print("  MISSING", missing)
    print("  recipes without their table:", left_over)
    print("  tables whose dish name doesn't match:", *doubts, sep="\n    ")
    for field in ("name", "weight", "utensils", "steps"):
        print(f"  no {field}:", [r["code"] for r in records if not r[field]])
    notes = apply_notes(records)
    print("  no plain-English meaning yet:", [r["code"] for r in records if not r["plain"]])
    OUTPUT.write_text(json.dumps(records, ensure_ascii=False, indent=1), encoding="utf-8")
    print("saved", OUTPUT.relative_to(ROOT))
    if "--details" in sys.argv:
        print("\nspaces repaired:", dict(log))
        print("\nprinted text that is in no record:")
        for number, text in left_out:
            print(f"  p{number}: {text[:150]}")


if __name__ == "__main__":
    main()
