"""
Shared API runtime dependencies initialized at application startup.
"""
from typing import Optional

from agent.background_runner import background_runner
from agent.executor import Executor
from agent.planner import Planner
from agent.synthesizer import Synthesizer
from llm.client import LLMClient
from memory.memory_store import MemoryStore
from permissions.policy import PolicyEngine
from scheduler.scheduler import scheduler_service
from tools.base import registry


class AppDependencies:
    llm_client: Optional[LLMClient] = None
    policy_engine: Optional[PolicyEngine] = None
    memory_store: Optional[MemoryStore] = None
    planner: Optional[Planner] = None
    executor: Optional[Executor] = None
    synthesizer: Optional[Synthesizer] = None


deps = AppDependencies()


def init_dependencies(llm: LLMClient, policy: PolicyEngine, memory: MemoryStore):
    """Initialize route and scheduler dependencies. Called from main.py."""
    from api.event_hub import hub
    from voice.neural_tts import normalize_for_speech

    deps.llm_client = llm
    deps.policy_engine = policy
    deps.memory_store = memory
    deps.planner = Planner(llm, registry)
    deps.executor = Executor(registry, policy)
    deps.synthesizer = Synthesizer(llm)
    background_runner.configure(
        llm_client=llm,
        policy_engine=policy,
        planner=deps.planner,
        executor=deps.executor,
        synthesizer=deps.synthesizer,
    )
    scheduler_service.set_agent(deps.planner, deps.executor, deps.synthesizer)

    async def _on_scheduler_execute(job: dict, run_result: dict):
        status = run_result.get("status", "success")
        name = job.get("name") or "Scheduled Task"
        output = (run_result.get("output") or "").strip()
        error = (run_result.get("error") or "").strip()
        if status == "success":
            summary = output or f"{name} completed."
            spoken = normalize_for_speech(f"Scheduled job {name} finished. {summary}", max_chars=240)
        else:
            summary = error or f"{name} failed."
            spoken = normalize_for_speech(f"Scheduled job {name} failed: {summary}", max_chars=240)
        await hub.emit_task_notification(
            task_id=job.get("id", ""),
            status="completed" if status == "success" else "failed",
            title=f"Scheduled: {name}",
            summary=summary,
            spoken_summary=spoken,
            reversible_steps=0,
            source="scheduler",
        )

    scheduler_service.set_executor(_on_scheduler_execute)
