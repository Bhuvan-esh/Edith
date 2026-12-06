"""FastMCP specialist: Delivery Risk (assesses PO lead-time vs critical-path schedule)."""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any, Literal

from fastmcp import FastMCP
from pydantic import BaseModel, Field

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from edith.envelope import Envelope, Source, verify_envelope_items
from edith.llm import generate_structured

mcp = FastMCP("delivery_risk")


class AtRiskItem(BaseModel):
    rank: int
    item: str
    delivery_window: str = Field(
        description="Date or lead-time range (e.g. '2027-02-22 to 2027-03-08'), never a single date."
    )
    risk_level: Literal["high", "medium", "low"]
    reason: str
    suggested_action: str
    sources: list[Source] = Field(default_factory=list)


class DeliveryRiskLLMOutput(BaseModel):
    po_vendor: str
    at_risk_items: list[AtRiskItem] = Field(default_factory=list)
    confidence: float = Field(ge=0.0, le=1.0)
    notes: str = ""


SYSTEM_PROMPT = """You are a construction supply-chain and schedule delivery-risk specialist.
Compare the Draft Purchase Order against the Project Schedule CSV.
RULES:
1. NEVER invent dates, vendors, durations, or sources.
2. Always express delivery expectations as RANGES (e.g. '2027-02-22 to 2027-03-08' or '10 to 12 weeks ARO'), NEVER single-point dates.
3. Rank at-risk items from highest risk (rank=1) to lowest.
4. For EVERY at-risk item, include sources[] with:
   - document: exact document key provided
   - location: task_id/row or PO section
   - quote: an EXACT verbatim substring copied character-for-character from that document.
5. Extract po_vendor exactly as stated in the PO (or "Not specified in input").
6. Set confidence between 0.0 and 1.0."""


@mcp.tool()
def assess_delivery_risk(
    schedule_csv: str,
    po_text: str,
    schedule_doc: str = "schedule.csv",
    po_doc: str = "po_draft.txt",
) -> dict[str, Any]:
    """Assess delivery schedule risk comparing PO lead times against critical-path milestones."""
    if not schedule_csv.strip() or not po_text.strip():
        return Envelope(
            result={"po_vendor": "", "at_risk_items": []},
            sources=[],
            confidence=0.0,
            needs_human=True,
            notes="Both schedule_csv and po_text are required.",
        ).model_dump()

    source_texts = {schedule_doc: schedule_csv, po_doc: po_text}
    prompt = (
        f"=== DOCUMENT: {schedule_doc} ===\n{schedule_csv.strip()}\n\n"
        f"=== DOCUMENT: {po_doc} ===\n{po_text.strip()}\n"
    )

    parsed, llm_meta = generate_structured(
        prompt=prompt,
        schema=DeliveryRiskLLMOutput,
        system_instruction=SYSTEM_PROMPT,
    )

    raw_items = [i.model_dump() for i in parsed.at_risk_items]
    kept, verified_sources, conf, needs_human, notes = verify_envelope_items(
        items=raw_items,
        source_texts=source_texts,
        base_confidence=parsed.confidence,
        notes=parsed.notes,
    )

    env = Envelope(
        result={
            "po_vendor": parsed.po_vendor,
            "at_risk_items": kept,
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
