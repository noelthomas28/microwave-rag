"""
Checks the answers people see. Run from the project folder:

    venv/bin/python tests/check_answers.py --free    the ready answers, step-by-step cooking, and what happens when OpenAI is down: nothing to pay (a few seconds)
    venv/bin/python tests/check_answers.py --routes  also asks the app about 155 questions: does each open the right answer? (about a minute, 5 US cents)
    venv/bin/python tests/check_answers.py --think   also has 8 questions worked out from the facts (about a minute, 20 US cents)
    venv/bin/python tests/check_answers.py           all of it

The paid checks use the same OpenAI credit as the live app. Look at the balance before you run them:
once it is used up, the live app can only show its stored answers.
Add --show to print the answers that the AI wrote.
"""

import ast
import contextlib
import io
import json
import re
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from pathlib import Path
from types import SimpleNamespace

import httpx
import openai
from PIL import Image

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "app"))
import codes  # noqa: E402
import cook  # noqa: E402
import diary  # noqa: E402
import facts  # noqa: E402
import news  # noqa: E402
import rag_engine as engine  # noqa: E402
import share  # noqa: E402
from screen_text import TEXT  # noqa: E402

problems = []


def check(ok, message):
    if not ok:
        problems.append(message)


# ------------------------------------------------------------
# 1. The ready answers: every number, code and button must be in the sources they name
# ------------------------------------------------------------

READY = facts.ANSWERS["en"]
BUILT_FROM_CODES = {"codes-all", "codes-ch"}        # lists made from codes.json, which tests/check_codes.py covers

for ready in READY.values():
    name, text = ready["id"], facts.answer_text(ready["id"])
    check(all(s in facts.FACTS or s in codes.BY_CODE for s in ready["sources"]), f"{name}: unknown source in {ready['sources']}")
    check(ready["next"] and all(n in READY and n != name for n in ready["next"]), f"{name}: unknown next answer in {ready['next']}")
    check(text == engine.tidy(text), f"{name}: bold text that will not show properly")
    check("{{" not in text, f"{name}: a list that was not filled in")
    check(len(text.split()) <= 470, f"{name}: too long, {len(text.split())} words")
    if name not in BUILT_FROM_CODES:
        wrong = engine.check(text, facts.sources_for(ready["sources"]))
        check(not wrong, f"{name}: not in its sources: {', '.join(wrong)}")
for fact in facts.FACTS.values():
    check(fact["kind"] in facts.KINDS, f"{fact['id']}: unknown kind {fact['kind']}")
    check(fact["kind"] in ("manual", "guess") or fact.get("url", "").startswith("https://"), f"{fact['id']}: an outside fact without its link")

# What the most important answers must say, in this order, and must never say.
MUST = {
    "smoky-paneer": [r"\*\*empty tawa\*\* on the rack.*Keep the paneer outside.*CH1.*START.*beeps: the tawa is hot.*paneer.*on the tawa.*START.*turn.*START.*End"],
    "smoky-chicken": [r"Never use CH1", r"before\*\* you press START.*CH15.*weight.*beeps.*Turn.*START.*End.*no pink"],
    "vanilla-cake": [r"batter first.*everything out of the oven except the glass tray.*bA14.*START.*beeps: the oven is hot.*low rack.*tin.*START.*End.*stick"],
    "chocolate-cake": [r"batter first.*everything out of the oven except the glass tray.*bA5.*START.*beeps: the oven is hot.*low rack.*tin.*START.*End.*stick"],
    "charcoal-bowl": [r"Outdoors only.*carbon monoxide", r"never put charcoal in the microwave"],
    "smoke-mystery": [r"no smoking function", r"our best explanation", r"don't try to fill the microwave with smoke"],
    "normal": [r"fan.*1 to 6 minutes", r"after 10 minutes\? Call LG", r"Never use it without the glass tray"],
    "reheat": [r"outside overnight\? Throw it away"],
    "tea-milk": [r"baby's bottle\? Never in the microwave"],
    "smoke-fire": [r"^\*\*Switch it off at the wall now\. Keep the door closed"],
}
for name, patterns in MUST.items():
    for pattern in patterns:
        check(re.search(pattern, facts.answer_text(name), re.S), f"{name}: no longer says {pattern}")

# Two functions with one name in the same file: the second silently replaces the first.
for path in (ROOT / "app").glob("*.py"):
    names = [node.name for node in ast.parse(path.read_text(encoding="utf-8")).body if isinstance(node, (ast.FunctionDef, ast.ClassDef))]
    check(len(names) == len(set(names)), f"{path.name}: defined twice: {sorted({n for n in names if names.count(n) > 1})}")
for ready in READY.values():       # the translator works on pieces of a text: together they must be the whole text
    check("\n\n".join(engine._pieces(ready["text"])) == ready["text"], f"{ready['id']}: falls apart when it is cut up for translation")
    shown = {line for _, lines in facts.parts(ready["id"]) for line in lines}
    check(shown == set(range(len(ready["text"].split("\n")))), f"{ready['id']}: some lines belong to no part")

# ------------------------------------------------------------
# 1b. The Malayalam: up to date, and with the same codes, buttons and numbers as the English
# ------------------------------------------------------------

