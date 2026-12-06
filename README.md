# EDITH — Engineering & Delivery Intelligence for Trusted Handoffs

Mobile-first procurement conductor built for the **Kaya AI Grand Challenge Round 1 (Track 01, Challenge 1.2 — The Conductor)**.

EDITH takes a construction procurement goal in plain English, plans execution steps, calls specialist MCP servers over stdio, deterministically verifies every quoted source, cross-checks overlapping facts across specialists, persists resumable state, and pauses for explicit human approval before any irreversible action.

---

## Quickstart (Setup & Run)

```bash
pip install -r requirements.txt
```

Create `.env` (never committed; listed in `.gitignore`):

```env
GEMINI_API_KEY=your_gemini_api_key_here
GEMINI_MODEL=gemini-3.5-flash-lite
```

Start both the FastAPI backend and the installable mobile PWA with one command:

```bash
uvicorn api:app --host 0.0.0.0 --port 8000
```

Open `http://localhost:8000` in a mobile browser (or Chrome DevTools 390px device view).

### Run the Restart Test (B6)

```bash
python scripts/restart_test.py
```

---

## Architecture & Files

- `edith/envelope.py` — `Envelope` and `Source` schemas plus deterministic `verify_quote` / `verify_envelope_items` substring verification.
- `edith/llm.py` — `google-genai` structured-output client with retry cap (max 3 retries/call), per-job call cap (max 12 LLM calls/job), and token/cost tracking.
- `edith/conductor.py` — Non-blocking, resumable conductor (`create_job`, `run_job`, `handle_decision`), FastMCP stdio client calls, B4 cross-checks, `runs/<job_id>/state.json` + `action_log.jsonl`.
- `specialists/bid_leveling.py` — FastMCP server (`level_bids`) comparing vendor bids and surfacing hidden exclusions.
- `specialists/spec_compliance.py` — FastMCP server (`check_compliance`) checking submittal vs. specification (`complies` / `deviates` / `missing`).
- `specialists/delivery_risk.py` — FastMCP server (`assess_delivery_risk`) ranking schedule vs. PO delivery window risks (ranges, not single dates).
- `api.py` — FastAPI server (`POST /jobs`, `GET /jobs/{id}`, `POST /jobs/{id}/approve`, `POST /jobs/{id}/reject`, `POST /jobs/{id}/resume`, `GET /jobs/{id}/log`) + static PWA hosting.
- `web/` — Installable 390px mobile PWA (`index.html`, `styles.css`, `app.js`, `manifest.json`, `sw.js`) with Job, Log, and Run info tabs plus Approval bottom sheet.
- `data/` & `data/set2/` — Two independent synthetic procurement datasets (`data/README.md`, `data/inputs.json`).

---

## Models, Cost & Time per Run

Observed on a full 3-specialist + planner run (`Oakridge MOB - HVAC RTU Package`):
- **Model**: `gemini-3.5-flash-lite`
- **Total Time**: ~17.2 seconds (across planning + 3 MCP stdio specialist calls)
- **LLM Calls**: 4 (1 planner + 3 specialists; capped at 12 max per job)
- **Tokens**: ~2,399 input / ~2,515 output
- **Approximate Cost**: ~\$0.0019 USD per run (based on \$0.15 / 1M input tokens, \$0.60 / 1M output tokens)

---

## Protocol Compliance (Section 2)

| # | Protocol | Where Enforced |
|---|----------|----------------|
| 1 | Every tool returns the Envelope (`result`, `sources[]`, `confidence`, `needs_human`, `notes`) | `edith/envelope.py` (`Envelope`), `specialists/*.py`, validated in `edith/conductor.py` |
| 2 | Every specialist is an MCP server callable on its own | `specialists/bid_leveling.py`, `spec_compliance.py`, `delivery_risk.py` (`FastMCP`, `if __name__ == "__main__": mcp.run(...)`) |
| 3 | Every claim has a source (`document`, `location`, `quote`); code verifies substring and drops failures | `edith/envelope.py` (`verify_quote`, `verify_envelope_items`) |
| 4 | If `confidence < 0.75` or any finding dropped, set `needs_human = true` and pause | `edith/envelope.py` (`verify_envelope_items`) & `edith/conductor.py` (`run_job`) |
| 5 | Never invent vendors, products, model numbers, prices, or sources | System prompts in `specialists/*.py` + quote substring verification in `edith/envelope.py` |
| 6 | No built-in answers; works on unseen inputs | `specialists/*.py` + independent `data/set2/` (`Harborview Data Annex`) |
| 7 | Irreversible steps (`send`, `order`, `pay`) never run without explicit app approval | `edith/conductor.py` (`awaiting_approval` pause), `api.py` (`/approve`, `/reject`), `web/app.js` (bottom sheet) |
| 8 | Log every action & specialist call; persist state after each step; skip done steps on restart | `edith/conductor.py` (`append_log`, `save_state`, `step_skipped_resume`), verified by `scripts/restart_test.py` |
| 9 | Record model name, seconds, and approximate cost per run and show in app | `edith/llm.py` (`RunUsage`), `edith/conductor.py` (`run_info`), `web/app.js` (`renderRunInfo`) |
| 10 | Synthetic/public data with `data/README.md` provenance | `data/README.md`, `data/inputs.json`, `data/*`, `data/set2/*` |
