"""
The microwave's 301 menu codes, shown as clear cards. No AI and no internet needed.

The facts come from data/codes.json (built by tools/build_codes.py). This file only turns
them into something a person standing in front of the microwave can follow.
"""

import json
import re
from pathlib import Path

from manual_text import BUTTON_FOR, BUTTONS, CATEGORY_NAMES, CODE_COUNTS

DATA = Path(__file__).resolve().parent.parent / "data"
RECORDS = json.loads((DATA / "codes.json").read_text(encoding="utf-8"))
BY_CODE = {}
for _record in RECORDS:
    BY_CODE.setdefault(_record["code"], []).append(_record)

MANUAL = "Your LG manual"

# {English line: Malayalam line} for everything in the lists of codes. Made by tools/translate.py.
_MALAYALAM_FILE = DATA / "codes_ml.json"
MALAYALAM = json.loads(_MALAYALAM_FILE.read_text(encoding="utf-8")) if _MALAYALAM_FILE.exists() else {}


def in_language(text, language):
    return MALAYALAM.get(text, text) if language == "ml" else text

# Only CH2, CH22 and CH23 differ between the four models, by whether there is a rotating rod.
# None shows both versions. Once we know, True or False shows only the right one.
HAS_ROTATING_ROD = None

# What each group of codes is, in words that need no manual.
GROUPS = {
    "HH": "Healthy dishes with less oil", "CH": "Tikka, kababs and tandoori dishes, cooked under the grill",
    "IC": "Indian curries", "SC": "Indian sweets", "rd": "Rice dishes and biryani", "CC": "Chutneys, pickles and sauces",
    "br": "Roti, naan, paratha and appam", "Gh": "Ghee", "dF": "Snacks with very little oil", "HP": "Healthy dals, fish and vegetables",
    "So": "Soups", "Co": "Pasta, noodles and Chinese-style dishes", "PS": "Making raw milk safe", "dd": "Tea and coffee",
    "PA": "Paneer", "CU": "Curd and yoghurt", "CF": "Children's favourites and snacks", "bA": "Cakes and biscuits",
    "UC": "Defrost, keep warm and other helpers", "SL": "Steam cleaning",
}
DIET = {"veg": "🟢 Vegetarian", "egg": "🟡 Has egg", "non-veg": "🔴 Non-vegetarian"}

