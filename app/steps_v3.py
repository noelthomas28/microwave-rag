"""
The step-by-step screen of streamlit_app_v3.py: one step at a time, in big letters. What the steps are is decided in cook.py.

Where they are is kept in the web address (?cook=CH5&step=3), so a phone that was locked, or a page that loads again,
opens at the same step. While they ask something in the chat, the recipe waits ("aside").
"""

import hashlib
import re
import time

import streamlit as st
import streamlit.components.v1 as components

import codes
import cook
import facts
from rag_engine import in_malayalam
from read_aloud import read_aloud_button
from screen_text import TEXT

PLACE = ("cook", "step", "rod", "weight", "part", "at")      # what the web address keeps. "at" is the time of the last step
TOO_OLD = 12 * 60 * 60      # seconds. An older recipe in the address is from another day (a shortcut saved while cooking, say)
_written = {}       # answers that the AI wrote, so that their steps can be opened again while the app is awake

STYLE = """
<style>
.st-key-step_card { background: var(--surface, rgba(128,128,128,.08)); border-radius: 24px; padding: 1.4rem 1.3rem; }
.st-key-step_card [data-testid="stMarkdownContainer"] p, .st-key-step_card [data-testid="stMarkdownContainer"] li { font-size: 1.55rem; line-height: 1.5; }
.st-key-step_card [data-testid="stMarkdownContainer"] :is(td, th) { font-size: 1.25rem; }
.step-bar { margin-bottom: 1rem; }
.st-key-step_main button { min-height: 4.2rem; }
.st-key-step_main button p { font-size: 1.4rem; font-weight: 700; }
.st-key-step_choice button { min-height: 3.4rem; }
.st-key-step_choice button p { font-size: 1.25rem; }
.step-title { font-size: 1.05rem; opacity: .75; }
.step-count { font-size: 1.35rem; font-weight: 700; margin: .1rem 0 .4rem; }
.step-bar { height: 10px; border-radius: 9px; background: rgba(128,128,128,.25); overflow: hidden; }
.step-bar div { height: 100%; background: #f97316; }
</style>
"""


def recipe_name(result):
    """The name under which the steps of this answer can be opened, or None if it has no steps."""
    english, opened = result.get("english") or result["answer"], result.get("opened") or []
    if len(opened) == 1 and cook.recipe(opened[0]):
        return opened[0] if cook.guides(cook.recipe(opened[0])[0]["english"], names=opened) else None
    if opened or not cook.guides(english):
        return None
    name = "a" + hashlib.sha256(english.encode()).hexdigest()[:10]
    if len(_written) >= 200:
        _written.pop(next(iter(_written)))
    _written[name] = {"rod": None, "weight": None, "english": english, "malayalam": result["answer"] if result.get("english") else None,
                      "title": result.get("read_as") or result.get("question") or ""}
    return name


def current():
    """What they are cooking, from this visit or from the web address. None if nothing."""
    if "cooking" not in st.session_state:
        kept = {key: st.query_params.get(key) for key in PLACE}
        st.session_state.cooking = None
        number = lambda text: int(text) if text and text.isdigit() else 0  # noqa: E731
        if kept["at"] and time.time() - number(kept["at"]) > TOO_OLD:
            _keep(None)
        elif kept["cook"] and _versions(kept["cook"]):
            st.session_state.cooking = {"name": kept["cook"], "step": number(kept["step"]), "part": int(kept["part"]) if (kept["part"] or "").isdigit() else None,
                                        "rod": {"yes": True, "no": False}.get(kept["rod"]), "weight": kept["weight"], "aside": False}
    return st.session_state.cooking


def _keep(cooking):
    st.session_state.cooking = cooking
    values = {} if not cooking else {"cook": cooking["name"], "step": str(cooking["step"]), "rod": {True: "yes", False: "no"}.get(cooking["rod"]),
                                     "weight": cooking["weight"], "part": None if cooking["part"] is None else str(cooking["part"]), "at": str(int(time.time()))}
    for key in PLACE:
        if values.get(key):
            st.query_params[key] = values[key]
        elif key in st.query_params:
            del st.query_params[key]


def begin(name):
    translated = st.session_state.get("translated_cards", {})
    st.session_state.translated_cards = {english: shown for english, shown in translated.items() if not _still_english(english, shown)}
    _keep({"name": name, "step": 0, "rod": None, "weight": None, "part": None, "aside": False})
    st.session_state.read_this_step = True


def close():
    _keep(None)


def _change(**what):
    _keep({**current(), **what})
    st.session_state.read_this_step = True


def _versions(name):
    return [_written[name]] if name in _written else cook.recipe(name)


