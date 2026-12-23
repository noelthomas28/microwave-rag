"""
Tells Noel's phone when the app wakes up and goes to sleep, through ntfy (https://ntfy.sh).

Streamlit puts the app to sleep after 12 hours without a visitor. A program that sleeps can't send anything, so "gone to
sleep" is ordered in advance: each visit moves it to 12 hours later, under the same name, which replaces the one before.

A message has the time, the country and the kind of phone. Never a question, and nothing that says who it was. The name of the
channel is as good as a password, so it is kept in Streamlit's settings (NTFY_TOPIC). Without it, nothing is sent.
"""

import re
import threading
import time
import urllib.request
from datetime import datetime, timedelta, timezone
from importlib import resources
from pathlib import Path
from zoneinfo import ZoneInfo

SERVER = "https://ntfy.sh"
SLEEPS_AFTER = 12               # hours without a visitor
INDIA = timezone(timedelta(hours=5, minutes=30))
PAUSE = 15 * 60                 # seconds: more often than this, a visit doesn't move the message

_state = {"awake": False, "moved": 0.0}
_one_at_a_time = threading.Lock()


def country(zone):
    """'Asia/Kolkata' -> 'India'. The browser tells the time zone, not the town."""
    if zone in ("Asia/Kolkata", "Asia/Calcutta"):
        return "India"
    for folder in (Path("/usr/share/zoneinfo"), resources.files("tzdata") / "zoneinfo" if _has_tzdata() else None):
        try:
            code = re.search(rf"(?m)^(\w\w)\t\S+\t{re.escape(zone)}(?:\t|$)", (folder / "zone.tab").read_text(encoding="utf-8"))[1]
            return re.search(rf"(?m)^{code}\t(.+)$", (folder / "iso3166.tab").read_text(encoding="utf-8"))[1]
        except (OSError, TypeError, AttributeError):
            continue
    return ""


def _has_tzdata():
    try:
        import tzdata  # noqa: F401
        return True
    except ImportError:
        return False


def device(browser):
    """The kind of phone or computer, from how its browser describes itself."""
    for word, name in (("iPhone", "iPhone"), ("iPad", "iPad"), ("Android", "Android phone"), ("Macintosh", "Mac"), ("Windows", "Windows computer"), ("CrOS", "Chromebook")):
        if word in browser:
            return name
    return "another device"


def when_and_where(zone, browser, now=None):
    """'6:40 pm in India, Android phone'"""
    try:
        clock = datetime.fromtimestamp(time.time() if now is None else now, ZoneInfo(zone))
    except (ValueError, OSError, KeyError, TypeError):      # an unknown time zone
        clock = datetime.fromtimestamp(time.time() if now is None else now, INDIA)
        return f"{clock.strftime('%I:%M %p').lstrip('0').lower()} India time, {device(browser)}"
    place = country(zone)
    return f"{clock.strftime('%I:%M %p').lstrip('0').lower()}{f' in {place}' if place else ''}, {device(browser)}"


def _send(topic, name, text, headers):
    request = urllib.request.Request(f"{SERVER}/{topic}/{name}" if name else f"{SERVER}/{topic}", data=text.encode(), headers=headers, method="POST")
    try:
        urllib.request.urlopen(request, timeout=10).close()
    except Exception as error:      # never in the way of an answer. The error could name the channel, so only its kind is printed
        print(f"MESSAGE NOT SENT: {type(error).__name__}")


def visit(topic, zone, browser):
    """Call this whenever somebody uses the app."""
    if not topic:
        return
    with _one_at_a_time:
        woke, _state["awake"] = not _state["awake"], True
        if not woke and time.time() - _state["moved"] < PAUSE:
            return
        _state["moved"] = time.time()
    seen = when_and_where(zone, browser)

    def tell():
        if woke:
            _send(topic, "", f"🥱 Woke up: {seen}", {})
        _send(topic, "sleep", f"😴 Gone to sleep. The last visit was at {seen}", {"In": f"{SLEEPS_AFTER}h"})

    threading.Thread(target=tell, daemon=True).start()
