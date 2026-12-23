# Ask Your Microwave: the version of 4 August 2026

An exact copy of the app as it was live from 4 August 2026 until late December 2026 (commit `ccdb8de`), with its own answering engine and
search index. It is kept for reference, and nothing in the current app uses it.

**Don't cook from its answers.** It couldn't read the menu codes in LG's manual, so it invents what they mean. Its cake advice is unsafe: it
suggests a mode that runs microwaves with a metal tin inside. It also speaks of a "smoking function", which this microwave doesn't have.

**It stops answering on 14 January 2027,** when OpenAI switches off the model it uses (`gpt-4o-mini`). Its read-aloud stops on 6 January 2027
(`tts-1`) and its voice questions on 26 February 2027 (`whisper-1`).

## Running it

Start it from inside this folder, because it looks for `data/` in the folder it is started from. `OPENAI_API_KEY` must be set in the terminal: it
doesn't find the `.env` at the top of the project.

```bash
cd app/archived/2026-08-04
streamlit run app/streamlit_app.py
```
