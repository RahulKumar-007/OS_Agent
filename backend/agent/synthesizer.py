"""
Agent Synthesizer.
Post-processes raw tool output through the LLM to filter, summarize,
and format results based on the original user intent.

This is critical because:
1. Tools return raw data — they can't handle every nuanced filter
2. The LLM can interpret "exclude folders", "only PDFs from last week", etc.
3. Generates natural language summaries alongside structured data
"""
import json
from typing import Dict
from llm.client import LLMClient


SYNTHESIZER_PROMPT = """You are a results post-processor for NetRunner, a local OS intelligence assistant.

You receive the user's ORIGINAL request and RAW tool output.
Your job: FILTER and SUMMARIZE the results to match what the user actually asked for.

Examples of filtering you must do:
- "list files exclude folders" → remove all entries where is_dir=true
- "find PDFs larger than 10MB" → keep only .pdf files with size > 10485760
- "show images modified this week" → keep only image extensions from recent dates
- "find duplicate videos" → keep only video-related duplicate groups

Respond ONLY with valid JSON in this format:
{
    "summary": "Natural language summary written to the user. Include counts and key details.",
    "filtered_data": [<same structure as input but filtered>],
    "filters_applied": ["description of each filter applied"],
    "total_results": <count of items in filtered_data>,
    "notes": "Optional helpful observations or suggestions. Empty string if none."
}

CRITICAL RULES:
- filtered_data MUST keep the EXACT same object structure as the input (same keys).
- If no filtering is needed, return the data unchanged.
- Do NOT invent data. Only return items that exist in the raw results.
- Keep the summary concise (1-3 sentences).
"""


class Synthesizer:
    """Post-processes execution results through the LLM."""

    def __init__(self, llm_client: LLMClient):
        self.llm = llm_client

    async def process(
        self,
        user_input: str,
        plan: Dict,
        execution_report: Dict,
    ) -> Dict:
        """
        Process raw execution results through the LLM.
        """
        # Skip expensive LLM post-processing for deterministic desktop action tools
        steps = execution_report.get("steps", [])
        _DIRECT_ACTION_TOOLS = {
            "launch_app", "volume_control", "media_control",
            "focus_window", "window_action", "desktop_notify",
            "clipboard_write", "take_screenshot",
        }
        if steps and all(s.get("tool") in _DIRECT_ACTION_TOOLS for s in steps):
            msgs = [s.get("message") or s.get("error") or "" for s in steps]
            summary = " ".join(m for m in msgs if m).strip()
            if not summary:
                return self._action_response(execution_report)
            return {
                "success": True,
                "synthesis": {
                    "summary": summary,
                    "filtered_data": None,
                    "filters_applied": [],
                    "total_results": 0,
                    "notes": "",
                },
                "usage": {},
            }

        # Check if any steps actually returned data
        has_data = any(
            step.get("data") is not None
            for step in steps
        )

        if not has_data:
            return self._action_response(execution_report)

        KEEP_FILE_FIELDS = {"name", "path", "size", "size_formatted", "extension", "modified", "is_dir"}

        def slim_entry(entry):
            """Slim file-info dicts to essential fields while preserving non-file tool schemas."""
            if isinstance(entry, dict):
                is_file_obj = "path" in entry and any(k in entry for k in ("size", "is_dir", "modified"))
                if is_file_obj:
                    return {k: v for k, v in entry.items() if k in KEEP_FILE_FIELDS}
                # Non-file tool record (processes, docker containers, windows, notes, jobs, etc.)
                trimmed = {}
                for k, v in list(entry.items())[:12]:
                    if isinstance(v, str) and len(v) > 300:
                        trimmed[k] = v[:300] + "…"
                    else:
                        trimmed[k] = v
                return trimmed
            return entry

        def extract_list(data):
            """Unwrap {results: [...]} style dicts returned by advanced_search etc."""
            if isinstance(data, dict) and "results" in data:
                return data["results"]
            return data

        steps_data = []
        for step in execution_report.get("steps", []):
            step_info = {
                "tool": step.get("tool"),
                "status": step.get("status"),
                "message": step.get("message", ""),
            }

            data = step.get("data")
            if data is not None:
                flat = extract_list(data)
                if isinstance(flat, list):
                    # Slim each entry and cap at 100 items to stay within token budget
                    slim = [slim_entry(e) for e in flat[:100]]
                    step_info["data"] = slim
                    if len(flat) > 100:
                        step_info["data_truncated"] = True
                        step_info["total_items"] = len(flat)
                else:
                    step_info["data"] = data

            steps_data.append(step_info)

        context = {
            "user_request": user_input,
            "plan_goal": plan.get("goal", ""),
            "results": steps_data,
        }

        messages = [
            {"role": "system", "content": SYNTHESIZER_PROMPT},
            {"role": "user", "content": json.dumps(context, default=str)},
        ]

        result = await self.llm.generate_json(messages, temperature=0.1, max_tokens=512)

        if result.get("error"):
            return self._fallback_response(execution_report)

        parsed = result.get("parsed")
        if not parsed:
            return self._fallback_response(execution_report)

        # Ensure required fields exist
        parsed.setdefault("summary", "Task completed.")
        parsed.setdefault("filtered_data", None)
        parsed.setdefault("filters_applied", [])
        parsed.setdefault("total_results", 0)
        parsed.setdefault("notes", "")

        # If the LLM returned filtered_data as null/empty but we had data,
        # fall back to raw data (the LLM might have struggled)
        if parsed["filtered_data"] is None:
            for step in execution_report.get("steps", []):
                raw = step.get("data")
                if raw:
                    # Unwrap {results: [...]} wrappers
                    flat = raw.get("results", raw) if isinstance(raw, dict) else raw
                    parsed["filtered_data"] = flat
                    parsed["total_results"] = len(flat) if isinstance(flat, list) else 1
                    break

        return {
            "success": True,
            "synthesis": parsed,
            "usage": result.get("usage", {}),
        }

    def _action_response(self, report: Dict) -> Dict:
        """Response for action-only operations (move, delete, copy) that don't return data."""
        completed = report.get("completed_steps", 0)
        failed = report.get("failed_steps", 0)
        files = report.get("files_affected", [])

        if failed == 0:
            summary = f"Done! Successfully completed {completed} operation{'s' if completed != 1 else ''}."
            if files:
                summary += f" {len(files)} file{'s' if len(files) != 1 else ''} affected."
        else:
            summary = f"Completed with issues: {completed} succeeded, {failed} failed."

        return {
            "success": True,
            "synthesis": {
                "summary": summary,
                "filtered_data": None,
                "filters_applied": [],
                "total_results": 0,
                "notes": "",
            },
            "usage": {},
        }

    def _fallback_response(self, report: Dict) -> Dict:
        """Generate a basic response when LLM synthesis fails."""
        all_data = []
        for step in report.get("steps", []):
            raw = step.get("data")
            if raw:
                # Unwrap {results: [...]} wrappers from tools like advanced_search
                flat = raw.get("results", raw) if isinstance(raw, dict) else raw
                all_data.append(flat)

        first = all_data[0] if all_data else None
        total = len(first) if isinstance(first, list) else (1 if first else 0)

        return {
            "success": False,
            "synthesis": {
                "summary": f"Task completed. {report.get('completed_steps', 0)} steps executed successfully.",
                "filtered_data": first if len(all_data) == 1 else (all_data or None),
                "filters_applied": [],
                "total_results": total,
                "notes": "Showing raw results (LLM post-processing was unavailable).",
            },
            "usage": {},
        }

