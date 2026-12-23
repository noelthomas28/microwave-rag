import random
from io import BytesIO

import streamlit as st
import streamlit.components.v1 as components
from openai import APIConnectionError, AuthenticationError, RateLimitError

import codes
import diary
import facts
import news
import steps_v3 as steps
from rag_engine import (
    DailyLimit,
    answer_photo,
    answer_question,
    as_buttons,
    get_secret,
    load_or_build_index,
    nearest,
    offline_answer,
    photo_to_show,
    transcribe_audio,
)
from read_aloud import read_aloud_button
from screen_text import TEXT
from share import whatsapp_link
from theme_v3 import inject_theme_v2
from effects_v3 import inject_cursor_effects, inject_scroll_reveal, show_news

st.set_page_config(
    page_title="Ask Your Microwave",
    page_icon="🍽️",
    layout="centered",
    initial_sidebar_state="auto",  # open on a computer; closed on a phone, where it covers the page
)

# Tells Noel's phone that the app woke up, and when it goes back to sleep. Only if NTFY_TOPIC is set.
diary.visit(get_secret("NTFY_TOPIC"), st.context.timezone, st.context.headers.get("User-Agent") or "")

# -----------------------------
# Optional PIN gate (set APP_PIN as a secret/env var to enable)
# -----------------------------
APP_PIN = get_secret("APP_PIN")

if APP_PIN and not st.session_state.get("authenticated"):
    st.title("🔒 Ask Your Microwave")
    st.caption("Enter the family PIN to continue.")
    with st.form("pin_form", border=False):
        pin_attempt = st.text_input("PIN", type="password", key="pin_attempt")
        entered = st.form_submit_button("Enter", width="stretch")
    if entered:
        if pin_attempt == str(APP_PIN):
            st.session_state.authenticated = True
            st.rerun()
        else:
            st.error("Incorrect PIN, please try again.")
    st.stop()

# -----------------------------
# Theme + ambient effects
# -----------------------------
# Streamlit's frontend doesn't expose the active theme via a CSS attribute we
# can select on, so st.context.theme.type (resolved server-side) picks the
# right token set in Python; native widget styling comes from
# .streamlit/config.toml, everything else from theme_v3.inject_theme_v2().
_theme_type = getattr(st.context.theme, "type", None) or "light"
_is_dark = _theme_type == "dark"
inject_theme_v2(_is_dark)

# Cursor-glow (desktop) / touch-ripple+ambient-drift (mobile) in the hero,
# and the scroll-reveal for the editorial sections below it. Both are
# idempotent (guarded against re-attaching on every rerun) and no-ops if
# their target elements aren't in the DOM yet/anymore, so it's safe to call
# them once here, before those elements are even rendered below.
inject_cursor_effects()
inject_scroll_reveal()

# With a chat box on the page, Streamlit keeps pulling the page down to its end: when it
# opens, after a rerun, and again at moments we can't predict. It does that by setting
# "scrollTop". This takes that away from it: its attempts are only counted, and answered
# with the two events that make it give up. Fingers, mouse and keyboard work as always,
# and hold_page() below still moves the page where we want it.
components.html(
    """
    <script>
    const page = window.parent, doc = page.document;
    const place = Object.getOwnPropertyDescriptor(page.Element.prototype, "scrollTop");
    function calm() {
        const main = doc.querySelector("section.stMain");
        if (!main) return;
        if (main.pulls === undefined) {
            main.pulls = 0;
            Object.defineProperty(main, "scrollTop", {get: () => place.get.call(main), set: () => { main.pulls += 1; }});
        }
        if (!main.pulls) return;
        main.pulls = 0;
        main.dispatchEvent(new page.WheelEvent("wheel"));
        setTimeout(() => main.dispatchEvent(new page.Event("scroll")), 20);
    }
    calm();
    setInterval(calm, 150);
    </script>
    """,
    height=0,
)

# -----------------------------
# Language
# -----------------------------
# At the very top, so nobody has to scroll to find it. The choice is also kept in the
# web address, so a home-screen shortcut opens in the language it was saved in.
language = st.segmented_control(
    "Language / ഭാഷ",
    ["en", "ml"],
    format_func={"en": "English", "ml": "മലയാളം"}.get,
    default="en",
    required=True,
    key="language",
    bind="query-params",
    label_visibility="collapsed",
)


