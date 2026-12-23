"""
Read answers aloud with the phone's (or computer's) own built-in voice.

Free, works without OpenAI, and has no shutdown date. Shared by every UI version
that wants it, like rag_engine.py.
"""

import json
import re

import streamlit.components.v1 as components

VOICE_LANGUAGES = {"en": ["en-IN", "en-GB", "en"], "ml": ["ml-IN", "ml"]}
LABELS = {
    "en": {"play": "🔊 Read aloud", "stop": "⏹ Stop reading",
           "none": "This device has no voice for reading aloud"},
    "ml": {"play": "🔊 വായിച്ചു കേൾക്കാം", "stop": "⏹ നിർത്തുക",
           "none": "ഈ ഫോണിൽ മലയാളം വായിക്കുന്ന ശബ്ദം ഇല്ല"},
}


UNITS = {"en": {"kg": "kilo", "g": "grams", "ml": "millilitres", "cm": "centimetres", "W": "watts", "°C": "degrees"},
         "ml": {"kg": "കിലോ", "g": "ഗ്രാം", "ml": "മില്ലി", "cm": "സെന്റിമീറ്റർ", "W": "വാട്ട്", "°C": "ഡിഗ്രി"}}


def spoken_text(markdown, lang="en"):
    """Turns a written answer into text that sounds right when spoken."""
    lines = []
    for line in markdown.split("\n"):
        if re.fullmatch(r"[\s|:-]*", line):                                # empty lines, rules, the line under a table's heading
            continue
        if line.startswith("|"):                                         # a table row: its cells, one after the other
            line = ", ".join(cell.strip() for cell in line.strip("| ").split("|") if cell.strip()) + "."
        lines.append(line)
    text = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", "\n".join(lines))         # links: keep the words
    text = re.sub(r"[*_`#>]+", "", text)                                  # formatting marks
    text = re.sub(r"[\U0001F000-\U0001FAFF\u2300-\u23FF\u2600-\u27BF\uFE0F]", "", text)  # emoji
    text = re.sub(r"\b(HH|CH|IC|SC|CC|HP|PS|PA|CU|CF|UC|SL|br|Gh|dF|So|Co|dd|bA|rd)(\d+)\b",
                  lambda m: " ".join(m.group(1).upper()) + " " + m.group(2), text)  # CH1 -> C H 1
    text = re.sub(r"\b(Conv|Combi)\.", r"\1", text)                       # button names, not the end of a sentence
    text = re.sub(r"(?<=[A-Za-z])/(?=[A-Za-z])", " ", text)               # STOP/CLEAR -> STOP CLEAR
    text = re.sub(r"(?<=[\d½¼¾⅛])\s?(kg|ml|cm|g|W|°C)(?![A-Za-z])", lambda m: " " + UNITS[lang][m[1]], text)
    if lang == "en":
        text = re.sub(r"\btbsps?\b", "tablespoon", re.sub(r"\btsps?\b", "teaspoon", text))
    text = re.sub(r"(\d)\s*[–-]\s*(\d)", r"\1 to \2" if lang == "en" else r"\1, \2", text)   # 2-3 -> 2 to 3
    text = re.sub(r"(?m)^\s*(\d+)\.\s+", r"Step \1. " if lang == "en" else r"\1. ", text)
    return re.sub(r"(?m)^\s*-?\s+", "", text).strip()


def read_aloud_button(markdown, lang="en", autoplay=False):
    """Shows a "Read aloud" button, and starts by itself once if `autoplay` is set."""
    text = spoken_text(markdown, lang)
    # Phones cut off long passages, so the text is spoken one line or sentence at a time.
    parts = [p.strip() for line in text.split("\n")
             for p in re.split(r"(?<=[.!?])\s+(?=[^\d])", line) if p.strip()]
    settings = json.dumps({"parts": parts, "langs": VOICE_LANGUAGES[lang],
                           "labels": LABELS[lang], "autoplay": autoplay}).replace("</", "<\\/")
    components.html(
        """
        <style>
          body { margin: 0; }
          button { font: 500 14px/1 Inter, system-ui, sans-serif; padding: 9px 14px; min-height: 36px;
                   border-radius: 999px; border: 1px solid #d6d3d1; background: transparent;
                   color: #57534e; cursor: pointer; }
          button:disabled { opacity: .6; cursor: default; }
          button:focus-visible { outline: 2px solid #f97316; outline-offset: 1px; }
          @media (prefers-color-scheme: dark) { button { color: #d6d3d1; border-color: #44403c; } }
        </style>
        <button id="b" type="button"></button>
        <script>
        const s = __SETTINGS__, b = document.getElementById("b");
        // The main page's voice is used, not this small frame's: phones only allow
        // speech on a page the reader has already tapped.
        let page = window;
        try { if (window.parent.speechSynthesis) page = window.parent; } catch (e) {}
        const synth = page.speechSynthesis;
        let speaking = false, run = 0;

        function pickVoice() {
          const all = synth ? synth.getVoices() : [];
          for (const want of s.langs) {
            const v = all.find(v => v.lang.replace("_", "-").toLowerCase().startsWith(want.toLowerCase()));
            if (v) return v;
          }
          return null;
        }
        function show() {
          const missing = !synth || (s.langs[0] === "ml-IN" && synth.getVoices().length && !pickVoice());
          b.disabled = missing;
          b.textContent = missing ? s.labels.none : speaking ? s.labels.stop : s.labels.play;
        }
        function stop() { run++; speaking = false; if (synth) synth.cancel(); show(); }
        function play() {
          if (!synth) return;
          synth.cancel();
          const mine = ++run, voice = pickVoice();
          speaking = true; show();
          s.parts.forEach((part, i) => {
            const u = new page.SpeechSynthesisUtterance(part);
            if (voice) u.voice = voice;
            u.lang = voice ? voice.lang : s.langs[0];
            u.rate = 0.95;
            if (i === s.parts.length - 1) u.onend = () => { if (mine === run) { speaking = false; show(); } };
            u.onerror = () => { if (mine === run) { speaking = false; show(); } };
            synth.speak(u);
          });
        }
        b.onclick = () => speaking ? stop() : play();
        if (synth) synth.addEventListener("voiceschanged", show);
        window.addEventListener("pagehide", () => { if (speaking) synth.cancel(); });
        show();
        if (s.autoplay && !b.disabled) setTimeout(play, 400);
        </script>
        """.replace("__SETTINGS__", settings),
        height=44,
    )