# LG's Hindi kitchen words: English from LG's own list (manual pp. 283-285), with the Malayalam word.
WORDS = {
    "jeera": "cumin (jeerakam)", "haldi": "turmeric (manjal)", "hara dhania|hara dhana": "coriander leaves (malliyila)",
    "dhania|dhaniya|dhana": "coriander (malli)", "rai": "mustard seeds (kaduku)", "hing": "asafoetida (kayam)",
    "supreme chicken": "boneless chicken breast", "badi elaichi|moti elaichi": "black cardamom", "elaichi": "cardamom (elakka)", "laung": "cloves (grambu)",
    "dalchini": "cinnamon (karuvapatta)", "tej patta": "bay leaf", "kali mirch|kali mirchi": "black pepper (kurumulaku)",
    "hari mirch": "green chilli (pachamulaku)", "degi mirch|deghi mirch": "mild red chilli powder",
    "ajwain": "carom seeds (ayamodakam)", "saunf": "fennel (perumjeerakam)", "kalonji": "onion seeds (karinjeerakam)",
    "anardana": "dried pomegranate seeds", "amchoor|amchur": "dry mango powder", "chaat masala|chat masala": "a tangy spice mix",
    "kasuri methi|kasoori methi": "dried fenugreek leaves (uluva ila)", "methidana|methi seeds": "fenugreek seeds (uluva)",
    "methi": "fenugreek leaves (uluva ila)", "javitri": "mace (jathipathri)", "khus khus": "poppy seeds (kaskas)",
    "kesar": "saffron (kunkumappoovu)", "besan": "gram flour (kadalamavu)", "maida": "white wheat flour",
    "suji|sooji": "rava (semolina)", "aata|atta": "whole wheat flour", "sattu": "roasted gram flour", "dalia|daliya": "broken wheat",
    "poha": "beaten rice (aval)", "sabudana": "sago (chowari)", "chana dal": "split Bengal gram (kadala parippu)",
    "moong dal|moong daal": "split green gram (cherupayar parippu)", "urad dal|urad dhal": "split black gram (uzhunnu parippu)",
    "tuvar dal|toovar dal|arhar dal": "toor dal (thuvara parippu)", "masoor dal": "red lentils",
    "kabuli chana|chhole": "white chickpeas (vella kadala)", "rajma": "kidney beans", "gud": "jaggery (sharkkara)",
    "imli": "tamarind (puli)", "dahi": "curd (thairu)", "hung curd": "thick curd, drained in a cloth", "malai": "cream",
    "khoya|khoa": "milk boiled down until solid", "badam": "almonds", "kaju": "cashew (kasuvandi)", "pista|pistas": "pistachio",
    "kishmish": "raisins (unakkamunthiri)", "aloo": "potato", "pyaaz": "onion", "gobhi": "cauliflower", "palak": "spinach (cheera)",
    "baigan|baingan|baigans": "brinjal (vazhuthana)", "bhindi|bhindis": "okra (vendakka)", "lauki|ghiya": "bottle gourd (churakka)",
    "kaddu": "pumpkin (mathanga)", "karela|karelas": "bitter gourd (pavakka)", "arbi": "colocasia (chembu)",
    "shakarkandi": "sweet potato (madhurakkizhangu)", "gajar": "carrot", "matar": "green peas", "shalgam": "turnip",
    "bathua": "a leafy green like cheera", "makai|makki": "corn", "khumb": "mushroom (koon)", "adrak": "ginger (inchi)",
    "lehsun": "garlic (veluthulli)", "pudina": "mint", "jhinga": "prawns (chemmeen)", "gosht": "mutton", "keema": "minced meat",
    "tadka": "spices fried in oil (tempering)", "soda bi carb|meetha soda|baking soda": "cooking soda (appakkaram)",
    "chokha": "mashed vegetables", "milkmaid": "sweet condensed milk", "tikkis?|tikkies": "small flat cutlets",
}
_WORDS = [(re.compile(rf"\b(?:{pattern})\b", re.I), pattern.split("|")[0].replace("?", ""), meaning) for pattern, meaning in WORDS.items()]

FRACTIONS = {"0.12": "⅛", "0.125": "⅛", "0.25": "¼", "0.5": "½", "0.75": "¾"}
MEASURES = r"(?:cups?|tbsps?|tsps?|nos?\.?|tomato|onion|pcs?|small|hour|the amount|qty|water|Hours?|salt)"


def _fractions(text):
    """'1.5 cups' -> '1½ cups'. Kilograms stay as decimals, because the screen shows 0.3 kg."""
    text = re.sub(r"\b0\.5 an hour", "half an hour", text)
    text = re.sub(rf"\b(\d+)\.(25|5|75)(?=\s*{MEASURES}\b)", lambda m: (m[1] if m[1] != "0" else "") + FRACTIONS["0." + m[2]], text)
    return re.sub(rf"\b0\.12\d?(?=\s*{MEASURES}\b)", "⅛", text)


def letters_of(code):
    return re.match(r"[A-Za-z]+", code)[0]


# ------------------------------------------------------------
# Finding codes in what somebody typed or said
# ------------------------------------------------------------

_SPELLING = {letters.lower(): letters for letters in CODE_COUNTS}
_CODE = re.compile(rf"(?<![A-Za-z0-9])({'|'.join(CODE_COUNTS)})([ -]?)0*(\d{{1,2}})(?![0-9])", re.I)


