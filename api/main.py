"""FastAPI backend: streaming chat endpoint over the agent, plus health & admin.

Run: uvicorn api.main:app --reload --port 8000
"""
from __future__ import annotations

import json
from collections.abc import Iterator

from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from app.agent import run_agent
from app.config import get_settings
from app.ingest import build_index, ensure_index

settings = get_settings()

app = FastAPI(title="Talent Profile Bot", version="1.0.0")
app.add_middleware(
    CORSMiddleware,
    allow_origins=[o.strip() for o in settings.cors_origins.split(",")],
    allow_methods=["*"],
    allow_headers=["*"],
)


class Message(BaseModel):
    role: str  # "user" | "assistant"
    content: str


class ChatRequest(BaseModel):
    messages: list[Message]


@app.get("/health")
def health() -> dict:
    return {
        "status": "ok",
        "provider": settings.llm_provider,
        "model": settings.active_model,
        "llm_configured": settings.llm_configured,
        "calendar_enabled": settings.calendar_configured,
        "owner": settings.owner_name,
    }


@app.post("/admin/reindex")
def reindex(x_admin_token: str = Header(default="")) -> dict:
    # Disabled unless ADMIN_TOKEN is configured, and then only with a matching header.
    if not settings.admin_token or x_admin_token != settings.admin_token:
        raise HTTPException(status_code=403, detail="Forbidden")
    n = build_index(settings, reset=True)
    return {"indexed_chunks": n}


def _sse(events: Iterator[dict]) -> Iterator[str]:
    for event in events:
        yield f"data: {json.dumps(event, ensure_ascii=False)}\n\n"


def _client_id(request: Request) -> str:
    fwd = request.headers.get("x-forwarded-for", "")
    if fwd:
        return fwd.split(",")[0].strip()
    return request.client.host if request.client else "anon"


@app.post("/chat")
def chat(req: ChatRequest, request: Request) -> StreamingResponse:
    """Stream the assistant's reply as Server-Sent Events.

    Each `data:` line is one JSON event from the agent (text / tool_use /
    tool_result / done / error).
    """
    history = [{"role": m.role, "content": m.content} for m in req.messages]
    generator = _sse(run_agent(history, settings, _client_id(request)))
    return StreamingResponse(
        generator,
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@app.on_event("startup")
def _warm_index() -> None:
    # Build the vector store at boot so the first chat isn't slow.
    try:
        ensure_index(settings)
    except Exception:
        pass
