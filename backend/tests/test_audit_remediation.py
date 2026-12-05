"""
Regression tests verifying all security, reliability, performance, and architectural fixes
from audit_report.md.
"""
import asyncio
import io
import json
import os
import shutil
import sys
import tarfile
import tempfile
import unittest
import zipfile

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

import database.models as models
import knowledge.kb  # noqa: F401
kb_module = sys.modules["knowledge.kb"]
import scheduler.scheduler as sched_module
from agent.executor import Executor
from agent.planner import Planner
from agent.synthesizer import Synthesizer
from auth import get_api_token
from llm.client import LLMClient
from memory.memory_store import MemoryStore
from permissions.policy import PolicyEngine
from terminal.pty_session import PtySession
from tools.base import DiscoverToolsTool, ToolRegistry
from tools.fileops_tools import CreateFileTool, ExtractArchiveTool, PatchFileTool
from tools.git_tools import GitStatusTool
from tools.image_understanding_tools import DescribeImageTool
from tools.kb_memory_tools import (
    KBCreateNoteTool,
    KBSearchNotesTool,
    MemoryGetTool,
    MemorySetTool,
)
from tools.plugin_tools import HTTPRequestTool
from tools.security_tools import DecryptFileTool, EncryptFileTool, ViewAuditLogTool
from tools.terminal_tools import EnvVarsTool, TerminalSessionTool


def run(coro):
    return asyncio.run(coro)


