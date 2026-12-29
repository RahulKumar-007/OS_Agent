"""
Tests for Autonomous Background Task Delegation, Folder Report Runner,
Background API routes, and Voice-First UI contracts.
"""
import asyncio
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

BACKEND_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if BACKEND_DIR not in sys.path:
    sys.path.insert(0, BACKEND_DIR)

from agent.background_runner import BackgroundRunner, detect_delegation_mode
from database import models
from tools.base import RISK_DESTRUCTIVE, RISK_READ_ONLY, ToolResult


def run(coro):
    return asyncio.run(coro)


class FakeLLM:
    def __init__(self):
        self.calls = []

    async def chat(self, messages, temperature=0.2, max_tokens=512):
        self.calls.append(messages)
        user_txt = messages[-1]["content"]
        if "Executive Summary" in user_txt:
            return {
                "content": (
                    "All candidates show strong Python and systems experience. "
                    "- Alice excels in distributed backends.\n"
                    "- Bob brings strong frontend and UI polish."
                )
            }
        return {
            "content": "- Experienced engineer\n- Strong project delivery\n- Relevant skills"
        }


class AllowAllPolicy:
    def validate_action(self, action, paths):
        return {"allowed": True, "reason": "Allowed in test"}


class DenyAllPolicy:
    def validate_action(self, action, paths):
        return {"allowed": False, "reason": "Outside allowed workspace"}


