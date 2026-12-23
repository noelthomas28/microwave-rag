"""
Reads LG's manual the way a person sees it.

LG prints menu codes (CH1, bA14 ...) in a font that imitates the microwave's screen. Inside
the PDF those characters are stored as different letters ("CH2" is stored as "CHz"), so
ordinary text extraction loses every code. This module undoes that, using the font name.
"""

import re

# The buttons exactly as printed on the microwave, and the code letters found under each.
BUTTONS = {
    "Healthy Heart": ["HH"],
    "Charcoal/Indian Cuisine": ["CH", "IC", "SC", "rd", "CC"],
    "Indian Roti Basket/Ghee": ["br", "Gh"],
    "Diet Fry/Low Calorie": ["dF", "HP", "So", "Co"],
    "Pasteurize Milk/Tea/Dairy Delight": ["PS", "dd", "PA", "CU"],
    "Kids' Delight/Cooking Aid/Steam Clean": ["CF", "bA", "UC", "SL"],
}
CATEGORY_NAMES = {
    "HH": "Healthy Heart", "CH": "Charcoal", "IC": "Indian Cuisine", "SC": "Sweet Corner",
    "rd": "Rice Delight", "CC": "Chatpat Corner", "br": "Indian Roti Basket", "Gh": "Ghee",
    "dF": "Diet Fry", "HP": "Health Plus", "So": "Soup", "Co": "Continental",
    "PS": "Pasteurize Milk", "dd": "Tea", "PA": "Paneer", "CU": "Curd",
    "CF": "Child's Favourite", "bA": "Bakery", "UC": "Cooking Aid", "SL": "Steam Clean",
}
CODE_COUNTS = {
    "HH": 30, "CH": 25, "IC": 26, "SC": 15, "rd": 15, "CC": 10, "br": 25, "Gh": 1,
    "dF": 25, "HP": 25, "So": 18, "Co": 24, "PS": 1, "dd": 5, "PA": 1, "CU": 2,
    "CF": 25, "bA": 15, "UC": 12, "SL": 1,
}
BUTTON_FOR = {letters: button for button, group in BUTTONS.items() for letters in group}

# How the screen font's letters are stored in the PDF.
_STORED_LETTERS = {
    "HH": "HH", "CH": "CH", "[H": "CH", "IC": "IC", "1C": "IC", "I[": "IC", "1[": "IC",
    "sC": "SC", "s[": "SC", "rd": "rd", "CC": "CC", "[[": "CC", "br": "br", "6h": "Gh",
    "ηh": "Gh", "dF": "dF", "HP": "HP", "so": "So", "Co": "Co", "[o": "Co", "Ps": "PS",
    "dd": "dd", "PA": "PA", "CU": "CU", "[U": "CU", "CF": "CF", "[F": "CF", "bA": "bA",
    "UC": "UC", "U[": "UC", "sL": "SL",
}
_STORED_DIGITS = {"O": "0", "o": "0", "z": "2", "s": "5", "G": "9", "Q": "9", "I": "1", "l": "1"}


def decode_screen_text(stored):
    """'CHz' -> 'CH2', 'bA1s' -> 'bA15'. Anything that isn't a code is returned unchanged."""
    stored = stored.replace(" ", "")
    if stored == "C13":  # LG's own misprint on page 65
        return "CH13"
    letters = _STORED_LETTERS.get(stored[:2])
    digits = "".join(_STORED_DIGITS.get(c, c) for c in stored[2:])
    if letters and (digits.isdigit() or not digits):
        return letters + digits
    return stored


def page_runs(page):
    """The page as (x position, is it a code?, is it bold?, text) pieces, in reading order."""
    runs, pending = [], []

    def flush(x=0):
        if pending:
            runs.append((pending[0][0], True, False, decode_screen_text("".join(t for _, t in pending))))
            pending.clear()

    def visit(text, cm, tm, font, size):
        name = str((font or {}).get("/BaseFont", ""))
        x = round(tm[4] * cm[0] + cm[4])
        if "LG_LCD" in name:
            if text.strip():
                pending.append((x, text.strip()))
        elif text.strip():
            flush()
            if "LG_HnA" in name:
                text = text.replace("7", "°C")  # this symbol font stores the °C sign as "7"
            runs.append((x, False, "Bold" in name, text.strip("\n")))

    page.extract_text(visitor_text=visit)
    flush()
    return runs


def page_text(page):
    """The page's text with every menu code readable."""
    pieces = []

    def visit(text, cm, tm, font, size):
        name = str((font or {}).get("/BaseFont", ""))
        if "LG_LCD" in name and text.strip():
            pieces.append(("code", text.strip()))
        elif text:
            pieces.append(("text", text.replace("7", "°C") if "LG_HnA" in name else text))

    page.extract_text(visitor_text=visit)
    out, code = [], ""
    for kind, text in pieces + [("text", "")]:
        if kind == "code":
            code += text
            continue
        if code:
            out.append(f" {decode_screen_text(code)} ")
            code = ""
        out.append(text)
    return re.sub(r"[ \t]+", " ", "".join(out)).strip()
