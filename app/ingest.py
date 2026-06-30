"""Build the RAG knowledge base from the CV (PDF) and supplemental Markdown notes.

Run via `python -m scripts.build_index` (or it runs lazily on first query if the
collection is empty). Uses ChromaDB with its built-in MiniLM embedding function, so
no embedding API key is required — everything runs locally and is free.
"""
from __future__ import annotations

import hashlib
import re
from pathlib import Path

import chromadb
from chromadb.utils import embedding_functions
from pypdf import PdfReader

from .config import Settings, get_settings


def _read_pdf(path: Path) -> str:
    reader = PdfReader(str(path))
    pages = [page.extract_text() or "" for page in reader.pages]
    return "\n".join(pages)


def _read_text(path: Path) -> str:
    return path.read_text(encoding="utf-8", errors="ignore")


def _normalize(text: str) -> str:
    text = text.replace("\r", "\n")
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def _chunk(text: str, size: int, overlap: int) -> list[str]:
    """Paragraph-aware sliding window over characters."""
    text = _normalize(text)
    if not text:
        return []
    paras = [p.strip() for p in text.split("\n\n") if p.strip()]
    chunks: list[str] = []
    buf = ""
    for para in paras:
        if len(buf) + len(para) + 2 <= size:
            buf = f"{buf}\n\n{para}" if buf else para
        else:
            if buf:
                chunks.append(buf)
            if len(para) <= size:
                buf = para
            else:  # a single huge paragraph — hard-split with overlap
                for i in range(0, len(para), size - overlap):
                    chunks.append(para[i : i + size])
                buf = ""
    if buf:
        chunks.append(buf)
    return chunks


def _collect_documents(s: Settings) -> list[tuple[str, str]]:
    """Return (source_label, raw_text) for every CV and notes file found."""
    docs: list[tuple[str, str]] = []
    for pdf in sorted(s.cv_dir.glob("*.pdf")):
        docs.append((f"CV:{pdf.name}", _read_pdf(pdf)))
    for ext in ("*.md", "*.txt"):
        for note in sorted(s.notes_dir.glob(ext)):
            docs.append((f"notes:{note.name}", _read_text(note)))
    return docs


def get_collection(s: Settings | None = None) -> chromadb.Collection:
    s = s or get_settings()
    s.chroma_dir.mkdir(parents=True, exist_ok=True)
    client = chromadb.PersistentClient(path=str(s.chroma_dir))
    embed_fn = embedding_functions.DefaultEmbeddingFunction()
    return client.get_or_create_collection(
        name=s.collection_name,
        embedding_function=embed_fn,
        metadata={"hnsw:space": "cosine"},
    )


def build_index(s: Settings | None = None, *, reset: bool = True) -> int:
    """(Re)build the vector store. Returns the number of chunks indexed."""
    s = s or get_settings()
    client = chromadb.PersistentClient(path=str(s.chroma_dir))
    if reset:
        try:
            client.delete_collection(s.collection_name)
        except Exception:
            pass
    collection = get_collection(s)

    ids: list[str] = []
    documents: list[str] = []
    metadatas: list[dict] = []
    for source, raw in _collect_documents(s):
        for idx, chunk in enumerate(_chunk(raw, s.chunk_size, s.chunk_overlap)):
            cid = hashlib.sha1(f"{source}:{idx}:{chunk[:64]}".encode()).hexdigest()
            ids.append(cid)
            documents.append(chunk)
            metadatas.append({"source": source, "chunk": idx})

    if documents:
        collection.upsert(ids=ids, documents=documents, metadatas=metadatas)
    return len(documents)


def ensure_index(s: Settings | None = None) -> int:
    """Build the index only if the collection is currently empty. Returns its size."""
    s = s or get_settings()
    collection = get_collection(s)
    count = collection.count()
    if count == 0:
        return build_index(s, reset=False)
    return count
