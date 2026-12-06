"""B6 Restart Test: start a job, kill the server mid-run, restart, and assert no step runs twice."""

from __future__ import annotations

import json
import subprocess
import sys
import time
import urllib.request
from collections import Counter

PORT = 8767
BASE = f"http://127.0.0.1:{PORT}"


def _start_server() -> subprocess.Popen:
    proc = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "api:app", "--host", "127.0.0.1", "--port", str(PORT)],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    for _ in range(30):
        try:
            with urllib.request.urlopen(f"{BASE}/health") as r:
                if r.status == 200:
                    return proc
        except Exception:
            time.sleep(0.3)
    proc.kill()
    raise RuntimeError("Server failed to start")


def _get(path: str) -> dict:
    with urllib.request.urlopen(f"{BASE}{path}") as r:
        return json.loads(r.read().decode())


def _post(path: str, payload: dict) -> dict:
    req = urllib.request.Request(
        f"{BASE}{path}",
        data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req) as r:
        return json.loads(r.read().decode())


def main() -> None:
    proc = _start_server()
    try:
        job_id = _post(
            "/jobs",
            {
                "goal": (
                    "Level the 3 HVAC RTU vendor bids, check submittal compliance against CSI 23 74 13, "
                    "assess delivery risk against schedule, and prepare the PO for approval."
                )
            },
        )["job_id"]
        print(f"[1] Started job {job_id}")

        # Wait until at least 1 step is done (mid-run)
        for _ in range(60):
            state = _get(f"/jobs/{job_id}")
            done_steps = [s for s in state.get("plan", []) if s["status"] == "done"]
            if done_steps:
                print(f"[2] Mid-run: {len(done_steps)} step(s) done -> killing server!")
                break
            time.sleep(0.8)
        else:
            raise RuntimeError("Timed out waiting for first step to complete")

        done_before_kill = [s["step_id"] for s in state.get("plan", []) if s["status"] == "done"]
        proc.kill()
        proc.wait(timeout=5)
    except Exception:
        proc.kill()
        raise

    # Restart server and resume job
    proc = _start_server()
    try:
        print("[3] Server restarted; resuming job...")
        _post(f"/jobs/{job_id}/resume", {})

        for _ in range(60):
            state = _get(f"/jobs/{job_id}")
            if state["status"] in ("awaiting_approval", "needs_human"):
                paused = [s for s in state["plan"] if s["status"] == state["status"]][0]
                print(f"[4] Approving paused step {paused['step_id']} ({state['status']})")
                _post(f"/jobs/{job_id}/approve", {"step_id": paused["step_id"]})
            elif state["status"] in ("done", "failed"):
                break
            time.sleep(1.0)

        assert state["status"] == "done", f"Expected done, got {state['status']}: {state.get('error')}"
        log = _get(f"/jobs/{job_id}/log")["log"]

        started_counts = Counter(e["step_id"] for e in log if e["event"] == "step_started")
        mcp_counts = Counter(e["step_id"] for e in log if e["event"] == "mcp_call")
        skipped = [e["step_id"] for e in log if e["event"] == "step_skipped_resume"]

        print(f"[5] step_started counts: {dict(started_counts)}")
        print(f"[6] mcp_call counts: {dict(mcp_counts)}")
        print(f"[7] step_skipped_resume: {skipped}")

        for sid in done_before_kill:
            assert sid in skipped, f"Completed step {sid} was not skipped on resume"
            assert started_counts[sid] == 1, f"Completed step {sid} ran {started_counts[sid]} times (expected 1)"
        for sid, cnt in mcp_counts.items():
            assert cnt == 1, f"Specialist call for {sid} completed {cnt} times (expected 1)"

        print("PASS: Restart test succeeded — no completed step ran twice.")
    finally:
        proc.terminate()
        proc.wait(timeout=5)


if __name__ == "__main__":
    main()