MALAYALAM = engine.MALAYALAM_LETTERS
for ready in READY.values():
    name, there = ready["id"], facts.ANSWERS["ml"].get(ready["id"])
    if not there:
        problems.append(f"{name}: not in Malayalam yet. Run tools/translate.py")
        continue
    check(there.get("of") == facts.fingerprint(ready), f"{name}: the English has changed. Run tools/translate.py")
    lost = engine._lost(ready["title"] + "\n" + ready["text"], there["title"] + "\n" + there["text"])
    check(not lost, f"{name}: the Malayalam loses or adds {', '.join(lost)}")
    english = [part[:60] for part in there["text"].split("\n") if len(re.findall(r"[A-Za-z]{3,}", part)) > 3 and not MALAYALAM.search(part)]
    check(not english, f"{name}: still in English: {english}")
    check(there["text"] == engine.tidy(there["text"]), f"{name}: bold Malayalam that will not show properly")
    forms = [[line and re.match(r"(- |\d+\. |\||)", line)[1] + "x" for line in text.split("\n")] for text in (ready["text"], there["text"])]
    check(forms[0] == forms[1], f"{name}: the Malayalam does not have the same lines in the same places")
    check(len(re.findall(r"(?m)^\d+\. ", there["text"])) == len(re.findall(r"(?m)^\d+\. ", ready["text"])), f"{name}: not the same number of steps in Malayalam")
for english in [*codes.GROUPS.values(), *(r["plain"] for r in codes.RECORDS), *codes.FIXED_WORDS, facts.USE_CODE, facts.IT_BEEPED]:
    malayalam = codes.MALAYALAM.get(english, "")
    check(malayalam and not engine._lost(english, malayalam) and sorted(re.findall(r"\{\w+\}", english)) == sorted(re.findall(r"\{\w+\}", malayalam)),
          f"codes_ml.json: {english[:70]!r} is missing or loses something")
for name, (english, malayalam) in TEXT.items():
    check(malayalam and not engine._lost(english, malayalam) and sorted(re.findall(r"\{\w+\}", english)) == sorted(re.findall(r"\{\w+\}", malayalam)),
          f"screen_text.py: {name} is missing or loses something in Malayalam")
for language, position in (("en", 0), ("ml", 1)):       # the answers point to this list by its name on the screen
    title = TEXT["codes_title"][position].split(" ", 1)[1]
    check(title in facts.answer_text("codes-all", language), f"codes-all ({language}) does not name the list as the screen does: {title}")

# ------------------------------------------------------------
# 2. Understanding: each question must reach one of the answers named beside it
# ------------------------------------------------------------
# "smoky-paneer" is a ready answer, "CH5" a recipe card, "beep CH1" the help at a beep, "list bA" a group of codes,
# "chat" small talk, "think" an answer that has to be worked out.

PANEER = [("user", "How do I make smoky paneer?"), ("assistant", facts.answer_text("smoky-paneer"))]
CAKE = [("user", "vanilla cake"), ("assistant", facts.answer_text("vanilla-cake"))]
FISH = [("user", "fish tandoori"), ("assistant", codes.cards("CH5"))]