def say(name):
    """A text of the screen (screen_text.py) in the chosen language."""
    english, malayalam = TEXT[name]
    return malayalam if language == "ml" and malayalam else english


def ask(question, shown=None):
    """Asks a question for them. `shown` is what the chat shows, if that is different."""
    st.session_state.pending_question = (question, shown or question)
    st.rerun()


# -----------------------------
# Sidebar
# -----------------------------
# A fresh tip is picked every time the script reruns (e.g. asking a question,
# clicking any button) rather than on a JS timer — this avoids needing a
# fixed-height iframe (which was clipping longer tips) and still feels like
# it "rotates" since this app reruns on almost every user interaction.
_daily_tip = say(random.choice([name for name in TEXT if name.startswith("tip_") and name != "tip_title"]))


def start_again():
    steps.close()
    st.session_state.messages = []
    st.session_state.conversation = st.session_state.get("conversation", 0) + 1


with st.sidebar:
    st.header(say("side_title"))
    st.caption(say("side_about"))

    st.markdown(
        f'<div class="daily-tip">💡 <strong>{say("tip_title")}</strong> {_daily_tip}</div>',
        unsafe_allow_html=True,
    )

    st.button(say("new"), width="stretch", type="primary", on_click=start_again)

    st.toggle(say("read_aloud"), value=True, key="read_aloud")

    with st.expander(say("news_menu")):
        st.markdown(news.everything(language))

    with st.expander(say("home_title")):
        st.markdown("\n\n".join(say(name) for name in ("home_iphone", "home_android", "home_after")))

    st.divider()

    st.subheader("📖 " + say("help_title"))
    st.markdown("\n".join(f"- {icon} {say(f'help_{i}')}" for i, icon in enumerate("🔥 🍰 🔢 🔔 ♨️ 🧼".split(), 1)))

    st.markdown(
        f'<div class="status-card"><strong>{say("from_title")}</strong><br>{say("from_about")}</div>',
        unsafe_allow_html=True,
    )

    st.divider()
    st.caption("Built with ❤️ by Noel Thomas  \n(with help from Claude Code 😅)")

# -----------------------------
# Load RAG system
# -----------------------------
@st.cache_resource(show_spinner="🍽️")
def load_system():
    return load_or_build_index()

faiss_index, bm25_index, chunks = load_system()

# -----------------------------
# Initialize chat history
# -----------------------------
if "messages" not in st.session_state:
    st.session_state.messages = []

# -----------------------------
# Scroll management
# -----------------------------
# We want the top of the page when it opens, and otherwise the latest question with its
# answer (or the "Reading your question…" note) right below it. Things on the page still
# appear and grow, so it is held in that place until the reader touches it, or for 10 seconds.
#
# `moment` changes with every new conversation, question, answer and cooking step. A moment that is over
# is never held again, so a rerun (choosing a code, say) doesn't move the page.
def hold_page(at_question):
    cooking = steps.current()
    moment = f"{st.session_state.get('conversation', 0)}-{len(st.session_state.messages)}"
    if cooking and not cooking["aside"]:
        moment += f"-{cooking['name']}-{cooking['step']}-{cooking['weight']}"
    components.html(
        """
        <script>
        const page = window.parent, doc = page.document, moment = "__MOMENT__";
        const place = Object.getOwnPropertyDescriptor(page.Element.prototype, "scrollTop");
        if (page.lastMoment !== moment) {
            let over = false, looks = 100;  // 10 seconds of looking at the page: a page opened in the background waits
            const touches = ["wheel", "touchstart", "pointerdown", "keydown"];
            // On a phone the side menu covers the page: close it when something new is on the page.
            const menu = page.innerWidth < 768 && doc.querySelector('[data-testid="stSidebar"][aria-expanded="true"]');
            if (menu) menu.querySelector('[data-testid="stSidebarCollapseButton"] button').click();
            function hold() {
                const main = doc.querySelector("section.stMain");
                if (over || !main) return;
                let goal = 0;
                if (__AT_QUESTION__) {
                    const messages = doc.querySelectorAll('[data-testid="stChatMessage"]');
                    const question = messages[Math.max(0, messages.length - 2)];
                    if (!question) return;
                    const below = question.getBoundingClientRect().top - main.getBoundingClientRect().top - 64;  // 64: the header
                    goal = Math.max(0, Math.min(main.scrollTop + below, main.scrollHeight - main.clientHeight));
                }
                if (Math.abs(main.scrollTop - goal) >= 2) place.set.call(main, goal);
            }
            function finish(event) {
                if (event && !event.isTrusted) return;  // our own "wheel" event
                over = true;
                page.lastMoment = moment;
                clearInterval(timer);
                doc.removeEventListener("scroll", hold, true);
                touches.forEach(name => doc.removeEventListener(name, finish, true));
            }
            const timer = setInterval(() => {
                hold();
                if (doc.visibilityState === "visible" && doc.querySelector("section.stMain") && --looks <= 0) finish();
            }, 100);
            doc.addEventListener("scroll", hold, true);
            touches.forEach(name => doc.addEventListener(name, finish, {capture: true, passive: true}));
            hold();
        }
        </script>
        """.replace("__MOMENT__", moment).replace("__AT_QUESTION__", "true" if at_question else "false"),
        height=0,
    )

