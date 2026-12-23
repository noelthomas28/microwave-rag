"""
Ambient JS effects for streamlit_app_v3.py: the hero cursor-glow / touch-
ripple, and the scroll-reveal for the editorial sections below the hero.

Both live here, separate from streamlit_app_v3.py's own scroll-management
JS (ported from streamlit_app.py), because they're generic and
presentation-only — no st.session_state coupling — and because they have a
deliberately different lifecycle: the scroll-management JS is *meant* to
re-run and re-assert itself on every Streamlit rerun, while the listeners
here must attach exactly once per page load (re-attaching on every rerun
would stack up duplicate `pointermove`/`scroll` handlers). Both functions
reach into window.parent.document from inside components.html's sandboxed
iframe, the same DOM-reach-through technique the existing scroll JS uses.
"""

import json

import streamlit.components.v1 as components

# -----------------------------------------------------------------------
# Cursor-glow (desktop) + touch-ripple / scroll-ambient (mobile)
# -----------------------------------------------------------------------
# Scoped entirely to .hero-v2 (per design decision: a moving glow behind the
# chat transcript would hurt readability, especially for this app's
# non-technical family-member audience) — the glow overlay is created as a
# child *inside* the hero, so the hero's own overflow:hidden clips it for
# free; no viewport-wide fixed overlay involved.
#
# Desktop-only glow-follow is the guard + reduced-motion check + one
# pointermove listener + setGlow (~30-35 lines). Touch support reuses the
# exact same setGlow/overlay scaffolding and adds a ripple-on-tap plus a
# scroll-driven ambient drift (~25-30 more lines) — not a second, parallel
# effect system.
_CURSOR_EFFECTS_JS = """
<script>
(function () {
    var doc = window.parent.document;

    // Guard against re-attaching listeners on every Streamlit rerun — this
    // element persists across reruns even though this script's own iframe
    // may be recreated, so a flag on it is a reliable "already initialized"
    // marker (unlike the scroll-management JS, which *wants* to re-run).
    if (doc.documentElement.dataset.glowInit) return;

    // Respect prefers-reduced-motion: skip attaching any listeners at all.
    // (theme_v3.py's CSS also hides the glow/ripple under the same media
    // query as defense in depth.)
    if (window.matchMedia('(prefers-reduced-motion: reduce)').matches) {
        doc.documentElement.dataset.glowInit = '1';
        return;
    }

    doc.documentElement.dataset.glowInit = '1';

    var isCoarsePointer = window.matchMedia('(pointer: coarse)').matches;

    function getHero() {
        return doc.querySelector('.hero-v2');
    }

    function ensureOverlay(hero) {
        var overlay = hero.querySelector('.glow-overlay');
        if (!overlay) {
            overlay = doc.createElement('div');
            overlay.className = 'glow-overlay';
            hero.appendChild(overlay);
        }
        return overlay;
    }

    function setGlow(hero, x, y) {
        hero.style.setProperty('--glow-x', x + 'px');
        hero.style.setProperty('--glow-y', y + 'px');
    }

    function spawnRipple(hero, x, y) {
        var ripple = doc.createElement('div');
        ripple.className = 'glow-ripple';
        ripple.style.setProperty('--ripple-x', x + 'px');
        ripple.style.setProperty('--ripple-y', y + 'px');
        hero.appendChild(ripple);
        setTimeout(function () {
            if (ripple.parentNode) ripple.parentNode.removeChild(ripple);
        }, 750);
    }

    // One shared pointermove listener: Pointer Events unify mouse/pen/touch,
    // so branching on e.pointerType is the whole "desktop vs. mobile" split
    // for the continuous glow-follow — no separate mouse-only listener.
    doc.addEventListener('pointermove', function (e) {
        var hero = getHero();
        if (!hero) return;
        var rect = hero.getBoundingClientRect();
        var inside = e.clientX >= rect.left && e.clientX <= rect.right &&
                     e.clientY >= rect.top && e.clientY <= rect.bottom;

        if (e.pointerType === 'mouse') {
            hero.classList.toggle('glow-active', inside);
            if (inside) {
                ensureOverlay(hero);
                setGlow(hero, e.clientX - rect.left, e.clientY - rect.top);
            }
        }
    }, { passive: true });

    // Cursor-follow spotlight on cards & pills below the hero (capability
    // cards, the cooking-mode card, example-question tiles, hero feature
    // pills) — same visual language as the hero glow, just scoped smaller
    // per element via theme_v3.py's ::after rules. One delegated listener
    // with closest() rather than per-element listeners, so it keeps working
    // for buttons/cards Streamlit tears down and recreates on every rerun
    // (e.g. the example-question grid) without any re-wiring needed.
    // Visibility is plain CSS :hover; this only ever updates position.
    var CARD_GLOW_SELECTOR =
        '.capability-card, .st-key-cooking_mode_card, ' +
        '[class*="st-key-example_card_"] button, .feature-pill';

    doc.addEventListener('pointermove', function (e) {
        if (e.pointerType !== 'mouse') return;
        var target = e.target.closest && e.target.closest(CARD_GLOW_SELECTOR);
        if (!target) return;
        var rect = target.getBoundingClientRect();
        target.style.setProperty('--mx', (e.clientX - rect.left) + 'px');
        target.style.setProperty('--my', (e.clientY - rect.top) + 'px');
    }, { passive: true });

    // Tap-to-ripple on touch/pen — a persistent hover glow doesn't make
    // sense once the finger lifts, so touch gets a burst instead.
    doc.addEventListener('pointerdown', function (e) {
        if (e.pointerType === 'mouse') return;
        var hero = getHero();
        if (!hero) return;
        var rect = hero.getBoundingClientRect();
        var inside = e.clientX >= rect.left && e.clientX <= rect.right &&
                     e.clientY >= rect.top && e.clientY <= rect.bottom;
        if (!inside) return;
        ensureOverlay(hero);
        spawnRipple(hero, e.clientX - rect.left, e.clientY - rect.top);
    }, { passive: true });

    // Ambient motion for touch devices, tied to scroll instead of a static
    // hover position (there's no hover state on touch): a slow drift while
    // the hero is in view, throttled to one update per animation frame.
    if (isCoarsePointer) {
        var ticking = false;
        function updateAmbient() {
            ticking = false;
            var hero = getHero();
            if (!hero) return;
            var rect = hero.getBoundingClientRect();
            var inView = rect.bottom > 0 && rect.top < window.innerHeight;
            hero.classList.toggle('glow-ambient', inView);
            if (!inView) return;
            ensureOverlay(hero);
            var t = window.scrollY || 0;
            var x = rect.width * (0.5 + 0.18 * Math.sin(t / 300));
            var y = rect.height * (0.4 + 0.14 * Math.cos(t / 400));
            setGlow(hero, x, y);
        }
        doc.addEventListener('scroll', function () {
            if (!ticking) {
                ticking = true;
                window.requestAnimationFrame(updateAmbient);
            }
        }, { passive: true });
        updateAmbient();
    }
})();
</script>
"""