def _version(cooking):
    """The version they have chosen, or None while something still has to be chosen."""
    left = [v for v in _versions(cooking["name"]) if cooking["rod"] in (None, v["rod"]) and cooking["weight"] in (None, v["weight"])]
    return left[0] if len(left) == 1 else None


def _title(name, language):
    if name in _written:
        return _written[name]["title"]
    if name in facts.ANSWERS["en"]:
        return facts.question_label(facts.ANSWERS["en"][name]["title"], language)
    dishes = {record["plain"] for record in codes.versions(name)}      # a code that depends on the rotating rod makes two different dishes
    return f"{name}: {codes.in_language(dishes.pop(), language)}" if len(dishes) == 1 else name


def _still_english(english, shown):
    """Did a part stay in English, because OpenAI is down or the daily limit is reached?"""
    return any(len(block.split()) > 3 and block in shown.split("\n\n") for block in english.split("\n\n"))


def _guide(cooking, language, say):
    """The screens of what they chose, or None while something still has to be chosen."""
    version = _version(cooking)
    if not version:
        return None
    english, shown = version["english"], version["malayalam"] if language == "ml" else None
    if language == "ml" and not shown:
        english = cook.cut_up(english) if english.startswith("### ") else english
        translated = st.session_state.setdefault("translated_cards", {})
        if english not in translated:
            with st.spinner(say("translate")):
                translated[english] = in_malayalam({"answer": english, "next": []})["answer"]
        shown = translated[english]
        if _still_english(english, shown):
            st.info(say("cook_in_english"))
    found = cook.guides(english, shown, [cooking["name"]])
    if len(found) == 1:
        return found[0]
    return found[cooking["part"]] if cooking["part"] is not None and cooking["part"] < len(found) else None


def where_they_are(question, language, say):
    """For the AI, in English: what they are cooking and at which step. "" if they aren't cooking, or ask about another code."""
    cooking = current()
    guide = cooking and _guide(cooking, language, say)
    if not guide or set(codes.find_codes(question)) - set(codes.find_codes(f"{cooking['name']} {_versions(cooking['name'])[0]['english']}")):
        return ""
    name, step = cooking["name"], min(cooking["step"], len(guide["steps"]))
    what = _title(name, "en")
    amount = f", {cooking['weight']}" if cooking["weight"] else ""
    if not step:
        return f"(They are getting ready to cook this: {what}{amount}. They have not started yet.)"
    return f"(They are cooking this right now: {what}{amount}. They are at step {step} of {len(guide['steps'])}, which says: {guide['steps'][step - 1]['english']} What they ask next may be about something quite different. Bring this recipe into it only if they ask about it.)"


def what_now(result, question, language, say):
    """It beeped while they were cooking: the answer begins with their own next step, not only with what beeps mean."""
    cooking = current()
    guide = cooking and _guide(cooking, language, say)
    opened = result.get("opened") or []
    if not guide or len(opened) != 1:
        return result
    steps, number = guide["steps"], cooking["step"]
    in_general = opened == ["beeps"]
    about_this = opened[0] == cooking["name"] or any(re.search(rf"\b{re.escape(opened[0])}\b", step["english"]) for step in steps)
    if not in_general and not (about_this and re.search("(?i)beep|ബീപ്പ", question)):
        return result
    now, first = cook.after_a_beep(steps, number)
    if not now:
        return result

    def words(kind, say):
        text = "text" if kind == language else "english"
        end = steps[number - 1]["wait"] == "end" and now != number
        lines = [say("beep_end" if end else "beep_done" if first else "beep_now").format(step=now, done=number), steps[now - 1][text]]
        if first:
            lines += [say("beep_first").format(step=first), steps[first - 1][text]]
        return "\n\n".join(lines)

    # what beeps mean in general stays below it. The beeps of this code would only say the same again
    below = f"\n\n---\n\n{result['answer']}" if in_general else ""
    changed = {**result, "answer": words(language, say) + below, "in_the_recipe": True}
    if language != "en":
        changed["english"] = words("en", lambda key: TEXT[key][0]) + (f"\n\n---\n\n{result.get('english') or result['answer']}" if in_general else "")
    return changed


def return_label(say):
    step = current()["step"]
    return say("cook_return").format(step=step) if step else say("cook_return_ready")


def keep_screen_on():
    """Phones switch the screen off after a minute. This asks them not to, while a recipe is open. An old phone just ignores it."""
    components.html(
        """
        <script>
        let page = window;
        try { if (window.parent.navigator) page = window.parent; } catch (e) {}
        let lock = null, open = true;
        async function ask() {
            if (!open || lock || page.document.visibilityState !== "visible" || !page.navigator.wakeLock) return;
            try { lock = await page.navigator.wakeLock.request("screen"); lock.addEventListener("release", () => { lock = null; }); } catch (e) {}
            if (!open && lock) lock.release();
        }
        page.document.addEventListener("visibilitychange", ask);   // the phone takes it back when they look at another app
        page.document.addEventListener("click", ask);
        window.addEventListener("pagehide", () => {
            open = false;
            page.document.removeEventListener("visibilitychange", ask);
            page.document.removeEventListener("click", ask);
            if (lock) lock.release();
        });
        ask();
        </script>
        """,
        height=0,
    )


