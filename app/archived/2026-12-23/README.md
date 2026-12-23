# Ask Your Microwave: the version of 23 December 2026

An exact copy of the app as it was live from 23 December 2026 (commit `c6f99de`), with its own answering engine, facts and search index: all 301 menu
codes, 34 ready answers, English and Malayalam. It came before step-by-step cooking, photos and WhatsApp. It is kept for reference, and nothing in
the current app uses it.

Its answers were checked, so they can be cooked from. Corrections made later are only in the current app.

It uses OpenAI's `gpt-6-luna`, `gpt-6.1-terra`, `text-embedding-3-small` and `gpt-transcribe`, and stops answering when OpenAI switches those off.
Shutdown dates: https://developers.openai.com/api/docs/deprecations

## Running it

Start it from inside this folder. `OPENAI_API_KEY` must be set in the terminal: it doesn't find the `.env` at the top of the project.

```bash
cd app/archived/2026-12-23
streamlit run app/streamlit_app.py
```
