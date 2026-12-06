"""EDITH Conductor: plans steps, calls FastMCP specialists, validates envelopes,
cross-checks overlapping facts, persists resumable state, and pauses for human approval.
"""

from __future__ import annotations

import json
import re
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from fastmcp import Client
from pydantic import BaseModel, Field

from edith.envelope import Envelope
from edith.llm import RunUsage, generate_structured, get_model_name

ROOT = Path(__file__).resolve().parent.parent
RUNS_DIR = ROOT / "runs"
DATA_INPUTS = ROOT / "data" / "inputs.json"


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _job_dir(job_id: str) -> Path:
    d = RUNS_DIR / job_id
    d.mkdir(parents=True, exist_ok=True)
    return d


def _state_path(job_id: str) -> Path:
    return _job_dir(job_id) / "state.json"


def _log_path(job_id: str) -> Path:
    return _job_dir(job_id) / "action_log.jsonl"


def append_log(
    job_id: str,
    event: str,
    detail: str,
    step_id: str | None = None,
    specialist: str | None = None,
) -> None:
    entry = {
        "ts": _now_iso(),
        "event": event,
        "step_id": step_id,
        "specialist": specialist,
        "detail": detail,
    }
    with _log_path(job_id).open("a", encoding="utf-8") as f:
        f.write(json.dumps(entry) + "\n")


def read_log(job_id: str) -> list[dict[str, Any]]:
    p = _log_path(job_id)
    if not p.exists():
        return []
    lines = []
    for line in p.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line:
            lines.append(json.loads(line))
    return lines


def load_state(job_id: str) -> dict[str, Any]:
    p = _state_path(job_id)
    if not p.exists():
        raise FileNotFoundError(f"Job {job_id} not found")
    return json.loads(p.read_text(encoding="utf-8"))


def save_state(job_id: str, state: dict[str, Any]) -> None:
    p = _state_path(job_id)
    payload = json.dumps(state, indent=2)
    tmp = p.with_suffix(".tmp")
    for attempt in range(5):
        try:
            tmp.write_text(payload, encoding="utf-8")
            tmp.replace(p)
            return
        except PermissionError:
            time.sleep(0.05 * (attempt + 1))
    p.write_text(payload, encoding="utf-8")


def _detect_dataset(goal: str) -> str:
    g = goal.lower()
    if any(k in g for k in ("set2", "generator", "harborview", "switchgear", "26 32 13", "voltaic")):
        return "set2"
    return "set1"


def _load_inputs(dataset: str) -> dict[str, Any]:
    cfg = json.loads(DATA_INPUTS.read_text(encoding="utf-8"))
    ds = cfg["sets"].get(dataset) or cfg["sets"][cfg["default_set"]]
    bids = {Path(p).name: (ROOT / p).read_text(encoding="utf-8") for p in ds["bids"]}
    spec_path = ROOT / ds["spec"]
    sub_path = ROOT / ds["submittal"]
    sched_path = ROOT / ds["schedule"]
    po_path = ROOT / ds["po"]
    return {
        "label": ds["label"],
        "bids": bids,
        "spec_name": spec_path.name,
        "spec_text": spec_path.read_text(encoding="utf-8"),
        "submittal_name": sub_path.name,
        "submittal_text": sub_path.read_text(encoding="utf-8"),
        "schedule_name": sched_path.name,
        "schedule_csv": sched_path.read_text(encoding="utf-8"),
        "po_name": po_path.name,
        "po_text": po_path.read_text(encoding="utf-8"),
    }


class PlannedStep(BaseModel):
    step_id: str
    title: str
    specialist: str = Field(
        description="One of: bid_leveling, spec_compliance, delivery_risk, human_approval"
    )
    irreversible: bool = False
    approval_summary: str = ""


class PlanOutput(BaseModel):
    steps: list[PlannedStep]


def _available_specialists() -> list[str]:
    avail = []
    for name in ("bid_leveling", "spec_compliance", "delivery_risk"):
        if (ROOT / "specialists" / f"{name}.py").exists():
            avail.append(name)
    return avail