# -----------------------------------------------------------------------
# Scroll-reveal for the editorial sections below the hero
# -----------------------------------------------------------------------
_SCROLL_REVEAL_JS = """
<script>
(function () {
    var doc = window.parent.document;
    if (doc.documentElement.dataset.revealInit) return;
    doc.documentElement.dataset.revealInit = '1';

    if (window.matchMedia('(prefers-reduced-motion: reduce)').matches) {
        // Reduced motion: just mark everything visible immediately, no
        // observer needed.
        var markAll = function () {
            doc.querySelectorAll('.reveal').forEach(function (el) {
                el.classList.add('is-visible');
            });
        };
        markAll();
        return;
    }

    var io = new IntersectionObserver(function (entries) {
        entries.forEach(function (entry) {
            if (entry.isIntersecting) {
                entry.target.classList.add('is-visible');
                io.unobserve(entry.target);
            }
        });
    }, { threshold: 0.15 });

    function observeAll() {
        doc.querySelectorAll('.reveal:not(.is-visible)').forEach(function (el) {
            io.observe(el);
        });
    }

    observeAll();

    // Streamlit re-renders the main page's DOM on every rerun (e.g. a fresh
    // ".reveal" section reappearing after "Start a new conversation" resets
    // the welcome state) independently of whether this script's own iframe
    // re-executes — a MutationObserver keeps picking up newly inserted
    // .reveal elements for the life of the page, rather than a one-shot
    // querySelectorAll that would miss anything rendered later.
    var mo = new MutationObserver(function () { observeAll(); });
    mo.observe(doc.body, { childList: true, subtree: true });
})();
</script>
"""


