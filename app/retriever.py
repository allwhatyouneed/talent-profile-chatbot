"""Query the RAG knowledge base."""
from __future__ import annotations

from dataclasses import dataclass

from .config import Settings, get_settings
from .ingest import ensure_index, get_collection


@dataclass
class Passage:
    text: str
    source: str
    score: float  # cosine similarity in [0, 1], higher is better


def search(query: str, s: Settings | None = None, top_k: int | None = None) -> list[Passage]:
    s = s or get_settings()
    ensure_index(s)
    collection = get_collection(s)
    k = top_k or s.top_k

    result = collection.query(query_texts=[query], n_results=k)
    docs = (result.get("documents") or [[]])[0]
    metas = (result.get("metadatas") or [[]])[0]
    dists = (result.get("distances") or [[]])[0]

    passages: list[Passage] = []
    for text, meta, dist in zip(docs, metas, dists):
        passages.append(
            Passage(
                text=text,
                source=str((meta or {}).get("source", "unknown")),
                score=round(1.0 - float(dist), 3),  # cosine distance -> similarity
            )
        )
    return passages


def context_for_history(history: list[dict], s: Settings | None = None) -> str:
    """Retrieve profile context for the latest user message in a conversation.

    Returns formatted passages to inject into the system prompt (always-on RAG),
    or "" if there is no user message to ground.
    """
    s = s or get_settings()
    last_user = next(
        (m.get("content", "") for m in reversed(history) if m.get("role") == "user"), ""
    )
    if not last_user.strip():
        return ""
    return format_passages(search(last_user, s))


def format_passages(passages: list[Passage]) -> str:
    """Render retrieved context for the LLM tool result."""
    if not passages:
        return "No relevant information was found in the profile."
    blocks = []
    for i, p in enumerate(passages, 1):
        blocks.append(f"[{i}] (source: {p.source}, relevance: {p.score})\n{p.text}")
    return "\n\n".join(blocks)
