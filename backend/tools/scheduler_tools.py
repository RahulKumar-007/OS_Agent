"""
Scheduler Tools — Allows the chat agent to create and inspect scheduled jobs.
"""

from typing import Dict
from tools.base import Tool, ToolResult
from scheduler.scheduler import scheduler_service


class CreateScheduledJobTool(Tool):
    name = "create_scheduled_job"
    description = (
        "Schedule a recurring or one-time automated task (shell command, agent task, "
        "or desktop notification) using an interval (e.g. '1h', '1d', '7d'), cron "
        "expression (e.g. '0 9 * * 1'), or ISO datetime."
    )
    parameters_schema = {
        "name": "Short descriptive name for the job",
        "trigger_type": "'interval', 'cron', or 'datetime'",
        "trigger_value": "Interval spec (e.g. '24h', '7d'), 5-field cron (e.g. '0 9 * * 5'), or ISO datetime",
        "action_type": "'agent_task', 'shell', or 'notify'",
        "action_value": "Natural language prompt (for agent_task), shell command (for shell), or body text (for notify)",
        "description": "(optional) Longer description of the job",
    }

    async def execute(self, args: Dict) -> ToolResult:
        name = (args.get("name") or "").strip()
        trigger_type = (args.get("trigger_type") or "interval").strip()
        trigger_value = (args.get("trigger_value") or "").strip()
        action_type = (args.get("action_type") or "agent_task").strip()
        action_value = (args.get("action_value") or "").strip()
        description = (args.get("description") or "").strip()

        if not name or not trigger_value or not action_value:
            return ToolResult(
                success=False,
                message="name, trigger_value, and action_value are required",
            )

        if trigger_type == "interval":
            trigger_data = {"interval": trigger_value}
        elif trigger_type == "cron":
            trigger_data = {"cron": trigger_value}
        elif trigger_type == "datetime":
            trigger_data = {"datetime": trigger_value}
        else:
            return ToolResult(
                success=False,
                message=f"Unsupported trigger_type '{trigger_type}'. Use interval, cron, or datetime.",
            )

        if action_type == "shell":
            action_data = {"command": action_value}
        elif action_type == "notify":
            action_data = {"title": name, "body": action_value}
        elif action_type == "agent_task":
            action_data = {"message": action_value}
        else:
            return ToolResult(
                success=False,
                message=f"Unsupported action_type '{action_type}'. Use agent_task, shell, or notify.",
            )

        try:
            job = await scheduler_service.create_job(
                {
                    "name": name,
                    "description": description,
                    "trigger_type": trigger_type,
                    "trigger_data": trigger_data,
                    "action_type": action_type,
                    "action_data": action_data,
                }
            )
            return ToolResult(
                success=True,
                data=job,
                message=f"Scheduled job '{name}' created (next run: {job.get('next_run')})",
            )
        except Exception as e:
            return ToolResult(success=False, message=f"Failed to create scheduled job: {e}")


class ListScheduledJobsTool(Tool):
    name = "list_scheduled_jobs"
    description = "List all currently scheduled background jobs and their status."
    parameters_schema = {}

    async def execute(self, args: Dict) -> ToolResult:
        try:
            jobs = await scheduler_service.list_jobs()
            return ToolResult(
                success=True,
                data={"jobs": jobs, "count": len(jobs)},
                message=f"Found {len(jobs)} scheduled job(s)",
            )
        except Exception as e:
            return ToolResult(success=False, message=f"Failed to list scheduled jobs: {e}")


ALL_SCHEDULER_TOOLS = [
    CreateScheduledJobTool(),
    ListScheduledJobsTool(),
]
