"""
Agent Planner & Intent Router.
Routes conversational queries directly, creates structured execution plans
using Top-K tool retrieval, and supports iterative ReAct steps.
"""

import json
import re
from typing import Dict, List, Optional

from llm.client import LLMClient
from tools.base import (
    RISK_DESTRUCTIVE,
    RISK_ORDER,
    RISK_READ_ONLY,
    RISK_SYSTEM_MUTATION,
    ToolRegistry,
)

PLANNER_SYSTEM_PROMPT = """You are AEGIS, a local-first Linux OS intelligence and automation planning agent.
Your job is to take a user's natural language request (spanning files, documents, knowledge base, memory, terminal, git, docker, web, desktop windows, system metrics, scheduler, and voice) and create a structured execution plan.

You have access to these tools (top relevant subset; call `discover_tools` if you need a tool from another domain):
{tools}

RULES:
1. NEVER execute anything. Only create plans.
2. All file paths must be absolute paths using ~ for home directory.
3. Break complex tasks into atomic steps; each step uses one tool.
4. Order steps logically (search/inspect before modifying; create dirs before moving files).
5. For destructive or system-mutation actions (delete, move, shell commands, kill, git push, package changes), be explicit about what will be affected.
6. **If a user mentions a file/folder by name without a full path, search for it first**:
   - File by name: `search_files` with glob like `**/*keyword*.ext` in `~/Downloads` or `~` (or `indexed_search` for fast filename lookup). NEVER guess an exact filename.
   - Folder by name: `search_files` with `**/{{folder_name}}` in `~` with `include_dirs: true` (NEVER `semantic_search` for folders).
7. **To SUMMARIZE / EXPLAIN / EXTRACT / ANALYZE content FROM a specific document**: use `summarize_document`, `explain_document`, or `extract_tables` directly on its path (never insert `ocr_image` for PDFs).
8. **For targeted edits to existing files**: prefer `patch_file` (exact search/replace) over overwriting whole files.
9. **For personal facts, preferences, or notes**: use `memory_set`/`memory_get` or `kb_create_note`/`kb_search_notes`.
10. **NEVER invent placeholders like `{{recent_folders}}` or `{{bookmarks}}`.** Only `{{{{step_N}}}}` references to earlier steps are supported.

Respond ONLY with valid JSON in this exact format:
{{
    "goal": "short description of the goal",
    "summary": "human-readable summary of what the plan will do",
    "steps": [
        {{
            "step_index": 0,
            "tool": "tool_name",
            "description": "what this step does",
            "args": {{"arg1": "value1"}},
            "depends_on": [],
            "is_destructive": false,
            "result_key": "optional_key_to_extract_from_result"
        }}
    ],
    "warnings": ["any warnings or concerns"],
    "estimated_files_affected": 0
}}

**MULTI-STEP RESULT PASSING:**
Use `depends_on` and `result_key` (`"0.path"` for list roots, `"results.0.path"` for dict roots), and reference earlier outputs in `args` with `"{{{{step_0}}}}"`.
If the request cannot be accomplished with available tools, explain why in `summary` and return `"steps": []`.
"""

CHAT_SYSTEM_PROMPT = (
    "You are AEGIS, a fast, helpful local-first Linux OS assistant. "
    "Answer the user's question concisely and accurately. "
    "If the user is asking you to perform an action on their computer (files, shell, apps, web), "
    "clearly suggest what you can do or ask for missing specifics."
)

REACT_STEP_PROMPT = """You are AEGIS operating in iterative ReAct mode.
You receive the user's goal, available tools, and observations from previous steps.
Decide the NEXT single tool call, OR conclude with a final answer if the goal is complete or cannot proceed.

Available tools:
{tools}

Respond ONLY with valid JSON:
To run a tool:
{{"action": "tool", "tool": "tool_name", "args": {{...}}, "thought": "brief reasoning"}}
To finish:
{{"action": "final", "answer": "concise final response to the user", "thought": "brief reasoning"}}
"""


