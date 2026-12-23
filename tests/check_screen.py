"""
Does the current screen start, and do its buttons work? Without AI: every call to OpenAI fails on purpose here, as when
OpenAI is down. Free, about ten seconds.

    venv/bin/python tests/check_screen.py
"""

import contextlib
import io
import logging
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "app"))
os.environ["NTFY_TOPIC"] = ""       # no messages to Noel's phone from here
import rag_engine as engine  # noqa: E402
from screen_text import TEXT  # noqa: E402
from streamlit.testing.v1 import AppTest  # noqa: E402

logging.disable(logging.WARNING)     # Streamlit's notices
problems = []
real_index = engine.load_or_build_index()


def check(right, problem):
    if not right:
        problems.append(problem)


class Down:
    """OpenAI that never answers."""
    def __getattr__(self, name):
        raise ConnectionError("OpenAI is down")


def opened(**address):
    screen = AppTest.from_file(str(ROOT / "app" / "streamlit_app_v3.py"), default_timeout=60)
    for key, value in address.items():
        screen.query_params[key] = value
    screen.run()
    check(not screen.exception, f"{address}: {[e.value for e in screen.exception]}")
    return screen


def shown(screen):
    return "\n".join(part.value for kind in (screen.markdown, screen.info, screen.caption) for part in kind)


def press(screen, key):
    button = next((b for b in screen.button if b.key == key), None)
    check(button, f"no button {key!r}")
    if button:
        button.click().run()
        check(not screen.exception, f"{key}: {[e.value for e in screen.exception]}")


def ask(screen, question):
    screen.chat_input[0].set_value(question).run()
    check(not screen.exception, f"{question}: {[e.value for e in screen.exception]}")


engine.client = Down()
engine.load_or_build_index = lambda: real_index
MALAYALAM = "മലയാളം"

with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
    screen = opened()
    ask(screen, "How do I make smoky paneer?")
    check("CH1" in shown(screen), "the stored answer doesn't open without AI")
    press(screen, "cook_1")
    for step in range(1, 7):
        press(screen, "step_next")
        check(f"Step {step} of 6" in shown(screen), f"smoky paneer: step {step} doesn't open")
    press(screen, "step_next")
    check(TEXT["cook_enjoy"][0] in shown(screen), "smoky paneer: no last screen")
    press(screen, "step_back")
    ask(screen, "How do I bake a cake?")
    check("bA14" in shown(screen), "a question while cooking gets no answer")
    check(any(b.key == "cook_3" for b in screen.button), "while one recipe is open, another offers no steps")
    press(screen, "return_below")
    check("Step 6 of 6" in shown(screen), "the way back leads to another step")
    press(screen, "step_close")
    check("cook" not in screen.query_params, "a closed recipe stays in the address")

    screen = opened()
    ask(screen, "how long do i fry plantain")
    check(TEXT["saved_answer"][0] in shown(screen) or TEXT["no_saved_answer"][0] in shown(screen), "no saved answer when OpenAI is down")
    press(screen, "missed_btn")

    now = int(time.time())
    check("Step 3 of 6" in shown(opened(cook="smoky-paneer", step="3", at=str(now - 60 * 60))), "a reload loses the step")
    check("Step 3 of 6" not in shown(opened(cook="smoky-paneer", step="3", at=str(now - 13 * 60 * 60))), "yesterday's recipe opens again")
    check(TEXT["cook_in_english"][1] in shown(opened(cook="CH1", step="1", language=MALAYALAM)), "no steps in English when the translation fails")
    opened(cook="nonsense", step="99", part="7")
    opened(cook="vanilla-cake", step="99", part="7")
    check(TEXT["cook_rod"][0] in shown(opened(cook="CH22")), "CH22 doesn't ask about the rotating rod")

print("PROBLEMS:\n" + "\n".join(map(str, problems)) if problems else "The screen works.")
sys.exit(bool(problems))
