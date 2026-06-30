# 💬 Talent Profile Bot

A production-grade, **agentic** AI chatbot that recruiters can talk to in order to learn about
your profile — grounded in your **CV (RAG)** and able to **book a meeting on your Google Calendar**.

Built to showcase Agentic AI engineering: a tool-calling LLM loop (Claud/Gemini),
retrieval-augmented generation over your CV, and a real third-party integration (Google Calendar),
wrapped in a clean FastAPI backend + Streamlit UI and containerised for **GCP Cloud Run**.

---

## What it does

- **Answers recruiter questions** about your experience, skills, and projects — *only* from your CV
  and notes (no hallucinated employers or dates).
- **Books intro calls**: the agent checks your real calendar availability and creates a Google Meet
  invite for the recruiter.
- **Streams** responses token-by-token, with live tool-status indicators.

## Architecture

```
                    ┌──────────────────────┐
  Recruiter ──────▶ │  Streamlit UI (chat) │  ── SSE ──▶ FastAPI /chat
                    └──────────────────────┘                  │
                                                              ▼
                                                   ┌────────────────────┐
                                                   │  Agent loop (Claude)│
                                                   │  manual tool-use    │
                                                   └─────────┬──────────┘
                                          ┌──────────────────┼───────────────────┐
                                          ▼                  ▼                   ▼
                                 search_profile       get_availability      book_meeting
                                  (RAG: Chroma)       (Google FreeBusy)   (Google Calendar)
                                          │
                            ┌─────────────┴─────────────┐
                            │ CV (PDF) + notes (Markdown)│
                            └────────────────────────────┘
```

| Layer | Tech | Why |
|---|---|---|
| LLM / agent | Google **Gemini** (`gemini-2.5-flash` default) or Anthropic Claude — switchable | Tool-calling agentic loop behind a provider abstraction |
| Retrieval | ChromaDB + built-in MiniLM embeddings | Local, free, no embedding API key |
| Calendar | Google Calendar API (OAuth refresh token) | Real availability + booking |
| Backend | FastAPI (SSE streaming) | Production API surface |
| Frontend | Streamlit | Fast, Python-native recruiter UI |
| Deploy | Docker → GCP Cloud Run / Streamlit Cloud |
---

## Quick start (local)

### 1. Install
```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env          # then fill in Client ID, Secret and Keys
```

### 2. Add your profile content
- Drop your CV PDF into [`data/cv/`](data/cv).
- Edit [`data/notes/profile.md`](data/notes/profile.md) with richer context (skills, projects, prefs).
- Build the knowledge base:
```bash
python -m scripts.build_index
```

### 3. (Optional) Connect Google Calendar
```bash
# See scripts/google_oauth_setup.py for the Google Cloud Console setup steps.
GOOGLE_CLIENT_ID=... GOOGLE_CLIENT_SECRET=... python scripts/google_oauth_setup.py
# Paste the printed GOOGLE_REFRESH_TOKEN into .env
```
Leave the Google vars blank to run without booking — the bot just points recruiters to your email.

### 4. Run
**Single-process (simplest)** — the UI calls the agent directly:
```bash
streamlit run ui/streamlit_app.py
```
Open http://localhost:8501. (This is also how Streamlit Cloud runs it.)

**Two-service** (separate API + UI, e.g. mirroring a GCP Cloud Run setup) — set
`BACKEND_URL=http://localhost:8000` in `.env`, then:
```bash
# terminal 1
uvicorn api.main:app --reload --port 8000
# terminal 2
streamlit run ui/streamlit_app.py
```

Or all-in-one with Docker:
```bash
docker compose up --build
```

---

## Deploy free to Streamlit Community Cloud

The app runs as a **single process** (the UI calls the agent in-process — no separate
backend needed), so it hosts free on [share.streamlit.io](https://share.streamlit.io).

1. **Make the CV part of the repo.** The index is rebuilt from `data/cv/*.pdf` at startup,
   so the PDF must ship with the code. `.gitignore` excludes PDFs by default — force-add yours
   and use a **private** repo so your CV isn't public:
   ```bash
   git add -f "data/cv/Your_CV.pdf" data/notes/profile.md
   git commit -m "Add profile content for deploy"
   git push     # to a PRIVATE GitHub repo
   ```
2. **Create the app:** share.streamlit.io → **New app** → pick your repo, branch, and set
   the main file to `ui/streamlit_app.py`.
3. **Add secrets:** in the app's **⋮ → Settings → Secrets** box, paste the contents of
   [`.streamlit/secrets.toml.example`](.streamlit/secrets.toml.example) with your real
   `GEMINI_API_KEY` and the three Google Calendar values. Leave `BACKEND_URL` unset.
4. **Deploy.** You get a public `https://<app>.streamlit.app` URL for your CV/LinkedIn.

## Deploy to GCP (Cloud Run)

Two services — the API and the UI — each from its own Dockerfile.

```bash
export PROJECT=your-gcp-project REGION=europe-west2
gcloud config set project $PROJECT

# 1. Backend
gcloud run deploy talent-bot-api \
  --source . --dockerfile Dockerfile.api \
  --region $REGION --allow-unauthenticated \
  --set-env-vars "ANTHROPIC_API_KEY=...,MODEL=claude-opus-4-8,OWNER_TIMEZONE=Europe/London" \
  --set-env-vars "GOOGLE_CLIENT_ID=...,GOOGLE_CLIENT_SECRET=...,GOOGLE_REFRESH_TOKEN=..."

# 2. Frontend — point it at the API URL printed above
gcloud run deploy talent-bot-ui \
  --source . --dockerfile Dockerfile.ui \
  --region $REGION --allow-unauthenticated \
  --set-env-vars "BACKEND_URL=https://talent-bot-api-XXXX.a.run.app,OWNER_NAME=Abhinav Kotnala"
```

> **Production hardening:** store `ANTHROPIC_API_KEY` and the Google secrets in **Secret Manager**
> (`--set-secrets`) rather than `--set-env-vars`. The CV index is baked into the API image at build
> time, so Cloud Run's ephemeral filesystem is fine; rebuild/redeploy when your CV changes (or hit
> `POST /admin/reindex`).

---

## Configuration

All settings live in [`app/config.py`](app/config.py) and are overridable via `.env` — see
[`.env.example`](.env.example). Highlights:
- `LLM_PROVIDER` — `gemini` (default) or `anthropic`. Switch providers with this one variable;
  set the matching key (`GEMINI_API_KEY` / `ANTHROPIC_API_KEY`) and model (`GEMINI_MODEL` /
  `MODEL`). The RAG, calendar, API, and UI layers are provider-agnostic.
- `BOOKING_DURATION_MINUTES`, `BOOKING_WORKDAY_START_HOUR`/`END_HOUR`, `OWNER_TIMEZONE`, `TOP_K`.

## Tests
```bash
pip install -r requirements-dev.txt
pytest
```
Covers chunking and retrieval against a temporary vector store (no LLM/network calls).

## Security notes
- Secrets are never hard-coded — everything flows through env/`.env` (git-ignored).
- The agent is instructed to answer **only** from retrieved CV content; `search_profile` runs before
  any substantive profile answer.
- Booking requires the recruiter's name, email, and a slot the bot pulled from your real calendar.
- The calendar token acts as *you* — keep it in Secret Manager in production.