def _build_plan(goal: str, usage: RunUsage) -> list[dict[str, Any]]:
    avail = _available_specialists()
    prompt = (
        f"Procurement goal: {goal}\n"
        f"Available MCP specialists: {', '.join(avail)}.\n"
        "Create an ordered step-by-step execution plan.\n"
        "Rules:\n"
        "- Include the relevant available specialists (use exact names from Available MCP specialists).\n"
        "- If the goal involves issuing/sending a PO, awarding a contract, or any irreversible action, "
        "include a final step with specialist='human_approval', irreversible=true, and a clear approval_summary.\n"
        "- Keep plan concise (2 to 4 steps)."
    )
    parsed, _ = generate_structured(
        prompt=prompt,
        schema=PlanOutput,
        system_instruction="You are the EDITH procurement conductor planner. Return a minimal valid plan.",
        usage=usage,
    )
    steps: list[dict[str, Any]] = []
    for idx, s in enumerate(parsed.steps, start=1):
        spec_name = s.specialist.strip()
        if spec_name not in avail and spec_name != "human_approval":
            continue
        steps.append(
            {
                "step_id": s.step_id or f"step_{idx}",
                "title": s.title,
                "specialist": spec_name,
                "irreversible": bool(s.irreversible or spec_name == "human_approval"),
                "approval_summary": s.approval_summary or f"Approve action: {s.title}",
                "status": "pending",
                "envelope": None,
                "started_at": None,
                "finished_at": None,
            }
        )
    if not steps:
        for idx, name in enumerate(avail, start=1):
            steps.append(
                {
                    "step_id": f"step_{idx}",
                    "title": f"Run {name.replace('_', ' ')}",
                    "specialist": name,
                    "irreversible": False,
                    "approval_summary": "",
                    "status": "pending",
                    "envelope": None,
                    "started_at": None,
                    "finished_at": None,
                }
            )
        steps.append(
            {
                "step_id": f"step_{len(steps) + 1}",
                "title": "Approve Purchase Order Issuance",
                "specialist": "human_approval",
                "irreversible": True,
                "approval_summary": "Issue draft Purchase Order to selected vendor (irreversible commitment).",
                "status": "pending",
                "envelope": None,
                "started_at": None,
                "finished_at": None,
            }
        )
    return steps


def create_job(goal: str, dataset: str | None = None) -> str:
    job_id = uuid.uuid4().hex[:10]
    ds = dataset or _detect_dataset(goal)
    state = {
        "job_id": job_id,
        "goal": goal,
        "dataset": ds,
        "status": "planning",
        "created_at": _now_iso(),
        "updated_at": _now_iso(),
        "plan": [],
        "cross_checks": [],
        "final_summary": None,
        "run_info": {
            "model": get_model_name(),
            "total_seconds": 0.0,
            "approx_cost_usd": 0.0,
            "specialist_calls": 0,
            "llm_calls": 0,
            "input_tokens": 0,
            "output_tokens": 0,
        },
        "error": None,
    }
    save_state(job_id, state)
    append_log(job_id, "job_created", f"Created job for goal: {goal} (dataset={ds})")
    return job_id


async def _call_specialist(specialist: str, inputs: dict[str, Any]) -> dict[str, Any]:
    server_path = ROOT / "specialists" / f"{specialist}.py"
    if not server_path.exists():
        raise FileNotFoundError(f"Specialist server not found: {server_path}")

    if specialist == "bid_leveling":
        tool_name = "level_bids"
        args = {"bids": inputs["bids"]}
    elif specialist == "spec_compliance":
        tool_name = "check_compliance"
        args = {
            "spec_text": inputs["spec_text"],
            "submittal_text": inputs["submittal_text"],
            "spec_doc": inputs["spec_name"],
            "submittal_doc": inputs["submittal_name"],
        }
    elif specialist == "delivery_risk":
        tool_name = "assess_delivery_risk"
        args = {
            "schedule_csv": inputs["schedule_csv"],
            "po_text": inputs["po_text"],
            "schedule_doc": inputs["schedule_name"],
            "po_doc": inputs["po_name"],
        }
    else:
        raise ValueError(f"Unknown specialist: {specialist}")

    async with Client(server_path) as client:
        res = await client.call_tool(tool_name, args)
        data = res.data if hasattr(res, "data") else res
        if isinstance(data, str):
            data = json.loads(data)
        return data


