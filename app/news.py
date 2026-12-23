"""
What is new in the app, from data/news.json: one entry for each update that its readers would notice, newest first.

The box that shows it once on each phone is show_news() in effects_v3.py. The phone remembers the date of the newest news it has shown.
"""

import json
from datetime import date, datetime, timedelta, timezone

from facts import DATA

NEWS = json.loads((DATA / "news.json").read_text(encoding="utf-8"))
SHOW_FOR = 30       # days. Older news is only in the menu: a phone's browser may forget what it has shown


def recent(language="en", today=None, entries=None):
    """The news of the last 30 days: [{"date", "lines"}], newest first."""
    today = today or datetime.now(timezone.utc).date()
    entries = NEWS if entries is None else entries
    return [{"date": entry["date"], "lines": entry[language]} for entry in entries if today - date.fromisoformat(entry["date"]) <= timedelta(days=SHOW_FOR)]


def everything(language="en"):
    """All the news in one text, for the menu."""
    return "\n\n".join(line for entry in NEWS for line in entry[language])
