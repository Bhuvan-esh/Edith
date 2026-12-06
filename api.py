"""FastAPI backend for EDITH: job orchestration, approval gates, action log, and PWA static serving."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from fastapi import BackgroundTasks, FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from edith.conductor import create_job, handle_decision, load_state, read_log, run_job

ROOT = Path(__file__).resolve().parent
WEB_DIR = ROOT / "web"

app = FastAPI(title="EDITH Conductor API", version="1.0.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


class CreateJobRequest(BaseModel):
    goal: str
    dataset: str | None = None


class DecisionRequest(BaseModel):
    step_id: str


@app.post("/jobs")
async def create_job_endpoint(req: CreateJobRequest, bg: BackgroundTasks) -> dict[str, str]:
    goal = req.goal.strip()
    if not goal:
        raise HTTPException(status_code=400, detail="goal must not be empty")
    job_id = create_job(goal, dataset=req.dataset)
    bg.add_task(run_job, job_id)
    return {"job_id": job_id}


@app.get("/jobs/{job_id}")
async def get_job_endpoint(job_id: str) -> dict[str, Any]:
    try:
        return load_state(job_id)
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail="Job not found")


@app.post("/jobs/{job_id}/approve")
async def approve_step_endpoint(
    job_id: str, req: DecisionRequest, bg: BackgroundTasks
) -> dict[str, Any]:
    try:
        state = handle_decision(job_id, req.step_id, approve=True)
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail="Job not found")
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    bg.add_task(run_job, job_id)
    return state


@app.post("/jobs/{job_id}/reject")
async def reject_step_endpoint(
    job_id: str, req: DecisionRequest, bg: BackgroundTasks
) -> dict[str, Any]:
    try:
        state = handle_decision(job_id, req.step_id, approve=False)
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail="Job not found")
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    bg.add_task(run_job, job_id)
    return state


@app.post("/jobs/{job_id}/resume")
async def resume_job_endpoint(job_id: str, bg: BackgroundTasks) -> dict[str, str]:
    try:
        load_state(job_id)
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail="Job not found")
    bg.add_task(run_job, job_id)
    return {"job_id": job_id, "status": "resuming"}


@app.get("/jobs/{job_id}/log")
async def get_job_log_endpoint(job_id: str) -> dict[str, Any]:
    try:
        load_state(job_id)
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail="Job not found")
    return {"job_id": job_id, "log": read_log(job_id)}


@app.get("/health")
async def health() -> dict[str, str]:
    return {"status": "ok"}


if WEB_DIR.exists():
    @app.get("/")
    async def serve_index() -> FileResponse:
        return FileResponse(WEB_DIR / "index.html")

    app.mount("/", StaticFiles(directory=str(WEB_DIR), html=True), name="web")