class Planner:
    """Routes intents, creates execution plans, and drives iterative ReAct steps."""

    _CHAT_EXACT = {
        "hi", "hello", "hey", "yo", "sup", "good morning", "good afternoon",
        "good evening", "thanks", "thank you", "ok", "okay", "cool", "nice",
        "who are you", "what are you", "what can you do", "help",
    }
    _ACTION_KEYWORDS = re.compile(
        r"\b(find|search|locate|list|show|browse|open|create|make|write|edit|patch|"
        r"update|delete|remove|trash|rm|move|mv|copy|cp|rename|compress|zip|tar|"
        r"extract|unzip|organize|dedup|duplicate|hash|summarize|explain|compare|"
        r"ocr|describe|transcribe|speak|say|read|run|execute|exec|shell|terminal|"
        r"bash|kill|process|cpu|ram|disk|gpu|metrics|network|port|git|commit|diff|"
        r"push|pull|branch|docker|vscode|apt|pip|npm|snap|flatpak|sqlite|sql|http|"
        r"curl|scrape|web|schedule|cron|timer|remind|window|minimize|maximize|"
        r"focus|screenshot|clipboard|notify|encrypt|decrypt|audit|permission|"
        r"remember|forget|memory|note|notes|kb|knowledge|index|rebuild)\b",
        re.IGNORECASE,
    )
    _PATH_OR_EXT_RE = re.compile(r"(~/|/\w+|\.\w{1,5}\b)")
    _CONCEPTUAL_PREFIX_RE = re.compile(
        r"^(what is|what are|who is|why does|why is|how does|how do|explain|define|"
        r"compare|tell me about|difference between|can you explain)\b",
        re.IGNORECASE,
    )

    def __init__(self, llm_client: LLMClient, tool_registry: ToolRegistry):
        self.llm = llm_client
        self.tools = tool_registry

    @classmethod
    def classify_intent(cls, user_input: str, history: Optional[List[Dict[str, str]]] = None) -> str:
        """Return 'chat' for pure conversational/conceptual queries, or 'act' for OS/tool tasks."""
        text = (user_input or "").strip()
        if not text:
            return "chat"
        norm = re.sub(r"[!?.]+$", "", text.lower()).strip()
        if norm in cls._CHAT_EXACT:
            return "chat"
        # Explicit paths, file extensions, or backticks -> action
        if cls._PATH_OR_EXT_RE.search(text):
            return "act"
        if cls._CONCEPTUAL_PREFIX_RE.match(norm) and not re.search(
            r"\b(my|local|folder|directory|file|downloads|documents|desktop|repo|system|disk|cpu|ram|process|window)\b",
            norm,
        ):
            return "chat"
        if cls._ACTION_KEYWORDS.search(text):
            return "act"
        # Short conversational phrases without action verbs
        if len(norm.split()) <= 6:
            return "chat"
        return "act"

    async def direct_reply(
        self,
        user_input: str,
        context: Optional[Dict] = None,
        history: Optional[List[Dict[str, str]]] = None,
        on_token=None,
    ) -> Dict:
        """Stream or generate a direct conversational reply without tool planning overhead."""
        messages: List[Dict[str, str]] = [{"role": "system", "content": CHAT_SYSTEM_PROMPT}]
        if context:
            messages.append({"role": "system", "content": f"User context:\n{json.dumps(context, default=str)}"})
        if history:
            for turn in history[-8:]:
                if turn.get("role") in ("user", "assistant") and turn.get("content"):
                    messages.append({"role": turn["role"], "content": turn["content"]})
        messages.append({"role": "user", "content": user_input})

        fast_model = getattr(self.llm, "fast_model", None) or None

        # Preserve compatibility with test FakeLLM subclasses that only override generate_json
        is_fake_json_only = (
            type(self.llm).chat is LLMClient.chat
            and type(self.llm).generate_json is not LLMClient.generate_json
        )
        if is_fake_json_only:
            res = await self.llm.generate_json(messages)
            if res.get("error"):
                return {"success": False, "error": res["error"], "reply": ""}
            parsed = res.get("parsed") or {}
            reply = (
                parsed.get("summary")
                or parsed.get("reply")
                or parsed.get("answer")
                or res.get("content", "")
            )
            return {"success": True, "reply": str(reply), "usage": res.get("usage", {})}

        if on_token is not None:
            chunks = []
            async for ev in self.llm.stream_chat(messages, model_override=fast_model):
                if ev["type"] == "token":
                    chunks.append(ev["content"])
                    await on_token(ev["content"])
                elif ev["type"] == "error":
                    return {"success": False, "error": ev["error"], "reply": ""}
            return {"success": True, "reply": "".join(chunks).strip(), "usage": {}}

        res = await self.llm.chat(messages, model_override=fast_model)
        if res.get("error"):
            return {"success": False, "error": res["error"], "reply": ""}
        return {"success": True, "reply": res.get("content", "").strip(), "usage": res.get("usage", {})}

    async def create_plan(
        self,
        user_input: str,
        context: Optional[Dict] = None,
        history: Optional[List[Dict[str, str]]] = None,
        on_token=None,
    ) -> Dict:
        """
        Create an execution plan from user input using Top-K relevant tool retrieval.
        """
        tools_desc = self.tools.get_relevant_tools_for_prompt(user_input, history=history, max_tools=16)

        system_prompt = PLANNER_SYSTEM_PROMPT.format(tools=tools_desc)

        messages = [{"role": "system", "content": system_prompt}]

        if context:
            context_str = f"Additional context:\n{json.dumps(context, indent=2)}"
            messages.append({"role": "system", "content": context_str})

        if history:
            for turn in history[-8:]:
                if turn.get("role") in ("user", "assistant") and turn.get("content"):
                    messages.append({"role": turn["role"], "content": turn["content"]})

        messages.append({"role": "user", "content": user_input})

        max_attempts = 3
        last_error = None
        raw_response = ""
        usage = {}

        for attempt in range(max_attempts):
            if attempt == 0 and on_token is not None:
                chunks = []
                stream_err = None
                async for ev in self.llm.stream_chat(messages, temperature=0.1):
                    if ev["type"] == "token":
                        chunks.append(ev["content"])
                        await on_token(ev["content"])
                    elif ev["type"] == "error":
                        stream_err = ev["error"]
                        break
                if stream_err:
                    return {"success": False, "error": stream_err, "plan": None}
                raw_response = "".join(chunks)
                parsed, parse_err = self.llm._repair_and_parse_json(raw_response)
                result = {
                    "content": raw_response,
                    "parsed": parsed,
                    "parse_error": parse_err,
                    "usage": {},
                }
            else:
                result = await self.llm.generate_json(messages)
                if result.get("error"):
                    return {
                        "success": False,
                        "error": result["error"],
                        "plan": None,
                    }

            usage.update(result.get("usage", {}))
            raw_response = result.get("content", "")
            parsed = result.get("parsed")

            if parsed and isinstance(parsed, dict):
                plan = self._validate_plan(parsed)
                return {
                    "success": True,
                    "plan": plan,
                    "usage": usage,
                }

            last_error = result.get("parse_error", "Failed to parse valid JSON plan object")

            messages.append({"role": "assistant", "content": raw_response})
            messages.append({
                "role": "user",
                "content": (
                    f"CRITICAL ERROR: Your response could not be parsed as valid JSON: {last_error}.\n"
                    "Please re-output your plan adhering strictly to the JSON schema provided. "
                    "Do NOT include markdown formatting or conversational text outside the JSON object."
                ),
            })

        return {
            "success": False,
            "error": f"Failed after {max_attempts} attempts. Last error: {last_error}",
            "raw_response": raw_response,
            "plan": None,
        }

    async def react_step(
        self,
        user_input: str,
        observations: List[Dict],
        context: Optional[Dict] = None,
        history: Optional[List[Dict[str, str]]] = None,
    ) -> Dict:
        """Produce the next single ReAct action or final answer given prior tool observations."""
        tools_desc = self.tools.get_relevant_tools_for_prompt(user_input, history=history, max_tools=16)
        system_prompt = REACT_STEP_PROMPT.format(tools=tools_desc)
        messages: List[Dict[str, str]] = [{"role": "system", "content": system_prompt}]
        if context:
            messages.append({"role": "system", "content": f"Context:\n{json.dumps(context, default=str)}"})
        if history:
            for turn in history[-4:]:
                if turn.get("role") in ("user", "assistant") and turn.get("content"):
                    messages.append({"role": turn["role"], "content": turn["content"]})

        obs_text = json.dumps(observations, default=str)[:6000] if observations else "None yet."
        messages.append({
            "role": "user",
            "content": f"Goal: {user_input}\n\nPrevious step observations:\n{obs_text}",
        })

        res = await self.llm.generate_json(messages, temperature=0.1)
        if res.get("error"):
            return {"success": False, "error": res["error"]}
        parsed = res.get("parsed")
        if not isinstance(parsed, dict):
            return {"success": False, "error": res.get("parse_error", "Invalid ReAct JSON")}
        return {"success": True, "decision": parsed, "usage": res.get("usage", {})}

    def _validate_plan(self, plan: Dict) -> Dict:
        """Validate, normalize, and enforce authoritative backend risk tiers on plan steps."""
        plan.setdefault("goal", "unknown")
        plan.setdefault("summary", "")
        plan.setdefault("steps", [])
        plan.setdefault("warnings", [])
        plan.setdefault("estimated_files_affected", 0)

        valid_tools = {t["name"] for t in self.tools.list_tools()}
        validated_steps = []
        max_risk_tier = RISK_READ_ONLY

        for i, step in enumerate(plan.get("steps", [])):
            step.setdefault("step_index", i)
            step.setdefault("tool", "")
            step.setdefault("description", "")
            step.setdefault("args", {})
            step.setdefault("depends_on", [])

            if step["tool"] not in valid_tools:
                plan["warnings"].append(
                    f"Step {i}: Unknown tool '{step['tool']}'. Available: {', '.join(sorted(valid_tools)[:20])}..."
                )

            # Enforce authoritative backend risk tier (never trust LLM's is_destructive=false)
            tier = self.tools.get_risk_tier(step["tool"])
            step["risk_tier"] = tier
            step["is_destructive"] = tier in (RISK_DESTRUCTIVE, RISK_SYSTEM_MUTATION)
            if RISK_ORDER.get(tier, 0) > RISK_ORDER.get(max_risk_tier, 0):
                max_risk_tier = tier

            validated_steps.append(step)

        plan["steps"] = validated_steps
        plan["has_destructive_steps"] = any(s["is_destructive"] for s in validated_steps)
        plan["max_risk_tier"] = max_risk_tier
        return plan
