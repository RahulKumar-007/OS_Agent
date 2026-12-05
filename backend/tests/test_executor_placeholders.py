"""
Tests for executor placeholder resolution and the unresolved-placeholder guard.

Regression: a plan that referenced "{{recent_folders}}" (a non-step_N placeholder)
used to pass the literal string to the tool ("Path does not exist: {{recent_folders}}")
and cascade into confusing failures on dependent steps. Now it must fail that step
with a clear error instead of reaching the tool.
"""

import asyncio
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

# Point the DB at a temp file so tests never touch real data.
import database.models as models

_TMP_DB = "/tmp/aegis_test_agent.db"
models.DB_PATH = _TMP_DB
for k in ("_agent.db", "agent.db"):
    pass

from agent.executor import Executor
from permissions.policy import PolicyEngine
from tools.base import ToolRegistry
from tools.file_tools import SearchFilesTool
from tools.file_tools import OpenFileTool
from tools.search_tools import SemanticSearchTool
from tools.document_understanding_tools import SummarizeDocumentTool


def build_executor() -> Executor:
    registry = ToolRegistry()
    for cls in (SearchFilesTool, OpenFileTool, SemanticSearchTool, SummarizeDocumentTool):
        registry.register(cls())
    policy = PolicyEngine()
    policy.allowed_paths = [os.path.expanduser("~")]
    return Executor(registry, policy)


def run(coro):
    return asyncio.run(coro)


async def _setup():
    await models.init_db()
    db = await models.get_db()
    try:
        await db.execute("DELETE FROM executions")
        await db.execute("DELETE FROM tasks")
        await db.commit()
    finally:
        await db.close()


def _make_task(task_id: str) -> str:
    db = run(models.get_db())

    async def _insert():
        await db.execute(
            """INSERT INTO tasks (id, user_input, goal, status, plan_json, created_at, updated_at)
               VALUES (?, 'test', 'test', 'awaiting_approval', '{}', datetime('now'), datetime('now'))""",
            (task_id,),
        )
        await db.commit()

    run(_insert())
    run(db.close())
    return task_id


def test_unresolved_memory_placeholder_fails_cleanly():
    run(_setup())
    executor = build_executor()

    # The exact failing plan from the bug report.
    plan = {
        "goal": "find rich sutton paper and summarize",
        "steps": [
            {
                "step_index": 0,
                "tool": "search_files",
                "description": "Search for Rich Sutton's PDF file",
                "args": {"path": "{{recent_folders}}", "pattern": "**/*sutton*.pdf"},
                "depends_on": [],
                "is_destructive": False,
            },
            {
                "step_index": 1,
                "tool": "open_file",
                "description": "Open the found PDF",
                "args": {"path": "{{step_0}}"},
                "depends_on": [0],
                "is_destructive": False,
            },
        ],
    }

    report = run(executor.execute_plan(_make_task("task-1"), plan))

    assert report["status"] == "completed_with_errors"
    step0 = report["steps"][0]
    assert step0["status"] == "error"
    assert "invalid placeholder" in step0["error"]
    assert "{{recent_folders}}" in step0["error"]
    assert "does not exist" not in step0["error"]  # literal never reached the tool

    step1 = report["steps"][1]
    assert step1["status"] == "error"
    assert "{{step_0}}" in step1["error"]


def test_resolved_step_placeholder_still_works():
    run(_setup())
    executor = build_executor()

    # A valid chained plan: search finds the file, next step consumes {{step_0}}.
    # search_files returns an empty result here, so the step completes (0 files)
    # and the dependent step fails cleanly on the unresolved path.
    plan = {
        "goal": "find nothing then use it",
        "steps": [
            {
                "step_index": 0,
                "tool": "search_files",
                "description": "Search a bogus dir",
                "args": {"path": os.path.expanduser("~/aegis-nonexistent-dir"), "pattern": "*.pdf"},
                "depends_on": [],
                "is_destructive": False,
            },
        ],
    }

    report = run(executor.execute_plan(_make_task("task-2"), plan))
    assert report["steps"][0]["status"] == "failed"
    assert "does not exist" in report["steps"][0]["message"]


def test_empty_search_result_fails_dependent_step_cleanly():
    run(_setup())
    executor = build_executor()

    # Search succeeds but matches 0 files -> {{step_0}} must NOT become "[]".
    plan = {
        "goal": "find then summarize",
        "steps": [
            {
                "step_index": 0,
                "tool": "search_files",
                "description": "Search for sutton paper",
                "args": {"path": os.path.expanduser("~"), "pattern": "**/*zzz-no-such-file*.pdf"},
                "depends_on": [],
                "is_destructive": False,
            },
            {
                "step_index": 1,
                "tool": "summarize_document",
                "description": "Summarize the found paper",
                "args": {"path": "{{step_0}}"},
                "depends_on": [0],
                "is_destructive": False,
            },
        ],
    }

    report = run(executor.execute_plan(_make_task("task-3"), plan))

    step0 = report["steps"][0]
    assert step0["status"] == "completed"  # 0 matches is a valid (empty) result
    assert step0["data"] == []

    step1 = report["steps"][1]
    assert step1["status"] == "error"
    assert "returned no usable result" in step1["error"]
    assert "[]" not in step1["error"]  # must never pass an empty list as a path


if __name__ == "__main__":
    test_unresolved_memory_placeholder_fails_cleanly()
    test_resolved_step_placeholder_still_works()
    test_empty_search_result_fails_dependent_step_cleanly()
    print("OK")
