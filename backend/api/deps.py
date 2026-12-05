"""
Shared API runtime dependencies initialized at application startup.
"""
from typing import Optional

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
    deps.llm_client = llm
    deps.policy_engine = policy
    deps.memory_store = memory
    deps.planner = Planner(llm, registry)
    deps.executor = Executor(registry, policy)
    deps.synthesizer = Synthesizer(llm)
    scheduler_service.set_agent(deps.planner, deps.executor, deps.synthesizer)
