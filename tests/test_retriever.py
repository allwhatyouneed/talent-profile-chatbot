"""Smoke tests for chunking and retrieval — run with `pytest -q`.

These don't call the LLM or Google; they exercise the local RAG path against a
temporary Chroma store seeded with a tiny notes file.
"""
from __future__ import annotations

from app.config import Settings
from app.ingest import _chunk, build_index
from app.retriever import search


def test_chunk_splits_and_respects_size():
    text = "\n\n".join(f"Paragraph number {i} with some words." for i in range(20))
    chunks = _chunk(text, size=120, overlap=20)
    assert len(chunks) > 1
    assert all(len(c) <= 200 for c in chunks)  # allow small overshoot at paragraph joins


def test_chunk_empty():
    assert _chunk("   ", size=100, overlap=10) == []


def test_search_finds_seeded_content(tmp_path):
    notes = tmp_path / "notes"
    notes.mkdir()
    (notes / "profile.md").write_text(
        "Abhinav built a fraud-detection model in Python using scikit-learn and XGBoost, "
        "reducing false positives by 30 percent.",
        encoding="utf-8",
    )
    s = Settings(
        cv_dir=tmp_path / "cv",
        notes_dir=notes,
        chroma_dir=tmp_path / "chroma",
        collection_name="test_collection",
    )
    (tmp_path / "cv").mkdir()

    n = build_index(s, reset=True)
    assert n >= 1

    hits = search("fraud detection machine learning", s)
    assert hits
    assert "fraud" in hits[0].text.lower()
    assert hits[0].score > 0
