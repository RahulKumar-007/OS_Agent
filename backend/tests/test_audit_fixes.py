"""
Tests for all audit bug fixes and enhancements.
"""
import asyncio
import io
import json
import os
import shutil
import sys
import tempfile
import unittest
import zipfile

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

import database.models as models
import knowledge.kb  # noqa: F401
import scheduler.scheduler as sched_module
kb_module = sys.modules["knowledge.kb"]
from agent.executor import Executor
from agent.planner import Planner
from agent.synthesizer import Synthesizer
from cache.cache import TTLCache
from llm.client import LLMClient
from memory.memory_store import MemoryStore
from permissions.policy import PolicyEngine
from tools.base import Tool, ToolRegistry, ToolResult
from tools.file_tools import CreateDirectoryTool, MoveFileTool, RenameFileTool, CopyFileTool, DeleteFileTool
from tools.fileops_tools import CreateFileTool
from tools.scheduler_tools import CreateScheduledJobTool


def run(coro):
    return asyncio.run(coro)


class TestAuditFixes(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="aegis_audit_test_")
        cls._orig_agent_db = models.DB_PATH
        cls._orig_sched_db = sched_module.DB_PATH
        cls._orig_kb_dir = kb_module.KB_DIR
        cls._orig_kb_db = kb_module.DB_PATH

        models.DB_PATH = os.path.join(cls.tmp, "agent.db")
        sched_module.DB_PATH = os.path.join(cls.tmp, "scheduler.db")
        kb_module.KB_DIR = os.path.join(cls.tmp, "kb")
        kb_module.DB_PATH = os.path.join(cls.tmp, "kb_index.db")

        run(models.init_db())
        run(sched_module.init_scheduler_db())
        run(kb_module.init_kb_db())

    @classmethod
    def tearDownClass(cls):
        models.DB_PATH = cls._orig_agent_db
        sched_module.DB_PATH = cls._orig_sched_db
        kb_module.KB_DIR = cls._orig_kb_dir
        kb_module.DB_PATH = cls._orig_kb_db
        shutil.rmtree(cls.tmp, ignore_errors=True)

    # 1. LLM JSON repair & temperature=0
    def test_llm_json_repair_preserves_escapes_and_handles_newlines(self):
        client = LLMClient()
        raw = '```json\n{"goal": "hi\\u0020there\\b\\f", "notes": "line1\nline2", "steps": [],}\n```'
        parsed, err = client._repair_and_parse_json(raw)
        self.assertIsNone(err)
        self.assertIsNotNone(parsed)
        self.assertEqual(parsed["goal"], "hi there\b\f")
        self.assertIn("line1\nline2", parsed["notes"])

    # 2. MemoryStore TTL cache
    def test_memory_store_caches_and_invalidates(self):
        store = MemoryStore(cache_ttl=60.0)
        run(store.set("theme", "dark"))
        first = run(store.get_all())
        self.assertEqual(first["theme"], "dark")
        # Mutating returned dict should not corrupt cache
        first["theme"] = "corrupted"
        second = run(store.get_all())
        self.assertEqual(second["theme"], "dark")
        # Update invalidates cache
        run(store.set("theme", "light"))
        self.assertEqual(run(store.get("theme")), "light")
        run(store.delete("theme"))
        self.assertIsNone(run(store.get("theme")))

    # 3. PolicyEngine YAML + DB persistence & glob preservation
    def test_policy_persistence_yaml_and_db(self):
        cfg_path = os.path.join(self.tmp, "config.yaml")
        with open(cfg_path, "w") as f:
            f.write('llm:\n  model: test-model\nfilesystem:\n  allowed_paths:\n    - "~"\n  denied_paths:\n    - "~/.*"\n')

        policy = PolicyEngine(config_path=cfg_path)
        self.assertFalse(policy.validate(os.path.expanduser("~/.ssh/id_rsa"))["allowed"])

        extra_dir = os.path.join(self.tmp, "allowed_dir")
        os.makedirs(extra_dir, exist_ok=True)
        policy.allowed_paths.append(policy._normalize_rule(extra_dir))
        self.assertTrue(policy.save_config())
        run(policy.sync_to_db())

        # Reload from YAML and verify llm section preserved
        reloaded = PolicyEngine(config_path=cfg_path)
        self.assertIn(os.path.realpath(extra_dir), reloaded.allowed_paths)
        with open(cfg_path) as f:
            raw = f.read()
        self.assertIn("test-model", raw)

        # Reload from DB
        db_policy = PolicyEngine()
        self.assertTrue(run(db_policy.load_from_db()))
        self.assertIn(os.path.realpath(extra_dir), db_policy.allowed_paths)

    # 4. KnowledgeBase concurrent slug generation & path traversal safety & search
    def test_kb_concurrent_slugs_and_search(self):
        kb = kb_module.KnowledgeBase()

        async def create_two():
            return await asyncio.gather(
                kb.create_note("Same Title", "First body about quantum physics", tags=["sci"]),
                kb.create_note("Same Title", "Second body about astrophysics", tags=["sci"]),
            )

        n1, n2 = run(create_two())
        self.assertNotEqual(n1["slug"], n2["slug"])
        self.assertNotEqual(n1["file_path"], n2["file_path"])

        # Path traversal in project stays inside KB_DIR
        n3 = run(kb.create_note("Safe Note", "Content", project="../../escape"))
        self.assertTrue(os.path.realpath(n3["file_path"]).startswith(os.path.realpath(kb_module.KB_DIR)))

        # Search works and finds matching note
        found = run(kb.search_notes("quantum"))
        self.assertTrue(any(r["id"] == n1["id"] for r in found))

    # 5. Scheduler cron, manual _tick safety, and agent_task execution
    def test_scheduler_cron_and_agent_task(self):
        from datetime import datetime
        nxt = sched_module._next_run_from_cron("30 9 * * 1", after=datetime(2026, 11, 27, 0, 0))
        self.assertEqual(nxt.minute, 30)
        self.assertEqual(nxt.hour, 9)
        self.assertEqual(nxt.weekday(), 0)  # Monday

        with self.assertRaises(ValueError):
            sched_module._next_run_from_cron("invalid cron")

        # Wire mock planner + real executor
        reg = ToolRegistry()
        reg.register(CreateFileTool())
        reg.register(DeleteFileTool())
        pol = PolicyEngine()
        pol.allowed_paths = [os.path.realpath(self.tmp)]
        exe = Executor(reg, pol)

        target_file = os.path.join(self.tmp, "sched_created.txt")

        class FakePlanner:
            async def create_plan(self, message, **kwargs):
                return {
                    "success": True,
                    "plan": {
                        "goal": message,
                        "summary": "Create a file",
                        "steps": [{
                            "step_index": 0,
                            "tool": "create_file",
                            "args": {"path": target_file, "content": "from scheduler"},
                        }],
                    },
                }

        svc = sched_module.SchedulerService()
        svc.set_agent(FakePlanner(), exe)

        # Manual job must have next_run=None and not be picked up by _tick
        manual_job = run(svc.create_job({
            "name": "Manual Agent Job",
            "trigger_type": "manual",
            "trigger_data": {},
            "action_type": "agent_task",
            "action_data": {"message": "Create scheduled file"},
        }))
        self.assertIsNone(manual_job["next_run"])

        # Execute the agent_task directly via _run_job
        run(svc._run_job({
            "id": manual_job["id"],
            "name": manual_job["name"],
            "trigger_type": "manual",
            "trigger_data": json.dumps(manual_job["trigger_data"]),
            "action_type": manual_job["action_type"],
            "action_data": json.dumps(manual_job["action_data"]),
            "enabled": 1,
        }))
        self.assertTrue(os.path.exists(target_file))
        runs = run(svc.get_job_runs(manual_job["id"]))
        self.assertEqual(len(runs), 1)
        self.assertEqual(runs[0]["status"], "success")

        # Cron job creation
        cron_job = run(svc.create_job({
            "name": "Cron Job",
            "trigger_type": "cron",
            "trigger_data": {"cron": "0 8 * * *"},
            "action_type": "notify",
            "action_data": {"title": "Hi", "body": "Morning"},
        }))
        self.assertIsNotNone(cron_job["next_run"])

    # 6. ToolRegistry enable/disable
    def test_tool_registry_toggle(self):
        reg = ToolRegistry()
        reg.register(CreateFileTool())
        self.assertTrue(reg.is_enabled("create_file"))
        self.assertIsNotNone(reg.get("create_file"))

        self.assertTrue(reg.disable("create_file"))
        self.assertFalse(reg.is_enabled("create_file"))
        self.assertIsNone(reg.get("create_file"))
        self.assertNotIn("create_file", reg.get_tools_for_prompt())

        self.assertTrue(reg.enable("create_file"))
        self.assertIsNotNone(reg.get("create_file"))

    # 7. Executor undo/rollback
    def test_executor_undo_rollback(self):
        reg = ToolRegistry()
        for t in (CreateFileTool(), MoveFileTool(), RenameFileTool(), CopyFileTool(), DeleteFileTool(), CreateDirectoryTool()):
            reg.register(t)
        pol = PolicyEngine()
        pol.allowed_paths = [os.path.realpath(self.tmp)]
        exe = Executor(reg, pol)

        f1 = os.path.join(self.tmp, "undo_orig.txt")
        with open(f1, "w") as f:
            f.write("hello undo")

        task_id = "undo-task-1"

        async def insert_task():
            db = await models.get_db()
            try:
                await db.execute(
                    "INSERT INTO tasks (id, user_input, goal, status, plan_json) VALUES (?, 'rename', 'rename', 'executing', '{}')",
                    (task_id,),
                )
                await db.commit()
            finally:
                await db.close()

        run(insert_task())

        plan = {
            "goal": "rename file",
            "steps": [{
                "step_index": 0,
                "tool": "rename_file",
                "args": {"path": f1, "new_name": "undo_renamed.txt"},
            }],
        }
        report = run(exe.execute_plan(task_id, plan))
        self.assertEqual(report["reversible_steps"], 1)
        renamed = os.path.join(self.tmp, "undo_renamed.txt")
        self.assertTrue(os.path.exists(renamed))
        self.assertFalse(os.path.exists(f1))

        undo_res = run(exe.undo_task(task_id))
        self.assertTrue(undo_res["success"])
        self.assertEqual(undo_res["reverted"], 1)
        self.assertTrue(os.path.exists(f1))
        self.assertFalse(os.path.exists(renamed))

    # 8. FastAPI routes integration (pagination total, preview, chunked upload, toggle, export, multi-turn chat)
    def test_api_routes_integration(self):
        from fastapi import FastAPI
        from fastapi.testclient import TestClient
        from api.routes import init_dependencies, router
        from tools.base import registry
        from tools.file_tools import ReadFileContentTool

        # Ensure essential tools are in global registry for route tests
        if not registry.get("read_file_content"):
            registry.register(ReadFileContentTool())
        if not registry.get("create_file"):
            registry.register(CreateFileTool())

        class DummyTransTool(Tool):
            name = "transcribe_audio"
            description = "dummy"
            parameters_schema = {}

            async def execute(self, args):
                with open(args["path"], "rb") as f:
                    data = f.read()
                return ToolResult(success=True, data={"transcript": f"bytes={len(data)}", "duration_s": 1.0, "language": "en", "model": args.get("model"), "segments": 1})

        orig_trans = registry.get("transcribe_audio", include_disabled=True)
        registry.register(DummyTransTool())

        class FakeLLM(LLMClient):
            async def generate_json(self, messages, temperature=None):
                return {
                    "content": '{"goal":"g","summary":"s","steps":[]}',
                    "parsed": {"goal": "g", "summary": "s", "steps": []},
                    "usage": {},
                }

        pol = PolicyEngine()
        pol.allowed_paths = [os.path.realpath(self.tmp)]
        mem = MemoryStore()
        init_dependencies(FakeLLM(), pol, mem)

        app = FastAPI()
        app.include_router(router)

        try:
            with TestClient(app) as client:
                # Pagination total > limit
                for idx in range(3):
                    r = client.post("/api/chat", json={"message": f"hello {idx}", "conversation_id": "conv-1"})
                    self.assertEqual(r.status_code, 200)
                tasks_resp = client.get("/api/tasks?limit=1&offset=0").json()
                self.assertEqual(len(tasks_resp["tasks"]), 1)
                self.assertGreaterEqual(tasks_resp["total"], 3)

                # Conversation history recorded
                conv = client.get("/api/conversations/conv-1").json()
                self.assertGreaterEqual(len(conv["turns"]), 4)

                # Image preview
                img_path = os.path.join(self.tmp, "sample.png")
                with open(img_path, "wb") as f:
                    f.write(b"\x89PNG\r\n\x1a\nfakeimg")
                prev = client.get(f"/api/preview?path={img_path}").json()
                self.assertTrue(prev["success"])
                self.assertEqual(prev["data"]["kind"], "image")

                # Tool toggle
                t_resp = client.post("/api/tools/create_file/toggle", json={"enabled": False})
                self.assertEqual(t_resp.status_code, 200)
                self.assertFalse(t_resp.json()["enabled"])
                client.post("/api/tools/create_file/toggle", json={"enabled": True})

                # Chunked upload transcription
                payload = b"A" * (2 * 1024 * 1024 + 123)
                up_resp = client.post(
                    "/api/voice/transcribe-upload",
                    files={"file": ("clip.wav", io.BytesIO(payload), "audio/wav")},
                )
                self.assertEqual(up_resp.status_code, 200)
                self.assertEqual(up_resp.json()["transcript"], f"bytes={len(payload)}")

                # Export zip
                exp = client.get("/api/export?format=zip")
                self.assertEqual(exp.status_code, 200)
                with zipfile.ZipFile(io.BytesIO(exp.content)) as zf:
                    self.assertIn("aegis_backup.json", zf.namelist())

                # Desktop app static UI serving from FastAPI
                orig_skip_idx = os.environ.get("AEGIS_SKIP_STARTUP_INDEX")
                os.environ["AEGIS_SKIP_STARTUP_INDEX"] = "1"
                try:
                    import main as app_main
                    with TestClient(app_main.app) as full_client:
                        for asset_path in (
                            "/",
                            "/styles.css",
                            "/app.js",
                            "/alpine-components.js",
                            "/vendor/alpine.min.js",
                            "/vendor/xterm.js",
                            "/vendor/xterm.css",
                            "/vendor/xterm-addon-fit.js",
                            "/assets/aegis.svg",
                        ):
                            ares = full_client.get(asset_path)
                            self.assertEqual(ares.status_code, 200, f"Failed asset {asset_path}")
                finally:
                    if orig_skip_idx is None:
                        os.environ.pop("AEGIS_SKIP_STARTUP_INDEX", None)
                    else:
                        os.environ["AEGIS_SKIP_STARTUP_INDEX"] = orig_skip_idx
        finally:
            if orig_trans:
                registry.register(orig_trans)


if __name__ == "__main__":
    unittest.main()
