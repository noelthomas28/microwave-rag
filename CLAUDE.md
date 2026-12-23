# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What this is

A Streamlit chat app ("Ask Your Microwave") that answers questions about an LG microwave of the MJ2887 family. Its readers are
older, not technical, and standing in front of the microwave. Simple English by default, Malayalam as an option.

Answers come from checked facts, never from the model's own knowledge: all 301 menu codes from LG's manual, about 95 facts with their
sources, and 34 answers written in advance. Common questions get those stored answers word for word. Only the rest is written by AI,
from the same facts, and every code, button and number in it is checked before it is shown.

## Commands

```bash
# Setup
python -m venv venv && source venv/bin/activate
pip install -r requirements.txt

# Run the app (the deployed UI, via the app/streamlit_app.py shim)
streamlit run app/streamlit_app.py
streamlit run app/archived/streamlit_app_v2.py      # an earlier UI; v1 as well
python app/rag_engine.py                            # questions and answers in the terminal

# Checks
venv/bin/python tests/check_codes.py                # the 301 codes: free, a second
venv/bin/python tests/check_answers.py --free       # ready answers, routing logic, the backup without OpenAI: free, a few seconds
venv/bin/python tests/check_answers.py --routes     # does each of 155 questions open the right answer? about 5 US cents
venv/bin/python tests/check_answers.py --think      # 8 questions worked out by the AI: about 20 US cents

# After changing data/answers.md, data/knowledge.json or data/codes.json: update the index (well under 1 US cent)
venv/bin/python -c "import sys; sys.path.insert(0, 'app'); import rag_engine as r; r.load_or_build_index()"
```

**The paid checks spend the same OpenAI credit that the live app runs on.** Testing has emptied it once, and the app could not answer.
Say what a round will cost and ask before running it. Don't run more than two groups of tests at once (limit: 2 million tokens a minute).

Needs `OPENAI_API_KEY` in `.env` (local) or in Streamlit's secrets (live); see `get_secret()`. An optional `APP_PIN` turns on a PIN page.

## Architecture

| File | What it does |
|---|---|
| `app/rag_engine.py` | Answers a question. Used by every UI version |
| `app/codes.py` | The 301 menu codes as clear cards, lists and "it beeped" steps. No AI |
| `app/facts.py` | Loads the facts and ready answers, and cuts a ready answer into parts |
| `app/manual_text.py` | Reads LG's PDF. LG prints codes in a font whose letters are stored differently ("CH2" as "CHz"); this undoes it |
| `app/read_aloud.py` | Reads answers aloud with the phone's own voice: free, no OpenAI |
| `app/screen_text.py` | Every word on the screen, in English and Malayalam |
| `app/streamlit_app.py` | The deployment entry point, see below |
| `app/streamlit_app_v3.py`, `theme_v3.py`, `effects_v3.py` | The current screen |
| `tools/build_codes.py` | Makes `data/codes.json` from the PDF and `tools/code_notes.json` (meanings and corrections, by hand) |
| `tools/translate.py` | Puts new or changed ready answers and code lists into Malayalam |

**`app/streamlit_app.py`** is a shim. Streamlit Community Cloud and `.devcontainer/devcontainer.json` both hardcode this filename. Its only
job is `runpy.run_path("streamlit_app_v3.py")`. It must be `run_path`, not `import`: Streamlit reruns the file on every click within one
process, and an imported module runs only the first time, which gave a blank page after the first click. Don't put UI code in it.

### How a question is answered (`answer_question`)

1. **`understand()`** reads the question with the last few messages ("it beeped, what now?") and picks a kind: `ready`, `card` (codes),
   `beep`, `list`, `chat` or `other`. `quick_match()` handles exact titles and codes first, without AI.
2. **`_fit()`** is the one check before a stored answer is shown. It returns all of it, only the parts that answer a narrow question
   ("baby's bottle?" gets that paragraph, and a button to the whole answer), or nothing, and then the question is thought through.
   `ALWAYS_WHOLE` answers (smoke and fire) are never cut. `MORE_ABOUT` says where to look when LG's recipe leaves something open.
   A question about two codes ("CH10 or CH15?") never gets a paragraph about only one of them; it is thought through, so both are compared.
3. **`checked_answer()`** shows stored text as it is, without AI, within a few seconds.
4. **`think_it_through()`** is for everything else, about 20 to 35 seconds: look up facts, draft, list what the reader would ask next and any
   mistakes, look those up, write again. It stops when nothing is left, after `MAX_ROUNDS`, or after `TIME_LIMIT` seconds.
   Then `check()` compares every code, button, temperature, power, weight and time with the facts. If that keeps failing, the app
   shows the facts themselves (`plain_facts()`).
5. **`in_malayalam()`** translates what isn't stored in Malayalam. `_lost()` makes sure that no code, button or number goes missing.