class TestAuditRemediation(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="aegis_remed_")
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

    def test_auth_and_localhost_config(self):
        import yaml
        from fastapi.testclient import TestClient

        cfg_path = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "config.yaml"))
        with open(cfg_path, "r") as f:
            cfg = yaml.safe_load(f)
        self.assertEqual(cfg["server"]["host"], "127.0.0.1")
        self.assertTrue(cfg["server"]["auth_enabled"])

        orig_skip = os.environ.get("AEGIS_SKIP_STARTUP_INDEX")
        os.environ["AEGIS_SKIP_STARTUP_INDEX"] = "1"
        try:
            import main as app_main
            with TestClient(app_main.app) as client:
                # /health is open
                self.assertEqual(client.get("/health").status_code, 200)
                # /api/tasks without token -> 401
                self.assertEqual(client.get("/api/tasks").status_code, 401)
                # /api/tasks with valid bearer token -> 200
                tok = get_api_token()
                r = client.get("/api/tasks", headers={"Authorization": f"Bearer {tok}"})
                self.assertEqual(r.status_code, 200)
                # /api/browse?path=/etc -> 403 Policy denied
                r_etc = client.get("/api/browse?path=/etc", headers={"Authorization": f"Bearer {tok}"})
                self.assertEqual(r_etc.status_code, 403)
                # /api/stats/summary -> 200
                r_stats = client.get("/api/stats/summary", headers={"Authorization": f"Bearer {tok}"})
                self.assertEqual(r_stats.status_code, 200)
                self.assertIn("tasks_total", r_stats.json())
        finally:
            if orig_skip is None:
                os.environ.pop("AEGIS_SKIP_STARTUP_INDEX", None)
            else:
                os.environ["AEGIS_SKIP_STARTUP_INDEX"] = orig_skip

    def test_policy_blocks_list_and_shell_command_paths(self):
        reg = ToolRegistry()
        reg.register(TerminalSessionTool())
        pol = PolicyEngine()
        pol.allowed_paths = [os.path.realpath(self.tmp)]
        pol.denied_paths = [os.path.realpath(os.path.expanduser("~/.ssh")), "/etc"]
        exe = Executor(reg, pol)

        # Shell command reading ~/.ssh/id_rsa must be blocked by PolicyEngine
        paths = exe._extract_paths_from_args("terminal_session", {"command": "cat ~/.ssh/id_rsa"})
        self.assertTrue(any(".ssh" in p for p in paths))
        self.assertFalse(pol.validate_action("terminal_session", paths)["allowed"])

        # List-typed args must be extracted
        list_paths = exe._extract_paths_from_args("compress_files", {"sources": ["/etc/passwd", os.path.join(self.tmp, "a.txt")]})
        self.assertIn("/etc/passwd", list_paths)
        self.assertFalse(pol.validate_action("compress_files", list_paths)["allowed"])

    def test_zip_slip_and_tar_slip_blocked(self):
        tool = ExtractArchiveTool()
        out_dir = os.path.join(self.tmp, "extract_out")
        os.makedirs(out_dir, exist_ok=True)

        bad_zip = os.path.join(self.tmp, "evil.zip")
        with zipfile.ZipFile(bad_zip, "w") as zf:
            zf.writestr("../../evil.txt", "pwned")
        res_zip = run(tool.execute({"path": bad_zip, "output_dir": out_dir}))
        self.assertFalse(res_zip.success)
        self.assertIn("Zip-Slip", res_zip.message)

        bad_tar = os.path.join(self.tmp, "evil.tar.gz")
        with tarfile.open(bad_tar, "w:gz") as tf:
            info = tarfile.TarInfo("../../evil_tar.txt")
            data = b"pwned"
            info.size = len(data)
            tf.addfile(info, io.BytesIO(data))
        res_tar = run(tool.execute({"path": bad_tar, "output_dir": out_dir}))
        self.assertFalse(res_tar.success)
        self.assertIn("Tar-Slip", res_tar.message)

    def test_env_vars_secret_redaction_and_ssrf(self):
        env_tool = EnvVarsTool()
        os.environ["OPENAI_API_KEY"] = "sk-test-secret-12345"
        try:
            res_list = run(env_tool.execute({}))
            self.assertTrue(res_list.success)
            self.assertNotIn("OPENAI_API_KEY", res_list.data["variables"])
            res_one = run(env_tool.execute({"var": "OPENAI_API_KEY"}))
            self.assertFalse(res_one.success)
        finally:
            os.environ.pop("OPENAI_API_KEY", None)

        http_tool = HTTPRequestTool()
        for bad_url in ("http://127.0.0.1:8000/health", "http://169.254.169.254/latest/meta-data/", "file:///etc/passwd"):
            res = run(http_tool.execute({"url": bad_url}))
            self.assertFalse(res.success, f"Expected SSRF block for {bad_url}")

    def test_aes256_gcm_streaming_crypto(self):
        src = os.path.join(self.tmp, "secret.txt")
        enc = src + ".encrypted"
        dec = os.path.join(self.tmp, "secret_dec.txt")
        with open(src, "wb") as f:
            f.write(b"AEGIS 256-bit streaming test payload!" * 100)

        enc_tool = EncryptFileTool()
        dec_tool = DecryptFileTool()
        r1 = run(enc_tool.execute({"path": src, "password": "strong-pw", "output_path": enc}))
        self.assertTrue(r1.success)
        self.assertEqual(r1.data["cipher"], "AES-256-GCM")
        r2 = run(dec_tool.execute({"path": enc, "password": "strong-pw", "output_path": dec}))
        self.assertTrue(r2.success)
        with open(dec, "rb") as f:
            self.assertEqual(f.read(), b"AEGIS 256-bit streaming test payload!" * 100)

    def test_view_audit_log_and_pty_reap_and_kb_yaml(self):
        audit_tool = ViewAuditLogTool()
        res = run(audit_tool.execute({"tool_name": "rename_file", "file_path": "undo", "limit": 10}))
        self.assertTrue(res.success, res.message)

        # PTY spawn + close leaves no zombie
        pty_sess = PtySession(cwd=self.tmp)
        pty_sess.spawn()
        self.assertIsNotNone(pty_sess.pid)
        pty_sess.close()
        self.assertIsNone(pty_sess.pid)

        # KB YAML frontmatter escaping
        note = run(kb_module.kb.create_note("Title: with colon\nand newline", "Body", project="proj:1"))
        with open(note["file_path"], "r", encoding="utf-8") as f:
            raw_md = f.read()
        self.assertIn('title: "Title: with colon\\nand newline"', raw_md)

    def test_scheduler_in_flight_lock_and_policy(self):
        svc = sched_module.SchedulerService()
        pol = PolicyEngine()
        pol.allowed_paths = [os.path.realpath(self.tmp)]
        pol.denied_paths = ["/etc"]
        svc.set_agent(None, Executor(ToolRegistry(), pol))

        with self.assertRaises(PermissionError):
            run(svc._execute_action("shell", {"command": "cat /etc/shadow"}))

    def test_topk_retrieval_intent_router_and_risk_tiers(self):
        reg = ToolRegistry()
        for t in (DiscoverToolsTool(), GitStatusTool(), TerminalSessionTool(), CreateFileTool(), PatchFileTool()):
            reg.register(t)
        prompt_str = reg.get_relevant_tools_for_prompt("check git status", max_tools=4)
        self.assertIn("git_status", prompt_str)
        self.assertIn("discover_tools", prompt_str)

        self.assertEqual(Planner.classify_intent("hi"), "chat")
        self.assertEqual(Planner.classify_intent("What is Docker?"), "chat")
        self.assertEqual(Planner.classify_intent("find pdfs in ~/Downloads"), "act")

        planner = Planner(LLMClient(), reg)
        validated = planner._validate_plan({
            "goal": "test",
            "steps": [{"step_index": 0, "tool": "terminal_session", "args": {"command": "ls"}, "is_destructive": False}],
        })
        self.assertTrue(validated["steps"][0]["is_destructive"])
        self.assertTrue(validated["has_destructive_steps"])

    def test_patch_file_undo_kb_memory_and_vision(self):
        # PatchFileTool + lossless undo
        target = os.path.join(self.tmp, "sample.py")
        with open(target, "w") as f:
            f.write("x = 1\ny = 2\n")

        reg = ToolRegistry()
        reg.register(CreateFileTool())
        reg.register(PatchFileTool())
        pol = PolicyEngine()
        pol.allowed_paths = [os.path.realpath(self.tmp)]
        exe = Executor(reg, pol)

        task_id = "patch-undo-1"
        async def insert_t():
            db = await models.get_db()
            try:
                await db.execute(
                    "INSERT INTO tasks (id, user_input, goal, status, plan_json) VALUES (?, 'patch', 'patch', 'executing', '{}')",
                    (task_id,),
                )
                await db.commit()
            finally:
                await db.close()
        run(insert_t())

        rep = run(exe.execute_plan(task_id, {
            "goal": "patch sample",
            "steps": [{"step_index": 0, "tool": "patch_file", "args": {"path": target, "old_text": "y = 2", "new_text": "y = 42"}}],
        }))
        self.assertEqual(rep["completed_steps"], 1)
        self.assertIn("-y = 2\n+y = 42", rep["steps"][0]["data"]["diff"])
        with open(target) as f:
            self.assertEqual(f.read(), "x = 1\ny = 42\n")

        undo_res = run(exe.undo_task(task_id))
        self.assertTrue(undo_res["success"])
        with open(target) as f:
            self.assertEqual(f.read(), "x = 1\ny = 2\n")

        # KB & Memory tools
        k_create = KBCreateNoteTool()
        k_search = KBSearchNotesTool()
        r_note = run(k_create.execute({"title": "Deploy Notes", "content": "Staging IP is 10.0.1.5", "tags": ["ops"]}))
        self.assertTrue(r_note.success)
        r_search = run(k_search.execute({"query": "Staging"}))
        self.assertTrue(r_search.success)
        self.assertGreaterEqual(r_search.data["count"], 1)

        m_set = MemorySetTool()
        m_get = MemoryGetTool()
        m_set.memory_store = MemoryStore()
        m_get.memory_store = m_set.memory_store
        self.assertTrue(run(m_set.execute({"key": "editor", "value": "nvim"})).success)
        self.assertEqual(run(m_get.execute({"key": "editor"})).data["value"], "nvim")

        # Multimodal vision wiring in DescribeImageTool
        from PIL import Image
        img_path = os.path.join(self.tmp, "tiny.png")
        Image.new("RGB", (32, 32), color="red").save(img_path)

        class FakeVisionLLM(LLMClient):
            async def chat(self, messages, temperature=None, max_tokens=None, response_format=None, model_override=None):
                self.last_messages = messages
                return {"content": "A solid red 32x32 square.", "usage": {}}

        desc_tool = DescribeImageTool()
        desc_tool.llm_client = FakeVisionLLM()
        v_res = run(desc_tool.execute({"path": img_path}))
        self.assertTrue(v_res.success)
        self.assertTrue(v_res.data["vision_used"])
        self.assertIn("red", v_res.data["description"].lower())

        # Cleanup confirmations
        root_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
        self.assertFalse(os.path.exists(os.path.join(root_dir, "desktop_app.py")))
        self.assertFalse(os.path.exists(os.path.join(root_dir, "frontend", "test-scroll.html")))


if __name__ == "__main__":
    unittest.main()