UNDERSTOOD = [
    ("how to use the smoking function", "smoke-mystery smoky-paneer"),
    ("i want to smoke paneer and vegetables", "smoky-paneer"),
    ("paneer tikka", "smoky-paneer CH1"),
    ("how to smoke chicken", "smoky-chicken"),
    ("tandoori chicken pieces", "smoky-chicken CH2 CH15"),
    ("I select charcoal but it only turns on the grill on top, no smoke", "smoke-mystery"),
    ("last time it filled with smoke and the paneer was very good, now nothing", "smoke-mystery"),
    ("how to get real coal smoke taste", "charcoal-bowl"),
    ("can i keep burning charcoal inside the microwave", "charcoal-bowl think smoke-mystery"),
    ("bake cake", "vanilla-cake"),
    ("Sponge cake recipe", "vanilla-cake"),
    ("chocolate cake for birthday", "chocolate-cake"),
    ("cake without egg", "eggless-cake"),
    ("I have my own recipe for banana cake, how to bake it", "own-cake"),
    ("plum cake for christmas", "plum-cake"),
    ("what temperature for cake", "own-cake"),
    ("cake is not cooked in the middle", "cake-problems think"),
    ("my cake went down in the centre", "cake-problems"),
    ("What are CH1 to CH25?", "codes-ch"),
    ("what is the meaning of all these numbers CH IC bA", "codes-all codes-ch"),
    ("what is bA10", "bA10"),
    ("how do I use ch 5", "CH5"),
    ("see each ten", "CH10"),
    ("be a fourteen", "bA14 vanilla-cake"),
    ("what can i make with the bA codes", "list bA"),
    ("it beeped what to do now", "beeps"),
    ("it beeped, what now?", "beep CH1", PANEER),
    ("ok it is beeping", "beep bA14", CAKE),
    ("second beep came", "beep CH5", FISH),
    ("how to select the number", "choose-code"),
    ("heat rice", "reheat"),
    ("reheat sambar from fridge", "reheat"),
    ("how many minutes to heat one plate of food", "reheat"),
    ("chapati became hard after heating", "reheat think"),
    ("frozen chicken how to thaw", "defrost UC3"),
    ("Can I use steel plate", "dishes"),
    ("which bowl to use for heating", "dishes"),
    ("what is the round metal plate for", "racks"),
    ("how to use rotating rod for full chicken", "rod smoky-chicken CH2"),
    ("oven has bad smell and oil inside, clean", "cleaning"),
    ("microwave not turning on", "not-working"),
    ("fan is still running after cooking", "normal"),
    ("microwave is making loud noise", "normal"),
    ("water drops on the door", "normal"),
    ("glass plate is not turning", "normal"),
    ("can i use without glass tray", "normal"),
    ("can heart patient with pacemaker use it", "normal"),
    ("how to set the clock", "time"),
    ("can i cook fish curry in manchatti inside", "dishes"),
    ("biryani was outside all night can i heat it", "reheat"),
    ("how to reheat one slice of pizza", "reheat"),
    ("how long does the smoky paneer take", "smoky-paneer"),
    ("how many minutes for vanilla cake", "vanilla-cake"),
    ("what is smoked paprika", "smoky-paneer smoky-chicken charcoal-bowl think"),
    ("beef roast how to make", "no-code think"),
    ("baby milk bottle warming", "tea-milk"),
    ("L is showing on the screen", "not-working think"),
    ("smoke is coming from the oven!!", "smoke-fire"),
    ("difference between grill and convection", "modes"),
    ("fry papad", "popcorn-papad"),
    ("can i boil egg", "eggs"),
    ("omelette", "eggs CF1"),
    ("make tea for two", "tea-milk dd1"),
    ("boil milk", "tea-milk"),
    ("how to stop it", "time"),
    ("add 1 more minute", "time"),
    ("LG service number", "service"),
    ("cook potatoes and carrots", "vegetables-rice"),
    ("how to cook plain rice", "vegetables-rice"),
    ("chicken biryani", "rd1 rd3"),
    ("fish curry", "HP19 HP22 HP18 HP4"),
    ("fish fry", "dF12 CH5 CH12 HP4 think"),
    ("prawns", "CH21 HP20 IC21 Co16"),
    ("appam", "br3"),
    ("parippu vada", "dF7"),
    ("ulli vada", "dF14"),
    ("semiya payasam", "SC4"),
    ("garlic bread", "CF5"),
    ("make curd", "CU1"),
    ("puttu", "no-code"),
    ("kerala porotta", "no-code br2 br7"),
    ("what kerala dishes can i make", "kerala-dishes"),
    ("current went while baking cake", "mistakes"),
    ("I pressed START with the metal tawa inside. Is it a problem?", "mistakes"),
    ("i put the paneer inside before the beep", "mistakes", PANEER),
    ("can i double the paneer to 600 grams", "think", PANEER),
    ("I want to use 250 g of chicken in CH15, the dial shows only 200, 300 and 400. Which one?", "think"),
    ("How do I make frozen pizza from the shop?", "think"),
    ("Can I bake two cakes together, one on the high rack and one on the low rack?", "think"),
    ("how long does CH15 take", "think CH15 smoky-chicken"),
    ("CH10 or CH15, which is better for smoky chicken?", "think smoky-chicken"),
    ("Can I grill vegetables like in CH1 but without paneer?", "think"),
    ("can i use butter instead of oil", "think", CAKE),
    ("thank you", "chat"),
    ("good morning", "chat"),
    ("who won the cricket match", "chat"),
    ("പനീർ സ്മോക്കി ആയി എങ്ങനെ ഉണ്ടാക്കാം?", "smoky-paneer"),
    ("കേക്ക് ഉണ്ടാക്കുന്നത് എങ്ങനെ", "vanilla-cake"),
    ("ചോറ് ചൂടാക്കാൻ എത്ര മിനിറ്റ് വേണം", "reheat"),
    ("CH10 എന്താണ്?", "CH10"),
    ("br3 എങ്ങനെ ഉപയോഗിക്കും?", "br3"),
    ("bA കോഡുകൾ ഏതൊക്കെയാണ്?", "list bA"),
    ("CH1-ൽ ആദ്യത്തെ ബീപ്പ് കേൾക്കുമ്പോൾ ഞാൻ എന്തു ചെയ്യണം?", "beep CH1"),
    ("മീൻ കറി ഉണ്ടാക്കാൻ ഏത് കോഡ്?", "HP19 HP22 HP18 HP4"),
    ("കറന്റ് പോയി, കേക്ക് പകുതിയേ വെന്തുള്ളൂ", "mistakes cake-problems"),
    ("chicken smoky aayi engane undakkam", "smoky-chicken"),
    ("beep adichu, ini enthu cheyyanam", "beeps"),
    ("beep adichu, ini enthu cheyyanam", "beep bA14", CAKE),
]

# When OpenAI can't be reached, the app matches names instead: no AI, so this part is free to test.
offline = [(row[0], row[1].split()) for row in UNDERSTOOD if len(row) == 2 and row[1] not in ("chat", "think") and "list" not in row[1] and "beep " not in row[1]]
near = {question: [seen.get("ready") or seen["codes"][0]] if (seen := engine.quick_match(question)) else codes.find_codes(question)[:1] or engine.nearest(question)
        for question, _ in offline}