# -----------------------------
# The box to ask in: typing, the microphone and a photo, always at the bottom of the screen
# -----------------------------
def ask_box(placeholder):
    """What they sent: {"text", "photo", "audio"}, or None."""
    sent = st.chat_input(placeholder, accept_file=True, file_type=["jpg", "jpeg", "png", "webp"], accept_audio=True, max_upload_size=25)
    return sent and {"text": (sent.text or "").strip(), "photo": sent.files[0].getvalue() if sent.files else None, "audio": sent.audio.getvalue() if sent.audio else None}


# -----------------------------
# Cooking one step at a time: a screen of its own, until they ask something
# -----------------------------
cooking = steps.current()
if cooking and not cooking["aside"]:
    steps.show(language, say)
    sent = ask_box(say("cook_ask"))
    if sent:
        cooking["aside"] = True
        st.session_state.sent = sent
        st.rerun()
    hold_page(at_question=False)
    st.stop()


def back_to_the_steps(place):
    """A button back to the recipe, if one is waiting."""
    if steps.current() and st.button(steps.return_label(say), type="primary", width="stretch", key=f"return_{place}"):
        steps.current()["aside"] = False
        st.session_state.read_this_step = True
        st.rerun()


# -----------------------------
# Full-bleed hero / landing moment
# -----------------------------
_pills = "".join(f'<span class="feature-pill">{say(f"pill_{i}")}</span>' for i in range(1, 6))
st.markdown(
    f"""
    <div class="hero-v2">
        <span class="hero-kicker">{say("kicker")}</span>
        <h1><span class="hero-emoji">🤖</span>Ask Your Microwave</h1>
        <p class="hero-subtitle">{say("subtitle")}</p>
        <div class="feature-row">{_pills}</div>
        <div class="hero-scroll-cue">⌄</div>
    </div>
    """,
    unsafe_allow_html=True,
)

# -----------------------------
# "What do the codes mean?" — needs no AI, so it works even when OpenAI doesn't
# -----------------------------
# filter_mode=None: a phone would otherwise open its keyboard over the list.
with st.expander(say("codes_title")):
    _letters_column, _number_column = st.columns([3, 2])
    letters = _letters_column.selectbox(
        say("codes_letters"),
        list(codes.GROUPS),
        index=None,
        placeholder=say("codes_choose"),
        format_func=lambda group: f"{group}: {codes.group_name(group, language)}",
        filter_mode=None,
        key="code_letters",
    )
    if not letters:
        st.markdown(codes.groups_overview(language))
    else:
        number = _number_column.selectbox(
            say("codes_number"),
            range(1, codes.CODE_COUNTS[letters] + 1),
            index=None,
            placeholder=say("codes_all"),
            format_func=lambda n: f"{letters}{n}",
            filter_mode=None,
            key=f"code_number_{letters}",
        )
        if number:
            code = f"{letters}{number}"
            st.markdown("\n".join("- " + codes.one_line(record, language) for record in codes.versions(code)))
            if st.button(say("codes_show").format(code=code), type="primary", key="code_show_btn"):
                ask(f"How do I use {code}?", facts.question_label(f"How do I use {code}?", language))
        else:
            st.markdown(codes.group_list(letters, language))

