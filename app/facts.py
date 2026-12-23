"""
What the app knows beyond the recipes: checked facts, each with its source, and ready answers.

data/knowledge.json   facts in our own words, each with where it comes from
data/answers.md       answers written and checked in advance
data/answers_ml.md    the same in Malayalam (made by tools/translate.py)
"""

import hashlib
import json
import re
from pathlib import Path

import codes

DATA = Path(__file__).resolve().parent.parent / "data"
FACTS = {fact["id"]: fact for fact in json.loads((DATA / "knowledge.json").read_text(encoding="utf-8"))}

# Every fact has one of these kinds, most trusted first. Their names on the screen are in screen_text.py.
KINDS = ["manual", "lg", "maker", "health", "cooking", "owner", "guess"]

# Questions offered for any code, besides the titles of the ready answers.
USE_CODE = "How do I use {code}?"
IT_BEEPED = "{code}: it beeped. What now?"


def fingerprint(answer):
    """Marks which English text a Malayalam answer was made from."""
    return hashlib.sha256((answer["title"] + answer["text"]).encode()).hexdigest()[:10]


def read_answers(path):
    """{id: {id, of, title, also, sources, next, text}} from an answers file."""
    answers = {}
    for block in re.split(r"(?m)^## ", path.read_text(encoding="utf-8"))[1:] if path.exists() else []:
        title, rest = block.split("\n", 1)
        fields = dict(re.findall(r"(?m)^- (id|of|also|sources|next): (.*)$", rest.split("\n\n", 1)[0]))
        answers[fields["id"]] = {
            "id": fields["id"], "of": fields.get("of", ""), "title": title.strip(), "also": fields.get("also", ""), "text": rest.split("\n\n", 1)[1].strip(),
            "sources": re.split(r",\s*", fields.get("sources", "")), "next": re.split(r",\s*", fields.get("next", "")),
        }
    return answers


ANSWERS = {"en": read_answers(DATA / "answers.md"), "ml": read_answers(DATA / "answers_ml.md")}


def parts(answer_id):
    """The parts of a ready answer that make sense on their own: [(the line where it begins, all the lines to show)].
    A part begins at a paragraph that starts in bold. Each point of a list that starts in bold is a part too, and
    takes the heading of its list along. The Malayalam has the same lines in the same places."""
    lines, found = ANSWERS["en"][answer_id]["text"].split("\n"), []
    starts = [i for i, line in enumerate(lines) if i == 0 or (line.startswith("**") and not lines[i - 1])]
    for start, end in zip(starts, starts[1:] + [len(lines)]):
        found.append((start, [*range(start, end)]))
        points = [i for i in range(start, end) if lines[i].startswith("- **")]
        for point, after in zip(points, points[1:] + [end]):
            found.append((point, [*range(start, points[0]), *range(point, after)]))
    return found


def numbered(answer_id):
    """The whole answer in English, with [1], [2] and so on where each part begins."""
    lines = ANSWERS["en"][answer_id]["text"].split("\n")
    for number, (first, _) in enumerate(parts(answer_id), 1):
        lines[first] = f"[{number}] {lines[first]}"
    return _fill("\n".join(lines), "en")


def _fill(text, language):
    """Puts the code lists in their places."""
    text = text.replace("{{groups}}", codes.groups_overview(language))
    return re.sub(r"\{\{group:(\w+)\}\}", lambda m: codes.group_list(m[1], language), text)


def answer_text(answer_id, language="en", only=()):
    """A ready answer, or only the parts with these numbers, in this order.
    None if it isn't there in this language, or is out of date."""
    answer = ANSWERS[language].get(answer_id)
    if not answer or (language != "en" and answer["of"] != fingerprint(ANSWERS["en"][answer_id])):
        return None
    text = answer["text"]
    if only:
        lines, cut, shown = text.split("\n"), parts(answer_id), {}
        for number in only:
            own = cut[number - 1][1]
            shown.setdefault(own[0], set()).update(own)      # two points of one list share its heading
        text = "\n\n".join("\n".join(lines[i] for i in sorted(part)).strip() for part in shown.values())
    return _fill(text, language)


def question_label(question, language="en"):
    """A suggested question as the button shows it. It stays in English if we have no Malayalam for it."""
    if language == "en":
        return question
    for answer in ANSWERS["en"].values():
        if answer["title"] == question:
            return ANSWERS[language].get(answer["id"], answer)["title"]
    for pattern in (USE_CODE, IT_BEEPED):
        m = re.fullmatch(re.escape(pattern).replace(r"\{code\}", r"(\w+)"), question)
        if m:
            return codes.in_language(pattern, language).format(code=m[1])
    return question


def as_source(fact):
    """A fact as a passage for the search index, in the shape every screen already understands."""
    return {"doc": fact["source"], "page": fact["page"] or "(not in the manual)", "kind": fact["kind"], "id": fact["id"],
            "url": fact.get("url", ""), "text": fact["text"]}


def sources_for(names):
    """Turns 'CH1' and 'smoke-why' into passages to show under an answer."""
    found = []
    for name in names:
        if name in FACTS:
            found.append(as_source(FACTS[name]))
        else:
            found += [codes.as_source(record) for record in codes.BY_CODE.get(name, [])]
    return found