first = sum(near[question][:1] != [] and near[question][0] in wanted for question, wanted in offline)
offered = sum(bool(set(near[question]) & set(wanted)) for question, wanted in offline)
check(first >= 0.8 * len(offline) and offered >= 0.88 * len(offline), f"without OpenAI: only {first} right and {offered} offered, of {len(offline)}")
for question, wanted in {"paneer tikka": "smoky-paneer", "how to smoke chicken": "smoky-chicken", "bake cake": "vanilla-cake", "cake without egg": "eggless-cake", "can i boil egg": "eggs",
                         "heat rice": "reheat", "smoke is coming from the oven!!": "smoke-fire", "Can I use steel plate": "dishes", "it beeped what to do now": "beeps"}.items():
    check(near[question][:1] == [wanted], f"without OpenAI: {question!r} opens {near[question][:1]}, not {wanted}")
for language in ("en", "ml"):
    for question in ("paneer tikka", "how do I use ch 5", "make popcorn", "beep CH10"):
        saved = engine.offline_answer(question, language)
        check(saved and saved["answer"] and len(saved["next"]) == len(saved["labels"]) > 0, f"without OpenAI ({language}): {question!r} has no complete answer")


def goes_to(reading, *verdicts):
    """What the app opens if the AI reads a question like this, and then finds these paragraphs in each stored answer it looks at.
    The AI's replies are made up, so this costs nothing."""
    replies = iter([{"question": "", "kind": "other", "ready": "", "codes": [], "group": "", "weight": "", "next": [], "reply": "", **reading},
                    *({"general": "no", "says_it": "yes" if parts else "no", "parts": parts, "missing": ""} for parts in verdicts)])
    real, engine.ask = engine.ask, lambda *_, **__: next(replies)
    try:
        with contextlib.redirect_stdout(io.StringIO()):
            seen = engine.understand(reading["question"])
    finally:
        engine.ask = real
    return seen["kind"], seen["ready"] if seen["kind"] == "ready" else " ".join(seen["codes"]), seen["parts"]


how_long = next(number for number, (first, _) in enumerate(facts.parts("smoky-chicken"), 1) if "How long" in READY["smoky-chicken"]["text"].split("\n")[first])
card = {"question": "How long does CH15 take?", "kind": "card", "codes": ["CH15"]}
for reading, verdicts, wanted in (
    (card, [[1]], ("card", "CH15", [])),                                         # LG's recipe says it
    (card, [[], [how_long]], ("ready", "smoky-chicken", [how_long])),            # it doesn't, but our answer about that dish does
    (card, [[], []], ("other", "CH15", [])),                                     # neither does: think it through
    ({"question": "Is a loud hum bad?", "kind": "ready", "ready": "normal"}, [[]], ("other", "", [])),
    ({"question": "Is a loud hum bad?", "kind": "other", "ready": "normal"}, [[2]], ("ready", "normal", [2])),
    ({"question": "Is CH10 or CH15 better?", "kind": "ready", "ready": "smoky-chicken", "codes": ["CH10", "CH15"]}, [[2]], ("other", "CH10 CH15", [])),
    ({"question": "Is a loud hum bad?", "kind": "ready", "ready": "no such answer"}, [], ("other", "", [])),
):
    got = goes_to(reading, *verdicts)
    check(got == wanted, f"{reading['question']!r}, read as {reading['kind']} {verdicts}: opens {got}, not {wanted}")


# ------------------------------------------------------------
# 2a. Cooking one step at a time: nothing lost, nothing out of order, and the right thing to wait for
# ------------------------------------------------------------

def words_of(text):
    return re.sub(r"(?m)^\d+\. |[\s*]", "", text)


NO_STEPS = {"CC8", "CC9", "CF9", "UC2", "UC3", "UC4", "UC5"}      # too short to cut up, or not one recipe
for name in [*READY, *codes.BY_CODE]:
    for version in cook.recipe(name):
        if name in codes.BY_CODE:      # the Malayalam is made from this, so it must give the same screens
            of = lambda text: [[(s["english"], s["wait"]) for s in guide["steps"]] for guide in cook.guides(text, names=[name])]  # noqa: E731
            check(of(version["english"]) == of(cook.cut_up(version["english"])), f"{name}: other screens after cut_up")
        for shown in filter(None, (version["english"], version["malayalam"])):
            found = cook.guides(version["english"], shown, [name])
            check(name in READY or bool(found) == (name not in NO_STEPS), f"{name}: has {len(found)} recipes to show step by step")
            for block in shown.split("\n\n") if found else []:
                screens = " ".join("\n".join([guide["title"], *guide["before"], *(f"{s['section']} {s['text'].split(chr(10) * 2)[0]}" for s in guide["steps"]), *guide["after"]]) for guide in found)
                steps = [step for step in block.split("\n") if re.match(r"\d+\. ", step)] or [block]
                lost = [step for step in steps if words_of(step).strip(".:") not in words_of(screens) and block not in ("---", "**Steps**") and step.strip("*. :") not in ("Cook", "പാചകം ചെയ്യുക")]
                heading = cook._heading(block, 1) and len(found) == 1
                check(not lost or heading, f"{name}: step by step loses {lost[:1]}")
            for guide in found:
                together = words_of("".join(s["text"].split("\n\n")[0] for s in guide["steps"]))
                check(together in words_of(shown) or len(found) > 1 or name in ("vanilla-cake", "chocolate-cake", "eggless-cake"), f"{name}: the steps are in another order")
                for step, after in zip(guide["steps"], [*guide["steps"][1:], None]):
                    begins = after["english"][:70] if after else ""
                    check(step["wait"] != "beep" or re.search(r"(?i)beep", begins), f"{name}: waits for a beep before {begins!r}")
                    check(not re.search(r"\*\*It beeps", begins) or step["wait"] == "beep", f"{name}: does not wait for the beep before {begins!r}")
                    check(len(step["text"].split()) <= 110, f"{name}: a step too long for one screen, {len(step['text'].split())} words")
            check(shown is not version["malayalam"] or all(MALAYALAM.search(s["text"]) for guide in found for s in guide["steps"]), f"{name}: a step in English among the Malayalam ones")