# -----------------------------
# Welcome / editorial sections when chat is empty
# -----------------------------
if not st.session_state.messages:
    if not steps.current():      # a recipe that waits comes first
        show_news(say("news_title"), say("news_ok"), news.recent(language), _is_dark)

    st.markdown(f'<div class="section-kicker">{say("help_title")}</div>', unsafe_allow_html=True)
    st.markdown(f'<div class="section-title">{say("help_big")}</div>', unsafe_allow_html=True)
    st.markdown(
        '<div class="capabilities-grid reveal">'
        + "".join(
            f'<div class="capability-card"><span class="icon">{icon}</span>'
            f'<div class="title">{say(f"help_{i}")}</div><div class="desc">{say(f"help_{i}_more")}</div></div>'
            for i, icon in enumerate("🔥 🍰 🔢 🔔 ♨️ 🧼".split(), 1)
        )
        + "</div>",
        unsafe_allow_html=True,
    )

    st.markdown(f'<div class="section-label">{say("cooking_title")}</div>', unsafe_allow_html=True)
    st.caption(say("cooking_about"))

    # A form, so that Enter ("Go" on a phone's keyboard) works like the button.
    with st.container(key="cooking_mode_card", border=False), st.form("cooking_form", border=False):
        cooking_food = st.text_input(
            say("cooking_title"),
            placeholder=say("cooking_example"),
            label_visibility="collapsed",
            key="cooking_food_input",
        ).strip()
        if st.form_submit_button(say("cooking_button"), width="stretch", key="cooking_find_btn", type="primary") and cooking_food:
            ask(f"How do I cook {cooking_food}?", say("cooking_question").format(food=cooking_food))

    st.markdown(f'<div class="section-label">{say("try_title")}</div>', unsafe_allow_html=True)

    # Ready answers (data/answers.md), so these come up at once.
    examples = {
        "smoky-paneer": "🔥", "smoky-chicken": "🍗", "vanilla-cake": "🍰", "own-cake": "🥣",
        "codes-all": "🔢", "beeps": "🔔", "reheat": "♨️", "cleaning": "🧼",
    }
    grid_cols = st.columns(2)
    for i, (answer_id, icon) in enumerate(examples.items()):
        with grid_cols[i % 2]:
            with st.container(key=f"example_card_{i}", border=False):
                question = facts.ANSWERS["en"][answer_id]["title"]
                label = facts.question_label(question, language)
                if st.button(f"{icon} {label}", width="stretch", key=f"example_q_{i}"):
                    ask(question, label)

# -----------------------------
# Display conversation history
# -----------------------------
CHAT_AVATARS = {"assistant": "🍽️"}


def show_sources(sources):
    """What an answer is based on: LG, another source with its link, or our own guess."""
    for source in sources:
        heading = f"**{say(source['kind'])}**"
        if source["kind"] not in ("manual", "guess"):
            heading += ": " + (f"[{source['doc']}]({source['url']})" if source.get("url") else source["doc"])
        if isinstance(source["page"], int):
            heading += ", " + say("page").format(page=source["page"])
        st.markdown(heading)
        st.caption(source["text"])


for _i, message in enumerate(st.session_state.messages):
    with st.chat_message(message["role"], avatar=CHAT_AVATARS.get(message["role"])):
        if message.get("photo"):
            st.image(message["photo"], width=220)
        if message.get("note"):
            st.info(message["note"])
        st.markdown(message["content"])
        if message["role"] == "assistant":
            if message.get("cook") and message["cook"] != (steps.current() or {}).get("name") and st.button(say("cook"), type="primary", width="stretch", key=f"cook_{_i}"):
                steps.begin(message["cook"])
                st.rerun()
            if message.get("english"):
                with st.expander(say("in_english")):
                    st.markdown(message["english"])
            if message.get("sources"):
                with st.expander(say("sources")):
                    show_sources(message["sources"])
            is_latest = _i == len(st.session_state.messages) - 1
            read_aloud_button(
                message["content"],
                lang=message["language"],
                autoplay=is_latest and st.session_state.get("autoplay_last_answer", False),
            )
            st.link_button(say("whatsapp"), whatsapp_link(st.session_state.messages[message.get("from", _i - 1)]["content"], message["content"]), type="tertiary")

