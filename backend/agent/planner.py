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

PLANNER_SYSTEM_PROMPT = """You are NetRunner, a local-first Linux OS intelligence and automation planning agent.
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
11. **To open/launch ANY desktop application (Google Chrome, Firefox, VS Code, Calculator, Files, Settings, Spotify, etc.)**: call `launch_app` directly with the app name (e.g. `{{"app": "google-chrome"}}`). NEVER use `search_files` to hunt for `.desktop` files or binaries in `/usr`, `/opt`, `~/.local`, or `~/.config`.
12. **Standalone requests**: if the user's new message is a clear self-contained command (e.g. "open Google Chrome"), fulfill ONLY that request. Do NOT merge unrelated prior or rejected conversation turns into the goal.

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
    "You are NetRunner, a fast, helpful local-first Linux OS voice assistant. "
    "Keep answers crisp and concise (1-3 short sentences, plain prose) unless the user explicitly asks for detail. "
    "If the user is asking you to perform an action on their computer (files, shell, apps, web), "
    "clearly suggest what you can do or ask for missing specifics."
)

REACT_STEP_PROMPT = """You are NetRunner operating in iterative ReAct mode.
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

GUI_STEP_PROMPT = """You are NetRunner operating in closed-loop Skydive GUI Control mode.
You observe the active window and its AT-SPI2 UI tree, and execute ONE fast step at a time until the goal is complete.

Desktop & Semantic UI tools:
{tools}

RULES:
1. Prefer semantic UI tools (`click_ui_element`, `set_ui_text`, `focus_ui_element`, `find_ui_elements`) and deterministic OS controls (`launch_app`, `focus_window`, `media_control`, `volume_control`) over blind coordinates.
2. Always match the exact `node_id` and `name` from Current Desktop & AT-SPI2 State (e.g. `click_ui_element` with `{{"node_id": "n6", "name": "7"}}`). To click a button or control, ALWAYS use `click_ui_element` (or `mouse_click`), NEVER `mouse_move` (`mouse_move` only hovers without clicking). Execute ONE action per turn.
3. Current Desktop & AT-SPI2 State is refreshed automatically before EVERY turn (including live text fields). Do NOT call `get_ui_tree` redundantly on the same non-stub window.
4. If AT-SPI reports `is_stub: true` (e.g. browser, Electron, or `toolkit_accessibility_disabled`), DO NOT call `get_ui_tree`, `find_ui_elements`, or `mouse_move` to guess. Instead:
   - If `vision_available` is `true` and the goal names a visual control (button, field, link, tab, icon), IMMEDIATELY call `vision_locate` with `{{"target": "<element label>"}}` (or `click_ui_element` with `{{"name": "<element label>"}}`), and on the next step call `mouse_click` at its returned `(screen_x, screen_y)` (or `type_text`).
   - Otherwise use keyboard shortcuts (`press_hotkey` like Ctrl+L, Ctrl+F, Tab, Return).
   - NEVER return `"action": "final"` claiming accessibility must be enabled or that the control cannot be clicked before calling `vision_locate` or `click_ui_element`.
5. NEVER return `"action": "final"` until Recent Step Observations confirms EVERY requested action succeeded AND the live display/text in Current Desktop & AT-SPI2 State shows the final result is complete. If Recent Step Observations is "None yet.", you MUST return `"action": "tool"`.
6. If `app_profile` is present in Current Desktop & AT-SPI2 State, follow its `strategy`, `shortcuts`, `prefer_mpris` (`media_control` first for media), or `handoff_hint`.

Respond ONLY with valid JSON:
To run one tool:
{{"action": "tool", "tool": "tool_name", "args": {{...}}, "thought": "brief reasoning"}}
To finish (ONLY after all actions succeeded and are verified in the UI):
{{"action": "final", "answer": "concise summary of what was done", "thought": "brief reasoning"}}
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
        r"click|move|drag|type|press|hotkey|shortcut|scroll|launch|volume|mute|media|cursor|ui|"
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
            async for ev in self.llm.stream_chat(messages, max_tokens=512, model_override=fast_model):
                if ev["type"] == "token":
                    chunks.append(ev["content"])
                    await on_token(ev["content"])
                elif ev["type"] == "error":
                    return {"success": False, "error": ev["error"], "reply": ""}
            return {"success": True, "reply": "".join(chunks).strip(), "usage": {}}

        res = await self.llm.chat(messages, max_tokens=512, model_override=fast_model)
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
                async for ev in self.llm.stream_chat(messages, temperature=0.1, max_tokens=1536):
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

    @staticmethod
    def _compact_desktop_state_for_prompt(desktop_state: Optional[Dict]) -> str:
        if not desktop_state:
            return "Unavailable"
        compact: Dict = {}
        if desktop_state.get("window"):
            compact["window"] = desktop_state["window"]
        if desktop_state.get("is_stub") is not None:
            compact["is_stub"] = bool(desktop_state.get("is_stub"))
        if desktop_state.get("stub_reason"):
            compact["stub_reason"] = desktop_state["stub_reason"]
        if desktop_state.get("guidance"):
            compact["guidance"] = desktop_state["guidance"]
        if "vision_available" in desktop_state:
            compact["vision_available"] = bool(desktop_state["vision_available"])
        app_profile = desktop_state.get("app_profile")
        if app_profile is None and desktop_state.get("window"):
            try:
                from desktop.app_profiles import get_compact_profile_hint
                app_profile = get_compact_profile_hint(desktop_state["window"])
            except Exception:
                app_profile = None
        if app_profile:
            compact["app_profile"] = app_profile
        raw_nodes = desktop_state.get("nodes") or []
        compact_nodes = []
        for n in raw_nodes[:40]:
            if not isinstance(n, dict):
                continue
            item: Dict = {
                "node_id": n.get("node_id"),
                "role": n.get("role"),
                "name": n.get("name"),
            }
            if n.get("text"):
                item["text"] = n["text"]
            if n.get("states"):
                item["states"] = n["states"]
            b = n.get("bounds")
            if isinstance(b, dict) and b.get("w") and b.get("h"):
                item["bounds"] = [b.get("x", 0), b.get("y", 0), b["w"], b["h"]]
            compact_nodes.append(item)
        compact["nodes"] = compact_nodes
        return json.dumps(compact, ensure_ascii=False, separators=(",", ":"), default=str)[:7000]

    async def gui_step(
        self,
        user_input: str,
        observations: List[Dict],
        desktop_state: Optional[Dict] = None,
        context: Optional[Dict] = None,
        history: Optional[List[Dict[str, str]]] = None,
    ) -> Dict:
        """Produce the next single GUI automation action or final answer using desktop-only tools + AT-SPI state."""
        tools_desc = self.tools.get_relevant_tools_for_prompt(
            user_input,
            history=history,
            max_tools=24,
            include_core=False,
            domain_filter="desktop",
        )
        if not tools_desc.strip():
            tools_desc = self.tools.get_relevant_tools_for_prompt(
                user_input,
                history=history,
                max_tools=20,
                include_core=False,
            )

        system_prompt = GUI_STEP_PROMPT.format(tools=tools_desc)
        messages: List[Dict[str, str]] = [{"role": "system", "content": system_prompt}]
        if context:
            messages.append({"role": "system", "content": f"Context:\n{json.dumps(context, default=str)[:1200]}"})
        if history:
            for turn in history[-4:]:
                if turn.get("role") in ("user", "assistant") and turn.get("content"):
                    messages.append({"role": turn["role"], "content": turn["content"]})

        state_text = self._compact_desktop_state_for_prompt(desktop_state)
        compact_obs = [
            {
                "step": o.get("step"),
                "tool": o.get("tool"),
                "args": o.get("args"),
                "success": o.get("success"),
                "message": o.get("message"),
            }
            for o in observations[-8:]
        ]
        obs_text = json.dumps(compact_obs, ensure_ascii=False, default=str)[:3000] if compact_obs else "None yet."
        messages.append({
            "role": "user",
            "content": (
                f"Goal: {user_input}\n\n"
                f"Current Desktop & AT-SPI2 State:\n{state_text}\n\n"
                f"Recent Step Observations:\n{obs_text}"
            ),
        })

        fast_model = getattr(self.llm, "fast_model", None) or None
        kwargs: Dict = {"temperature": 0.1, "reasoning_effort": "none", "max_tokens": 1024}
        if fast_model:
            kwargs["model_override"] = fast_model

        last_err = "Invalid GUI step JSON"
        usage: Dict = {}
        for attempt in range(2):
            try:
                res = await self.llm.generate_json(messages, **kwargs)
            except TypeError:
                call_kw = {k: v for k, v in kwargs.items() if k not in ("reasoning_effort", "max_tokens")}
                try:
                    res = await self.llm.generate_json(messages, **call_kw)
                except TypeError:
                    res = await self.llm.generate_json(messages, temperature=0.1)

            if res.get("error"):
                return {"success": False, "error": res["error"]}
            usage.update(res.get("usage") or {})
            parsed = res.get("parsed")
            if isinstance(parsed, dict):
                act = parsed.get("action")
                if act == "tool" and isinstance(parsed.get("tool"), str) and parsed["tool"].strip():
                    return {"success": True, "decision": parsed, "usage": usage}
                if act == "final" and parsed.get("answer") is not None:
                    return {"success": True, "decision": parsed, "usage": usage}

            last_err = res.get("parse_error") or "Missing required 'tool' or 'answer' field in GUI step JSON"
            raw_content = str(res.get("content") or "")
            if attempt == 0:
                messages.append({"role": "assistant", "content": raw_content[:600]})
                messages.append({
                    "role": "user",
                    "content": (
                        f"Your previous response was not valid action JSON ({last_err}). "
                        'Respond ONLY with one valid JSON object: {"action":"tool","tool":"...","args":{...},"thought":"..."} '
                        'or {"action":"final","answer":"...","thought":"..."}.'
                    ),
                })
        return {"success": False, "error": last_err}

    async def stream_gui_steps(
        self,
        user_input: str,
        observations: List[Dict],
        desktop_state: Optional[Dict] = None,
        context: Optional[Dict] = None,
        history: Optional[List[Dict]] = None,
    ):
        """
        Stream one GUI command per line from LLMClient.stream_lines().
        Yields {"success": True, "decision": {...}} as soon as each line completes,
        or {"success": False, "error": "..."} on stream error.
        Falls back to single-shot gui_step() if stream_lines is unavailable.
        """
        if not hasattr(self.llm, "stream_lines"):
            res = await self.gui_step(
                user_input,
                observations,
                desktop_state=desktop_state,
                context=context,
                history=history,
            )
            yield res
            return

        tools_summary = self.tools.get_relevant_tools_for_prompt(
            user_input,
            history=history,
            max_tools=24,
            include_core=False,
            domain_filter="desktop",
        )
        if not tools_summary.strip():
            tools_summary = self.tools.get_relevant_tools_for_prompt(
                user_input,
                history=history,
                max_tools=24,
                include_core=False,
            )
        system_prompt = (
            "You are NetRunner in GUI Action Mode. Emit ONE valid JSON command per line (JSONL).\n"
            "Each line MUST be either:\n"
            '  {"action":"tool","tool":"<desktop_tool_name>","args":{...},"thought":"<brief>"}\n'
            '  {"action":"final","answer":"<summary>","thought":"<brief>"}\n'
            "Rules:\n"
            "- Output ONLY raw JSON lines, no markdown fences or prose.\n"
            "- Use ONLY the desktop tools listed below.\n\n"
            f"Available Desktop Tools:\n{tools_summary}"
        )

        messages: List[Dict[str, str]] = [{"role": "system", "content": system_prompt}]
        if context:
            messages.append({"role": "system", "content": f"Context:\n{json.dumps(context, default=str)[:1200]}"})
        if history:
            for turn in history[-4:]:
                if turn.get("role") in ("user", "assistant") and turn.get("content"):
                    messages.append({"role": turn["role"], "content": turn["content"]})

        state_text = self._compact_desktop_state_for_prompt(desktop_state)
        compact_obs = [
            {
                "step": o.get("step"),
                "tool": o.get("tool"),
                "args": o.get("args"),
                "success": o.get("success"),
                "message": o.get("message"),
            }
            for o in observations[-8:]
        ]
        obs_text = json.dumps(compact_obs, ensure_ascii=False, default=str)[:3000] if compact_obs else "None yet."
        messages.append({
            "role": "user",
            "content": (
                f"Goal: {user_input}\n\n"
                f"Current Desktop & AT-SPI2 State:\n{state_text}\n\n"
                f"Recent Step Observations:\n{obs_text}"
            ),
        })

        fast_model = getattr(self.llm, "fast_model", None) or None
        yielded_any = False
        async for ev in self.llm.stream_lines(
            messages,
            temperature=0.1,
            max_tokens=1024,
            model_override=fast_model,
        ):
            etype = ev.get("type")
            if etype == "error":
                yield {"success": False, "error": ev.get("error", "Streaming GUI step failed")}
                return
            if etype == "line":
                raw_line = str(ev.get("content") or "").strip()
                if not raw_line or raw_line.startswith("```"):
                    continue
                parsed = None
                if hasattr(self.llm, "_repair_and_parse_json"):
                    parsed, _ = self.llm._repair_and_parse_json(raw_line)
                else:
                    try:
                        parsed = json.loads(raw_line)
                    except json.JSONDecodeError:
                        parsed = None
                if isinstance(parsed, dict):
                    act = parsed.get("action")
                    if (act == "tool" and isinstance(parsed.get("tool"), str) and parsed["tool"].strip()) or (
                        act == "final" and parsed.get("answer") is not None
                    ):
                        yielded_any = True
                        yield {"success": True, "decision": parsed}
                        if act == "final":
                            return

        if not yielded_any:
            yield {"success": False, "error": "No valid GUI command lines streamed"}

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
