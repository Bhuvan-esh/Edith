"""Gemini LLM client with retry cap, job call budget, and usage/cost tracking."""

from __future__ import annotations

import os
import time
from dataclasses import dataclass, field
from typing import Type, TypeVar

from dotenv import load_dotenv
from google import genai
from google.genai import types
from pydantic import BaseModel

load_dotenv()

T = TypeVar("T", bound=BaseModel)

MAX_RETRIES_PER_CALL = 3
MAX_LLM_CALLS_PER_JOB = 12

# Approximate USD per 1M tokens for Gemini 2.5 Flash (standard tier estimate)
INPUT_COST_PER_1M = 0.15
OUTPUT_COST_PER_1M = 0.60


@dataclass
class RunUsage:
    model: str = field(default_factory=lambda: os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite"))
    calls: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    total_seconds: float = 0.0

    @property
    def approx_cost_usd(self) -> float:
        cost = (
            (self.input_tokens / 1_000_000) * INPUT_COST_PER_1M
            + (self.output_tokens / 1_000_000) * OUTPUT_COST_PER_1M
        )
        return round(cost, 6)

    def to_dict(self) -> dict:
        return {
            "model": self.model,
            "llm_calls": self.calls,
            "input_tokens": self.input_tokens,
            "output_tokens": self.output_tokens,
            "approx_cost_usd": self.approx_cost_usd,
            "total_seconds": round(self.total_seconds, 2),
        }


def get_client() -> genai.Client:
    api_key = os.getenv("GEMINI_API_KEY", "").strip()
    if not api_key:
        raise RuntimeError("GEMINI_API_KEY is not set in environment or .env")
    return genai.Client(api_key=api_key)


def get_model_name() -> str:
    return os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite").strip() or "gemini-3.5-flash-lite"


def generate_structured(
    prompt: str,
    schema: Type[T],
    system_instruction: str | None = None,
    usage: RunUsage | None = None,
    temperature: float = 0.1,
) -> tuple[T, dict]:
    """Call Gemini with structured output, max 3 retries, and max 12 calls per job."""
    if usage is not None and usage.calls >= MAX_LLM_CALLS_PER_JOB:
        raise RuntimeError(f"LLM call budget exceeded ({MAX_LLM_CALLS_PER_JOB} calls max per job)")

    client = get_client()
    model = usage.model if usage else get_model_name()

    config = types.GenerateContentConfig(
        response_mime_type="application/json",
        response_schema=schema,
        temperature=temperature,
        system_instruction=system_instruction,
    )

    last_err: Exception | None = None
    for attempt in range(1, MAX_RETRIES_PER_CALL + 1):
        t0 = time.perf_counter()
        try:
            resp = client.models.generate_content(
                model=model,
                contents=prompt,
                config=config,
            )
            dt = time.perf_counter() - t0

            in_tok = 0
            out_tok = 0
            if getattr(resp, "usage_metadata", None):
                in_tok = int(getattr(resp.usage_metadata, "prompt_token_count", 0) or 0)
                out_tok = int(getattr(resp.usage_metadata, "candidates_token_count", 0) or 0)

            if usage is not None:
                usage.calls += 1
                usage.input_tokens += in_tok
                usage.output_tokens += out_tok
                usage.total_seconds += dt

            parsed = resp.parsed
            if parsed is None:
                parsed = schema.model_validate_json(resp.text)

            call_meta = {
                "model": model,
                "seconds": round(dt, 2),
                "input_tokens": in_tok,
                "output_tokens": out_tok,
                "approx_cost_usd": round(
                    (in_tok / 1_000_000) * INPUT_COST_PER_1M
                    + (out_tok / 1_000_000) * OUTPUT_COST_PER_1M,
                    6,
                ),
            }
            return parsed, call_meta
        except Exception as exc:
            last_err = exc
            if attempt < MAX_RETRIES_PER_CALL:
                time.sleep(min(2 ** (attempt - 1), 4))

    raise RuntimeError(f"Gemini call failed after {MAX_RETRIES_PER_CALL} attempts: {last_err}")