# An answer should only start reading itself once, right after it appears — not on
# every later rerun (e.g. clicking an unrelated button would otherwise replay it).
st.session_state.autoplay_last_answer = False

# -----------------------------
# What they may want to ask next — shown after the latest answer, not above it
# -----------------------------
_last = st.session_state.messages[-1] if st.session_state.messages else None
if _last and _last["role"] == "assistant":
    back_to_the_steps("below")
    if _last["next"]:
        st.caption(say("next_title"))
    for _i, (question, label) in enumerate(_last["next"]):
        if st.button(f"💬 {label}", width="stretch", key=f"next_btn_{_i}"):
            ask(question, label)
    if _last.get("asked") and not _last.get("gave_up"):
        if st.button(say("missed"), width="stretch", key="missed_btn"):
            st.session_state.pending_miss = True
            st.rerun()
    if _last["question"]:
        if st.button(say("detail"), width="stretch", key="detail_btn", type="tertiary"):
            st.session_state.pending_detail_question = _last["question"]
            st.rerun()
    st.button(say("new"), width="stretch", key="new_btn", type="tertiary", on_click=start_again)

# -----------------------------
# Handle example question selection
# -----------------------------
pending_question = st.session_state.pop("pending_question", None)
pending_detail_question = st.session_state.pop("pending_detail_question", None)

# -----------------------------
# What they asked now
# -----------------------------
sent = st.session_state.pop("sent", None) or ask_box(say("placeholder"))
pending_miss = st.session_state.pop("pending_miss", False)


def add_answer(content, **more):
    """An answer in the conversation. It is drawn by "Display conversation history" after the next st.rerun()."""
    st.session_state.messages.append({"role": "assistant", "content": content, "english": None, "language": language, "question": None, "sources": [], "next": [], **more})


if sent and sent["audio"]:
    with st.spinner(say("voice_wait")):
        try:
            sent["text"] = f"{sent['text']} {transcribe_audio(('question.wav', sent['audio']))}".strip()
        except Exception as error:
            print(f"VOICE PROBLEM: {type(error).__name__}: {error}")
    if not sent["text"] and not sent["photo"]:
        st.session_state.messages.append({"role": "user", "content": "🎤"})
        add_answer(say("voice_problem"))
        st.rerun()

photo, missed, first_words = None, [], None
detail_level = "normal"
query_for_engine = None

if pending_miss and _last:
    prompt = say("missed")
    query_for_engine = first_words = _last["asked"]
    missed = [*_last.get("missed", []), {"question": _last["question"] or "", "answer": _last["english"] or _last["content"], "opened": _last.get("opened") or []}]
elif pending_detail_question:
    prompt = say("detail_question")
    detail_level = "detailed"
    query_for_engine = pending_detail_question
    first_words = _last.get("asked") if _last else None
elif pending_question:
    query_for_engine, prompt = pending_question
elif sent and (sent["text"] or sent["photo"]):
    query_for_engine, photo = sent["text"], sent["photo"]
    prompt = sent["text"] or say("photo_sent")
else:
    prompt = None

# -----------------------------
# Process question
# -----------------------------
def problem_text(error):
    """What went wrong, in plain words."""
    if isinstance(error, DailyLimit):
        return say("problem_limit")
    if photo and isinstance(error, OSError):      # not a picture that can be opened
        return say("photo_problem")
    if isinstance(error, AuthenticationError):
        return say("problem_key")
    if isinstance(error, RateLimitError):
        return say("problem_credit" if "insufficient_quota" in str(error).lower() else "problem_busy")
    if isinstance(error, APIConnectionError):
        return say("problem_connection")
    return say("problem_other")