WAITS = {"smoky-paneer": "next next beep beep end next", "vanilla-cake": "next next next next next next beep next end next next", "smoky-chicken": "next next next next next next beep end next",
         "chocolate-cake": "next next next next next next next beep next end next next", "eggless-cake": "next next next next next next beep end next",
         "plum-cake": "next next next next beep next next end", "own-cake": "next next next next beep next next end", "CH1": None, "CH15": None, "CH10": None}
for name, wanted in WAITS.items():
    got = " ".join(step["wait"] for step in cook.guides(cook.recipe(name)[0]["english"], names=[name])[0]["steps"])
    if wanted:
        check(got == wanted, f"{name}: waits for {got}")
    else:
        check(got.count("beep") == len(codes.beeps(codes.BY_CODE[name][0])) and "end" in got, f"{name}: waits for {got}")
paneer = cook.guides(cook.recipe("smoky-paneer")[0]["english"])[0]["steps"]
got = [cook.after_a_beep(paneer, number) for number in range(8)]
check(got == [(None, None), (None, None), (None, None), (4, None), (5, 4), (6, 5), (None, None), (None, None)], f"it beeped while making paneer: {got}")
written = "**Yes.**\n\n**How do I start it?**\n1. Put it in.\n2. Press **START**.\n3. At the first beep, turn it.\n4. Press **START**.\n5. At the final chime, the screen says End.\n\n**Still raw?**\n1. Press **Grill/Combi.** once.\n2. Press **START**."
found = cook.guides(written + "\n\nDone.")
got = [[step["wait"] for step in guide["steps"]] for guide in found]
check(got == [["next", "beep", "next", "end", "next"]], f"an answer by the AI: waits for {got}")
check(all(words in "\n".join(found[0]["after"]) for words in ("Still raw?", "Grill/Combi.", "Done.")), "the help for raw food is lost after the steps")
help_only = "**Choose CH10 for ginger. Choose CH15 for barbecue sauce.**\n\n**{}**\n\n1. Press **STOP/CLEAR**.\n2. Press **Grill/Combi.** once.\n3. Set 2 minutes.\n4. Press **START**.\n5. Check again."
check(not cook.guides(help_only.format("Still not cooked through?")), "help for food that is still raw is shown as if it were the recipe")
check(len(cook.guides(help_only.format("How do I heat it?"))) == 1, "steps below 'How do I heat it?' don't open")
check(not cook.guides(facts.answer_text("smoke-fire"), names=["smoke-fire"]), "smoke and fire must never be cut into steps")

# ------------------------------------------------------------
# 2b. The AI's helpers, with made-up replies: stand-in, daily limit, second reading, photo, WhatsApp, messages
# ------------------------------------------------------------

def with_models(replies, work):
    """Runs `work` with made-up models: replies(model name, request) returns the JSON or raises an error. Returns (its result or error, the models asked)."""
    asked = []

    class Made:
        chat = completions = property(lambda self: self)

        def with_options(self, **_):
            return self

        def create(self, **request):
            asked.append(request["model"])
            text = json.dumps(replies(request["model"], request))
            usage = SimpleNamespace(prompt_tokens=1_000, completion_tokens=100, prompt_tokens_details=SimpleNamespace(cached_tokens=0))
            return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=text))], usage=usage)

    real, engine.client = engine.client, Made()
    engine._resting.clear()
    try:
        with contextlib.redirect_stdout(io.StringIO()):
            return work(), asked
    except Exception as error:
        return error, asked
    finally:
        engine.client = real
        engine._resting.clear()
        engine._costs.clear()


def broken(kind, status, text):
    return kind(text, response=httpx.Response(status, request=httpx.Request("POST", "https://example.com")), body=None)


def small_model_fails(error):
    def replies(model, request):
        if model == engine.SMALL_MODEL:
            raise error
        return {"there": "yes"}
    return replies


