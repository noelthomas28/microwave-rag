"""
Appliance Assistant
RAG + OpenAI + FAISS + BM25 (hybrid retrieval)

Author: Noel Thomas

How a question is answered:
1. Understand it, using the last few messages. ("It beeped, what now?" needs them.)
2. If a checked answer exists (a ready answer, a menu code, a list of codes), show it as it is.
3. Otherwise look up the facts, write an answer, think of what the reader would ask next and
   look for mistakes, look those things up too, and write it again until nothing is left.
4. Check every code, button, temperature, power level and time against the facts before showing it.
A photo is only described and turned into a question: from there on it is answered like any other.

The facts are data/codes.json, data/knowledge.json, data/answers.md and the manual's own pages.
"""

import base64
import io
import json
import math
import os
import pickle
import re
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import faiss
import numpy as np

from dotenv import load_dotenv
from PIL import Image, ImageOps
from openai import AuthenticationError, OpenAI, OpenAIError, RateLimitError
from langchain_text_splitters import RecursiveCharacterTextSplitter
from pypdf import PdfReader
from rank_bm25 import BM25Okapi

import codes
import facts
from manual_text import BUTTONS, CATEGORY_NAMES, page_text

# ============================================================
# CONFIGURATION
# ============================================================

EMBEDDING_MODEL = "text-embedding-3-small"
# OpenAI switches old models off, and the app stops answering when it does (gpt-4o-mini:
# 14 January 2027). Current shutdown dates: https://developers.openai.com/api/docs/deprecations
ANSWER_MODEL = "gpt-6.1-terra"       # writes the answers
SMALL_MODEL = "gpt-6-luna"           # quick helper steps, about a tenth of the price
STRONG_MODEL = "gpt-6.2-sol"         # the hard cases: a third draft, "This is not what I asked", and photos
TRANSLATION_MODEL = "gpt-6.1-terra"  # Malayalam. Nobody has checked another model's Malayalam yet
# Which model takes over when one is switched off or doesn't answer.
STAND_IN = {ANSWER_MODEL: STRONG_MODEL, STRONG_MODEL: ANSWER_MODEL, SMALL_MODEL: ANSWER_MODEL}
# US dollars for a million tokens: read, read again soon after, written. From https://developers.openai.com/api/docs/pricing
PRICES = {"gpt-6-luna": (0.10, 0.01, 0.50), "gpt-6.1-terra": (1, 0.05, 5), "gpt-6.2-sol": (2, 0.10, 10)}
DAILY_LIMIT = 0.50              # US dollars: about 20 answers that the AI writes. At twice this, the app stops asking the AI at all
CHUNK_SIZE = 800
CHUNK_OVERLAP = 150
EMBED_BATCH_SIZE = 100
RETRIEVAL_K = 8                 # passages looked up for the question itself
NEXT_K = 3                      # and for each question the reader would ask next
CANDIDATE_K = 20                # how many candidates each retriever pulls before fusion
RRF_K = 60                      # standard Reciprocal Rank Fusion smoothing constant
MAX_ROUNDS = 3                  # drafts of one answer, at most
TIME_LIMIT = 20                 # seconds after which it stops adding, and only corrects mistakes

DATA_DIR = Path(__file__).resolve().parent.parent / "data"
INDEX_FILE = DATA_DIR / "faiss_index.bin"
CHUNKS_FILE = DATA_DIR / "chunks.pkl"
MANUAL_FILE = DATA_DIR / "LG Microwave Owner's Manual.pdf"
MANUAL_PAGES = [*range(4, 26), *range(282, 292)]  # the pages between are recipes: codes.json has them

# ============================================================
# LOAD ENVIRONMENT VARIABLES
# ============================================================

# Resolves .env relative to this file, so it works on any machine/path
load_dotenv(Path(__file__).resolve().parent.parent / ".env")


def get_secret(name):
    """Prefer Streamlit Cloud's secrets store; fall back to the .env-loaded
    environment variable for local development. Used for OPENAI_API_KEY and
    APP_PIN."""
    try:
        import streamlit as st
        return st.secrets[name]
    except Exception:
        return os.getenv(name)


client = OpenAI(api_key=get_secret("OPENAI_API_KEY"))
# The library loads these parts on first use. Doing that inside parallel calls can hang, so load them now.
client.chat.completions, client.embeddings, client.audio.transcriptions  # noqa: B018

# ============================================================
# PASSAGES: everything an answer can be looked up in
# ============================================================
# Every passage is {"doc", "page", "text", "kind"}; recipes also carry "code", facts and ready answers "id".

def manual_passages():
    """The manual's own pages on using, cleaning and repairing the oven, in pieces."""
    splitter = RecursiveCharacterTextSplitter(chunk_size=CHUNK_SIZE, chunk_overlap=CHUNK_OVERLAP,
                                              separators=["\n\n", "\n", ". ", " "])
    pages = PdfReader(MANUAL_FILE).pages
    return [{"doc": codes.MANUAL, "page": n, "kind": "manual", "text": piece.strip()}
            for n in MANUAL_PAGES
            for piece in splitter.split_text(page_text(pages[n - 1]).replace("Cuisinel", "Cuisine"))]


def checked_passages():
    """Recipes, facts and ready answers. These come from files in the project, so no PDF is needed."""
    ready = [{"doc": "Checked answer in this app", "page": "(ready answer)", "kind": "ready", "id": a["id"],
              "text": f"{a['title']}\n{facts.answer_text(a['id'])}"} for a in facts.ANSWERS["en"].values()]
    return [*map(codes.as_source, codes.RECORDS), *map(facts.as_source, facts.FACTS.values()), *ready]

# ============================================================
# EMBEDDINGS (batched), VECTOR DATABASE, KEYWORD INDEX
# ============================================================

def create_embeddings(chunks):
    """Embeds chunk text in batches instead of one API call per chunk."""
    texts = [c["text"] for c in chunks]
    embeddings = []

    for i in range(0, len(texts), EMBED_BATCH_SIZE):
        response = client.embeddings.create(model=EMBEDDING_MODEL, input=texts[i:i + EMBED_BATCH_SIZE])
        embeddings.extend([item.embedding for item in response.data])
        print(f"Embedded {min(i + EMBED_BATCH_SIZE, len(texts))}/{len(texts)} chunks")

    return embeddings


def build_faiss_index(embeddings):
    index = faiss.IndexFlatL2(len(embeddings[0]))
    index.add(np.array(embeddings).astype("float32"))
    return index


def _tokenize(text):
    return re.findall(r"[a-z0-9]+", text.lower())


def build_bm25_index(chunks):
    return BM25Okapi([_tokenize(c["text"]) for c in chunks])

# ============================================================
# INDEX BUILD / LOAD
# ============================================================

def load_or_build_index():
    """
    Loads the saved index and brings it up to date: any recipe, fact or ready answer that was
    changed since is embedded again. The manual's pages come from the PDF, which is only on the
    computer where the index is built; elsewhere the saved copies are used.
    """
    saved, vectors = [], None
    if INDEX_FILE.exists() and CHUNKS_FILE.exists():
        with open(CHUNKS_FILE, "rb") as f:
            saved = pickle.load(f)
        if saved and isinstance(saved[0], dict) and "kind" in saved[0]:
            saved_index = faiss.read_index(str(INDEX_FILE))
            vectors = saved_index.reconstruct_n(0, saved_index.ntotal)
        else:
            saved = []  # made by an older version of this app

    pages = manual_passages() if MANUAL_FILE.exists() else [c for c in saved if "id" not in c and "code" not in c]
    chunks = checked_passages() + pages
    if saved == chunks:
        return saved_index, build_bm25_index(chunks), chunks

    print("Updating the index...")
    known = {c["text"]: vectors[i] for i, c in enumerate(saved)}
    new = [c for c in chunks if c["text"] not in known]
    if new:
        try:
            known.update(zip((c["text"] for c in new), create_embeddings(new)))
        except OpenAIError as error:
            if not saved:
                raise
            print(f"Index not updated, so the last one is used: {error}")      # no credit, or OpenAI is down: the app must still open
            return saved_index, build_bm25_index(saved), saved
    faiss_index = build_faiss_index([known[c["text"]] for c in chunks])
    try:
        faiss.write_index(faiss_index, str(INDEX_FILE))
        with open(CHUNKS_FILE, "wb") as f:
            pickle.dump(chunks, f)
    except OSError as error:  # a read-only disk: the index still works, it just isn't kept
        print(f"Index not saved: {error}")
    return faiss_index, build_bm25_index(chunks), chunks