if prompt:
    before = st.session_state.messages[:_last["from"]] if missed else st.session_state.messages      # a question that is read again: only what came before it
    history = [{"role": m["role"], "content": m["english"] if m.get("english") else m["content"]} for m in before]
    asked_at = len(before)
    if where := steps.where_they_are(query_for_engine, language, say):
        history.append({"role": "assistant", "content": where})
    st.session_state.messages.append({"role": "user", "content": prompt, "photo": photo and photo_to_show(BytesIO(photo))})

    if len(missed) > 1:      # wrong twice: guessing on doesn't help
        shown = {name for m in missed for name in m["opened"]}
        questions, labels = as_buttons([name for name in nearest(query_for_engine) if name not in shown], language)
        add_answer(say("give_up"), next=list(zip(questions, labels)), asked=query_for_engine, gave_up=True, **{"from": _last["from"]})
        st.rerun()

    with st.chat_message("user"):
        if st.session_state.messages[-1]["photo"]:
            st.image(st.session_state.messages[-1]["photo"], width=220)
        st.markdown(prompt)

    with st.chat_message("assistant", avatar=CHAT_AVATARS.get("assistant")):
        working = st.status(say("understand"))
        hold_page(at_question=True)
        try:
            common = {"chunks": chunks, "faiss_index": faiss_index, "bm25_index": bm25_index, "history": history, "language": language,
                      "progress": lambda step: working.update(label=say(step))}
            if photo:
                result = answer_photo(BytesIO(photo), query_for_engine, **common)
                result["answer"] = result["answer"] or say("photo_unclear")
            else:
                result = answer_question(query_for_engine, detail_level=detail_level, missed=missed, **common)
            succeeded = True
        except Exception as error:
            print(f"PROBLEM: {type(error).__name__}: {error}")
            succeeded = False
            saved = offline_answer(query_for_engine, language) if query_for_engine else None
            result = saved or {"sources": [], "next": [], "language": language}
            result["answer"] = "\n\n".join([problem_text(error), *([say("saved_answer"), "---", saved["answer"]] if saved else [say("no_saved_answer")])])

    if succeeded:
        result = steps.what_now(result, f"{query_for_engine} {result.get('question') or ''}", language, say)
    notes = [say("read_as").format(question=result["read_as"])] if result.get("read_as") else []
    if result.get("sees"):
        notes.append(say("photo_sees").format(sees=result["sees"]))
    if result.get("test_it"):
        notes.append(say("photo_test"))
    add_answer(
        result["answer"],
        english=result.get("english"),
        language=result["language"],
        question=result.get("question"),
        sources=result["sources"],
        next=list(zip(result["next"], result.get("labels") or result["next"])),
        note="\n\n".join(notes),
        opened=result.get("opened"),
        # their own next step already has the way back to it: a button that starts the recipe again would lose their place
        cook=steps.recipe_name(result) if succeeded and not result.get("in_the_recipe") else None,
        # for "This is not what I asked": their own words, where in the conversation they were said, and the earlier tries
        asked=result.get("asked") or first_words or query_for_engine,
        **{"from": _last["from"] if (missed or detail_level == "detailed") and _last and "from" in _last else asked_at},
        missed=missed,
    )

    st.session_state.autoplay_last_answer = succeeded and st.session_state.get("read_aloud", True)

    if succeeded and not st.session_state.get("celebrated_first_answer"):
        st.session_state.celebrated_first_answer = True
        st.balloons()
    st.rerun()

# -----------------------------
# Conversation export
# -----------------------------
if st.session_state.messages:
    conversation_text = "\n\n".join(
        f"{say('you') if message['role'] == 'user' else 'Ask Your Microwave'}: {message['content']}"
        for message in st.session_state.messages
    )

    with st.expander(say("save")):
        st.caption(say("save_about"))
        st.code(conversation_text, language=None)

# -----------------------------
# Creator credit
# -----------------------------
st.markdown(
    '<div class="creator-credit">'
    f'🤖 <strong>Ask Your Microwave</strong> · {say("footer")}<br>'
    'Created by Noel Thomas ✌🏽<br>'
    '<span>Co-created by Claude Code 🦾</span>'
    '</div>',
    unsafe_allow_html=True,
)

# The top of the page when it opens, or the latest question with its answer below it.
hold_page(bool(st.session_state.messages))
