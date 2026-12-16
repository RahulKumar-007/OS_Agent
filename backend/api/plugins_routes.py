"""
Application Plugin routes (VS Code, Docker, Package Manager, HTTP Tester, SQLite).
"""
import re
from typing import Optional

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from api.deps import deps
from tools.base import registry

router = APIRouter()


def _check_plugin_policy(action: str, paths: list):
    if deps.policy_engine:
        res = deps.policy_engine.validate_action(action, paths)
        if not res["allowed"]:
            raise HTTPException(status_code=403, detail=res["reason"])


class VSCodeOpenRequest(BaseModel):
    path: str
    line: Optional[int] = None
    new_window: Optional[bool] = False


class DockerActionRequest(BaseModel):
    action: str
    container: Optional[str] = ""
    image: Optional[str] = ""
    force: Optional[bool] = False


class DockerExecRequest(BaseModel):
    container: str
    command: str


class PackageRequest(BaseModel):
    manager: str
    action: str
    package: Optional[str] = ""
    global_flag: Optional[bool] = False
    dry_run: Optional[bool] = False


class HTTPReqModel(BaseModel):
    url: str
    method: Optional[str] = "GET"
    headers: Optional[dict] = None
    params: Optional[dict] = None
    json_body: Optional[dict] = None
    form_data: Optional[dict] = None
    text_body: Optional[str] = None
    timeout: Optional[float] = 30
    follow_redirects: Optional[bool] = True


class SQLiteQueryModel(BaseModel):
    database: str
    sql: str
    params: Optional[list] = None


@router.post("/api/plugin/vscode/open")
async def plugin_vscode_open(req: VSCodeOpenRequest):
    _check_plugin_policy("vscode_open", [req.path])
    tool = registry.get("vscode_open")
    if not tool:
        raise HTTPException(status_code=503, detail="vscode_open not available")
    result = await tool.execute(req.model_dump())
    if not result.success:
        raise HTTPException(status_code=400, detail=result.message)
    return {"message": result.message}


@router.get("/api/plugin/docker/list")
async def plugin_docker_list(list_type: str = "containers", all: bool = False):
    _check_plugin_policy("docker_list", [])
    tool = registry.get("docker_list")
    if not tool:
        raise HTTPException(status_code=503, detail="docker_list not available")
    result = await tool.execute({"type": list_type, "all": all})
    if not result.success:
        raise HTTPException(status_code=400, detail=result.message)
    return result.data


@router.post("/api/plugin/docker/action")
async def plugin_docker_action(req: DockerActionRequest):
    targets = [t for t in (req.container, req.image) if t]
    _check_plugin_policy("docker_action", targets)
    tool = registry.get("docker_action")
    if not tool:
        raise HTTPException(status_code=503, detail="docker_action not available")
    result = await tool.execute(req.model_dump())
    if not result.success:
        raise HTTPException(status_code=400, detail=result.message)
    return {"message": result.message, "data": result.data}


@router.get("/api/plugin/docker/logs")
async def plugin_docker_logs(container: str, tail: int = 50, since: str = ""):
    _check_plugin_policy("docker_logs", [container] if container else [])
    tool = registry.get("docker_logs")
    if not tool:
        raise HTTPException(status_code=503, detail="docker_logs not available")
    result = await tool.execute({"container": container, "tail": tail, "since": since})
    if not result.success:
        raise HTTPException(status_code=400, detail=result.message)
    return result.data


@router.post("/api/plugin/docker/exec")
async def plugin_docker_exec(req: DockerExecRequest):
    cmd_paths = re.findall(r"(?:~|/)[A-Za-z0-9_.\-/]+", req.command or "")
    targets = ([req.container] if req.container else []) + cmd_paths
    _check_plugin_policy("docker_exec", targets)
    tool = registry.get("docker_exec")
    if not tool:
        raise HTTPException(status_code=503, detail="docker_exec not available")
    result = await tool.execute(req.model_dump())
    if not result.success:
        raise HTTPException(status_code=400, detail=result.message)
    return result.data


@router.post("/api/plugin/packages")
async def plugin_packages(req: PackageRequest):
    _check_plugin_policy("package_manager", [req.package] if req.package else [])
    tool = registry.get("package_manager")
    if not tool:
        raise HTTPException(status_code=503, detail="package_manager not available")
    data = req.model_dump()
    data["global"] = data.pop("global_flag", False)
    result = await tool.execute(data)
    if not result.success:
        raise HTTPException(status_code=400, detail=result.message)
    return result.data


@router.post("/api/plugin/http")
async def plugin_http_request(req: HTTPReqModel):
    _check_plugin_policy("http_request", [req.url] if req.url else [])
    tool = registry.get("http_request")
    if not tool:
        raise HTTPException(status_code=503, detail="http_request not available")
    result = await tool.execute(req.model_dump())
    if not result.success:
        raise HTTPException(status_code=400, detail=result.message)
    return result.data


@router.post("/api/plugin/sqlite/query")
async def plugin_sqlite_query(req: SQLiteQueryModel):
    _check_plugin_policy("sqlite_query", [req.database])
    tool = registry.get("sqlite_query")
    if not tool:
        raise HTTPException(status_code=503, detail="sqlite_query not available")
    result = await tool.execute(req.model_dump())
    if not result.success:
        raise HTTPException(status_code=400, detail=result.message)
    return result.data


@router.get("/api/plugin/sqlite/tables")
async def plugin_sqlite_tables(database: str):
    _check_plugin_policy("sqlite_list_tables", [database])
    tool = registry.get("sqlite_list_tables")
    if not tool:
        raise HTTPException(status_code=503, detail="sqlite_list_tables not available")
    result = await tool.execute({"database": database})
    if not result.success:
        raise HTTPException(status_code=400, detail=result.message)
    return result.data
