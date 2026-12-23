"""
Does the app still work? Runs once a week by itself, in the private GitHub repository "microwave-check" (its workflow is
.github/workflows/weekly.yml there). If anything here fails, GitHub sends Noel an email. By hand:

    venv/bin/python tests/weekly_check.py        (under 1 US cent)

It runs the three free checks, asks each AI model one tiny question, tries the search and the voice questions, and reads
OpenAI's list of models that will be switched off, so that there are weeks of warning instead of an app that stops.
"""

import io
import math
import re
import struct
import subprocess
import sys
import urllib.request
import wave
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "app"))
import rag_engine as engine  # noqa: E402

SHUTDOWNS = "https://developers.openai.com/api/docs/deprecations.md"
TEXT_MODELS = sorted({engine.SMALL_MODEL, engine.ANSWER_MODEL, engine.STRONG_MODEL, engine.TRANSLATION_MODEL})
ALL_MODELS = [*TEXT_MODELS, engine.EMBEDDING_MODEL, engine.TRANSCRIPTION_MODEL]


def free_check(*command):
    done = subprocess.run([sys.executable, *command], cwd=ROOT, capture_output=True, text=True)
    if done.returncode:
        raise RuntimeError((done.stdout + done.stderr)[-1500:])


def text_model(model):
    """Asked directly, without ask(): its stand-in would hide that this one is gone."""
    reply = engine.client.chat.completions.create(model=model, messages=[{"role": "user", "content": "Reply with the word yes."}], reasoning_effort="low")
    if "yes" not in (reply.choices[0].message.content or "").lower():
        raise RuntimeError(f"it answered {reply.choices[0].message.content!r}")


def search():
    faiss_index, bm25_index, chunks = engine.load_or_build_index()
    found = engine.retrieve_many(["How do I make smoky paneer?"], chunks, faiss_index, bm25_index)
    if not any("CH1" in str(passage) for passage in found):
        raise RuntimeError("the search no longer finds CH1 for smoky paneer")


def voice():
    """One second of a tone. What it hears doesn't matter, only that the model answers."""
    sound = io.BytesIO()
    with wave.open(sound, "wb") as file:
        file.setnchannels(1)
        file.setsampwidth(2)
        file.setframerate(16_000)
        file.writeframes(b"".join(struct.pack("<h", int(9_000 * math.sin(i / 6))) for i in range(16_000)))
    engine.transcribe_audio(("question.wav", sound.getvalue()))


def announced(page, models):
    """{model: date} for each of our models in the page's columns of affected models."""
    found, column = {}, None
    for line in page.splitlines():
        if not line.lstrip().startswith("|"):
            column = None
            continue
        cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
        if column is None:
            column = next((i for i, cell in enumerate(cells) if "affected" in cell.lower()), -1)
        elif 0 <= column < len(cells):
            for model in models:
                if model in re.findall(r"`([^`]+)`", cells[column]):
                    found[model] = cells[0].strip("* ")
    return found


def shutdowns():
    request = urllib.request.Request(SHUTDOWNS, headers={"User-Agent": "Mozilla/5.0"})
    page = urllib.request.urlopen(request, timeout=30).read().decode()
    if len(re.findall(r"(?m)^\s*\|.*`gpt-", page)) < 5 or "affected" not in page.lower():
        raise RuntimeError(f"this page looks different now, so read it yourself: {SHUTDOWNS}")
    found = announced(page, ALL_MODELS)
    if found:
        dates = ", ".join(f"{model} on {date}" for model, date in found.items())
        raise RuntimeError(f"OpenAI will switch off {dates}. Choose another model at the top of app/rag_engine.py. See {SHUTDOWNS}")


CHECKS = {
    "the menu codes": lambda: free_check("tests/check_codes.py"),
    "the ready answers": lambda: free_check("tests/check_answers.py", "--free"),
    "the screen": lambda: free_check("tests/check_screen.py"),
    **{f"the model {model}": lambda model=model: text_model(model) for model in TEXT_MODELS},
    "the search": search,
    "voice questions": voice,
    "announced shutdowns": shutdowns,
}


def run(name):
    try:
        CHECKS[name]()
        return name, None
    except Exception as error:
        return name, f"{type(error).__name__}: {error}"


if __name__ == "__main__":
    with ThreadPoolExecutor(4) as pool:
        results = list(pool.map(run, CHECKS))
    for name, problem in results:
        print(f"{'FAILED' if problem else 'ok':7}{name}" + (f"\n       {problem}" if problem else ""))
    print(f"Checked on {datetime.now():%d %B %Y}.")
    sys.exit(any(problem for _, problem in results))