# ============================================================
# HYBRID RETRIEVAL (FAISS + BM25, fused with Reciprocal Rank Fusion)
# ============================================================

def retrieve_many(queries, chunks, faiss_index, bm25_index, k=RETRIEVAL_K, next_k=NEXT_K):
    """The best passages for the first query, then for each of the others, without repeats."""
    response = client.embeddings.create(model=EMBEDDING_MODEL, input=queries)
    vectors = np.array([item.embedding for item in response.data]).astype("float32")
    _, vector_hits = faiss_index.search(vectors, min(CANDIDATE_K, len(chunks)))

    found = {}
    for n, query in enumerate(queries):
        keyword_ranking = np.argsort(bm25_index.get_scores(_tokenize(query)))[::-1][:CANDIDATE_K]
        fused_scores = {}
        for ranking in ([int(i) for i in vector_hits[n] if i != -1], [int(i) for i in keyword_ranking]):
            for rank, idx in enumerate(ranking):
                fused_scores[idx] = fused_scores.get(idx, 0) + 1 / (RRF_K + rank)
        for idx in sorted(fused_scores, key=fused_scores.get, reverse=True)[:next_k if n else k]:
            found.setdefault(idx, chunks[idx])
    return list(found.values())


def retrieve_chunks(query, chunks, faiss_index, bm25_index, k=RETRIEVAL_K):
    return retrieve_many([query], chunks, faiss_index, bm25_index, k)

# ============================================================
# ASKING THE MODELS
# ============================================================

class DailyLimit(Exception):
    """Enough AI answers for one day. The stored answers still work."""


_costs = []      # (day, US dollars) of every call since the app woke up
_resting = {}    # models that a stand-in had to replace, and until when they are left alone


def spent_today():
    today = _today()
    return sum(cost for day, cost in _costs if day == today)