def _extract_vendors_from_envelope(specialist: str, env: dict[str, Any]) -> set[str]:
    result = env.get("result") or {}
    vendors: set[str] = set()
    if specialist == "bid_leveling":
        rec = result.get("recommended_vendor")
        if rec:
            vendors.add(rec.strip())
    elif specialist == "spec_compliance":
        for src in env.get("sources") or []:
            q = src.get("quote", "")
            m = re.search(r"SUBMITTED BY:\s*(.+)", q, re.IGNORECASE)
            if m:
                vendors.add(m.group(1).strip())
        v = result.get("submitted_by")
        if v:
            vendors.add(v.strip())
    elif specialist == "delivery_risk":
        v = result.get("po_vendor")
        if v:
            vendors.add(v.strip())
    return {v for v in vendors if v}


def _run_cross_checks(plan: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Compare overlapping facts across specialists (B4). Flag any disagreement."""
    checks: list[dict[str, Any]] = []
    by_spec = {s["specialist"]: s["envelope"] for s in plan if s.get("envelope")}

    bid_env = by_spec.get("bid_leveling")
    spec_env = by_spec.get("spec_compliance")
    deliv_env = by_spec.get("delivery_risk")

    bid_rec = ((bid_env or {}).get("result") or {}).get("recommended_vendor", "").strip()
    po_vendor = ((deliv_env or {}).get("result") or {}).get("po_vendor", "").strip()
    sub_vendor = ((spec_env or {}).get("result") or {}).get("submitted_by", "").strip()

    if bid_rec and po_vendor and bid_rec.lower() != po_vendor.lower():
        checks.append(
            {
                "type": "vendor_mismatch",
                "severity": "high",
                "detail": (
                    f"Bid leveling recommends '{bid_rec}', but draft PO is addressed to '{po_vendor}'."
                ),
            }
        )
    if bid_rec and sub_vendor and bid_rec.lower() != sub_vendor.lower():
        checks.append(
            {
                "type": "submittal_vendor_mismatch",
                "severity": "medium",
                "detail": (
                    f"Bid leveling recommends '{bid_rec}', whereas reviewed submittal is from '{sub_vendor}'."
                ),
            }
        )
    if spec_env:
        items = (spec_env.get("result") or {}).get("requirements") or []
        deviations = [i for i in items if i.get("status") in ("deviates", "missing")]
        if deviations and po_vendor:
            checks.append(
                {
                    "type": "compliance_before_po",
                    "severity": "high",
                    "detail": (
                        f"Draft PO for '{po_vendor}' exists while submittal has {len(deviations)} "
                        "spec deviation(s)/missing item(s)."
                    ),
                }
            )
    return checks


def _build_final_summary(state: dict[str, Any]) -> dict[str, Any]:
    plan = state["plan"]
    cross_checks = state.get("cross_checks") or []
    recommendations: list[dict[str, Any]] = []
    risks: list[dict[str, Any]] = []
    compliance_gaps: list[dict[str, Any]] = []

    for step in plan:
        env = step.get("envelope") or {}
        res = env.get("result") or {}
        spec = step["specialist"]

        if spec == "bid_leveling" and res:
            rec_vendor = res.get("recommended_vendor", "")
            reason = res.get("recommendation_reason", "")
            if rec_vendor:
                recommendations.append(
                    {
                        "text": f"Recommended vendor: {rec_vendor}. {reason}",
                        "sources": env.get("sources", [])[:3],
                    }
                )
        elif spec == "spec_compliance" and res:
            for req in res.get("requirements") or []:
                if req.get("status") in ("deviates", "missing"):
                    compliance_gaps.append(
                        {
                            "text": f"[{req['status'].upper()}] {req.get('requirement', '')}: {req.get('detail', '')}",
                            "sources": req.get("sources", []),
                        }
                    )
        elif spec == "delivery_risk" and res:
            for item in res.get("at_risk_items") or []:
                risks.append(
                    {
                        "text": f"{item.get('item', '')} ({item.get('delivery_window', '')}): {item.get('reason', '')} Action: {item.get('suggested_action', '')}",
                        "sources": item.get("sources", []),
                    }
                )
        elif step["irreversible"]:
            recommendations.append(
                {
                    "text": f"Human decision on '{step['title']}': {step['status'].upper()}.",
                    "sources": [],
                }
            )

    for cc in cross_checks:
        risks.append({"text": f"Cross-check alert: {cc['detail']}", "sources": []})

    return {
        "recommendations": recommendations,
        "risks": risks,
        "compliance_gaps": compliance_gaps,
    }


def _accumulate_llm_meta(state: dict[str, Any], meta: dict[str, Any] | None) -> None:
    if not meta:
        return
    ri = state["run_info"]
    ri["llm_calls"] += 1
    ri["input_tokens"] += int(meta.get("input_tokens", 0))
    ri["output_tokens"] += int(meta.get("output_tokens", 0))
    ri["approx_cost_usd"] = round(ri["approx_cost_usd"] + float(meta.get("approx_cost_usd", 0.0)), 6)


async def run_job(job_id: str) -> None:
    t_start = time.perf_counter()
    state = load_state(job_id)
    usage = RunUsage()
    usage.calls = state["run_info"].get("llm_calls", 0)

    try:
        inputs = _load_inputs(state["dataset"])

        if not state["plan"]:
            state["status"] = "planning"
            save_state(job_id, state)
            plan = _build_plan(state["goal"], usage)
            state["plan"] = plan
            state["run_info"]["llm_calls"] = usage.calls
            state["run_info"]["input_tokens"] += usage.input_tokens
            state["run_info"]["output_tokens"] += usage.output_tokens
            state["run_info"]["approx_cost_usd"] = round(
                state["run_info"]["approx_cost_usd"] + usage.approx_cost_usd, 6
            )
            save_state(job_id, state)
            append_log(job_id, "plan_created", f"Planned {len(plan)} steps")

        state["status"] = "running"
        save_state(job_id, state)

        for step in state["plan"]:
            sid = step["step_id"]
            spec = step["specialist"]

            # Protocol 8: skip steps already completed or approved
            if step["status"] in ("done", "approved"):
                append_log(job_id, "step_skipped_resume", f"Skipped already-{step['status']} step", sid, spec)
                continue

            if step["status"] == "rejected":
                append_log(job_id, "step_skipped_resume", "Step was rejected by human", sid, spec)
                continue

            # Protocol 7: irreversible steps NEVER run without explicit approval
            if step["irreversible"] and step["status"] == "pending":
                step["status"] = "awaiting_approval"
                state["status"] = "awaiting_approval"
                state["updated_at"] = _now_iso()
                state["run_info"]["total_seconds"] = round(
                    state["run_info"]["total_seconds"] + (time.perf_counter() - t_start), 2
                )
                save_state(job_id, state)
                append_log(job_id, "approval_requested", step["approval_summary"], sid, spec)
                return

            if step["status"] == "needs_human":
                state["status"] = "needs_human"
                state["updated_at"] = _now_iso()
                state["run_info"]["total_seconds"] = round(
                    state["run_info"]["total_seconds"] + (time.perf_counter() - t_start), 2
                )
                save_state(job_id, state)
                return

            # Execute MCP specialist step
            step["status"] = "running"
            step["started_at"] = _now_iso()
            save_state(job_id, state)
            append_log(job_id, "step_started", f"Calling specialist {spec}", sid, spec)

            raw_env = await _call_specialist(spec, inputs)
            env = Envelope.model_validate(raw_env)
            env_dict = env.model_dump()

            state["run_info"]["specialist_calls"] += 1
            llm_meta = (env_dict.get("result") or {}).get("llm_meta")
            _accumulate_llm_meta(state, llm_meta)

            step["envelope"] = env_dict
            step["finished_at"] = _now_iso()
            append_log(
                job_id,
                "mcp_call",
                f"Specialist {spec} returned confidence={env.confidence}, needs_human={env.needs_human}",
                sid,
                spec,
            )

            # B4: cross-check overlapping facts across completed specialists
            new_checks = _run_cross_checks(state["plan"])
            prev_details = {c["detail"]: c for c in state.get("cross_checks", [])}
            merged_checks = []
            unacked_disagreement = False
            for c in new_checks:
                prev = prev_details.get(c["detail"])
                acked = bool(prev and prev.get("acknowledged"))
                c["acknowledged"] = acked
                if not acked:
                    unacked_disagreement = True
                merged_checks.append(c)
            state["cross_checks"] = merged_checks

            if new_checks:
                append_log(
                    job_id,
                    "cross_check",
                    f"Detected {len(new_checks)} cross-specialist disagreement(s)",
                    sid,
                    spec,
                )

            # Protocol 4 & B4: if confidence < 0.75 or needs_human or unacknowledged disagreement -> pause for human
            if env.needs_human or env.confidence < 0.75 or unacked_disagreement:
                step["status"] = "needs_human"
                state["status"] = "needs_human"
                state["updated_at"] = _now_iso()
                state["run_info"]["total_seconds"] = round(
                    state["run_info"]["total_seconds"] + (time.perf_counter() - t_start), 2
                )
                save_state(job_id, state)
                reason = env.notes or (
                    merged_checks[-1]["detail"] if unacked_disagreement else "Confidence below threshold"
                )
                append_log(
                    job_id,
                    "needs_human",
                    f"Paused at {spec}: {reason}",
                    sid,
                    spec,
                )
                return

            step["status"] = "done"
            state["updated_at"] = _now_iso()
            save_state(job_id, state)
            append_log(job_id, "step_completed", f"Completed {spec}", sid, spec)

        # Finalize job
        state["cross_checks"] = _run_cross_checks(state["plan"])
        state["final_summary"] = _build_final_summary(state)
        state["status"] = "done"
        state["updated_at"] = _now_iso()
        state["run_info"]["total_seconds"] = round(
            state["run_info"]["total_seconds"] + (time.perf_counter() - t_start), 2
        )
        save_state(job_id, state)
        append_log(job_id, "job_completed", "Job finished successfully")

    except Exception as exc:
        state["status"] = "failed"
        state["error"] = str(exc)
        state["updated_at"] = _now_iso()
        state["run_info"]["total_seconds"] = round(
            state["run_info"]["total_seconds"] + (time.perf_counter() - t_start), 2
        )
        save_state(job_id, state)
        append_log(job_id, "job_failed", f"Error: {exc}")


def handle_decision(job_id: str, step_id: str, approve: bool) -> dict[str, Any]:
    state = load_state(job_id)
    found = False
    for step in state["plan"]:
        if step["step_id"] == step_id:
            found = True
            if step["irreversible"]:
                step["status"] = "approved" if approve else "rejected"
            else:
                step["status"] = "done" if approve else "rejected"
            step["finished_at"] = _now_iso()
            append_log(
                job_id,
                "approval_granted" if approve else "approval_rejected",
                f"Human {'approved' if approve else 'rejected'} step {step_id}",
                step_id,
                step["specialist"],
            )
            break
    if not found:
        raise ValueError(f"Step {step_id} not found in job {job_id}")
    if approve:
        for cc in state.get("cross_checks", []):
            cc["acknowledged"] = True
    state["status"] = "running"
    state["updated_at"] = _now_iso()
    save_state(job_id, state)
    return state
