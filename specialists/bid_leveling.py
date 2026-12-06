"""FastMCP specialist: Bid Leveling (compares vendor bids and surfaces hidden exclusions)."""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

from fastmcp import FastMCP
from pydantic import BaseModel, Field

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from edith.envelope import Envelope, Source, verify_envelope_items
from edith.llm import generate_structured

mcp = FastMCP("bid_leveling")


class VendorFinding(BaseModel):
    vendor: str
    base_price: str
    lead_time: str
    exclusions: list[str] = Field(default_factory=list)
    payment_terms: str
    risk_note: str
    sources: list[Source] = Field(default_factory=list)


class BidLevelingLLMOutput(BaseModel):
    vendors: list[VendorFinding] = Field(default_factory=list)
    recommended_vendor: str
    recommendation_reason: str
    confidence: float = Field(ge=0.0, le=1.0)
    notes: str = ""


SYSTEM_PROMPT = """You are a construction procurement bid-leveling specialist.
Analyze the provided vendor bid documents strictly from the given text.
RULES:
1. NEVER invent vendors, prices, model numbers, lead times, exclusions, or sources.
2. If a field is not in the document, write "Not specified in input".
3. For EVERY vendor finding, include at least one source with:
   - document: exact document key provided
   - location: section or line reference (e.g. "Section 3, Clarifications & Exclusions")
   - quote: an EXACT verbatim substring copied character-for-character from that document.
4. Highlight any hidden exclusions (crane, rigging, BMS integration, testing, permits, etc.).
5. Set confidence between 0.0 and 1.0 based on clarity and completeness of the bids."""


@mcp.tool()
def level_bids(bids: dict[str, str]) -> dict[str, Any]:
    """Compare vendor bids, extract pricing/lead-time/exclusions, and verify all quotes."""
    if not bids:
        return Envelope(
            result={"vendors": [], "recommended_vendor": "", "recommendation_reason": "No bids provided."},
            sources=[],
            confidence=0.0,
            needs_human=True,
            notes="No bid documents provided.",
        ).model_dump()

    doc_blocks = []
    for doc_name, text in bids.items():
        doc_blocks.append(f"=== DOCUMENT: {doc_name} ===\n{text.strip()}\n")
    prompt = "Level the following vendor bids:\n\n" + "\n".join(doc_blocks)

    parsed, llm_meta = generate_structured(
        prompt=prompt,
        schema=BidLevelingLLMOutput,
        system_instruction=SYSTEM_PROMPT,
    )

    raw_items = [v.model_dump() for v in parsed.vendors]
    kept, verified_sources, conf, needs_human, notes = verify_envelope_items(
        items=raw_items,
        source_texts=bids,
        base_confidence=parsed.confidence,
        notes=parsed.notes,
    )

    env = Envelope(
        result={
            "vendors": kept,
            "recommended_vendor": parsed.recommended_vendor,
            "recommendation_reason": parsed.recommendation_reason,
            "llm_meta": llm_meta,
        },
        sources=verified_sources,
        confidence=conf,
        needs_human=needs_human,
        notes=notes,
    )
    return env.model_dump()


if __name__ == "__main__":
    mcp.run(show_banner=False)
