"""
Cooking one step at a time: turns an answer into screens. No AI, and nothing about how a screen looks.

    recipe(name)              what is stored for "smoky-paneer" or "CH5", once for each version and weight to choose from
    guides(answer)            the recipes in an answer: what to get ready, the steps, and what comes after

The English text decides where the steps are cut and what each one waits for. The Malayalam has the same
lines in the same places (tests/check_answers.py, rag_engine.translate), so it is cut in the same places.
Nothing is left out or reworded: tests/check_answers.py proves that for every recipe.
"""

import re

import codes
import facts

MIN_SCREENS = 5         # fewer steps than this are easier to read on one page. A code's own recipe may have 3
NEVER = {"smoke-fire", "smoke-mystery", "beeps", "UC5"}      # to be read whole, or not one recipe (UC5 says two ways to use it)

_SENTENCE = re.compile(r"(?<=[.!?])\s+(?=[A-Z*(\u0d00-\u0d7f])")
_NUMBER = re.compile(r"\d+\. ")
_BEEP = re.compile(r"(?i)\bbeep(?:s|ed)?\b")
_END = re.compile(r"\bEnd\b|(?i:\bchime\b)")
_ONE_WEIGHT = re.compile(r"This dish has only one weight.*(\*\*\w+\*\*), press")


def _cuts(step):
    """Where one of LG's long steps is cut: before the beep, before choosing the code, and after START. Numbers of sentences."""
    cuts, now = [], ""
    for i, sentence in enumerate(_SENTENCE.split(step)):
        beeps = re.match(r"(?i)(when|again,? when|after) (it|the)?.{0,12}beeps?", sentence)
        chooses = sentence.startswith("Press **STOP/CLEAR**")
        goes_on = "**START**" in now and "START" not in sentence and not re.match(r"(The tawa now|The empty oven now)", sentence)
        if now and (beeps or chooses or goes_on):
            cuts.append(i)
            now = ""
        now = f"{now} {sentence}"
    return cuts


def _cut(step, cuts):
    sentences = _SENTENCE.split(step)
    return [" ".join(sentences[a:b]) for a, b in zip([0, *cuts], [*cuts, len(sentences)])]


def _heading(block, number):
    """'**Bake**' or '**Tea with dd1.** For 2 cups:' names the steps below it. The first block is the answer itself."""
    return number > 0 and block.startswith("**") and "\n" not in block and len(block) <= 100


def _plain(heading):
    return heading.replace("**", "").strip(" .:")


def _is_steps(block):
    return bool(_NUMBER.match(block))


def _blocks(text):
    """The paragraphs, tables and lists of an answer. Steps are a block of their own, also right below their heading."""
    text = re.sub(r"(?m)^(?!\d+\. )(\S.*)\n(?=1\. )", r"\1\n\n", text)
    return re.sub(r"(?m)^(\d+\. .*)\n(?=\*\*)", r"\1\n\n", text).split("\n\n")


def _steps(block):
    """The steps of a list, without their numbers. A line without a number belongs to the step above it."""
    return [_NUMBER.sub("", step, count=1) for step in re.split(r"\n(?=\d+\. )", block)]


def _set_waits(steps, card):
    """What the reader waits for before the next screen: "beep", "end", or "next" for nothing."""
    def beeps_later(rest):
        """Does it beep before the next START? Then the screens until there are work for the time in between: rolling out the dough while the tawa heats."""
        for step in rest:
            if _BEEP.search(step["english"][:70]) or "START" in step["english"]:
                return bool(_BEEP.search(step["english"][:70]))
        return False

    running = False      # has START been pressed since the last beep?
    for number, (step, following) in enumerate(zip(steps, [*steps[1:], None]), 1):
        begins = step["english"][:70]
        running = "START" in step["english"] or (running and not _BEEP.search(begins) and not _END.search(begins))
        begins = following["english"][:70] if following else ""
        beep, end = _BEEP.search(begins), _END.search(begins)
        if not running:
            step["wait"] = "next"
        elif beep and not (end and end.start() < beep.start()):
            step["wait"] = "beep"
        elif end or not following or (card and "START" in step["english"] and not beeps_later(steps[number:])):      # LG's recipes go on when the microwave has finished
            step["wait"] = "end"
        else:
            step["wait"] = "next"
        running = running and step["wait"] != "end"


