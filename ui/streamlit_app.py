"""Streamlit chat UI for the Talent Profile Bot.

Runs in two modes — chosen automatically by the BACKEND_URL env var:

  • In-process (default, BACKEND_URL unset): calls the agent directly. One process,
    no FastAPI needed — this is what Streamlit Community Cloud uses, and it's the
    simplest way to run locally too (`streamlit run ui/streamlit_app.py`).
  • Backend (BACKEND_URL set): streams from the FastAPI service over SSE. Use this
    for the decoupled two-service setup (e.g. GCP Cloud Run).

Run: streamlit run ui/streamlit_app.py
"""
from __future__ import annotations

import json
import os
import sys
import uuid
from collections.abc import Iterator

import streamlit as st

# Make the `app` package importable regardless of the working directory
# (Streamlit Cloud runs the script with ui/ on the path, not the repo root).
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def _load_secrets_into_env() -> None:
    """Bridge Streamlit's secrets store into os.environ so pydantic Settings see them.

    On Streamlit Community Cloud you paste keys into the app's *Secrets* box instead
    of using a .env file. Real env vars / .env take precedence (setdefault)."""
    try:
        secrets = dict(st.secrets)
    except Exception:
        return
    for key, value in secrets.items():
        if isinstance(value, (str, int, float, bool)):
            os.environ.setdefault(key, str(value))


_load_secrets_into_env()

BACKEND_URL = os.getenv("BACKEND_URL", "").strip()  # empty -> in-process mode
OWNER_NAME = os.getenv("OWNER_NAME", "Abhinav Kotnala")
OWNER_ROLE = os.getenv("OWNER_ROLE", "Data & AI Engineer")

st.set_page_config(page_title=f"{OWNER_NAME} · AI Profile", page_icon="💬", layout="centered")


# --- Event sources ---------------------------------------------------------
def _events_inprocess(history: list[dict], client_id: str) -> Iterator[dict]:
    from app.agent import run_agent

    yield from run_agent(history, client_id=client_id)


def _events_backend(history: list[dict]) -> Iterator[dict]:
    import requests

    with requests.post(
        f"{BACKEND_URL}/chat", json={"messages": history}, stream=True, timeout=120
    ) as resp:
        resp.raise_for_status()
        for raw in resp.iter_lines(decode_unicode=True):
            if raw and raw.startswith("data: "):
                yield json.loads(raw[len("data: ") :])


_TOOL_LABELS = {
    "search_profile": "🔎 Searching the profile…",
    "get_availability": "📅 Checking the calendar…",
    "book_meeting": "✅ Booking the meeting…",
}


def stream_reply(history: list[dict], client_id: str) -> Iterator[str]:
    """Yield assistant text deltas (and inline tool-status notes) as they arrive."""
    source = _events_backend(history) if BACKEND_URL else _events_inprocess(history, client_id)
    for event in source:
        etype = event.get("type")
        if etype == "text":
            yield event["text"]
        elif etype == "tool_use":
            label = _TOOL_LABELS.get(event["name"], f"⚙️ {event['name']}…")
            yield f"\n\n_{label}_\n\n"
        elif etype == "error":
            yield f"\n\n⚠️ {event['message']}"


def health() -> dict:
    if BACKEND_URL:
        try:
            import requests

            return requests.get(f"{BACKEND_URL}/health", timeout=5).json()
        except Exception:
            return {}
    from app.config import get_settings

    s = get_settings()
    return {
        "status": "ok",
        "provider": s.llm_provider,
        "model": s.active_model,
        "llm_configured": s.llm_configured,
        "calendar_enabled": s.calendar_configured,
        "owner": s.owner_name,
    }


@st.cache_resource(show_spinner="Loading profile…")
def warm_index() -> int:
    """Build the RAG index once per server boot so the first message isn't slow."""
    if BACKEND_URL:
        return 0  # the backend warms its own index
    try:
        from app.ingest import ensure_index

        return ensure_index()
    except Exception:
        return -1


# --- Sidebar ---------------------------------------------------------------
with st.sidebar:
    st.markdown(f"### {OWNER_NAME}")
    st.caption(OWNER_ROLE)
    info = health()
    if info.get("status") == "ok":
        if info.get("llm_configured"):
            st.success(f"Connected · {info.get('provider', '?')}")
        else:
            st.warning("LLM key not configured")
        if info.get("calendar_enabled"):
            st.caption("📅 Meeting booking is available")
    elif BACKEND_URL:
        st.error(f"Backend unreachable at {BACKEND_URL}")
    else:
        st.error("App not configured — check secrets")
    st.divider()
    st.caption(
        "Ask about experience, skills, and projects — or book a quick intro call. "
        "Answers are grounded in the CV."
    )
    if st.button("Clear conversation"):
        st.session_state.messages = []
        st.rerun()

# --- Header ----------------------------------------------------------------
st.title(f"💬 Chat with {OWNER_NAME}'s AI")
st.caption("A recruiter-facing assistant — ask anything about the profile or schedule a call.")

warm_index()

if "messages" not in st.session_state:
    st.session_state.messages = []
if "client_id" not in st.session_state:
    st.session_state.client_id = uuid.uuid4().hex  # scopes per-session rate limits

if not st.session_state.messages:
    st.info(
        "👋 Hi! I can tell you about "
        f"{OWNER_NAME.split()[0]}'s experience, skills, and projects — and help you book a call. "
        "Try: *“What's his experience with machine learning?”*"
    )

for msg in st.session_state.messages:
    with st.chat_message(msg["role"]):
        st.markdown(msg["content"])

# --- Chat input ------------------------------------------------------------
if prompt := st.chat_input("Ask about the profile, or ask to book a meeting…"):
    st.session_state.messages.append({"role": "user", "content": prompt})
    with st.chat_message("user"):
        st.markdown(prompt)

    with st.chat_message("assistant"):
        try:
            full = st.write_stream(
                stream_reply(st.session_state.messages, st.session_state.client_id)
            )
        except Exception as exc:
            full = f"⚠️ Could not reach the assistant: {exc}"
            st.error(full)
    st.session_state.messages.append({"role": "assistant", "content": full})
