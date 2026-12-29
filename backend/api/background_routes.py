"""
Background Task Delegation & Reports API routes.
Powers the voice-first Companion background mode and Mission Control live thinking view.
"""
from typing import Optional

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from agent.background_runner import background_runner

router = APIRouter()


class DelegateTaskRequest(BaseModel):
    instruction: str
    folder_path: Optional[str] = None
    mode: Optional[str] = None  # "folder_report" | "agent_task" | None (auto-detect)
    save_report: bool = True
    max_files: int = 40


@router.post("/api/background/delegate")
async def delegate_background_task(req: DelegateTaskRequest):
    """Delegate a task to execute asynchronously in the background."""
    try:
        job = await background_runner.start_job(
            instruction=req.instruction,
            folder_path=req.folder_path,
            mode=req.mode,
            save_report=req.save_report,
            max_files=req.max_files,
        )
        return {"job": job, "status": "queued"}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.get("/api/background/jobs")
async def list_background_jobs(limit: int = 30):
    jobs = await background_runner.list_jobs(limit=limit)
    active_count = sum(1 for j in jobs if j.get("status") in ("queued", "running", "awaiting_approval"))
    return {"jobs": jobs, "count": len(jobs), "active_count": active_count}


@router.get("/api/background/jobs/{job_id}")
async def get_background_job(job_id: str):
    job = await background_runner.get_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Background job not found")
    return job


@router.post("/api/background/jobs/{job_id}/cancel")
async def cancel_background_job(job_id: str):
    ok = await background_runner.cancel_job(job_id)
    if not ok:
        raise HTTPException(status_code=404, detail="Background job not found")
    return {"status": "cancelled", "id": job_id}


@router.get("/api/background/reports")
async def list_background_reports(limit: int = 40):
    reports = await background_runner.list_reports(limit=limit)
    return {"reports": reports, "count": len(reports)}