hello = lambda: engine.ask(engine.SMALL_MODEL, "", "", {"there": ("yes", "no")})  # noqa: E731
check(all(m in engine.PRICES and m in engine.STAND_IN and engine.STAND_IN[m] != m for m in (engine.SMALL_MODEL, engine.ANSWER_MODEL, engine.STRONG_MODEL, engine.TRANSLATION_MODEL)), "a model without a price or a stand-in")
got, asked = with_models(small_model_fails(broken(openai.NotFoundError, 404, "switched off")), lambda: (hello(), hello())[1])
check(got == {"there": "yes"} and asked == [engine.SMALL_MODEL] + 2 * [engine.STAND_IN[engine.SMALL_MODEL]], f"a model that was switched off: {got}, asked {asked}")
got, asked = with_models(small_model_fails(openai.APITimeoutError(httpx.Request("POST", "https://example.com"))), hello)
check(got == {"there": "yes"}, f"a model that doesn't answer: {got}, asked {asked}")
for error in (broken(openai.RateLimitError, 429, "insufficient_quota"), broken(openai.AuthenticationError, 401, "wrong key")):
    got, asked = with_models(small_model_fails(error), hello)
    check(got is error and len(asked) == 1, f"{error}: asked {asked}")


def after_spending(dollars, work):
    def spend_first():
        engine._costs.append((engine._today(), dollars))
        return work()
    return with_models(lambda *_: {"there": "yes"}, spend_first)


longer = lambda: engine.think_it_through({"question": "", "codes": [], "ready": "", "next": []}, (None, None, None))  # noqa: E731
check(after_spending(engine.DAILY_LIMIT * 1.1, hello)[0] == {"there": "yes"}, "at the daily limit, questions must still be read, so that the stored answers open")
check(isinstance(after_spending(engine.DAILY_LIMIT * 1.1, longer)[0], engine.DailyLimit), "the daily limit doesn't stop new answers")
check(isinstance(after_spending(engine.DAILY_LIMIT * 2.1, hello)[0], engine.DailyLimit), "twice the daily limit doesn't stop everything")

reading = {"question": "How do I heat rice?", "kind": "ready", "ready": "reheat", "codes": [], "group": "", "weight": "", "next": [], "reply": ""}
miss = [{"question": "How do I heat rice?", "answer": "...", "opened": ["reheat"]}]
got, asked = with_models(lambda *_: reading, lambda: engine.understand("How do I reheat food?", missed=miss))
check(got["kind"] == "other" and asked == [engine.STRONG_MODEL], f"'This is not what I asked' opens the same answer again: {got}, asked {asked}")
got, asked = with_models(lambda model, _: {**reading, "ready": "defrost"} if model == engine.STRONG_MODEL else {"general": "yes", "says_it": "yes", "parts": [1], "missing": ""},
                         lambda: engine.understand("how to heat ice chicken", missed=miss))
check((got["kind"], got["ready"]) == ("ready", "defrost"), f"'This is not what I asked' can't open another stored answer: {got}")

seen_talk = []
other = {**reading, "kind": "other", "ready": ""}
for question in ("CH10 or CH15?", "and CH10?"):
    with_models(lambda _, request: seen_talk.append("bake a cake" in str(request["messages"][-1])) or other, lambda: engine.understand(question, [{"role": "user", "content": "How do I bake a cake?"}]))  # noqa: B023
check(seen_talk[0] is False and True in seen_talk, f"the earlier conversation goes to the AI: {seen_talk}")

taken = io.BytesIO()
picture = Image.new("RGB", (4000, 3000), "white")
exif = Image.Exif()
exif[0x8825] = {1: "N", 2: (9.0, 30.0, 0.0)}        # where it was taken
picture.save(taken, "JPEG", exif=exif)
small = Image.open(io.BytesIO(engine._smaller(io.BytesIO(taken.getvalue()))))
check(max(small.size) == engine.PHOTO_SIZE and not small.getexif(), f"a photo keeps {dict(small.getexif())} and is {small.size}")
check(engine.photo_to_show(io.BytesIO(taken.getvalue())).startswith("data:image/jpeg;base64,") and engine.photo_to_show(io.BytesIO(b"no picture")) is None, "the small copy of a photo is wrong")
for asks, wanted in (("cooked", r"check that chicken is cooked right through"), ("dish", r"how do I test it"), ("other", r"^What is Pr-H\?$")):
    got, asked = with_models(lambda *_: {"clear": "yes", "sees": "x", "asks": asks, "thing": "chicken", "question": "What is Pr-H?"}, lambda: engine.read_photo(io.BytesIO(taken.getvalue())))
    check(re.search(wanted, got["question"]), f"a photo ({asks}) asks {got}")

text = share.whatsapp_text("Q", "### CH1: Tikka\n\n**Use *it***\n\n| From | Set |\n|---|---|\n| Rice | **2** |")
check("*CH1: Tikka*" in text and "Rice: *2*" in text and "|" not in text and "#" not in text, f"WhatsApp shows {text!r}")
check(max(len(share.whatsapp_link("Q", facts.answer_text(name, language))) for name in READY for language in ("en", "ml")) < 30_000, "an answer is too long for WhatsApp")
days = [entry["date"] for entry in news.NEWS]
check(days == sorted(set(days), reverse=True), f"news.json: newest first, and one entry a day: {days}")
for entry in news.NEWS:
    check(date.fromisoformat(entry["date"]).isoformat() == entry["date"], f"news.json: {entry['date']} is not a date like 2026-12-24")
    check(1 <= len(entry["en"]) == len(entry["ml"]) <= 4, f"news.json, {entry['date']}: 1 to 4 lines, as many in Malayalam as in English")
    check(all(len(line.split()) <= 20 for line in entry["en"] + entry["ml"]), f"news.json, {entry['date']}: a line with more than 20 words")
    check(all(line.count("**") % 2 == 0 for line in entry["en"] + entry["ml"]), f"news.json, {entry['date']}: bold text that will not show properly")
    check(all(re.search(r"[\u0d00-\u0d7f]", line) for line in entry["ml"]), f"news.json, {entry['date']}: a line that isn't in Malayalam")