def find_codes(text):
    """'what is ch 2 and BA-14?' -> ['CH2', 'bA14']"""
    found = []
    for m in _CODE.finditer(text):
        letters = _SPELLING[m[1].lower()]
        if m[2] and m[1].islower() and letters in ("So", "Co", "PA"):      # 'so 2 eggs' is not soup 2
            continue
        if 1 <= int(m[3]) <= CODE_COUNTS[letters] and letters + m[3] not in found:
            found.append(letters + m[3])
    return found


def find_group(text):
    """'what are the CH codes', 'CH1 to CH25', 'charcoal codes' -> 'CH'. Otherwise None."""
    spans = [(_SPELLING[a.lower()], b) for a, b in re.findall(rf"(?<![A-Za-z])({'|'.join(CODE_COUNTS)})[ -]?\d+\s*(?:to|-|–|—|till|until|through|and)\s*(?:the\s*)?((?:[A-Za-z]{{2}})?[ -]?\d+)", text, re.I)]
    if len(spans) == 1 and re.search(r"(?i)\bto\b|-|–|—|till|until|through", text):
        return spans[0][0]
    m = re.search(rf"(?<![A-Za-z])({'|'.join(CODE_COUNTS)})\s+(?:codes?|numbers?|options?|programs?|menus?)\b", text, re.I)
    if m and (m[1].lower() not in ("so", "co", "pa") or not m[1].islower()):
        return _SPELLING[m[1].lower()]
    for letters, name in CATEGORY_NAMES.items():
        if re.search(rf"(?i)\b{re.escape(name)}\s+(?:codes?|numbers?|options?|programs?|menus?)\b", text):
            return letters
    return None


# ------------------------------------------------------------
# Cards
# ------------------------------------------------------------

def weights(record):
    """The weights the dial offers, or [] when the dish has only one."""
    return [] if record["one_weight"] else [c for c in record["columns"] if c]


def key_presses(record):
    """The exact buttons for this code, as one sentence."""
    text = (f"press **STOP/CLEAR**, press **{record['button']}**, turn the round dial until the screen shows "
            f"**{record['code']}**, and press **START**")
    if not record["one_weight"]:
        thing = "number of pieces" if "pc" in record["weight"].lower() else "number of cups" if "cup" in record["weight"] else "amount" if " L" in record["weight"] else "weight"
        text += f". Then turn the dial to your {thing} and press **START** again"
    return text


# The ways LG says "choose the program", all ending in "press start".
_CHOOSE = re.compile(
    r"(?:(?:and|now|then|meanwhile during batter making,)\s+)*select(?:\s+the)?(?:(?:,|\s+and|\s*&)?\s*(?:category|menu|weight|number))*"
    r"[,.]?\s*(?:(?:and|then|the|&)\s*)*press\s+start(?:\s+to cook)?|press\s+start(?:\s+to cook)?", re.I)
_PREHEAT = re.compile(r"\s*\(\s*pre-? ?heat(?:\s*process)?\.?\s*\)|\s*to preheat", re.I)