class TestBackgroundDelegationUnit(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.orig_db = models.DB_PATH
        models.DB_PATH = os.path.join(self.tmpdir.name, "test_agent.db")
        run(models.init_db())

    def tearDown(self):
        models.DB_PATH = self.orig_db
        self.tmpdir.cleanup()

    def test_detect_delegation_mode(self):
        resumes_dir = os.path.join(self.tmpdir.name, "Resumes")
        os.makedirs(resumes_dir, exist_ok=True)

        mode, folder = detect_delegation_mode(
            f"Look at '{resumes_dir}' and summarize each resume and make a final report"
        )
        self.assertEqual(mode, "folder_report")
        self.assertEqual(folder, resumes_dir)

        mode2, _ = detect_delegation_mode("Check my disk space and memory usage")
        self.assertEqual(mode2, "agent_task")

        mode3, folder3 = detect_delegation_mode(
            "Summarize all files", folder_path=resumes_dir
        )
        self.assertEqual(mode3, "folder_report")
        self.assertEqual(folder3, resumes_dir)

    def test_folder_report_end_to_end_and_skips_hidden_and_old_reports(self):
        folder = Path(self.tmpdir.name) / "resumes"
        folder.mkdir()
        (folder / "alice.txt").write_text("Alice Chen - Senior Backend Engineer, Python, Rust, Kubernetes.")
        (folder / "bob.md").write_text("# Bob Lee\nFrontend Architect, TypeScript, React, Design Systems.")
        (folder / ".secret.txt").write_text("should be ignored")
        (folder / "NetRunner_Report_old.md").write_text("previous report should be ignored")

        runner = BackgroundRunner()
        llm = FakeLLM()
        runner.configure(llm_client=llm, policy_engine=AllowAllPolicy())

        events = []
        notifs = []

        async def _broadcast(payload, exclude=None):
            events.append(payload)

        async def _notify(**kwargs):
            notifs.append(kwargs)

        async def _run():
            with patch("agent.background_runner.hub.broadcast", side_effect=_broadcast), \
                 patch("agent.background_runner.hub.emit_task_notification", side_effect=_notify):
                job = await runner.start_job(
                    instruction="Look at the resume folder, summarize each, and make a final report",
                    folder_path=str(folder),
                    save_report=True,
                )
                task = runner._tasks.get(job["id"])
                if task:
                    await task
                return job["id"]

        job_id = run(_run())
        job = run(runner.get_job(job_id))
        self.assertIsNotNone(job)
        self.assertEqual(job["status"], "completed")
        self.assertEqual(len(job["summaries"]), 2)
        names = [s["name"] for s in job["summaries"]]
        self.assertEqual(names, ["alice.txt", "bob.md"])
        self.assertIn("## Executive Summary", job["report_markdown"])
        self.assertIn("alice.txt", job["report_markdown"])
        self.assertIn("bob.md", job["report_markdown"])
        self.assertTrue(job["report_path"] and os.path.isfile(job["report_path"]))

        # Verify event stream + wake-up notification
        event_types = [e["type"] for e in events]
        self.assertIn("bg_job_created", event_types)
        self.assertIn("bg_job_thinking", event_types)
        self.assertIn("bg_job_progress", event_types)
        self.assertIn("bg_job_completed", event_types)
        self.assertEqual(len(notifs), 1)
        self.assertEqual(notifs[0]["source"], "background")

        # Verify reports listing endpoint source
        reports = run(runner.list_reports())
        self.assertEqual(len(reports), 1)
        self.assertEqual(reports[0]["id"], job_id)
        self.assertEqual(reports[0]["item_count"], 2)

    def test_folder_report_policy_denied_fails_closed(self):
        folder = Path(self.tmpdir.name) / "private"
        folder.mkdir()
        (folder / "doc.txt").write_text("sensitive")

        runner = BackgroundRunner()
        runner.configure(llm_client=FakeLLM(), policy_engine=DenyAllPolicy())

        async def _run():
            with patch("agent.background_runner.hub.broadcast", new_callable=AsyncMock), \
                 patch("agent.background_runner.hub.emit_task_notification", new_callable=AsyncMock):
                job = await runner.start_job("Summarize files", folder_path=str(folder))
                task = runner._tasks.get(job["id"])
                if task:
                    await task
                return job["id"]

        job_id = run(_run())
        job = run(runner.get_job(job_id))
        self.assertEqual(job["status"], "failed")
        self.assertIn("Policy denied", job["error"])

    def test_agent_task_destructive_plan_pauses_for_approval(self):
        fake_planner = MagicMock()
        fake_planner.create_plan = AsyncMock(return_value={
            "success": True,
            "plan": {
                "goal": "Delete temp files",
                "summary": "Delete 3 files permanently",
                "max_risk_tier": RISK_DESTRUCTIVE,
                "has_destructive_steps": True,
                "steps": [{"step_index": 0, "tool": "delete_file", "description": "Delete", "args": {}}],
            },
        })
        fake_executor = MagicMock()
        fake_executor.execute_plan = AsyncMock()

        runner = BackgroundRunner()
        runner.configure(
            llm_client=FakeLLM(),
            policy_engine=AllowAllPolicy(),
            planner=fake_planner,
            executor=fake_executor,
        )

        perm_mock = AsyncMock()

        async def _run():
            with patch("agent.background_runner.hub.broadcast", new_callable=AsyncMock), \
                 patch("agent.background_runner.hub.emit_permission_required", perm_mock):
                job = await runner.start_job("Delete old files permanently", mode="agent_task")
                task = runner._tasks.get(job["id"])
                if task:
                    await task
                return job["id"]

        job_id = run(_run())
        job = run(runner.get_job(job_id))
        self.assertEqual(job["status"], "awaiting_approval")
        fake_executor.execute_plan.assert_not_called()
        perm_mock.assert_called_once()

        # Verify matching row exists in tasks table for Companion approval flow
        async def _get_task_row():
            db = await models.get_db()
            try:
                cur = await db.execute("SELECT status FROM tasks WHERE id = ?", (job_id,))
                return await cur.fetchone()
            finally:
                await db.close()

        row = run(_get_task_row())
        self.assertIsNotNone(row)
        self.assertEqual(row["status"], "awaiting_approval")

    def test_agent_task_read_only_executes_and_syncs_task_row(self):
        fake_planner = MagicMock()
        fake_planner.create_plan = AsyncMock(return_value={
            "success": True,
            "plan": {
                "goal": "Check disk",
                "summary": "Check disk usage",
                "max_risk_tier": RISK_READ_ONLY,
                "has_destructive_steps": False,
                "steps": [{"step_index": 0, "tool": "disk_usage", "description": "Check disk", "args": {}}],
            },
        })
        fake_executor = MagicMock()

        async def _exec(tid, plan, on_step_complete=None, approved=False):
            res = {"tool": "disk_usage", "status": "completed", "message": "42% used"}
            if on_step_complete:
                await on_step_complete(0, res)
            return {"status": "completed", "completed_steps": 1, "steps": [res]}

        fake_executor.execute_plan = AsyncMock(side_effect=_exec)
        fake_syn = MagicMock()
        fake_syn.process = AsyncMock(return_value={"synthesis": {"summary": "Disk usage is 42%."}})

        runner = BackgroundRunner()
        runner.configure(
            llm_client=FakeLLM(),
            policy_engine=AllowAllPolicy(),
            planner=fake_planner,
            executor=fake_executor,
            synthesizer=fake_syn,
        )

        async def _run():
            with patch("agent.background_runner.hub.broadcast", new_callable=AsyncMock), \
                 patch("agent.background_runner.hub.emit_task_notification", new_callable=AsyncMock):
                job = await runner.start_job("Check disk usage", mode="agent_task", save_report=False)
                task = runner._tasks.get(job["id"])
                if task:
                    await task
                return job["id"]

        job_id = run(_run())
        job = run(runner.get_job(job_id))
        self.assertEqual(job["status"], "completed")
        self.assertIn("Disk usage is 42%", job["report_markdown"])

        async def _get_task_row():
            db = await models.get_db()
            try:
                cur = await db.execute("SELECT status FROM tasks WHERE id = ?", (job_id,))
                return await cur.fetchone()
            finally:
                await db.close()

        row = run(_get_task_row())
        self.assertIsNotNone(row)
        self.assertEqual(row["status"], "completed")

    def test_cancel_job(self):
        runner = BackgroundRunner()
        folder = Path(self.tmpdir.name) / "slow"
        folder.mkdir()
        (folder / "one.txt").write_text("hello world")

        async def _slow_chat(*args, **kwargs):
            await asyncio.sleep(5)
            return {"content": "done"}

        slow_llm = MagicMock()
        slow_llm.chat = AsyncMock(side_effect=_slow_chat)
        runner.configure(llm_client=slow_llm, policy_engine=AllowAllPolicy())

        async def _run():
            with patch("agent.background_runner.hub.broadcast", new_callable=AsyncMock), \
                 patch("agent.background_runner.hub.emit_task_notification", new_callable=AsyncMock):
                job = await runner.start_job("Summarize slow", folder_path=str(folder))
                await asyncio.sleep(0.05)
                ok = await runner.cancel_job(job["id"])
                task = runner._tasks.get(job["id"])
                if task:
                    try:
                        await task
                    except asyncio.CancelledError:
                        pass
                return job["id"], ok

        job_id, ok = run(_run())
        self.assertTrue(ok)
        job = run(runner.get_job(job_id))
        self.assertEqual(job["status"], "cancelled")

    def test_folder_resolution_avoids_substring_traps_and_supports_multiword(self):
        from agent.background_runner import _extract_folder_candidate_from_text

        fake_home = Path(self.tmpdir.name) / "fakehome"
        docs = fake_home / "Documents"
        docs.mkdir(parents=True)
        (docs / "framework").mkdir()
        (docs / "Q4 Reports").mkdir()
        (docs / "alpha projects").mkdir()
        (docs / "beta projects").mkdir()

        with patch("agent.background_runner.Path.home", return_value=fake_home):
            self.assertIsNone(_extract_folder_candidate_from_text("Summarize my work folder"))
            self.assertEqual(
                _extract_folder_candidate_from_text("Look at my Q4 Reports folder and summarize"),
                str(docs / "Q4 Reports"),
            )
            self.assertIsNone(_extract_folder_candidate_from_text("Summarize the projects folder"))

    def test_all_files_policy_denied_fails_closed(self):
        folder = Path(self.tmpdir.name) / "mixed"
        folder.mkdir()
        (folder / "secret.txt").write_text("classified")

        class AllowFolderDenyFilesPolicy:
            def validate_action(self, action, paths):
                allowed = all(p == str(folder) for p in paths)
                return {"allowed": allowed, "reason": "File denied"}

        runner = BackgroundRunner()
        runner.configure(llm_client=FakeLLM(), policy_engine=AllowFolderDenyFilesPolicy())

        async def _run():
            with patch("agent.background_runner.hub.broadcast", new_callable=AsyncMock), \
                 patch("agent.background_runner.hub.emit_task_notification", new_callable=AsyncMock):
                job = await runner.start_job("Summarize folder", folder_path=str(folder))
                task = runner._tasks.get(job["id"])
                if task:
                    await task
                return job["id"]

        job_id = run(_run())
        job = run(runner.get_job(job_id))
        self.assertEqual(job["status"], "failed")
        self.assertIn("No permitted readable documents", job["error"])

    def test_cancel_emits_once_and_syncs_awaiting_approval_task_row(self):
        runner = BackgroundRunner()
        folder = Path(self.tmpdir.name) / "slow2"
        folder.mkdir()
        (folder / "one.txt").write_text("hello")

        async def _slow_chat(*args, **kwargs):
            await asyncio.sleep(5)
            return {"content": "done"}

        slow_llm = MagicMock()
        slow_llm.chat = AsyncMock(side_effect=_slow_chat)
        runner.configure(llm_client=slow_llm, policy_engine=AllowAllPolicy())

        events = []

        async def _broadcast(payload, exclude=None):
            events.append(payload)

        async def _run_cancel_running():
            with patch("agent.background_runner.hub.broadcast", side_effect=_broadcast), \
                 patch("agent.background_runner.hub.emit_task_notification", new_callable=AsyncMock):
                job = await runner.start_job("Summarize slow", folder_path=str(folder))
                await asyncio.sleep(0.05)
                ok = await runner.cancel_job(job["id"])
                task = runner._tasks.get(job["id"])
                if task:
                    try:
                        await task
                    except asyncio.CancelledError:
                        pass
                return job["id"], ok

        job_id, ok = run(_run_cancel_running())
        self.assertTrue(ok)
        cancel_events = [e for e in events if e.get("type") == "bg_job_cancelled" and e.get("job_id") == job_id]
        self.assertEqual(len(cancel_events), 1)

        fake_planner = MagicMock()
        fake_planner.create_plan = AsyncMock(return_value={
            "success": True,
            "plan": {
                "goal": "Delete files",
                "summary": "Delete files",
                "max_risk_tier": RISK_DESTRUCTIVE,
                "has_destructive_steps": True,
                "steps": [{"step_index": 0, "tool": "delete_file", "description": "Delete", "args": {}}],
            },
        })
        runner.configure(llm_client=FakeLLM(), policy_engine=AllowAllPolicy(), planner=fake_planner, executor=MagicMock())

        async def _run_cancel_paused():
            with patch("agent.background_runner.hub.broadcast", new_callable=AsyncMock), \
                 patch("agent.background_runner.hub.emit_permission_required", new_callable=AsyncMock):
                job = await runner.start_job("Delete files", mode="agent_task")
                task = runner._tasks.get(job["id"])
                if task:
                    await task
                await runner.cancel_job(job["id"])
                db = await models.get_db()
                try:
                    cur = await db.execute("SELECT status FROM tasks WHERE id = ?", (job["id"],))
                    row = await cur.fetchone()
                    return job["id"], row["status"] if row else None
                finally:
                    await db.close()

        paused_id, task_status = run(_run_cancel_paused())
        self.assertEqual(task_status, "cancelled")
        self.assertEqual(run(runner.get_job(paused_id))["status"], "cancelled")

    def test_cleanup_stale_jobs_and_external_sync(self):
        async def _seed_and_test():
            db = await models.get_db()
            now = "2026-12-29T12:00:00"
            await db.execute(
                """INSERT INTO background_jobs
                   (id, title, instruction, mode, status, thinking_json, summaries_json, created_at, updated_at)
                   VALUES ('bg-stale', 'Stale', 'Do thing', 'agent_task', 'running', '[]', '[]', ?, ?)""",
                (now, now),
            )
            await db.execute(
                """INSERT INTO background_jobs
                   (id, title, instruction, mode, status, thinking_json, summaries_json, created_at, updated_at)
                   VALUES ('bg-paused', 'Paused', 'Risky thing', 'agent_task', 'awaiting_approval', '[]', '[]', ?, ?)""",
                (now, now),
            )
            await db.commit()
            await db.close()

            runner = BackgroundRunner()
            cleaned = await runner.cleanup_stale_jobs()
            self.assertEqual(cleaned, 1)
            self.assertEqual((await runner.get_job("bg-stale"))["status"], "failed")
            self.assertEqual((await runner.get_job("bg-paused"))["status"], "awaiting_approval")

            with patch("agent.background_runner.hub.broadcast", new_callable=AsyncMock):
                self.assertFalse(await runner.sync_external_event("nonexistent-task", status="completed"))
                ok = await runner.sync_external_event(
                    "bg-paused",
                    status="completed",
                    phase="completed",
                    message="Approved task completed.",
                    report_markdown="# Done\n\nResult ok.",
                    broadcast_type="bg_job_completed",
                )
                self.assertTrue(ok)
                done = await runner.get_job("bg-paused")
                self.assertEqual(done["status"], "completed")
                self.assertIn("# Done", done["report_markdown"])

        run(_seed_and_test())


class TestBackgroundRoutesAndContracts(unittest.TestCase):
    def test_background_routes_require_auth_and_handle_errors(self):
        from fastapi.testclient import TestClient
        from auth import get_api_token

        orig_skip = os.environ.get("AEGIS_SKIP_STARTUP_INDEX")
        os.environ["AEGIS_SKIP_STARTUP_INDEX"] = "1"
        try:
            import main as app_main

            with TestClient(app_main.app) as client:
                # Unauthorized without token
                r_unauth = client.get("/api/background/jobs")
                self.assertEqual(r_unauth.status_code, 401)

                headers = {"Authorization": f"Bearer {get_api_token()}"}
                r_list = client.get("/api/background/jobs", headers=headers)
                self.assertEqual(r_list.status_code, 200)
                self.assertIn("jobs", r_list.json())

                r_empty = client.post("/api/background/delegate", json={"instruction": "   "}, headers=headers)
                self.assertEqual(r_empty.status_code, 400)

                r_missing = client.get("/api/background/jobs/bg-does-not-exist", headers=headers)
                self.assertEqual(r_missing.status_code, 404)

                r_cancel_missing = client.post("/api/background/jobs/bg-does-not-exist/cancel", headers=headers)
                self.assertEqual(r_cancel_missing.status_code, 404)

                r_reports = client.get("/api/background/reports", headers=headers)
                self.assertEqual(r_reports.status_code, 200)
                self.assertIn("reports", r_reports.json())
        finally:
            if orig_skip is None:
                os.environ.pop("AEGIS_SKIP_STARTUP_INDEX", None)
            else:
                os.environ["AEGIS_SKIP_STARTUP_INDEX"] = orig_skip

    def test_voice_first_frontend_contracts(self):
        root = Path(BACKEND_DIR).parent
        cmp_html = (root / "frontend" / "companion.html").read_text(encoding="utf-8")
        index_html = (root / "frontend" / "index.html").read_text(encoding="utf-8")
        bg_js = (root / "frontend" / "assets" / "js" / "app" / "background-mission.js").read_text(encoding="utf-8")

        # Companion voice-first progress arc & delegation controls
        for token in ("orbProgressArc", "pillProgressArc", "drawerExecMode", "drawerPermMode", "drawerDelegateBtn"):
            self.assertIn(token, cmp_html)

        # Decluttered Mission Control default view & preserved GUI mode
        self.assertIn('id="page-live"', index_html)
        self.assertIn('id="page-reports"', index_html)
        self.assertIn('id="navMoreTools"', index_html)
        self.assertIn('value="gui"', index_html)
        self.assertIn("background-mission.js", index_html)

        # Safe HTML escaping inside report reader / thinking stream
        self.assertIn("function esc(", bg_js)
        self.assertIn("esc(text)", bg_js)
        # Mission Control inline approval & error recovery
        self.assertIn("data-approve-job", bg_js)
        self.assertIn("data-reject-job", bg_js)
        self.assertIn("Could not load background jobs", bg_js)

        # Companion preserves SVG icon in pause button and handles failed bg jobs distinctly
        ui_state_js = (root / "frontend" / "assets" / "js" / "companion" / "ui-state.js").read_text(encoding="utf-8")
        cmp_js = (root / "frontend" / "companion.js").read_text(encoding="utf-8")
        self.assertIn("playSvg", ui_state_js)
        self.assertIn("pauseSvg", ui_state_js)
        self.assertIn('"FAILED"', cmp_js)
        self.assertIn("const isFailed = status === \"failed\"", cmp_js)
        self.assertIn('if (state.activeBgJob?.id === msg.job_id)', cmp_js)

    def test_invalid_mode_returns_400(self):
        from fastapi.testclient import TestClient
        from auth import get_api_token

        orig_skip = os.environ.get("AEGIS_SKIP_STARTUP_INDEX")
        os.environ["AEGIS_SKIP_STARTUP_INDEX"] = "1"
        try:
            import main as app_main

            with TestClient(app_main.app) as client:
                headers = {"Authorization": f"Bearer {get_api_token()}"}
                r = client.post(
                    "/api/background/delegate",
                    json={"instruction": "Test", "mode": "invalid_mode"},
                    headers=headers,
                )
                self.assertEqual(r.status_code, 400)
        finally:
            if orig_skip is None:
                os.environ.pop("AEGIS_SKIP_STARTUP_INDEX", None)
            else:
                os.environ["AEGIS_SKIP_STARTUP_INDEX"] = orig_skip


if __name__ == "__main__":
    unittest.main()