def guides(answer, shown=None, names=()):
    """
    The recipes in an answer: [{"title", "before": [blocks], "steps": [{"text", "english", "section", "wait"}], "after": [blocks]}].
    Usually one. Several if the answer explains several things ("popcorn or papad"). None if it isn't something to do step by step.

    answer   the English text
    shown    the same in Malayalam, if that is what they read
    names    what the answer was opened as: ["smoky-paneer"]
    """
    if NEVER & set(names):
        return []
    english = _blocks(answer)
    texts = _blocks(shown) if shown else english
    if [_is_steps(b) and len(_steps(b)) for b in texts] != [_is_steps(b) and len(_steps(b)) for b in english]:      # not the same form: better in English than cut wrongly
        texts = english
    card = answer.startswith("### ")

    # Each list of steps, with its heading: the nearest one above it that has no other steps in between.
    lists = []
    for i in (i for i, block in enumerate(english) if _is_steps(block)):
        since = lists[-1]["at"] + 1 if lists else 0
        head = next((h for h in range(i - 1, since - 1, -1) if english[h].startswith("**")), None)
        lists.append({"at": i, "head": head if head is not None and _heading(english[head], head) else None})
    asks = [item for item in lists if item["head"] is not None and english[item["head"]].rstrip("*").endswith("?")]
    if len(asks) == len(lists):      # only questions: "How do I heat it?" can be the recipe
        asks = [item for item in asks if not re.match(r"\*\*How (do|can|should|to)\b", english[item["head"]])]
    lists = [item for item in lists if item not in asks]      # "Still pink?" with its own steps is help, not the recipe
    if not lists:
        return []

    def from_to(a, b):
        return [text for text in texts[a:b] if text.strip() and text != "---"]

    def screens(item):
        section = _plain(texts[item["head"]]) if item["head"] is not None and english[item["head"]] != "**Steps**" else ""
        out = []
        for own, other in zip(_steps(english[item["at"]]), _steps(texts[item["at"]])):
            cuts = _cuts(own) if card else []
            if cuts and len(_SENTENCE.split(other)) != len(_SENTENCE.split(own)):
                cuts = []
            out += [{"english": a, "text": b, "section": section} for a, b in zip(_cut(own, cuts), _cut(other, cuts))]
        for step in out:      # "turn the dial to the time": then the table of times belongs on this screen
            if re.search(r"to the time(?: below)?(?: and|\.)", step["english"]):
                step["text"] += "".join(f"\n\n{text}" for text in texts if text.startswith("| "))
        return out

    in_a_row = lists[0]["head"] is not None and re.search(r"\bfirst\b", english[lists[0]["head"]])      # "Make the batter first", then "Bake"
    groups = [lists] if in_a_row else [[item] for item in lists]
    starts = [group[0]["head"] if group[0]["head"] is not None else group[0]["at"] for group in groups]
    found = []
    for group, start, end in zip(groups, starts, [*starts[1:], len(texts)]):
        steps, own = [step for item in group for step in screens(item)], [n for item in group for n in (item["at"], item["head"])]
        between = [i for i in range(start, end) if i not in own]
        before = from_to(0, starts[0]) + [texts[i] for i in between if i < group[0]["at"]]
        after = [texts[i] for i in between if i > group[0]["at"]] + (from_to(lists[-1]["at"] + 1, len(texts)) if end < len(texts) else [])
        for i in between:      # what to press if it waits: on the screen where that happens
            only = _ONE_WEIGHT.match(english[i])
            place = next((step for step in steps if only and f"shows {only[1]}" in step["english"]), None)
            if place:
                place["text"] += "\n\n" + texts[i]
        _set_waits(steps, card)
        title = _plain(texts[group[0]["head"]]) if len(groups) > 1 and group[0]["head"] is not None else ""
        found.append({"title": title, "before": before, "steps": steps, "after": [text for text in after if text != "---"]})
    return found if max(len(guide["steps"]) for guide in found) >= (3 if card else MIN_SCREENS) else []


def recipe(name):
    """What is stored under this name: [{"rod", "weight", "english", "malayalam"}], one for each version and weight of a code, or one
    for a ready answer. "rod" is True or False for the three codes that depend on the rotating rod, otherwise None. "weight" is None
    if there is only one. "malayalam" is None for a code: the app has to translate it first. [] if there is nothing by this name."""
    if name in facts.ANSWERS["en"]:
        return [{"rod": None, "weight": None, "english": facts.answer_text(name), "malayalam": facts.answer_text(name, "ml")}]
    records = codes.versions(name) if name in codes.BY_CODE else []
    return [{"rod": len(record["models"]) == 3 if len(records) > 1 else None, "weight": _spelled(weight), "malayalam": None,
             "english": _with_weight(codes.card(record, weight), _spelled(weight))}
            for record in records for weight in (codes.weights(record) or [None])]


def _spelled(weight):
    """LG prints '0.3 Kg', '4pcs' and '4 pc' in some recipes."""
    return weight and re.sub(r"(\d)(?=pc)", r"\1 ", weight.replace("Kg", "kg")).replace("pcs", "pc").replace("pc", "pieces")


def _with_weight(card, weight):
    """'turn the dial to your weight' becomes 'turn the dial to **0.3 kg**'."""
    return re.sub(r"to your (?:weight|amount|number of \w+)", f"to **{weight}**", card) if weight else card


def cut_up(card):
    """A code's card with one line for each screen, so that a translation of it has the same screens as the English."""
    blocks = _blocks(card)
    for i, block in enumerate(blocks):
        if _is_steps(block):
            screens = [screen for step in _steps(block) for screen in _cut(step, _cuts(step))]
            blocks[i] = "\n".join(f"{number}. {screen}" for number, screen in enumerate(screens, 1))
    return "\n\n".join(blocks)


def after_a_beep(steps, number):
    """They are at step `number` and it beeped. Returns (the step to do now, the step they may still have to finish first), each a number or None."""
    if not 0 < number <= len(steps):
        return None, None
    step, beeped = steps[number - 1], re.search(r"(?i)beep", steps[number - 1]["english"][:70])
    if step["wait"] == "next" or number == len(steps):
        return (number if beeped else None), None
    return number + 1, (number if beeped else None)