made_up = [{"date": day, "en": [day], "ml": [day]} for day in ("2026-03-31", "2026-03-20", "2026-01-01")]
check([entry["lines"] for entry in news.recent("en", date(2026, 4, 1), made_up)] == [["2026-03-31"], ["2026-03-20"]], "missed news doesn't come together, newest first, or old news comes back")
check(not news.recent("ml", date(2026, 5, 1), made_up), "news older than 30 days is still shown")

check(diary.when_and_where("Asia/Kolkata", "Mozilla/5.0 (Linux; Android 14)", 0) == "5:30 am in India, Android phone", "the wake-up message is wrong")
check(diary.when_and_where(None, "", 0) == "5:30 am India time, another device" == diary.when_and_where("Nowhere/Town", "", 0), "without a time zone, the wake-up message fails")


def route(question, history):
    seen = engine.understand(question, [{"role": role, "content": text} for role, text in history])
    kind = seen["kind"]
    if kind == "ready":
        return [seen["ready"]]
    if kind == "card":        # bA14 on its own opens the ready answer about vanilla cake
        return [engine.BETTER_THAN_CARD.get(seen["codes"][0], "")] + seen["codes"] if len(seen["codes"]) == 1 else seen["codes"]
    if kind in ("beep", "list"):
        return [f"{kind} {seen['codes'][0] if kind == 'beep' else seen['group']}"]
    return ["think" if kind == "other" else kind]


def misread(row):
    question, wanted, history = (*row, [])[:3]
    options = [wanted] if re.match(r"(beep|list) ", wanted) else wanted.split()
    try:
        got = route(question, history)
    except Exception as error:
        got = [f"{type(error).__name__}: {error}"]
    return None if set(got[:3]) & set(options) else f"{question!r}: wanted {wanted}, got {' '.join(got)}"


def slips(test, row):
    """The AI slips once in a while. So a question that goes wrong is asked twice more."""
    found = [test(row)]
    if found[0]:
        found += [test(row), test(row)]
    return [slip for slip in found if slip]


# ------------------------------------------------------------
# 2c. Straight to the point: what the first lines of the answer must say, so that nobody
#     has to search for it, or takes the beginning of a longer answer for theirs
# ------------------------------------------------------------
TOP = 260       # letters
STRAIGHT = [
    ("baby milk bottle warming", r"baby.*Never in the microwave"),
    ("biryani was outside all night can i heat it", r"Throw it away"),
    ("fish curry was outside whole night", r"safer not to eat|Throw it away|2 hours"),
    ("can heart patient with pacemaker use it", r"ask their doctor"),
    ("chicken tikka still pink inside", r"still pink inside.*Grill/Combi"),
    ("i pressed start with steel rack inside", r"STOP/CLEAR.*at once"),
    ("there is fire inside what to do", r"^\*\*Switch it off at the wall now"),
    ("smoke coming when using grill", r"^\*\*Switch it off at the wall now"),
    ("can i use without glass tray", r"Never use it without the glass tray|always stay inside"),
    ("door is not closing properly", r"Stop using it|[Dd]o not use it|[Dd]on't use it"),
    ("can we deep fry in it", r"[Nn]ever"),
    ("boiled egg how to warm", r"cut it in half|[Nn]ever"),
    ("took cake out at first beep what to do now", r"isn't baked yet"),
    ("power went while cake was baking", r"power went off"),
    ("i did not hear the beep", r"wait(s|ing) for you"),
    ("cake still wet in middle", r"wet in the middle|too early"),
    ("top of plum cake is dark", r"dark"),
    ("how long does the smoky paneer take", r"How long does it take"),
    ("how many minutes for vanilla cake", r"How long does it take|minutes"),
    ("i dont have barbecue sauce for the chicken", r"barbecue sauce"),
    ("is there any smoking function in this", r"no smoking function"),
    ("can i cook in manchatti", r"clay pot"),
    ("how to make puttu", r"LG has no code for"),
    ("karimeen pollichathu", r"LG has no code for"),
    ("chapati became hard how to heat", r"Chapati or bread"),
    ("how to heat one vada", r"One small thing"),
    ("how many days can i keep curry in fridge", r"2 days"),
    ("thaw 300 g chicken", r"Less than 500 g|360"),
    ("screen shows L", r"[Cc]hild lock"),
    ("fan is still running after cooking", r"fan"),
    ("how to set the clock", r"clock"),
    ("papad became soft", r"UC4"),
    ("why keep glass of water inside", r"glass of water"),
    ("can i open the door while cake is baking", r"three quarters"),
    ("how to boil 1 litre milk", r"PS1"),
    ("how to keep food hot for some time", r"UC1"),
    ("inside smells of fish", r"bad smell"),
    ("CH15 how long will it take", r"How long does it take|screen counts down"),
    ("no place outside to use charcoal", r"[Nn]o place outdoors|Outdoors only"),
    ("top of cake is brown but inside is not cooked", r"wet in the middle|too early"),
    ("കുഞ്ഞിന്റെ പാൽക്കുപ്പി മൈക്രോവേവിൽ ചൂടാക്കാമോ", r"baby.*Never in the microwave"),
    # and these must not be cut short
    ("bake cake", r"bA14", "whole"),
    ("how to smoke chicken", r"CH15", "whole"),
    ("paneer tikka", r"CH1", "whole"),
    ("cake without eggs", r"bA1", "whole"),
    ("how to bake my own cake", r"Conv\.", "whole"),
    ("last time it filled with smoke and the paneer was very good, now nothing", r"no smoking function", "whole"),
]