def show(language, say):
    """The whole screen: what to choose, then what to get ready, each step, and the end."""
    cooking = current()
    name = cooking["name"]
    st.html(STYLE)
    with st.container(key="step_top"):
        st.markdown(f'<div class="step-title">{_title(name, language)}</div>', unsafe_allow_html=True)
    keep_screen_on()

    guide = _guide(cooking, language, say)
    if not guide:
        _choose(cooking, language, say)
        st.button(say("cook_close"), type="tertiary", width="stretch", key="step_close", on_click=close)
        return

    steps, number = guide["steps"], min(cooking["step"], len(guide["steps"]) + 1)
    last = number > len(steps)
    heading = say("cook_ready") if not number else say("cook_done") if last else say("cook_step").format(step=number, steps=len(steps))
    st.markdown(f'<div class="step-count">{heading}</div><div class="step-bar"><div style="width:{100 * number / (len(steps) + 1):.0f}%"></div></div>', unsafe_allow_html=True)

    if number == 0:
        st.markdown("\n\n".join(guide["before"]))
        button = say("cook_start")
        read = "\n\n".join(guide["before"])
    elif last:
        st.markdown(say("cook_enjoy"))
        st.markdown("\n\n".join(guide["after"]))
        button, read = None, ""
    else:
        step = steps[number - 1]
        with st.container(key="step_card"):
            if step["section"] and (len({s["section"] for s in steps}) > 1):
                st.caption(step["section"])
            st.markdown(step["text"])
        button = say({"next": "cook_last" if number == len(steps) else "cook_next", "beep": "cook_beep", "end": "cook_end"}[step["wait"]])
        read = step["text"]
        if step["wait"] != "next":
            wait = say(f"cook_wait_{step['wait']}")
            st.markdown(wait)
            read += "\n\n" + wait

    if button:
        with st.container(key="step_main"):
            st.button(button, type="primary", width="stretch", key="step_next", on_click=_change, kwargs={"step": number + 1})
    aloud = st.session_state.get("read_steps", st.session_state.get("read_aloud", True))
    if read:
        read_aloud_button(read, lang=language, autoplay=aloud and 0 < number and st.session_state.get("read_this_step", False))
    st.session_state.read_this_step = False
    if number:
        st.button(say("cook_back"), width="stretch", key="step_back", on_click=_change, kwargs={"step": number - 1})
    if 0 < number and not last:
        with st.expander(say("cook_need")):
            st.markdown("\n\n".join(guide["before"]))
        if guide["after"]:
            with st.expander(say("cook_help")):
                st.markdown("\n\n".join(guide["after"]))
    st.toggle(say("cook_read"), value=aloud, key="read_steps")
    st.button(say("cook_close"), type="tertiary", width="stretch", key="step_close", on_click=close)


def _choose(cooking, language, say):
    versions = [v for v in _versions(cooking["name"]) if cooking["rod"] in (None, v["rod"])]
    with st.container(key="step_choice"):
        if len({v["rod"] for v in versions}) > 1:
            st.markdown(f"### {say('cook_rod')}")
            st.button(say("cook_rod_yes"), width="stretch", key="rod_yes", on_click=_change, kwargs={"rod": True})
            st.button(say("cook_rod_no"), width="stretch", key="rod_no", on_click=_change, kwargs={"rod": False})
        elif len(versions) > 1 and not _version(cooking):
            st.markdown(f"### {say('cook_weight' if versions[0]['weight'].endswith('kg') else 'cook_amount')}")
            for version in versions:
                grams = f" ({float(version['weight'][:-3]) * 1000:g} g)" if version["weight"].endswith("kg") else ""
                st.button(version["weight"] + grams, width="stretch", key=f"weight_{version['weight']}", on_click=_change, kwargs={"weight": version["weight"]})
            if versions[0]["weight"].endswith("kg"):
                st.markdown(say("cook_between"))
        else:
            st.markdown(f"### {say('cook_which')}")
            version = _version(cooking)
            shown = version["malayalam"] if language == "ml" else None
            for i, guide in enumerate(cook.guides(version["english"], shown, [cooking["name"]])):
                st.button(guide["title"], width="stretch", key=f"part_{i}", on_click=_change, kwargs={"part": i})