def _plain_step(text, record, chosen):
    """One of LG's steps in plainer words. `chosen`: has the program been chosen already?"""
    text = _PREHEAT.sub("", text)
    m = _CHOOSE.search(text)
    if m and (not chosen or "select" in m[0].lower()):
        before, after = text[:m.start()].rstrip(), text[m.end():].lstrip(" .")
        keys = key_presses(record)
        if re.search(r"(?i)\b(?:and|then|now)$|,$", before):
            before = re.sub(r",$", ", then", before) + " "
        elif before:
            before = before.rstrip(".:") + ". "
            keys = keys[0].upper() + keys[1:]
        else:
            keys = keys[0].upper() + keys[1:]
        heats = {"tawa": " The tawa now heats up.", "empty": " The empty oven now heats up."}.get(record["heats_first"], "")
        joined = after and (after[0] == "," or after[0].islower())
        text = before + keys + ("" if joined else ".") + ("" if joined else heats) + (" " + after if after else "")
        chosen = True
    text = re.sub(r"(?i)\bpress\s+start\b", lambda m: ("P" if m[0][0] == "P" else "p") + "ress **START**", text)
    text = re.sub(r"(?i)\b(when|after),?( the)?( microwave| microwave oven)?( it gives| there is)?( a)? beeps?( is over| over)?\b,?",
                  lambda m: "When it beeps," if m[0][0].isupper() else "when it beeps,", text)
    text = re.sub(r"(?i)\bafter pre-?heat(?:ing)? is over,?", "When it beeps,", text)
    text = re.sub(r"(?i)\bmulti ?cook tawa\b", "tawa", text)
    text = re.sub(r"Microwave safe( \(MWS\))?", "microwave-safe", text, flags=re.I)
    text = re.sub(r"(?i)\b(?:MWS|MWO)\b", "microwave-safe", text)
    text = re.sub(r"(?i)\b(?:micro|microwave)(?:(?: at)? 100 ?%(?: power)?(?: for| of)?| for) (\d+) minutes?",
                  r"cook on full power for \1 minutes (press **STOP/CLEAR**, press **Micro**, turn the dial to \1 minutes, press **START**)", text)
    text = re.sub(r"(?i)\bgive (?:a )?standing time of ([\d-]+) minutes", r"let it stand for \1 minutes", text)
    if not re.search(r"(?i)let it stand|allow", text):
        text = re.sub(r"(?i)\bstand for ([\d-]+) minutes", r"Let it stand for \1 minutes", text)
    text = re.sub(r"(hen it beeps),([.,])", r"\1\2", text)
    text = re.sub(r"(hen it beeps, )([A-Z])(?=[a-z])", lambda m: m[1] + m[2].lower(), text)
    text = _fractions(text[:1].upper() + text[1:]).strip()
    return text if text[-1:] in ".!?" else text.rstrip(",;: ") + ".", chosen


def steps(record):
    out, chosen = [], False
    for text in record["steps"]:
        plain, chosen = _plain_step(text, record, chosen)
        out.append(plain)
    return out


def ingredients(record, weight=None):
    """The ingredient list, for one weight if given, otherwise with a column for each weight."""
    columns = record["columns"] if any(isinstance(v, list) for g in record["ingredients"] for _, v in g["rows"]) else []
    lines = []
    if columns and weight in columns:
        i = columns.index(weight)
        for group in record["ingredients"]:
            if group["for"]:
                lines.append(f"\n*{_group_name(group['for'])}*\n")
            lines += [f"- {_plain_name(name)}: **{_fractions(v[i] if isinstance(v, list) else v)}**" for name, v in group["rows"]]
    elif columns:
        lines = ["| | " + " | ".join(columns) + " |", "|---" * (len(columns) + 1) + "|"]
        for group in record["ingredients"]:
            if group["for"]:
                lines.append(f"| ***{_group_name(group['for'])}*** " + "| " * len(columns) + "|")
            for name, v in group["rows"]:
                cells = v if isinstance(v, list) else [v] + [""] * (len(columns) - 1)
                lines.append(f"| {_plain_name(name)} | " + " | ".join(_fractions(c) for c in cells) + " |")
    else:
        for group in record["ingredients"]:
            if group["for"]:
                lines.append(f"\n*{_group_name(group['for'])}*\n")
            lines += [f"- {_plain_name(name)}: **{_fractions(v)}**" for name, v in group["rows"]]
    return "\n".join(lines).strip()


def _group_name(name):
    name = re.sub(r"(?i)^to be (?:mixed|ground) into an? ", "", name)
    return name[:1].upper() + name[1:]


def _plain_name(name):
    return _fractions(name.strip()).replace("|", "/")


def words_used(record):
    """LG's Hindi words that appear in this recipe, explained."""
    text = " ".join([*record["steps"], *[n for g in record["ingredients"] for n, _ in g["rows"]]])
    found = []
    for pattern, word, meaning in _WORDS:
        if pattern.search(text):
            found.append(f"{word} = {meaning}")
            text = pattern.sub(" ", text)          # 'hara dhania' is not also 'dhania'
    return found


