# SyllSync

Turn a stack of syllabus PDFs into a calendar file you can import into Apple Calendar (or any app that reads `.ics`).

## How it works

1. **Extract** — each PDF's text layer is pulled out as Markdown (tables survive intact, which matters a lot for weekly schedule tables). Pages with no text layer at all (genuinely scanned pages) fall back to a vision-model read of that page image instead of traditional OCR.
2. **Parse** — the Markdown is sent to Claude with a forced structured-output schema (course info, weekly meeting times + location, exam dates, assignment deadlines, breaks, a best-guess timezone). Nothing is guessed for fields the document doesn't actually state; those are called out explicitly instead.
3. **Guard** — every course requires a term start/end date (set once for the whole batch, since a batch is normally one semester). Weekly recurring events are hard-clamped to that window; anything outside it — recurring or one-off — is surfaced as a warning rather than silently trusted, since that's usually a sign a date got misread.
4. **Review** — you get an editable table of everything before anything is exported: meeting times, locations, exam/deadline dates, confidence flags, source snippets.
5. **Export** — either one merged `.ics`, or one `.ics` per course zipped together (useful if you want each course on its own calendar/color in Apple Calendar — its import dialog only lets you pick one destination calendar per file, so per-course files are how you get that).

No login, no database, nothing uploaded is stored anywhere — PDFs and parsed data exist only for the duration of a request.

## Bring your own API key

This app calls the Anthropic API using **your own key**, entered directly in the page (kept only in browser memory for that session, never sent anywhere but Anthropic's API, never stored server-side). Get a key at https://console.anthropic.com/settings/keys.

## Running locally

```bash
cd backend
python3 -m venv venv
source venv/bin/activate        # Windows: venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env            # then put your ANTHROPIC_API_KEY in .env if you want the test scripts to use it
uvicorn app.main:app --reload --port 8000
```

Then open **http://localhost:8000/** (the root path, not `/api/...`) in a browser. The API key field in the page is what the app itself uses — `.env` is only read by the `test_*.py` scripts.

> Visiting an API path like `/api/parse` directly in the browser will show `{"detail":"Not Found"}` — that's expected, not a bug. Those endpoints only accept POST requests with a file upload, which only the page's own JavaScript sends; a plain browser visit is a GET request that doesn't match either route.

## Project layout

```
backend/app/
  parsers/pdf_extract.py   # PDF -> Markdown (+ scanned-page image fallback)
  parsers/llm_parser.py    # Markdown -> structured JSON via Claude
  term_guard.py            # term-window clamping + break/weekday-safe exception dates
  ics_builder.py           # structured JSON -> .ics (merged or per-course zip)
  main.py                  # FastAPI app: /api/parse, /api/export
frontend/                  # plain HTML/CSS/JS, no build step
```