def beside_the_point(row):
    question, wanted, *whole = row
    try:
        seen = engine.understand(question)
        answer = engine.checked_answer(seen)
    except Exception as error:
        return f"{question!r}: {type(error).__name__}: {error}"
    if not answer:      # it gets thought through: slower, but always about the question
        return None
    top = re.sub(r"\s+", " ", answer["answer"])[:TOP]
    if whole and seen["parts"]:
        return f"{question!r}: cut short to the parts {seen['parts']}"
    return None if re.search(wanted, top) else f"{question!r}: begins with {top[:120]!r}"


# ------------------------------------------------------------
# 3. Thinking: questions no stored answer covers, with what the answer must and must not say
# ------------------------------------------------------------

THINK = [
    ("Can I grill vegetables like in CH1 but without paneer?", ["CH1", "beep", r"empty (LG )?tawa"], [], []),
    ("Can I make 1 kg of paneer at once with this code?", ["300 g|0.3 kg", "batch"], [], PANEER),
    ("What is the difference between CH10 and CH15?", ["CH10", "CH15", "ginger|pepper", "barbecue|chilli flakes"], [], []),
    ("I want to use 250 g of chicken in CH15, the dial shows only 200, 300 and 400. Which one?", ["300|0.3"], [], []),
    ("My husband has diabetes and high blood pressure. Which codes are good for him?", ["HH|Healthy"], [], []),
    ("How do I make frozen pizza from the shop?", ["220", "low rack|LOW rack"], [], []),
    ("Can I bake two cakes together, one on the high rack and one on the low rack?", ["low rack|one at a time|don't|no"], [], []),
    ("How long does CH15 take?", ["screen|time"], [], []),
]


def think(row):
    question, must, never, history = row
    started = time.time()
    try:
        result = engine.answer_question(question, INDEX[2], INDEX[0], INDEX[1], history=[{"role": r, "content": t} for r, t in history])
    except Exception as error:
        return question, f"{type(error).__name__}: {error}", 0, [f"{question!r}: {error}"]
    text, wrong = result["answer"], []
    wrong += [f"{question!r}: does not say {p}" for p in must if not re.search(p, text, re.I)]
    wrong += [f"{question!r}: says {p}" for p in never if re.search(p, text, re.I)]
    wrong += [f"{question!r}: could not be confirmed"] if "couldn't be sure" in text else []
    wrong += [f"{question!r}: too long, {len(text.split())} words"] if len(text.split()) > 400 and "malayalam" not in result and not text.startswith("###") else []      # LG's own recipes may be long
    wrong += [f"{question!r}: no sources"] if not result["sources"] else []
    return question, text, time.time() - started, wrong


if "--free" not in sys.argv:
    try:
        for _ in range(3):      # with no credit left, a call still slips through now and then
            engine.ask(engine.SMALL_MODEL, "Answer yes.", "Are you there?", {"there": ("yes", "no")})
    except Exception as error:
        sys.exit(f"The free checks {'found problems' if problems else 'passed'}. The paid ones were not run, because OpenAI refused: {error}")
    INDEX = engine.load_or_build_index()
    if "--think" not in sys.argv:
        with ThreadPoolExecutor(14) as pool:
            found = list(pool.map(lambda job: slips(*job), [(misread, row) for row in UNDERSTOOD] + [(beside_the_point, row) for row in STRAIGHT]))
        wrong = [slip[0] for slip in found if len(slip) > 1]
        problems += wrong
        print(f"{len(UNDERSTOOD)} questions read, and {len(STRAIGHT)} first lines: {len(wrong)} wrong")
        print("".join(f"Wrong only once in three times, so not counted: {slip[0]}\n" for slip in found if len(slip) == 1), end="")
    if "--routes" not in sys.argv:
        with ThreadPoolExecutor(10) as pool:
            for question, text, seconds, wrong in pool.map(think, THINK):
                problems += wrong
                print(f"{seconds:4.0f} s  {question}")
                if "--show" in sys.argv or wrong:
                    print(f"\n{text}\n")

print(f"{len(READY)} ready answers, {len(facts.FACTS)} facts")
print("\n".join(["PROBLEMS:", *problems]) if problems else "All checks passed.")
sys.exit(bool(problems))