def heat_note(record):
    if record["heats_first"] == "tawa":
        return "🔥 **It heats up first.** The empty tawa goes in before you press **START**. The food goes on it after the first beep."
    if record["heats_first"] == "empty":
        return "🔥 **It heats up first.** Start it empty, with only the glass tray inside. The first beep means it is hot, not that the food is done."
    return ""


def longer_note(record):
    """What to do if the food needs more time. START alone is full-power microwave: never with metal inside."""
    letters = letters_of(record["code"])
    if letters in ("UC", "SL", "PS", "CU", "PA", "CC", "dd"):
        return ""
    metal = re.search(r"rack|tawa|\btins?\b|muffin|\brod\b", utensils(record)) and record["code"] not in ("IC22", "dF8", "Co22")      # these end in a glass bowl
    if not metal:
        return "⏱️ **Needs a little longer?** Each press of **START** adds 30 seconds."
    if letters == "bA" or re.search(r"\btins?\b", utensils(record)):
        return ("⏱️ **Not baked yet?** Press **STOP/CLEAR**, press **Conv.**, turn the dial to 180 °C and press **START**. Then turn the dial to 5 minutes and "
                "press **START**. Don't press START on its own: that is full microwave power, which isn't safe with metal inside.")
    return ("⏱️ **Needs a little longer?** Press **STOP/CLEAR**, press **Grill/Combi.** once, turn the dial to 2 or 3 minutes and press **START**. "
            "Don't press START on its own: that is full microwave power, which isn't safe with a metal rack or tawa inside.")


def finish_note(record):
    if letters_of(record["code"]) == "SL":
        return ""
    after = " ".join(steps(record)).split(key_presses(record)[1:], 1)[-1]
    if "START" in after:
        return ("✅ **Finished:** a chime sounds and the screen says **End**. A beep before that means the microwave is waiting for you: "
                "do the next step and press **START**.")
    return "✅ **Finished:** it runs to the end by itself. Then a chime sounds and the screen says **End**."


def safe_note(record):
    """How to tell that chicken or meat is safe to eat (UK Food Standards Agency)."""
    if letters_of(record["code"]) == "UC" or not re.search(r"(?i)chicken(?! stock)|mutton|keema|murg|gosht", json.dumps(record)) or record["diet"] != "non-veg":
        return ""
    return "🍗 **Before you serve:** cut into the thickest piece. It must be steaming hot, with no pink meat, and the juices should run clear."


def utensils(record):
    """'Microwave safe (MWS) glass bowl, Multicook tawa, High Rack' -> 'microwave-safe glass bowl, tawa, high rack'"""
    text = re.sub(r" \(mws\)", "", record["utensils"].lower())
    for old, new in (("multicook tawa", "tawa"), ("microwave safe", "microwave-safe"), (", and ", ", "), (" and ", ", "), ("microwave glass tray", "glass tray"),
                     ("rotisserie", "rotating rod"), ("microwave-safe glass utensil, empty cavity", "an empty glass bowl, or nothing at all")):
        text = text.replace(old, new)
    parts = text.split(", ")
    return ", ".join(sorted(parts, key=lambda part: "rack" in part)) if len(parts) == 2 else text      # tin first, then the rack


def model_note(record):
    if not record.get("models"):
        return ""
    return ("If yours has the **rotating rod**" if len(record["models"]) == 3 else "If yours has **no rotating rod**") + " (LG " + ", ".join(record["models"]) + ")"


