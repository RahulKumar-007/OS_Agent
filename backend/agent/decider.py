"""
Bounded Decision Model (--decider) for fast yes/no checks.

Provides a bounded-latency decision lane using `fast_model` (with strict
max_tokens and timeout) or deterministic offline heuristics for:
  - is_done(goal, observations, desktop_state)
  - is_risky(tool_name, args, active_window, target_node)
  - is_speech_for_me(transcript, wake_words, context)
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
import re
from typing import Any, Dict, List, Optional


_RISKY_TOOL_NAMES = {
    "execute_command",
    "run_command",
    "delete_file",
    "remove_file",
    "rm",
    "format_disk",
    "kill_process",
}

_RISKY_TEXT_RE = re.compile(
    r"\b(delete|remove|erase|format|wipe|sudo|rm\s+-rf|shutdown|reboot|transfer|send\s+money|pay|purchase|submit|confirm\s+order)\b",
    re.IGNORECASE,
)

_DONE_OBS_RE = re.compile(
    r"\b(completed|finished|done|saved|submitted|closed|success)\b",
    re.IGNORECASE,
)

_DEFAULT_WAKE_WORDS = ("aegis", "jarvis", "hey aegis", "ok aegis", "computer")


@dataclass
class DeciderResult:
    answer: bool
    source: str  # "fast_model" | "heuristic"
    reason: str = ""
    raw: Optional[str] = None


class BoundedDecider:
    """Fast, bounded yes/no decider with fast_model + offline heuristic fallback."""

    def __init__(
        self,
        llm_client: Any = None,
        mode: str = "auto",
        timeout_s: float = 2.5,
    ) -> None:
        self.llm = llm_client
        self.mode = (mode or "auto").strip().lower()
        self.timeout_s = max(0.2, float(timeout_s))

    def _use_llm(self) -> bool:
        if self.mode in ("heuristic", "offline", "off", "false", "0"):
            return False
        return self.llm is not None

    async def _ask_fast_model(self, prompt: str) -> Optional[DeciderResult]:
        if not self._use_llm():
            return None

        fast_model = getattr(self.llm, "fast_model", None) or None
        messages = [
            {
                "role": "system",
                "content": (
                    "You are a bounded binary decider. "
                    'Respond ONLY with JSON: {"answer": true} or {"answer": false, "reason": "short"}.'
                ),
            },
            {"role": "user", "content": prompt[:1200]},
        ]
        kwargs: Dict[str, Any] = {
            "temperature": 0.0,
            "max_tokens": 32,
            "reasoning_effort": "none",
        }
        if fast_model:
            kwargs["model_override"] = fast_model

        async def _call():
            try:
                return await self.llm.generate_json(messages, **kwargs)
            except TypeError:
                return await self.llm.generate_json(messages, temperature=0.0)

        try:
            res = await asyncio.wait_for(_call(), timeout=self.timeout_s)
        except Exception:
            return None

        if not isinstance(res, dict) or res.get("error"):
            return None

        parsed = res.get("parsed")
        if isinstance(parsed, dict) and isinstance(parsed.get("answer"), bool):
            return DeciderResult(
                answer=parsed["answer"],
                source="fast_model",
                reason=str(parsed.get("reason") or ""),
                raw=str(res.get("content") or ""),
            )

        content = str(res.get("content") or "").strip().lower()
        if content in ("true", "yes", "y", "1"):
            return DeciderResult(answer=True, source="fast_model", raw=content)
        if content in ("false", "no", "n", "0"):
            return DeciderResult(answer=False, source="fast_model", raw=content)
        return None

    async def is_done(
        self,
        goal: str,
        observations: Optional[List[Dict[str, Any]]] = None,
        desktop_state: Optional[Dict[str, Any]] = None,
    ) -> DeciderResult:
        obs = observations or []
        if not obs:
            return DeciderResult(answer=False, source="heuristic", reason="no observations yet")

        last = obs[-1]
        if last.get("action") == "final" or last.get("tool") == "final":
            return DeciderResult(answer=True, source="heuristic", reason="final action recorded")

        if self._use_llm():
            compact_obs = [
                {"tool": o.get("tool"), "success": o.get("success"), "msg": str(o.get("message") or "")[:120]}
                for o in obs[-4:]
            ]
            win_title = ((desktop_state or {}).get("window") or {}).get("title", "")
            prompt = f"Goal: {goal}\nWindow: {win_title}\nRecent observations: {compact_obs}\nIs the goal already complete?"
            res = await self._ask_fast_model(prompt)
            if res is not None:
                return res

        # Offline heuristic fallback
        last_msg = str(last.get("message") or "")
        if last.get("success") and _DONE_OBS_RE.search(last_msg):
            return DeciderResult(answer=True, source="heuristic", reason="completion keyword in last observation")
        return DeciderResult(answer=False, source="heuristic", reason="goal not yet confirmed complete")

    async def is_risky(
        self,
        tool_name: str,
        args: Optional[Dict[str, Any]] = None,
        active_window: Optional[Dict[str, Any]] = None,
        target_node: Optional[Dict[str, Any]] = None,
    ) -> DeciderResult:
        tname = (tool_name or "").strip().lower()
        args = args or {}

        # Deterministic fast-path for known risky tools/keywords
        if tname in _RISKY_TOOL_NAMES:
            return DeciderResult(answer=True, source="heuristic", reason=f"risky tool: {tname}")

        haystack = " ".join([
            tname,
            str(args.get("text") or ""),
            str(args.get("name") or ""),
            str(args.get("target") or ""),
            str(args.get("command") or ""),
            str((active_window or {}).get("title") or ""),
            str((target_node or {}).get("name") or ""),
        ])
        if _RISKY_TEXT_RE.search(haystack):
            return DeciderResult(answer=True, source="heuristic", reason="risky keyword matched")

        if self._use_llm():
            prompt = (
                f"Tool: {tname}\nArgs: {args}\n"
                f"Window: {(active_window or {}).get('title', '')}\n"
                f"Target: {(target_node or {}).get('name', '')}\n"
                "Could this action cause irreversible data loss, security change, or financial/external side effects?"
            )
            res = await self._ask_fast_model(prompt)
            if res is not None:
                return res

        return DeciderResult(answer=False, source="heuristic", reason="no risk indicators")

    async def is_speech_for_me(
        self,
        transcript: str,
        wake_words: Optional[List[str]] = None,
        context: Optional[Dict[str, Any]] = None,
    ) -> DeciderResult:
        text = (transcript or "").strip()
        if not text:
            return DeciderResult(answer=False, source="heuristic", reason="empty transcript")

        words = [w.lower() for w in (wake_words or _DEFAULT_WAKE_WORDS) if w]
        lowered = text.lower()
        for w in words:
            if re.search(rf"\b{re.escape(w)}\b", lowered):
                return DeciderResult(answer=True, source="heuristic", reason=f"wake word '{w}' matched")

        if (context or {}).get("active_listen"):
            return DeciderResult(answer=True, source="heuristic", reason="active_listen enabled")

        if self._use_llm():
            prompt = (
                f"Transcript: {text}\n"
                f"Wake words: {words}\n"
                "Is the speaker addressing the AI assistant?"
            )
            res = await self._ask_fast_model(prompt)
            if res is not None:
                return res

        return DeciderResult(answer=False, source="heuristic", reason="no wake word or active listen")
