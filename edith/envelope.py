"""Envelope schema and deterministic quote verification (Protocols 1, 3, 4)."""

from __future__ import annotations

from typing import Any
from pydantic import BaseModel, Field


class Source(BaseModel):
    document: str
    location: str
    quote: str


class Envelope(BaseModel):
    result: dict[str, Any] = Field(default_factory=dict)
    sources: list[Source] = Field(default_factory=list)
    confidence: float = Field(ge=0.0, le=1.0)
    needs_human: bool = False
    notes: str = ""


def _norm(text: str) -> str:
    return text.replace("\r\n", "\n").strip()


def verify_quote(quote: str, source_texts: dict[str, str], document: str | None = None) -> bool:
    """Return True iff quote is a non-empty exact substring of the referenced source text."""
    q = _norm(quote)
    if len(q) < 3:
        return False
    if document and document in source_texts:
        if q in _norm(source_texts[document]):
            return True
    # Fallback: check if document name is a substring/basename match or check all texts
    for doc_name, text in source_texts.items():
        if document and (document in doc_name or doc_name in document):
            if q in _norm(text):
                return True
    if not document:
        return any(q in _norm(text) for text in source_texts.values())
    return False


def verify_envelope_items(
    items: list[dict[str, Any]],
    source_texts: dict[str, str],
    base_confidence: float,
    notes: str = "",
) -> tuple[list[dict[str, Any]], list[Source], float, bool, str]:
    """Verify quotes on each item. Drop items without verified quotes and lower confidence."""
    kept: list[dict[str, Any]] = []
    all_sources: list[Source] = []
    dropped = 0

    for item in items:
        raw_sources = item.get("sources") or []
        if not raw_sources and item.get("source"):
            raw_sources = [item["source"]]

        verified_sources: list[dict[str, str]] = []
        for s in raw_sources:
            doc = str(s.get("document", "")).strip()
            loc = str(s.get("location", "")).strip()
            quote = str(s.get("quote", "")).strip()
            if verify_quote(quote, source_texts, doc or None):
                src_obj = Source(document=doc or "unknown", location=loc or "unknown", quote=quote)
                verified_sources.append(src_obj.model_dump())
                all_sources.append(src_obj)

        if verified_sources:
            item_copy = dict(item)
            item_copy["sources"] = verified_sources
            item_copy.pop("source", None)
            kept.append(item_copy)
        else:
            dropped += 1

    confidence = max(0.0, min(1.0, float(base_confidence)))
    note_parts = [notes.strip()] if notes and notes.strip() else []

    if dropped > 0:
        total = dropped + len(kept)
        ratio = len(kept) / total if total else 0.0
        confidence = min(confidence, round(0.65 * ratio + 0.1, 2))
        note_parts.append(
            f"Dropped {dropped} unverified finding(s) whose quotes were not found in source text."
        )

    needs_human = confidence < 0.75 or dropped > 0
    if needs_human and confidence < 0.75 and dropped == 0:
        note_parts.append(f"Confidence {confidence:.2f} is below 0.75 threshold; human review required.")

    return kept, all_sources, round(confidence, 3), needs_human, " ".join(note_parts)