def card(record, weight=None, title=True):
    """Everything needed to cook this dish, in the order it is needed."""
    parts = []
    if title:
        parts.append(f"### {record['code']}: {record['name']}")
    if model_note(record):
        parts.append(model_note(record))
    parts.append(f"**{record['plain']}**")
    facts = [] if letters_of(record["code"]) in ("UC", "SL") else [DIET[record["diet"]]]
    if record["weight"]:
        facts.append("⚖️ " + _fractions(record["weight"]))
    facts.append("🍽️ " + utensils(record))
    facts.append("⏲️ How long? The screen shows the time once cooking starts")
    parts.append("  \n".join(facts))
    if heat_note(record):
        parts.append(heat_note(record))
    if any(g["rows"] for g in record["ingredients"]):
        parts.append("**You need**\n\n" + ingredients(record, weight))
    parts.append("**Steps**\n\n" + "\n".join(f"{i}. {s}" for i, s in enumerate(steps(record), 1)))
    if record["one_weight"] and record["weight"]:
        parts.append(f"This dish has only one weight, so there is no weight to choose. If the screen still waits after **{record['code']}**, press **START** once more.")
    parts += [note for note in (finish_note(record), safe_note(record), longer_note(record)) if note]
    if record["notes"] or record["tips"]:
        parts.append("**Good to know**\n\n" + "\n".join("- " + t for t in [*record["tips"], *[_plain_step(re.sub(r"^:?\s*(?:Note:)?\s*", "", n), record, True)[0] for n in record["notes"]]]))
    if record.get("corrected"):
        parts.append("**Corrected**\n\n" + "\n".join("- " + t for t in dict.fromkeys(record["corrected"])))
    if words_used(record):
        parts.append("**LG's words:** " + "; ".join(words_used(record)))
    return re.sub(r"(?<![\d.])(\d+) mm\b", lambda m: f"{int(m[1]) / 10:g} cm", "\n\n".join(parts))      # 40 mm -> 4 cm


def versions(code):
    """The recipe for a code. CH2, CH22 and CH23 have two, until we know which model it is."""
    records = BY_CODE[code]
    if len(records) > 1 and HAS_ROTATING_ROD is not None:
        records = [r for r in records if (len(r["models"]) == 3) == HAS_ROTATING_ROD]
    return records


def beeps(record):
    """What LG's recipe asks for at each beep, in order. [] when it runs to the end by itself."""
    asked = re.split(r"(?i)\bwhen it beeps, ", " ".join(steps(record)))[1:]
    return [text[0].upper() + text[1:].strip() for text in asked]


def at_the_beeps(code):
    """'It beeped, what now?', for one code."""
    parts = [f"### {code}: it beeped"]
    for record in versions(code):
        asked = beeps(record)
        if len(versions(code)) > 1:
            parts.append(f"{model_note(record)}: {record['name']}")
        if not asked:
            parts.append("**If the screen says End, it is finished.** This program has no step in the middle.")
            continue
        first = {"tawa": "**The first beep means the tawa is hot. The food goes in now.**",
                 "empty": "**The first beep means the oven is hot. The food goes in now. It is not done yet.**"}
        parts.append(first.get(record["heats_first"], "**The microwave is waiting for you. Do the next step, close the door and press START.**"))
        serve = ""
        if "**START**" in asked[-1]:                                             # what follows the last START is for after "End"
            last, start, serve = asked[-1].rpartition("**START**")
            asked[-1], serve = last + start + ".", serve.strip(" .;")
        lines = [f"- **{'Beep' if len(asked) == 1 else word + ' beep'}:** {text}" for word, text in zip(("First", "Second", "Third"), asked)]
        lines.append("- **“End” on the screen:** it is finished." + (" Check the thickest piece: steaming hot, no pink meat, clear juices." if safe_note(record) else "")
                     + (f" {serve[0].upper()}{serve[1:]}." if serve else ""))
        parts.append("\n".join(lines))
        if len(asked) > 1:
            parts.append("**Not sure which beep it was?** Do the first of these that you haven't done yet.")
    return "\n\n".join([*parts, "Use gloves. Everything inside is hot."])


def cards(code, weight=None):
    """The card for a code, or both cards when it has two versions."""
    records = versions(code)
    if len(records) == 1:
        return card(records[0], weight)
    intro = (f"### {code}\n\nThis code cooks a different dish depending on your model. Look inside, on the right wall: "
             "a small socket for a turning rod means yours has the rotating rod.")
    return "\n\n---\n\n".join([intro, *(card(r, weight).replace(f"### {code}: ", "### ") for r in records)])


