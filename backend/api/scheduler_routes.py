"""
Task Scheduler routes.
"""
from typing import Optional

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from scheduler.scheduler import scheduler_service

router = APIRouter()


class JobCreateRequest(BaseModel):
    name: str
    description: Optional[str] = ""
    trigger_type: str
    trigger_data: dict
    action_type: str
    action_data: dict


class JobUpdateRequest(BaseModel):
    name: Optional[str] = None
    description: Optional[str] = None
    enabled: Optional[bool] = None
    trigger_data: Optional[dict] = None
    action_data: Optional[dict] = None


@router.get("/api/scheduler/jobs")
async def scheduler_list_jobs():
    jobs = await scheduler_service.list_jobs()
    return {"jobs": jobs, "count": len(jobs)}


@router.post("/api/scheduler/jobs")
async def scheduler_create_job(req: JobCreateRequest):
    try:
        job = await scheduler_service.create_job(req.model_dump())
        return job
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.get("/api/scheduler/jobs/{job_id}")
async def scheduler_get_job(job_id: str):
    job = await scheduler_service.get_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")
    return job


@router.put("/api/scheduler/jobs/{job_id}")
async def scheduler_update_job(job_id: str, req: JobUpdateRequest):
    updates = {k: v for k, v in req.model_dump().items() if v is not None}
    try:
        job = await scheduler_service.update_job(job_id, updates)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")
    return job


@router.delete("/api/scheduler/jobs/{job_id}")
async def scheduler_delete_job(job_id: str):
    await scheduler_service.delete_job(job_id)
    return {"status": "deleted", "id": job_id}


@router.post("/api/scheduler/jobs/{job_id}/run")
async def scheduler_run_now(job_id: str):
    job = await scheduler_service.get_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")
    await scheduler_service.run_now(job_id)
    return {"status": "triggered", "id": job_id}


@router.get("/api/scheduler/jobs/{job_id}/runs")
async def scheduler_job_runs(job_id: str, limit: int = 20):
    runs = await scheduler_service.get_job_runs(job_id, limit)
    return {"runs": runs, "count": len(runs)}