The answer is a dict: `answer`, `sources`, `next` (questions offered as buttons), `labels`, `language`, and `english` for a Malayalam answer.

### Which AI model does what

| Constant in `rag_engine.py` | Model | Used for |
|---|---|---|
| `SMALL_MODEL` | `gpt-6-luna` | Reading every question, choosing which parts fit, listing next questions and mistakes |
| `ANSWER_MODEL` | `gpt-6.1-terra` | Writing the answers that aren't stored, and translating into Malayalam |
| `EMBEDDING_MODEL` | `text-embedding-3-small` | The index. Changing it means embedding everything again |
| `TRANSCRIPTION_MODEL` | `gpt-transcribe` | Voice questions |

All text calls go through `ask()`, so changing a model or provider is contained there. A common question costs about 0.03 US cents, a thought-through
one about 2.5. Terra writes because Luna once put a cooking step in the wrong order. After changing a model, run `--routes` and `--think`.

### When OpenAI is down or out of credit (`offline_answer`)

The app still opens, and shows the nearest stored answer or paragraph, found by comparing words (`nearest()`, `_likely_part()`;
`KITCHEN_WORDS` links everyday Malayalam words to English). The nearest others are buttons. The list of codes needs no AI at all.

### Index (`load_or_build_index`, `retrieve_many`)

Passages are the code records, facts, ready answers and the manual's non-recipe pages. FAISS (meaning) and BM25 (words) are combined with
Reciprocal Rank Fusion. Only new or changed passages are embedded again. If that fails, the last saved index is used.

### Screen

- The theme (light or dark) is read on the server with `st.context.theme.type`, because Streamlit doesn't expose it to CSS.
- Streamlit keeps pulling a page with a chat box down to its end. The first script in `streamlit_app_v3.py` stops that, and `hold_page()` puts
  the page where it should be: at the top when it opens, at the question when an answer arrives. Any touch ends it.
- The language is kept in the address (`?language=മലയാളം`), so a home-screen shortcut opens in the language it was saved in.
- "What are you cooking?" and the PIN are forms, so Enter works on a phone.
- Errors are put into plain words (`problem_text()`), with a stored answer below them.
- The scripts are added with `st.components.v1.html`, which Streamlit is removing. `requirements.txt` pins a version that still has it (1.59.1), so
  replace those calls (with `st.iframe`) before moving to a newer Streamlit.

## Changing what the app says

- **A ready answer:** edit `data/answers.md` (its header explains the form), run `--free`, then `tools/translate.py`, which keeps the
  earlier Malayalam wording where the English is unchanged. Read the Malayalam. Update the index.
- **A fact:** `data/knowledge.json`. Each has its source, link and `kind`, from LG's manual down to "our best guess". The app shows them.
- **A code:** correct `tools/code_notes.json`, run `tools/build_codes.py` (needs the PDFs) and `tests/check_codes.py`.
- **Words on the screen:** `app/screen_text.py`, both languages by hand.

Rules that must hold:

- Only facts read on the page itself, never from a search summary. LG's manual comes first. If sources differ on safety, the stricter one wins.
- **START** on its own is full microwave power: never with metal inside. Real charcoal only outdoors. Never suggest filling the microwave with smoke.
- "The first beep" of a cake code means that the oven is hot, not that the cake is done. Say in every recipe when the food goes in.
- A paragraph or bullet that begins in **bold** can be shown alone, so it must make sense alone, warnings included.
- Short sentences, everyday words. Explain LG's Hindi dish names, and don't offer Hindi. Codes, buttons and numbers stay in English everywhere.

## UI versions

The current version and the archived `v1` and `v2` share one backend (`rag_engine.py`) and one on-disk index, so they give the
same answers. (The dated folder below is the exception: it has its own.) `v1` and `v2` are English only, and no longer read aloud (OpenAI's voices close on
6 January 2027, so `synthesize_speech()` returns nothing). Versions are numbered
(`v1`, `v2`, `v3`, ...) in the order they were built; whichever one is current lives directly
under `app/` and is what `app/streamlit_app.py` (the deployment shim, see "Architecture") runs.
Nothing live imports the versions in `app/archived/`: they're kept only for reference/rollback. `v1` and `v2` are single files, and each
carries a small `sys.path` bootstrap to find `rag_engine.py` up in `app/`. From 4 August 2026 on, a version is archived as a
complete dated folder instead (see "Publishing a big change" below).

