"""
Makes the cards for the kitchen wall: cards/*.pdf, one A4 page each, in the largest letters that fit.

The words are taken from data/answers.md exactly as they are there, so a card can't disagree with the app. To keep the letters
large, whole paragraphs about side topics are left out (LEFT_OUT), never a warning. Run it again after changing one of these answers,
and print the new page: an old card on the wall would then be out of date. The date is at the bottom of each card.

    venv/bin/python tools/make_cards.py                (needs Google Chrome; no AI, nothing to pay)
    venv/bin/python tools/make_cards.py ml             (Malayalam: only after a fluent reader has checked data/answers_ml.md)
"""

import html
import re
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "app"))
import facts  # noqa: E402

CHROME = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
SMALLEST = 13       # points. If the letters would have to be smaller than this, leave more out

# The beginnings of the paragraphs (and points) that are not on the card.
LEFT_OUT = {
    "smoky-paneer": ("This microwave has no smoking button", "**What is smoked paprika?**", "- **Did the paneer go in at the start?**", "**Want real charcoal smoke?**"),
    "smoky-chicken": ("**You don't like barbecue sauce?**", "**Want real charcoal smoke?**"),
    "vanilla-cake": ("**Other cakes work the same way:**",),
    "reheat": ("**One small thing,**", "**To keep food warm,**"),
}
TITLES = {"smoky-paneer": "Smoky paneer", "smoky-chicken": "Smoky chicken", "vanilla-cake": "Vanilla cake", "reheat": "Reheating food"}
FOOTER = "There is more about this in the app “Ask Your Microwave”. This card: {date}"

PAGE = """<!DOCTYPE html><html lang="{language}"><meta charset="utf-8"><title>{title}</title>
<style>
@page {{ size: A4; margin: 0 }}
* {{ box-sizing: border-box }}
body {{ margin: 0; width: 210mm; height: 297mm; padding: 9mm 11mm 8mm; font-family: "Helvetica Neue", Arial, "Malayalam Sangam MN", sans-serif; color: #000; background: #fff; -webkit-print-color-adjust: exact; overflow: hidden }}
h1 {{ font-size: 1.9em; margin: 0 0 .25em; border-bottom: 3px solid #c2410c; padding-bottom: .12em }}
p, ul, ol, table {{ margin: 0 0 .55em; line-height: 1.27 }}
ul, ol {{ padding-left: 1.5em }} li {{ margin-bottom: .22em }}
ol li::marker {{ font-weight: 700; color: #c2410c }}
ul.short {{ columns: 2; column-gap: 1.5em }}
.first {{ background: #fff1e6; padding: .45em .6em; border-radius: .4em }}
table {{ border-collapse: collapse }} td, th {{ border: 1px solid #999; padding: .2em .7em; text-align: left }}
footer {{ font-size: 9pt; color: #444 }}
</style>
<body><main>{body}</main><footer>{footer}</footer>
<script>
let size = 24;
const fits = () => {{ document.querySelector("main").style.fontSize = size + "pt"; return document.querySelector("footer").getBoundingClientRect().bottom <= 297 / 25.4 * 96 - 24; }};
while (!fits() && size > 6) size -= .25;
document.body.dataset.size = size;
</script></body></html>"""


def as_html(text):
    """The few kinds of markdown that the ready answers use."""
    parts = []
    for i, block in enumerate(text.split("\n\n")):
        lines = [re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", html.escape(line, quote=False)) for line in block.split("\n")]
        if lines[0].startswith("|"):
            rows = [[cell.strip() for cell in line.strip("|").split("|")] for line in lines if not re.fullmatch(r"[|\s:-]+", line)]
            parts.append("<table>" + "".join("<tr>" + "".join(f"<{'td' if n else 'th'}>{cell}</{'td' if n else 'th'}>" for cell in row) + "</tr>" for n, row in enumerate(rows)) + "</table>")
        elif re.match(r"- |\d+\. ", lines[0]):
            items = [re.sub(r"^(- |\d+\. )", "", line) for line in lines]
            kind = "ol" if lines[0][0].isdigit() else "ul"
            short = kind == "ul" and len(items) > 3 and sum(map(len, items)) / len(items) < 60
            parts.append(f"<{kind}{' class=short' if short else ''}>" + "".join(f"<li>{item}</li>" for item in items) + f"</{kind}>")
        else:
            parts.append(f"<p{' class=first' if not i else ''}>{'<br>'.join(lines)}</p>")
    return "\n".join(parts)


def card_text(name, language="en"):
    """The words on the card: the ready answer without the paragraphs in LEFT_OUT."""
    english, shown = facts.answer_text(name).split("\n\n"), facts.answer_text(name, language).split("\n\n")
    left_out, kept, used = LEFT_OUT[name], [], set()
    for block, words in zip(english, shown, strict=True):
        keep = []
        for line, shown_line in zip(block.split("\n"), words.split("\n"), strict=True):
            start = next((s for s in left_out if line.startswith(s)), None)
            used.add(start)
            keep += [] if start else [shown_line]
        if keep:
            kept.append("\n".join(keep))
    if missing := set(left_out) - used:
        raise SystemExit(f"{name}: the answer has changed. Not found any more: {missing}")
    return "\n\n".join(kept)


def make(name, language, folder):
    title = TITLES[name] if language == "en" else facts.question_label(facts.ANSWERS["en"][name]["title"], language)
    page = Path(folder) / f"{name}.html"
    page.write_text(PAGE.format(language=language, title=title, footer=FOOTER.format(date=f"{date.today():%-d %B %Y}"),
                                body=f"<h1>{title}</h1>" + as_html(card_text(name, language))), encoding="utf-8")
    pdf = ROOT / "cards" / f"{name}{'' if language == 'en' else '-' + language}.pdf"
    pdf.parent.mkdir(exist_ok=True)
    chrome = [CHROME, "--headless", "--disable-gpu", f"--user-data-dir={folder}/{name}", "--no-first-run"]
    shown = subprocess.run([*chrome, "--dump-dom", page.as_uri()], capture_output=True, text=True, timeout=60).stdout
    size = float(re.search(r'data-size="([\d.]+)"', shown)[1])
    subprocess.run([*chrome, "--no-pdf-header-footer", f"--print-to-pdf={pdf}", page.as_uri()], capture_output=True, timeout=60, check=True)
    pages = len(re.findall(rb"/Type\s*/Page\b(?!s)", pdf.read_bytes()))
    return f"{pdf.relative_to(ROOT)}: {size:g} point letters, {pages} page{'s' if pages != 1 else ''}" + (" <- TOO SMALL OR TOO LONG" if size < SMALLEST or pages != 1 else "")


if __name__ == "__main__":
    language = sys.argv[1] if len(sys.argv) > 1 else "en"
    with tempfile.TemporaryDirectory() as folder, ThreadPoolExecutor(4) as pool:
        print("\n".join(pool.map(lambda name: make(name, language, folder), LEFT_OUT)))
