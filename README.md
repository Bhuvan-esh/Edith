# EDITH — Engineering & Delivery Intelligence for Trusted Handoffs

Mobile-first procurement conductor built for the **Kaya AI Grand Challenge Round 1 (Track 01, Challenge 1.2 — The Conductor)**.

EDITH takes a construction procurement goal in plain English, plans execution steps, calls isolated specialist MCP servers over stdio, deterministically verifies every quoted source against raw documents, cross-checks overlapping facts across specialists, persists resumable state after every step, and pauses for explicit human approval before any irreversible action.

---

## Architecture

```mermaid
flowchart TD
    UI["Mobile PWA (390px, web/)"] -->|POST /jobs, GET /jobs/id| API["FastAPI Server (api.py)"]
    API -->|Background Task| COND["Conductor (edith/conductor.py)"]

    COND -->|1. Plan Steps| LLM["Gemini Structured Client (edith/llm.py)"]
    COND -->|2. Stdio MCP Client| S1["bid_leveling.py (FastMCP)"]
    COND -->|2. Stdio MCP Client| S2["spec_compliance.py (FastMCP)"]
    COND -->|2. Stdio MCP Client| S3["delivery_risk.py (FastMCP)"]

    S1 & S2 & S3 -->|Structured JSON| VER["Quote & Envelope Verifier (edith/envelope.py)"]
    VER -->|Verified Envelope| COND

    COND -->|3. Cross-Check Facts| CC["Disagreement Detector (B4)"]
    CC -->|Mismatch or conf < 0.75| PAUSE["Pause: needs_human / awaiting_approval"]
    PAUSE -->|Bottom Sheet| UI
    UI -->|POST /approve or /reject| API

    COND <-->|Persist & Resume| STORE[("runs/<job_id>/state.json & action_log.jsonl")]
```

---

## How the Flow Works

1. **Goal Intake & Planning (`POST /jobs`)**
   - The user submits a plain-English procurement goal from the mobile PWA (`web/index.html`) or selects a preset chip.
   - `api.py` creates `runs/<job_id>/state.json`, logs `job_created` to `action_log.jsonl`, and starts `run_job(job_id)` asynchronously.
   - The conductor uses Gemini structured output (`edith/llm.py`) to build an ordered step plan across the available MCP specialists and appends an irreversible `human_approval` step whenever PO issuance/award is involved.

2. **Isolated Specialist Execution over MCP (`stdio`)**
   - For each pending step, the conductor spawns the corresponding FastMCP server (`specialists/bid_leveling.py`, `specialists/spec_compliance.py`, or `specialists/delivery_risk.py`) over stdio using `fastmcp.Client`.
   - Each specialist runs independently, calls Gemini with strict no-fabrication rules and structured schemas, and returns an `Envelope` (`result`, `sources[]`, `confidence`, `needs_human`, `notes`).

3. **Deterministic Quote Verification (`edith/envelope.py`)**
   - Before any specialist output is accepted, `verify_envelope_items()` checks every `source.quote` as an exact substring of the referenced raw input document (`data/` or `data/set2/`).
   - Findings without a verified verbatim quote are dropped, confidence is lowered proportionally, and `needs_human` is forced to `true` if `confidence < 0.75` or any finding was dropped.

4. **Cross-Specialist Fact Checking (B4)**
   - After each specialist returns, `_run_cross_checks()` compares overlapping facts across completed steps—such as recommended vendor vs. draft PO vendor, submittal vendor vs. recommended vendor, and open spec deviations vs. draft POs.
   - Any disagreement is recorded in `state.cross_checks`, logged, and pauses the run (`status = "needs_human"`) so disagreements are never passed downstream silently.

5. **Non-Blocking Human Approval Gate**
   - Irreversible actions (`human_approval`, PO issuance) never auto-execute. The conductor sets `status = "awaiting_approval"`, persists `state.json`, and exits cleanly.
   - The mobile PWA opens a bottom sheet showing the exact action summary (or cross-check/review reason). Tapping **Approve** or **Reject** calls `POST /jobs/{id}/approve` or `/reject`, which records the decision and resumes `run_job`.

6. **Crash-Safe Persistence & Resume**
   - Every step transition and specialist call is persisted to `state.json` and appended to `action_log.jsonl`.
   - On restart (`POST /jobs/{id}/resume`), completed or approved steps are skipped (`step_skipped_resume`), guaranteeing no duplicate specialist executions.
   - Once all steps finish, `_build_final_summary()` assembles recommendations, delivery risks, and compliance gaps, with every line linked back to its verified source quotes.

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

## Project Structure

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