def _today():
    return int((time.time() + 5.5 * 3600) // 86400)      # days change at midnight in India


def _cost(model, usage):
    read, again, written = PRICES.get(model, max(PRICES.values()))
    known = getattr(usage.prompt_tokens_details, "cached_tokens", 0) or 0
    return ((usage.prompt_tokens - known) * read + known * again + usage.completion_tokens * written) / 1_000_000


def stop_at_the_limit():
    """Called before the AI begins something longer, so that it never stops halfway through an answer."""
    if spent_today() >= DAILY_LIMIT:
        raise DailyLimit(f"{spent_today():.2f} US dollars today")


def ask(model, system, user, fields, timeout=45, effort="low", image=None):
    """One question to a model, or to its stand-in if it doesn't answer. `fields` describes the JSON it must return. `image` is a JPEG."""
    def schema(shape):
        if isinstance(shape, list):
            return {"type": "array", "items": schema(shape[0])}
        if isinstance(shape, dict):
            return {"type": "object", "properties": {k: schema(v) for k, v in shape.items()},
                    "required": list(shape), "additionalProperties": False}
        if isinstance(shape, tuple):
            return {"type": "string", "enum": list(shape)}
        return {"type": {str: "string", int: "integer"}[shape]}

    if spent_today() >= 2 * DAILY_LIMIT:
        raise DailyLimit(f"{spent_today():.2f} US dollars today")
    if image:
        user = [{"type": "text", "text": user}, {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64," + base64.b64encode(image).decode()}}]
    names = [name for name in (model, STAND_IN.get(model)) if name]
    if len(names) > 1 and _resting.get(model, 0) > time.time():
        names = names[1:]
    failed = False
    for name in names:
        try:
            response = client.with_options(max_retries=1 if name == names[-1] else 0).chat.completions.create(
                model=name, reasoning_effort=effort, timeout=timeout,
                messages=[{"role": "system", "content": system}, {"role": "user", "content": user}],
                response_format={"type": "json_schema", "json_schema": {"name": "result", "strict": True, "schema": schema(fields)}},
            )
            break
        except OpenAIError as error:      # with a wrong key or no credit, no other model answers either
            if name == names[-1] or isinstance(error, AuthenticationError) or "insufficient_quota" in str(error):
                raise
            print(f"STAND-IN for {name}: {type(error).__name__}: {error}")
            failed = not isinstance(error, RateLimitError)      # too many questions at once: it is back in a moment
    if name != model and failed:
        _resting[model] = time.time() + 600
    _costs.append((_today(), _cost(name, response.usage)))
    text = response.choices[0].message.content
    if not text:      # when there is nothing to report, a model sometimes sends no text at all
        return {name: [] if isinstance(kind, list) else kind[0] if isinstance(kind, tuple) else kind() for name, kind in fields.items()}
    return json.loads(text)

# ============================================================
# STEP 1: UNDERSTAND THE QUESTION
# ============================================================

READERS = ("two older home cooks in Kerala, India, who use an LG microwave (MJ2887 family). They are not technical, "
           "English is not their first language, and they are standing in front of the microwave")

UNDERSTAND = f"""You read questions from {READERS}. Decide what they need. They may write in English, Malayalam, or Malayalam in English letters, and voice typing may garble codes: "see each one" is CH1, "see each ten" is CH10, "be a fourteen" is bA14.

Return:
- question: their question as one complete question in plain English. Use the conversation to fill in what "it" or "that" means, and which dish or code they are cooking. If they only tell you about a problem ("cake is wet inside"), ask what to do about it, not why it happened. If they say which step they are at, put that in.
- kind:
  "ready" if one of the READY ANSWERS below answers the question. Put its id in ready.
  "card" if they want to cook a dish that is in the CODES below, or ask what a code does. Put the code in codes. If several dishes could fit (for example "chicken curry"), put up to 6 codes, the best first.
  "list" if they ask for all the codes of one group, or what they can cook from it. Put its letters in group.
  "chat" for greetings, thanks, or something that has nothing to do with the microwave, cooking or food. Write one short, friendly sentence in reply, saying that you can help with their microwave.
  "beep" if it beeped, or they ask what to do at a beep or what the next step is, and you know the code they are cooking with. Put the code in codes. Take it from the conversation if they don't name it. If you can't tell the code, choose "ready" with the id beeps.
  "other" for everything else: any other question about a recipe or in the middle of one, a change to a recipe, a comparison, a dish that has no code. Put the codes it is about in codes, if any, and the id of the ready answer that comes nearest in ready, if any.
  Prefer "ready" to "card" when both fit, but a dish that has its own code ("appam", "sambar") is always "card", never the ready answer kerala-dishes. If they ask for something more exact than the ready answer or the recipe tells them, choose "other".
- weight: the weight, number of pieces or cups they said, with its unit, or "".
- next: the 3 questions they would most likely ask next, after reading the answer, while doing it.
Leave fields that don't apply empty."""


FITS = f"""A question from {READERS}, and a stored answer that may or may not contain what they want to know. Its parts are numbered: [1], [2] and so on.

general: do they need the whole answer?
- "yes" if they ask how to make the one dish that it is about, or in general about the main thing it explains ("bake cake", "how to smoke chicken", "cake without eggs").
- "no" if they ask about one thing in it: how long, how much, a certain weight, one ingredient, one food or dish out of several, one kind of bowl, one button, one problem, one situation. Also if they want to change something in a recipe.

says_it: does the stored answer itself tell them what they want to know?
- "yes" if one or two of its parts tell them that, even in other words or in a single line, so that nothing has to be worked out, guessed or added. A part that says that there is no code for it, that it can't be done, or that it is not known, tells them too.
- "no" if it only mentions the same food, dish or button. A recipe that uses butter does not say whether butter can replace oil. A recipe for 300 g does not say how to cook 1 kg.

parts: if says_it is "yes", the numbers of those parts, the one with the direct answer first. Usually 1 or 2. Otherwise none.
missing: if says_it is "no", what the stored answer does not say, in a few words."""


AGAIN = """This question was already answered, and they said: "This is not what I asked." So it was read wrongly. Below you see each wrong reading and what was shown.
Read their own words again, letter by letter. What else can they mean? A word that voice typing got wrong, a Malayalam word in English letters, another dish, another part of the microwave, something from the conversation, or one detail that was missing from what was shown. Return the most likely other meaning, never one of the wrong readings in other words."""


def _catalogue():
    lines = ["READY ANSWERS (id: question. Also covers)"]
    lines += [f"{a['id']}: {a['title']}" + (f" Also: {a['also']}." if a["also"] else "") for a in facts.ANSWERS["en"].values()]
    lines.append("\nCODES")
    for letters, group in codes.GROUPS.items():
        records = [r for r in codes.RECORDS if codes.letters_of(r["code"]) == letters]
        lines.append(f"[{letters}: {group}] " + "; ".join(f"{r['code']} {r['name']} = {r['plain']}" for r in records))
    return "\n".join(lines)


CATALOGUE = _catalogue()
SIMPLE_WORDS = set("what is whats does do how i you use the a code codes for mean means about tell me explain cook make with program menu option number please to".split())


MALAYALAM_LETTERS = re.compile(r"[\u0d00-\u0d7f]")
BEEP_WORDS = set("it beep beeps beeped beeping now next when at each first second third after just has".split())
# These codes have a ready answer that explains more than LG's recipe does.
BETTER_THAN_CARD = {"CH1": "smoky-paneer", "bA14": "vanilla-cake", "bA5": "chocolate-cake", "bA1": "eggless-cake"}
# And here is where to look for what a recipe leaves open: "how long does CH15 take?"
MORE_ABOUT = {**BETTER_THAN_CARD, "CH15": "smoky-chicken", "CH10": "smoky-chicken", "CH2": "smoky-chicken"}
ALWAYS_WHOLE = {"smoke-fire", "smoke-mystery"}      # these must be read from the beginning, whatever they ask
# Each of these is about how to make one dish. The other ready answers settle several questions at once.
ONE_DISH = {"smoky-paneer", "smoky-chicken", "charcoal-bowl", "vanilla-cake", "chocolate-cake", "eggless-cake", "plum-cake", "own-cake"}


def _plain(text):
    return re.sub(r"\W+", " ", text.lower()).strip()


def quick_match(query, history=None):
    """Questions that need no AI: a tapped question, one code, or a whole group of codes."""
    plain = _plain(query)
    for answer in [a for language in facts.ANSWERS.values() for a in language.values()]:
        if plain == _plain(answer["title"]) and not (answer["id"] == "beeps" and history):      # which dish beeped? The conversation tells
            return {"kind": "ready", "ready": answer["id"]}
    if MALAYALAM_LETTERS.search(query):
        return None
    found, group = codes.find_codes(query), codes.find_group(query)
    rest = set(re.sub(r"[^a-z0-9 ]+", " ", codes._CODE.sub(" ", query).lower()).split()) - SIMPLE_WORDS
    if group == "CH":
        return {"kind": "ready", "ready": "codes-ch"} if rest <= {"ch", "charcoal", "all", "are", "through", "till", "until", "and", "these", "different", "options"} else None
    if group and len(rest) <= 4:
        return {"kind": "list", "group": group}
    if len(found) == 1 and "beep" in plain and rest <= BEEP_WORDS:
        return {"kind": "beep", "codes": found}
    if len(found) == 1 and not rest and not (history and plain == found[0].lower()):      # a bare code may answer our question
        return {"kind": "card", "codes": found}
    return None


def understand(query, history=None, missed=()):
    """What they need. `missed` are the earlier tries at this question that were not what they asked."""
    blank = {"question": query, "kind": "other", "ready": "", "codes": [], "group": "", "weight": "", "next": [], "reply": "", "parts": []}
    if len(codes.find_codes(query)) > 1:      # "CH10 or CH15?" is about those two, also right after a question about cake
        history = None
    quick = None if missed else quick_match(query, history)
    if quick:
        return {**blank, **quick}
    talk = "\n\n".join(f"{'THEY ASKED' if m['role'] == 'user' else 'THE APP ANSWERED'}: {m['content'][:1500]}" for m in (history or [])[-4:])
    wrong = "".join(f"\n\nWRONG READING: {m['question']}\nIT SHOWED: {m['answer'][:1500]}" for m in missed)
    result = ask(STRONG_MODEL if missed else SMALL_MODEL, f"{UNDERSTAND}\n\n{CATALOGUE}" + (f"\n\n{AGAIN}" if missed else ""),
                 f"CONVERSATION SO FAR:\n{talk or '(none)'}\n\nTHEIR {'OWN WORDS' if missed else 'NEW QUESTION'}:\n{query}{wrong}",
                 {"question": str, "kind": ("ready", "card", "beep", "list", "chat", "other"), "ready": str, "codes": [str], "group": str,
                  "weight": str, "next": [str], "reply": str}, timeout=30, effort="medium" if missed else "low")
    result["parts"] = []
    result["codes"] = [c for c in dict.fromkeys([*codes.find_codes(result["question"]), *codes.find_codes(" ".join(result["codes"]))]) if c in codes.BY_CODE][:6]
    if result["kind"] == "list" and result["group"] not in codes.GROUPS:      # several groups at once: "what do CH, IC and bA mean?"
        result.update(kind="ready", ready="codes-all")
    if (result["kind"] == "ready" and result["ready"] not in facts.ANSWERS["en"]) or (result["kind"] in ("card", "beep") and not result["codes"]):
        result["kind"] = "other"
    shown = [place for m in missed for place in m.get("opened", [])]
    if result["kind"] in ("ready", "card", "list") and set(shown) & set(opened(result)):      # not the same stored answer again: think it through
        return {**result, "kind": "other"}
    # Does the stored answer say what they ask? If not, does another one that comes near? (None stands for LG's own recipe.)
    own, chosen = _ready_id(result), result["kind"] == "ready" or (result["kind"] == "card" and len(result["codes"]) == 1)
    places = [own] if chosen else [result["ready"]] if result["kind"] == "other" and result["ready"] in facts.ANSWERS["en"] else []
    if places and len(result["codes"]) == 1 and MORE_ABOUT.get(result["codes"][0]):
        places.append(MORE_ABOUT[result["codes"][0]])
    for place in [p for p in dict.fromkeys(places) if p not in shown]:
        show, result["parts"] = _fit(result, place)
        if show == "parts" and place and len(result["codes"]) > 1:      # "CH10 or CH15?": a paragraph about one of them doesn't compare them
            show, result["parts"] = "nothing", []
        if chosen and place == own and show != "nothing":
            return result
        if show == "parts":
            return {**result, "kind": "ready", "ready": place}
    if places:
        result["kind"] = "other"      # nothing stored says it. What is stored becomes one of the facts to work from.
    return result


def _to_show(ready_id, numbers):
    """Which parts of a ready answer to show, or [] for all of it."""
    parts = [n for n in dict.fromkeys(numbers) if 0 < n <= len(facts.parts(ready_id))]
    nearly_all = len(facts.answer_text(ready_id, only=parts)) > 0.6 * len(facts.answer_text(ready_id))
    return [] if ready_id in ALWAYS_WHOLE or nearly_all or parts == [1] else parts      # [1] is how the whole answer begins anyway


def _ready_id(seen):
    """The ready answer that this question opens, or None."""
    if seen["kind"] == "card" and len(seen["codes"]) == 1:
        return BETTER_THAN_CARD.get(seen["codes"][0])
    return seen["ready"] if seen["kind"] == "ready" else None


def opened(seen):
    """The names of what this question opens: ["smoky-paneer"], ["CH5"], or [] if the answer has to be written."""
    if seen["kind"] == "list":
        return [seen["group"]]
    if seen["kind"] in ("ready", "card", "beep"):
        return [_ready_id(seen)] if _ready_id(seen) else list(seen["codes"])
    return []


def _fit(seen, near):
    """How much of the stored answer to show: ("all", []), ("parts", their numbers), or ("nothing", []) if it doesn't say what they ask."""
    def words(text):
        return {w.rstrip("s") for w in re.findall(r"[a-z]{3,}|\d+", text.lower())} - {w.rstrip("s") for w in SIMPLE_WORDS}

    ready, asked, small = facts.ANSWERS["en"].get(near), words(seen["question"]), words("can and are for microwave oven")
    if near in ALWAYS_WHOLE or (ready and asked - small == words(ready["title"]) - small):
        return "all", []
    stored = facts.numbered(near) if ready else checked_answer(seen)["answer"]
    found = ask(SMALL_MODEL, FITS, f"THEIR QUESTION: {seen['question']}\n\nSTORED ANSWER:\n{stored}",
                {"general": ("yes", "no"), "says_it": ("yes", "no"), "parts": [int], "missing": str}, timeout=20)
    one_thing = found["says_it"] == "yes" and len(found["parts"]) == 1 and found["parts"] != [1] and near not in ONE_DISH
    if (found["general"] == "yes" and not one_thing) or (found["says_it"] == "no" and ready and asked - small <= words(f"{ready['title']} {ready['also']}")):
        return "all", []
    if found["says_it"] == "yes":
        return "parts", _to_show(near, found["parts"]) if ready else []
    print(f"NOT IN THE STORED ANSWER {near or seen['codes']}: {seen['question']} | {found['missing']}")
    return "nothing", []

# ============================================================
# STEP 2: CHECKED ANSWERS, SHOWN AS THEY ARE
# ============================================================

def _column(record, weight):
    """Which of the recipe's weights '300 g' means: '0.3 kg'."""
    m = re.search(r"(\d+(?:\.\d+)?)\s*(kg|g|cups?|ml|pcs|pieces)?", weight.lower())
    if not m:
        return None
    amount = float(m[1]) / (1000 if m[2] == "g" else 1)
    return next((c for c in record["columns"] if re.match(r"\d", c) and float(re.match(r"[\d.]+", c)[0]) == amount), None)


def _titles(ids):
    return [facts.ANSWERS["en"][i]["title"] for i in ids]


def _about(text, sources):
    """Of the sources of a ready answer, those that speak about the same things as this text."""
    def words(t):
        return set(_tokenize(t)) - SMALL_WORDS

    shared = [len(words(text) & words(source["text"])) for source in sources]
    return [source for source, n in zip(sources, shared) if n >= 0.4 * max(shared, default=0)]


def _next_for(code):
    ids = {"CH": ["smoky-chicken", "smoky-paneer"], "bA": ["cake-problems", "own-cake"], "UC": ["defrost", "reheat"], "br": ["racks", "empty"],
           "SL": ["cleaning", "not-working"], "dd": ["tea-milk", "choose-code"], "PS": ["tea-milk", "choose-code"]}
    return ([facts.IT_BEEPED.format(code=code)] if codes.beeps(codes.versions(code)[-1]) else []) + _titles(ids.get(codes.letters_of(code), ["choose-code", "racks"]))


def checked_answer(seen):
    """The stored answer for what was understood, or None if this question needs thinking.
    With "malayalam" too, where that is stored as well."""
    if seen["kind"] == "chat":
        return {"answer": seen["reply"] or "I can help you with your microwave. What would you like to cook?", "sources": [],
                "next": _titles(["codes-all", "smoky-paneer", "vanilla-cake"])}
    if _ready_id(seen):
        ready, parts = facts.ANSWERS["en"][_ready_id(seen)], seen.get("parts") or []
        just_read = seen.get("before") in (facts.answer_text(ready["id"]), facts.answer_text(ready["id"], "ml"))
        text = facts.answer_text(ready["id"], only=parts)
        sources = facts.sources_for(ready["sources"])
        return {"answer": text, "malayalam": facts.answer_text(ready["id"], "ml", parts), "sources": _about(text, sources) if parts else sources,
                "next": _titles([*([ready["id"]] if parts and not just_read else []), *ready["next"]])[:3]}
    if seen["kind"] == "list":
        return {"answer": codes.group_list(seen["group"]), "malayalam": codes.group_list(seen["group"], "ml"), "sources": facts.sources_for(["code-letters"]),
                "next": _titles(["choose-code", "codes-all", "beeps"])}
    if seen["kind"] == "beep":
        code = seen["codes"][0]
        return {"answer": codes.at_the_beeps(code), "sources": facts.sources_for([code, "beeps-end"]), "next": [facts.USE_CODE.format(code=code), *_next_for(code)[1:]]}
    if seen["kind"] == "card":
        if len(seen["codes"]) == 1:
            code = seen["codes"][0]
            return {"answer": codes.cards(code, _column(codes.BY_CODE[code][0], seen["weight"])), "sources": facts.sources_for([code]), "next": _next_for(code)}
        return {"answer": codes.several(seen["codes"]), "malayalam": codes.several(seen["codes"], "ml"),
                "sources": facts.sources_for(seen["codes"]), "next": [facts.USE_CODE.format(code=code) for code in seen["codes"]]}
    return None

# ============================================================
# STEP 3: THINK IT THROUGH
# ============================================================

BUTTON_NAMES = ["STOP/CLEAR", "START", "Micro", "Grill/Combi.", "Conv.", *BUTTONS]

WRITER = f"""You write for {READERS}.

Use ONLY the numbered FACTS. Never add a time, temperature, power level, weight, code or button that is not in them. Facts marked "our best guess" must be worded as "probably" or "we think".

How to write:
- Begin with the direct answer, in one or two short sentences, all of it in bold.
- If they have to do something, give the steps, numbered, one action in each. Say when the food goes in: before START, or after the first beep. Name each beep in the step where it comes.
- If the question needs no steps, give none. Never write out a whole recipe they did not ask for: put "How do I use CH10?" in "next" instead. Compare things in a small table.
- Then answer what they would ask next about this, as short bold questions: what can go wrong, how to tell it is done, what to do if it is not. Only what matters here.
- When a time is a range, tell them to set the shortest time first, look, and add a little more if needed.
- Plain, simple English. Short sentences. Everyday words. Explain any Hindi kitchen word. Do not suggest Hindi.
- Button names in bold, exactly like this: {", ".join(f"**{b}**" for b in BUTTON_NAMES)}. The dial is "the round dial". Codes in bold: **CH1**.
- About 200 words at most, unless they asked for more detail.
- Never mention "facts", "instructions", "excerpts", page numbers or sources. The app shows those itself.

Safety always comes first:
- START on its own is full microwave power. Never tell them to press it alone with a rack, tawa, tin or rod inside. To cook such food longer, use Grill/Combi., or Conv. for baking.
- Metal never goes in with the Micro button. Real charcoal is never used indoors or in the microwave. If there is smoke: switch off, door closed.
- Chicken and meat must be cooked right through.

If "Our advice" covers what they asked, begin with that advice. Say "We think" once, not in every sentence. If nothing covers it, say so once in a few words ("LG doesn't say."), then give the most useful practical help the facts allow. Say nothing about anything else that is missing. Name what they asked that is not covered in "missing", otherwise leave it empty.
For questions about an illness or a diet, say that their doctor should decide, then name the groups of dishes with less oil.
Also return: "used", the numbers of the facts you used, and "next", up to 3 short questions they may want to ask after this, in their own words."""

NEXT_QUESTIONS = f"""You are one of {READERS}. You asked a question and got an answer. You will now do exactly what it says.
What would you still have to ask, to do it right and safely? List at most 3 questions, only ones that would stop you or make it go wrong. Do not list anything the answer already tells you, or that is only nice to know. Do not ask for the whole recipe of a dish: you can ask for that separately. If you can go ahead, or there is nothing to do, return an empty list."""

MISTAKES = """You check an answer against the FACTS it was written from. List only real mistakes, each in one sentence that says how to correct it:
- a step missing or in the wrong order (above all: does the food go in before START, or only after the first beep?)
- a code, button, time, temperature, power level, weight or amount that differs from the facts
- something the facts do not support, or a guess worded as certain
- anything unsafe, such as pressing START alone or using Micro with metal inside
- the question itself is not answered
Do not list matters of style. If there are no mistakes, return an empty list."""

CORE_FACTS = ["start-stop-time", "start-metal", "beeps-end"]  # needed in nearly every answer
CODE_FACTS = ["program-time", "between-weights", "batches", "swap"]  # and in questions about a code


def _numbered(found):
    return "\n\n".join(f"[{i}] ({c['doc']}{', our best guess' if c['kind'] == 'guess' else ''}) {c['text']}" for i, c in enumerate(found, 1))


def tidy(text):
    """Bold inside bold shows stray stars: '**Use **CH1** now.**' becomes '**Use CH1 now.**'"""
    lines = []
    for line in text.strip().split("\n"):
        parts, out, depth = line.split("**"), "", 0
        for before, after in zip(parts, parts[1:]):
            out += before
            opens = out[-1:] in ("", " ", "(", "“", '"', "|") and after[:1] not in ("", " ")
            out += "**" if depth == (0 if opens else 1) else ""
            depth = depth + 1 if opens else max(0, depth - 1)
        lines.append(out + parts[-1] + ("**" if depth else ""))
    return "\n".join(lines)


def think_it_through(seen, index, detailed=False, progress=lambda step: None, missed=()):
    """Draft, ask what the reader would ask next, look that up, look for mistakes, write again.
    The strong model writes the last draft that is allowed, and every draft of a question that was `missed` before."""
    stop_at_the_limit()
    started = time.monotonic()
    chunks, faiss_index, bm25_index = index
    question = seen["question"]
    found = []

    def add(passages):
        new = [c for c in passages if c not in found]
        found.extend(new)
        return new

    progress("look")
    add([codes.as_source(record) for code in seen["codes"] for record in codes.versions(code)])
    add([c for c in chunks if c.get("id") and c.get("id") == seen["ready"]])
    add(facts.sources_for(CORE_FACTS + (CODE_FACTS if seen["codes"] else []) + (["packet-time"] if re.search(r"(?i)\d{3,4} ?W\b|\bpacket\b", question) else [])))
    add(retrieve_many([question, *seen["next"][:3]], chunks, faiss_index, bm25_index))

    notes = ""
    for round_number in range(1, MAX_ROUNDS + 1):
        progress("write" if round_number == 1 else "rewrite")
        strong = missed or round_number == MAX_ROUNDS
        draft = ask(STRONG_MODEL if strong else ANSWER_MODEL, WRITER, f"FACTS\n\n{_numbered(found)}\n\nTHEIR QUESTION: {question}\n"
                    + (f"THEY HAVE JUST READ THIS, so don't repeat it:\n{seen['before'][:2500]}\n\n" if seen.get("before") else "")
                    + "".join(f"THEY WERE SHOWN THIS, and said that it is not what they asked. Begin with what it did not tell them, and never mention it:\n{m['answer'][:1500]}\n\n" for m in missed)
                    + f"THEY WILL PROBABLY ASK NEXT: {' '.join(seen['next'][:3]) or '(you decide)'}\n"
                    + ("They asked for MORE DETAIL than usual: explain every step fully, up to 500 words.\n" if detailed else "") + notes,
                    {"answer": str, "used": [int], "missing": str, "next": [str]}, effort="medium" if strong else "low")
        if not draft["answer"].strip():
            raise RuntimeError("The model sent an empty answer.")
        draft["answer"] = tidy(draft["answer"])
        wrong = check(draft["answer"], found, question)
        if round_number == MAX_ROUNDS:
            break

        progress("next")
        about = f"QUESTION: {question}\n\nANSWER:\n{draft['answer']}"
        try:
            with ThreadPoolExecutor(2) as pool:
                asks = pool.submit(ask, SMALL_MODEL, NEXT_QUESTIONS, about, {"questions": [str]}, 20)
                slips = pool.submit(ask, SMALL_MODEL, MISTAKES, f"FACTS\n\n{_numbered(found)}\n\n{about}", {"mistakes": [str]}, 20)
                questions, mistakes = asks.result()["questions"][:3], slips.result()["mistakes"][:5]
            late = time.monotonic() - started > TIME_LIMIT
            new = add(retrieve_many(questions, chunks, faiss_index, bm25_index, k=NEXT_K)) if questions and not late else []
        except Exception as error:      # the review failed, but there is a draft: use it if its numbers are right
            print(f"REVIEW FAILED: {error}")
            break
        # Once an answer has been rewritten, questions that bring up nothing new can't be answered from what we have.
        if not wrong and not mistakes and (not questions or late or (round_number > 1 and not new)):
            break
        notes = (f"\nYOUR LAST DRAFT:\n{draft['answer']}\n\nWrite it again, better. Keep what is right, and do not make it longer than it needs to be."
                 + (f"\nThey would still have to ask: {' '.join(questions)} Answer these inside the text where the facts allow. Leave the others out, without saying so." if questions else "")
                 + (f"\nA checker found these. Correct each one that the facts confirm: {' '.join(mistakes)}" if mistakes else "")
                 + (f"\nNot in the facts, so remove or correct: {', '.join(wrong)}." if wrong else ""))

    if draft["missing"]:
        print(f"UNANSWERED: {question} | {draft['missing']}")
    if wrong:
        print(f"UNCHECKED: {question} | {', '.join(wrong)}")
        return plain_facts(seen, found)
    sources = []
    for passage in [found[i - 1] for i in dict.fromkeys(draft["used"]) if 0 < i <= len(found)] or found[:RETRIEVAL_K]:
        # A ready answer is not a source itself: show the ones it was written from.
        real = _about(draft["answer"], facts.sources_for(facts.ANSWERS["en"][passage["id"]]["sources"])) if passage["kind"] == "ready" else [passage]
        sources += [s for s in real if s not in sources]
    return {"answer": draft["answer"], "sources": sources, "next": draft["next"][:3]}


def plain_facts(seen, found):
    """When an answer can't be confirmed: LG's own recipe, or the facts themselves."""
    if seen["codes"]:
        return checked_answer({**seen, "kind": "card"})
    best = [c for c in found if c.get("id") and c["kind"] != "ready" and c["id"] not in CORE_FACTS + CODE_FACTS][:4]
    return {"answer": "**I couldn't be sure of my own answer, so here is exactly what I have on this.**\n\n" + "\n\n".join(c["text"] for c in best),
            "sources": best, "next": ["What do all the codes mean?", "How do I choose a code?"]}

# ============================================================
# STEP 4: CHECK THE NUMBERS, CODES AND BUTTONS
# ============================================================

_AMOUNT = r"(?:\d+(?:\.\d+)?\s?[½¼¾⅛]|\d+(?:\.\d+)?|[½¼¾⅛])"
_UNITS = {"temperature": {"°C": 1, "° C": 1, "degrees": 1}, "power": {"W": 1, "watts": 1},
          "time": {"seconds": 1, "second": 1, "sec": 1, "minutes": 60, "minute": 60, "mins": 60, "min": 60, "hours": 3600, "hour": 3600},
          "weight": {"kg": 1000, "g": 1, "grams": 1}, "volume": {"ml": 1, "litres": 1000, "litre": 1000, "L": 1000}}
_MEASURE = re.compile(rf"((?:{_AMOUNT}\s*(?:to|-|–|or|and|,|/)\s*)*)({_AMOUNT})[\s-]*({'|'.join(sorted((re.escape(u) for g in _UNITS.values() for u in g), key=len, reverse=True))})\b")


def _value(text):
    parts = {"½": .5, "¼": .25, "¾": .75, "⅛": .125}
    return sum(parts[c] for c in text if c in parts) + float(re.sub(r"[^\d.]", "", text) or 0)


def measures(text):
    """{'time': {30.0, 120.0}, 'temperature': {180.0}, 'power': {720.0}}, with every number in '2 or 3 minutes'."""
    found = {kind: set() for kind in _UNITS}
    text = re.sub(r"(?i)\bhalf an hour\b", "30 minutes", text.replace("℃", "°C"))
    text = re.sub(r"(?i)\b(one|an|a|two|three)(?= (?:hour|minute|second)s?\b)", lambda m: {"two": "2", "three": "3"}.get(m[1].lower(), "1"), text)
    for before, last, unit in _MEASURE.findall(text):
        kind = next(k for k, units in _UNITS.items() if unit in units)
        found[kind].update(round(_value(n) * _UNITS[kind][unit], 2) for n in [*re.findall(_AMOUNT, before), last])
    return found


def check(answer, found, question=""):
    """What the answer says that its facts (or the question) don't. Empty when all is well."""
    source = "\n".join([question, *(c["text"] for c in found)])
    wrong = [f"code {code}" for code in codes.find_codes(answer) if code not in codes.find_codes(source)]
    known = measures(source)
    for kind, values in measures(answer).items():
        for value in values - known[kind]:
            wrong.append({"temperature": f"{value:g} °C", "power": f"{value:g} W", "weight": f"{value:g} g", "volume": f"{value:g} ml",
                          "time": f"{value / 60:g} minutes" if value >= 60 else f"{value:g} seconds"}[kind])
    for name in re.findall(r"[Pp]ress(?:ing)? \*\*([^*]+)\*\*", answer):
        if name.strip().rstrip(".") not in {b.rstrip(".") for b in BUTTON_NAMES}:
            wrong.append(f"a button called {name}")
    return wrong

# ============================================================
# MALAYALAM
# ============================================================

TRANSLATOR = f"""You translate into Malayalam for two older home cooks in Kerala, who read it standing in front of their LG microwave.
- Write the simple, natural Malayalam that people speak at home, in short sentences. Use the polite form for instructions: അമർത്തുക, വയ്ക്കുക, തിരിക്കുക.
- Say English kitchen words the way Kerala families say them, in Malayalam letters: മൈക്രോവേവ്, ഓവൻ, ഗ്രിൽ, ബീപ്പ്, സ്ക്രീൻ, കോഡ്, റാക്ക്, ഗ്ലൗസ്, ബട്ടൺ.
- Always use these words: round dial = റൗണ്ട് ഡയൽ; tawa = തവ; low rack = ഉയരം കുറഞ്ഞ റാക്ക്; high rack = ഉയരം കൂടിയ റാക്ക്; glass tray = ഗ്ലാസ് ട്രേ; rotating rod = കറങ്ങുന്ന കമ്പി; cake tin = കേക്ക് ടിൻ; batter = മാവ്; marinade = മസാലക്കൂട്ട്; smoky = പുകമണമുള്ള; charcoal = കരി; thin stick = ഈർക്കിൽ; to thaw = ഐസ് കളയുക; to reheat = വീണ്ടും ചൂടാക്കുക; curd = തൈര്; empty = ഒഴിഞ്ഞ; tablespoon = ടേബിൾസ്പൂൺ; teaspoon = ടീസ്പൂൺ; chime = മണിശബ്ദം; the glass in the door = വാതിലിലെ ചില്ല്.
- Keep in English letters, exactly as they are, everything that is printed on the microwave or shown on its screen: the buttons ({", ".join(BUTTON_NAMES)}), all codes (CH1, bA14), End, Pr-H, L, and the model names. Keep LG and Noel in English letters too.
- Keep every number as digits, and the units kg, g, ml, cm, °C and W as they are. Write minutes, seconds, hours, cups and spoons in Malayalam.
- Keep the Markdown exactly as it is: the same lines, numbers, **bold**, headings, tables, links and emoji.
- "It" is nearly always the microwave: say മൈക്രോവേവ് where that is clearer.
- Translate everything. Add nothing and leave nothing out.
Return only the translation."""

_translated = {}


def _lost(english, malayalam):
    """Codes, button names and numbers that a translation dropped or changed."""
    def kept(text):
        names = [*re.findall(r"STOP/CLEAR|\bSTART\b|\bPr-H\b|\bEnd\b", text), *(name for name in BUTTON_NAMES[2:] for _ in range(text.count(f"**{name}**")))]
        return Counter([*names, *codes._CODE.findall(text), *re.findall(r"\{\{[\w:]+\}\}", text), *re.findall(r"\d+(?:\.\d+)?|[½¼¾⅛]", text)])
    before, after = kept(english), kept(malayalam)
    words = {"1": r"\b(?:an?|one|once|each)\b", "2": r"\b(?:two|twice|both)\b", "3": r"\bthree\b", "¾": r"\bthree quarters\b", "4": r"\b(?:four|quarters?)\b", "½": r"\bhalf\b"}
    added = [x for x in after - before if not (x in words and re.search(words[x], english, re.I))]      # "one hour" may become "1 മണിക്കൂർ"
    return ["".join(x) for x in [*(before - after), *added]]


def _shape(text):
    """The kind of each line: a step, a point, a table row, a heading or plain text. Step-by-step cooking needs the same lines in the same places."""
    return [re.match(r"\d+\. |- |\||#+ |", line)[0] or bool(line.strip()) for line in text.strip().split("\n")]


def translate(text):
    """One piece of an answer in Malayalam. It stays in English if a code, a button, a number or a line gets lost."""
    if text not in _translated:
        request = text
        for _ in range(2):
            try:
                malayalam = ask(TRANSLATION_MODEL, TRANSLATOR, request, {"malayalam": str}, 40)["malayalam"].strip()
            except Exception as error:
                print(f"TRANSLATION FAILED: {error}")
                return text
            lost = _lost(text, malayalam) or ([] if _shape(text) == _shape(malayalam) else ["the same lines in the same places"])
            if malayalam and not lost:
                _translated[text] = malayalam
                break
            request = f"{text}\n\n(Your last translation did not keep these as they are: {', '.join(lost)}. Return only the translation.)"
        else:
            print(f"NOT TRANSLATED, because it lost {lost}: {text[:100]}")
            return text
    return _translated[text]


def _pieces(text, size=600):
    """Cuts an answer between paragraphs, so that its parts can be translated at the same time."""
    pieces = []
    for block in text.split("\n\n"):
        if pieces and len(pieces[-1]) + len(block) < size:
            pieces[-1] += "\n\n" + block
        else:
            pieces.append(block)
    return pieces


def in_malayalam(result, progress=lambda step: None):
    """The same answer in Malayalam, with the English beside it as "english"."""
    labels = [facts.question_label(question, "ml") for question in result["next"]]
    pieces = [] if result.get("malayalam") else _pieces(result["answer"])
    todo = pieces + [question for question, label in zip(result["next"], labels) if question == label]
    if todo:
        progress("translate")
    with ThreadPoolExecutor(8) as pool:
        done = dict(zip(todo, pool.map(translate, todo)))
    return {**result, "answer": result.get("malayalam") or "\n\n".join(done[piece] for piece in pieces), "english": result["answer"],
            "labels": [done.get(question, label) for question, label in zip(result["next"], labels)]}

# ============================================================
# THE WHOLE ANSWER
# ============================================================

def answer_question(query, chunks, faiss_index, bm25_index, detail_level="normal", history=None, language="en", progress=None, missed=()):
    """
    Returns {"answer": markdown, "sources": passages, "next": questions to offer, "question": what was understood, "language",
    "opened": names of the stored answers or codes it shows}, and in Malayalam also "english" (the same answer in English) and
    "labels" (the next questions as shown). After a miss, "read_as" is the new reading of the question, in the reader's language.

    history   the messages so far, [{"role", "content"}], without this question
    language  "en" or "ml". A question typed in Malayalam letters is always answered in Malayalam.
    progress  called with "understand", "look", "write", "next", "rewrite" or "translate" as the work goes on
    missed    "This is not what I asked": the earlier tries at this question, [{"question", "answer", "opened"}] in English
    """
    progress = progress or (lambda step: None)
    detailed = detail_level == "detailed"
    progress("understand")
    if missed:
        stop_at_the_limit()
    seen = understand(query, history, missed)
    seen["before"] = history[-1]["content"] if history and history[-1]["role"] == "assistant" and not detailed else ""
    result = checked_answer(seen) if not detailed or seen["kind"] == "chat" else None
    result = result or think_it_through(seen, (chunks, faiss_index, bm25_index), detailed, progress, missed)
    result["opened"] = opened(seen)
    language = "ml" if MALAYALAM_LETTERS.search(query) else language
    if language == "ml":
        result = in_malayalam(result, progress)
    if missed:
        result["read_as"] = translate(seen["question"]) if language == "ml" else seen["question"]
    return {**result, "question": seen["question"], "language": language}


# ============================================================
# A PHOTO: of the screen, a food packet, a dish
# ============================================================

PHOTO = f"""You get a photo from {READERS}, and perhaps their question about it. Say what it shows, and turn it into one question for the app to answer. You do not answer it yourself.

What the microwave's screen can show: a code (letters and a number: {", ".join(codes.GROUPS)}, such as CH1 or bA14), a time counting down, the clock, a power in W, a temperature in °C, a weight, "End" (finished), "Pr-H" (the oven is heating up), "L" (child lock). Its letters are made of straight lines, so they look angular.

Return:
- clear: "no" if the photo is too dark, blurred or far away to read what matters. Otherwise "yes".
- sees: what matters in the photo, in a few plain English words that follow "I can see:", such as "**CH1** on the microwave's screen". Copy letters, codes, numbers and times exactly as printed, and put them in **bold**. Name only what is really there. Never say whether food looks cooked, fresh or safe, or whether a dish is safe to use.
- asks: "cooked" if they want to know whether food is done or safe to eat, or the photo shows cooked or half-cooked chicken, meat or cake and they ask nothing. "dish" if they want to know whether a bowl, plate, tin or lid may go in, or the photo shows only an empty one. Otherwise "other".
- thing: the food or the dish in a few words, such as "chicken pieces" or "a steel bowl".
- question: their question as one complete question in plain English that can be understood without the photo. For a food packet, put in what it says: the food, its weight, the microwave's watts and the time, then ask how to do it in this microwave. If they ask nothing: for a code on the screen, ask how to use that code. For anything else on the screen, ask what it means and what to do. For raw food or ingredients, ask how to cook it."""
PHOTO_SIZE = 1600        # points on the longer side: enough to read the small print on a packet


def _smaller(photo, size=PHOTO_SIZE):
    """The photo upright, not too big, and as a new JPEG: without the place and time that phones store inside."""
    image = ImageOps.exif_transpose(Image.open(photo)).convert("RGB")
    image.thumbnail((size, size))
    clean = Image.new("RGB", image.size)
    clean.paste(image)
    out = io.BytesIO()
    clean.save(out, "JPEG", quality=85)
    return out.getvalue()


def photo_to_show(photo):
    """A small copy as a "data:" address, to be put into the page itself: Streamlit's servers answer with an error for pictures that the
    app stores there. None if it can't be opened."""
    try:
        return "data:image/jpeg;base64," + base64.b64encode(_smaller(photo, 480)).decode()
    except OSError:
        return None


def read_photo(photo, words=""):
    """{"clear", "sees", "asks", "question"}: what is in the photo, and the question that it stands for.
    Whether food is cooked or a dish is safe can't be seen in a photo. The question then becomes how to test it."""
    stop_at_the_limit()
    seen = ask(STRONG_MODEL, PHOTO, f"THEIR QUESTION: {words or '(none)'}",
               {"clear": ("yes", "no"), "sees": str, "asks": ("cooked", "dish", "other"), "thing": str, "question": str}, image=_smaller(photo))
    seen["sees"] = re.sub(r"(?i)^i can see:?\s+", "", seen["sees"].strip())
    if seen["asks"] == "cooked":
        seen["question"] = f"How do I check that {seen['thing'] or 'the food'} is cooked right through, and what do I do if it isn't?"
    elif seen["asks"] == "dish":
        seen["question"] = f"Can I use {seen['thing'] or 'this dish'} in the microwave, and how do I test it?"
    return {**seen, "clear": seen["clear"] == "yes" and bool(seen["question"].strip())}


def answer_photo(photo, words, chunks, faiss_index, bm25_index, history=None, language="en", progress=None):
    """Like answer_question(), for a photo with or without words. Also returns "sees" (what is in the photo), "test_it" (True if they
    asked what no photo can show) and "asked" (the question in words). If the photo can't be read, "answer" is ""."""
    if progress:
        progress("photo")
    seen = read_photo(photo, words)
    language = "ml" if MALAYALAM_LETTERS.search(words) else language
    extra = {"sees": translate(seen["sees"]) if language == "ml" else seen["sees"], "test_it": seen["asks"] != "other",
             "asked": f"{words} (Their photo shows: {seen['sees']}) {seen['question']}".strip()}
    if not seen["clear"]:
        return {"answer": "", "sources": [], "next": [], "question": "", "opened": [], "language": language, **extra}
    return {**answer_question(seen["question"], chunks, faiss_index, bm25_index, history=history, language=language, progress=progress), **extra}


# ============================================================
# WITHOUT OPENAI (no credit left, or it is down): THE NEAREST STORED ANSWERS
# ============================================================

SMALL_WORDS = SIMPLE_WORDS | set("my me can and or in on of it is are was has be get should one no not there this that microwave oven lg any from go inside why when many much long minute minutes".split())

# How everyday Malayalam words begin, and the English word the names use.
KITCHEN_WORDS = dict(pair.split(" ", 1) for pair in (
    "ചോറ rice|അരി rice|ചൂടാ heat warm|തിളപ്പി boil|പുഴുങ boiled|പനീ paneer|ടിക്ക tikka|തന്തൂ tandoori|തന്ദൂ tandoori|ഗ്രിൽ grilled|സാമ്പാ sambar|ചിക്ക chicken|കോഴി chicken|കേക്ക cake|മുട്ട egg|പാൽ milk|പാലി milk|വെള്ള water|ചായ tea|കാപ്പി coffee|പുക smoke|സ്മോക്ക smoky|"
    "മീൻ fish|മീന fish|ഇറച്ചി meat|കറി curry|ബീപ്പ beeped|വൃത്തി clean|കഴുക clean|മണം smell|നാറ്റ smell|സ്റ്റീൽ steel|പാത്ര bowl|പ്ലാസ്റ്റി plastic|ഉരുളക്കിഴങ്ങ potatoes|പച്ചക്കറി vegetables|"
    "ഫ്രീസ frozen|ഐസ frozen|കറന്റ current went|നിർത്ത stop|സമയ time|പോപ്കോ popcorn|പോപ്‌കോ popcorn|പപ്പട papad|കരിഞ്ഞ burnt|കരി charcoal|കരിമീ fish|നടു middle|വെന്ത cooked|വേവാ cooked|വേവി cooked|എണ്ണ oil|പ്രവർത്തി working|"
    "അപ്പ appam|പുട്ട puttu|ഇഡ്ഡലി idli|ദോശ dosa|കമ്പി rod|തവ tawa|റാക്ക rack|ചോക്ലേ chocolate|"
    "പാൽക്കുപ്പ baby milk bottle|പുറത്തി outside|പേസ്മേ pacemaker|രാത്രി overnight|കുഞ്ഞ baby|കുപ്പി bottle|തീയ fire|തീപി fire|പിടിച്ച fire|ശബ്ദ noise|ഫാൻ fan|ക്ലോക്ക clock|ചട്ടി clay pot|മൺ clay pot|ചപ്പാത്ത chapati").split("|"))
SMALL_BEGINNINGS = ("മൈക്രോവേവ", "ഉപയോഗിക്ക", "എങ്ങനെ", "എന്ത", "ചെയ്യ", "ഉണ്ടാക്ക")      # microwave, use, how, what, do, make


WORD = re.compile(r"[a-z0-9]+|[\u0d00-\u0d7f\u200c]+")


def _in_english(query):
    """The kitchen words of a Malayalam question in English: "പനീർ ഗ്രിൽ ചെയ്യണം" gives "paneer grilled"."""
    begins = [(word, [start for start in KITCHEN_WORDS if word.startswith(start)]) for word in WORD.findall(query.lower())]
    return " ".join(KITCHEN_WORDS[max(starts, key=len)] if starts else word for word, starts in begins if starts or word.isascii())


def _triples(text):
    """Its telling words in pieces of three letters, so "bake", "baking" and "bakin", or two forms of a Malayalam word, still look alike."""
    words = [w for w in WORD.findall(text.lower()) if w not in SMALL_WORDS and not w.startswith(SMALL_BEGINNINGS)]
    return Counter(f" {w} "[i:i + 3] for w in words for i in range(len(w)))


def _likeness(query, names):
    """How much the question looks like each name, from 0 to 1: [("make popcorn", "popcorn-papad")] gives {"popcorn-papad": 0.7}."""
    names = [(_triples(name), opens) for name, opens in names]
    common = Counter(piece for pieces, _ in names for piece in pieces)

    def weigh(pieces):
        weights = {p: (1 + math.log(n)) * math.log(1 + len(names) / (1 + common[p])) for p, n in pieces.items()}
        length = math.sqrt(sum(w * w for w in weights.values()))
        return {p: w / length for p, w in weights.items()}

    likeness, names = {}, [(weigh(pieces), opens) for pieces, opens in names]
    for asked in (weigh(_triples(query)), weigh(_triples(_in_english(query)))):
        for pieces, opens in names:
            likeness[opens] = max(likeness.get(opens, 0), sum(asked[p] * w for p, w in pieces.items() if p in asked))
    return likeness


def nearest(query, k=4):
    """The ready answers and codes whose names look most like the question, best first."""
    names = [(name, a["id"]) for answers in facts.ANSWERS.values() for a in answers.values() for name in [a["title"], *re.split("[;,]", a["also"])]]
    names += [(name, BETTER_THAN_CARD.get(r["code"], r["code"])) for r in codes.RECORDS for name in (r["name"], r["plain"], codes.in_language(r["plain"], "ml"))]
    likeness = _likeness(query, names)
    return sorted((o for o in likeness if likeness[o] >= 0.2), key=likeness.get, reverse=True)[:k]


def _likely_part(query, ready_id):
    """The one part of a ready answer that looks clearly more like the question than the title and the first part do: [its number], or [] for all of it."""
    openings, texts = [], []
    for answers in facts.ANSWERS.values():
        lines = answers[ready_id]["text"].split("\n")
        openings.append((answers[ready_id]["title"], 1))
        for number, (first, own) in enumerate(facts.parts(ready_id), 1):
            texts.append((" ".join(lines[n] for n in own), number))
            bold = re.search(r"\*\*(.+?)\*\*", lines[first])
            if bold and number > 1:
                openings.append((bold[1], number))
    openings, texts = _likeness(query, openings), _likeness(query, texts)
    score = {number: openings.get(number, 0) + texts[number] for number in texts}
    best = max(score, key=score.get)
    return _to_show(ready_id, [best]) if score[best] >= max(0.5, score[1] + 0.15) else []


def as_buttons(names, language="en"):
    """The questions that open these ready answers and codes, and how the buttons show them."""
    ready = facts.ANSWERS["en"]
    return ([ready[n]["title"] if n in ready else facts.USE_CODE.format(code=n) for n in names],
            [facts.question_label(ready[n]["title"], language) if n in ready else f"{n}: {codes.in_language(codes.BY_CODE[n][0]['plain'], language)}" for n in names])


def offline_answer(query, language="en"):
    """The nearest stored answer, with the next nearest as buttons. None if nothing is near."""
    seen, found, others = quick_match(query), codes.find_codes(query), []
    if not seen and len(found) == 1:
        seen = {"kind": "beep" if re.search("beep|ബീപ്പ", query.lower()) else "card", "codes": found}
    if not seen:
        best, *others = nearest(query) or [None]
        if not best:
            return None
        seen = {"kind": "ready", "ready": best, "parts": _likely_part(query, best)} if best in facts.ANSWERS["en"] else {"kind": "card", "codes": [best]}
        others = [best, *others] if seen.get("parts") else others      # a button for the whole answer
    seen = {"ready": "", "codes": [], "group": "", "weight": "", "reply": "", **seen}
    result = {**checked_answer(seen), "language": "en", "opened": opened(seen)}
    if language == "ml" and result.get("malayalam"):
        result = {**result, "answer": result["malayalam"], "english": result["answer"], "language": "ml"}
    if others:
        result["next"], result["labels"] = as_buttons(others, language)
    else:
        result["labels"] = [facts.question_label(question, language) for question in result["next"]]
    return result

# ============================================================
# VOICE QUESTIONS (speech-to-text)
# ============================================================
# Reading answers aloud is done by the phone's own voice: see read_aloud.py.

TRANSCRIPTION_MODEL = "gpt-transcribe"
SPOKEN_LANGUAGES = ["en", "ml"]  # English and Malayalam


def transcribe_audio(audio_file):
    """Transcribes a recorded question. `audio_file` is any file-like object
    the OpenAI SDK accepts (e.g. what st.audio_input returns)."""
    response = client.audio.transcriptions.create(
        model=TRANSCRIPTION_MODEL,
        file=audio_file,
        extra_body={"languages": SPOKEN_LANGUAGES},
    )
    return response.text


def synthesize_speech(text):
    """Kept only so the archived screens still start. OpenAI closes its
    text-to-speech service on 6 January 2027, so there is no audio to return;
    the current screen uses the phone's own voice instead (read_aloud.py)."""
    return None

# ============================================================
# COMMAND LINE
# ============================================================

EXIT_COMMANDS = {"exit", "quit", "q"}


def main():
    faiss_index, bm25_index, chunks = load_or_build_index()
    history = []

    print("\nSystem ready.")
    print("Ask a question about the microwave, or type 'exit' to quit.\n")

    while True:
        query = input("Ask a question (or 'exit' to quit): ").strip()

        if not query:
            continue  # don't waste an API call on an empty Enter press

        if query.lower() in EXIT_COMMANDS:
            print("\nGoodbye!")
            break

        result = answer_question(query, chunks, faiss_index, bm25_index, history=history)
        history += [{"role": "user", "content": query}, {"role": "assistant", "content": result["answer"]}]

        print("\n========================")
        print("ANSWER")
        print("========================\n")
        print(result["answer"])
        print()  # blank line before the next prompt, for readability


if __name__ == "__main__":
    main()
