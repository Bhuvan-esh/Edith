"""FastMCP specialist: Spec Compliance (checks submittal against project specification)."""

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

mcp = FastMCP("spec_compliance")


class RequirementCheck(BaseModel):
    requirement: str
    status: Literal["complies", "deviates", "missing"]
    detail: str
    sources: list[Source] = Field(default_factory=list)


class SpecComplianceLLMOutput(BaseModel):
    submitted_by: str
    requirements: list[RequirementCheck] = Field(default_factory=list)
    confidence: float = Field(ge=0.0, le=1.0)
    notes: str = ""


SYSTEM_PROMPT = """You are a construction engineering spec-compliance reviewer.
Compare the Submittal document against every requirement in the Specification document.
RULES:
1. NEVER invent requirements, vendors, model numbers, or quotes.
2. Classify each requirement strictly as: complies, deviates, or missing.
3. For EVERY requirement, cite BOTH documents in sources[] when present (spec document and submittal document) using:
   - document: exact document key provided
   - location: section/line reference
   - quote: an EXACT verbatim substring copied character-for-character from that document.
4. Extract submitted_by exactly as stated in the submittal (or "Not specified in input").
5. Set confidence between 0.0 and 1.0."""


@mcp.tool()
def check_compliance(
    spec_text: str,
    submittal_text: str,
    spec_doc: str = "spec.txt",
    submittal_doc: str = "submittal.txt",
) -> dict[str, Any]:
    """Check submittal compliance against specification, citing both documents with verified quotes."""
    if not spec_text.strip() or not submittal_text.strip():
        return Envelope(
            result={"submitted_by": "", "requirements": []},
            sources=[],
            confidence=0.0,
            needs_human=True,
            notes="Both spec_text and submittal_text are required.",
        ).model_dump()

    source_texts = {spec_doc: spec_text, submittal_doc: submittal_text}
    prompt = (
        f"=== DOCUMENT: {spec_doc} ===\n{spec_text.strip()}\n\n"
        f"=== DOCUMENT: {submittal_doc} ===\n{submittal_text.strip()}\n"
    )

    parsed, llm_meta = generate_structured(
        prompt=prompt,
        schema=SpecComplianceLLMOutput,
        system_instruction=SYSTEM_PROMPT,
    )

    raw_items = [r.model_dump() for r in parsed.requirements]
    kept, verified_sources, conf, needs_human, notes = verify_envelope_items(
        items=raw_items,
        source_texts=source_texts,
        base_confidence=parsed.confidence,
        notes=parsed.notes,
    )

    env = Envelope(
        result={
            "submitted_by": parsed.submitted_by,
            "requirements": kept,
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