# The fixed words in the lists below. "MALAYALAM" has each of them in Malayalam.
HAS_EGG, NON_VEG = "(has egg)", "(non-veg)"
WITH_ROD, WITHOUT_ROD = "(with the rotating rod)", "(without the rotating rod)"
ONE_DISH_EACH = "Each code is a ready-made program for one dish. Press **{button}** and turn the round dial until you see the code."
ONE_JOB_EACH = "Each code is a ready-made program. Press **{button}** and turn the round dial until you see the code."
THESE_FIT = "These codes fit. Which one would you like?"
CHOOSE_ONE = "Tap one below, or type its code."
FIXED_WORDS = [HAS_EGG, NON_VEG, WITH_ROD, WITHOUT_ROD, ONE_DISH_EACH, ONE_JOB_EACH, THESE_FIT, CHOOSE_ONE]


def one_line(record, language="en"):
    notes = []
    if record.get("models") and "rod" not in record["plain"]:
        notes.append(WITH_ROD if len(record["models"]) == 3 else WITHOUT_ROD)
    if record["diet"] != "veg" and letters_of(record["code"]) not in ("UC", "SL"):
        notes.append(HAS_EGG if record["diet"] == "egg" else NON_VEG)
    return " ".join([f"**{record['code']}**", *(in_language(text, language) for text in [record["plain"], *notes])])


def group_name(letters, language="en"):
    return in_language(GROUPS[letters], language)


def group_list(letters, language="en"):
    """'What are CH1 to CH25?': every code of a group on one line each."""
    records = [r for r in RECORDS if letters_of(r["code"]) == letters]
    span = f"{letters}1" if CODE_COUNTS[letters] == 1 else f"{letters}1 – {letters}{CODE_COUNTS[letters]}"
    intro = in_language(ONE_JOB_EACH if letters in ("UC", "SL", "PS") else ONE_DISH_EACH, language).format(button=BUTTON_FOR[letters])
    return f"### {span}: {group_name(letters, language)}\n\n{intro}\n\n" + "\n".join("- " + one_line(r, language) for r in records)


def several(found, language="en"):
    """'chicken curry' fits more than one code: a short list to choose from."""
    lines = "\n".join(f"- {one_line(record, language)}" for code in found for record in versions(code))
    return f"**{in_language(THESE_FIT, language)}**\n\n{lines}\n\n{in_language(CHOOSE_ONE, language)}"


def groups_overview(language="en"):
    """Which button holds which letters."""
    def name(letters):
        text = group_name(letters, language)
        return text if language != "en" or text.startswith("Indian") else text[0].lower() + text[1:]
    return "\n".join(f"- **{button}**: " + "; ".join(f"**{letters}** = {name(letters)}" for letters in group) for button, group in BUTTONS.items())


def as_source(record):
    """The recipe as a passage for the search index, in the shape every screen already understands."""
    lines = [f"{record['code']} = {record['name']}: {record['plain']}. {model_note(record).replace('**', '')}".strip(),
             f"Button: {record['button']}. Weight: {record['weight']}. Utensils: {utensils(record)}. {record['diet']}.",
             heat_note(record).replace("**", "").replace("🔥 ", "") or "The food goes in before the first START.",
             "Only one weight, so there is no weight to choose." if record["one_weight"] else "",
             "Ingredients: " + "; ".join(f"{n}: {' / '.join(v) if isinstance(v, list) else v}" for g in record["ingredients"] for n, v in g["rows"])
             + (f" (for {' / '.join(record['columns'])})" if len(record["columns"]) > 1 else ""),
             "Steps: " + " ".join(f"{i}) {s}" for i, s in enumerate(record["steps"], 1)),
             "Notes: " + " ".join([*record["tips"], *record["notes"]]) if record["tips"] or record["notes"] else ""]
    return {"doc": MANUAL, "page": record["page"], "kind": "manual", "code": record["code"], "text": "\n".join(line for line in lines if line)}