# -----------------------------------------------------------------------
# "New in this app": once on each phone
# -----------------------------------------------------------------------
# The browser remembers the date of the newest news that was closed with OK, because the server can't tell one phone from
# another. If it can't remember anything, no box appears: otherwise it would come back at every visit. The button is an ordinary
# form button, so it closes the box even if Streamlit has removed this script in the meantime.
_NEWS_JS = """
<script>
(function () {
    const page = window.parent, doc = page.document, news = __NEWS__, KEY = "microwave-news";
    const before = doc.getElementById("news-box");
    if (before) before.remove();
    let seen;
    try {
        page.localStorage.setItem(KEY + "-test", "1");
        page.localStorage.removeItem(KEY + "-test");
        seen = page.localStorage.getItem(KEY) || "";
    } catch (error) { return; }
    const unseen = news.entries.filter(entry => entry.date > seen);
    if (!unseen.length) return;

    function add(parent, tag, text) {
        const element = doc.createElement(tag);
        text.split("**").forEach((part, i) => {  // **bold**
            const piece = i % 2 ? element.appendChild(doc.createElement("strong")) : element;
            piece.append(part);
        });
        return parent.appendChild(element);
    }
    const box = doc.createElement("dialog"), form = doc.createElement("form");
    box.id = "news-box";
    form.method = "dialog";
    add(box, "style", news.style);
    add(box, "h2", news.title).id = "news-title";
    box.setAttribute("aria-labelledby", "news-title");
    unseen.flatMap(entry => entry.lines).slice(0, 5).forEach(line => add(box, "p", line));
    add(form, "button", news.ok);
    box.appendChild(form);
    box.addEventListener("close", () => {
        page.localStorage.setItem(KEY, unseen[0].date);
        box.remove();
    });
    doc.body.appendChild(box);
    box.showModal();
})();
</script>
"""

_NEWS_CSS = """
#news-box { box-sizing: border-box; width: min(26rem, calc(100vw - 2rem)); max-height: 88dvh; overflow-y: auto; margin: auto; padding: 1.5rem;
    border: 0; border-radius: 1.25rem; background: %s; color: %s; font: 400 1.125rem/1.5 Inter, system-ui, sans-serif; }
#news-box::backdrop { background: rgba(0, 0, 0, 0.6); }
#news-box h2 { margin: 0 0 1rem; padding: 0; font-size: 1.5rem; line-height: 1.3; font-weight: 700; color: inherit; }
#news-box p { margin: 0 0 0.9rem; font-size: inherit; }
#news-box button { width: 100%%; min-height: 3.25rem; margin-top: 0.35rem; border: 0; border-radius: 999px; background: #fb923c; color: #1c1000;
    font: 700 1.2rem Inter, system-ui, sans-serif; cursor: pointer; }
#news-box button:focus-visible { outline: 3px solid currentColor; outline-offset: -6px; }
"""


def show_news(title: str, ok: str, entries: list, is_dark: bool) -> None:
    """A box with the news that this phone hasn't shown yet. `entries` come from news.recent()."""
    if entries:
        style = _NEWS_CSS % (("#1c1c20", "#f5f5f7") if is_dark else ("#ffffff", "#1f2937"))
        news = json.dumps({"title": title, "ok": ok, "entries": entries, "style": style}).replace("<", "\\u003c")
        components.html(_NEWS_JS.replace("__NEWS__", news), height=0)


def inject_cursor_effects() -> None:
    """Hero cursor-glow (desktop) + touch-ripple/ambient-drift (mobile)."""
    components.html(_CURSOR_EFFECTS_JS, height=0)


def inject_scroll_reveal() -> None:
    """IntersectionObserver-driven fade/slide-in for `.reveal` elements."""
    components.html(_SCROLL_REVEAL_JS, height=0)