- **`app/streamlit_app_v3.py`** (current) / **`app/theme_v3.py`** / **`app/effects_v3.py`** — a
  fuller Apple/Google-Antigravity-inspired redesign: a full-bleed hero landing moment, a
  scroll-revealed "capabilities showcase" card grid, an editorial type scale, and a cursor-glow
  (desktop) / tap-ripple + scroll-driven ambient drift (touch) effect scoped to the hero, plus the
  same spotlight effect on the capability cards, cooking-mode card, example-question tiles, and
  feature pills. Preserves every feature of `v2` (PIN gate, sidebar tips/toggles, cooking-mode
  search, voice input, source excerpts, follow-up/detail buttons, conversation export) and adds the
  language switch, the list of codes, source labels and progress notes. Every word on the screen is in
  `screen_text.py`, in English and Malayalam. Styling comes from three places: `.streamlit/config.toml` (native widget
  colors, the Inter font, button/corner radii), `theme_v3.py`'s `inject_theme_v2(is_dark)`
  (everything `config.toml` can't reach — hero, cards, pills, animations, the glow/reveal CSS;
  function name kept as `inject_theme_v2` from before this renaming pass, harmless), and
  `effects_v3.py`'s `inject_cursor_effects()` / `inject_scroll_reveal()` (the cursor-glow/ripple
  and `IntersectionObserver` scroll-reveal JS, injected via `components.html`). `theme_v3.py`
  intentionally inlines its base color/radius/spacing tokens rather than importing them from
  `app/archived/theme_v2.py` — archived files are frozen snapshots, not a live dependency.
- **`app/archived/2026-08-04/`** — the whole app as it was live from 4 August 2026: the first `v3` screen, with its own
  `rag_engine.py` and index. Exact copies, so don't edit them. Start it from inside that folder; its `README.md` says how, and why
  not to cook from its answers.
- **`app/archived/streamlit_app_v2.py`** / **`app/archived/theme_v2.py`** — the previous live UI:
  an Apple-inspired redesign (bigger typography, glass-card surfaces, staggered fade-in
  animations, a two-column example-question grid). Styled via `theme_v2.py`'s
  `inject_theme(is_dark)`.
- **`app/archived/streamlit_app_v1.py`** — the original UI, before any redesign. Styles itself
  with an inline `st.markdown(f"""<style>...""")` block computed from `_is_dark`-branched Python
  variables; no separate theme file.

**Note:** `.streamlit/config.toml` applies to any Streamlit app run from this repo, so it subtly
restyles every version (native widget colors/font/radius only) regardless of which one is current.

**Publishing a big change or a new version** (e.g. a `v4`): first archive what is live as a complete dated folder,
`app/archived/YYYY-MM-DD/`, named after the day that version went live. Copy `app/` (without `archived/`), `data/` (without the PDFs),
`.streamlit/config.toml` and `requirements.txt` exactly as they are in the live commit (`git show <commit>:<path>`), and add a short `README.md`
as in `2026-08-04`. Build a `v4` beside the current version under `app/` without touching the current files. When it's ready, change the one
`runpy.run_path()` line in `app/streamlit_app.py`, remove the old version's own files from `app/`, and update this section.

## Deployment

Streamlit Community Cloud runs `app/streamlit_app.py` from `main`: **a push to `main` is what makes a change live.** Then reboot the app from its
"Manage app" menu, because Streamlit keeps imported files and data in memory. GitHub Codespaces uses the same entry point
(`.devcontainer/devcontainer.json`). The app sleeps after 12 hours without visitors, and wakes up at the press of a button.
`.github/workflows/keep-alive.yml` was meant to prevent that, but it doesn't work and is switched off on GitHub.

- Commit and push only when the owner asks. The repository is public: no keys, no private details.
- Before a push: both free checks, and archive the live version if the change is big (see "UI versions").
- After the reboot, which the owner does: ask the live app about smoky paneer, a vanilla cake and "CH10 or CH15?", and one question in Malayalam.

OpenAI retires models, and the app stops answering when it does. The models are at the top of `rag_engine.py` (see "Which AI model does what"),
with a link to the shutdown dates.

## Data

`data/*.pdf` (LG's manuals) are gitignored and exist only on the developer's computer. Everything made from them is committed: `codes.json`,
`faiss_index.bin`, `chunks.pkl`. The live app never needs the PDFs. If the index must be rebuilt from nothing, do it on a computer that has them.

## Where things stand (23 December 2026)

The answers are finished and live. Still open:

- **Not tried on a real phone:** voice questions, spoken Malayalam and reading aloud. A phone may have no Malayalam voice.
- **Malayalam:** no fluent speaker has read `data/answers_ml.md` yet.
- **The exact model is unknown.** Only CH2, CH22 and CH23 depend on it (rotating rod or not), so the app shows both versions.
- **CH1 for smoky paneer** follows LG's recipe, but nobody has test-cooked it since the answer was written.

Planned next, in this order: new features (first, how the app picks its AI model), then a new design and a phone app that replaces Streamlit. So keep
new logic out of the Streamlit files, and don't polish the current screen. A phone app must never contain the OpenAI key.

Update this section when one of these changes.
