"""
Sends an answer on by WhatsApp. The link opens WhatsApp with the text filled in, and the reader chooses who gets it.
So the app needs no phone number and no account.
"""

import re
from urllib.parse import quote


def whatsapp_text(question, answer):
    """The answer in WhatsApp's own form: *bold* with one star, no headings, and each row of a table on its own line."""
    lines = []
    for line in answer.split("\n"):
        if re.fullmatch(r"\|[\s|:-]+", line) or line.strip() == "---":      # the line under a table's heading
            continue
        if line.startswith("|"):
            cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
            line = ("▪️ " + ": ".join([cells[0], " / ".join(cell for cell in cells[1:] if cell)]).strip(": ")) if any(cells) else ""
        line = re.sub(r"^#+ (.*)$", lambda m: f"**{m[1].replace('**', '')}**", line)
        lines.append(line.rstrip())
    text = re.sub(r"\[([^\]]+)\]\(([^)]+)\)", r"\1 (\2)", "\n".join(lines))
    text = re.sub(r"\*{2,3}\s*(.+?)\s*\*{2,3}", r"*\1*", text)
    return f"❓ {question}\n\n{text.strip()}\n\n🍽️ Ask Your Microwave"


def whatsapp_link(question, answer):
    return "https://wa.me/?text=" + quote(whatsapp_text(question, answer))
