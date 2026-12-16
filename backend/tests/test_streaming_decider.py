import asyncio
import os
import sys
import types
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

for _mod in ("httpx", "yaml", "pydantic"):
    if _mod not in sys.modules:
        try:
            __import__(_mod)
        except ImportError:
            _stub = types.ModuleType(_mod)
            _stub.AsyncClient = object
            _stub.ConnectError = Exception
            _stub.HTTPStatusError = Exception
            _stub.safe_load = lambda *a, **kw: {}
            _stub.safe_dump = lambda *a, **kw: ""
            _stub.BaseModel = object
            sys.modules[_mod] = _stub

from agent.decider import BoundedDecider
from agent.planner import Planner
from llm.client import LLMClient
from tools.base import ToolRegistry, Tool, ToolResult


class _DummyGuiTool(Tool):
    name = "click_ui_element"
    description = "Click a UI element"
    parameters = {"type": "object", "properties": {"name": {"type": "string"}}}
    risk_tier = "read_only"

    async def execute(self, **kwargs):
        return ToolResult(success=True, message="clicked")


class _FakeLLM:
    def __init__(self, tokens=None, json_resp=None, fast_model="fast-4b"):
        self.fast_model = fast_model
        self._tokens = tokens or []
        self._json_resp = json_resp or {"parsed": {"answer": True, "reason": "ok"}, "content": "{}"}

    async def stream_chat(self, messages, **kwargs):
        for tok in self._tokens:
            yield {"type": "token", "content": tok}
        yield {"type": "done", "content": "".join(self._tokens)}

    async def stream_lines(self, messages, **kwargs):
        # Delegate to LLMClient.stream_lines logic
        async for ev in LLMClient.stream_lines(self, messages, **kwargs):
            yield ev

    async def generate_json(self, messages, **kwargs):
        return self._json_resp

    def _repair_and_parse_json(self, content: str):
        return LLMClient._repair_and_parse_json(self, content)


class TestStreamingAndDecider(unittest.TestCase):
    def test_stream_lines_yields_immediately_per_newline(self):
        tokens = [
            '{"action":"tool","tool":"click_ui_element",',
            '"args":{"name":"7"}}\n',
            '{"action":"final","answer":"Pressed 7"}\n',
        ]
        llm = _FakeLLM(tokens=tokens)

        async def _collect():
            lines = []
            async for ev in llm.stream_lines([{"role": "user", "content": "hi"}]):
                if ev["type"] == "line":
                    lines.append(ev["content"])
            return lines

        lines = asyncio.run(_collect())
        self.assertEqual(len(lines), 2)
        self.assertIn('"click_ui_element"', lines[0])
        self.assertIn('"final"', lines[1])

    def test_planner_stream_gui_steps_parses_each_line(self):
        tokens = [
            '{"action":"tool","tool":"click_ui_element","args":{"name":"7"}}\n',
            '{"action":"final","answer":"Done"}\n',
        ]
        llm = _FakeLLM(tokens=tokens)
        reg = ToolRegistry()
        reg.register(_DummyGuiTool())
        planner = Planner(llm, reg)

        async def _collect():
            out = []
            async for step in planner.stream_gui_steps("Press 7", observations=[]):
                out.append(step)
            return out

        steps = asyncio.run(_collect())
        self.assertEqual(len(steps), 2)
        self.assertTrue(steps[0]["success"])
        self.assertEqual(steps[0]["decision"]["tool"], "click_ui_element")
        self.assertEqual(steps[1]["decision"]["action"], "final")

    def test_bounded_decider_heuristic_checks(self):
        decider = BoundedDecider(llm_client=None, mode="heuristic")

        async def _run():
            done_no = await decider.is_done("Open calc", observations=[])
            done_yes = await decider.is_done(
                "Open calc",
                observations=[{"tool": "click_ui_element", "success": True, "message": "completed"}],
            )
            risk_yes = await decider.is_risky("execute_command", {"command": "rm -rf /tmp/x"})
            risk_no = await decider.is_risky("click_ui_element", {"name": "7"})
            speech_yes = await decider.is_speech_for_me("Hey Aegis, open calculator")
            speech_no = await decider.is_speech_for_me("What is the weather outside?")
            return done_no, done_yes, risk_yes, risk_no, speech_yes, speech_no

        done_no, done_yes, risk_yes, risk_no, speech_yes, speech_no = asyncio.run(_run())
        self.assertFalse(done_no.answer)
        self.assertTrue(done_yes.answer)
        self.assertTrue(risk_yes.answer)
        self.assertFalse(risk_no.answer)
        self.assertTrue(speech_yes.answer)
        self.assertFalse(speech_no.answer)

    def test_bounded_decider_fast_model_lane(self):
        llm = _FakeLLM(json_resp={"parsed": {"answer": True, "reason": "looks done"}, "content": "{}"})
        decider = BoundedDecider(llm_client=llm, mode="fast_model", timeout_s=1.0)

        async def _run():
            return await decider.is_done(
                "Finish task",
                observations=[{"tool": "click_ui_element", "success": True, "message": "clicked"}],
            )

        res = asyncio.run(_run())
        self.assertTrue(res.answer)
        self.assertEqual(res.source, "fast_model")


if __name__ == "__main__":
    unittest.main()
